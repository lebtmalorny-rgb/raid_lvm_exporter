"""Run inside the native Kolla haproxy image with the rendered cfg in /tmp."""
import http.client
from http.server import BaseHTTPRequestHandler
from socketserver import UnixStreamServer
import subprocess
import threading
import time

seen = []


class Backend(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        seen.append(self.path)
        payload = b'[{"Id":"stopped-fixture","Names":["/stopped"],"State":"exited"}]'
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


server = UnixStreamServer('/run/host-runtime.sock', Backend)
threading.Thread(target=server.serve_forever, daemon=True).start()
proxy = subprocess.Popen(['/usr/sbin/haproxy', '-db', '-f', '/tmp/proxy.cfg'])
try:
    for attempt in range(50):
        try:
            connection = http.client.HTTPConnection('127.0.0.1', 9189, timeout=2)
            connection.request('GET', '/containers/json?all=1')
            reply = connection.getresponse()
            assert reply.status == 200
            assert b'exited' in reply.read()
            connection.close()
            break
        except ConnectionRefusedError:
            time.sleep(0.1)
    else:
        raise AssertionError('proxy did not start')
    for method, path in [('POST', '/containers/json?all=1'), ('GET', '/containers/json'),
                         ('GET', '/containers/json?all=1&extra=1'), ('GET', '/info'),
                         ('DELETE', '/containers/test'), ('GET', '/containers/test/json')]:
        connection = http.client.HTTPConnection('127.0.0.1', 9189, timeout=2)
        connection.request(method, path)
        reply = connection.getresponse()
        assert reply.status == 403, (method, path, reply.status)
        reply.read()
        connection.close()
    assert seen == ['/containers/json?all=1'], seen
    print('PASS: allowed GET reaches backend; six disallowed requests blocked; stopped container preserved')
finally:
    proxy.terminate()
    proxy.wait(timeout=5)
    server.shutdown()
