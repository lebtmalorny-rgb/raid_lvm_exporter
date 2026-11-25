"""Read an atomic host snapshot of dmsetup status --target thin-pool --noflush."""

import json
import math
import os
import stat
import time

from ..model import Result


_MAX_STATUS_BYTES = 64 * 1024  # Host reader's maximum stdout size.
_MAX_U64 = (1 << 64) - 1
_DISCARD = {"discard_passdown", "no_discard_passdown", "ignore_discard"}
_NO_SPACE = {"queue_if_no_space", "error_if_no_space"}


class _SourceError(ValueError):
    """One bounded source status for the exporter."""


def _uint64(text):
    if not 1 <= len(text) <= 20 or not text.isascii() or not text.isdecimal():
        raise ValueError
    value = int(text)
    if value > _MAX_U64:
        raise ValueError
    return value


def _usage(pair):
    used, total = map(_uint64, pair.split("/"))
    if not total or used > total:
        raise ValueError
    return used, total


def _pool(line):
    name, sep, fields = line.rpartition(": ")
    if (not sep or not name.isprintable() or not 1 <= len(name.encode("utf-8")) <= 127
            or "/" in name or not fields.isascii() or not fields.isprintable()):
        raise ValueError
    words = fields.split()
    # The kernel marks thin-pool as DM_TARGET_SINGLETON.
    if len(words) < 4 or words[0] != "0" or not _uint64(words[1]) or words[2] != "thin-pool":
        raise ValueError
    status = words[3:]
    if status in (["Fail"], ["Error"]):
        return {"pool": name, "mode": status[0].lower()}

    # Linux added the no-space policy, needs_check and low watermark over time.
    if not 6 <= len(status) <= 9:
        raise ValueError
    transaction, metadata, data, root, mode, discard = status[:6]
    _uint64(transaction)
    if root != "-":
        _uint64(root)
    if mode not in {"rw", "ro", "out_of_data_space"} or discard not in _DISCARD:
        raise ValueError
    item = {"pool": name, "mode": mode}
    item["metadata_used"], item["metadata_total"] = _usage(metadata)
    item["data_used"], item["data_total"] = _usage(data)
    if len(status) >= 7 and status[6] not in _NO_SPACE:
        raise ValueError
    if len(status) >= 8:
        if status[7] not in {"-", "needs_check"}:
            raise ValueError
        item["needs_check"] = status[7] == "needs_check"
    if len(status) == 9:
        _uint64(status[8])
    return item


def _items(status, max_records):
    if status in ("", "No devices found", "No devices found\n"):
        return []
    pools = {}
    for line in status.removesuffix("\n").split("\n"):
        if len(pools) >= max_records:
            raise _SourceError("record_limit")
        item = _pool(line)
        name = item["pool"]
        if name in pools:
            raise ValueError
        pools[name] = item
    return [pools[name] for name in sorted(pools)]


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _read(path, limits):
    # JSON escaping can expand one byte to six, plus the fixed envelope.
    limit = min(6 * _MAX_STATUS_BYTES + 512, limits["max_file_bytes"], limits["max_snapshot_bytes"])
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NONBLOCK)) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise _SourceError("unreadable")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise _SourceError("size_limit")
    envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)
    if not isinstance(envelope, dict) or set(envelope) != {"version", "ok", "status", "observed_at"}:
        raise ValueError
    stamp = envelope["observed_at"]
    if (type(envelope["version"]) is not int or envelope["version"] != 1
            or type(envelope["ok"]) is not bool or not isinstance(envelope["status"], str)
            or type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0):
        raise ValueError
    if len(envelope["status"].encode("utf-8")) > _MAX_STATUS_BYTES:
        raise _SourceError("size_limit")
    return envelope


def freshness(observed_at, now, max_age):
    """Classify a validated producer timestamp at collection or scrape time."""
    age = now - observed_at
    if age < -5:
        return "future"
    return "stale" if age >= max_age else "ok"


def collect(config, previous=None):
    opts = config["collectors"]["thin_pool"]
    observed_at = 0
    items = []
    try:
        envelope = _read(opts["snapshot_path"], config["limits"])
        observed_at = float(envelope["observed_at"])
        source = freshness(observed_at, time.time(), opts["max_age"])
        if source == "ok":
            if envelope["ok"]:
                items = _items(envelope["status"], config["limits"]["max_records"])
            else:
                source = "reader_error"
    except _SourceError as exc:
        source = str(exc)
    except FileNotFoundError:
        source = "missing"
    except OSError:
        source = "unreadable"
    except (ValueError, RecursionError, OverflowError):
        source = "malformed"
    return Result({"source": source, "observed_at": observed_at, "items": items},
                  partial=source != "ok", replace_on_partial=True)
