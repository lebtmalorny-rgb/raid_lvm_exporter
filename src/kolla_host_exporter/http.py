"""Bounded read-only HTTP surface. Inventory has an independent bearer gate."""

import hmac
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import socket
from socketserver import ThreadingMixIn
import ssl
import threading
from urllib.parse import parse_qs, urlsplit

from prometheus_client import CONTENT_TYPE_LATEST

from .metrics import render


def _token(path):
    if not path:
        return None
    with Path(path).open("rb") as stream:
        raw = stream.read(4097).strip()
    if not raw or len(raw) > 4096 or any(x < 33 or x > 126 for x in raw):
        raise ValueError("invalid bearer token file")
    return b"Bearer " + raw


def make_server(config, store, port=None):
    http = config["http"]
    tokens = {"inventory": _token(http["inventory_token_file"]),
              "metrics": _token(http["metrics_token_file"])}
    context = None
    if http["tls_cert"]:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(http["tls_cert"], http["tls_key"])

    class Handler(BaseHTTPRequestHandler):
        server_version = "kolla-host-exporter"
        sys_version = ""

        def log_message(self, *args):
            # URLs/headers may contain credentials. Collector errors are fixed codes.
            pass

        def reply(self, code, payload, content_type="application/json"):
            raw = payload if isinstance(payload, bytes) else json.dumps(payload, allow_nan=False).encode()
            if len(raw) > config["limits"]["max_response_bytes"]:
                code, raw = 413, b'{"error":"response_size_limit; use section pagination"}'
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self, kind):
            expected = tokens[kind]
            if expected is None:
                return True
            supplied = self.headers.get("Authorization", "").encode("utf-8")
            if hmac.compare_digest(expected, supplied):
                return True
            self.reply(401, {"error": "unauthorized"})
            return False

        def do_GET(self):
            if len(self.path) > 4096:
                return self.reply(414, {"error": "request_too_long"})
            url = urlsplit(self.path)
            if url.path == "/healthz":
                return self.reply(200, {"status": "alive"})
            if url.path == "/readyz":
                ready = store.ready()
                return self.reply(200 if ready else 503, {"ready": ready})
            if url.path == "/metrics":
                if self.authorized("metrics"):
                    self.reply(200, render(config, store.view()), CONTENT_TYPE_LATEST)
                return
            if url.path != "/api/v1/inventory" or not http["inventory_enabled"]:
                return self.reply(404, {"error": "not_found"})
            if not self.authorized("inventory"):
                return
            try:
                query = parse_qs(url.query, keep_blank_values=True, max_num_fields=6)
                allowed = {"section", "offset", "limit", "snapshot_id"}
                if query.keys() - allowed or any(len(v) != 1 for v in query.values()):
                    raise ValueError()
                view = store.view()
                requested = query.get("snapshot_id", [view["snapshot_id"]])[0]
                if requested != view["snapshot_id"]:
                    return self.reply(409, {"error": "snapshot_changed", "snapshot_id": view["snapshot_id"]})
                section = query.get("section", [None])[0]
                if section is None:
                    if "offset" in query or "limit" in query:
                        raise ValueError()
                    return self.reply(200, view)
                if section not in view["collectors"]:
                    raise ValueError()
                offset, limit = int(query.get("offset", ["0"])[0]), int(query.get("limit", ["100"])[0])
                if offset < 0 or not 1 <= limit <= config["limits"]["max_page_size"]:
                    raise ValueError()
                entry = view["collectors"][section]
                items = entry["data"].get("items", [])
                total = len(items)
                if "items" in entry["data"]:
                    entry["data"]["items"] = items[offset:offset + limit]
                result = {"schema_version": 1, "snapshot_id": view["snapshot_id"],
                          "section": section, **entry, "total": total, "offset": offset,
                          "next_offset": offset + limit if offset + limit < total else None}
                return self.reply(200, result)
            except (ValueError, TypeError):
                return self.reply(400, {"error": "invalid_query"})

    class Server(ThreadingMixIn, HTTPServer):
        daemon_threads = True
        block_on_close = False
        request_queue_size = 32
        address_family = socket.AF_INET6 if ":" in http["listen"] else socket.AF_INET

        def __init__(self, *args):
            self.capacity = threading.BoundedSemaphore(http["workers"])
            super().__init__(*args)

        def process_request(self, request, address):
            if not self.capacity.acquire(blocking=False):
                request.close()
                return
            request.settimeout(http["request_timeout"])
            try:
                super().process_request(request, address)
            except Exception:
                self.capacity.release()
                raise

        def process_request_thread(self, request, address):
            # Socket timeouts alone reset after each read. An absolute deadline
            # also bounds clients that trickle headers or TLS records forever.
            active_socket = [request]
            deadline_lock = threading.Lock()
            expired = threading.Event()

            def expire():
                with deadline_lock:
                    expired.set()
                    current = active_socket[0]
                    try:
                        current.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    current.close()

            deadline = threading.Timer(http["request_timeout"], expire)
            deadline.daemon = True
            deadline.start()
            try:
                if context:
                    # Publish the SSLSocket before starting the blocking
                    # handshake: wrapping detaches the original socket fd.
                    with deadline_lock:
                        if expired.is_set():
                            return
                        request = context.wrap_socket(request, server_side=True,
                                                      do_handshake_on_connect=False)
                        active_socket[0] = request
                    request.do_handshake()
                super().process_request_thread(request, address)
            except (OSError, ssl.SSLError):
                request.close()
            finally:
                deadline.cancel()
                self.capacity.release()

        def handle_error(self, request, client_address):
            pass

    return Server((http["listen"], http["port"] if port is None else port), Handler)
