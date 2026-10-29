"""Fixed read operations only. No subprocess, client-selected operation or network socket."""
import json
from pathlib import Path
import socket
import time

from .ovs_parser import normalize, parse_bonds, parse_lacp, validate_version

COLUMNS = {
    'Open_vSwitch': ['_uuid', 'bridges', 'ovs_version', 'other_config'],
    'Bridge': ['_uuid', 'name', 'ports'],
    'Port': ['_uuid', 'name', 'interfaces', 'bond_mode', 'lacp', 'other_config'],
    'Interface': ['_uuid', 'name', 'type', 'admin_state', 'link_state', 'link_speed', 'duplex', 'mtu', 'lacp_current', 'error', 'statistics'],
}
SELECT = ['Open_vSwitch'] + [{'op': 'select', 'table': t, 'where': [], 'columns': c} for t, c in COLUMNS.items()]


def rpc(path, method, params, deadline, max_bytes, budget=None):
    if not ((method in ('version', 'bond/show', 'lacp/show') and params == []) or
            (method == 'get_schema' and params == ['Open_vSwitch']) or
            (method == 'transact' and params == SELECT)):
        raise ValueError('operation not allowed')
    request = json.dumps({'method': method, 'params': params, 'id': 1}).encode() + b'\n'
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        def remaining():
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError('OVS deadline')
            sock.settimeout(left)
        remaining()
        sock.connect(path)
        remaining()
        sock.sendall(request)
        raw = bytearray()
        while True:
            remaining()
            available = max_bytes - len(raw)
            if budget is not None:
                available = min(available, budget[0])
            if available < 0:
                raise ValueError('OVS cycle size limit')
            chunk = sock.recv(min(65536, available + 1))
            if not chunk:
                raise ValueError('incomplete OVS response')
            raw.extend(chunk)
            if budget is not None:
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    raise ValueError('OVS cycle size limit')
            if len(raw) > max_bytes:
                raise ValueError('OVS response size limit')
            try:
                response = json.loads(raw)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(response, dict) or response.get('id') != 1 or response.get('error') is not None or 'result' not in response:
                raise ValueError('invalid OVS response')
            return response['result']


def snapshot(ovs_dir, deadline_seconds=4, max_bytes=4194304, max_rows=4096):
    root = Path(ovs_dir)
    end = time.monotonic() + deadline_seconds
    budget = [max_bytes]
    data = {'items': [], 'bonds': [], 'complete': False}
    sources = {s: {'success': False, 'reason': 'unavailable'} for s in ('ovsdb', 'runtime')}
    rows = None
    try:
        db_end = min(end, time.monotonic() + deadline_seconds / 2)
        schema = rpc(str(root / 'db.sock'), 'get_schema', ['Open_vSwitch'], db_end, max_bytes, budget)
        if schema.get('name') != 'Open_vSwitch' or any(
                c != '_uuid' and c not in schema['tables'][t]['columns'] for t, cols in COLUMNS.items() for c in cols):
            raise ValueError('unsupported OVS schema')
        rows = rpc(str(root / 'db.sock'), 'transact', SELECT, db_end, max_bytes, budget)
        data = normalize(rows, max_rows=max_rows)
        sources['ovsdb'] = {'success': True, 'reason': 'ok', 'observed_at': time.time(), 'observed_mono': time.monotonic()}
    except (OSError, ValueError, KeyError, TypeError):
        rows = None
    try:
        with (root / 'ovs-vswitchd.pid').open() as stream:
            pid = stream.read(32).strip()
        if not pid.isascii() or not pid.isdigit() or len(pid) > 10:
            raise ValueError('invalid daemon PID')
        ctl = str(root / ('ovs-vswitchd.' + pid + '.ctl'))
        version = rpc(ctl, 'version', [], end, max_bytes, budget)
        validate_version(version)
        bonds = rpc(ctl, 'bond/show', [], end, max_bytes, budget)
        lacp = rpc(ctl, 'lacp/show', [], end, max_bytes, budget)
        if rows is not None:
            data = normalize(rows, bonds, lacp, version, max_rows)
        else:
            # Without a database join runtime cannot establish entity health.
            parse_bonds(bonds)
            parse_lacp(lacp)
        sources['runtime'] = {'success': True, 'reason': 'ok', 'observed_at': time.time(), 'observed_mono': time.monotonic()}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return dict(data, schema_version=1, sources=sources)
