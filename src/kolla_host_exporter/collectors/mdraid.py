"""Read Linux MD array status and component names from mounted host sysfs."""

import os
import re
import stat
from pathlib import Path

from ..model import Result


ARRAY_NAME = re.compile(r"md(?:[0-9]{1,10}|_[A-Za-z0-9+_.-]{1,28})")
MAX_ARRAYS = 128
_MAX_MEMBERS = 4096
_REDUNDANT = {"raid1", "raid10", "raid4", "raid5", "raid6"}
_STATES = {"clear", "inactive", "suspended", "readonly", "read-auto", "clean",
           "active", "write-pending", "active-idle", "broken"}
_ACTIONS = {"idle", "frozen", "resync", "recover", "reshape", "check", "repair"}


class _Limit(ValueError):
    pass


def _entries(directory, maximum):
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            if index >= maximum:
                raise _Limit("record_limit")
            yield entry


def _attribute(path, limit):
    def opener(name, flags):
        return os.open(name, flags | os.O_NONBLOCK | os.O_NOFOLLOW)

    with open(path, "rb", opener=opener) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise _Limit("size_limit")
    return raw.decode("ascii").rstrip("\n")


def _progress(text):
    if text in {"none", "delayed"}:
        return None
    match = re.fullmatch(r"([0-9]{1,20})\s*/\s*([0-9]{1,20})", text)
    if not match:
        raise ValueError
    done, total = map(int, match.groups())
    if not 0 <= done <= total or total == 0:
        raise ValueError
    return done / total


def _array(directory, name, byte_limit, members_left):
    state = _attribute(directory / "array_state", byte_limit)
    level = _attribute(directory / "level", byte_limit)
    if state not in _STATES or not (re.fullmatch(r"[a-z0-9-]{1,16}", level) or
                                    (not level and state in {"clear", "inactive"})):
        raise ValueError
    item = {"array": name, "level": level or "unknown", "state": state, "members": []}
    if level in _REDUNDANT and state not in {"clear", "inactive"}:
        degraded = _attribute(directory / "degraded", byte_limit)
        action = _attribute(directory / "sync_action", byte_limit)
        if not re.fullmatch(r"[0-9]{1,10}", degraded) or action not in _ACTIONS:
            raise ValueError
        item["degraded_disks"] = int(degraded)
        if action not in {"idle", "frozen"}:
            completed = _attribute(directory / "sync_completed", byte_limit)
            # The action can complete or change between these two sysfs reads.
            current = _attribute(directory / "sync_action", byte_limit)
            if current not in _ACTIONS:
                raise ValueError
            if current == action:
                ratio = _progress(completed)
                if ratio is not None:
                    item["sync_completed_ratio"] = ratio
            action = current
        item["sync_action"] = action

    for entry in _entries(directory, 8192):
        if not entry.name.startswith("dev-"):
            continue
        if len(item["members"]) >= members_left:
            raise _Limit("record_limit")
        device = entry.name[4:]
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9!_.:+-]{0,126}", device)
                or not entry.is_dir(follow_symlinks=False)):
            raise ValueError
        flags = _attribute(Path(entry.path) / "state", byte_limit).split(",")
        if any(not re.fullmatch(r"[a-z][a-z_]{0,30}", flag) for flag in flags) or len(set(flags)) != len(flags):
            raise ValueError
        item["members"].append({"device": device, "state": ",".join(sorted(flags))})
    item["members"].sort(key=lambda member: member["device"])
    return item


def collect(config, previous=None):
    limits = config["limits"]
    byte_limit = min(limits["max_file_bytes"], 512)
    array_limit = min(limits["max_records"], MAX_ARRAYS)
    members_left = min(limits["max_records"], _MAX_MEMBERS)
    items = []
    try:
        sysroot = Path(config["paths"]["sys"]).resolve(strict=True)
        for entry in _entries(sysroot / "block", 16384):
            if not ARRAY_NAME.fullmatch(entry.name):
                continue
            if len(items) >= array_limit:
                raise _Limit("record_limit")
            node = Path(entry.path).resolve(strict=True)
            if not node.is_relative_to(sysroot) or node.name != entry.name or (node / "md").is_symlink():
                raise ValueError
            item = _array(node / "md", entry.name, byte_limit, members_left)
            items.append(item)
            members_left -= len(item["members"])
    except _Limit as exc:
        source = str(exc)
    except OSError:
        source = "unreadable"
    except (ValueError, RuntimeError):
        source = "invalid"
    else:
        return Result({"source": "ok", "items": sorted(items, key=lambda item: item["array"])})
    return Result({"source": source, "items": []}, partial=True, replace_on_partial=True)
