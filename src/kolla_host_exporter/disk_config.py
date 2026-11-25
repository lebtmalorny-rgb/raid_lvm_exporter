"""Validate explicit SMART identities and host-side consumer paths."""
from pathlib import PurePosixPath


def _absolute_path(value):
    path = PurePosixPath(value)
    if (not path.is_absolute() or path.root != "/" or ".." in path.parts
            or str(path) != value):
        raise ValueError("disk consumer paths must be absolute and normalized")
    return path


def validate_disk(config):
    if config["collectors"]["disk"]["enabled"] and not config["host"]["name"].strip():
        raise ValueError("collectors.disk requires an explicit host.name")

    for section, keys in (("expected", ("model_name", "serial_number")),
                          ("consumers", ("name", "path"))):
        rows = config["disk"][section]
        if not isinstance(rows, list) or len(rows) > 128:
            raise ValueError(f"disk.{section} must be a list of at most 128 entries")
        seen = set()
        optional = {"mountpoint"} if section == "consumers" else set()
        for row in rows:
            if not isinstance(row, dict) or set(keys) - row.keys() or row.keys() - set(keys) - optional:
                raise ValueError(f"disk.{section} entries require {', '.join(keys)}")
            for key, value in row.items():
                limit = 1024 if key in ("path", "mountpoint") else 128
                if (not isinstance(value, str) or not value or value != value.strip()
                        or len(value) > limit or not value.isprintable()):
                    raise ValueError(f"invalid disk.{section} {key}")
            identity = tuple(row[key] for key in keys)
            if section == "consumers":
                path = _absolute_path(row["path"])
                if "mountpoint" in row and not path.is_relative_to(_absolute_path(row["mountpoint"])):
                    raise ValueError("disk consumer path must lie within its expected mountpoint")
                identity = (row["name"],)
            if identity in seen:
                raise ValueError(f"duplicate disk.{section} identity")
            seen.add(identity)
