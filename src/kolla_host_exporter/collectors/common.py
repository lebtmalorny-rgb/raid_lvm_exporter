from pathlib import Path
import shlex

from kolla_host_exporter.model import Result


def read(path, config, optional=False):
    try:
        limit = config.get("limits", {}).get("max_file_bytes", 16777216)
        with Path(path).open("rb") as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError("source_size_limit")
        return data.decode("utf-8", errors="replace").strip()
    except FileNotFoundError:
        if optional:
            return ""
        raise


def os_release(text):
    values = {}
    for line in text.splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        pieces = shlex.split(value, comments=False)
        values[key] = " ".join(pieces)
    return values


def bounded(items, config, **data):
    maximum = config.get("limits", {}).get("max_records", 10000)
    skipped = max(0, len(items) - maximum)
    return Result(dict(data, items=items[:maximum], total=len(items)), partial=bool(skipped), skipped=skipped)
