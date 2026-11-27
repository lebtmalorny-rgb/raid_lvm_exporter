"""Replay QEMU host snapshots through the exporter and evaluate the resulting Prometheus series."""
import json
from pathlib import Path
import subprocess

import yaml

from kolla_host_exporter.collectors import megaraid
from kolla_host_exporter.config import validate
from kolla_host_exporter.metrics import render
from kolla_host_exporter.scheduler import SnapshotStore


ROOT = Path(__file__).resolve().parents[1]


def test_guest_snapshots_drive_real_alerts(tmp_path, monkeypatch):
    path = tmp_path / "status.json"
    config = validate({"host": {"name": "control-lab"}, "collectors": {
        "megaraid": {"enabled": True, "snapshot_path": str(path)},
    }})
    store = SnapshotStore(config)
    expected = {
        "healthy": [],
        "degraded": [("VolumeDegraded", "mariadb")],
        "offline": [("VolumeOffline", None), ("SourceUnavailable", None)],
        "loss": [("SourceUnavailable", None)],
        "recovered": [],
    }
    checks, scrapes = [], []
    records = (ROOT / "tests/fixtures/megaraid/qemu-snapshots.jsonl").read_text().splitlines()
    assert [json.loads(row)["stage"] for row in records] == list(expected)
    for raw in records:
        record = json.loads(raw)
        envelope = record["snapshot"]
        now = envelope["observed_at"]
        path.write_text(json.dumps(envelope))
        monkeypatch.setattr(megaraid.time, "time", lambda: now)
        store.update("megaraid", megaraid.collect(config, store.previous("megaraid")), now=now)
        lines = render(config, store.view(now=now)).decode().splitlines()
        samples = dict(line.rsplit(" ", 1) for line in lines if line.startswith("kolla_host_megaraid_")
                       or line.startswith('kolla_host_collector_enabled{collector="megaraid"'))
        # Hold each real scrape across the alert's configured grace period.
        scrapes.extend([samples] * 3)
        evaluation = []
        for alert, consumer in expected[record["stage"]]:
            service = f',consumer="{consumer}"' if consumer else ""
            evaluation.append({"labels": '{alertname="KollaHostMegaRAID' + alert + '"' + service + "}", "value": 1})
        checks.append({"expr": 'group by (alertname, consumer) (ALERTS{alertname=~"KollaHostMegaRAID.+",alertstate="firing"})',
                       "eval_time": f"{(len(scrapes)-1)*30}s", "exp_samples": evaluation})

    series = []
    for key in sorted(set().union(*scrapes)):
        values = [scrape.get(key, "stale" if i and key in scrapes[i-1] else "_") for i, scrape in enumerate(scrapes)]
        series.append({"series": key, "values": " ".join(values)})
    case = tmp_path / "guest.test.yml"
    case.write_text(yaml.safe_dump({"rule_files": [str(ROOT / "monitoring/megaraid.rules.yml")],
                                    "evaluation_interval": "30s",
                                    "tests": [{"interval": "30s", "input_series": series, "promql_expr_test": checks}]}))
    subprocess.run([ROOT / "artifacts/promtool", "test", "rules", case], check=True)
