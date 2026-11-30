"""Read the real guest topology using the 0.6.0 readers and container mount metadata."""
import json
from pathlib import Path
import subprocess

from kolla_host_exporter.collectors import disk
from storage_inventory import inventory


def cmd(*args):
    return subprocess.check_output(args, text=True).strip()


def volume_path(container, destination):
    template = '{{range .Mounts}}{{if eq .Destination "' + destination + '"}}{{.Source}}{{end}}{{end}}'
    path = cmd("docker", "inspect", "--format", template, container)
    if not Path(path).is_absolute() or not Path(path).is_dir():
        raise ValueError("missing host mount for " + container)
    return path


if __name__ == "__main__":
    consumers = {"os": "/", "mariadb-data": volume_path("mariadb", "/var/lib/mysql"),
                 "nova-data": volume_path("nova_compute", "/var/lib/nova")}
    raw = inventory(Path("/sys"), Path("/proc"), consumers.items())
    config = {"paths": {"sys": "/sys", "proc": "/proc"}, "limits": {"max_records": 10000, "max_file_bytes": 16777216},
              "disk": {"consumers": [{"name": name, "path": path} for name, path in consumers.items()]}}
    devices = json.loads(cmd("lsblk", "-bdJ", "-o", "NAME,TYPE,SIZE,ROTA,MODEL"))["blockdevices"]
    pvs = json.loads(cmd("pvs", "--readonly", "--reportformat", "json", "-o", "vg_name,pv_name"))["report"][0]["pv"]
    print(json.dumps({"host": cmd("hostname"), "uuid": cmd("cat", "/sys/class/dmi/id/product_uuid"),
                      "at": raw["collected_at"], "inventory_status": raw["status"], "consumers": raw["consumers"],
                      "disk_collector": disk.collect(config).data["items"], "linux_md": raw["linux_md"],
                      "pci_controllers": raw["pci_controllers"], "pvs": pvs,
                      "disks": [d for d in devices if d["type"] == "disk"]}, indent=2))
