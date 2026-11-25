import copy
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import disk_acceptance as acceptance


def sample(name, value=1, **labels):
    return {"metric": {"__name__": name, **labels}, "value": [1000, str(value)]}


def series(host, consumer, mount, device, smart, serial):
    job = "host-exporter-" + host
    host_labels = {"host": host, "job": job, "instance": "host:9188"}
    identity = {"model_name": "SSD", "serial_number": serial}
    rows = [
        sample("up", job=job, instance="host:9188", exporter_host=host),
        sample("up", job="host-optional", source="smartctl", instance="ssd:9633", host=host),
        sample("kolla_host_disk_expected_info", **host_labels, **identity),
        sample("kolla_host_disk_consumer_status", **host_labels, consumer=consumer, status="mapped"),
        sample("kolla_host_disk:smart_readable", host=host, device=smart, **identity),
        sample("smartctl_device", job="host-optional", source="smartctl", host=host,
               instance="ssd:9633", device=smart, **identity),
    ]
    for kernel in {device, smart}:
        rows.append(sample("kolla_host_disk_consumer_info", **host_labels, consumer=consumer,
                           device=kernel, mountpoint=mount))
    return rows


@pytest.mark.parametrize("host,consumer,mount,device,smart", [
    ("compute-a", "nova", "/", "sda", "sda"),
    ("control-a", "mariadb", "/srv/db", "nvme7n1", "nvme3"),
])
def test_accepts_local_and_observed_disk(host, consumer, mount, device, smart):
    local = {consumer: (mount, {device: "S1"})}
    rows = series(host, consumer, mount, device, smart, "S1")
    acceptance.check(host, local, rows)


@pytest.mark.parametrize("fault", ["failed", "unreadable", "unexpected_serial", "down", "duplicate_target",
                                  "unmapped", "wrong_mount", "extra_leaf", "foreign_sample", "cached_readable"])
def test_rejects_incomplete_or_wrong_disk(fault):
    rows = series("compute", "nova", "/", "sda", "sda", "S1")
    local = {"nova": ("/", {"sda": "S1"})}
    if fault == "failed":
        rows.append(sample("kolla_host_disk:smart_failed", host="compute",
                           device="sda", model_name="SSD", serial_number="S1"))
    elif fault == "unreadable":
        rows = [r for r in rows if r["metric"]["__name__"] != "kolla_host_disk:smart_readable"]
    elif fault == "unexpected_serial":
        local["nova"] = ("/", {"sda": "REPLACED"})
    elif fault == "down":
        rows[1]["value"][1] = "0"
    elif fault == "duplicate_target":
        rows.append(sample("up", job="host-optional", source="smartctl", instance="second", host="compute"))
    elif fault == "unmapped":
        rows[3]["metric"]["status"] = "unavailable"
    elif fault == "wrong_mount":
        local["nova"] = ("/srv", {"sda": "S1"})
    elif fault == "extra_leaf":
        local["nova"][1]["sdb"] = "S2"
    elif fault == "foreign_sample":
        rows[4]["metric"]["host"] = "other"
    elif fault == "cached_readable":
        rows = [r for r in rows if r["metric"]["__name__"] != "smartctl_device"]
    with pytest.raises(acceptance.CheckError):
        acceptance.check("compute", local, rows)


def test_lsblk_finds_all_physical_parents_of_an_lv():
    lv = {"kname": "dm-2", "type": "lvm", "maj:min": "253:2", "children": []}
    disks = [{"kname": name, "maj:min": devno, "type": "disk", "serial": serial,
              "children": [{"kname": name+"1", "maj:min": part, "type": "part", "children": [copy.deepcopy(lv)]}]}
             for name, devno, part, serial in [("sda", "8:0", "8:1", "A"), ("sdb", "8:16", "8:17", "B")]]
    assert acceptance.backing_disks(disks, "253:2") == {"sda": "A", "sdb": "B"}
    with pytest.raises(acceptance.CheckError):
        acceptance.backing_disks(disks, "0:99")


def test_unidentified_unmanaged_smart_device_does_not_hide_a_healthy_expected_disk():
    rows = series("node", "os", "/", "sda", "sda", "S1")
    rows.append(sample("smartctl_device", host="node", instance="ssd:9633", job="host-optional",
                       source="smartctl", device="sdb", model_name="Unmanaged"))
    acceptance.check("node", {"os": ("/", {"sda": "S1"})}, rows)


def test_refuses_token_before_any_remote_plaintext_request(tmp_path):
    token = tmp_path / "token"
    token.write_text("private-example")
    with pytest.raises(acceptance.CheckError, match="TLS is required"):
        acceptance.fetcher("http://192.0.2.1:9090", None, token)


def test_separate_disk_command_and_help():
    result = subprocess.run(["tools/acceptance.sh", "disk", "--help"], capture_output=True, text=True)
    assert result.returncode == 0 and "--consumer" in result.stdout


def test_target_groups_must_have_successful_evaluations():
    def rules():
        return {"data": {"groups": [{"name": "kolla-host-disk", "rules": [
            {"name": name, "health": "ok"} for name in acceptance.DISK_RULES
        ]}]}, "status": "success"}
    acceptance.check_rules(rules())
    for fault in ("missing", "failed"):
        data = rules()
        group = data["data"]["groups"][0]["rules"]
        if fault == "missing":
            group.pop()
        else:
            group[-1]["health"] = "err"
        with pytest.raises(acceptance.CheckError):
            acceptance.check_rules(data)
