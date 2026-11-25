"""Opt-in loopback bench using the Prometheus binary from the pinned tooling bundle."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

import pytest
import yaml

from kolla_host_exporter.config import validate
from kolla_host_exporter.http import make_server
from kolla_host_exporter.model import Result
from kolla_host_exporter.scheduler import SnapshotStore


ROOT = Path(__file__).resolve().parents[1]


def test_disk_command_against_live_prometheus_and_exporter(tmp_path):
    prometheus = os.environ.get("PROMETHEUS_BINARY")
    if not prometheus:
        pytest.skip("set PROMETHEUS_BINARY to run the loopback acceptance bench")
    with socket.socket() as free_port:
        free_port.bind(("127.0.0.1", 0))
        port = free_port.getsockname()[1]
    # Use actual directories. The block topology and hardware identity are fixtures.
    path = tmp_path.resolve()
    disk = {"model_name": "Lab SSD", "serial_number": "fixture-only"}
    config = validate({"host": {"name": "control-a"}, "collectors": {"disk": {"enabled": True}},
                       "disk": {"expected": [disk], "consumers": [{"name": "db", "path": str(path)}]}})
    config["http"]["port"] = 0
    store = SnapshotStore(config)
    store.update("disk", Result({"items": [{"name": "db", "mountpoint": str(path),
                 "devices": ["nvme7n1"], "controllers": ["nvme3"], "status": "mapped"}]}))
    host = make_server(config, store)
    health = {"ok": True}

    class SMART(BaseHTTPRequestHandler):
        def do_GET(self):
            body = ('smartctl_device{device="nvme3",model_name="Lab SSD",serial_number="fixture-only"} 1\n'
                    'smartctl_device_smartctl_exit_status{device="nvme3"} 0\n'
                    'smartctl_device_smart_status{device="nvme3"} 1\n') if health["ok"] else ""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    smart = ThreadingHTTPServer(("127.0.0.1", 0), SMART)
    for server in (host, smart):
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def job(name, server, labels):
        address = "127.0.0.1:" + str(server.server_port)
        return {"job_name": name, "static_configs": [{"targets": [address], "labels": labels}]}

    rules = yaml.safe_load((ROOT / "monitoring/disk.rules.yml").read_text())
    rules["groups"][0]["interval"] = "1s"
    rules_path = path / "disk.yml"
    rules_path.write_text(yaml.safe_dump(rules))
    config_path = path / "prometheus.yml"
    config_path.write_text(yaml.safe_dump({
        "global": {"scrape_interval": "1s", "scrape_timeout": "1s", "evaluation_interval": "1s"},
        "rule_files": [str(rules_path)],
        "scrape_configs": [job("host-exporter-control-a", host, {"exporter_host": "control-a"}),
                           job("host-optional", smart, {"source": "smartctl", "host": "control-a"})],
    }))
    tree = {"kname": "nvme7n1", "type": "disk", "maj:min": "259:0", "serial": "fixture-only",
            "children": [{"kname": "dm-0", "type": "lvm", "maj:min": "253:0"}]}
    for command, evidence in [("lsblk", {"blockdevices": [tree]}),
                              ("findmnt", {"filesystems": [{"target": str(path), "maj:min": "253:0"}]})]:
        executable = path / command
        executable.write_text("#!" + sys.executable + "\nprint(" + repr(json.dumps(evidence)) + ")\n")
        executable.chmod(0o755)

    env = {**os.environ, "PATH": str(path) + os.pathsep + os.environ["PATH"], "PYTHON": sys.executable}
    url = f"http://127.0.0.1:{port}"
    command = [str(ROOT / "tools/acceptance.sh"), "disk", url, "--host", "control-a",
               "--consumer", "db=" + str(path)]
    log = path / "prometheus.log"
    try:
        with log.open("w") as handle, subprocess.Popen(
            [prometheus, "--config.file=" + str(config_path), "--storage.tsdb.path=" + str(path / "db"),
             f"--web.listen-address=127.0.0.1:{port}"], stdout=handle, stderr=subprocess.STDOUT,
        ) as proc:
            try:
                for healthy in (True, False, True):
                    health["ok"] = healthy
                    until = time.monotonic() + 25
                    while True:
                        assert proc.poll() is None, log.read_text()[-2000:]
                        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=12)
                        if healthy and result.returncode == 0:
                            assert "nvme7n1 (SMART)" in result.stdout
                            break
                        if not healthy and "readable SMART identities differ" in result.stderr:
                            assert result.returncode == 1
                            break
                        assert time.monotonic() < until, result.stdout + result.stderr
                        time.sleep(.2)
            finally:
                proc.terminate()
    finally:
        for server in (host, smart):
            server.shutdown()
            server.server_close()
