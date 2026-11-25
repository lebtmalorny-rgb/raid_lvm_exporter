"""Identify kernel block devices backing configured paths in the host mount namespace."""

import os
import re
from pathlib import Path, PurePosixPath

from kolla_host_exporter.model import Result
from .common import read


_DEVNO = re.compile(r"[0-9]{1,10}:[0-9]{1,10}")
_NVME_NS = re.compile(r"nvme([0-9]+)n([0-9]+)")
_NVME_CTRL = re.compile(r"nvme([0-9]+)")
_REMOTE_TRANSPORT = re.compile(r"session[0-9]+|rport-.*|nvme-fabrics")
_MOUNT_ESCAPE = re.compile(r"\\(040|011|012|134)")
_MAX_MOUNTS = 16384
_MAX_GRAPH_NODES = 128


class _Unknown(ValueError):
    pass


class _UnsupportedDevice(_Unknown):
    def __init__(self):
        super().__init__("unsupported_device")


def read_mount_table(path, config):
    text = read(path, config)
    mounts = {}
    ids = set()
    for line in text.split("\n"):
        left, sep, right = line.partition(" - ")
        fields = left.split(" ")
        info = right.split(" ")
        if (not sep or len(fields) < 6 or len(info) < 3 or not fields[0].isascii()
                or not fields[0].isdigit() or not fields[1].isdigit()
                or not _DEVNO.fullmatch(fields[2]) or not fields[4].startswith("/")
                or fields[0] in ids or "\ufffd" in fields[4]):
            raise _Unknown("invalid_mountinfo")
        if len(ids) >= _MAX_MOUNTS:
            raise _Unknown("mountinfo_limit")
        ids.add(fields[0])
        point = _MOUNT_ESCAPE.sub(lambda m: chr(int(m[1], 8)), fields[4])
        supported = (info[0] in {"ext2", "ext3", "ext4", "xfs"} and
                     not any(opt.startswith(("journal_dev=", "journal_path=", "logdev=", "rtdev="))
                             for opt in info[2].split(",")))
        # More than one mount at this path requires a live mount-ID lookup.
        mounts[point] = None if point in mounts else (fields[0], fields[1], fields[2], supported)
    return mounts


def find_mount(mounts, path):
    target = PurePosixPath(path)
    current_id = None
    selected = ("", "", "no_mount")
    for component in (*reversed(target.parents), target):
        point = str(component)
        if point not in mounts:
            continue
        entry = mounts[point]
        if entry is None or (current_id is not None and entry[1] != current_id):
            return point, "", "ambiguous_mount"
        current_id, _, devno, supported = entry
        selected = point, devno, "mapped" if supported else "unsupported_fs"
    return selected


def _nvme_controller(node, namespace, devices_root, config):
    controller = node.parent
    if controller.parent == devices_root / "virtual/nvme-subsystem":
        # Linux links each subsystem to its controllers. The block name contains
        # the subsystem instance, which may differ from the controller instance.
        if controller.name != "nvme-subsys" + namespace[1]:
            raise _Unknown("invalid_topology")
        links = []
        with os.scandir(controller) as entries:
            for i, entry in enumerate(entries):
                if i >= _MAX_GRAPH_NODES:
                    raise _Unknown("topology_limit")
                if _NVME_CTRL.fullmatch(entry.name):
                    links.append(Path(entry.path))
        if len(links) != 1:
            raise _UnsupportedDevice()
        controller = links[0].resolve(strict=True)
        if controller.name != links[0].name or devices_root not in controller.parents:
            raise _Unknown("invalid_topology")
        hidden = controller / f"nvme{namespace[1]}c{controller.name[4:]}n{namespace[2]}"
        nsid = read(node / "nsid", config)
        if not re.fullmatch(r"[1-9][0-9]{0,9}", nsid) or nsid != read(hidden / "nsid", config):
            raise _Unknown("invalid_topology")
    if (not _NVME_CTRL.fullmatch(controller.name) or controller.parent.name != "nvme"
            or "virtual" in controller.relative_to(devices_root).parts
            or read(controller / "transport", config) != "pcie"):
        raise _UnsupportedDevice()
    return controller.name


def _devices(sys, devno, config):
    devices_root = (sys / "devices").resolve(strict=True)
    visited = 0
    devices = set()
    controllers = set()
    arrays = set()
    leaves_supported = True

    def walk(link, ancestors, expected=None):
        nonlocal visited, leaves_supported
        visited += 1
        if visited > _MAX_GRAPH_NODES:
            raise _Unknown("topology_limit")
        node = link.resolve(strict=True)
        if devices_root not in node.parents or node in ancestors:
            raise _Unknown("invalid_topology")
        if link.parent.name == "slaves" and link.name != node.name:
            raise _Unknown("invalid_topology")
        actual = read(node / "dev", config)
        if not _DEVNO.fullmatch(actual) or (expected is not None and actual != expected):
            raise _Unknown("invalid_topology")
        ancestors = ancestors | {node}
        try:
            partition = read(node / "partition", config)
        except FileNotFoundError:
            partition = None
        if partition is not None:
            if not partition.isdecimal() or int(partition) < 1:
                raise _Unknown("invalid_topology")
            return walk(node.parent, ancestors)

        namespace = _NVME_NS.fullmatch(node.name)
        if namespace:
            try:
                controllers.add(_nvme_controller(node, namespace, devices_root, config))
                devices.add(node.name)
            except _UnsupportedDevice:
                leaves_supported = False
            return

        # The kernel exposes an md directory on an array, including a degraded array.
        if node.parent == devices_root / "virtual/block" and (node / "md").is_dir():
            arrays.add(node.name)
        has_slaves = False
        with os.scandir(node / "slaves") as entries:
            for entry in entries:
                has_slaves = True
                walk(Path(entry.path), ancestors)
        if has_slaves:
            return
        parts = node.relative_to(devices_root).parts
        if (not re.fullmatch(r"sd[a-z]+", node.name) or parts[0] == "virtual"
                or any(_REMOTE_TRANSPORT.fullmatch(part) for part in parts)):
            leaves_supported = False
            return
        devices.add(node.name)

    walk(sys / "dev/block" / devno, set(), expected=devno)
    if not leaves_supported:
        return "unsupported_device", [], [], sorted(arrays)
    return "mapped", sorted(devices), sorted(controllers), sorted(arrays)


def _reason(exc, fallback):
    if isinstance(exc, _Unknown):
        return str(exc)
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, ValueError):
        return "source_size_limit"
    return fallback


def collect(config, previous=None):
    consumers = config["disk"]["consumers"]
    items = []
    if not consumers:
        return Result({"items": items})
    try:
        mounts = read_mount_table(Path(config["paths"]["proc"]) / "1/mountinfo", config)
        source_error = None
    except (OSError, ValueError) as exc:
        source_error = _reason(exc, "mountinfo_unavailable")

    cache = {}
    for consumer in consumers:
        point, status, devices, controllers, arrays = "", source_error, [], [], []
        if source_error is None:
            point, devno, status = find_mount(mounts, consumer["path"])
            if (status in {"mapped", "unsupported_fs"} and "mountpoint" in consumer
                    and point != consumer["mountpoint"]):
                status = "unexpected_mountpoint"
            if status == "mapped":
                if devno not in cache:
                    try:
                        cache[devno] = _devices(Path(config["paths"]["sys"]), devno, config)
                    except (OSError, RuntimeError, ValueError) as exc:
                        cache[devno] = (_reason(exc, "topology_unavailable"), [], [], [])
                status, devices, controllers, arrays = cache[devno]
        items.append({"name": consumer["name"], "path": consumer["path"], "mountpoint": point,
                      "devices": devices, "controllers": controllers, "arrays": arrays, "status": status})
    # Unknown is a current observation. SnapshotStore retains older data for partial results.
    return Result({"items": items})
