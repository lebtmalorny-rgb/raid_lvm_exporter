from copy import deepcopy
import json
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families

import yaml

from kolla_host_exporter.config import validate
from kolla_host_exporter.metrics import render
from kolla_host_exporter.model import Result
from kolla_host_exporter.scheduler import SnapshotStore


PROFILE = {
    "host": {"name": "control-a"},
    "collectors": {"disk": {"enabled": True}},
    "disk": {
        "expected": [{"model_name": "Example SSD", "serial_number": "SN1"}],
        "consumers": [{"name": "mariadb", "path": "/srv/db"}],
    },
}


def samples(config, store, at=100):
    payload = render(config, store.view(now=at)).decode()
    return [(s.name, s.labels, s.value) for family in text_string_to_metric_families(payload)
            for s in family.samples if s.name.startswith("kolla_host_disk_")]


def test_default_and_disabled_profiles_export_no_disk_series():
    for data in [{}, {"disk": PROFILE["disk"]}]:
        config = validate(data)
        assert not config["collectors"]["disk"]["enabled"]
        assert not samples(config, SnapshotStore(config))


def test_disk_expectations_survive_collector_errors_but_cached_mappings_do_not():
    config = validate(PROFILE)
    store = SnapshotStore(config)
    expected = ("kolla_host_disk_expected_info",
                {"host": "control-a", "model_name": "Example SSD", "serial_number": "SN1"}, 1)
    assert expected in samples(config, store)
    store.update("disk", Result({"items": [{"name": "mariadb", "mountpoint": "/srv",
                 "devices": ["nvme0n1", "nvme0n2"], "controllers": ["nvme7"],
                 "status": "mapped"}]}), now=100)
    before = samples(config, store)
    devices = [labels["device"] for name, labels, value in before
               if name == "kolla_host_disk_consumer_info" and labels["consumer"] == "mariadb"
               and labels["mountpoint"] == "/srv" and value == 1]
    assert sorted(devices) == ["nvme0n1", "nvme0n2", "nvme7"]
    assert expected in before
    stale = samples(config, store, at=1000)
    assert expected in stale
    assert not any(name == "kolla_host_disk_consumer_info" for name, _, _ in stale)
    store.fail("disk", "io", now=101)
    after = samples(config, store, at=102)
    assert expected in after
    assert not any(name == "kolla_host_disk_consumer_info" for name, _, _ in after)


def test_unknown_topology_emits_reason_without_device_mapping():
    config = validate(PROFILE)
    store = SnapshotStore(config)
    store.update("disk", Result({"items": [{"name": "mariadb", "mountpoint": "/",
                 "devices": [], "status": "unsupported_fs"}]}), now=100)
    rows = samples(config, store)
    assert ("kolla_host_disk_consumer_status", {"host": "control-a", "consumer": "mariadb",
            "status": "unsupported_fs"}, 1) in rows
    assert not any(name == "kolla_host_disk_consumer_info" for name, _, _ in rows)


@pytest.mark.parametrize("key,values", [
    ("expected", [{"model_name": "A", "serial_number": ""}]),
    ("expected", [{"model_name": "A", "serial_number": " X "}]),
    ("expected", [{"model_name": "A", "serial_number": "X"}] * 2),
    ("expected", [{"model_name": "A", "serial_number": "X", "wrong_key": 1}]),
    ("consumers", [{"name": "db", "path": "srv/db"}]),
    ("consumers", [{"name": "db", "path": "/srv/../db"}]),
    ("consumers", [{"name": "db", "path": "/srv/db", "mountpoint": "/srv/database"}]),
    ("consumers", [{"name": "db", "path": "/srv/db", "mountpoint": "/srv/.."}]),
    ("consumers", [{"name": "db", "path": "/a"}, {"name": "db", "path": "/b"}]),
    ("consumers", [{"name": "x" + str(i), "path": "/x"} for i in range(129)]),
])
def test_invalid_disk_profile(key, values):
    data = deepcopy(PROFILE)
    data["disk"][key] = values
    with pytest.raises(ValueError, match="disk"):
        validate(data)


def test_expected_mountpoint_can_be_root_or_parent_directory():
    data = deepcopy(PROFILE)
    for mountpoint in ("/", "/srv", "/srv/db"):
        data["disk"]["consumers"][0]["mountpoint"] = mountpoint
        assert validate(data)["disk"]["consumers"][0]["mountpoint"] == mountpoint


def test_enabled_disk_profile_requires_inventory_hostname():
    data = deepcopy(PROFILE)
    del data["host"]
    with pytest.raises(ValueError, match="host.name"):
        validate(data)


def test_shipped_profiles_and_host_dashboard():
    root = Path(__file__).resolve().parents[1]
    for role, workload in [("compute", "nova-instances"), ("control", "mariadb")]:
        data = yaml.safe_load((root / f"examples/disk-{role}.yml").read_text())
        config = validate({**data, "host": {"name": role + "-a"}})
        assert workload in {row["name"] for row in config["disk"]["consumers"]}
        assert config["collectors"]["disk"]["enabled"]
        assert len(config["disk"]["expected"]) == 1
    dashboard = json.loads((root / "monitoring/host-overview.json").read_text())
    exprs = [target["expr"] for panel in dashboard["panels"] for target in panel.get("targets", [])]
    for series in ("kolla_host_disk_expected_info", "kolla_host_disk_consumer_info",
                   "kolla_host_disk_consumer_status", "smartctl_device_percentage_used",
                   "smartctl_device_media_errors", "smartctl_device_available_spare"):
        assert any(series in expr and 'host="$host"' in expr for expr in exprs)


@pytest.mark.parametrize("status", ["mapped", "unsupported_device"])
def test_mdraid_consumer_binding_expires_with_disk_observation(status):
    config = validate(PROFILE)
    store = SnapshotStore(config)
    store.update("disk", Result({"items": [{"name": "mariadb", "mountpoint": "/srv",
                 "devices": ["sda"] if status == "mapped" else [], "arrays": ["md0"],
                 "status": status}]}), now=100)
    binding = ("kolla_host_disk_consumer_mdraid_info",
               {"host": "control-a", "consumer": "mariadb", "mountpoint": "/srv", "array": "md0"}, 1)
    assert binding in samples(config, store)
    assert binding not in samples(config, store, at=1000)
    store.fail("disk", "io", now=101)
    assert binding not in samples(config, store, at=102)
