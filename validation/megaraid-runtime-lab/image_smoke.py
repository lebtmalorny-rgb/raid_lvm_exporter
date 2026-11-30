"""Replay Linux snapshots into the deployed HTTP entry point in an isolated Kolla image."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.request import urlopen

import yaml
from prometheus_client.parser import text_string_to_metric_families

assert os.getuid() != 0
fixtures = [json.loads(s) for s in Path("/test/snapshots.jsonl").read_text().splitlines()]
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    target = root / "status.json"
    options = {k: {"enabled":False,"required":False} for k in ("system","processes","hardware","packages")}
    options["megaraid"] = {"enabled":True,"snapshot_path":str(target),"interval":2,"timeout":2,"max_age":15}
    config = root / "exporter.yml"
    config.write_text(yaml.safe_dump({"host":{"name":"image-control"}, "http":{"inventory_enabled":True}, "collectors":options}))
    exporter = subprocess.Popen(["/opt/host-exporter/bin/kolla-host-exporter", "--config", str(config)])
    def fetch(path):
        with urlopen("http://127.0.0.1:9188"+path,timeout=2) as response:
            return response.read()
    last_success = 0
    try:
        for stage in fixtures[:4] + [{"stage":"stale","snapshot":fixtures[2]["snapshot"]}] + fixtures[-1:]:
            name = stage["stage"]
            record = dict(stage["snapshot"])
            record["observed_at"] = int(time.time()) - (25 if name == "stale" else 0)
            if record["source"] == "ok":
                last_success = record["observed_at"]
            record["last_success_at"] = min(record["observed_at"],last_success)
            temp = root/"next"
            temp.write_text(json.dumps(record))
            temp.replace(target)
            match_state = {"healthy":"optimal","degraded":"degraded","offline":"offline","recovered":"optimal"}.get(name)
            match_consumer = ["mariadb"] if name in ("healthy","degraded","recovered") else []
            expected_source = "stale" if name == "stale" else record["source"]
            raw = ""
            for attempt in range(75):
                assert exporter.poll() is None, "exporter exited early"
                try:
                    raw = fetch("/metrics").decode()
                    samples = [s for f in text_string_to_metric_families(raw) for s in f.samples]
                    def metric(suffix):
                        return [s for s in samples if s.name == "kolla_host_megaraid_"+suffix and s.labels["host"] == "image-control"]
                    source_up, = metric("source_up")
                    stamp, = metric("last_success_timestamp_seconds")
                    states = [s.labels["state"] for s in metric("volume_state_info")]
                    consumers = [s.labels["consumer"] for s in metric("consumer_volume_info")]
                    members = sorted(int(s.labels["slot"]) for s in metric("member_state_info"))
                    inv = json.loads(fetch("/api/v1/inventory?section=megaraid"))["data"]["source"]
                    if (source_up.value == (expected_source == "ok") and stamp.value == last_success and
                            states == ([match_state] if match_state else []) and consumers == match_consumer and
                            members == {"healthy":[4,5],"degraded":[4],"recovered":[4,5]}.get(name,[]) and inv == expected_source):
                        print(name,"source_up",source_up.value,"state",states,"slots",members,"consumers",consumers,"last_success",stamp.value,flush=True)
                        break
                except (ValueError, OSError, KeyError):
                    pass
                time.sleep(.2)
            else:
                raise AssertionError((name,raw[-1500:]))
    finally:
        exporter.terminate()
        exporter.wait(timeout=12)
print("MEGARAID_IMAGE_PASS",flush=True)
