"""Consume the fixed reader envelope; OVS subsource failure is explicit data quality."""
import json
import time

from .containers import UnixConnection
from ..model import Result
from ..network_config import expectations
from ..network_policy import evaluate_bond


def collect(config, previous=None):
    opts = config['collectors']['ovs']
    conn = UnixConnection(opts['socket'], opts['timeout'])
    try:
        conn.request('GET', '/v1/ovs/snapshot')
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError('reader response failed')
        limit = min(config['limits']['max_file_bytes'], config['limits']['max_snapshot_bytes'])
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('reader size limit')
        data = json.loads(raw)
    finally:
        conn.close()
    if data.get('schema_version') != 1 or set(data.get('sources', {})) != {'ovsdb', 'runtime'}:
        raise ValueError('reader schema mismatch')
    state = dict(previous or {})
    for source, status in data['sources'].items():
        if type(status.get('success')) is not bool:
            raise ValueError('invalid source status')
        if status['success']:
            state[source] = {k: status[k] for k in ('observed_at', 'observed_mono')}
        elif source in state:
            status.update(state[source])
        status['producer_freshness'] = 'unknown'
    if not isinstance(data.get('items'), list) or not isinstance(data.get('bonds'), list) or len(data['items']) > opts['max_rows']:
        raise ValueError('OVS row limit')
    expected = expectations(config, 'expected_interfaces', 'ovs')
    expected_bonds = expectations(config, 'expected_bonds', 'ovs')
    selected = set(config['network']['interfaces']) | set(expected)
    selected.update(m['name'] for b in data['bonds'] for m in b['members'])
    # Kernel system ports include tap devices; only explicitly chosen uplinks or
    # bond members are selected by default. DPDK types remain visible in inventory.
    observed = {i['name'] for i in data['items']}
    data['items'] = [i for i in data['items'] if i['name'] in selected or i['type'] == 'dpdk']
    missing = set(expected) - observed if data['sources']['ovsdb']['success'] and data.get('complete') else set()
    if len(data['items']) + len(missing) > config['collectors']['network']['max_interfaces'] or len(data['bonds']) > config['collectors']['network']['max_bonds']:
        raise ValueError('OVS selected entity limit')
    for item in data['items']:
        intent = expected.get(item['name'], {})
        item.update(expected=intent, role=intent.get('role', 'unassigned'), maintenance=intent.get('maintenance', False), kind=item['type'] or 'system')
    if data['sources']['ovsdb']['success'] and data.get('complete'):
        for name, intent in expected.items():
            if name not in observed:
                data['items'].append({'name': name, 'backend': 'ovs', 'kind': 'unknown', 'present': 0,
                    'role': intent.get('role', 'unassigned'), 'maintenance': intent.get('maintenance', False), 'expected': intent, 'availability': {}})
    data['bonds'] = [evaluate_bond(b, expected_bonds.get(b['name'])) for b in data['bonds']]
    data['expected_bonds'] = list(expected_bonds.values())
    return Result(data, state=state)
