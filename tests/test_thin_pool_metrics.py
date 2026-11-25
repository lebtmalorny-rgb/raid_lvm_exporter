import json
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families

from kolla_host_exporter.config import validate
from kolla_host_exporter.metrics import render
from kolla_host_exporter.model import Result
from kolla_host_exporter.scheduler import SnapshotStore
from kolla_host_exporter.collectors import thin_pool


def profile(**options):
    return validate({"host": {"name": "control-a"}, "collectors": {
        "system": {"required": False, "enabled": False},
        "thin_pool": {"enabled": True, "expected_pools": ["vg-pool-tpool"], **options},
    }})


def metrics(config, store, now):
    body = render(config, store.view(now=now)).decode()
    return {(s.name.removeprefix("kolla_host_thin_pool_"), tuple(sorted(
            (k, v) for k, v in s.labels.items() if k != "host"))): s.value
            for family in text_string_to_metric_families(body) for s in family.samples
            if s.name.startswith("kolla_host_thin_pool_") and s.labels["host"] == "control-a"}


def observation(items, observed_at=100):
    return Result({"source": "ok", "observed_at": observed_at, "items": items})


def test_default_profile_is_silent():
    config = validate({"host": {"name": "control-a"}})
    assert config["collectors"]["thin_pool"]["enabled"] is False
    assert metrics(config, SnapshotStore(config), 100) == {}


def test_pool_usage_and_missing_expected_in_successful_scan():
    config = profile()
    store = SnapshotStore(config)
    store.update("thin_pool", observation([{"pool": "vg-secondary-tpool", "mode": "rw",
        "data_used": 7, "data_total": 8, "metadata_used": 1, "metadata_total": 2,
        "needs_check": False}]), now=100)
    rows = metrics(config, store, 101)
    pool = (("pool", "vg-secondary-tpool"),)
    assert rows["source_up", ()] == 1
    assert rows["data_used_ratio", pool] == .875
    assert rows["metadata_used_ratio", pool] == .5
    assert rows["needs_check", pool] == 0
    assert rows["present", pool] == 1
    assert rows["present", (("pool", "vg-pool-tpool"),)] == 0


def test_failed_pool_does_not_invent_utilization_and_uncertain_source_clears_it():
    config = profile(required=True)
    store = SnapshotStore(config)
    store.update("thin_pool", observation([{"pool": "vg-pool-tpool", "mode": "fail"}]), now=100)
    rows = metrics(config, store, 100)
    assert rows["mode_info", (("mode", "fail"), ("pool", "vg-pool-tpool"))] == 1
    assert not any(k[0].endswith("_ratio") or k[0] == "needs_check" for k in rows)
    assert store.ready(now=100)
    store.update("thin_pool", Result({"source": "reader_error", "observed_at": 102, "items": []},
                                     partial=True, replace_on_partial=True), now=102)
    assert not store.ready(now=102)
    entry = store.view(now=102)["collectors"]["thin_pool"]
    assert entry["last_success"] == 100 and entry["data"]["source"] == "reader_error"
    assert metrics(config, store, 102) == {("source_up", ()): 0}
    store.update("thin_pool", observation([], 104), now=104)
    assert store.ready(now=104)
    assert metrics(config, store, 105)["present", (("pool", "vg-pool-tpool"),)] == 0


def test_reader_timestamp_expires_independently_of_scheduler():
    config = profile(max_age=10, interval=60, required=True)
    store = SnapshotStore(config)
    store.update("thin_pool", observation([{"pool": "p", "mode": "ro"}]), now=108)
    assert store.ready(now=109)
    previous_id = store.view(now=109)["snapshot_id"]
    snapshot = store.view(now=110)["collectors"]["thin_pool"]
    assert store.view(now=110)["snapshot_id"] != previous_id
    assert snapshot["stale"] and snapshot["data"]["items"] == []
    assert snapshot["data"]["source"] == "stale"
    assert not store.ready(now=110)
    assert metrics(config, store, 110) == {("source_up", ()): 0}
    store.fail("thin_pool", "timeout", now=111)
    assert not store.view(now=111)["collectors"]["thin_pool"]["data"]["items"]


@pytest.mark.parametrize("options", [
    {"expected_pools": ["a", "a"]}, {"expected_pools": ["a/b"]},
    {"expected_pools": [""]}, {"expected_pools": "vg-name"},
    {"max_age": 0}, {"max_age": True}, {"snapshot_path": "relative"},
])
def test_reject_invalid_profile(options):
    with pytest.raises(ValueError):
        profile(**options)


def test_reader_snapshots_from_debian_lvm_guest(tmp_path, monkeypatch):
    fixture = Path(__file__).parent / "fixtures/thin-pool/reader-snapshots.txt"
    dest = tmp_path / "status.json"
    config = profile(snapshot_path=str(dest), expected_pools=["thinlab-pool-tpool"])
    store = SnapshotStore(config)
    values = []
    pool = (("pool", "thinlab-pool-tpool"),)
    for snapshot in fixture.read_text().splitlines():
        stamp = json.loads(snapshot)["observed_at"]
        monkeypatch.setattr(thin_pool.time, "time", lambda: stamp)
        dest.write_text(snapshot)
        store.update("thin_pool", thin_pool.collect(config), now=stamp)
        rows = metrics(config, store, stamp)
        assert rows["present", pool] == 1 and rows["needs_check", pool] == 0
        values.append((rows["data_used_ratio", pool], rows["metadata_used_ratio", pool]))
    assert values == [(0, 112 / 1024), (384 / 1280, 114 / 1024)]
