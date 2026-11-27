"""Read the normalized MegaRAID snapshot atomically published on the host."""

import math
import re
import time

from ..model import Result
from .snapshot import SnapshotError, freshness, read_snapshot


_VOLUME_STATES = ("optimal", "degraded", "partially_degraded", "offline", "recovering", "unknown")
_MEMBER_STATES = ("online", "offline", "rebuilding", "failed", "unknown")
_CONSUMER = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")


def _keys(row, keys):
    if not isinstance(row, dict) or row.keys() != keys:
        raise ValueError("invalid fields")


def _id(value):
    if type(value) is not int or not 0 <= value <= 65535:
        raise ValueError("invalid identifier")
    return value


def _validate_volume(volume):
    _keys(volume, {"controller", "vd", "dg", "state", "members", "consumers"})
    for key in ("controller", "vd", "dg"):
        _id(volume[key])
    if volume["state"] not in _VOLUME_STATES:
        raise ValueError("invalid volume state")
    members = volume["members"]
    consumers = volume["consumers"]
    if not isinstance(members, list) or not isinstance(consumers, list):
        raise ValueError("invalid volume topology")
    if len(members) > 4096 or len(consumers) > 64:
        raise SnapshotError("record_limit")
    slots = set()
    for member in members:
        _keys(member, {"enclosure", "slot", "state"})
        location = (_id(member["enclosure"]), _id(member["slot"]))
        if location in slots or member["state"] not in _MEMBER_STATES:
            raise ValueError("ambiguous member")
        slots.add(location)
    if (any(not isinstance(name, str) or not _CONSUMER.fullmatch(name) for name in consumers)
            or len(set(consumers)) != len(consumers)):
        raise ValueError("invalid consumers")


def _validate(envelope, max_records):
    _keys(envelope, {"version", "observed_at", "last_success_at", "source", "volumes"})
    if type(envelope["version"]) is not int or envelope["version"] != 1:
        raise ValueError("invalid version")
    source = envelope["source"]
    observed, success = envelope["observed_at"], envelope["last_success_at"]
    if (source not in ("ok", "partial", "error")
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in (observed, success))
            or observed <= 0 or not 0 <= success <= observed or (source == "ok" and success != observed)):
        raise ValueError("invalid source timestamps")

    volumes = envelope["volumes"]
    if not isinstance(volumes, list) or (source == "error" and volumes):
        raise ValueError("invalid volumes")
    if len(volumes) > min(256, max_records):
        raise SnapshotError("record_limit")
    identities, consumer_names = set(), set()
    member_count = link_count = 0
    for volume in volumes:
        _validate_volume(volume)
        identity = (volume["controller"], volume["vd"])
        if identity in identities:
            raise ValueError("duplicate VD")
        identities.add(identity)
        member_count += len(volume["members"])
        link_count += len(volume["consumers"])
        consumer_names.update(volume["consumers"])
        if (member_count > 4096 or link_count > 4096 or len(consumer_names) > 64
                or len(volumes) + member_count + link_count > max_records):
            raise SnapshotError("record_limit")


def collect(config, previous=None):
    opts = config["collectors"]["megaraid"]
    observed_at = 0
    last_success = (previous or {}).get("last_success_at", 0)
    items = []
    try:
        envelope = read_snapshot(opts["snapshot_path"], config["limits"], 1024 * 1024)
        _validate(envelope, config["limits"]["max_records"])
        observed_at = envelope["observed_at"]
        age = freshness(observed_at, time.time(), opts["max_age"])
        if age != "future":
            last_success = max(last_success, envelope["last_success_at"])
        source = envelope["source"] if age == "ok" else age
        if source == "ok":
            items = envelope["volumes"]
        elif source == "partial":
            # Current component observations can survive incomplete Linux binding.
            items = [dict(volume, consumers=[]) for volume in envelope["volumes"]]
    except SnapshotError as exc:
        source = str(exc)
    except FileNotFoundError:
        source = "missing"
    except OSError:
        source = "unreadable"
    except (ValueError, RecursionError, OverflowError):
        source = "malformed"
    data = {"source": source, "observed_at": observed_at, "last_success_at": last_success, "items": items}
    return Result(data, partial=source != "ok", replace_on_partial=True,
                  state={"last_success_at": last_success})
