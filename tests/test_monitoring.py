import json
from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PROMTOOL = ROOT / "artifacts/promtool"


def test_prometheus_rules_with_real_evaluator():
    rules = ROOT / "monitoring/host-exporter.rules.yml"
    assert rules.exists(), "rules not implemented"
    assert PROMTOOL.exists(), "install pinned promtool using tools/bootstrap-dev.sh"
    for args in [("check", "rules", str(rules)), ("test", "rules", "rules.test.yml")]:
        p = subprocess.run([str(PROMTOOL), *args], cwd=ROOT / "monitoring", capture_output=True, text=True)
        assert p.returncode == 0, p.stdout + p.stderr


def test_dashboard_queries_parse_and_keep_explicit_source_targets(tmp_path):
    path = ROOT / "monitoring/host-overview.json"
    assert path.exists(), "dashboard not implemented"
    dashboard = json.loads(path.read_text())
    variables = {x["name"]: x for x in dashboard["templating"]["list"]}
    assert set(["host", "node_target", "libvirt_target", "nova_host", "cadvisor_target"]) <= set(variables)
    expressions = []
    values = {"$host": "inventory-a", "$node_target": "[2001:db8::10]:9100",
              "$libvirt_target": "[2001:db8::10]:9177", "$nova_host": "nova-different",
              "$cadvisor_target": "[2001:db8::10]:18080", "$__rate_interval": "5m"}
    for panel in dashboard["panels"]:
        for target in panel.get("targets", []):
            expr = target["expr"]
            for variable, value in values.items():
                expr = expr.replace(variable, value)
            assert "$" not in expr
            expressions.append(expr)
    # Promtool parses every panel expression as a recording rule.
    fixture = tmp_path / "dashboard.rules.yml"
    fixture.write_text(yaml.safe_dump({"groups": [{"name": "dashboard", "rules": [
        {"record": f"dashboard_test_{i}", "expr": e} for i, e in enumerate(expressions)]}]}))
    p = subprocess.run([str(PROMTOOL), "check", "rules", str(fixture)], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr


def test_optional_sources_file_sd_has_no_placeholder_targets():
    profile = ROOT / "monitoring/profiles/optional-sources.yml"
    assert profile.exists(), "optional source profile missing"
    config = yaml.safe_load(profile.read_text())
    assert config["scrape_configs"][0]["file_sd_configs"]
    assert json.loads((ROOT / "monitoring/profiles/optional-targets.json").read_text()) == []
    checked = subprocess.run([str(PROMTOOL), "check", "config", "--syntax-only", str(profile)], capture_output=True, text=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_systemd_profile_supplies_bus_socket_and_preserves_shared_volumes():
    from jinja2.nativetypes import NativeEnvironment
    profile = ROOT / "examples/node-systemd.yml"
    assert profile.exists(), "systemd flag alone cannot reach the host bus"
    config = yaml.safe_load(profile.read_text())
    assert "--collector.systemd" in config["prometheus_node_exporter_cmdline_extras"]
    volumes = NativeEnvironment().from_string(config["prometheus_node_exporter_extra_volumes"]).render(
        prometheus_extra_volumes=["/operator/extra:/extra:ro"])
    assert "/operator/extra:/extra:ro" in volumes
    assert "/run/dbus/system_bus_socket:/run/dbus/system_bus_socket:ro" in volumes
