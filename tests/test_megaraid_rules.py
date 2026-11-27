from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def test_megaraid_rules():
    for operation, filename in (
        ("check", "megaraid.rules.yml"),
        ("test", "megaraid-rules.test.yml"),
    ):
        result = subprocess.run(
            [ROOT / "artifacts/promtool", operation, "rules", filename],
            cwd=ROOT / "monitoring", capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
