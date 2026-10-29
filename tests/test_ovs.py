import importlib
import io
import json
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import time

import pytest

from kolla_host_exporter.config import validate
from kolla_host_exporter.network_policy import evaluate_bond

FIX = Path(__file__).parent / 'fixtures/ovs'


def mod(name):
    try:
        return importlib.import_module('kolla_host_exporter.' + name)
    except ModuleNotFoundError:
        pytest.fail('missing OVS component: ' + name)


def database():
    uuid = lambda x: ['uuid', x]
    refs = lambda *xs: ['set', [uuid(x) for x in xs]]
    return [
        {'rows': [{'_uuid': uuid('root'), 'bridges': refs('br'), 'ovs_version': '3.3.0',
                   'other_config': ['map', [['stats-update-interval', '5000']]]}]},
        {'rows': [{'_uuid': uuid('br'), 'name': 'br-provider', 'ports': refs('port')}]},
        {'rows': [{'_uuid': uuid('port'), 'name': 'uplink', 'interfaces': refs('i1', 'i2'),
                   'bond_mode': 'balance-tcp', 'lacp': 'active', 'other_config': ['map', [['lacp-fallback-ab', 'true']]]}]},
        {'rows': [{'_uuid': uuid('i' + str(n)), 'name': 'eno' + str(n), 'type': '',
                   'admin_state': 'up', 'link_state': 'up', 'link_speed': 25000000000,
                   'duplex': 'full', 'mtu': 9000, 'lacp_current': True,
                   'statistics': ['map', [['rx_bytes', 100], ['tx_bytes', 200], ['rx_errors', 0]]],
                   'error': ['set', []]} for n in [1, 2]]}]


def test_ovs_uuid_joins_and_lacp_readiness():
    p = mod('ovs_parser')
    data = p.normalize(database(), (FIX / 'bond-show.txt').read_text(), (FIX / 'lacp-show.txt').read_text(), 'ovs-vswitchd (Open vSwitch) 3.3.0')
    assert data['items'][0]['bridge'] == 'br-provider'
    assert data['items'][0]['statistics']['rx_bytes'] == 100
    b = evaluate_bond(data['bonds'][0], {'min_ready_members': 2})
    assert b['counts']['eligible'] == 2
    assert b['local_forwarding_available'] == 1


def test_fallback_is_not_transport_down():
    p = mod('ovs_parser')
    bond = (FIX / 'bond-show.txt').read_text().replace('lacp_status: negotiated', 'lacp_status: configured')
    lacp = (FIX / 'lacp-show.txt').read_text().replace('active negotiated', 'active')
    data = p.normalize(database(), bond, lacp, 'ovs-vswitchd (Open vSwitch) 3.3.0')
    b = evaluate_bond(data['bonds'][0], {'min_ready_members': 2})
    assert b['fallback_active'] is True
    assert b['counts']['eligible'] == 2
    assert b['local_forwarding_available'] == 1
    assert b['policy']['lacp_fallback'] == 0


def test_ovs_active_backup_lacp_counts_attached_spare():
    data = database()
    data[2]['rows'][0]['bond_mode'] = 'active-backup'
    bond = (FIX / 'bond-show.txt').read_text().replace('bond_mode: balance-tcp', 'bond_mode: active-backup')
    result = mod('ovs_parser').normalize(data, bond, (FIX / 'lacp-show.txt').read_text(), 'ovs-vswitchd (Open vSwitch) 3.3.0')
    b = evaluate_bond(result['bonds'][0], {'min_ready_members': 2})
    assert b['counts']['eligible'] == 2
    assert b['policy']['min_ready'] == 1


def test_configured_lacp_without_fallback_blocks_forwarding():
    text = (FIX / 'bond-show.txt').read_text().replace('lacp_status: negotiated', 'lacp_status: configured').replace('lacp_fallback_ab: true', 'lacp_fallback_ab: false')
    lacp = (FIX / 'lacp-show.txt').read_text().replace('active negotiated', 'active')
    result = mod('ovs_parser').normalize(database(), text, lacp, 'ovs-vswitchd (Open vSwitch) 3.3.0')
    b = evaluate_bond(result['bonds'][0])
    assert b['counts']['eligible'] == 0
    assert b['local_forwarding_available'] == 0


@pytest.mark.parametrize('fallback', [False, True])
def test_balance_tcp_with_lacp_off_blocks_forwarding(fallback):
    rows = database()
    rows[2]['rows'][0]['lacp'] = 'off'
    rows[2]['rows'][0]['other_config'] = ['map', [['lacp-fallback-ab', str(fallback).lower()]]]
    text = (FIX / 'bond-show.txt').read_text().replace('lacp_status: negotiated', 'lacp_status: off')
    text = text.replace('lacp_fallback_ab: true', 'lacp_fallback_ab: ' + str(fallback).lower())
    result = mod('ovs_parser').normalize(rows, text, '', 'ovs-vswitchd (Open vSwitch) 3.3.0')
    b = evaluate_bond(result['bonds'][0])
    assert not b['fallback_active']
    assert b['counts']['eligible'] == 0
    assert b['local_forwarding_available'] == 0


@pytest.mark.parametrize('version,extra', [('3.4.0', ''), ('3.3.0', '\nnew unexplained field: up\n')])
def test_unknown_runtime_format_is_rejected(version, extra):
    with pytest.raises(ValueError):
        mod('ovs_parser').normalize(database(), (FIX / 'bond-show.txt').read_text() + extra,
                                    (FIX / 'lacp-show.txt').read_text(), 'ovs-vswitchd (Open vSwitch) ' + version)


def test_partial_database_reference_is_not_silently_healthy():
    data = database()
    data[3]['rows'].pop()
    with pytest.raises(ValueError):
        mod('ovs_parser').normalize(data)


class RpcServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


@pytest.fixture
def endpoints():
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='khe-ovs-') as directory:
        yield Path(directory)


def rpc_server(path, responder):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            req = json.loads(self.rfile.readline(65537))
            response = responder(req)
            self.wfile.write(json.dumps({'id': req['id'], 'error': None, 'result': response}).encode() + b'\n')
    server = RpcServer(str(path), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_snapshot_independent_ovsdb_and_runtime(endpoints):
    rpc = mod('ovs_rpc')
    def reply(req):
        if req['method'] == 'get_schema':
            return {'name': 'Open_vSwitch', 'tables': {table: {'columns': {k: {} for k in columns if k != '_uuid'}} for table, columns in rpc.COLUMNS.items()}}
        assert req['method'] == 'transact'
        assert all(op['op'] == 'select' and op['where'] == [] for op in req['params'][1:])
        return database()
    server = rpc_server(endpoints / 'db.sock', reply)
    try:
        snap = rpc.snapshot(str(endpoints))
        assert snap['sources']['ovsdb']['success'] is True
        assert snap['sources']['runtime']['success'] is False
        assert len(snap['items']) == 2
        assert snap['bonds'][0]['runtime_complete'] is False
    finally:
        server.shutdown()
        server.server_close()


def test_rpc_rejects_write_before_connect(endpoints):
    rpc = mod('ovs_rpc').rpc
    with pytest.raises(ValueError):
        rpc(str(endpoints / 'missing'), 'transact', ['Open_vSwitch', {'op': 'delete', 'table': 'Bridge'}], time.monotonic() + 1, 1024)


def test_unknown_runtime_version_without_database_is_not_success(endpoints):
    (endpoints / 'ovs-vswitchd.pid').write_text('42\n')
    server = rpc_server(endpoints / 'ovs-vswitchd.42.ctl', lambda req: {
        'version': 'ovs-vswitchd (Open vSwitch) 9.0.0',
        'bond/show': '', 'lacp/show': ''}[req['method']])
    try:
        snap = mod('ovs_rpc').snapshot(str(endpoints))
        assert not snap['sources']['runtime']['success']
    finally:
        server.shutdown()
        server.server_close()


def test_rpc_shared_cycle_byte_budget(endpoints):
    server = rpc_server(endpoints / 'budget', lambda req: 'x' * 60)
    try:
        budget = [150]
        rpc = mod('ovs_rpc').rpc
        rpc(str(endpoints / 'budget'), 'version', [], time.monotonic() + 1, 150, budget=budget)
        with pytest.raises(ValueError):
            rpc(str(endpoints / 'budget'), 'version', [], time.monotonic() + 1, 150, budget=budget)
    finally:
        server.shutdown()
        server.server_close()


def test_rpc_caps_response_during_read(endpoints):
    server = rpc_server(endpoints / 'big', lambda req: 'x' * 10000)
    try:
        with pytest.raises(ValueError):
            mod('ovs_rpc').rpc(str(endpoints / 'big'), 'version', [], time.monotonic() + 1, 100)
    finally:
        server.shutdown()
        server.server_close()


def test_rpc_absolute_deadline_with_trickle(endpoints):
    class Trickle(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(4096)
            try:
                for _ in range(20):
                    self.request.sendall(b' ')
                    time.sleep(.03)
            except OSError:
                pass
    server = RpcServer(str(endpoints / 'slow'), Trickle)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    start = time.monotonic()
    try:
        with pytest.raises((TimeoutError, OSError)):
            mod('ovs_rpc').rpc(str(endpoints / 'slow'), 'version', [], start + .12, 1024)
        assert time.monotonic() - start < .5
    finally:
        server.shutdown()
        server.server_close()


def test_reader_only_fixed_get_and_collector_quality(endpoints):
    reader = mod('network_reader')
    server = reader.make_server(str(endpoints / 'api'), str(endpoints / 'absent'))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    from kolla_host_exporter.collectors.containers import UnixConnection
    try:
        for method, path, body in [('POST', '/v1/ovs/snapshot', '{}'), ('GET', '/v1/ovs/snapshot?cmd=delete', None),
                                   ('GET', '/v1/ovs/snapshot', '{}'), ('GET', '/anything', None)]:
            conn = UnixConnection(str(endpoints / 'api'), 2)
            conn.request(method, path, body=body)
            assert conn.getresponse().status in (400, 404, 405)
            conn.close()
        cfg = validate({'collectors': {'ovs': {'enabled': True, 'socket': str(endpoints / 'api')}}})
        r = mod('collectors.ovs').collect(cfg)
        assert not r.partial  # valid envelope, source quality carried explicitly
        assert not r.data['sources']['ovsdb']['success']
        assert not r.data['sources']['runtime']['success']
        assert r.data['items'] == []
    finally:
        server.shutdown()
        server.server_close()


def test_dpdk_without_kernel_device_keeps_ovs_identity():
    data = database()
    data[3]['rows'][0]['type'] = 'dpdk'
    data[3]['rows'][0]['lacp_current'] = ['set', []]
    result = mod('ovs_parser').normalize(data)
    assert result['items'][0]['type'] == 'dpdk'
    assert 'lacp_current' not in result['items'][0]


@pytest.mark.parametrize('maximum', [2, 3])
def test_missing_expected_ovs_interfaces_count_toward_entity_limit(monkeypatch, maximum):
    collector = mod('collectors.ovs')
    data = mod('ovs_parser').normalize(database())
    data.update(schema_version=1, complete=True, sources={
        'ovsdb': {'success': True, 'observed_at': time.time(), 'observed_mono': time.monotonic()},
        'runtime': {'success': False}})
    class Response(io.BytesIO):
        status = 200
    class ReaderConnection:
        def __init__(self, *args): pass
        def request(self, *args): pass
        def getresponse(self): return Response(json.dumps(data).encode())
        def close(self): pass
    monkeypatch.setattr(collector, 'UnixConnection', ReaderConnection)
    config = validate({'collectors': {'network': {'max_interfaces': maximum}},
        'network': {'expected_interfaces': [{'name': 'missing0', 'backend': 'ovs'}]}})
    if maximum == 2:
        with pytest.raises(ValueError, match='selected entity limit'):
            collector.collect(config)
    else:
        result = collector.collect(config)
        assert len(result.data['items']) == 3
        assert next(i for i in result.data['items'] if i['name'] == 'missing0')['present'] == 0
