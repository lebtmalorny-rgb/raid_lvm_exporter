"""Publish only current device-mapper observations from the host reader."""
from .collectors.thin_pool import freshness


def expire_snapshot(entry, now, max_age):
    """Adjust the copy used by metrics, JSON inventory and readiness together."""
    data = entry["data"]
    source = data.get("source", "pending")
    if entry["status"] == "error":
        source = "collector_error"
    elif source == "ok":
        source = "stale" if entry["stale"] else freshness(data["observed_at"], now, max_age)
    if source != "ok":
        entry["data"] = {"source": source, "observed_at": data.get("observed_at", 0), "items": []}
        entry["stale"] = True


def emit_thin_pool_metrics(metric, entry, expected):
    data = entry["data"]
    usable = entry["status"] == "success" and not entry["stale"] and data.get("source") == "ok"
    metric("thin_pool_source_up", "Current and complete device-mapper status snapshot", [([], int(usable))])
    if not usable:
        return
    pools = {p["pool"]: p for p in data["items"]}
    metric("thin_pool_present", "Pool present in the current device-mapper scan",
           [([name], int(name in pools)) for name in sorted(pools.keys() | set(expected))], ["pool"])
    metric("thin_pool_mode_info", "Current kernel thin-pool state",
           [([name, p["mode"]], 1) for name, p in pools.items()], ["pool", "mode"])
    metric("thin_pool_needs_check", "Kernel reports that thin-pool metadata requires checking",
           [([name], int(p["needs_check"])) for name, p in pools.items() if "needs_check" in p], ["pool"])
    for kind in ("data", "metadata"):
        used, total = kind + "_used", kind + "_total"
        metric(f"thin_pool_{kind}_used_ratio", f"Fraction of {kind} blocks used (0 to 1)",
               [([name], p[used] / p[total]) for name, p in pools.items() if p.get(total)], ["pool"])
