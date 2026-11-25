import os
from pathlib import Path

import pytest

from kolla_host_exporter.collectors.disk import collect


@pytest.fixture
def host(tmp_path):
    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    (proc / "1").mkdir(parents=True)
    (sys / "dev/block").mkdir(parents=True)
    return {"paths": {"proc": str(proc), "sys": str(sys)}, "disk": {"consumers": []}}


def block(host, directory, devno, partition=None):
    sys = Path(host["paths"]["sys"])
    device = sys / "devices" / directory
    device.mkdir(parents=True, exist_ok=True)
    (device / "dev").write_text(devno + "\n")
    if partition is None:
        (device / "slaves").mkdir()
    else:
        (device / "partition").write_text(str(partition) + "\n")
    symlink(sys / "dev/block" / devno, device)
    return device


def symlink(link, target):
    link.symlink_to(os.path.relpath(target, link.parent))


def mounts(host, *records):
    path = Path(host["paths"]["proc"]) / "1/mountinfo"
    path.write_text("".join(record + "\n" for record in records))


def records(host, **consumers):
    host["disk"]["consumers"] = [{"name": name, "path": path} for name, path in consumers.items()]
    return collect(host).data["items"]


def test_compute_root_partition_backs_nova_and_similar_prefix(host):
    sata = "pci0000:00/ata1/host0/target0:0:0/0:0:0:0/block/sda"
    block(host, sata, "8:0")
    block(host, sata + "/sda1", "8:1", partition=1)
    mounts(host, "10 1 8:1 / / rw - ext4 /dev/root rw",
           "11 10 0:37 / /var/lib/nova-old rw - nfs4 server:/data rw")
    items = records(host, nova="/var/lib/nova/instances", os="/")
    assert [(item["name"], item["mountpoint"], item["devices"], item["status"]) for item in items] == [
        ("nova", "/", ["sda"], "mapped"), ("os", "/", ["sda"], "mapped")]


def test_expected_mountpoint_guards_dedicated_volume_on_unmount_and_recovery(host):
    block(host, "pci0000:00/block/sda", "8:0")
    block(host, "pci0000:00/block/sdb", "8:16")
    root = "10 1 8:0 / / rw - ext4 /dev/sda rw"
    volume = "11 10 8:16 / /srv/db rw - xfs /dev/sdb rw"
    host["disk"]["consumers"] = [
        {"name": "db", "path": "/srv/db/mysql", "mountpoint": "/srv/db"},
        {"name": "logs", "path": "/srv/db/log"}]
    mounts(host, root, volume)
    db, logs = collect(host).data["items"]
    assert db["devices"] == logs["devices"] == ["sdb"]
    mounts(host, root)
    db, logs = collect(host).data["items"]
    assert (db["mountpoint"], db["status"], db["devices"], db["controllers"]) == (
        "/", "unexpected_mountpoint", [], [])
    assert (logs["status"], logs["devices"]) == ("mapped", ["sda"])
    mounts(host, root, volume)
    db, = [item for item in collect(host).data["items"] if item["name"] == "db"]
    assert (db["mountpoint"], db["status"], db["devices"]) == ("/srv/db", "mapped", ["sdb"])


def test_control_lvm_volume_uses_nvme_namespace_across_partition_and_bind_mount(host):
    nvme = "pci0000:00/0000:00:04.0/nvme/nvme5/nvme3n2"
    device = block(host, nvme, "259:7")
    (device.parent / "transport").write_text("pcie\n")
    pv = block(host, nvme + "/nvme3n2p1", "259:8", partition=1)
    lv = block(host, "virtual/block/dm-2", "253:2")
    symlink(lv / "slaves/nvme3n2p1", pv)
    mounts(host, "10 1 0:13 / / rw - tmpfs tmpfs rw",
           r"20 10 253:2 /db /srv/kolla\040data rw shared:5 - xfs /dev/mapper/vg-db rw")
    item, = records(host, mariadb="/srv/kolla data/mariadb")
    assert (item["mountpoint"], item["devices"], item["status"]) == (
        "/srv/kolla data", ["nvme3n2"], "mapped")
    assert item["controllers"] == ["nvme5"]


@pytest.fixture
def nvme_head(host):
    devices = Path(host["paths"]["sys"]) / "devices"
    head = block(host, "virtual/nvme-subsystem/nvme-subsys3/nvme3n2", "259:9")
    (head / "nsid").write_text("23\n")
    controller = devices / "pci0000:00/0000:00:04.0/nvme/nvme5"
    hidden = controller / "nvme3c5n2"
    hidden.mkdir(parents=True)
    (hidden / "nsid").write_text("23\n")
    (controller / "transport").write_text("pcie\n")
    symlink(head.parent / "nvme5", controller)
    mounts(host, "10 1 259:9 / / rw - ext4 /dev/nvme3n2 rw")
    return head, hidden


def test_single_pcie_path_to_nvme_subsystem_head_uses_confirmed_controller(host, nvme_head):
    item, = records(host, os="/")
    assert (item["devices"], item["controllers"], item["status"]) == (["nvme3n2"], ["nvme5"], "mapped")


@pytest.mark.parametrize("case", ["nsid_mismatch", "second_controller", "remote_controller", "missing_path"])
def test_unconfirmed_nvme_subsystem_controller_yields_no_local_device(host, nvme_head, case):
    head, hidden = nvme_head
    if case == "nsid_mismatch":
        (hidden / "nsid").write_text("24\n")
    elif case == "second_controller":
        symlink(head.parent / "nvme2", hidden.parent.parent / "nvme2")
    elif case == "remote_controller":
        (hidden.parent / "transport").write_text("tcp\n")
    else:
        (hidden / "nsid").unlink()
    item, = records(host, os="/")
    assert item["devices"] == [] and item["controllers"] == [] and item["status"] != "mapped"


@pytest.mark.parametrize("fstype", ["nfs4", "overlay", "btrfs", "ceph"])
def test_unresolved_child_filesystem_never_falls_back_to_local_root(host, fstype):
    block(host, "pci0000:00/block/sda", "8:0")
    mounts(host, "10 1 8:0 / / rw - ext4 /dev/sda rw",
           f"20 10 8:0 / /var/lib/nova rw - {fstype} /dev/sda rw")
    item, = records(host, nova="/var/lib/nova/instances")
    assert (item["mountpoint"], item["devices"], item["status"]) == (
        "/var/lib/nova", [], "unsupported_fs")


def test_overmount_and_shadowed_nested_mount_are_ambiguous(host):
    block(host, "pci0000:00/block/sda", "8:0")
    header = "10 1 8:0 / / rw - ext4 /dev/sda rw"
    submount = "20 10 8:0 / /srv rw - xfs /dev/sda rw"
    mounts(host, header, submount, "30 20 8:0 / /srv rw - xfs /dev/sda rw")
    item, = records(host, db="/srv/mysql")
    assert (item["devices"], item["status"]) == ([], "ambiguous_mount")
    mounts(host, header, submount, "31 10 8:0 / /srv/mysql rw - xfs /dev/sda rw")
    item, = records(host, db="/srv/mysql")
    assert (item["devices"], item["status"]) == ([], "ambiguous_mount")


def test_stale_or_missing_devno_replaces_last_observed_mapping(host):
    device = block(host, "pci0000:00/block/sdb", "8:16")
    mounts(host, "10 1 8:16 / / rw - ext4 /dev/sda rw")
    item, = records(host, os="/")
    assert item["devices"] == ["sdb"]
    (device / "dev").write_text("8:0\n")
    assert collect(host, {"items": [item]}).data["items"][0]["devices"] == []
    (device / "dev").unlink()
    assert collect(host, {"items": [item]}).data["items"][0]["devices"] == []


def test_broken_or_cyclic_slave_never_emits_partial_membership(host):
    dm = block(host, "virtual/block/dm-0", "253:0")
    sata = block(host, "pci0000:00/block/sda", "8:0")
    symlink(dm / "slaves/sda", sata)
    link = dm / "slaves/dm-0"
    symlink(link, dm)
    mounts(host, "10 1 253:0 / / rw - xfs /dev/mapper/root rw")
    item, = records(host, db="/srv/mysql")
    assert item["devices"] == [] and item["status"] != "mapped"
    link.unlink()
    symlink(dm / "slaves/sdb", sata.parent / "sdb")
    item, = records(host, db="/srv/mysql")
    assert item["devices"] == [] and item["status"] != "mapped"


def test_mountinfo_access_failure_supersedes_previous_device(host, monkeypatch):
    block(host, "pci0000:00/block/sda", "8:0")
    mounts(host, "10 1 8:0 / / rw - xfs /dev/sda rw")
    item, = records(host, logs="/var/log")
    assert item["devices"] == ["sda"]
    original_open = Path.open

    def deny_pid1(path, *args, **kwargs):
        if path.name == "mountinfo":
            raise PermissionError()
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_pid1)
    result = collect(host, {"items": [item]})
    unknown, = result.data["items"]
    assert (unknown["status"], unknown["devices"]) == ("permission_denied", [])
    assert not result.partial  # SnapshotStore must replace the previous successful data.


def test_malformed_mountinfo_cannot_hide_a_more_specific_mount(host):
    block(host, "pci0000:00/block/sda", "8:0")
    mounts(host, "10 1 8:0 / / rw - xfs /dev/sda rw", "garbled line")
    item, = records(host, logs="/var/log")
    assert item["devices"] == [] and item["status"] != "mapped"


def test_oversized_mountinfo_cannot_hide_a_more_specific_mount(host):
    block(host, "pci0000:00/block/sda", "8:0")
    mounts(host, "10 1 8:0 / / rw - xfs /dev/sda rw",
           "11 10 0:37 / /var/log rw - nfs4 server:/logs rw")
    host["limits"] = {"max_file_bytes": 37}
    item, = records(host, logs="/var/log")
    assert (item["devices"], item["status"]) == ([], "source_size_limit")


def test_renamed_slave_link_cannot_assign_an_unrelated_disk(host):
    dm = block(host, "virtual/block/dm-0", "253:0")
    sata = block(host, "pci0000:00/block/sdb", "8:16")
    symlink(dm / "slaves/sda", sata)
    mounts(host, "10 1 253:0 / / rw - xfs /dev/mapper/root rw")
    item, = records(host, os="/")
    assert (item["devices"], item["status"]) == ([], "invalid_topology")


@pytest.mark.parametrize("fstype,options", [("xfs", "rw,logdev=/dev/sdb"),
                                           ("xfs", "rw,rtdev=/dev/sdb"),
                                           ("ext4", "rw,journal_dev=08:10")])
def test_external_filesystem_devices_do_not_get_single_disk_mapping(host, fstype, options):
    block(host, "pci0000:00/block/sda", "8:0")
    mounts(host, f"10 1 8:0 / / rw - {fstype} /dev/sda {options}")
    item, = records(host, os="/")
    assert item["devices"] == [] and item["status"] == "unsupported_fs"


@pytest.mark.parametrize("node", ["virtual/block/loop0", "pci0000:00/host3/rport-3:0-2/block/sda",
                                  "pci0000:00/host3/session2/block/sda"])
def test_virtual_disks_and_recognisable_remote_transports_have_no_local_mapping(host, node):
    block(host, node, "8:0")
    mounts(host, "10 1 8:0 / / rw - xfs /dev/sda rw")
    item, = records(host, os="/")
    assert (item["devices"], item["status"]) == ([], "unsupported_device")


def test_consumer_on_lvm_over_mdraid_tracks_array_and_current_members(host):
    md = block(host, "virtual/block/md127", "9:127")
    (md / "md").mkdir()
    lv = block(host, "virtual/block/dm-1", "253:1")
    symlink(lv / "slaves/md127", md)
    for disk, minor in [("sda", 0), ("sdb", 16)]:
        base = "pci0000:00/block/" + disk
        block(host, base, f"8:{minor}")
        part = block(host, base + "/" + disk + "1", f"8:{minor + 1}", partition=1)
        symlink(md / "slaves" / part.name, part)
    mounts(host, "10 1 253:1 / / rw - ext4 /dev/mapper/vg-db rw")
    row, = records(host, mariadb="/var/lib/mysql")
    assert row.get("arrays") == ["md127"]
    assert row["devices"] == ["sda", "sdb"]
    (md / "slaves/sdb1").unlink()
    row, = records(host, mariadb="/var/lib/mysql")
    assert (row["arrays"], row["devices"]) == (["md127"], ["sda"])
    symlink(md / "slaves/sdb1", md.parent / "missing")
    row, = records(host, mariadb="/var/lib/mysql")
    assert row["arrays"] == [] and row["status"] != "mapped"


def test_confirmed_array_with_unsupported_leaf_still_backs_service(host):
    md = block(host, "virtual/block/md0", "9:0")
    (md / "md").mkdir()
    leaf = block(host, "pci0000:00/virtio0/block/vda", "252:0")
    symlink(md / "slaves/vda", leaf)
    mounts(host, "10 1 9:0 / / rw - ext4 /dev/md0 rw")
    row, = records(host, nova="/var/lib/nova/instances")
    assert (row.get("arrays"), row["devices"], row["status"]) == (["md0"], [], "unsupported_device")


def test_partition_on_array_and_standalone_mount_keep_separate_bindings(host):
    md = block(host, "virtual/block/md0", "9:0")
    (md / "md").mkdir()
    block(host, "virtual/block/md0/md0p1", "259:0", partition=1)
    sda = block(host, "pci0000:00/block/sda", "8:0")
    symlink(md / "slaves/sda", sda)
    block(host, "pci0000:00/block/sdc", "8:32")
    mounts(host, "10 1 8:32 / / rw - ext4 /dev/sdc rw",
           "11 10 259:0 / /srv/db rw - xfs /dev/md0p1 rw")
    os_row, db_row = records(host, os="/", mariadb="/srv/db/mysql")
    assert (os_row["devices"], os_row["arrays"]) == (["sdc"], [])
    assert (db_row["devices"], db_row["arrays"]) == (["sda"], ["md0"])
