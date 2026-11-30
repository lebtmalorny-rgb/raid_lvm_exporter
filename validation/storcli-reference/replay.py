import json
from pathlib import Path
import os
import subprocess
import sys

tool = Path(sys.argv[1]).resolve()
data = Path(__file__).resolve().parent
cli = [str(tool), "storcli-report"]
for name, controller, volumes, ok, count in (
    ("published", "c0", "all", True, 12),
    ("different_snapshot", "c0", "all_NOv228", False, None),
):
    a = data / ("scality-controllers-" + controller + ".json")
    b = data / ("scality-logicalvolumes-show-" + volumes + ".json")
    result = subprocess.run(cli + [a, b], cwd=data, capture_output=True, text=True, check=False)
    assert result.returncode == int(not ok), (result.returncode, result.stderr, result.stdout[:1800])
    report = json.loads(result.stdout)
    assert report["status"] == ("ok" if ok else "partial"), report["errors"]
    raw = json.loads(b.read_text())["Controllers"][0]["Response Data"]
    for key, props in raw.items():
        if key.endswith(" Properties") and props.get("SCSI NAA Id"):
            assert props["SCSI NAA Id"].lower() not in result.stdout.lower()
    if count:
        card, = report["items"]
        assert card["controller"] == 0 and card["pci_address"] == "0000:c1:00.0"
        assert len(card["volumes"]) == count
        for v in card["volumes"]:
            assert v["raid"] == "RAID0" and v["state"] == "Optl" and len(v["members"]) == 1
            assert "linux_device" not in v
            member, = v["members"]
            assert member["state"] == "Onln" and member["enclosure"] == 251
            raw_member, = raw["PDs for VD %s" % v["vd"]]
            assert raw_member["EID:Slt"] == "251:%d" % member["slot"]
    (data / ("verified-" + name + ".json")).write_text(result.stdout)
    print("PASS", name, report["status"], count, "virtual drives" if count else "mismatched snapshots")
