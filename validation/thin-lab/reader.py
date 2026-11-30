#!/usr/bin/python3
"""Publish the host's live thin-pool status for the unprivileged exporter."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time


DESTINATION = Path("/run/kolla-thin-pools/status.json")
DMSETUP_PATHS = ("/usr/sbin/dmsetup", "/sbin/dmsetup")
MAX_STATUS_BYTES = 64 * 1024
TIMEOUT_SECONDS = 5


def _scan(dmsetup_paths, timeout):
    executable = next((p for p in dmsetup_paths if os.access(p, os.X_OK)), None)
    if executable is None:
        raise FileNotFoundError("dmsetup is unavailable")
    deadline = time.monotonic() + timeout
    process = subprocess.Popen(
        [executable, "status", "--target", "thin-pool", "--noflush"],
        env={"LC_ALL": "C"}, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    output = bytearray()
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise TimeoutError("dmsetup timed out")
            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk:
                break
            if len(output) + len(chunk) > MAX_STATUS_BYTES:
                raise ValueError("dmsetup output exceeded 64 KiB")
            output.extend(chunk)
        ret = process.wait(timeout=max(0, deadline - time.monotonic()))
        if ret:
            raise OSError(f"dmsetup exited with status {ret}")
        return output.decode("utf-8")
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            # A task stuck inside a kernel ioctl may not exit on SIGKILL immediately.
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass


def _publish(destination, record):
    # systemd owns and preserves the containing directory across oneshot runs.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         prefix=".status-", delete=False) as temp:
            temp_path = Path(temp.name)
            json.dump(record, temp, separators=(",", ":"))
            temp.write("\n")
            os.fchmod(temp.fileno(), 0o644)
        os.replace(temp_path, destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def run(destination=DESTINATION, dmsetup_paths=DMSETUP_PATHS, timeout=TIMEOUT_SECONDS):
    try:
        status = _scan(dmsetup_paths, timeout)
        ok = True
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Thin-pool scan failed: {error}", file=sys.stderr)
        status = ""
        ok = False
    try:
        _publish(destination, {"version": 1, "observed_at": int(time.time()), "ok": ok, "status": status})
    except OSError as error:
        print(f"Cannot publish thin-pool snapshot: {error}", file=sys.stderr)
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 1:
        print("Usage: thin_pool_snapshot.py", file=sys.stderr)
        sys.exit(2)
    sys.exit(run())
