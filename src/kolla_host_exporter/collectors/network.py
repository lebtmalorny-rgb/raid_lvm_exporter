"""Unprivileged, bounded host sysfs network inventory. Kernel counters stay in Node."""
import errno
import os
from pathlib import Path

from .common import read
from ..model import Result
from ..network_config import expectations, valid_name
from ..network_policy import evaluate_bond, lacp_flags


def attribute(path, key, item, config, convert=str):
    try:
        raw = read(path, config)
        value = convert(raw)
        if value is None:
            item['availability'][key] = 'not_applicable'
        else:
            item[key] = value
            item['availability'][key] = 'available'
    except PermissionError:
        item['availability'][key] = 'denied'
    except FileNotFoundError:
        item['availability'][key] = 'missing'
    except OSError as error:
        item['availability'][key] = 'not_applicable' if error.errno == errno.EINVAL else 'unavailable'
    except (ValueError, IndexError):
        item['availability'][key] = 'invalid'


def choice(*options):
    def parse(raw):
        if raw not in options:
            raise ValueError('invalid enum')
        return raw
    return parse


def bit(raw):
    return choice('0', '1')(raw) == '1'


def interface(root, name, config, expected=None):
    p = root / name
    item = {'name': name, 'backend': 'linux', 'present': 1, 'availability': {},
            'role': (expected or {}).get('role', 'unassigned'),
            'maintenance': (expected or {}).get('maintenance', False), 'expected': expected or {}}
    item['kind'] = ('bond' if (p / 'bonding').is_dir() else 'vf' if (p / 'device/physfn').exists()
                    else 'physical' if (p / 'device').exists() else 'unknown')
    attrs = [('ifindex', 'ifindex', int), ('flags', 'admin_up', lambda x: bool(int(x, 0) & 1)),
             ('operstate', 'operstate', choice('unknown', 'notpresent', 'down', 'lowerlayerdown', 'testing', 'dormant', 'up')),
             ('carrier', 'carrier', bit), ('speed', 'speed_bits', lambda x: int(x) * 1000000 if 0 < int(x) < 2**32 - 1 else None),
             ('duplex', 'duplex', choice('full', 'half', 'unknown')), ('mtu', 'mtu', int)]
    for source, key, convert in attrs:
        attribute(p / source, key, item, config, convert)
    for relation in ('master', 'device'):
        if (p / relation).is_symlink():
            item[relation] = os.path.basename(os.readlink(p / relation))
    return item


def collect(config, previous=None):
    root = Path(config['paths']['sys']) / 'class/net'
    opts = config['collectors']['network']
    maximum = min(opts['max_interfaces'], config['limits']['max_records'])
    expected = expectations(config, 'expected_interfaces', 'linux')
    expected_bonds = expectations(config, 'expected_bonds', 'linux')
    # Cap enumeration as well as serialization. Never sort an unbounded host directory.
    names, complete = set(), True
    with os.scandir(root) as entries:
        for entry in entries:
            if len(names) >= config['limits']['max_records']:
                complete = False
                break
            if not valid_name(entry.name):
                complete = False
                continue
            names.add(entry.name)
    bonds = sorted(n for n in names if (root / n / 'bonding').is_dir())
    if len(bonds) > opts['max_bonds']:
        complete = False
        bonds = bonds[:opts['max_bonds']]
    selected = set(config['network']['interfaces']) | set(expected) | set(expected_bonds) | set(bonds)
    selected |= {n for n in names if (root / n / 'device').exists()}
    members_by_bond = {}
    for name in bonds:
        try:
            members = read(root / name / 'bonding/slaves', config).split()
            if len(members) > maximum or any(not valid_name(n) for n in members) or len(set(members)) != len(members):
                raise ValueError('invalid bond members')
            members_by_bond[name] = members
            selected.update(members)
        except (OSError, ValueError):
            complete = False
    if len(selected) > maximum:
        complete = False
    items = {}
    for name in sorted(selected)[:maximum]:
        if name not in names:
            continue
        item = interface(root, name, config, expected.get(name))
        if 'ifindex' not in item:
            complete = False
        items[name] = item
    result_bonds = []
    for name, member_names in members_by_bond.items():
        if name not in items or any(n not in items or 'ifindex' not in items[n] for n in member_names):
            complete = False
            continue
        b = {'name': name, 'backend': 'linux', 'members': [], 'availability': {}}
        p = root / name / 'bonding'
        for attr in ('mode', 'primary', 'active_slave', 'xmit_hash_policy'):
            attribute(p / attr, attr, b, config, lambda x: x.split()[0] if x else '')
        for attr in ('miimon', 'arp_interval', 'min_links', 'ad_aggregator'):
            attribute(p / attr, attr, b, config, int)
        if 'carrier' in items[name]:
            b['carrier'] = items[name]['carrier']
        for member in member_names:
            m = {k: v for k, v in items[member].items() if k in ('name', 'speed_bits', 'mtu')}
            m['availability'] = {}
            base = root / member / 'bonding_slave'
            attribute(base / 'mii_status', 'link_up', m, config, lambda x: choice('up', 'down')(x) == 'up')
            attribute(base / 'link_failure_count', 'link_failures', m, config, int)
            attribute(base / 'state', 'state', m, config, choice('active', 'backup'))
            if b.get('mode') == 'active-backup' and 'active_slave' in b:
                m['selected'] = b['active_slave'] == member
            if b.get('mode') == '802.3ad':
                attribute(base / 'ad_aggregator_id', 'aggregator_id', m, config, int)
                if 'ad_aggregator' in b and 'aggregator_id' in m:
                    m['selected'] = b['ad_aggregator'] > 0 and b['ad_aggregator'] == m['aggregator_id']
                m['lacp_state'] = {}
                for side in ('actor', 'partner'):
                    key = side + '_state'
                    attribute(base / ('ad_' + side + '_oper_port_state'), key, m, config, lambda x: lacp_flags(int(x)))
                    if key in m:
                        m['lacp_state'][side] = m.pop(key)
            b['members'].append(m)
        result_bonds.append(evaluate_bond(b, expected_bonds.get(name)))
    # Recheck the directory identity of selected objects after reading their fields.
    for name, item in items.items():
        try:
            if int(read(root / name / 'ifindex', config)) != item.get('ifindex'):
                complete = False
        except (OSError, ValueError):
            complete = False
    if complete:
        for name, intent in expected.items():
            if name not in names:
                items[name] = {'name': name, 'backend': 'linux', 'present': 0, 'kind': 'unknown',
                              'role': intent.get('role', 'unassigned'), 'maintenance': intent.get('maintenance', False),
                              'expected': intent, 'availability': {}}
    return Result({'items': list(items.values()), 'bonds': result_bonds, 'complete': complete,
                   'expected_bonds': list(expected_bonds.values())}, partial=not complete,
                  skipped=int(not complete))
