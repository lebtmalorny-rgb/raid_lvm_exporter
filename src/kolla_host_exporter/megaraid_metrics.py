"""Publish current MegaRAID components and proven consumer-to-VD links."""

from .collectors.snapshot import freshness


def expire_snapshot(entry, now, max_age, poll_expired):
    """Apply the producer age and scheduler deadline to the public snapshot copy."""
    data = entry["data"]
    source = data.get("source", "pending")
    if entry["status"] == "error":
        source = "collector_error"
    elif source in ("ok", "partial"):
        age = freshness(data["observed_at"], now, max_age)
        if age != "ok":
            source = age
        elif poll_expired:
            source = "stale"
    entry["stale"] = source not in ("ok", "partial")
    if entry["stale"]:
        entry["data"] = {"source": source, "observed_at": data.get("observed_at", 0),
                         "last_success_at": data.get("last_success_at", 0), "items": []}


def emit_megaraid_metrics(metric, entry):
    data = entry["data"]
    metric("megaraid_source_up", "Current and complete host MegaRAID snapshot",
           [([], int(data["source"] == "ok"))])
    metric("megaraid_last_success_timestamp_seconds", "Time of the last complete host MegaRAID scan",
           [([], data["last_success_at"])])
    volumes = data["items"]
    if not volumes:
        return
    metric("megaraid_volume_state_info", "Current MegaRAID virtual drive state",
           [([v["controller"], v["vd"], v["dg"], v["state"]], 1) for v in volumes],
           ["controller", "vd", "dg", "state"])
    metric("megaraid_member_state_info", "Current MegaRAID physical drive state for a virtual drive",
           [([v["controller"], v["vd"], m["enclosure"], m["slot"], m["state"]], 1)
            for v in volumes for m in v["members"]], ["controller", "vd", "enclosure", "slot", "state"])
    metric("megaraid_consumer_volume_info", "Verified host consumer and MegaRAID virtual drive association",
           [([v["controller"], v["vd"], consumer], 1) for v in volumes for consumer in v["consumers"]],
           ["controller", "vd", "consumer"])
