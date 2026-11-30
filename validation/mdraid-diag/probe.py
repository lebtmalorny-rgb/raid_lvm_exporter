"""Exercise the shipped CLI and assert inventory and Prometheus output over guest loopback."""

import json
import os
from pathlib import Path
import sys
import time
from urllib.request import urlopen


MOUNT = "/srv/md-lab"
BASE = "http://127.0.0.1:9188"


def serve(profile):
    from kolla_host_exporter.cli import main

    config = {
        "http": {"inventory_enabled": True},
        "host": {"name": "qemu-mdraid"},
        "paths": {"sys": "/sys", "proc": "/proc"},
        "disk": {"consumers": [{"name": "volume", "mountpoint": MOUNT, "path": MOUNT + "/volume"}]},
        "collectors": {name: {"enabled": False, "required": False}
                       for name in ("system", "hardware", "packages", "processes")},
    }
    for name in ("mdraid", "disk"):
        config["collectors"][name] = {"enabled": True, "required": True, "interval": 2, "timeout": 2}
    config["collectors"]["mdraid"]["expected_arrays"] = [] if profile == "standalone" else ["md0"]
    path = Path("/run/host-exporter.json")
    path.write_text(json.dumps(config))
    path.chmod(0o644)
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
    sys.exit(main(["--config", str(path)]))


def get(path):
    with urlopen(BASE + path, timeout=4) as response:
        return response.read().decode()


def check(stage, view, metrics):
    from prometheus_client.parser import text_string_to_metric_families

    samples = [
        (sample.name.removeprefix("kolla_host_"), sample.labels, sample.value)
        for family in text_string_to_metric_families("\n".join(metrics))
        for sample in family.samples
    ]

    def values(name, **labels):
        return [v for metric, keys, v in samples if name == metric and labels.items() <= keys.items()]

    fields = view["collectors"]
    for name in ("disk", "mdraid"):
        assert fields[name]["status"] == "success" and not fields[name]["stale"], fields[name]
    disk, md = fields["disk"]["data"], fields["mdraid"]["data"]
    row, = disk["items"]
    assert md["source"] == "ok" and values("mdraid_source_up") == [1], md
    assert row["status"] == "mapped" and row["mountpoint"] == MOUNT, row
    assert values("disk_consumer_status", consumer="volume", status="mapped") == [1]
    present = stage not in ("standalone", "missing")
    assert row["arrays"] == (["md0"] if present else []), row
    assert values("disk_consumer_mdraid_info", array="md0") == ([1] if present else [])
    for device in row["devices"]:
        assert values("disk_consumer_info", consumer="volume", mountpoint=MOUNT, device=device) == [1]
    if not present:
        assert row["devices"] == ["sdc"] and not md["items"], (row, md)
        assert values("mdraid_present") == ([] if stage == "standalone" else [0])
        assert not values("mdraid_degraded_disks") and not values("mdraid_member_info")
        return
    array, = md["items"]
    assert array["array"] == "md0" and array["level"] == "raid1", array
    assert values("mdraid_present", array="md0") == [1]
    states = {m["device"]: set(m["state"].split(",")) for m in array["members"]}
    assert "in_sync" in states["sda"], states
    for m in array["members"]:
        assert values("mdraid_member_info", array="md0", device=m["device"], state=m["state"]) == [1]
    degraded = int(stage in ("faulty", "degraded", "recovering"))
    assert array["degraded_disks"] == degraded and values("mdraid_degraded_disks") == [degraded], array
    if stage == "recovering":
        assert array["sync_action"] == "recover" and 0 < array.get("sync_completed_ratio", 0) < 1, array
        assert values("mdraid_sync_completed_ratio", array="md0") == [array["sync_completed_ratio"]]
    else:
        assert array["sync_action"] == "idle" and not values("mdraid_sync_completed_ratio"), array
    assert values("mdraid_sync_action_info", action=array["sync_action"]) == [1]
    if stage == "degraded":
        assert set(states) == {"sda"} and row["devices"] == ["sda"], (states, row)
    else:
        assert set(states) == {"sda", "sdb"} and row["devices"] == ["sda", "sdb"], (states, row)
        if stage == "faulty":
            assert "faulty" in states["sdb"], states
        if stage in ("healthy", "recovered"):
            assert "in_sync" in states["sdb"], states


def observe(stage, pid):
    status = Path("/proc") / str(pid) / "status"
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            view = json.loads(get("/api/v1/inventory"))
            metrics = [line for line in get("/metrics").splitlines()
                       if line.startswith(("kolla_host_mdraid_", "kolla_host_disk_consumer_"))]
            after = json.loads(get("/api/v1/inventory"))
            assert view["snapshot_id"] == after["snapshot_id"], "collector updated during scrape"
            check(stage, view, metrics)
            uid = next(int(line.split()[2]) for line in status.read_text().splitlines() if line.startswith("Uid:"))
            assert uid == 65534, uid
            disks = {name: int(Path("/sys/block", name, "queue/rotational").read_text())
                     for name in ("sda", "sdb", "sdc")}
            assert all(value == 0 for value in disks.values()), disks
            record = {"stage": stage, "expected_arrays": [] if stage == "standalone" else ["md0"],
                      "mdraid": view["collectors"]["mdraid"]["data"], "disk": view["collectors"]["disk"]["data"],
                      "metrics": metrics, "kernel": os.uname().release, "exporter_uid": uid,
                      "mdstat": Path("/proc/mdstat").read_text().strip(), "rotational": disks}
            print("MDRAID_OBSERVATION " + json.dumps(record, separators=(",", ":")), flush=True)
            return
        except (AssertionError, IndexError, KeyError, OSError, ValueError) as exc:
            last = repr(exc)
            time.sleep(0.25)
    raise RuntimeError(f"{stage} failed: {last}")


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve(sys.argv[2])
    else:
        observe(sys.argv[2], int(sys.argv[3]))
