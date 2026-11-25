"""Evaluate the shipped rules against scrapes captured from the QEMU Linux guest."""
import json
from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_alert_lifecycle_on_linux_guest_measurements(tmp_path):
    fixture = ROOT / "tests/fixtures/mdraid/qemu-observations.jsonl"
    stages = {row["stage"]: row for row in map(json.loads, fixture.read_text().splitlines())}
    expected = {
        "standalone": [],
        "healthy": [],
        "degraded": ["Degraded"],
        "recovering": ["Degraded", "Recovering"],
        "recovered": [],
        "missing": ["Missing"],
    }
    scrapes = []
    checks = []
    for stage, alerts in expected.items():
        sample = dict(line.rsplit(" ", 1) for line in stages[stage]["metrics"])
        # Hold each real observation across the one-minute alert duration.
        scrapes.extend([sample] * 3)
        checks.append({
            "expr": 'group by (alertname) (ALERTS{alertname=~"KollaHostMdraid.+",alertstate="firing"})',
            "eval_time": f"{(len(scrapes) - 1) * 30}s",
            "exp_samples": [{"labels": '{alertname="KollaHostMdraid' + alert + '"}', "value": 1}
                            for alert in alerts],
        })
    series = []
    for key in sorted(set().union(*scrapes)):
        values = []
        for index, scrape in enumerate(scrapes):
            if key in scrape:
                values.append(scrape[key])
            else:
                values.append("stale" if index and key in scrapes[index - 1] else "_")
        series.append({"series": key, "values": " ".join(values)})
    case = tmp_path / "qemu-rules.test.yml"
    case.write_text(yaml.safe_dump({
        "rule_files": [str(ROOT / "monitoring/mdraid.rules.yml")],
        "evaluation_interval": "30s",
        "tests": [{"interval": "30s", "input_series": series, "promql_expr_test": checks}],
    }))
    result = subprocess.run([ROOT / "artifacts/promtool", "test", "rules", case],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
