import json
from pathlib import Path
import time

import pytest


NOW = 1_700_000_000
STATUS = "257 5/100 800/1000 - rw discard_passdown queue_if_no_space - 42"


def record(name="vg--a-pool-tpool", status=STATUS):
    return f"{name}: 0 8192000 thin-pool {status}"


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)
    return {"collectors": {"thin_pool": {"snapshot_path": str(tmp_path / "status.json"),
                                         "max_age": 90}},
            "limits": {"max_file_bytes": 1_000_000, "max_snapshot_bytes": 1_000_000,
                       "max_records": 128}}


def path(config):
    return Path(config["collectors"]["thin_pool"]["snapshot_path"])


def snapshot(config, status, **overrides):
    envelope = dict(version=1, observed_at=NOW, ok=True, status=status)
    envelope.update(overrides)
    path(config).write_text(json.dumps(envelope))


def collect(config):
    from kolla_host_exporter.collectors import thin_pool

    result = thin_pool.collect(config)
    # SnapshotStore replaces prior data with the current observation.
    assert result.partial == (result.data["source"] != "ok")
    if result.partial:
        assert result.replace_on_partial
    return result.data


def test_current_pool_status_tracks_two_independent_capacities(config):
    snapshot(config, record() + " \n")
    assert collect(config) == {
        "source": "ok", "observed_at": NOW,
        "items": [{"pool": "vg--a-pool-tpool", "mode": "rw", "metadata_used": 5,
                   "metadata_total": 100, "data_used": 800, "data_total": 1000,
                   "needs_check": False}]}


@pytest.mark.parametrize(("status", "mode", "needs_check"), [
    ("0 0/22 0/44 - rw no_discard_passdown", "rw", None),
    ("1 2/22 4/44 400 ro ignore_discard error_if_no_space", "ro", None),
    ("1 2/22 44/44 - out_of_data_space discard_passdown queue_if_no_space needs_check",
     "out_of_data_space", True),
    ("1 2/22 44/44 - ro ignore_discard error_if_no_space - 0", "ro", False),
])
def test_older_status_layouts_only_expose_available_fields(config, status, mode, needs_check):
    snapshot(config, record(status=status))
    data = collect(config)
    assert data["source"] == "ok"
    item, = data["items"]
    assert item["mode"] == mode
    if needs_check is None:
        assert "needs_check" not in item
    else:
        assert item["needs_check"] is needs_check


def test_fail_and_status_error_are_individual_pools_with_unknown_counters(config):
    snapshot(config, "\n".join([record("z"), record("d", "Error"), record("a", "Fail")]))
    data = collect(config)
    assert data["source"] == "ok"
    assert data["items"][:2] == [{"pool": "a", "mode": "fail"}, {"pool": "d", "mode": "error"}]
    assert data["items"][2]["mode"] == "rw"


@pytest.mark.parametrize("status", ["", "No devices found\n"])
def test_successful_empty_scan(config, status):
    snapshot(config, status)
    assert collect(config) == {"source": "ok", "observed_at": NOW, "items": []}


@pytest.mark.parametrize("invalid", [
    record(), "No devices found", "0 8192000 thin-pool " + STATUS,
    "b: 0 8192000 linear " + STATUS, "b: 0 0 thin-pool Fail", "b: 8 50 thin-pool Fail",
    record("b", "Fail extra"), record("b", "1 0/0 0/1 - rw discard_passdown"),
    record("b", "1 2/3 4/3 - rw discard_passdown"), record("b", "x 1/3 1/3 - rw discard_passdown"),
    record("b", STATUS.replace("800/1000", "999999999999999999999/999999999999999999999")),
    record("b", STATUS.replace("rw", "unknown")), record("b", STATUS.replace("discard_passdown", "other")),
    record("b", STATUS.replace(" - 42", " broken 42")), record("b", STATUS.replace("42", "bad")),
    record("b", STATUS.replace("queue_if_no_space", "x")), record("b", STATUS.replace(" - rw", " bad rw")),
    record("b", "1 1/2 1/2 - rw"), record("b", STATUS + " extra"),
    record("x" * 128), record("invalid\x01pool"),
])
def test_ambiguous_scan_suppresses_all_pool_samples(config, invalid):
    snapshot(config, record() + "\n" + invalid + "\n")
    data = collect(config)
    assert (data["source"], data["items"]) == ("malformed", [])


@pytest.mark.parametrize(("age", "source"), [(89.9, "ok"), (90, "stale"),
                                             (-5, "ok"), (-5.1, "future")])
def test_snapshot_freshness_uses_producer_timestamp(config, age, source):
    snapshot(config, record(), observed_at=NOW - age)
    data = collect(config)
    assert data["source"] == source
    assert data["observed_at"] == NOW - age
    assert bool(data["items"]) == (source == "ok")


@pytest.mark.parametrize("field,value", [
    ("version", True), ("version", 1.0), ("version", 2), ("observed_at", True),
    ("observed_at", 0), ("observed_at", -1), ("observed_at", 10**400),
    ("observed_at", "1"), ("observed_at", float("nan")), ("observed_at", float("inf")),
    ("ok", 1), ("status", None),
])
def test_invalid_envelope(config, field, value):
    envelope = {"version": 1, "observed_at": NOW, "ok": True, "status": ""}
    envelope[field] = value
    path(config).write_text(json.dumps(envelope))
    assert collect(config) == {"source": "malformed", "observed_at": 0, "items": []}


@pytest.mark.parametrize("raw", [b"{}", b"[]", b"broken", b'{"status":"\xff"}',
                                 b'{"version":1,"observed_at":2,"ok":false,"ok":true,"status":""}'])
def test_incomplete_invalid_or_ambiguous_json(config, raw):
    path(config).write_bytes(raw)
    assert collect(config) == {"source": "malformed", "observed_at": 0, "items": []}


def test_reader_failure_ignores_any_returned_healthy_records(config):
    snapshot(config, record(), ok=False)
    assert collect(config) == {"source": "reader_error", "observed_at": NOW, "items": []}


def test_snapshot_path_missing_or_not_regular_file(config):
    assert collect(config) == {"source": "missing", "observed_at": 0, "items": []}
    path(config).mkdir()
    assert collect(config) == {"source": "unreadable", "observed_at": 0, "items": []}


@pytest.mark.parametrize("limit", ["max_file_bytes", "max_snapshot_bytes"])
def test_input_size_limits(config, limit):
    config["limits"][limit] = 48
    snapshot(config, record())
    assert collect(config) == {"source": "size_limit", "observed_at": 0, "items": []}


def test_payload_size_matches_host_reader_bound(config):
    snapshot(config, " " * (64 * 1024 + 1))
    assert collect(config)["source"] == "size_limit"


def test_pool_count_limit_suppresses_truncated_inventory(config):
    config["limits"]["max_records"] = 1
    snapshot(config, record("first") + "\n" + record("second"))
    data = collect(config)
    assert (data["source"], data["items"]) == ("record_limit", [])
