"""Collect a read-only Linux storage inventory as JSON on the compute or control host."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

# The kit includes these standard-library readers. No installed exporter is needed.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kolla_host_exporter.collectors import mdraid
from kolla_host_exporter.collectors.disk import find_mount, read_mount_table


_BDF = re.compile(r"[0-9a-f]{4,8}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")
_DEVNO = re.compile(r"[0-9]{1,10}:[0-9]{1,10}")
_RAID_DRIVERS = {"megaraid_sas", "hpsa", "smartpqi", "aacraid"}
_MAX_ENTRIES = 16384


def attribute(path, optional=False):
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
    except FileNotFoundError:
        if optional:
            return None
        raise
    if len(raw) > 4096:
        raise ValueError("attribute too large")
    return raw.decode("utf-8").strip()


def error_code(exc):
    if isinstance(exc, FileNotFoundError):
        return "not_found"
    if isinstance(exc, PermissionError):
        return "permission_denied"
    return "invalid_data" if isinstance(exc, (ValueError, RuntimeError)) else "io_error"


def entries(directory):
    with os.scandir(directory) as stream:
        for index, entry in enumerate(stream):
            if index >= _MAX_ENTRIES:
                raise ValueError("entry limit")
            yield Path(entry.path)


def scan(directory, reader, key):
    rows, errors = [], []
    try:
        for path in entries(directory):
            try:
                row = reader(path)
                if row is not None:
                    rows.append(row)
            except (OSError, ValueError, RuntimeError) as exc:
                errors.append({"entry": path.name, "reason": error_code(exc)})
    except (OSError, ValueError) as exc:
        errors.append({"entry": directory.name, "reason": error_code(exc)})
    return {"status": "partial" if errors else "ok", "items": sorted(rows, key=lambda row: row[key]),
            "errors": sorted(errors, key=lambda row: row["entry"])}


def kernel_node(link, sysfs):
    node = link.resolve(strict=True)
    if node.name != link.name or sysfs / "devices" not in node.parents:
        raise ValueError("unexpected sysfs target")
    return node


def pci_row(link, sysfs):
    node = kernel_node(link, sysfs)
    pci_class = attribute(node / "class")
    if not _BDF.fullmatch(node.name) or not re.fullmatch(r"0x[0-9a-f]{6}", pci_class):
        raise ValueError("invalid PCI address or class")
    if not pci_class.startswith("0x01"):
        return None
    row = {"address": node.name, "class": pci_class}
    for field in ("vendor", "device", "subsystem_vendor", "subsystem_device"):
        value = attribute(node / field)
        if not re.fullmatch(r"0x[0-9a-f]{4}", value):
            raise ValueError("invalid PCI ID")
        row[field] = value
    try:
        row["driver"] = Path(os.readlink(node / "driver")).name
    except FileNotFoundError:
        row["driver"] = None
    if pci_class.startswith("0x0104") or row["driver"] in _RAID_DRIVERS:
        row["physical_membership"] = "unknown"
    return row


def block_row(link, sysfs, pci_addresses):
    node = kernel_node(link, sysfs)
    devno = attribute(node / "dev")
    if not _DEVNO.fullmatch(devno):
        raise ValueError("invalid block device number")
    nearest_pci = next((p for p in node.parents if _BDF.fullmatch(p.name)), None)
    controller = None
    if nearest_pci is not None and nearest_pci.name in pci_addresses:
        if (sysfs / "bus/pci/devices" / nearest_pci.name).resolve(strict=True) == nearest_pci:
            controller = nearest_pci.name
    row = {"name": node.name, "major_minor": devno, "pci_controller": controller}
    partition = attribute(node / "partition", optional=True)
    if partition is not None:
        if not partition.isascii() or not partition.isdigit() or int(partition) < 1:
            raise ValueError("invalid partition")
        if (link.parent / node.parent.name).resolve(strict=True) != node.parent:
            raise ValueError("partition parent not in block inventory")
        row.update(kind="partition", backed_by=[node.parent.name])
    else:
        slaves = []
        for slave in entries(node / "slaves"):
            if kernel_node(slave, sysfs) != (link.parent / slave.name).resolve(strict=True):
                raise ValueError("inconsistent block dependency")
            slaves.append(slave.name)
        row.update(kind="disk", backed_by=sorted(slaves))
        if (node / "md").is_dir():
            row["kind"] = "md"
        elif (node / "dm").is_dir():
            row.update(kind="device_mapper", dm_name=attribute(node / "dm/name"))
    rotational = attribute(node / "queue/rotational", optional=True)
    if rotational is not None:
        if rotational not in ("0", "1"):
            raise ValueError("invalid rotational flag")
        row["rotational"] = int(rotational)
    return row


def backing_devices(name, nodes):
    """Follow the verified dependencies, retaining all branches of a stacked device."""
    seen, arrays, leaves = set(), set(), set()

    def visit(current, ancestors):
        if current in ancestors or len(ancestors) > 128 or current not in nodes:
            raise ValueError("invalid block graph")
        if current in seen:
            return
        row = nodes[current]
        if row["kind"] == "md":
            arrays.add(current)
        if not row["backed_by"]:
            if row["kind"] != "disk":
                raise ValueError("no underlying devices")
            leaves.add(current)
        for parent in row["backed_by"]:
            visit(parent, ancestors | {current})
        seen.add(current)

    visit(name, set())
    return sorted(leaves), sorted(arrays)


def consumer_row(name, path, mounts, mount_error, nodes, by_number):
    row = {"name": name, "path": path, "mountpoint": None, "block_device": None,
           "devices": [], "arrays": [], "status": "pending"}
    try:
        canonical = Path(path).resolve(strict=True)
        dev = canonical.stat().st_dev
    except (OSError, RuntimeError) as exc:
        row["status"] = "path_missing" if isinstance(exc, FileNotFoundError) else "path_unavailable"
        return row
    if str(canonical) != path:
        row["resolved_path"] = str(canonical)
    if mount_error:
        row["status"] = mount_error
        return row
    point, devno, status = find_mount(mounts, canonical)
    row.update(mountpoint=point or None, status=status)
    if status != "mapped":
        return row
    if devno != f"{os.major(dev)}:{os.minor(dev)}":
        row["status"] = "mount_changed"
        return row
    row["major_minor"] = devno
    if devno not in by_number:
        row["status"] = "block_device_unknown"
        return row
    row["block_device"] = by_number[devno]
    try:
        row["devices"], row["arrays"] = backing_devices(row["block_device"], nodes)
    except ValueError:
        row["status"] = "incomplete_topology"
    return row


def inventory(sysfs, procfs, consumers):
    sysfs = Path(sysfs).resolve()
    config = {"paths": {"sys": str(sysfs)}, "limits": {"max_file_bytes": 16 * 1024 * 1024, "max_records": 10000}}
    pci = scan(sysfs / "bus/pci/devices", lambda link: pci_row(link, sysfs), "address")
    addresses = {row["address"] for row in pci["items"]}
    blocks = scan(sysfs / "class/block", lambda link: block_row(link, sysfs, addresses), "name")
    nodes = {row["name"]: row for row in blocks["items"]}
    by_number = {row["major_minor"]: row["name"] for row in nodes.values()}
    if len(nodes) != len(by_number):
        blocks["errors"].append({"entry": "dev", "reason": "duplicate_device_number"})
        blocks["status"] = "partial"
        by_number.clear()
    md = mdraid.collect(config).data
    try:
        mounts = read_mount_table(Path(procfs) / "self/mountinfo", config)
        mount_error = None
    except (OSError, ValueError) as exc:
        mounts, mount_error = {}, "mountinfo_" + error_code(exc)
    paths = [consumer_row(name, path, mounts, mount_error, nodes, by_number) for name, path in consumers]
    complete = (pci["status"] == blocks["status"] == md["source"] == "ok"
                and all(row["status"] == "mapped" for row in paths))
    return {"schema_version": 1, "collected_at": datetime.now(timezone.utc).isoformat(),
            "status": "ok" if complete else "partial", "pci_controllers": pci, "block_devices": blocks,
            "linux_md": md, "consumers": paths}


def scsi_volume_id(sysfs, disk, controller):
    """Recheck the Linux device identity before reading its SCSI logical-unit NAA."""
    try:
        node = kernel_node(sysfs / "class/block" / disk["name"], sysfs)
        pci = kernel_node(sysfs / "bus/pci/devices" / controller, sysfs)
        nearest = next((p for p in node.parents if _BDF.fullmatch(p.name)), None)
        if (nearest != pci or attribute(node / "dev") != disk["major_minor"]
                or Path(os.readlink(pci / "driver")).name != "megaraid_sas"):
            return None
        value = attribute(node / "device/wwid", optional=True) or ""
    except (OSError, ValueError, RuntimeError):
        return None
    match = re.fullmatch(r"naa\.([235][0-9a-f]{15}|6[0-9a-f]{31})", value.lower())
    return match.group(1) if match else None


def attach_storcli(report, sysfs, vendor):
    """Join live observations only when the PCI function and logical-unit NAA agree."""
    pci = report["pci_controllers"]
    blocks = report["block_devices"]
    cards = {card["address"]: card for card in pci["items"] if card["driver"] == "megaraid_sas"}
    complete_sources = vendor["status"] == pci["status"] == blocks["status"] == "ok"
    linux_devices = defaultdict(list)
    if complete_sources:
        for disk in blocks["items"]:
            address = disk["pci_controller"]
            if address in cards and disk["kind"] == "disk" and not disk["backed_by"]:
                naa = scsi_volume_id(sysfs, disk, address)
                if naa:
                    linux_devices[address, naa].append(disk["name"])

    controllers = vendor["items"]
    addresses = Counter(card["pci_address"] for card in controllers)
    indices = Counter(card["controller"] for card in controllers)
    references = {}
    report["storcli"] = vendor
    unreported = sorted(cards.keys() - addresses.keys())
    if complete_sources and unreported:
        vendor["unreported_pci_controllers"] = unreported
        report["status"] = "partial"
    if not complete_sources:
        report["status"] = "partial"
    for card in controllers:
        address = card["pci_address"]
        known_card = address in cards and addresses[address] == 1 and indices[card["controller"]] == 1
        card["linux_controller_verified"] = complete_sources and known_card
        volumes = card["volumes"]
        volume_ids = Counter(volume["naa"] for volume in volumes)
        all_reported = bool(volumes)
        if not known_card:
            report["status"] = "partial"
        for volume in volumes:
            naa = volume.pop("naa")
            devices = linux_devices.get((address, naa), [])
            volume["linux_device"] = None
            if not complete_sources:
                binding = "incomplete_sources"
            elif not known_card:
                binding = "controller_unverified"
            elif not naa or not devices:
                binding = "no_matching_identifier"
            elif len(devices) != 1 or volume_ids[naa] != 1:
                binding = "ambiguous_identifier"
            else:
                binding = "matched"
                volume["linux_device"] = devices[0]
                references[devices[0]] = {
                    "device": devices[0], "controller": card["controller"], "vd": volume["vd"],
                }
            volume["linux_binding"] = binding
            if binding != "matched" or not volume["members"]:
                all_reported = False
                report["status"] = "partial"
        if all_reported:
            cards[address]["physical_membership"] = "reported"
    for consumer in report["consumers"]:
        consumer["storcli_volumes"] = [
            references[device] for device in consumer["devices"] if device in references
        ] if consumer["status"] == "mapped" else []


def main(argv=None):
    parser = argparse.ArgumentParser(prog="acceptance.sh storage-inventory", description=__doc__)
    parser.add_argument("--consumer", action="append", default=[], metavar="NAME=/host/path",
                        help="existing absolute host path (repeatable, defaults to os=/)")
    parser.add_argument("--storcli", type=Path, metavar="/path/to/storcli64",
                        help="also query a local MegaRAID controller using this StorCLI executable")
    args = parser.parse_args(argv)
    if args.storcli is not None and not args.storcli.is_absolute():
        parser.error("--storcli requires an absolute executable path")
    paths = {}
    for value in args.consumer or ["os=/"]:
        name, _, path = value.partition("=")
        if not name or not name.isprintable() or name in paths or not Path(path).is_absolute() or not path.isprintable():
            parser.error("supply each consumer once as NAME=/absolute/host/path")
        paths[name] = path
    if not sys.platform.startswith("linux"):
        parser.exit(1, "storage-inventory requires Linux; run it on the monitored host\n")
    vendor = None
    if args.storcli is not None:
        from storcli_capture import CaptureError, read_reports
        from storcli_parser import parse_reports
        try:
            vendor = parse_reports(*read_reports(args.storcli))
        except CaptureError as exc:
            vendor = {"status": "unavailable", "items": [], "errors": [{"reason": exc.code}]}
    result = inventory(Path("/sys"), Path("/proc"), paths.items())
    if vendor is not None:
        attach_storcli(result, Path("/sys"), vendor)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
