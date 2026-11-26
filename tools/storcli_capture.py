"""Bounded input for the host inventory's two read-only StorCLI reports."""

import json
import math
import os
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time


MAX_REPORT_BYTES = 8 * 1024 * 1024
COMMAND_TIMEOUT = 20  # seconds per command
_SHAPE_TOKEN = re.compile(rb'\\.|["{}\[\],]', re.DOTALL)


class CaptureError(Exception):
    """A stable diagnostic safe to include in a normalized inventory."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _io_error(exc):
    if isinstance(exc, FileNotFoundError):
        return CaptureError("not_found")
    if isinstance(exc, PermissionError):
        return CaptureError("permission_denied")
    if isinstance(exc, IsADirectoryError):
        return CaptureError("not_regular_file")
    return CaptureError("io_error")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _integer(token):
    # Bound decimal conversion also on Python versions without a global limit.
    if len(token) > 128:
        raise ValueError("oversized integer")
    return int(token)


def _finite_float(token):
    if len(token) > 128:
        raise ValueError("oversized number")
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("nonfinite number")
    return value


def _check_shape(raw):
    # Bound allocations from dense arrays/objects before json.loads builds them.
    # A backslash and its next byte are one token, so escaped quotes stay in strings.
    in_string = False
    depth = entries = 0
    for match in _SHAPE_TOKEN.finditer(raw):
        token = match[0]
        if token == b'"':
            in_string = not in_string
        elif not in_string:
            if token in (b"{", b"["):
                depth += 1
                entries += 1
            elif token == b",":
                entries += 1
            elif token in (b"}", b"]"):
                depth -= 1
            if depth > 64 or entries > 262_144:
                raise ValueError("report structure limit")


def _decode(raw):
    try:
        _check_shape(raw)
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_int=_integer,
                            parse_float=_finite_float, parse_constant=_finite_float)
    except (ValueError, RecursionError):
        raise CaptureError("invalid_json") from None
    if not isinstance(report, dict):
        raise CaptureError("invalid_json")
    return report


def read_report_file(path):
    """Read one saved report, rejecting nonregular files without blocking on FIFOs."""
    def open_nonblocking(name, flags):
        return os.open(name, flags | os.O_NONBLOCK | os.O_NOCTTY)

    try:
        with open(os.fspath(path), "rb", opener=open_nonblocking) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise CaptureError("not_regular_file")
            if info.st_size > MAX_REPORT_BYTES:
                raise CaptureError("output_limit")
            raw = stream.read(MAX_REPORT_BYTES + 1)
    except OSError as exc:
        raise _io_error(exc) from None
    except (ValueError, TypeError):
        raise CaptureError("invalid_path") from None
    if len(raw) > MAX_REPORT_BYTES:
        raise CaptureError("output_limit")
    return _decode(raw)


def _stop_group(process):
    # A child may still hold stdout after the command exits.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        # A kernel ioctl may remain uninterruptible after SIGKILL.
        pass


def _run(executable, target, directory):
    deadline = time.monotonic() + COMMAND_TIMEOUT
    process = subprocess.Popen(
        [executable, target, "show", "all", "J", "nolog"], cwd=directory, start_new_session=True,
        env={"LC_ALL": "C", "PATH": os.defpath, "HOME": directory, "TMPDIR": directory},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    output = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise CaptureError("timeout")
                chunk = os.read(process.stdout.fileno(), 64 * 1024)
                if not chunk:
                    break
                if len(output) + len(chunk) > MAX_REPORT_BYTES:
                    raise CaptureError("output_limit")
                output.extend(chunk)
        try:
            status = process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise CaptureError("timeout") from None
    finally:
        process.stdout.close()
        if process.returncode is None:
            _stop_group(process)
    if status:
        raise CaptureError("command_failed")
    return _decode(output)


def read_reports(executable):
    """Run the explicit installed CLI and return (controller report, virtual drive report)."""
    try:
        name = os.fspath(executable)
    except TypeError:
        raise CaptureError("invalid_executable") from None
    if not isinstance(name, str) or not os.path.isabs(name) or "\x00" in name:
        raise CaptureError("invalid_executable")
    try:
        # StorCLI versions can write diagnostic files in the current directory.
        with tempfile.TemporaryDirectory(prefix="kolla-storcli-") as directory:
            controllers = _run(name, "/call", directory)
            volumes = _run(name, "/call/vall", directory)
            return controllers, volumes
    except OSError as exc:
        raise _io_error(exc) from None
