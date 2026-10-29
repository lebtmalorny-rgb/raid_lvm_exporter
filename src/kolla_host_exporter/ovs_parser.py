"""OVSDB normalization and strict OVS 3.3 unixctl output adapters."""
import re

from .network_config import valid_name
from .network_policy import LACP_FLAGS

STATS = ('rx_bytes', 'tx_bytes', 'rx_packets', 'tx_packets', 'rx_dropped', 'tx_dropped', 'rx_errors', 'tx_errors')


def atom(value):
    if isinstance(value, list):
        if len(value) != 2:
            raise ValueError('invalid OVS atom')
        kind, body = value
        if kind == 'uuid' and isinstance(body, str):
            return body
        if kind == 'set' and isinstance(body, list):
            return [atom(x) for x in body]
        if kind == 'map' and isinstance(body, list):
            result = {}
            for pair in body:
                if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str) or pair[0] in result:
                    raise ValueError('invalid OVS map')
                result[pair[0]] = atom(pair[1])
            return result
        raise ValueError('invalid OVS atom')
    if type(value) not in (str, int, bool):
        raise ValueError('invalid OVS scalar')
    return value


def optional(value, default=None):
    if isinstance(value, list):
        if len(value) > 1:
            raise ValueError('invalid optional set')
        return value[0] if value else default
    return value


def refs(value):
    return value if isinstance(value, list) else [value]


def sections(text):
    if not isinstance(text, str):
        raise ValueError('invalid unixctl text')
    result, current = {}, None
    for line in text.splitlines():
        if not line.strip():
            continue
        header = re.fullmatch(r'---- (.+) ----', line)
        if header:
            name = header[1]
            if not valid_name(name) or name in result:
                raise ValueError('invalid unixctl identity')
            current = []
            result[name] = current
        elif current is None:
            raise ValueError('unknown unixctl output')
        else:
            current.append(line)
    return result


def parse_bonds(text):
    result = {}
    for name, lines in sections(text).items():
        b, member = {'members': {}}, None
        for line in lines:
            m = re.fullmatch(r'member (.+): (enabled|disabled)', line)
            field = re.fullmatch(r'(bond_mode|lacp_status|lacp_fallback_ab): (.+)', line)
            timer = re.fullmatch(r'(updelay|downdelay): (\d+) ms', line)
            if m:
                if not valid_name(m[1]) or m[1] in b['members']:
                    raise ValueError('invalid runtime member')
                member = {'enabled': m[2] == 'enabled', 'active': False}
                b['members'][m[1]] = member
            elif field:
                if field[1] in b:
                    raise ValueError('duplicate runtime field')
                b[field[1]] = field[2]
            elif timer:
                b[timer[1]] = int(timer[2])
            elif line == '  active member' and member is not None:
                member['active'] = True
            elif re.fullmatch(r'  may_enable: (true|false)', line) and member is not None:
                member['may_enable'] = line.endswith('true')
            elif re.fullmatch(r'(bond may use recirculation: (yes|no), Recirc-ID : -?\d+|bond-hash-basis: \d+|lb_output action: (enabled|disabled), bond-id: -?\d+|all members active: (true|false)|next rebalance: -?\d+ ms|active-backup primary: .+|active member mac: [0-9a-f:]+\(.+\)|  (updelay|downdelay) expires in -?\d+ ms|  hash \d+: \d+ kB load)', line):
                continue
            else:
                raise ValueError('unsupported bond output')
        if (b.get('bond_mode') not in ('active-backup', 'balance-tcp', 'balance-slb') or
                b.get('lacp_status') not in ('off', 'configured', 'negotiated') or
                b.get('lacp_fallback_ab') not in ('true', 'false') or
                not b['members'] or any('may_enable' not in m for m in b['members'].values())):
            raise ValueError('incomplete bond output')
        result[name] = b
    return result


def parse_lacp(text):
    result = {}
    flags = set(LACP_FLAGS) - {'synchronization'} | {'synchronized'}
    for name, lines in sections(text).items():
        b, member = {'members': {}}, None
        for line in lines:
            m = re.fullmatch(r'member: (.+): (current|expired|defaulted) (attached|detached)', line)
            state = re.fullmatch(r'  (actor|partner) state:(.*)', line)
            if m:
                if not valid_name(m[1]) or m[1] in b['members']:
                    raise ValueError('invalid LACP identity')
                member = {'attached': m[3] == 'attached', 'lacp_status': m[2], 'lacp_state': {}}
                b['members'][m[1]] = member
            elif state and member is not None:
                words = state[2].split()
                if set(words) - flags or state[1] in member['lacp_state']:
                    raise ValueError('invalid LACP state')
                words = ['synchronization' if w == 'synchronized' else w for w in words]
                member['lacp_state'][state[1]] = {f: f in words for f in LACP_FLAGS}
            elif re.fullmatch(r'  status: (active|passive)( negotiated)?', line):
                b['negotiated'] = line.endswith(' negotiated')
            elif re.fullmatch(r'  lacp_time: (fast|slow)', line):
                b['lacp_time'] = line.split(': ')[1]
            elif re.fullmatch(r'  (sys_id: [0-9a-f:]+|sys_priority: \d+|aggregation key: (\d+|none)|port_id: \d+|port_priority: \d+|may_enable: (true|false)|(actor|partner) (sys_id: [0-9a-f:]+|(sys_priority|port_id|port_priority|key): \d+))', line):
                # Identity details stay in bounded inventory, never metric labels.
                if member is not None and re.match(r'  (actor|partner) ', line):
                    key, value = line.strip().split(': ', 1)
                    member[key.replace(' ', '_')] = value
            else:
                raise ValueError('unsupported LACP output')
        if 'negotiated' not in b or 'lacp_time' not in b or any(set(m['lacp_state']) != {'actor', 'partner'} for m in b['members'].values()):
            raise ValueError('incomplete LACP output')
        result[name] = b
    return result


def validate_version(version):
    if not isinstance(version, str) or not re.fullmatch(r'ovs-vswitchd \(Open vSwitch\) 3\.3\.\d+(?:[-+][A-Za-z0-9_.-]+)?\s*', version):
        raise ValueError('unsupported OVS version')


def normalize(rows, bond_text=None, lacp_text=None, version=None, max_rows=4096):
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError('invalid OVS transaction')
    tables = []
    total = 0
    for table in rows:
        if not isinstance(table, dict) or 'error' in table or not isinstance(table.get('rows'), list):
            raise ValueError('invalid OVS rows')
        total += len(table['rows'])
        if total > max_rows:
            raise ValueError('OVS row limit')
        decoded = {}
        for row in table['rows']:
            d = {k: atom(v) for k, v in row.items()}
            if not isinstance(d.get('_uuid'), str) or d['_uuid'] in decoded:
                raise ValueError('invalid OVS UUID')
            if 'name' in d and not valid_name(d['name']):
                raise ValueError('unsupported OVS name')
            decoded[d['_uuid']] = d
        tables.append(decoded)
    roots, bridges, ports, interfaces = tables
    if len(roots) != 1:
        raise ValueError('invalid OVS root')
    root = next(iter(roots.values()))
    runtime = bond_text is not None
    if runtime:
        validate_version(version)
        runtime_bonds, lacps = parse_bonds(bond_text), parse_lacp(lacp_text)
    items, bonds, used_ports, used_interfaces = [], [], set(), set()
    try:
        for bridge_id in refs(root['bridges']):
            bridge = bridges[bridge_id]
            for port_id in refs(bridge['ports']):
                if port_id in used_ports:
                    raise ValueError('ambiguous OVS port')
                used_ports.add(port_id)
                port = ports[port_id]
                members = []
                for interface_id in refs(port['interfaces']):
                    if interface_id in used_interfaces:
                        raise ValueError('ambiguous OVS interface')
                    used_interfaces.add(interface_id)
                    iface = interfaces[interface_id]
                    item = {'name': iface['name'], 'uuid': interface_id, 'bridge': bridge['name'], 'port': port['name'],
                            'backend': 'ovs', 'type': iface.get('type', ''), 'present': 1, 'availability': {}, 'statistics': {}}
                    for source, dest in [('link_state', 'link_up'), ('admin_state', 'admin_up')]:
                        value = optional(iface.get(source))
                        if value in ('up', 'down'):
                            item[dest] = value == 'up'
                    for source, dest in [('link_speed', 'speed_bits'), ('mtu', 'mtu')]:
                        value = optional(iface.get(source))
                        if type(value) is int and value > 0:
                            item[dest] = value
                    for key in ('duplex', 'lacp_current', 'error'):
                        value = optional(iface.get(key))
                        if value is not None:
                            if key == 'error':
                                value = str(value)[:512]
                            item[key] = value
                    stats = iface.get('statistics', {})
                    for key in STATS:
                        if type(stats.get(key)) is int and stats[key] >= 0:
                            item['statistics'][key] = stats[key]
                    items.append(item)
                    members.append({k: item[k] for k in ('name', 'link_up', 'speed_bits', 'mtu') if k in item})
                if len(members) < 2:
                    continue
                b = {'name': port['name'], 'backend': 'ovs', 'bridge': bridge['name'], 'members': members,
                     'mode': optional(port.get('bond_mode'), 'active-backup'), 'runtime_complete': runtime,
                     'lacp_enabled': optional(port.get('lacp'), 'off') != 'off'}
                if runtime:
                    r = runtime_bonds[b['name']]
                    if r['bond_mode'] != b['mode'] or set(r['members']) != {m['name'] for m in members}:
                        raise ValueError('OVS observation changed')
                    if (r['lacp_status'] != 'off') != b['lacp_enabled']:
                        raise ValueError('OVS LACP observation changed')
                    b['fallback_active'] = r['lacp_status'] == 'configured' and r['lacp_fallback_ab'] == 'true'
                    b['effective_mode'] = 'active-backup' if b['fallback_active'] else b['mode']
                    b['updelay'], b['downdelay'] = r.get('updelay'), r.get('downdelay')
                    b['lacp_status'] = r['lacp_status']
                    if b['lacp_enabled']:
                        lacp = lacps[b['name']]
                        if set(lacp['members']) != {m['name'] for m in members} or lacp['negotiated'] != (r['lacp_status'] == 'negotiated'):
                            raise ValueError('OVS LACP observation changed')
                        b['lacp_time'] = lacp['lacp_time']
                    for m in members:
                        m.update(r['members'][m['name']])
                        if b['lacp_enabled']:
                            m.update(lacps[b['name']]['members'][m['name']])
                        m['selected'] = m['active'] if b['effective_mode'] == 'active-backup' else m.get('attached', m['enabled'])
                bonds.append(b)
    except (KeyError, TypeError) as error:
        raise ValueError('incomplete OVS topology/runtime') from error
    if len({i['name'] for i in items}) != len(items):
        raise ValueError('duplicate OVS interface name')
    return {'items': items, 'bonds': bonds, 'complete': True, 'ovs_version': optional(root.get('ovs_version'), ''),
            'stats_update_interval_ms': root.get('other_config', {}).get('stats-update-interval', '5000')}
