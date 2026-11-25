import json
from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[1]
MONITORING = ROOT / "monitoring"
PREFIX = "kolla_host_thin_pool_"


def promtool(operation, path):
    result = subprocess.run(
        [ROOT / "artifacts/promtool", operation, "rules", path],
        cwd=MONITORING, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_thin_pool_rules():
    promtool("test", "thin-pool-rules.test.yml")
    promtool("check", "thin-pool.rules.yml")


def test_dashboard_shows_measured_pool_values_for_selected_host(tmp_path):
    dashboard = json.loads((MONITORING / "host-overview.json").read_text())
    panels = {}
    for panel in dashboard["panels"]:
        for target in panel.get("targets", []):
            metric = target["expr"].split("{", 1)[0]
            if metric.startswith(PREFIX):
                panels[metric[len(PREFIX):]] = panel, target

    pool = '{pool="vg-data-tpool"}'
    mode = '{mode="rw",pool="vg-data-tpool"}'
    expected = {
        "source_up": [("{}", 1)],
        "present": [(pool, 1), ('{pool="missing"}', 0)],
        "data_used_ratio": [(pool, 0.75)],
        "metadata_used_ratio": [(pool, 0.20)],
        "mode_info": [(mode, 1)],
        "needs_check": [(pool, 0)],
    }
    assert set(panels) >= set(expected), "missing thin-pool measurements on host overview"
    data_panel = panels["data_used_ratio"][0]
    metadata_panel = panels["metadata_used_ratio"][0]
    assert data_panel["id"] != metadata_panel["id"]
    for panel in [data_panel, metadata_panel]:
        assert panel["fieldConfig"]["defaults"]["unit"] == "percentunit"

    inputs = []
    queries = []
    for metric, observations in expected.items():
        panel, target = panels[metric]
        if metric not in {"data_used_ratio", "metadata_used_ratio"}:
            assert target["instant"], f"current {metric} must not show a prior value"
        for labels, value in observations:
            suffix = labels[1:-1]
            extra = "," + suffix if suffix else ""
            for host in ("compute-a", "compute-b"):
                # Residual values exercise the source guard in each panel.
                samples = "1 0 stale" if metric == "source_up" and host == "compute-a" else f"{value}+0x2"
                inputs.append({
                    "series": f'{PREFIX}{metric}{{host="{host}"{extra}}}',
                    "values": samples,
                })
        if metric not in {"present", "source_up"}:
            mode_label = ',mode="fail"' if metric == "mode_info" else ""
            inputs.append({
                "series": f'{PREFIX}{metric}{{host="compute-a",pool="missing"{mode_label}}}',
                "values": "1+0x2",
            })
        expr = target["expr"].replace("$host", "compute-a")
        for minute in range(3):
            readings = observations if minute == 0 else []
            if metric == "source_up" and minute == 1:
                readings = [("{}", 0)]
            queries.append({
                "eval_time": f"{minute}m",
                "expr": f"sum by (pool,mode) ({expr})",
                "exp_samples": [{"labels": labels, "value": value} for labels, value in readings],
            })
    scenario = {
        "evaluation_interval": "1m",
        "tests": [{"interval": "1m", "input_series": inputs, "promql_expr_test": queries}],
    }
    fixture = tmp_path / "dashboard.test.yml"
    fixture.write_text(yaml.safe_dump(scenario))
    promtool("test", fixture)
