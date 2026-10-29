"""Local OVS reader entrypoint. Its privileged sockets are never exposed by HTTP exporter."""
import argparse
import grp
import json
import os
from pathlib import Path
import signal
import socket
import socketserver
import stat
import threading
import time

from .ovs_rpc import snapshot


def make_server(path, ovs_dir):
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            end = time.monotonic() + 1
            raw = bytearray()
            try:
                while b'\r\n\r\n' not in raw:
                    left = end - time.monotonic()
                    if left <= 0:
                        raise TimeoutError()
                    self.request.settimeout(left)
                    chunk = self.request.recv(4097 - len(raw))
                    if not chunk:
                        return
                    raw.extend(chunk)
                    if len(raw) > 4096:
                        raise ValueError()
                header, body = bytes(raw).split(b'\r\n\r\n', 1)
                lines = header.decode('ascii').split('\r\n')
                method, target, protocol = lines[0].split(' ')
                headers = {}
                for line in lines[1:]:
                    key, value = line.split(':', 1)
                    if key.lower() in headers or not key or key.strip() != key:
                        raise ValueError()
                    headers[key.lower()] = value.strip()
                code = 200
                if method != 'GET':
                    code = 405
                elif target != '/v1/ovs/snapshot':
                    code = 404
                elif protocol not in ('HTTP/1.0', 'HTTP/1.1') or body or 'transfer-encoding' in headers or headers.get('content-length', '0') != '0':
                    code = 400
                result = snapshot(ovs_dir) if code == 200 else {'error': 'request_not_allowed'}
                payload = json.dumps(result, allow_nan=False).encode()
                if len(payload) > 4194304:
                    code, payload = 413, b'{"error":"response_size_limit"}'
                self.request.settimeout(1)
                self.request.sendall(('HTTP/1.1 %d Result\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % (code, len(payload))).encode() + payload)
            except (OSError, ValueError, UnicodeError):
                return
    class Server(socketserver.UnixStreamServer):
        request_queue_size = 4
        def handle_error(self, request, address):
            pass
    server = Server(path, Handler)
    os.chmod(path, 0o660)
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', default='/run/host-network-reader/api.sock')
    parser.add_argument('--ovs-dir', default='/run/openvswitch')
    parser.add_argument('--socket-group', default='prometheus')
    parser.add_argument('--healthcheck', action='store_true')
    args = parser.parse_args(argv)
    if args.healthcheck:
        from .collectors.containers import UnixConnection
        conn = UnixConnection(args.socket, 7)
        try:
            conn.request('GET', '/v1/ovs/snapshot')
            return 0 if conn.getresponse().status == 200 else 1
        except OSError:
            return 1
        finally:
            conn.close()
    path = Path(args.socket)
    gid = grp.getgrnam(args.socket_group).gr_gid
    path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    os.chown(path.parent, 0, gid)
    os.chmod(path.parent, 0o750)
    if path.exists() or path.is_symlink():
        if not stat.S_ISSOCK(path.lstat().st_mode):
            raise ValueError('reader path is not a socket')
        path.unlink()
    server = make_server(str(path), args.ovs_dir)
    os.chown(path, 0, gid)
    def stop(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    try:
        server.serve_forever(poll_interval=.2)
    finally:
        server.server_close()
        path.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
