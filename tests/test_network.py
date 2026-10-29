import importlib
from pathlib import Path

import pytest

from kolla_host_exporter.config import validate


def put(root, path, value):
    p = root / 'class/net' / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(value) + '\n')


def setup(tmp_path, mode='active-backup 1'):
    for name in ['bond0', 'eno1', 'eno2']:
        for attr, val in dict(ifindex=1, flags='0x1003', operstate='up', carrier=1,
                              speed=25000, duplex='full', mtu=9000).items():
            put(tmp_path, name + '/' + attr, val)
    for name, state in [('eno1', 'active'), ('eno2', 'backup')]:
        put(tmp_path, name + '/bonding_slave/mii_status', 'up')
        put(tmp_path, name + '/bonding_slave/state', state)
        put(tmp_path, name + '/bonding_slave/link_failure_count', 3)
    put(tmp_path, 'bond0/bonding/mode', mode)
    put(tmp_path, 'bond0/bonding/slaves', 'eno1 eno2')
    put(tmp_path, 'bond0/bonding/active_slave', 'eno1')
    put(tmp_path, 'bond0/bonding/min_links', 0)
    c = validate({'paths': {'sys': str(tmp_path)}, 'collectors': {'network': {'enabled': True}},
        'network': {'expected_bonds': [{'name': 'bond0', 'backend': 'linux',
            'members': [{'name': 'eno1'}, {'name': 'eno2'}], 'min_ready_members': 2}]}})
    return c


def collect(c):
    try:
        m = importlib.import_module('kolla_host_exporter.collectors.network')
    except ModuleNotFoundError:
        pytest.fail('network collector missing')
    return m.collect(c)


def test_active_backup_includes_ready_spare(tmp_path):
    r = collect(setup(tmp_path))
    b = r.data['bonds'][0]
    assert not r.partial
    assert b['counts'] == {'configured': 2, 'expected': 2, 'link_up': 2, 'eligible': 2}
    assert b['local_forwarding_available'] == 1
    assert b['policy']['min_ready'] == 1
    assert [m['selected'] for m in b['members']] == [True, False]


def test_failed_spare_loses_reserve_not_transport(tmp_path):
    c = setup(tmp_path)
    put(tmp_path, 'eno2/bonding_slave/mii_status', 'down')
    b = collect(c).data['bonds'][0]
    assert b['counts']['eligible'] == 1
    assert b['policy']['min_ready'] == 0
    assert b['local_forwarding_available'] == 1


def test_missing_expected_member_does_not_shrink_norm(tmp_path):
    c = setup(tmp_path)
    put(tmp_path, 'bond0/bonding/slaves', 'eno1')
    b = collect(c).data['bonds'][0]
    assert b['counts']['configured'] == 1
    assert b['counts']['expected'] == 2
    assert b['policy']['expected_members'] == 0


def test_lacp_selected_and_standby_aggregators(tmp_path):
    c = setup(tmp_path, '802.3ad 4')
    put(tmp_path, 'bond0/bonding/ad_aggregator', 7)
    for name, agg, state in [('eno1', 7, 63), ('eno2', 8, 7)]:
        put(tmp_path, name + '/bonding_slave/ad_aggregator_id', agg)
        put(tmp_path, name + '/bonding_slave/ad_actor_oper_port_state', state)
        put(tmp_path, name + '/bonding_slave/ad_partner_oper_port_state', state)
    b = collect(c).data['bonds'][0]
    assert b['counts']['eligible'] == 1
    assert b['local_forwarding_available'] == 1
    assert b['members'][1]['selected'] is False
    assert 'lacp_ok' not in b['members'][1]  # intentional standby is not faulty


def test_carrier_without_lacp_cannot_forward(tmp_path):
    c = setup(tmp_path, '802.3ad 4')
    put(tmp_path, 'bond0/bonding/ad_aggregator', 7)
    for name in ['eno1', 'eno2']:
        put(tmp_path, name + '/bonding_slave/ad_aggregator_id', 7)
        for side in ['actor', 'partner']:
            put(tmp_path, name + '/bonding_slave/ad_' + side + '_oper_port_state', 7)
    b = collect(c).data['bonds'][0]
    assert b['counts']['eligible'] == 0
    assert b['local_forwarding_available'] == 0


def test_missing_lacp_data_is_unknown(tmp_path):
    c = setup(tmp_path, '802.3ad 4')
    put(tmp_path, 'bond0/bonding/ad_aggregator', 7)
    for name in ['eno1', 'eno2']:
        put(tmp_path, name + '/bonding_slave/ad_aggregator_id', 7)
    b = collect(c).data['bonds'][0]
    assert 'eligible' not in b['counts']
    assert 'local_forwarding_available' not in b
    assert 'min_ready' not in b['policy']


def test_no_negative_speed_and_no_virtual_ports_by_default(tmp_path):
    c = setup(tmp_path)
    put(tmp_path, 'eno1/speed', -1)
    put(tmp_path, 'tap-vm/ifindex', 88)
    r = collect(c)
    items = {i['name']: i for i in r.data['items']}
    assert 'tap-vm' not in items
    assert 'speed_bits' not in items['eno1']
    assert items['eno1']['availability']['speed_bits'] == 'not_applicable'


def test_expected_absence_requires_complete_discovery(tmp_path):
    c = setup(tmp_path)
    c['network']['expected_interfaces'] = [{'name': 'eno9', 'backend': 'linux'}]
    r = collect(c)
    assert next(i for i in r.data['items'] if i['name'] == 'eno9')['present'] == 0
    c['collectors']['network']['max_interfaces'] = 1
    r = collect(c)
    assert r.partial and not r.data['complete']
    assert not any(i.get('present') == 0 for i in r.data['items'])


def test_hot_unplug_member_is_partial_not_absent(tmp_path):
    c = setup(tmp_path)
    (tmp_path / 'class/net/eno2/ifindex').unlink()
    r = collect(c)
    assert r.partial
    assert not r.data['complete']


@pytest.mark.parametrize('value', [
    {'interfaces': ['../../etc']},
    {'expected_bonds': [{'name': 'b', 'backend': 'bad'}]},
    {'expected_bonds': [{'name': 'b', 'backend': 'linux', 'min_ready_members': True}]},
    {'expected_interfaces': [{'name': 'e', 'backend': 'linux', 'speed_bits': -2}]},
    {'expected_interfaces': [{'name': 'e', 'backend': 'linux', 'unknown': 1}]},
    {'expected_interfaces': [{'name': 'e', 'backend': 'linux'}, {'name': 'e', 'backend': 'linux'}]},
])
def test_invalid_network_config_rejected(value):
    with pytest.raises(ValueError):
        validate({'network': value})


def test_network_disabled_is_not_required():
    c = validate({})
    assert not c['collectors']['network']['enabled']
    assert not c['collectors']['ovs']['required']
