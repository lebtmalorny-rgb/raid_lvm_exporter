import copy
import json
import os
import subprocess
import sys

import pytest

from test_storage_inventory import ROOT, TOOL, block, controller, host, report, storage_inventory


NAA = "60000000000000000000000000000002"
ADDR = "0000:03:00.0"


def vendor_report():
    return {"status": "ok", "errors": [], "items": [
        {"controller": 0, "pci_address": ADDR, "volumes": [
            {"vd": 2, "dg": 0, "raid": "RAID1", "state": "Dgrd", "naa": NAA,
             "members": [{"enclosure": 32, "slot": 4, "state": "Onln"}]}]}]}


@pytest.fixture
def raid_host(host):
    sysfs, _, _, number = host
    card = controller(sysfs, ADDR, "0x010400", "megaraid_sas")
    dev = block(sysfs, card / "host0/target0:0:0/block", "sda", number)
    (dev / "device").mkdir()
    (dev / "device/wwid").write_text("naa." + NAA + "\n")
    return host, card, dev


def attach(host, vendor):
    r = report(host)
    storage_inventory.attach_storcli(r, host[0], vendor)
    return r


def test_verified_volume_and_consumer_ref_share_the_same_device(raid_host):
    host, _, _ = raid_host
    data = attach(host, vendor_report())
    assert data["status"] == data["storcli"]["status"] == "ok"
    assert data["pci_controllers"]["items"][0]["physical_membership"] == "reported"
    volume, = data["storcli"]["items"][0]["volumes"]
    assert (volume["linux_device"], volume["linux_binding"]) == ("sda", "matched")
    assert volume["members"][0]["slot"] == 4
    assert data["consumers"][0]["storcli_volumes"] == [{"device": "sda", "controller": 0, "vd": 2}]
    assert NAA not in json.dumps(data)


@pytest.mark.parametrize("case", ["t10", "wrong_naa", "missing_wwid", "other_controller",
                                  "wrong_driver", "duplicate_linux", "duplicate_volume", "partial"])
def test_no_cross_host_or_ambiguous_volume_attribution(raid_host, case):
    host, card, disk = raid_host
    sysfs = host[0]
    wwid = disk / "device/wwid"
    vendor = vendor_report()
    if case == "t10":
        wwid.write_text("t10." + NAA)
    elif case == "wrong_naa":
        wwid.write_text("naa." + "6" + "1" * 31)
    elif case == "missing_wwid":
        wwid.unlink()
    elif case == "other_controller":
        vendor["items"][0]["pci_address"] = "0000:04:00.0"
    elif case == "wrong_driver":
        (card / "driver").unlink()
    elif case == "duplicate_linux":
        another = block(sysfs, card / "host0/target0:1:0/block", "sdb", "8:16")
        (another / "device").mkdir()
        (another / "device/wwid").write_text(wwid.read_text())
    elif case == "duplicate_volume":
        other = copy.deepcopy(vendor["items"][0]["volumes"][0])
        other["vd"] = 3
        vendor["items"][0]["volumes"].append(other)
    elif case == "partial":
        vendor.update(status="partial", errors=[{"reason": "inconsistent_snapshot"}])
    result = attach(host, vendor)
    assert result["status"] == "partial"
    assert all(v["linux_device"] is None for v in result["storcli"]["items"][0]["volumes"])
    assert not result["consumers"][0].get("storcli_volumes")
    assert NAA not in json.dumps(result)


def test_offline_command_is_available_without_virtualenv_or_linux():
    proc = subprocess.run([TOOL, "storcli-report", "--help"], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "PYTHON": sys.executable})
    assert proc.returncode == 0 and "VOLUMES" in proc.stdout and "CONTROLLERS" in proc.stdout


def test_saved_reports_show_degradation_without_claiming_a_local_device(tmp_path):
    example = ROOT / "examples/storcli"
    args = [str(TOOL), "storcli-report", example / "controllers.json", example / "volumes.json"]
    result = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True,
                            env={**os.environ, "PYTHON": sys.executable})
    assert result.returncode == 0, (result.stdout, result.stderr)
    c, = json.loads(result.stdout)["items"]
    assert c["pci_address"] == "0000:00:03.0"
    v, = c["volumes"]
    assert v["state"] == "Dgrd" and v["members"][0]["slot"] == 4
    assert "linux_device" not in v and "naa" not in v and "5000000000000001" not in result.stdout
    args[-1] = tmp_path / "missing.json"
    missing = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True,
                             env={**os.environ, "PYTHON": sys.executable})
    assert missing.returncode == 1 and json.loads(missing.stdout)["errors"][0]["reason"] == "not_found"


def test_command_error_keeps_linux_observations(raid_host, monkeypatch, capsys):
    host, _, _ = raid_host
    linux = report(host)
    monkeypatch.setattr(storage_inventory, "inventory", lambda *args: linux)
    monkeypatch.setattr(storage_inventory.sys, "platform", "linux")
    rc = storage_inventory.main(["--storcli", str(host[0] / "not-installed")])
    result = json.loads(capsys.readouterr().out)
    assert rc == 1 and result["status"] == "partial"
    assert result["storcli"]["status"] != "ok"
    assert result["pci_controllers"]["items"][0]["physical_membership"] == "unknown"
    assert result["consumers"][0]["devices"] == ["sda"]


def test_unreported_card_explains_partial_result(raid_host):
    host, _, _ = raid_host
    result = attach(host, {"status": "ok", "errors": [], "items": []})
    assert result["status"] == "partial"
    assert result["storcli"]["unreported_pci_controllers"] == [ADDR]
    assert result["pci_controllers"]["items"][0]["physical_membership"] == "unknown"


def test_no_volume_links_for_standalone_ssd_consumer(raid_host):
    host, _, _ = raid_host
    sysfs = host[0]
    nvme = controller(sysfs, "0000:01:00.0", "0x010802", "nvme")
    block(sysfs, nvme / "nvme/nvme0", "nvme0n1", "259:1")
    data = report(host)
    data["consumers"].append({"name": "nova", "status": "mapped", "devices": ["nvme0n1"]})
    storage_inventory.attach_storcli(data, sysfs, vendor_report())
    assert data["status"] == "ok" and data["consumers"][1]["storcli_volumes"] == []
    assert data["consumers"][0]["storcli_volumes"][0]["device"] == "sda"
