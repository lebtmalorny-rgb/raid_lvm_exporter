"""Bounded operator intent, shared by Linux and OVS diagnostics."""
from pathlib import Path
import re


def valid_name(value):
    return isinstance(value, str) and value not in ('.', '..') and bool(
        re.fullmatch(r'[A-Za-z0-9_.:-]{1,64}', value))


def _positive(value, maximum):
    return type(value) is int and 0 < value <= maximum


def validate_network(config):
    n = config['network']
    selected = n['interfaces']
    if (not isinstance(selected, list) or len(selected) > 256 or
            any(not valid_name(x) for x in selected) or len(set(selected)) != len(selected)):
        raise ValueError('invalid network interfaces')
    for section, maximum in [('expected_interfaces', 256), ('expected_bonds', 64)]:
        records = n[section]
        if not isinstance(records, list) or len(records) > maximum:
            raise ValueError('invalid network expectations')
        seen = set()
        for item in records:
            common = {'name', 'backend', 'role', 'maintenance', 'speed_bits', 'mtu'}
            extra = {'members', 'min_ready_members', 'allow_lacp_fallback'} if section == 'expected_bonds' else {'admin_up'}
            if not isinstance(item, dict) or set(item) - common - extra:
                raise ValueError('invalid network expectation fields')
            if not valid_name(item.get('name')) or item.get('backend') not in ('linux', 'ovs'):
                raise ValueError('invalid network entity')
            key = (item['backend'], item['name'])
            if key in seen:
                raise ValueError('duplicate network expectation')
            seen.add(key)
            if not valid_name(item.get('role', 'custom')):
                raise ValueError('invalid network role')
            for flag in ('maintenance', 'admin_up', 'allow_lacp_fallback'):
                if flag in item and type(item[flag]) is not bool:
                    raise ValueError('invalid network boolean')
            for key, limit in [('speed_bits', 10**15), ('mtu', 10**6), ('min_ready_members', 256)]:
                if key in item and not _positive(item[key], limit):
                    raise ValueError('invalid network expectation number')
            if 'members' in item:
                members = item['members']
                if not isinstance(members, list) or not members or len(members) > 256:
                    raise ValueError('invalid expected bond members')
                names = set()
                for member in members:
                    if (not isinstance(member, dict) or set(member) - {'name', 'role'} or
                            not valid_name(member.get('name')) or member.get('role', 'any') not in ('any', 'forwarding', 'standby')):
                        raise ValueError('invalid expected bond member')
                    if member['name'] in names:
                        raise ValueError('duplicate expected member')
                    names.add(member['name'])
    for collector, key, maximum in [('network', 'max_interfaces', 256), ('network', 'max_bonds', 64), ('ovs', 'max_rows', 4096)]:
        if not _positive(config['collectors'][collector][key], maximum):
            raise ValueError('invalid network collection limit')
    path = config['collectors']['ovs']['socket']
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError('OVS reader socket must be absolute')


def expectations(config, section, backend):
    return {x['name']: x for x in config['network'][section] if x['backend'] == backend}
