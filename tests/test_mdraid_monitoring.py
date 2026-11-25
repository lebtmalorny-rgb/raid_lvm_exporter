import json
from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[1]
MONITORING = ROOT / "monitoring"
PREFIX = "kolla_host_mdraid_"
BINDING = "kolla_host_disk_consumer_mdraid_info"
ALL_CONSUMERS = "Consumers and backing MD arrays"
DEGRADED_CONSUMERS = "Consumers on degraded MD arrays"


def promtool(operation, filename):
    result = subprocess.run(
        [ROOT / "artifacts/promtool", operation, "rules", filename],
        cwd=MONITORING, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_mdraid_alerts():
    assert (MONITORING / "mdraid.rules.yml").is_file(), "missing MD array alert rules"
    promtool("check", "mdraid.rules.yml")
    promtool("test", "mdraid-rules.test.yml")


def test_dashboard_mdraid_queries(tmp_path):
    dashboard = json.loads((MONITORING / "host-overview.json").read_text())
    targets = {}
    for panel in dashboard["panels"]:
        for target in panel.get("targets", []):
            metric = target["expr"].split("{", 1)[0]
            if metric == BINDING:
                targets[panel["title"]] = panel, target
            elif metric.startswith(PREFIX):
                targets[metric] = panel, target

    array = 'array="md0"'
    service = array + ',consumer="mariadb",mountpoint="/var/lib/mysql"'
    data = {
        PREFIX + "source_up": [("", "1 1 0 1")],
        PREFIX + "present": [(array, "1 1 1"), ('array="missing"', "0 0 0")],
        PREFIX + "array_info": [(array + ',level="raid1",state="active"', "1 1 1")],
        PREFIX + "degraded_disks": [(array, "1 0 1")],
        PREFIX + "sync_action_info": [(array + ',action="recover"', "1 stale 1"),
                                       (array + ',action="idle"', "_ 1 stale")],
        # The previous percentage must disappear as soon as the array is idle.
        PREFIX + "sync_completed_ratio": [(array, "0.375 0.375 0.8")],
        PREFIX + "member_info": [(array + ',device="sda1",state="in_sync"', "1 1 1")],
        # A residual binding at minute 3 must disappear with an unavailable disk observation.
        BINDING: [(service, "1 1 1 1")],
    }
    required_panels = (data.keys() - {BINDING}) | {ALL_CONSUMERS, DEGRADED_CONSUMERS}
    assert required_panels <= targets.keys(), "missing host overview MD measurements"
    progress_panel = targets[PREFIX + "sync_completed_ratio"][0]
    assert progress_panel["fieldConfig"]["defaults"]["unit"] == "percentunit"
    inputs = []
    for metric, observations in data.items():
        for labels, samples in observations:
            for host in ("selected", "other"):
                extra = "," + labels if labels else ""
                inputs.append({"series": f'{metric}{{host="{host}"{extra}}}', "values": samples})
    # An observed MD dependency survives unavailable physical leaf device details.
    for host in ("selected", "other"):
        status = f'kolla_host_disk_consumer_status{{host="{host}",consumer="mariadb",status='
        inputs.append({"series": status + '"unsupported_device"}', "values": "1 stale 1 stale"})
        inputs.append({"series": status + '"mapped"}', "values": "_ 1 stale"})
        inputs.append({"series": status + '"unavailable"}', "values": "_ _ _ 1"})
    # This endpoint reports an empty inventory. Its leftover consumer mapping
    # shares both host and array with a degraded array on the primary endpoint.
    other_targets = [('job="other-job"', 1), ('instance="other-instance"', 1)]
    for labels, _ in other_targets:
        inputs.append({"series": f'{BINDING}{{host="selected",{labels},{service}}}', "values": "1 1 1"})
        inputs.append({"series": f'{PREFIX}source_up{{host="selected",{labels}}}', "values": "1 1 1"})

    def expect(metric, minute, results):
        panel, target = targets[metric]
        if panel["type"] != "timeseries":
            assert target["instant"], f"{metric} must use current values"
        expr = target["expr"].replace("$host", "selected")
        return {
            "expr": f"sum without (host) ({expr})",
            "eval_time": f"{minute}m",
            "exp_samples": [{"labels": "{" + labels + "}", "value": value} for labels, value in results],
        }

    checks = [
        expect(PREFIX + "source_up", 0, [("", 1), *other_targets]),
        expect(PREFIX + "present", 0, [(array, 1), ('array="missing"', 0)]),
        expect(PREFIX + "array_info", 0, [(array + ',level="raid1",state="active"', 1)]),
        expect(PREFIX + "degraded_disks", 0, [(array, 1)]),
        expect(PREFIX + "sync_action_info", 0, [(array + ',action="recover"', 1)]),
        expect(PREFIX + "sync_completed_ratio", 0, [(array, 0.375)]),
        expect(PREFIX + "member_info", 0, [(array + ',device="sda1",state="in_sync"', 1)]),
        expect(ALL_CONSUMERS, 0, [(service, 1)]),
        expect(ALL_CONSUMERS, 1, [(service, 1)]),
        expect(ALL_CONSUMERS, 2, [(service, 1)]),
        expect(ALL_CONSUMERS, 3, []),
        expect(DEGRADED_CONSUMERS, 0, [(service, 1)]),
        expect(DEGRADED_CONSUMERS, 1, []),
        expect(DEGRADED_CONSUMERS, 2, []),
        expect(DEGRADED_CONSUMERS, 3, []),
        expect(PREFIX + "sync_completed_ratio", 1, []),
    ]
    for metric in data.keys() - {BINDING}:
        readings = [("", 0), *other_targets] if metric == PREFIX + "source_up" else []
        checks.append(expect(metric, 2, readings))
    fixture = tmp_path / "dashboard.test.yml"
    fixture.write_text(yaml.safe_dump({
        "evaluation_interval": "1m",
        "tests": [{"interval": "1m", "input_series": inputs, "promql_expr_test": checks}],
    }))
    promtool("test", fixture)
