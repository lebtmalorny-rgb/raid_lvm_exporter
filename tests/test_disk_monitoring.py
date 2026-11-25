from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def test_smart_rules_with_prometheus_evaluator():
    monitoring = ROOT / "monitoring"
    assert (monitoring / "disk.rules.yml").is_file(), "missing per-device SMART rules"
    for operation, filename in (("check", "disk.rules.yml"), ("test", "disk-rules.test.yml")):
        result = subprocess.run(
            [ROOT / "artifacts/promtool", operation, "rules", filename],
            cwd=monitoring, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
