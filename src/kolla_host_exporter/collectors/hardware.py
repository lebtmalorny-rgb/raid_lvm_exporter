from pathlib import Path

from kolla_host_exporter.model import Result, Unsupported
from .common import read


def cpu_list(text):
    values = set()
    for part in text.split(","):
        if not part:
            continue
        ends = part.split("-")
        a, b = int(ends[0]), int(ends[-1])
        if a < 0 or b < a or b > 65535:
            raise ValueError("invalid_cpu_range")
        values.update(range(a, b + 1))
    return sorted(values)


def collect(config, previous=None):
    sys = Path(config["paths"]["sys"])
    online_path = sys / "devices/system/cpu/online"
    if not online_path.exists():
        raise Unsupported("cpu_topology_unavailable")
    online = cpu_list(read(online_path, config))
    data = {"online_cpus": online, "cpus": [], "numa": [], "dmi": {}}
    skipped = 0
    for cpu in online:
        top = sys / f"devices/system/cpu/cpu{cpu}/topology"
        try:
            if not (top / "core_id").exists():
                continue
            data["cpus"].append({"cpu": cpu,
                "socket": int(read(top / "physical_package_id", config)),
                "core": int(read(top / "core_id", config)),
                "siblings": cpu_list(read(top / "thread_siblings_list", config))})
        except (OSError, ValueError):
            skipped += 1
    for node in sorted((sys / "devices/system/node").glob("node[0-9]*")):
        try:
            data["numa"].append({"node": int(node.name[4:]), "cpus": cpu_list(read(node / "cpulist", config))})
        except (OSError, ValueError):
            skipped += 1
    for name in ("bios_vendor", "bios_version", "bios_date", "sys_vendor", "product_name",
                 "product_version", "board_vendor", "board_name", "chassis_type"):
        try:
            value = read(sys / "class/dmi/id" / name, config, optional=True)
            if value:
                data["dmi"][name] = value
        except PermissionError:
            skipped += 1
    return Result(data, partial=bool(skipped), skipped=skipped)
