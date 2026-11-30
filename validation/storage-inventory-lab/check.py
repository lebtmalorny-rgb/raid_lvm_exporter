import json
import sys
from pathlib import Path

stage, exitcode, path = sys.argv[1:]
raw = Path(path).read_text()
report = json.loads(raw)
print("STORAGE_OBSERVATION " + json.dumps({"stage": stage, "uid": 65534, "gid": 65534, "exit": int(exitcode), "report": report}, separators=(",", ":")), flush=True)
assert exitcode == "0", exitcode
pci = report["pci_controllers"]
md = report["linux_md"]
blocks = report["block_devices"]
devices = {item["name"]: item for item in blocks["items"]}
cons, = report["consumers"]
assert cons["status"] == "mapped" and cons["name"] == "lab"
assert cons["path"] == "/srv/data/volumes" and cons["mountpoint"] == "/srv/data"
assert md["source"] == "ok"
assert pci["status"] == blocks["status"] == "ok"
if stage in ("healthy", "degraded"):
    array, = md["items"]
    assert array["array"] == "md0" and array["level"] == "raid1"
    expected_members = ["sda", "sdb"] if stage == "healthy" else ["sda"]
    assert array["degraded_disks"] == int(stage == "degraded")
    assert all("in_sync" in member["state"] for member in array["members"])
    assert [member["device"] for member in array["members"]] == expected_members
    assert devices["md0"]["backed_by"] == expected_members
    assert cons["arrays"] == ["md0"] and cons["devices"] == expected_members
else:
    assert cons["arrays"] == [] and md["items"] == []
    drive = "sdc" if stage == "standalone" else "sda"
    assert cons["devices"] == [drive] and devices[drive]["backed_by"] == []
    if stage == "megasas":
        controller = next(p for p in pci["items"] if p["address"] == "0000:00:03.0")
        assert controller["driver"] == "megaraid_sas"
        assert int(controller["class"], 16) >> 8 == 0x0104
        assert int(controller["vendor"], 16) == 0x1000 and int(controller["device"], 16) == 0x0079
        assert controller["physical_membership"] == "unknown"
        assert devices["sda"]["pci_controller"] == controller["address"]
        assert [name for name in devices if name.startswith("sd")] == ["sda"]
    else:
        assert devices["sdc"]["rotational"] == 0
print("STORAGE_PASS", stage, flush=True)
