import concurrent.futures
import importlib
import json
import socket
import ssl
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from kolla_host_exporter.config import validate
from kolla_host_exporter.model import Result


@pytest.fixture
def service(tmp_path):
    try:
        http = importlib.import_module("kolla_host_exporter.http")
        mod = importlib.import_module("kolla_host_exporter.scheduler")
    except ModuleNotFoundError:
        pytest.fail("HTTP service is not implemented")
    servers = []
    def start(extra=None):
        config = validate(extra if extra is not None else {"http": {"inventory_enabled": True}})
        store = mod.SnapshotStore(config)
        store.update("system", Result({"hostname": "host", "kernel": "6", "os_id": "ubuntu"}))
        store.update("packages", Result({"items": [{"name": "a"}, {"name": "b"}, {"name": "c"}], "total": 3}))
        server = http.make_server(config, store, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        scheme = "https" if config["http"]["tls_cert"] else "http"
        return scheme + "://127.0.0.1:" + str(server.server_port), store
    yield start
    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def get(url, token=None, context=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=3, context=context)
    except urllib.error.HTTPError as e:
        response = e
    with response:
        return response.status, response.read()


def test_cached_http_metrics_and_inventory_pagination(service):
    base, store = service()
    assert get(base + "/readyz")[0] == 200
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: get(base + "/metrics"), range(16)))
    assert all(status == 200 and b"kolla_host_info" in body for status, body in results)
    code, raw = get(base + "/api/v1/inventory?section=packages&offset=1&limit=1")
    data = json.loads(raw)
    assert code == 200
    assert data["data"]["items"] == [{"name": "b"}]
    assert data["total"] == 3 and data["next_offset"] == 2
    snapshot = data["snapshot_id"]
    store.update("packages", Result({"items": [], "total": 0}))
    assert get(base + "/api/v1/inventory?section=packages&snapshot_id=" + snapshot)[0] == 409
    for bad in ["/unknown", "/api/v1/inventory?section=../../etc/shadow",
                "/api/v1/inventory?section=packages&limit=999999999",
                "/api/v1/inventory?section=packages&offset=-1"]:
        assert get(base + bad)[0] in (400, 404)


def test_inventory_disabled_and_bearer_auth(service, tmp_path):
    base, _ = service({})
    assert get(base + "/api/v1/inventory")[0] == 404
    token = tmp_path / "token"
    token.write_text("very-secret-token")
    base, _ = service({"http": {"inventory_enabled": True, "inventory_token_file": str(token)}})
    assert get(base + "/api/v1/inventory")[0] == 401
    assert get(base + "/api/v1/inventory", token="incorrect")[0] == 401
    status, raw = get(base + "/api/v1/inventory", token="very-secret-token")
    assert status == 200 and b"very-secret-token" not in raw


def test_response_limit(service):
    base, _ = service({"http": {"inventory_enabled": True}, "limits": {"max_response_bytes": 100}})
    assert get(base + "/api/v1/inventory")[0] == 413


def test_tls_inventory_and_metrics_auth(service, tmp_path):
    key, cert, token = (tmp_path / n for n in ("key.pem", "cert.pem", "token"))
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    token.write_text("metrics-token")
    base, _ = service({"http": {"tls_cert": str(cert), "tls_key": str(key),
                                "metrics_token_file": str(token)}})
    ctx = ssl.create_default_context(cafile=str(cert))
    assert get(base + "/metrics", context=ctx)[0] == 401
    assert get(base + "/metrics", token="metrics-token", context=ctx)[0] == 200


def test_schema_matches_api(service):
    from pathlib import Path
    from jsonschema import validate as check
    base, _ = service()
    schema_path = Path("schemas/inventory-v1.schema.json")
    assert schema_path.exists(), "inventory schema missing"
    data = json.loads(get(base + "/api/v1/inventory")[1])
    check(data, json.loads(schema_path.read_text()))


def test_acceptance_checks_identity_and_readiness_without_dumping_inventory(service):
    import sys
    base, store = service({})
    command = [sys.executable, 'tools/acceptance.py', base, '--expected-host', 'host']
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'PASS' in result.stdout
    assert 'os_id' not in result.stdout
    store.fail('system', 'permission_denied')
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode != 0


def test_acceptance_refuses_to_send_tokens_over_remote_plaintext(tmp_path):
    import sys
    token = tmp_path / 'token'
    token.write_text('private-example')
    result = subprocess.run([sys.executable, 'tools/acceptance.py', 'http://192.0.2.10:9188',
                             '--metrics-token-file', str(token)], capture_output=True, text=True)
    assert result.returncode != 0
    assert 'TLS' in result.stderr
    assert 'private-example' not in result.stdout + result.stderr


@pytest.mark.parametrize("tls", [False, True])
def test_absolute_request_deadline_releases_worker_for_trickled_headers(service, tmp_path, tls):
    import time
    options = {"workers": 1, "request_timeout": 0.3}
    context = None
    if tls:
        key, cert = tmp_path / "slow.key", tmp_path / "slow.crt"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        options.update(tls_cert=str(cert), tls_key=str(key))
        context = ssl.create_default_context(cafile=str(cert))
    base, _ = service({"http": options})
    port = int(base.rsplit(":", 1)[1])
    connection = socket.create_connection(("127.0.0.1", port), timeout=2)
    if tls:
        connection = context.wrap_socket(connection, server_hostname="127.0.0.1")
    try:
        connection.sendall(b"GET /metrics HTTP/1.1\r\nX-Slow: ")
        for _ in range(12):
            time.sleep(0.05)  # Remains below the inactivity timeout.
            try:
                connection.sendall(b"a")
            except OSError:
                break
        assert get(base + "/healthz", context=context)[0] == 200
        assert get(base + "/metrics", context=context)[0] == 200
    finally:
        connection.close()
