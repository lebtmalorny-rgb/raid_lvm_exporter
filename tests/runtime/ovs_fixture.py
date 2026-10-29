"""Local container smoke fixture, never an OpenStack daemon or production source."""
import json
import os
from pathlib import Path
import signal
import socketserver
import threading

root = Path('/fixture-data')
sockets = Path('/run/openvswitch')
sockets.mkdir(parents=True, exist_ok=True)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        request = json.loads(self.rfile.readline(65536))
        method = request.get('method')
        responses = {
            'get_schema': json.loads((root / 'schema.json').read_text()),
            'transact': json.loads((root / 'db.json').read_text()),
            'version': 'ovs-vswitchd (Open vSwitch) 3.3.0',
            'bond/show': (root / 'bond-show.txt').read_text(),
            'lacp/show': (root / 'lacp-show.txt').read_text(),
        }
        if method not in responses:
            raise ValueError('unexpected fixture operation')
        self.wfile.write(json.dumps({'id': request['id'], 'error': None, 'result': responses[method]}).encode() + b'\n')


(sockets / 'ovs-vswitchd.pid').write_text('42\n')
servers = []
for name in ('db.sock', 'ovs-vswitchd.42.ctl'):
    path = sockets / name
    if path.exists():
        path.unlink()
    server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
    os.chmod(path, 0o660)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    servers.append(server)
signal.pause()
