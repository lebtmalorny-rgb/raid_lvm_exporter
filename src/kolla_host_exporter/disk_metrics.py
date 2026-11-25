"""Publish configured identity even when Linux topology is unavailable."""
def emit_disk_metrics(metric, disk, entry):
    metric("disk_expected_info", "Configured SMART disk identity",
           [([item["model_name"], item["serial_number"]], 1) for item in disk["expected"]],
           ["model_name", "serial_number"])

    current = entry["status"] == "success" and not entry["stale"]
    items = {row["name"]: row for row in entry["data"].get("items", [])} if current else {}
    states = []
    bindings = []
    arrays = []
    for consumer in disk["consumers"]:
        name = consumer["name"]
        row = items.get(name, {})
        status = row.get("status", "unavailable")
        states.append(([name, status], 1))
        if status in {"mapped", "unsupported_device"}:
            arrays.extend(([name, row["mountpoint"], array], 1) for array in row.get("arrays", []))
        if status != "mapped":
            continue
        # Linux namespace and controller numbers can differ.
        devices = set(row["devices"]).union(row.get("controllers", ()))
        bindings.extend(([name, row["mountpoint"], device], 1) for device in sorted(devices))
    metric("disk_consumer_status", "Topology lookup outcome for a configured host path",
           states, ["consumer", "status"])
    metric("disk_consumer_info", "Current local backing device or NVMe controller for a consumer",
           bindings, ["consumer", "mountpoint", "device"])
    metric("disk_consumer_mdraid_info", "Kernel md array backing a configured consumer path",
           arrays, ["consumer", "mountpoint", "array"])
