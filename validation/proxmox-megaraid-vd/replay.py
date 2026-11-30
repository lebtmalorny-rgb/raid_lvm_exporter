"""Isolated live Prometheus replay. Run inside a private Linux network namespace."""
import copy
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from contextlib import ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import yaml
from kolla_host_exporter import __version__
from megaraid_snapshot import run
from storcli_parser import parse_reports


KIT = Path(__file__).resolve().parent
WORK = Path.cwd()
HOST = socket.gethostname()
EXPECTED = "5000000000000001"
BDF = "0000:00:03.0"
MISSING = "KollaHostMegaRAIDVolumeMissing"
UNAVAILABLE = "KollaHostMegaRAIDSourceUnavailable"
P = "http://127.0.0.1:19090"


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fixture(kind):
    controllers, details = [json.loads((KIT / (name + ".json")).read_text())
                            for name in ("controllers", "volumes")]
    card = controllers["Controllers"][0]["Response Data"]
    detail = details["Controllers"][0]["Response Data"]
    if kind in ("empty", "other-controller", "partial"):
        card.update({"Virtual Drives": 0, "VD LIST": [], "Physical Drives": 0, "PD LIST": []})
        detail.clear()
        if kind == "other-controller":
            card["Basics"]["PCI Address"] = "00:00:04:00"
            card["Bus"]["Device Number"] = 4
        if kind == "partial":
            details["Controllers"] = []
    else:
        vd = 7 if kind == "renumbered" else 0
        row = card["VD LIST"][0]
        row.update({"State": "Optl", "DG/VD": "0/%s" % vd})
        card["Physical Drives"] = 2
        card["PD LIST"].append(dict(card["PD LIST"][0], **{"EID:Slt": "32:5", "DID": 8}))
        props = detail["VD0 Properties"]
        if kind == "replacement":
            props["SCSI NAA Id"] = "5000000000000002"
        detail.clear()
        detail.update({"/c0/v%d" % vd: [copy.deepcopy(row)], "PDs for VD %d" % vd: card["PD LIST"],
                       "VD%d Properties" % vd: props})
    return controllers, details


class ExpectedVolume:
    """Lab prototype. Advance once per completed capture of the configured controller."""
    def __init__(self):
        self.misses = 0
        self.known = False
        self.sequence = 0

    def observe(self, sequence, inventory):
        if sequence <= self.sequence:
            return
        self.sequence = sequence
        cards = [c for c in inventory["items"] if c["pci_address"] == BDF]
        self.known = inventory["status"] == "ok" and len(cards) == 1
        if self.known and all(v["naa"] != EXPECTED for v in cards[0]["volumes"]):
            self.misses += 1
        else:
            self.misses = 0

    def render(self):
        labels = '{host="%s",volume="mariadb-data"}' % HOST
        return ("lab_expected_vd_missing_polls%s %d\nlab_expected_vd_controller_known%s %d\n"
                "lab_capture_sequence%s %d\n" % (labels, self.misses, labels, self.known, labels, self.sequence))


def serve(state):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = state.render().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass
    server = HTTPServer(("127.0.0.1", 19189), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def configure():
    common = {name: {"enabled": False, "required": False}
              for name in ("system", "hardware", "packages", "processes")}
    for name, host, port in (("raid", HOST, 19188), ("plain", "plain-ssd-profile", 19190)):
        collectors = dict(common)
        if name == "raid":
            collectors["megaraid"] = dict(enabled=True, interval=2, timeout=2, max_age=300,
                                          snapshot_path=str(WORK / "status.json"))
        config = {"host": {"name": host}, "http": {"port": port}, "collectors": collectors}
        (WORK / (name + ".yml")).write_text(yaml.safe_dump(config))
    params = {"global": {"scrape_interval": "1s", "scrape_timeout": "900ms", "evaluation_interval": "1s"},
              "rule_files": [str(KIT / x) for x in ("megaraid.rules.yml", "prototype.yml")],
              "scrape_configs": [
                  {"job_name": name, "static_configs": [{"targets": ["127.0.0.1:%d" % port]}]}
                  for name, port in (("raid", 19188), ("draft", 19189), ("plain", 19190))]}
    (WORK / "prom.yml").write_text(yaml.safe_dump(params))


def get(path, **params):
    query = urllib.parse.urlencode(params)
    with urllib.request.urlopen(P + path + "?" + query, timeout=3) as response:
        out = json.load(response)
    assert out["status"] == "success", out
    return out["data"]


def query(expr):
    return get("/api/v1/query", query=expr)["result"]


def single(expr):
    rows = query(expr)
    return float(rows[0]["value"][1]) if len(rows) == 1 else None


def until(check, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, ValueError) as exc:
            if time.monotonic() + 1 >= deadline:
                raise
        time.sleep(0.5)
    raise RuntimeError("condition timed out: %s" % check.__name__)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=7)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def start(stack, name, args):
    log = stack.enter_context((WORK / (name + ".log")).open("w"))
    proc = subprocess.Popen(args, stdout=log, stderr=log)
    stack.callback(stop, proc)


def simulate():
    state = ExpectedVolume()
    events = []
    exporter = [sys.executable, "-m", "kolla_host_exporter.cli", "--config"]
    configure()
    executable = WORK / "storcli-fixture"
    executable.write_text("""#!/usr/bin/python3
import pathlib, sys
base = pathlib.Path(__file__).parent
reports = {'/call': 'controllers', '/call/vall': 'volumes'}
if sys.argv[1:] != [sys.argv[1], 'show', 'all', 'J', 'nolog'] or sys.argv[1] not in reports:
    sys.exit(2)
if (base / 'failed').exists():
    sys.exit(1)
name = reports[sys.argv[1]]
payload = (base / (name + '.json')).read_bytes()
(base / (name + '.captured')).write_bytes(payload)
sys.stdout.buffer.write(payload)
""")
    executable.chmod(0o700)

    def poll(kind):
        failure = WORK / "failed"
        failure.unlink(missing_ok=True)
        for name in ("controllers", "volumes"):
            (WORK / (name + ".captured")).unlink(missing_ok=True)
        if kind == "failure":
            failure.touch()
        else:
            for name, obj in zip(("controllers", "volumes"), fixture(kind)):
                (WORK / (name + ".json")).write_text(json.dumps(obj))
        code = run(executable, destination=WORK / "status.json")
        snap = json.loads((WORK / "status.json").read_text())
        if kind == "failure":
            assert code == 1 and snap["source"] == "error"
            vendor = {"status": "error", "items": []}
        else:
            vendor = parse_reports(*(json.loads((WORK / (n + ".captured")).read_text())
                                     for n in ("controllers", "volumes")))
            expected = "partial" if kind == "partial" else "ok"
            assert vendor["status"] == snap["source"] == expected, (vendor, snap)
            assert code == int(kind == "partial")
        state.observe(state.sequence + 1, vendor)
        return snap

    def sample():
        alerts = get("/api/v1/alerts")["alerts"]
        up = {r["metric"]["job"]: int(float(r["value"][1])) for r in query("up")}
        assert up == {"plain": 1, "raid": 1, "draft": 1}, up
        return dict(at=utc(), polls=single("lab_capture_sequence"), misses=single("lab_expected_vd_missing_polls"),
                    controller_known=single("lab_expected_vd_controller_known"),
                    source_up=single("kolla_host_megaraid_source_up"),
                    volumes=[(r["metric"]["vd"], r["metric"]["state"])
                             for r in query("kolla_host_megaraid_volume_state_info")],
                    alerts=[{"name": a["labels"]["alertname"], "state": a["state"],
                             "host": a["labels"]["host"], "volume": a["labels"].get("volume")}
                            for a in alerts], targets_up=up)

    def check(label, snap, missing_count, known, active=(), timeout=35):
        wanted_vds = [(str(v["vd"]), v["state"]) for v in snap["volumes"]]
        def matches():
            frame = sample()
            names = {a["name"] for a in frame["alerts"] if a["state"] == "firing"}
            if (frame["polls"] != state.sequence or frame["source_up"] != int(snap["source"] == "ok")
                    or frame["misses"] != missing_count or frame["controller_known"] != known
                    or sorted(frame["volumes"]) != sorted(wanted_vds) or names != set(active)):
                return False
            assert all(a["host"] != "plain-ssd-profile" for a in frame["alerts"])
            assert all(a["volume"] == "mariadb-data" for a in frame["alerts"] if a["name"] == MISSING)
            frame.update(phase=label, producer_observed_at=snap["observed_at"], producer_status=snap["source"])
            events.append(frame)
            print("%s %s" % (frame["at"], label), file=sys.stderr, flush=True)
            return True
        until(matches, timeout)

    with ExitStack() as stack:
        server = serve(state)
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        snap = poll("healthy")
        for name in ("raid", "plain"):
            start(stack, name, exporter + [name + ".yml"])
        start(stack, "prometheus", [str(KIT / "prometheus"), "--config.file=prom.yml",
                                    "--web.listen-address=127.0.0.1:19090", "--storage.tsdb.path=tsdb"])
        until(lambda: single("sum(up)") == 3)
        assert single('kolla_host_collector_enabled{job="plain",collector="megaraid"}') == 0
        check("healthy", snap, 0, 1)
        snap = poll("empty")
        check("first_empty", snap, 1, 1)
        time.sleep(8)
        check("same_capture_rescraped", snap, 1, 1)
        samples = single("count_over_time(lab_capture_sequence[6s])")
        assert samples >= 5 and single("changes(lab_capture_sequence[6s])") == 0
        events[-1]["scrapes_of_same_capture_in_6s"] = samples
        snap = poll("empty")
        check("second_empty", snap, 2, 1, [MISSING])
        # Cover the shipped one-minute hold and the 30-second rule evaluation interval.
        time.sleep(95)
        check("empty_held_95s", snap, 2, 1, [MISSING])
        checks = {}
        for alert in (MISSING, UNAVAILABLE, "KollaHostMegaRAIDVolumeDegraded", "KollaHostMegaRAIDVolumeOffline"):
            checks[alert] = single('max(max_over_time(ALERTS{alertname="%s",alertstate="firing"}[90s]))' % alert)
        assert checks[MISSING] == 1 and all(v is None for k, v in checks.items() if k != MISSING), checks
        events[-1]["firing_over_90s"] = checks
        check("different_naa_same_vd", poll("replacement"), 3, 1, [MISSING])
        check("original_naa_now_v7", poll("renumbered"), 0, 1)
        check("another_controller_only", poll("other-controller"), 0, 0)
        check("empty_after_other_controller", poll("empty"), 1, 1)
        check("incomplete_report", poll("partial"), 0, 0)
        check("empty_after_partial", poll("empty"), 1, 1)
        check("second_empty_before_failure", poll("empty"), 2, 1, [MISSING])
        snap = poll("failure")
        check("storcli_failed_missing_cleared", snap, 0, 0)
        check("source_unavailable_firing", snap, 0, 0, [UNAVAILABLE], timeout=105)
        check("first_empty_after_source_recovery", poll("empty"), 1, 1)
        check("second_empty_after_source_recovery", poll("empty"), 2, 1, [MISSING])
        check("restored", poll("healthy"), 0, 1)
        rules = get("/api/v1/rules")["groups"]
        assert all(r["health"] == "ok" for g in rules for r in g["rules"])
        return dict(host=HOST, exporter=__version__, prometheus=get("/api/v1/status/buildinfo")["version"],
                    rule_intervals_seconds={g["name"]: g["interval"] for g in rules}, events=events)


if __name__ == "__main__":
    try:
        print(json.dumps(simulate(), indent=2))
    except Exception:
        for name in ("raid", "plain", "prometheus"):
            log = WORK / (name + ".log")
            if log.exists():
                print(log.read_text()[-2000:], file=sys.stderr)
        raise
