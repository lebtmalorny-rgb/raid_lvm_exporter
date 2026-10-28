import http.client
import json
import socket
import ssl
from urllib.parse import urlsplit

from .common import bounded


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def collect(config, previous=None):
    opts = config.get("collectors", {}).get("containers", {})
    timeout = opts.get("timeout", 5)
    if opts.get("url"):
        u = urlsplit(opts["url"])
        if u.scheme == "https":
            conn = http.client.HTTPSConnection(u.hostname, u.port,
                timeout=timeout, context=ssl.create_default_context(cafile=opts.get("ca_file") or None))
        else:
            conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    else:
        conn = UnixConnection(opts.get("socket", "/run/docker.sock"), timeout)
    try:
        conn.request("GET", "/containers/json?all=1", headers={"Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("runtime_api_status")
        limit = config.get("limits", {}).get("max_file_bytes", 16777216)
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("source_size_limit")
        records = json.loads(raw)
        if not isinstance(records, list):
            raise ValueError("invalid_runtime_response")
    finally:
        conn.close()
    items = []
    for record in records:
        names = record.get("Names") or [record.get("Id", "unknown")[:12]]
        state = record.get("State", "unknown")
        if state not in ("created", "restarting", "running", "removing", "paused", "exited", "dead"):
            state = "unknown"
        items.append({"id": record.get("Id", ""), "name": names[0].lstrip("/"),
                      "image": record.get("Image", ""), "image_id": record.get("ImageID", ""),
                      "state": state, "created": record.get("Created", 0)})
    return bounded(sorted(items, key=lambda x: (x["name"], x["id"])), config,
                   engine=opts.get("engine", "docker"))
