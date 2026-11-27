"""Read bounded regular JSON snapshots produced by host readers."""

import json
import os
import stat


class SnapshotError(ValueError):
    """A fixed source status safe to expose through inventory."""


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def read_snapshot(path, limits, maximum):
    limit = min(maximum, limits["max_file_bytes"], limits["max_snapshot_bytes"])
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise SnapshotError("unreadable")
        if info.st_size > limit:
            raise SnapshotError("size_limit")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise SnapshotError("size_limit")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)


def freshness(observed_at, now, max_age):
    """Classify a validated producer timestamp at collection or scrape time."""
    age = now - observed_at
    if age < -5:
        return "future"
    return "stale" if age >= max_age else "ok"
