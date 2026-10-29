import json
from pathlib import Path
import subprocess
import time

from prometheus_client.parser import text_string_to_metric_families
import yaml

from kolla_host_exporter.config import validate
from kolla_host_exporter.metrics import render
from kolla_host_exporter.model import Result
from kolla_host_exporter.scheduler import SnapshotStore
from test_network import setup, collect
import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]


def samples(c, store):
    families = list(text_string_to_metric_families(render(c, store.view()).decode()))
    assert len({f.name for f in families}) == len(families)
    return [s for f in families for s in f.samples]


def test_network_exposition_and_retained_snapshot_failure(tmp_path):
    c = setup(tmp_path)
    store = SnapshotStore(c)
    store.update('network', collect(c))
    ss = samples(c, store)
    assert any(s.name == 'kolla_host_bond_local_forwarding_available' and s.value == 1 for s in ss)
    assert any(s.name == 'kolla_host_bond_members' and s.labels['state'] == 'eligible' and s.value == 2 for s in ss)
    store.fail('network', 'timeout')
    ss = samples(c, store)
    assert not any(s.name == 'kolla_host_bond_policy_satisfied' for s in ss)
    assert not any(s.name == 'kolla_host_bond_local_forwarding_available' for s in ss)
    assert any(s.name == 'kolla_host_bond_health_state' and s.value == 3 for s in ss)


def test_both_backends_have_unique_metric_families(tmp_path):
    c = setup(tmp_path)
    c['collectors']['ovs']['enabled'] = True
    s = SnapshotStore(c)
    s.update('network', collect(c))
    now = time.time()
    s.update('ovs', Result({'items': [], 'bonds': [], 'complete': True, 'expected_bonds': [], 'sources': {
        x: {'success': True, 'observed_at': now, 'observed_mono': time.monotonic()} for x in ('ovsdb', 'runtime')}}))
    ss = samples(c, s)
    assert len([x for x in ss if x.name == 'kolla_host_network_backend_usable']) == 2
    assert len([x for x in ss if x.name == 'kolla_host_ovs_source_success']) == 2


def test_unavailable_ovs_runtime_suppresses_operational_health():
    c = validate({'collectors': {'ovs': {'enabled': True}}})
    s = SnapshotStore(c)
    s.update('ovs', Result({'items': [{'name': 'eth0', 'backend': 'ovs', 'type': '', 'kind': 'system',
        'bridge': 'br0', 'port': 'uplink', 'present': 1, 'role': 'provider', 'link_up': True,
        'statistics': {'rx_bytes': 100}, 'availability': {}}], 'bonds': [], 'complete': True,
        'sources': {'ovsdb': {'success': True, 'observed_at': time.time(), 'observed_mono': time.monotonic()},
                    'runtime': {'success': False}}}))
    ss = samples(c, s)
    assert any(x.name == 'kolla_host_ovs_interface_info' for x in ss)
    assert not any(x.name == 'kolla_host_ovs_interface_link_up' for x in ss)
    assert any(x.name == 'kolla_host_ovs_interface_receive_bytes_total' and x.value == 100 for x in ss)
    assert any(x.name == 'kolla_host_network_backend_usable' and x.value == 0 for x in ss)


def test_network_promtool_rules_and_queries(tmp_path):
    rules = ROOT / 'monitoring/network.rules.yml'
    assert rules.exists(), 'network rules not implemented'
    for args in [('check', 'rules', str(rules)), ('test', 'rules', 'network-rules.test.yml')]:
        p = subprocess.run([str(ROOT / 'artifacts/promtool'), *args], cwd=ROOT / 'monitoring', capture_output=True, text=True)
        assert p.returncode == 0, p.stdout + p.stderr
    dashboard = json.loads((ROOT / 'monitoring/network-ports-bonds.json').read_text())
    assert len([p for p in dashboard['panels'] if p['type'] == 'row']) == 5
    assert {'host', 'backend', 'device', 'bond', 'role'} <= {v['name'] for v in dashboard['templating']['list']}
    expressions = []
    for panel in dashboard['panels']:
        for target in panel.get('targets', []):
            expr = target['expr']
            for k, v in {'$host': 'inventory-a', '$backend': 'linux|ovs', '$device': 'eno1', '$bond': 'bond0',
                         '$role': 'provider', '$__rate_interval': '5m', '$node_target': '[2001:db8::10]:9100'}.items():
                expr = expr.replace(k, v)
            assert '$' not in expr
            expressions.append(expr)
    path = tmp_path / 'queries.yml'
    path.write_text(yaml.safe_dump({'groups': [{'name': 'queries', 'rules': [
        {'record': 'test_' + str(i), 'expr': expr} for i, expr in enumerate(expressions)]}]}))
    p = subprocess.run([str(ROOT / 'artifacts/promtool'), 'check', 'rules', str(path)], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr


def test_inventory_schema_checks_network_entity_shape(tmp_path):
    c = setup(tmp_path)
    store = SnapshotStore(c)
    store.update('network', collect(c))
    doc = store.view()
    schema = json.loads((ROOT / 'schemas/inventory-v1.schema.json').read_text())
    jsonschema.validate(doc, schema)
    doc['collectors']['network']['data']['items'][0]['present'] = 'maybe'
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(doc, schema)
