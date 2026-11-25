"""Expose MD observations only while the complete sysfs scan is current."""


def expire_snapshot(entry):
    source = entry["data"].get("source", "pending")
    if entry["status"] == "error":
        source = "collector_error"
    elif entry["stale"] and source == "ok":
        source = "stale"
    if source != "ok":
        entry["data"] = {"source": source, "items": []}
        entry["stale"] = True


def emit_mdraid_metrics(metric, entry, expected):
    data = entry["data"]
    usable = entry["status"] == "success" and not entry["stale"] and data.get("source") == "ok"
    metric("mdraid_source_up", "Current and complete Linux MD sysfs scan", [([], int(usable))])
    if not usable:
        return
    items = data["items"]
    present = {item["array"] for item in items}
    metric("mdraid_present", "Array present in the current Linux MD scan",
           [([name], int(name in present)) for name in sorted(present | set(expected))], ["array"])
    metric("mdraid_array_info", "Current Linux MD level and array state",
           [([a["array"], a["level"], a["state"]], 1) for a in items], ["array", "level", "state"])
    metric("mdraid_degraded_disks", "Number of degraded slots reported by the kernel",
           [([a["array"]], a["degraded_disks"]) for a in items if "degraded_disks" in a], ["array"])
    metric("mdraid_sync_action_info", "Current kernel synchronization action",
           [([a["array"], a["sync_action"]], 1) for a in items if "sync_action" in a], ["array", "action"])
    metric("mdraid_sync_completed_ratio", "Fraction of sectors completed for the current synchronization",
           [([a["array"]], a["sync_completed_ratio"]) for a in items if "sync_completed_ratio" in a], ["array"])
    metric("mdraid_member_info", "Kernel component name and comma-separated MD state flags",
           [([a["array"], m["device"], m["state"]], 1) for a in items for m in a["members"]],
           ["array", "device", "state"])
