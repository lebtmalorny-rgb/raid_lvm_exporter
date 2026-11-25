import json
from pathlib import Path

import jsonschema
import pytest
from prometheus_client.parser import text_string_to_metric_families

from kolla_host_exporter.config import validate
from kolla_host_exporter.metrics import render
from kolla_host_exporter.scheduler import SnapshotStore


def profile(root, **options):
    return validate({"host": {"name": "compute-a"}, "paths": {"sys": str(root)}, "collectors": {
        "system": {"enabled": False, "required": False},
        "mdraid": {"enabled": True, **options},
    }})


def array(root, name="md0", state="clean", level="raid1", members=(), **attrs):
    directory = root / "devices/virtual/block" / name / "md"
    directory.mkdir(parents=True)
    block = root / "block"
    block.mkdir(exist_ok=True)
    (block / name).symlink_to(Path("../devices/virtual/block") / name)
    for key, value in {"array_state": state, "level": level, **attrs}.items():
        (directory / key).write_text(value + "\n")
    for device, flags in members:
        member = directory / ("dev-" + device)
        member.mkdir()
        (member / "state").write_text(flags + "\n")
    return directory


def collect(config):
    from kolla_host_exporter.collectors.mdraid import collect
    return collect(config)


def rows(config, store, now=100):
    body = render(config, store.view(now=now)).decode()
    samples = [s for family in text_string_to_metric_families(body) for s in family.samples
               if s.name.startswith("kolla_host_mdraid_")]
    assert all(s.labels["host"] == "compute-a" for s in samples)
    result = {(s.name.removeprefix("kolla_host_mdraid_"),
               tuple(v for k, v in sorted(s.labels.items()) if k != "host")): s.value
              for s in samples}
    assert len(result) == len(samples)
    return result


def test_disabled_by_default():
    config = validate({})
    assert not config["collectors"]["mdraid"]["enabled"]
    assert rows(config, SnapshotStore(config)) == {}


@pytest.mark.parametrize("invalid", ["md0", ["md0", "md0"], ["/dev/md0"], ["md0p1"], ["sda"],
                                     [1], [[]], ["md"], ["md_" + "x" * 40],
                                     ["md" + str(n) for n in range(129)]])
def test_invalid_expected_arrays(tmp_path, invalid):
    with pytest.raises(ValueError, match="expected_arrays"):
        profile(tmp_path, expected_arrays=invalid)


def test_missing_expected_only_after_complete_enumeration(tmp_path):
    config = profile(tmp_path, expected_arrays=["md0"])
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    assert rows(config, store) == {("source_up", ()): 0}
    (tmp_path / "block").mkdir()
    (tmp_path / "block/sda").mkdir()
    store.update("mdraid", collect(config), now=100)
    assert rows(config, store) == {("source_up", ()): 1, ("present", ("md0",)): 0}
    config = profile(tmp_path)
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    assert rows(config, store) == {("source_up", ()): 1}


def test_kernel_degraded_slots_with_no_failed_member_and_recovery_progress(tmp_path):
    array(tmp_path, "md127", state="active", degraded="1", sync_action="recover",
          sync_completed="64 / 256", members=[("nvme1n1p3", "writemostly,in_sync"), ("sdc3", "spare")])
    config = profile(tmp_path, expected_arrays=["md0"])
    store = SnapshotStore(config)
    result = collect(config)
    store.update("mdraid", result, now=100)
    assert rows(config, store) == {
        ("source_up", ()): 1, ("present", ("md0",)): 0, ("present", ("md127",)): 1,
        ("array_info", ("md127", "raid1", "active")): 1, ("degraded_disks", ("md127",)): 1,
        ("sync_action_info", ("recover", "md127")): 1, ("sync_completed_ratio", ("md127",)): .25,
        ("member_info", ("md127", "nvme1n1p3", "in_sync,writemostly")): 1,
        ("member_info", ("md127", "sdc3", "spare")): 1,
    }
    assert result.data["items"][0]["members"] == [
        {"device": "nvme1n1p3", "state": "in_sync,writemostly"}, {"device": "sdc3", "state": "spare"}]
    schema = json.loads(Path("schemas/inventory-v1.schema.json").read_text())
    view = store.view(now=101)
    jsonschema.validate(view, schema)
    del view["collectors"]["mdraid"]["data"]["items"][0]["members"][0]["device"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(view, schema)


@pytest.mark.parametrize("level,state,shown_level", [
    ("raid0", "clean", "raid0"), ("linear", "active", "linear"),
    ("raid1", "inactive", "raid1"), ("", "inactive", "unknown"), ("", "clear", "unknown"),
])
def test_arrays_without_redundancy_attributes(tmp_path, level, state, shown_level):
    array(tmp_path, "md_named", state=state, level=level)
    config = profile(tmp_path, expected_arrays=["md_named"])
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    assert rows(config, store) == {("source_up", ()): 1, ("present", ("md_named",)): 1,
                                   ("array_info", ("md_named", shown_level, state)): 1}


@pytest.mark.parametrize("action,progress", [("idle", "none"), ("resync", "delayed"), ("frozen", "none"),
                                             ("check", "none"), ("repair", "none"), ("reshape", "none")])
def test_zero_degraded_known_without_numeric_progress(tmp_path, action, progress):
    array(tmp_path, degraded="0", sync_action=action, sync_completed=progress)
    config = profile(tmp_path)
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    samples = rows(config, store)
    assert samples["degraded_disks", ("md0",)] == 0
    assert samples["sync_action_info", (action, "md0")] == 1
    assert ("sync_completed_ratio", ("md0",)) not in samples


@pytest.mark.parametrize("field,value", [
    ("degraded", None), ("degraded", "-1"), ("array_state", "secret\ntext"),
    ("sync_action", None), ("sync_completed", "9 / 8"), ("sync_completed", "1 / 0"),
    ("dev-sda1/state", None), ("dev-sda1/state", "12345" * 200),
])
def test_torn_or_invalid_scan_clears_previous_results(tmp_path, field, value):
    path = array(tmp_path, degraded="1", sync_action="recover", sync_completed="1 / 8",
                 members=[("sda1", "faulty")])
    config = profile(tmp_path, required=True, expected_arrays=["md0", "md1"])
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    assert store.ready(now=101)
    attribute = path / field
    if value is None:
        attribute.unlink()
    else:
        attribute.write_text(value)
    store.update("mdraid", collect(config), now=102)
    entry = store.view(now=103)["collectors"]["mdraid"]
    assert entry["last_success"] == 100 and entry["data"]["items"] == []
    assert not store.ready(now=103) and entry["stale"]
    assert rows(config, store, 103) == {("source_up", ()): 0}


def test_scheduler_expiry_and_failure_invalidate_inventory_between_runs(tmp_path):
    array(tmp_path, degraded="1", sync_action="idle", sync_completed="none")
    config = profile(tmp_path, interval=15, required=True)
    store = SnapshotStore(config)
    assert rows(config, store) == {("source_up", ()): 0}
    store.update("mdraid", collect(config), now=100)
    assert store.ready(now=129) and rows(config, store, 129)["degraded_disks", ("md0",)] == 1
    assert store.view(now=129)["snapshot_id"] != store.view(now=130)["snapshot_id"]
    assert store.view(now=130)["collectors"]["mdraid"]["data"] == {"source": "stale", "items": []}
    assert rows(config, store, 130) == {("source_up", ()): 0}
    store.update("mdraid", collect(config), now=134)
    store.fail("mdraid", "timeout", now=135)
    assert store.view(now=135)["collectors"]["mdraid"]["data"] == {"source": "collector_error", "items": []}
    assert not store.ready(now=135)
    assert rows(config, store, 135) == {("source_up", ()): 0}


def test_record_limit_rejects_incomplete_membership(tmp_path):
    array(tmp_path, degraded="0", sync_action="idle", sync_completed="none",
          members=[("sda", "in_sync"), ("sdb", "in_sync")])
    config = profile(tmp_path)
    config["limits"]["max_records"] = 1
    assert collect(config).data == {"source": "record_limit", "items": []}


def test_disappeared_array_symlink_cannot_prove_absence(tmp_path):
    block = tmp_path / "block"
    block.mkdir()
    (block / "md0").symlink_to("../devices/virtual/block/md0")
    config = profile(tmp_path, expected_arrays=["md0"])
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    assert rows(config, store) == {("source_up", ()): 0}
    assert store.view(now=100)["collectors"]["mdraid"]["data"]["items"] == []


def test_action_changed_during_sector_read_discards_progress(tmp_path, monkeypatch):
    from kolla_host_exporter.collectors import mdraid

    path = array(tmp_path, degraded="0", sync_action="check", sync_completed="10 / 20")
    real_attribute = mdraid._attribute

    def read_with_transition(attribute, limit):
        value = real_attribute(attribute, limit)
        if attribute.name == "sync_completed":
            (path / "sync_action").write_text("idle\n")
        return value

    monkeypatch.setattr(mdraid, "_attribute", read_with_transition)
    config = profile(tmp_path)
    store = SnapshotStore(config)
    store.update("mdraid", collect(config), now=100)
    samples = rows(config, store)
    assert samples["sync_action_info", ("idle", "md0")] == 1
    assert ("sync_completed_ratio", ("md0",)) not in samples
