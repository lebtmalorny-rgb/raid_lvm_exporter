#!/usr/bin/python3
"""Publish corroborated MegaRAID observations for the host exporter."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

# Isolated Python (-I) omits the script directory. The installed kit is root-owned.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage_inventory import attach_storcli, inventory
from storcli_capture import CaptureError, read_reports
from storcli_parser import parse_reports


DESTINATION = Path("/run/kolla-megaraid/status.json")
MAX_SNAPSHOT_BYTES = 1024 * 1024
MAX_VOLUMES = 256
MAX_MEMBER_ROWS = 4096
MAX_CONSUMERS = 64
MAX_LINKS = 4096
CONSUMER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
VD_STATES = {"optl": "optimal", "optimal": "optimal", "dgrd": "degraded", "degraded": "degraded",
             "pdgd": "partially_degraded", "partially degraded": "partially_degraded",
             "ofln": "offline", "offln": "offline", "offline": "offline",
             "rec": "recovering", "recovery": "recovering"}
MEMBER_STATES = {"onln": "online", "online": "online", "ofln": "offline", "offln": "offline",
                 "offline": "offline", "rbld": "rebuilding", "rebuild": "rebuilding", "failed": "failed"}


def _observations(executable, consumers, sysfs, procfs):
    vendor = parse_reports(*read_reports(executable))
    if not vendor["items"]:
        raise CaptureError("no_controller_response")
    source = vendor["status"]
    rows = {}
    members = 0
    for card in vendor["items"]:
        if card["pci_address"] is None:
            continue
        for volume in card["volumes"]:
            key = (card["controller"], volume["vd"])
            present = volume["members"] or []
            members += len(present)
            if len(rows) >= MAX_VOLUMES or members > MAX_MEMBER_ROWS:
                raise CaptureError("record_limit")
            rows[key] = {"controller": key[0], "vd": key[1], "dg": volume["dg"],
                         "state": VD_STATES.get(volume["state"].lower(), "unknown"),
                         "members": [{"enclosure": m["enclosure"], "slot": m["slot"],
                                      "state": MEMBER_STATES.get(m["state"].lower(), "unknown")} for m in present],
                         "consumers": []}
    if rows and source == "ok" and consumers:
        # Linux evidence can add verified associations only. A missing mount, NAA or
        # disk must never mask current controller evidence (in particular an offline VD).
        try:
            linux = inventory(sysfs, procfs, consumers)
            attach_storcli(linux, sysfs, vendor)
        except (OSError, ValueError, RuntimeError):
            return source, list(rows.values())
        links = 0
        for consumer in sorted(linux["consumers"], key=lambda c: c["name"]):
            for ref in consumer["storcli_volumes"]:
                links += 1
                if links > MAX_LINKS:
                    raise CaptureError("record_limit")
                rows[ref["controller"], ref["vd"]]["consumers"].append(consumer["name"])
    return source, list(rows.values())


def _previous_success(directory, filename, now):
    try:
        fd = os.open(filename, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                    info.st_mode & 0o022 or info.st_size > MAX_SNAPSHOT_BYTES):
                return 0
            raw = stream.read(MAX_SNAPSHOT_BYTES + 1)
        if len(raw) <= MAX_SNAPSHOT_BYTES:
            record = json.loads(raw)
            if isinstance(record, dict) and type(record.get("version")) is int and record["version"] == 1:
                stamp = record.get("last_success_at")
                observed = record.get("observed_at")
                source = record.get("source")
                if (source in ("ok", "partial", "error") and type(stamp) is int and type(observed) is int
                        and 0 <= stamp <= observed and stamp <= now and (source != "ok" or observed == stamp)):
                    return stamp
    except (OSError, ValueError, RecursionError):
        pass
    return 0


def _encode(source, rows, observed, previous):
    record = dict(version=1, observed_at=observed,
                  last_success_at=observed if source == "ok" else previous,
                  source=source, volumes=rows)
    return (json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def _publish(destination, payload):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".status-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(executable, consumers=(), destination=DESTINATION, sysfs=Path("/sys"), procfs=Path("/proc")):
    try:
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise PermissionError("unsafe runtime directory")
            # All timer/manual invocations lock the same persistent directory inode.
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                source, rows = _observations(executable, consumers, sysfs, procfs)
            except CaptureError as exc:
                print(f"MegaRAID capture failed: {exc.code}", file=sys.stderr)
                source, rows = "error", []
            observed = int(time.time())
            previous = _previous_success(directory, destination.name, observed)
            payload = _encode(source, rows, observed, previous)
            if len(payload) > MAX_SNAPSHOT_BYTES:
                source = "error"
                payload = _encode(source, [], observed, previous)
            _publish(destination, payload)
        finally:
            os.close(directory)
    except OSError as exc:
        print(f"Cannot publish MegaRAID snapshot ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0 if source == "ok" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storcli", required=True, type=Path, metavar="/absolute/path/to/storcli64")
    parser.add_argument("--consumer", action="append", default=[], metavar="NAME=/host/path",
                        help="associate a named consumer with its existing host path (repeatable)")
    args = parser.parse_args(argv)
    if not args.storcli.is_absolute():
        parser.error("--storcli requires an absolute executable path")
    consumers = {}
    for value in args.consumer:
        name, _, path = value.partition("=")
        if (not CONSUMER_NAME.fullmatch(name) or name in consumers or len(consumers) >= MAX_CONSUMERS or
                not Path(path).is_absolute() or not path.isprintable()):
            parser.error("--consumer requires unique service names and absolute host paths (maximum 64 consumers)")
        consumers[name] = path
    return run(args.storcli, consumers.items())


if __name__ == "__main__":
    sys.exit(main())
