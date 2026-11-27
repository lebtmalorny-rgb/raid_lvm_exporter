import fcntl
import json
import os
import stat
import subprocess
import sys

import pytest

from test_storage_inventory import ROOT, block, controller, host
from test_storcli_capture import fake_storcli


@pytest.fixture
def snapshot():
    import megaraid_snapshot
    return megaraid_snapshot


@pytest.fixture
def rig(host, tmp_path):
    sysfs, procfs, service, number = host
    card = controller(sysfs, "0000:00:03.0", "0x010400", "megaraid_sas")
    disk = block(sysfs, card / "host1/target1:0:0/block", "sda", number)
    (disk / "device").mkdir()
    (disk / "device/wwid").write_text("naa.5000000000000001\n")
    for name in ("controllers", "volumes"):
        (tmp_path / (name + ".json")).write_bytes((ROOT / "examples/storcli" / (name + ".json")).read_bytes())
    tool = fake_storcli(tmp_path, f"""
import sys
from pathlib import Path
reports = {{'/call': 'controllers.json', '/call/vall': 'volumes.json'}}
assert sys.argv[2:] == ['show', 'all', 'J', 'nolog']
sys.stdout.buffer.write((Path({str(tmp_path)!r}) / reports[sys.argv[1]]).read_bytes())
""")
    directory = tmp_path / "runtime"
    directory.mkdir(mode=0o755)
    return dict(executable=tool, consumers=[("mariadb", str(service))], destination=directory / "status.json",
                sysfs=sysfs, procfs=procfs)


def read_record(rig):
    return json.loads(rig["destination"].read_text())


def change_report(folder, filename, modify):
    path = folder / (filename + ".json")
    report = json.loads(path.read_text())
    modify(report["Controllers"][0]["Response Data"])
    path.write_text(json.dumps(report))


def test_confirmed_degraded_volume_contains_only_exportable_fields(snapshot, rig, monkeypatch):
    monkeypatch.setattr(snapshot.time, "time", lambda: 100)
    assert snapshot.run(**rig) == 0
    assert read_record(rig) == {
        "version": 1, "observed_at": 100, "last_success_at": 100, "source": "ok",
        "volumes": [{"controller": 0, "vd": 0, "dg": 0, "state": "degraded",
                     "members": [{"enclosure": 32, "slot": 4, "state": "online"}], "consumers": ["mariadb"]}]}
    assert stat.S_IMODE(rig["destination"].stat().st_mode) == 0o644


@pytest.mark.parametrize("raw_vd,raw_member,vd_state,member_state", [
    ("Pdgd", "Rbld", "partially_degraded", "rebuilding"), ("Offln", "Offln", "offline", "offline"),
    ("Rec", "Failed", "recovering", "failed"), ("Optl", "Onln", "optimal", "online")])
def test_present_members_are_normalized_without_linux_binding(snapshot, rig, tmp_path, raw_vd, raw_member, vd_state, member_state):
    def controls(data):
        data["VD LIST"][0]["State"] = raw_vd
        data["PD LIST"][0]["State"] = raw_member

    def volumes(data):
        data["/c0/v0"][0]["State"] = raw_vd
        data["PDs for VD 0"][0]["State"] = raw_member
        data["VD0 Properties"]["Number of Drives Per Span"] = 1

    change_report(tmp_path, "controllers", controls)
    change_report(tmp_path, "volumes", volumes)
    rig["sysfs"] = tmp_path / "absent"
    assert snapshot.run(**rig) == 0
    data = read_record(rig)
    assert data["source"] == "ok" and data["last_success_at"] == data["observed_at"]
    volume, = data["volumes"]
    assert (volume["state"], volume["members"][0]["state"], volume["consumers"]) == (vd_state, member_state, [])


def test_partial_vendor_capture_preserves_corroborated_offline_vd_and_prior_success(snapshot, rig, tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot.time, "time", lambda: 10)
    assert snapshot.run(**rig) == 0
    monkeypatch.setattr(snapshot.time, "time", lambda: 20)
    change_report(tmp_path, "controllers", lambda d: d["VD LIST"][0].update(State="OfLn"))

    def offline(data):
        data["/c0/v0"][0]["State"] = "OfLn"
        del data["PDs for VD 0"]
        del data["VD0 Properties"]["SCSI NAA Id"]

    change_report(tmp_path, "volumes", offline)
    assert snapshot.run(**rig) == 1
    data = read_record(rig)
    assert (data["source"], data["last_success_at"], data["observed_at"]) == ("partial", 10, 20)
    assert data["volumes"] == [dict(controller=0, dg=0, vd=0, state="offline", members=[], consumers=[])]


def test_conflicting_pci_identity_never_emits_volume_rows(snapshot, rig, tmp_path):
    change_report(tmp_path, "controllers", lambda d: d["Bus"].update({"Bus Number": 5}))
    assert snapshot.run(**rig) == 1
    data = read_record(rig)
    assert data["source"] == "partial" and data["last_success_at"] == 0 and data["volumes"] == []


def test_capture_failure_replaces_payload_atomically_and_recovery_updates_success(snapshot, rig, tmp_path, monkeypatch):
    valid = (tmp_path / "volumes.json").read_bytes()
    for epoch, code, source, success in [(50, 1, "error", 0), (100, 0, "ok", 100), (250, 1, "error", 100),
                                          (300, 1, "error", 100), (400, 0, "ok", 400)]:
        monkeypatch.setattr(snapshot.time, "time", lambda: epoch)
        (tmp_path / "volumes.json").write_bytes(valid if source == "ok" else b'invalid')
        old = rig["destination"].open() if rig["destination"].exists() else None
        try:
            assert snapshot.run(**rig) == code
            data = read_record(rig)
            assert (data["source"], data["observed_at"], data["last_success_at"]) == (source, epoch, success)
            assert bool(data["volumes"]) == (source == "ok")
            if old is not None:
                assert json.load(old)["observed_at"] < epoch
        finally:
            if old is not None:
                old.close()


def test_overlapping_writers_leave_snapshot_untouched(snapshot, rig):
    snapshot.run(**rig)
    previous = rig["destination"].read_bytes()
    fd = os.open(rig["destination"].parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert snapshot.run(**{**rig, "executable": "/missing"}) != 0
    finally:
        os.close(fd)
    assert rig["destination"].read_bytes() == previous


def test_unsafe_runtime_directory_refused_before_publication(snapshot, rig):
    rig["destination"].parent.chmod(0o777)
    assert snapshot.run(**rig) == 1
    assert not rig["destination"].exists()


def test_oversized_observation_fails_closed(snapshot, rig, monkeypatch):
    monkeypatch.setattr(snapshot, "MAX_MEMBER_ROWS", 0)
    assert snapshot.run(**rig) == 1
    assert read_record(rig)["source"] == "error" and read_record(rig)["volumes"] == []


@pytest.mark.parametrize("option", [["--consumer", "bad/name=/var/lib/db"], ["--consumer", "db=relative"],
                                    ["--consumer", "db=/data", "--consumer", "db=/other"]])
def test_isolated_script_rejects_invalid_config_without_publishing(option):
    script = ROOT / "tools/megaraid_snapshot.py"
    result = subprocess.run([sys.executable, "-I", "-B", str(script), "--storcli", "/absolute/storcli", *option],
                            capture_output=True, text=True)
    assert result.returncode == 2 and "--consumer" in result.stderr


def test_every_controller_failed_even_when_storcli_exited_zero(snapshot, rig, tmp_path):
    for name in ("controllers", "volumes"):
        path = tmp_path / (name + ".json")
        doc = json.loads(path.read_text())
        doc["Controllers"][0]["Command Status"]["Status"] = "Failure"
        path.write_text(json.dumps(doc))
    assert snapshot.run(**rig) == 1
    assert read_record(rig)["source"] == "error" and read_record(rig)["volumes"] == []


@pytest.mark.parametrize("previous", [
    dict(version=True, observed_at=100, last_success_at=100, source="ok", volumes=[]),
    dict(version=1, observed_at=100, last_success_at=80, source="ok", volumes=[]),
    dict(version=1, observed_at=100, last_success_at=80, source="invalid", volumes=[]),
])
def test_untrusted_previous_timestamp_is_never_advertised_after_capture_failure(snapshot, rig, previous):
    rig["destination"].write_text(json.dumps(previous))
    assert snapshot.run(**{**rig, "executable": "/missing"}) == 1
    assert read_record(rig)["last_success_at"] == 0
