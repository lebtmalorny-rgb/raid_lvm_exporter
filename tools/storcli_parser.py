"""Normalize two decoded StorCLI 'show all J' reports without reading the host."""
from collections import Counter, defaultdict
import re


_ID = r"(?:0|[1-9][0-9]{0,4})"
_PAIR = re.compile(rf"({_ID})/({_ID})")
_SLOT = re.compile(rf"({_ID}):({_ID})")
_PATH = re.compile(rf"/c({_ID})/v({_ID})")
_PROPERTIES = re.compile(rf"VD({_ID}) Properties")
_PDS = re.compile(rf"PDs for VD ({_ID})")
_PCI = re.compile(r"([0-9a-f]{2,4}):([0-9a-f]{2}):([01][0-9a-f])(?::0?|\.)([0-7])", re.I)
_BUS_FIELDS = ("Domain ID", "Bus Number", "Device Number", "Function Number")
_VD_STATES = {"optl", "dgrd", "pdgd", "ofln", "offln", "rec", "optimal", "degraded", "offline",
              "partially degraded", "recovery"}
_MEMBER_STATES = {"onln", "ofln", "offln", "rbld", "failed", "online", "offline", "rebuild"}
_RAID = re.compile(r"RAID(?:0|1|5|6|00|10|50|60)", re.I)


def _object(value):
    return value if isinstance(value, dict) else {}


def _id(value):
    if type(value) is int and 0 <= value <= 65535:
        return value
    if isinstance(value, str) and re.fullmatch(_ID, value) and int(value) <= 65535:
        return int(value)
    return None


def _pair(pattern, value):
    match = pattern.fullmatch(value) if isinstance(value, str) else None
    if match:
        parts = tuple(_id(x) for x in match.groups())
        if None not in parts:
            return parts
    return None


def _naa(value):
    if isinstance(value, str) and re.fullmatch(r"(?:[235][0-9a-f]{15}|6[0-9a-f]{31})", value, re.I):
        return value.lower()
    return None


def _pci_evidence(data):
    """Return a validated address and all full addresses claimed by this entry."""
    basics = _object(data.get("Basics"))
    raw = basics.get("PCI Address")
    match = _PCI.fullmatch(raw) if isinstance(raw, str) else None
    fields = tuple(int(x, 16) for x in match.groups()) if match else None
    bus = _object(data.get("Bus"))
    bus_fields = tuple(_id(bus.get(key)) for key in _BUS_FIELDS)
    candidates = set()
    if fields:
        candidates.add(fields)
    limits = (65535, 255, 31, 7)
    if all(v is not None and v <= limit for v, limit in zip(bus_fields, limits)):
        candidates.add(bus_fields)
    names = {"%04x:%02x:%02x.%x" % parts for parts in candidates}
    if len(names) != 1 or (raw is not None and fields is None):
        return None, names
    if fields and any(key in bus and parsed != expected for key, parsed, expected in zip(_BUS_FIELDS, bus_fields, fields)):
        return None, names
    return next(iter(names)), names


def _index(doc, kind, errors):
    """Record duplicate and conflicting identity claims before checking command success."""
    grouped = defaultdict(list)
    addresses = Counter()
    entries = _object(doc).get("Controllers")
    if not isinstance(entries, list) or not entries:
        errors.add(f"{kind}: invalid Controllers")
        return {}, addresses
    for entry in entries:
        status = _object(_object(entry).get("Command Status"))
        data = _object(entry).get("Response Data")
        number = _id(status.get("Controller"))
        basics = _object(_object(data).get("Basics"))
        if kind == "controllers":
            addresses.update(_pci_evidence(_object(data))[1])
        if number is None:
            errors.add(f"{kind}: invalid controller index")
        consistent = True
        if "Controller" in basics:
            other = _id(basics["Controller"])
            if other != number or other is None:
                errors.add(f"{kind}: inconsistent controller index")
                consistent = False
                if other is not None:
                    grouped[other].append(None)
        if number is None:
            continue
        success = status.get("Status") == "Success" and (
            "Status Code" not in status or _id(status["Status Code"]) == 0)
        if not success or not isinstance(data, dict):
            errors.add(f"{kind}/c{number}: unsuccessful or missing response")
        grouped[number].append(data if consistent and success and isinstance(data, dict) else None)
    indexed = {}
    for number, rows in grouped.items():
        if len(rows) == 1 and rows[0] is not None:
            indexed[number] = rows[0]
        elif len(rows) > 1:
            errors.add(f"{kind}/c{number}: duplicate controller index")
    return indexed, addresses


def _table(data, key, count_key):
    rows = data.get(key)
    count = _id(data.get(count_key))
    if rows is None and count == 0 and key not in data:
        return []
    if not isinstance(rows, list) or (count_key in data and count != len(rows)):
        return None
    return rows


def _summary_volumes(data, prefix, errors):
    rows = _table(data, "VD LIST", "Virtual Drives")
    by_vd = {}
    if rows is None:
        errors.add(f"{prefix}: invalid VD LIST or count")
        rows = data.get("VD LIST")
        count = _id(data.get("Virtual Drives"))
        if not isinstance(rows, list) or count is None or count <= len(rows):
            return by_vd
    for row in rows:
        ids = _pair(_PAIR, _object(row).get("DG/VD"))
        if not ids:
            errors.add(f"{prefix}: invalid DG/VD")
            continue
        _, vd = ids
        if vd in by_vd:
            errors.add(f"{prefix}/v{vd}: duplicate VD in summary")
            row = None
        by_vd[vd] = row
    return by_vd


def _slot_evidence(data, details):
    """Cross-check slot identities across every table in this controller's two captures."""
    locations = defaultdict(set)
    drive_ids = defaultdict(set)
    invalid = set()
    listed = None
    tables = [rows for key, rows in details.items()
              if isinstance(key, str) and _PDS.fullmatch(key) and isinstance(rows, list)]
    if "PD LIST" in data or "Physical Drives" in data:
        summary = _table(data, "PD LIST", "Physical Drives") or []
        listed = Counter(_pair(_SLOT, _object(row).get("EID:Slt")) for row in summary)
        tables.append(summary)
    for rows in tables:
        for row in rows:
            row = _object(row)
            slot = _pair(_SLOT, row.get("EID:Slt"))
            if slot is None:
                continue
            did = _id(row.get("DID"))
            if "DID" in row and did is None:
                invalid.add(slot)
            if did is not None:
                drive_ids[did].add(slot)
            state = row.get("State")
            locations[slot].add((_id(row.get("DG")), did, state if isinstance(state, str) else None))
    for slots in drive_ids.values():
        if len(slots) > 1:
            invalid.update(slots)
    for slot, claims in locations.items():
        if len(claims) != 1 or (listed is not None and listed[slot] != 1):
            invalid.add(slot)
    return invalid


def _members(rows, dg, invalid_slots, properties, volume_state):
    if not isinstance(rows, list) or not rows:
        return None
    if "Span Depth" in properties and "Number of Drives Per Span" in properties:
        spans = _id(properties["Span Depth"])
        drives = _id(properties["Number of Drives Per Span"])
        if not spans or not drives or spans * drives < len(rows):
            return None
        if volume_state.lower() in ("optl", "optimal") and spans * drives != len(rows):
            return None
    observed = {}
    for row in rows:
        row = _object(row)
        location = _pair(_SLOT, row.get("EID:Slt"))
        state = row.get("State")
        if (not location or location in observed or location in invalid_slots or _id(row.get("DG")) != dg or
                not isinstance(state, str) or state.lower() not in _MEMBER_STATES):
            return None
        observed[location] = dict(enclosure=location[0], slot=location[1], state=state)
    return [observed[key] for key in sorted(observed)]


def _detail_keys(details, controller, errors):
    paths = {}
    related = set()
    conflicts = set()
    identifiers = Counter()
    for key, value in details.items():
        if not isinstance(key, str):
            continue
        path = _pair(_PATH, key)
        if path is not None:
            c, v = path
            if c != controller or v in paths:
                conflicts.add(v)
            paths[v] = value
            if isinstance(value, list):
                for row in value:
                    ids = _pair(_PAIR, _object(row).get("DG/VD"))
                    if ids and ids[1] != v:
                        conflicts.update((ids[1], v))
        elif key.startswith("/c"):
            errors.add(f"c{controller}: malformed detail path")
        else:
            properties = _PROPERTIES.fullmatch(key)
            section = properties or _PDS.fullmatch(key)
            if section:
                related.add(int(section[1]))
            if properties:
                naa = _naa(_object(value).get("SCSI NAA Id"))
                if naa:
                    identifiers[naa] += 1
    for vd in conflicts:
        errors.add(f"c{controller}/v{vd}: inconsistent detail path")
        if vd in paths:
            paths[vd] = None
    return paths, related, identifiers


def _volumes(data, details, controller, errors):
    prefix = f"c{controller}"
    if "PCI Address" in _object(details.get("Basics")) or "Bus" in details:
        detail_address, _ = _pci_evidence(details)
        if detail_address is None or detail_address != _pci_evidence(data)[0]:
            errors.add(f"{prefix}: summary and detail PCI addresses disagree")
            return []
    summary = _summary_volumes(data, prefix, errors)
    paths, related, identifiers = _detail_keys(details, controller, errors)
    if set(summary) != set(paths) or related - set(paths):
        errors.add(f"{prefix}: unmatched volume identities")
    invalid_slots = _slot_evidence(data, details)
    result = []
    for vd in sorted(summary.keys() & paths.keys()):
        row = summary[vd]
        rows = paths[vd]
        scope = f"{prefix}/v{vd}"
        if row is None or not isinstance(rows, list) or len(rows) != 1:
            errors.add(f"{scope}: missing or duplicate volume row")
            continue
        detail = _object(rows[0])
        if row["DG/VD"] != detail.get("DG/VD") or any(
                k in row and k in detail and row[k] != detail[k] for k in ("TYPE", "State")):
            errors.add(f"{scope}: summary and detail disagree")
            continue
        dg, _ = _pair(_PAIR, row["DG/VD"])
        raid = row.get("TYPE") if "TYPE" in detail else None
        state = row.get("State") if "State" in detail else None
        if not isinstance(raid, str) or not _RAID.fullmatch(raid):
            raid = "unknown"
            errors.add(f"{scope}: unknown RAID level")
        if not isinstance(state, str) or state.lower() not in _VD_STATES:
            state = "unknown"
            errors.add(f"{scope}: unknown VD state")
        properties = _object(details.get(f"VD{vd} Properties"))
        naa = _naa(properties.get("SCSI NAA Id"))
        if naa is None or identifiers[naa] != 1:
            naa = None
            errors.add(f"{scope}: missing or ambiguous SCSI NAA")
        members = _members(details.get(f"PDs for VD {vd}"), dg, invalid_slots, properties, state)
        if members is None:
            errors.add(f"{scope}: missing or inconsistent physical members")
        result.append(dict(vd=vd, dg=dg, raid=raid, state=state, naa=naa, members=members))
    return result


def parse_reports(controllers_json, volumes_json):
    """Return only explicitly observed, cross-checked controller, VD and slot data."""
    errors = set()
    controllers, addresses = _index(controllers_json, "controllers", errors)
    details, _ = _index(volumes_json, "volumes", errors)
    if controllers.keys() != details.keys():
        errors.add("unmatched controller identities")
    items = []
    for controller, data in sorted(controllers.items()):
        address, _ = _pci_evidence(data)
        if address is None or addresses[address] != 1:
            address = None
            errors.add(f"c{controller}: missing or ambiguous PCI address")
        volumes = _volumes(data, details[controller], controller, errors) if controller in details else []
        items.append(dict(controller=controller, pci_address=address, volumes=volumes))
    return dict(status="partial" if errors else "ok", items=items, errors=[{"reason": value} for value in sorted(errors)])
