"""Anonymized StorCLI 007.x shapes, based on the Scality raidmgmt v0.20.0 fixtures."""
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


def parse(controllers, volumes):
    import storcli_parser
    return storcli_parser.parse_reports(controllers, volumes)


def entry(number, data):
    return {"Command Status": {"Controller": number, "Status": "Success"}, "Response Data": data}


def doc(*entries):
    return {"Controllers": list(entries)}


def pair(number=0, bus=193):
    row = {"DG/VD": "3/12", "TYPE": "RAID1", "State": "Dgrd"}
    drive = {"EID:Slt": "32:4", "DG": 3, "DID": 20, "State": "Onln"}
    ctrl = entry(number, {
        "Basics": {"Controller": number, "PCI Address": f"00:{bus:02x}:01:00", "Serial Number": "SECRET"},
        "Bus": {"Domain ID": 0, "Bus Number": bus, "Device Number": 1, "Function Number": 0},
        "Virtual Drives": 1, "VD LIST": [dict(row)], "Physical Drives": 2,
        "PD LIST": [dict(drive), {"EID:Slt": "32:5", "DG": 3, "DID": 22, "State": "DHS"}],
    })
    details = entry(number, {
        f"/c{number}/v12": [row], "PDs for VD 12": [drive],
        "VD12 Properties": {"SCSI NAA Id": "600000000000000000000000000000AB",
                            "OS Drive Name": "/dev/confidential", "Number of Drives Per Span": 2, "Span Depth": 1},
    })
    return ctrl, details


def test_anonymized_degraded_volume_has_only_observed_slot_and_stable_identity():
    c, v = pair()
    out = parse(doc(c), doc(v))
    assert out["status"] == "ok" and not out["errors"]
    item, = out["items"]
    assert (item["controller"], item["pci_address"]) == (0, "0000:c1:01.0")
    assert item["volumes"] == [dict(vd=12, dg=3, raid="RAID1", state="Dgrd",
                                     naa="600000000000000000000000000000ab",
                                     members=[dict(enclosure=32, slot=4, state="Onln")])]
    assert all(x not in json.dumps(out) for x in ("SECRET", "confidential"))


def test_shared_dg_and_reordered_controllers_keep_direct_pd_records():
    a, av = pair()
    b, bv = pair(7, 34)
    rd = av["Response Data"]
    row = {"DG/VD": "3/14", "TYPE": "RAID1", "State": "Optl"}
    a["Response Data"]["VD LIST"].append(row)
    a["Response Data"]["Virtual Drives"] = 2
    rd["/c0/v14"] = [dict(row)]
    rd["PDs for VD 14"] = copy.deepcopy(rd["PDs for VD 12"])
    rd["VD14 Properties"] = {"SCSI NAA Id": "5000000000000001"}
    out = parse(doc(b, a), doc(av, bv))
    assert out["status"] == "ok"
    assert [(i["controller"], [v["vd"] for v in i["volumes"]]) for i in out["items"]] == [(0, [12, 14]), (7, [12])]
    assert out["items"][0]["volumes"][0]["members"] == out["items"][0]["volumes"][1]["members"]


@pytest.mark.parametrize("change", ["missing", "malformed", "duplicate", "spare", "wrong_slot", "wrong_group", "wrong_state", "wrong_did"])
def test_inconsistent_member_table_disables_only_membership(change):
    c, v = pair()
    rows = v["Response Data"]["PDs for VD 12"]
    if change == "missing":
        del v["Response Data"]["PDs for VD 12"]
    elif change == "malformed":
        rows.append({"EID:Slt": " :5", "DG": 3, "State": "Onln"})
    elif change == "duplicate":
        rows.append(dict(rows[0]))
    else:
        key, value = {"spare": ("State", "DHS"), "wrong_slot": ("EID:Slt", "32:1"),
                      "wrong_group": ("DG", 4), "wrong_state": ("State", "Offln"),
                      "wrong_did": ("DID", 1)}[change]
        rows[0][key] = value
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and out["errors"]
    assert out["items"][0]["volumes"][0]["members"] is None


@pytest.mark.parametrize("change", ["controller_failure", "controller_index", "missing_details", "detail_failure",
                                     "path", "dgvd", "raid", "state", "duplicate_controller", "duplicate_detail"])
def test_broken_join_does_not_bind_and_keeps_good_controller(change):
    c, v = pair()
    good, vg = pair(1, 8)
    cs, vs = doc(c, good), doc(v, vg)
    data = v["Response Data"]
    if change == "controller_failure":
        c["Command Status"]["Status"] = "Failure"
    elif change == "controller_index":
        c["Response Data"]["Basics"]["Controller"] = 42
    elif change == "missing_details":
        vs["Controllers"].remove(v)
    elif change == "detail_failure":
        v["Command Status"]["Status"] = "Failure"
    elif change == "path":
        data["/c9/v12"] = data.pop("/c0/v12")
    elif change == "dgvd":
        data["/c0/v12"][0]["DG/VD"] = "7/8"
    elif change in ("raid", "state"):
        data["/c0/v12"][0][{"raid": "TYPE", "state": "State"}[change]] = "changed"
    elif change == "duplicate_controller":
        cs["Controllers"].append(copy.deepcopy(c))
    else:
        vs["Controllers"].append(copy.deepcopy(v))
    out = parse(cs, vs)
    assert out["status"] == "partial" and out["errors"]
    assert [x["controller"] for x in out["items"] if x["volumes"]] == [1]


@pytest.mark.parametrize("change", ["short", "bad_device", "mismatch"])
def test_ambiguous_pci_fields_are_never_assigned_domain_zero(change):
    c, v = pair()
    d = c["Response Data"]
    d["Basics"]["PCI Address"] = {"short": "c1:01.0", "bad_device": "00:c1:80:00", "mismatch": "00:c2:01:00"}[change]
    if change == "short":
        del d["Bus"]
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and all(i["pci_address"] is None for i in out["items"])


def test_explicit_nonzero_domain():
    c, v = pair()
    c["Response Data"]["Bus"]["Domain ID"] = 3
    c["Response Data"]["Basics"]["PCI Address"] = "03:c1:01:00"
    assert parse(doc(c), doc(v))["items"][0]["pci_address"] == "0003:c1:01.0"


def test_duplicate_bdf_is_ambiguous_even_when_the_other_command_status_failed():
    a, av = pair()
    b, bv = pair(1)
    b["Command Status"]["Status"] = "Failure"
    out = parse(doc(a, b), doc(av, bv))
    assert out["status"] == "partial" and all(x["pci_address"] is None for x in out["items"])


def test_duplicate_naa_in_an_invalid_detail_row_also_blocks_valid_peer():
    c, v = pair()
    d = v["Response Data"]
    d["VD13 Properties"] = dict(d["VD12 Properties"])
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and out["items"][0]["volumes"][0]["naa"] is None


@pytest.mark.parametrize("naa", ["", "6000", "0000000000000000", "nonsense", "50000000000000000000000000000000", "0123456789abcdef"])
def test_missing_invalid_or_mismatched_naa_never_exported(naa):
    c, v = pair()
    v["Response Data"]["VD12 Properties"]["SCSI NAA Id"] = naa
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and out["items"][0]["volumes"][0]["naa"] is None


def test_empty_controller_requires_explicit_count_or_table():
    c, v = pair()
    d = c["Response Data"]
    del d["VD LIST"]
    d["Virtual Drives"] = 0
    v["Response Data"] = {}
    out = parse(doc(c), doc(v))
    assert out["status"] == "ok" and out["items"][0]["volumes"] == []
    del d["Virtual Drives"]
    assert parse(doc(c), doc(v))["status"] == "partial"


@pytest.mark.parametrize("bad", [None, {}, [], {"Controllers": []}, {"Controllers": [None]}])
def test_malformed_capture_does_not_fabricate_controllers(bad):
    out = parse(bad, bad)
    assert out["status"] == "partial" and out["errors"] and out["items"] == []


def test_conflicting_slot_identity_in_controller_pd_table_is_ambiguous():
    c, v = pair()
    rows = c["Response Data"]["PD LIST"]
    rows[1]["DID"] = rows[0]["DID"]
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and out["items"][0]["volumes"][0]["members"] is None
    assert all(isinstance(error["reason"], str) for error in out["errors"])


def test_optimal_volume_without_all_configured_drives_has_unknown_membership():
    c, v = pair()
    c["Response Data"]["VD LIST"][0]["State"] = "Optl"
    v["Response Data"]["/c0/v12"][0]["State"] = "Optl"
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and out["items"][0]["volumes"][0]["members"] is None


def test_foreign_detail_row_claiming_valid_sibling_identity_disables_both():
    c, v = pair()
    d = v["Response Data"]
    d["/c0/v44"] = [dict(d["/c0/v12"][0])]
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and not out["items"][0]["volumes"]


def test_undersized_summary_retains_directly_corroborated_volumes():
    c, v = pair()
    c["Response Data"]["Virtual Drives"] = 2
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial"
    assert [volume["vd"] for volume in out["items"][0]["volumes"]] == [12]


def test_incomplete_bus_details_validate_claims_without_guessing_a_domain():
    c, v = pair()
    del c["Response Data"]["Basics"]["PCI Address"]
    assert parse(doc(c), doc(v))["items"][0]["pci_address"] == "0000:c1:01.0"
    del c["Response Data"]["Bus"]["Domain ID"]
    assert parse(doc(c), doc(v))["items"][0]["pci_address"] is None


def test_malformed_raw_status_does_not_leak_or_raise():
    c, v = pair()
    c["Response Data"]["VD LIST"][0]["State"] = ["/raw/private"]
    v["Response Data"]["/c0/v12"][0]["State"] = ["/raw/private"]
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and "/raw/private" not in json.dumps(out)


def test_two_groups_cannot_claim_same_slot_without_controller_pd_table():
    c, v = pair()
    ctrl = c["Response Data"]
    del ctrl["Physical Drives"]
    del ctrl["PD LIST"]
    ctrl["Virtual Drives"] = 2
    data = v["Response Data"]
    row = dict(data["/c0/v12"][0], **{"DG/VD": "8/14"})
    ctrl["VD LIST"].append(row)
    data["/c0/v14"] = [dict(row)]
    data["VD14 Properties"] = {"SCSI NAA Id": "5000000000000001"}
    data["PDs for VD 14"] = [dict(data["PDs for VD 12"][0], DG=8)]
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial"
    assert len(out["items"][0]["volumes"]) == 2
    assert all(x["members"] is None for x in out["items"][0]["volumes"])


@pytest.mark.parametrize("key,field", [("State", "state"), ("TYPE", "raid")])
def test_missing_nonidentity_field_reports_unknown_but_retains_volume(key, field):
    c, v = pair()
    del c["Response Data"]["VD LIST"][0][key]
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial"
    volume, = out["items"][0]["volumes"]
    assert volume[field] == "unknown" and volume["dg"] == 3 and volume["vd"] == 12


def test_contradictory_pci_evidence_in_detail_report_blocks_volume_join():
    c, v = pair()
    v["Response Data"]["Basics"] = {"Controller": 0, "PCI Address": "00:03:00:00"}
    out = parse(doc(c), doc(v))
    assert out["status"] == "partial" and not out["items"][0]["volumes"]
