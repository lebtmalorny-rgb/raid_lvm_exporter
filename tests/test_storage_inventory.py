import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/acceptance.sh"
sys.path.insert(0, str(ROOT / "tools"))
import storage_inventory


def test_wrapper_dispatches_without_virtualenv(tmp_path):
    result = subprocess.run([TOOL, "storage-inventory", "--help"], cwd=tmp_path,
                            env={**os.environ, "PYTHON": sys.executable}, capture_output=True, text=True)
    assert result.returncode == 0
    assert "storage-inventory" in result.stdout and "--consumer" in result.stdout


@pytest.fixture
def host(tmp_path):
    sysfs = tmp_path / "sys"
    proc = tmp_path / "proc"
    path = tmp_path / "database"
    for directory in (sysfs / "bus/pci/devices", sysfs / "devices", sysfs / "class/block",
                      sysfs / "block", proc / "self", path):
        directory.mkdir(parents=True)
    dev = path.stat().st_dev
    number = f"{os.major(dev)}:{os.minor(dev)}"
    (proc / "self/mountinfo").write_text(f"1 0 {number} / / rw - ext4 /dev/root rw\n")
    return sysfs, proc, path, number


def controller(sysfs, address, pci_class, driver):
    node = sysfs / "devices/pci0000:00" / address
    node.mkdir(parents=True)
    (sysfs / "bus/pci/devices" / address).symlink_to(node)
    for attr, value in {"class": pci_class, "vendor": "0x1000", "device": "0x0060",
                        "subsystem_vendor": "0x1028", "subsystem_device": "0x1f00"}.items():
        (node / attr).write_text(value + "\n")
    if driver:
        target = sysfs / "bus/pci/drivers" / driver
        target.mkdir(parents=True, exist_ok=True)
        (node / "driver").symlink_to(target)
    return node


def block(sysfs, parent, name, number, partition=False):
    node = parent / name
    node.mkdir(parents=True)
    (sysfs / "class/block" / name).symlink_to(node)
    (node / "dev").write_text(number)
    if partition:
        (node / "partition").write_text("1")
    else:
        (sysfs / "block" / name).symlink_to(node)
        (node / "slaves").mkdir()
        (node / "queue").mkdir()
        (node / "queue/rotational").write_text("0")
    return node


def report(host, *extra):
    sysfs, proc, path, _ = host
    return storage_inventory.inventory(sysfs, proc, [("db", str(path)), *extra])


def indexed(section, key):
    return {item[key]: item for item in section["items"]}


def test_mixed_raid_controller_and_independent_ssd(host):
    sysfs, proc, path, number = host
    nvme = controller(sysfs, "0000:01:00.0", "0x010802", "nvme")
    raid = controller(sysfs, "0000:03:00.0", "0x010400", "megaraid_sas")
    nvmedisk = block(sysfs, nvme / "nvme/nvme0", "nvme0n1", "259:0")
    block(sysfs, nvmedisk, "nvme0n1p1", number, partition=True)
    block(sysfs, raid / "host1/target1:0:0/block", "sda", "8:0")
    r = report(host)
    assert r["status"] == "ok" and r["schema_version"] == 1
    assert r["linux_md"] == {"source": "ok", "items": []}
    pci = indexed(r["pci_controllers"], "address")
    assert pci[raid.name]["physical_membership"] == "unknown"
    assert pci[raid.name]["driver"] == "megaraid_sas"
    assert pci[raid.name]["class"] == "0x010400"
    assert "physical_membership" not in pci[nvme.name]
    disks = indexed(r["block_devices"], "name")
    assert disks["nvme0n1"]["pci_controller"] == nvme.name
    assert disks["sda"]["pci_controller"] == raid.name
    assert disks["nvme0n1"]["rotational"] == 0
    assert disks["nvme0n1p1"]["backed_by"] == ["nvme0n1"]
    row, = r["consumers"]
    assert (row["mountpoint"], row["block_device"], row["devices"], row["arrays"]) == (
        "/", "nvme0n1p1", ["nvme0n1"], [])
    assert "serial" not in json.dumps(r)


def test_md_and_dm_report_full_chain(host):
    sysfs, proc, path, number = host
    parent = sysfs / "devices/virtual/block"
    md = block(sysfs, parent, "md0", "9:0")
    disk = block(sysfs, sysfs / "devices/platform/scsi/block", "sdb", "8:16")
    (md / "slaves/sdb").symlink_to(disk)
    status = md / "md"
    (status / "dev-sdb").mkdir(parents=True)
    for attr, value in {"level":"raid1", "array_state":"clean", "sync_action":"idle",
                        "degraded":"1", "dev-sdb/state":"in_sync"}.items():
        (status / attr).write_text(value + "\n")
    lv = block(sysfs, parent, "dm-0", number)
    (lv / "dm").mkdir()
    (lv / "dm/name").write_text("vg-database")
    (lv / "slaves/md0").symlink_to(md)
    r = report(host)
    assert r["status"] == "ok"
    row, = r["consumers"]
    assert (row["block_device"], row["arrays"], row["devices"]) == ("dm-0", ["md0"], ["sdb"])
    assert r["linux_md"]["items"][0]["degraded_disks"] == 1
    assert indexed(r["block_devices"], "name")["dm-0"]["dm_name"] == "vg-database"


def test_unknown_pci_source_and_missing_consumer_keep_other_observations(host):
    sysfs, proc, path, number = host
    block(sysfs, sysfs / "devices/platform/scsi/block", "sda", number)
    (sysfs / "bus/pci/devices").rmdir()
    r = report(host, ("nova", str(path / "absent")))
    assert r["status"] == "partial"
    assert r["pci_controllers"]["status"] != "ok"
    assert r["block_devices"]["status"] == "ok"
    assert r["consumers"][0]["devices"] == ["sda"]
    assert r["consumers"][1]["status"] == "path_missing"
    assert r["consumers"][1]["devices"] == []


@pytest.mark.parametrize("fault", ["cycle", "broken_slave", "bad_devno", "unsupported_fs"])
def test_unproven_binding_never_exports_backing_devices(host, fault):
    sysfs, proc, path, number = host
    node = block(sysfs, sysfs / "devices/virtual/block", "dm-0", number)
    if fault == "cycle":
        (node / "slaves/dm-0").symlink_to(node)
    elif fault == "broken_slave":
        (node / "slaves/sdb").symlink_to(node.parent / "sdb")
    elif fault == "bad_devno":
        (node / "dev").write_text("253:99")
    else:
        (proc / "self/mountinfo").write_text(f"1 0 {number} / / rw - btrfs /dev/root rw\n")
    r = report(host)
    row, = r["consumers"]
    assert r["status"] == "partial" and row["status"] != "mapped"
    assert row["devices"] == row["arrays"] == []


def test_cli_rejects_duplicate_or_relative_consumers():
    for args in (["--consumer", "db=x"], ["--consumer", "db=/", "--consumer", "db=/srv"]):
        result = subprocess.run([TOOL, "storage-inventory", *args], capture_output=True, text=True,
                                env={**os.environ, "PYTHON": sys.executable})
        assert result.returncode == 2 and not result.stdout
        assert "supply each consumer once" in result.stderr


@pytest.mark.parametrize("pci_class,driver,candidate", [
    ("0x010400", None, True), ("0x010700", "smartpqi", True), ("0x010601", "ahci", False),
])
def test_controller_presence_alone_does_not_imply_disk_members_or_health(host, pci_class, driver, candidate):
    sysfs, _, _, number = host
    ctrl = controller(sysfs, "0000:42:00.0", pci_class, driver)
    block(sysfs, sysfs / "devices/platform/other/block", "sda", number)
    r = report(host)
    row, = r["pci_controllers"]["items"]
    assert row["address"] == ctrl.name and row["driver"] == driver
    assert row.get("physical_membership") == ("unknown" if candidate else None)
    assert "members" not in row and "health" not in row
    assert r["block_devices"]["items"][0]["pci_controller"] is None


def test_an_unreadable_md_array_and_an_empty_md_scan_are_distinct(host):
    sysfs, _, _, number = host
    block(sysfs, sysfs / "devices/platform/scsi/block", "sda", number)
    (sysfs / "block/md0").symlink_to("../devices/virtual/block/md0")
    r = report(host)
    assert r["status"] == "partial" and r["linux_md"]["source"] != "ok"
    assert r["consumers"][0]["devices"] == ["sda"]


def test_mount_change_and_overmount_do_not_map_a_service_to_a_disk(host):
    sysfs, proc, path, number = host
    block(sysfs, sysfs / "devices/platform/block", "sda", number)
    mountinfo = proc / "self/mountinfo"
    mountinfo.write_text("1 0 8:77 / / rw - ext4 /dev/old rw\n")
    assert report(host)["consumers"][0]["status"] == "mount_changed"
    mountinfo.write_text(f"1 0 {number} / / rw - ext4 /dev/sda rw\n2 1 {number} / / rw - ext4 /dev/sda rw\n")
    row, = report(host)["consumers"]
    assert row["status"] == "ambiguous_mount" and not row["devices"]
