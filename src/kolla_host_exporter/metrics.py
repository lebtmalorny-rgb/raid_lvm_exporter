"""Prometheus rendering only reads the supplied immutable snapshot."""

from collections import Counter

from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily, CounterMetricFamily

from . import __version__


def render(config, snapshot):
    entries = snapshot["collectors"]
    host = config["host"]["name"] or entries["system"]["data"].get("hostname", "unknown")
    metrics = []

    def metric(name, help, rows, labels=(), counter=False):
        cls = CounterMetricFamily if counter else GaugeMetricFamily
        family = cls("kolla_host_" + name, help, labels=["host"] + list(labels))
        for values, value in rows:
            family.add_metric([host] + [str(x) for x in values], value)
        metrics.append(family)

    metric("exporter_build_info", "Exporter package version", [([__version__], 1)], ["version"])
    targets = [(key.removesuffix("_instance"), val) for key, val in config["host"].items()
               if key.endswith("_instance") and val]
    if config["host"]["nova_name"]:
        targets.append(("nova", config["host"]["nova_name"]))
    metric("target_info", "Explicit source target or Nova hostname mapping", [(t, 1) for t in targets], ["source", "target"])
    fields = {"enabled": "enabled", "required": "required", "supported": "supported", "stale": "stale",
              "duration_seconds": "duration_seconds", "last_success_timestamp_seconds": "last_success",
              "snapshot_age_seconds": "age_seconds", "skipped": "skipped", "runs_total": "runs", "errors_total": "errors"}
    for name, field in fields.items():
        metric("collector_" + name, "Collector " + name.replace("_", " "),
               [([key], float(e[field])) for key, e in entries.items() if e[field] is not None],
               ["collector"], counter=name.endswith("_total"))
    metric("collector_success", "Last collector attempt completed fully",
           [([key], int(e["status"] == "success")) for key, e in entries.items()], ["collector"])
    for name, e in entries.items():
        if not e["enabled"] or e["stale"] or not e["last_success"]:
            continue
        d = e["data"]
        if name == "system":
            metric("info", "Host operating system identity",
                [([d.get(k, "") for k in ("hostname", "os_id", "os_version", "kernel")], 1)],
                ["nodename", "os_id", "os_version", "kernel"])
            if "boot_time_seconds" in d:
                metric("boot_time_seconds", "Host boot time in Unix seconds", [([], d["boot_time_seconds"])])
        elif name == "packages":
            metric("packages_total", "Number of installed packages", [([d.get("manager", "unknown")], d.get("total", 0))], ["manager"])
            allow = config["collectors"]["packages"]["allowlist"]
            metric("package_info", "Allowlisted installed package version",
                [([p["name"], p["version"], p["architecture"]], 1) for p in d.get("items", []) if p["name"] in allow],
                ["name", "version", "architecture"])
        elif name == "processes":
            metric("processes", "Number of host processes", [([], d.get("total", 0))])
            for key in ("processes", "threads", "rss_bytes", "virtual_bytes", "cpu_ratio"):
                metric("process_group_" + key, "Process group " + key,
                       [([g["name"]], g[key]) for g in d.get("groups", [])], ["group"])
        elif name == "containers":
            counts = Counter(p["state"] for p in d.get("items", []))
            states = ("created", "restarting", "running", "removing", "paused", "exited", "dead", "unknown")
            metric("containers", "Container count including stopped containers", [([s], counts[s]) for s in states], ["state"])
            # Runtime names are unique; suppress duplicates rather than duplicate time series.
            names = {p["name"]: p["state"] for p in d.get("items", [])}
            metric("container_state", "Container current state", [([n, s], 1) for n, s in names.items()], ["name", "state"])
        elif name == "hardware":
            metric("cpu_online", "Online host CPUs", [([], len(d.get("online_cpus", [])))])
            metric("numa_cpus", "CPUs per NUMA node", [([n["node"]], len(n["cpus"])) for n in d.get("numa", [])], ["node"])
            if d.get("dmi"):
                metric("dmi_info", "Available DMI summary", [([d["dmi"].get(k, "") for k in
                    ("sys_vendor", "product_name", "bios_vendor", "bios_version")], 1)],
                    ["vendor", "product", "bios_vendor", "bios_version"])

    from .network_metrics import emit_network_metrics
    emit_network_metrics(metric, config, entries, snapshot['generated_at'])
    if config["collectors"]["disk"]["enabled"]:
        from .disk_metrics import emit_disk_metrics
        emit_disk_metrics(metric, config["disk"], entries["disk"])
    if config["collectors"]["mdraid"]["enabled"]:
        from .mdraid_metrics import emit_mdraid_metrics
        emit_mdraid_metrics(metric, entries["mdraid"], config["collectors"]["mdraid"]["expected_arrays"])
    if config["collectors"]["megaraid"]["enabled"]:
        from .megaraid_metrics import emit_megaraid_metrics
        emit_megaraid_metrics(metric, entries["megaraid"])
    if config["collectors"]["thin_pool"]["enabled"]:
        from .thin_pool_metrics import emit_thin_pool_metrics
        emit_thin_pool_metrics(metric, entries["thin_pool"], config["collectors"]["thin_pool"]["expected_pools"])

    class SnapshotCollector:
        def collect(self):
            return iter(metrics)
    registry = CollectorRegistry()
    registry.register(SnapshotCollector())
    return generate_latest(registry)
