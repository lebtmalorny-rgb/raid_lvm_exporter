from pathlib import Path

from kolla_host_exporter.model import Result
from .common import read, os_release


def collect(config, previous=None):
    proc, etc = (Path(config["paths"][x]) for x in ("proc", "etc"))
    os_info = os_release(read(etc / "os-release", config))
    data = {"hostname": read(etc / "hostname", config),
            "kernel": read(proc / "sys/kernel/osrelease", config),
            "os_id": os_info.get("ID", ""), "os_version": os_info.get("VERSION_ID", ""),
            "os_name": os_info.get("PRETTY_NAME", os_info.get("NAME", ""))}
    if not all(data[x] for x in ("hostname", "kernel", "os_id")):
        raise ValueError("missing_system_identity")
    for key, path in [("machine_id", etc / "machine-id"),
                      ("boot_id", proc / "sys/kernel/random/boot_id")]:
        try:
            data[key] = read(path, config, optional=True)
        except PermissionError:
            data[key] = ""
    for line in read(proc / "stat", config).splitlines():
        if line.startswith("btime "):
            data["boot_time_seconds"] = int(line.split()[1])
    return Result(data)
