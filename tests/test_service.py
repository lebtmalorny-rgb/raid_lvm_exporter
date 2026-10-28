import importlib
import time
import pytest
from kolla_host_exporter.config import validate
from kolla_host_exporter.model import Result


def scheduler():
    try:
        return importlib.import_module("kolla_host_exporter.scheduler")
    except ModuleNotFoundError:
        pytest.fail("snapshot scheduler is not implemented")


def test_stale_removes_values_and_preserves_last_success():
    mod = scheduler()
    config = validate({})
    store = mod.SnapshotStore(config)
    assert not store.ready(now=100)
    store.update("system", Result({"hostname": "h", "kernel": "k", "os_id": "x"}), now=100)
    assert store.ready(now=101)
    store.fail("packages", "permission_denied", now=102)
    assert store.ready(now=102)
    store.fail("system", "not_found", now=200)
    view = store.view(now=200)["collectors"]["system"]
    assert view["last_success"] == 100
    assert view["data"]["hostname"] == "h"
    assert view["stale"] is False
    assert store.view(now=700)["collectors"]["system"]["stale"] is True
    assert not store.ready(now=700)


def test_partial_is_not_success_and_snapshots_are_immutable():
    store = scheduler().SnapshotStore(validate({}))
    store.update("system", Result({"hostname": "old"}), now=10)
    store.update("system", Result({"hostname": "partial"}, partial=True, skipped=2), now=20)
    v = store.view(now=21)
    item = v["collectors"]["system"]
    assert item["last_success"] == 10
    assert item["status"] == "partial"
    assert item["data"]["hostname"] == "old"
    assert not store.ready(now=21)
    item["data"]["hostname"] = "mutated"
    assert store.view(now=21)["collectors"]["system"]["data"]["hostname"] == "old"


def hang(config, previous):
    time.sleep(20)
    return Result({})


def good(config, previous):
    return Result({"ok": 1})


def huge(config, previous):
    return Result({"huge": "x" * 100000})


def test_isolated_timeout_can_recover():
    m = scheduler()
    start = time.monotonic()
    with pytest.raises(m.CollectorFailure, match="timeout"):
        m.run_isolated(hang, {}, None, timeout=0.2, max_bytes=100000)
    assert time.monotonic() - start < 3
    result = m.run_isolated(good, {}, None, timeout=3, max_bytes=100000)
    assert result.data == {"ok": 1}


def test_isolated_snapshot_size_limit():
    m = scheduler()
    with pytest.raises(m.CollectorFailure, match="snapshot_size_limit"):
        m.run_isolated(huge, {}, None, timeout=3, max_bytes=1024)


def test_metrics_do_not_export_stale_values_or_pid_labels():
    m = scheduler()
    try:
        render = importlib.import_module("kolla_host_exporter.metrics").render
    except ModuleNotFoundError:
        pytest.fail("metrics are not implemented")
    c = validate({"host": {"name": "inventory-a", "nova_name": "nova.example"}})
    store = m.SnapshotStore(c)
    store.update("system", Result({"hostname": "os-a", "kernel": "k", "os_id": "debian", "os_version": "12"}), now=100)
    store.update("processes", Result({"items": [{"pid": 123}], "groups": [], "total": 1}), now=100)
    text = render(c, store.view(now=110)).decode()
    assert 'host="inventory-a"' in text
    assert 'nodename="os-a"' in text
    assert 'pid=' not in text
    assert 'kolla_host_processes{' in text
    stale = render(c, store.view(now=160)).decode()
    assert 'kolla_host_processes{' not in stale
    assert 'kolla_host_collector_last_success_timestamp_seconds{' in stale
