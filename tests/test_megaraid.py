import json
import os
from pathlib import Path
import time

import jsonschema
import pytest
from prometheus_client.parser import text_string_to_metric_families

from kolla_host_exporter.config import validate
from kolla_host_exporter.metrics import render
from kolla_host_exporter.scheduler import SnapshotStore


NOW = 1_700_000_000


def profile(path=None, host="compute-a", **opts):
    if path is not None:
        opts["snapshot_path"] = str(path)
    return validate({"host": {"name": host}, "collectors": {
        "system": {"enabled": False, "required": False},
        "megaraid": {"enabled": True, **opts}}})


def metrics(config, view):
    return {(s.name.removeprefix("kolla_host_megaraid_"), tuple(sorted(s.labels.items()))): s.value
            for family in text_string_to_metric_families(render(config, view).decode())
            for s in family.samples if s.name.startswith("kolla_host_megaraid_")}


def test_default_profile_is_silent():
    config = validate({})
    opts = config["collectors"].get("megaraid")
    assert opts and not opts["enabled"] and not opts["required"]
    assert (opts["interval"], opts["max_age"], opts["snapshot_path"]) == (
        15, 180, "/run/kolla-megaraid/status.json")
    assert not metrics(config, SnapshotStore(config).view())


@pytest.mark.parametrize("host,opts", [
    ("", {}), ("   ", {}), ("host", {"max_age": True}), ("host", {"max_age": 0}),
    ("host", {"max_age": float("inf")}), ("host", {"snapshot_path": "relative"}),
])
def test_reject_ambiguous_profile(host, opts):
    with pytest.raises(ValueError, match="megaraid"):
        profile(host=host, **opts)


def volume(**changes):
    return dict({"controller": 0, "vd": 3, "dg": 2, "state": "degraded",
                 "members": [{"enclosure": 37, "slot": 4, "state": "failed"}],
                 "consumers": ["mariadb"]}, **changes)


def envelope(**changes):
    return dict({"version": 1, "source": "ok", "observed_at": NOW, "last_success_at": NOW,
                 "volumes": [volume()]}, **changes)


@pytest.fixture
def reader(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)
    path = tmp_path / "status.json"
    return path, profile(path)


def collect(config, previous=None):
    from kolla_host_exporter.collectors import megaraid
    return megaraid.collect(config, previous)


def labels(**kwargs):
    return tuple(sorted({"host": "compute-a", **kwargs}.items()))


def summary(up, last_success):
    return {("source_up", labels()): up, ("last_success_timestamp_seconds", labels()): last_success}


def write(path, **kwargs):
    path.write_text(json.dumps(envelope(**kwargs)))


def test_snapshot_inventory_and_metrics(reader):
    path, config = reader
    write(path)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    view = store.view(NOW+1)
    assert view["collectors"]["megaraid"]["data"]["items"] == [volume()]
    assert metrics(config, view) == {
        **summary(1, NOW),
        ("volume_state_info", labels(controller="0", vd="3", dg="2", state="degraded")): 1,
        ("member_state_info", labels(controller="0", vd="3", enclosure="37", slot="4", state="failed")): 1,
        ("consumer_volume_info", labels(controller="0", vd="3", consumer="mariadb")): 1,
    }


@pytest.mark.parametrize("source", ["ok", "partial"])
def test_scrape_expires_even_without_another_collection(reader, source):
    path, _ = reader
    config = profile(path, max_age=10, interval=60, required=True)
    write(path, source=source, last_success_at=NOW if source == "ok" else 0)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    first = store.view(NOW+9)
    assert first["collectors"]["megaraid"]["data"]["items"]
    assert store.ready(NOW+9) == (source == "ok")
    expired = store.view(NOW+10)
    assert expired["snapshot_id"] != first["snapshot_id"]
    assert not store.ready(NOW+10)
    assert expired["collectors"]["megaraid"]["data"]["items"] == []
    assert metrics(config, expired) == summary(0, NOW if source == "ok" else 0)


@pytest.mark.parametrize("source", ["ok", "partial"])
def test_stalled_scheduler_and_timeout_drop_observations(reader, source):
    path, config = reader
    last_success = NOW - (source == "partial")
    write(path, source=source, last_success_at=last_success)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    assert metrics(config, store.view(NOW+30)) == summary(0, last_success)
    store.fail("megaraid", "timeout", now=NOW+1)
    assert metrics(config, store.view(NOW+1)) == summary(0, last_success)


def test_fresh_partial_replaces_prior_rows_and_retains_only_confirmed_component_states(reader):
    path, config = reader
    write(path)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    write(path, source="partial", observed_at=NOW+1,
          volumes=[volume(state="offline", members=[{"enclosure": 37, "slot": 5, "state": "offline"}])])
    store.update("megaraid", collect(config, store.previous("megaraid")), now=NOW+1)
    assert metrics(config, store.view(NOW+1)) == {
        **summary(0, NOW),
        ("volume_state_info", labels(controller="0", vd="3", dg="2", state="offline")): 1,
        ("member_state_info", labels(controller="0", vd="3", enclosure="37", slot="5", state="offline")): 1,
    }


def test_reader_history_survives_missing_file_after_restart_with_partial(reader):
    path, config = reader
    write(path, source="partial", last_success_at=NOW-87)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    path.unlink()
    store.update("megaraid", collect(config, store.previous("megaraid")), now=NOW+2)
    assert metrics(config, store.view(NOW+2)) == summary(0, NOW-87)


def test_producer_error_with_valid_success_time_exposes_no_rows(reader):
    path, config = reader
    write(path, source="error", volumes=[], last_success_at=NOW-19)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    assert metrics(config, store.view(NOW)) == summary(0, NOW-19)


@pytest.mark.parametrize("changes", [
    {"version": True}, {"version": 1.0}, {"observed_at": 0}, {"observed_at": False},
    {"observed_at": float("nan")}, {"last_success_at": NOW+1}, {"last_success_at": True},
    {"last_success_at": -1}, {"last_success_at": 0}, {"source": "wrong"}, {"source": []},
    {"volumes": {}}, {"volumes": [volume(vd=True)]}, {"volumes": [volume(dg=-1)]},
    {"volumes": [volume(controller=65536)]}, {"volumes": [volume(path="/sensitive")]},
    {"volumes": [volume(state="raw-state")]}, {"volumes": [volume(consumers=["a/b"])]},
    {"volumes": [volume(consumers=["a"*65])]}, {"volumes": [volume(consumers=["x", "x"])]},
    {"volumes": [volume(members=[{"enclosure": 1, "slot": 2, "state": "bad"}])]},
    {"volumes": [volume(members=[{"slot": 2, "state": "online"}])]},
    {"volumes": [volume(), volume(dg=99)]},
    {"volumes": [volume(members=[{"enclosure": 1, "slot": 2, "state": "online"}]*2)]},
    {"volumes": [volume(vd=i, consumers=[], members=[]) for i in range(257)]},
    {"volumes": [volume(consumers=[f"app-{i}" for i in range(65)])]},
    {"source": "error", "volumes": [volume()]},
    {"private-data": "secret"},
])
def test_malformed_or_ambiguous_data_fails_closed(reader, changes):
    path, config = reader
    write(path, **changes)
    result = collect(config)
    assert result.partial and result.replace_on_partial and not result.data["items"]
    assert result.data["source"] not in ("ok", "partial")


@pytest.mark.parametrize("age,expected,remember", [(180, "stale", True), (-6, "future", False)])
def test_stale_or_future_files_never_publish_component_samples(reader, age, expected, remember):
    path, config = reader
    write(path, observed_at=NOW-age, last_success_at=NOW-age)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    view = store.view(NOW)
    assert view["collectors"]["megaraid"]["data"]["source"] == expected
    assert metrics(config, view) == summary(0, NOW-age if remember else 0)


@pytest.mark.parametrize("kind", ["oversize", "fifo", "duplicate_key", "aggregate_limit", "size_limit"])
def test_file_and_aggregate_record_limits(reader, kind):
    path, config = reader
    if kind == "fifo":
        os.mkfifo(path)
    elif kind == "oversize":
        path.write_bytes(b" " * 1048577)
    elif kind == "duplicate_key":
        path.write_text(json.dumps(envelope()).replace('"version": 1', '"version": 0, "version": 1'))
    else:
        write(path)
        config["limits"]["max_records" if kind == "aggregate_limit" else "max_snapshot_bytes"] = 2
    result = collect(config)
    assert result.partial and result.data["items"] == []


def test_inventory_schema_checks_nested_state(reader):
    path, config = reader
    write(path)
    store = SnapshotStore(config)
    store.update("megaraid", collect(config), now=NOW)
    view = store.view(NOW)
    schema = json.loads(Path("schemas/inventory-v1.schema.json").read_text())
    jsonschema.validate(view, schema)
    view["collectors"]["megaraid"]["data"]["items"][0]["members"][0]["state"] = "unsupported-label"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(view, schema)
