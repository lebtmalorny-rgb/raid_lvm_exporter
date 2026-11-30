import json
import os
from pathlib import Path
import subprocess

def switch_to_nobody():
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)

command = ["/opt/kit/tools/acceptance.sh", "storage-inventory", "--consumer", "db=/srv/data/volumes", "--storcli", "/opt/vendor.sh"]
for mode in ["matched", "mismatch", "unavailable"]:
    if mode == "mismatch":
        path = Path("/opt/volumes.json")
        path.write_text(path.read_text().replace("5000000000000001", "5000000000000002"))
    elif mode == "unavailable":
        command[-1] = "/opt/uninstalled"
    r = subprocess.run(command, capture_output=True, text=True, preexec_fn=switch_to_nobody)
    print("STORCLI_LAB", mode, r.returncode, r.stderr[:400], r.stdout, flush=True)
    info = json.loads(r.stdout)
    assert r.returncode == int(mode != "matched")
    assert info["consumers"][0]["devices"] == ["sda"]
    assert info["consumers"][0]["storcli_volumes"] == ([{"device":"sda","controller":0,"vd":0}] if mode == "matched" else [])
    if mode != "unavailable":
        volume = info["storcli"]["items"][0]["volumes"][0]
        assert volume["state"] == "Dgrd" and volume["members"][0]["slot"] == 4
        assert bool(volume["linux_device"]) == (mode == "matched")
        assert "5000000000000001" not in r.stdout and "5000000000000002" not in r.stdout
    else:
        assert info["storcli"]["status"] == "unavailable"
print("STORCLI_LAB_PASS", flush=True)
