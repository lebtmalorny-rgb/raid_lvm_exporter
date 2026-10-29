"""Single family per name across backends; unhealthy sources cannot emit healthy policy."""
from collections import defaultdict
import time

from .network_config import expectations


def emit_network_metrics(metric, config, entries, generated_at):
    rows = defaultdict(list)

    def add(name, labels, values, value, counter=False):
        rows[(name, tuple(labels), counter)].append((values, float(value)))

    for collector, backend in [('network', 'linux'), ('ovs', 'ovs')]:
        e = entries.get(collector)
        if not e or not e['enabled']:
            continue
        d = e['data']
        current = e['status'] == 'success' and not e['stale'] and bool(e['last_success'])
        discovery = current and d.get('complete', False)
        operational = discovery
        if backend == 'ovs':
            usable = {}
            for source in ('ovsdb', 'runtime'):
                status = d.get('sources', {}).get(source, {})
                age = max(0, time.monotonic() - status['observed_mono']) if 'observed_mono' in status else None
                good = current and status.get('success', False) and age is not None and age < 2 * config['collectors']['ovs']['interval']
                usable[source] = good
                add('ovs_source_success', ['source'], [source], good)
                if age is not None:
                    add('ovs_snapshot_age_seconds', ['source'], [source], age)
            discovery = discovery and usable['ovsdb']
            operational = discovery and usable['runtime']
        add('network_backend_usable', ['backend'], [backend], operational)
        add('network_discovery_usable', ['backend'], [backend], discovery)
        intents = expectations(config, 'expected_interfaces', backend)
        items = {x['name']: x for x in d.get('items', [])}
        for name in sorted(set(items) | set(intents)):
            item = items.get(name, {})
            intent = intents.get(name, item.get('expected', {}))
            labels, values = ['backend', 'device'], [backend, name]
            maintenance = intent.get('maintenance', False)
            add('network_interface_maintenance', labels, values, maintenance)
            state = 3
            if discovery:
                add('network_interface_info', labels + ['kind', 'role'], values + [item.get('kind', 'unknown'), intent.get('role', item.get('role', 'unassigned'))], 1)
                if 'present' in item:
                    add('network_interface_present', labels, values, item['present'])
                    if item['present'] == 0:
                        state = 0
                if intent:
                    add('network_interface_expected_up', labels, values, intent.get('admin_up', True))
                    for key in ('speed_bits', 'mtu'):
                        if key in intent:
                            add('network_expected_' + key, labels, values, intent[key])
                for feature, reason in item.get('availability', {}).items():
                    add('network_feature_available', ['backend', 'entity', 'feature'], [backend, name, feature], reason == 'available')
                if backend == 'ovs' and 'bridge' in item:
                    ovs_labels = ['bridge', 'port', 'interface']
                    ovs_values = [item['bridge'], item['port'], name]
                    add('ovs_interface_info', ovs_labels + ['type'], ovs_values + [item.get('type', '')], 1)
                    for key, suffix in [('rx_bytes', 'receive_bytes'), ('tx_bytes', 'transmit_bytes'),
                                        ('rx_packets', 'receive_packets'), ('tx_packets', 'transmit_packets'),
                                        ('rx_dropped', 'receive_dropped'), ('tx_dropped', 'transmit_dropped'),
                                        ('rx_errors', 'receive_errors'), ('tx_errors', 'transmit_errors')]:
                        if key in item.get('statistics', {}):
                            add('ovs_interface_' + suffix + '_total', ovs_labels, ovs_values, item['statistics'][key], True)
                    if operational:
                        for key in ('link_up', 'lacp_current'):
                            if key in item:
                                add('ovs_interface_' + key, ovs_labels, ovs_values, item[key])
                if operational:
                    link = item.get('carrier', item.get('link_up'))
                    if link is not None:
                        add('network_interface_carrier', labels, values, link)
                    for key in ('admin_up', 'speed_bits', 'mtu'):
                        if key in item:
                            add('network_interface_' + key, labels, values, item[key])
                    if link is not None and item.get('present'):
                        state = 2 if link else 0
                        if intent.get('admin_up') is False:
                            state = 5
                        elif any(key in intent and key in item and intent[key] != item[key] for key in ('speed_bits', 'mtu')):
                            state = 1
            add('network_interface_health_state', labels, values, 4 if maintenance else state)
        bond_intents = expectations(config, 'expected_bonds', backend)
        bonds = {b['name']: b for b in d.get('bonds', [])}
        for name in sorted(set(bonds) | set(bond_intents)):
            b = bonds.get(name)
            intent = bond_intents.get(name, {})
            labels, values = ['backend', 'bond'], [backend, name]
            maintenance = intent.get('maintenance', False)
            add('bond_maintenance', labels, values, maintenance)
            state = 3
            if discovery:
                add('bond_present', labels, values, b is not None)
                if not b:
                    state = 0
                else:
                    add('bond_info', labels + ['mode', 'role'], values + [b.get('mode', 'unknown'), b.get('role', 'unassigned')], 1)
                    for m in b['members']:
                        add('bond_member_info', labels + ['device'], values + [m['name']], 1)
                    for m in intent.get('members', []):
                        add('bond_expected_member_info', labels + ['device', 'role'], values + [m['name'], m.get('role', 'any')], 1)
                    if operational:
                        for key, val in b.get('counts', {}).items():
                            add('bond_members', labels + ['state'], values + [key], val)
                        for key, val in b.get('policy', {}).items():
                            add('bond_policy_satisfied', labels + ['check'], values + [key], val)
                        if 'fallback_active' in b:
                            add('bond_lacp_fallback_active', labels, values, b['fallback_active'])
                        for key in ('miimon', 'arp_interval', 'min_links', 'ad_aggregator', 'updelay', 'downdelay'):
                            if b.get(key) is not None:
                                add('bond_' + key, labels, values, b[key])
                        if 'local_forwarding_available' in b:
                            available = b['local_forwarding_available']
                            add('bond_local_forwarding_available', labels, values, available)
                            state = 0 if not available else 1 if 0 in b.get('policy', {}).values() else 2
                        for m in b['members']:
                            mlabels, mvalues = labels + ['device'], values + [m['name']]
                            for key in ('link_up', 'selected', 'eligible', 'enabled', 'attached', 'lacp_ok'):
                                if key in m:
                                    add('bond_member_' + key, mlabels, mvalues, m[key])
                            add('bond_member_lacp_fast', mlabels, mvalues, b.get('lacp_time') == 'fast' or
                                bool(m.get('lacp_state', {}).get('actor', {}).get('timeout')))
                            if 'link_failures' in m:
                                add('bond_link_failures_total', mlabels, mvalues, m['link_failures'], True)
                            for side, flags in m.get('lacp_state', {}).items():
                                for flag, val in flags.items():
                                    add('bond_member_lacp_state', mlabels + ['side', 'flag'], mvalues + [side, flag], val)
            add('bond_health_state', labels, values, 4 if maintenance else state)
    for (name, labels, counter), values in rows.items():
        metric(name, name.replace('_', ' ') + ' (local observation)', values, labels, counter=counter)
