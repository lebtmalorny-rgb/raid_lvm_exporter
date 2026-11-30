import copy
import json
from pathlib import Path
import subprocess

controller_file = Path("/opt/controllers.json")
volume_file = Path("/opt/volumes.json")
controller_template = json.loads(controller_file.read_bytes())
volume_template = json.loads(volume_file.read_bytes())
status = Path("/run/kolla-megaraid/status.json")
status.parent.mkdir(mode=0o755)
command = ["/usr/bin/python3.11", "-I", "-B", "/opt/kit/tools/megaraid_snapshot.py",
           "--consumer", "mariadb=/srv/data/volumes", "--storcli", "/opt/vendor.sh"]
for stage in ("healthy", "degraded", "offline", "loss", "recovered"):
    controller = copy.deepcopy(controller_template)
    volume = copy.deepcopy(volume_template)
    c = controller["Controllers"][0]["Response Data"]
    v = volume["Controllers"][0]["Response Data"]
    state = {"degraded":"Dgrd", "offline":"OfLn"}.get(stage, "Optl")
    c["VD LIST"][0]["State"] = v["/c0/v0"][0]["State"] = state
    if stage != "degraded":
        second = {**c["PD LIST"][0], "EID:Slt":"32:5", "DID":8}
        c["Physical Drives"] = 2
        c["PD LIST"].append(second)
        v["PDs for VD 0"].append(second)
    if stage == "offline":
        v["PDs for VD 0"] = []
        del v["VD0 Properties"]["SCSI NAA Id"]
    controller_file.write_text(json.dumps(controller))
    volume_file.write_text(json.dumps(volume))
    argv = command if stage != "loss" else command[:-1] + ["/opt/absent"]
    run = subprocess.run(argv, capture_output=True, text=True)
    print("PRODUCER", stage, run.returncode, run.stderr[:520], flush=True)
    snapshot = json.loads(status.read_bytes())
    expected = {"offline":"partial","loss":"error"}.get(stage, "ok")
    assert snapshot["source"] == expected, snapshot
    assert snapshot["last_success_at"] > 0
    if stage != "loss":
        vd, = snapshot["volumes"]
        assert vd["state"] == {"offline":"offline","degraded":"degraded"}.get(stage,"optimal"), vd
        assert vd["consumers"] == ([] if stage == "offline" else ["mariadb"])
        assert len(vd["members"]) == {"offline":0, "degraded":1}.get(stage,2)
    else:
        assert snapshot["volumes"] == []
    print("MEGARAID_SNAPSHOT " + json.dumps({"stage":stage,"snapshot":snapshot},separators=(",",":")),flush=True)
print("MEGARAID_READER_PASS", flush=True)
