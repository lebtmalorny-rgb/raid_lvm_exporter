"""Independent, killable collectors and immutable snapshots for fast scrapes."""

import copy
from dataclasses import asdict
import importlib
import json
import multiprocessing
import os
import signal
import threading
import time
import uuid

from .model import Result, Unsupported


class CollectorFailure(RuntimeError):
    pass


def _worker(conn, function, config, previous, max_bytes):
    try:
        if hasattr(os, "setsid"):
            os.setsid()
        try:
            result = function(config, previous)
            raw = json.dumps({"result": asdict(result)}, allow_nan=False).encode()
            if len(raw) > max_bytes:
                raw = b'{"error":"snapshot_size_limit"}'
        except Unsupported:
            raw = b'{"error":"unsupported"}'
        except PermissionError:
            raw = b'{"error":"permission_denied"}'
        except FileNotFoundError:
            raw = b'{"error":"not_found"}'
        except (ValueError, KeyError, TypeError):
            raw = b'{"error":"invalid_data"}'
        except Exception:
            raw = b'{"error":"collection_failed"}'
        conn.send_bytes(raw)
    finally:
        conn.close()


def _terminate(process):
    if process.is_alive():
        # Each worker establishes its own session. Kill any rpm child too.
        try:
            if os.getpgid(process.pid) == process.pid:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (ProcessLookupError, PermissionError):
            process.kill()
    process.join(timeout=1)


def run_isolated(function, config, previous, timeout, max_bytes):
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_worker, args=(writer, function, config, previous, max_bytes), daemon=True)
    process.start()
    writer.close()
    try:
        if not reader.poll(timeout):
            raise CollectorFailure("timeout")
        try:
            payload = json.loads(reader.recv_bytes(maxlength=max_bytes))
        except (EOFError, OSError, ValueError):
            raise CollectorFailure("invalid_worker_response") from None
        if "error" in payload:
            raise CollectorFailure(payload["error"])
        return Result(**payload["result"])
    finally:
        reader.close()
        _terminate(process)


class SnapshotStore:
    def __init__(self, config):
        self.config = config
        self.lock = threading.RLock()
        self.identity = uuid.uuid4().hex
        self.revision = 0
        self.entries = {}
        self.states = {}
        for name, opts in config["collectors"].items():
            self.entries[name] = {"enabled": opts["enabled"], "required": opts["required"],
                "supported": True, "status": "pending" if opts["enabled"] else "disabled",
                "last_success": 0, "last_attempt": 0, "collected_at": 0,
                "duration_seconds": 0, "skipped": 0, "runs": 0, "errors": 0,
                "error": None, "data": {}, "_success_mono": None}

    def update(self, name, result, now=None, duration=0):
        wall = time.time() if now is None else now
        mono = time.monotonic() if now is None else now
        with self.lock:
            e = self.entries[name]
            e.update(last_attempt=wall, _poll_mono=mono, duration_seconds=duration, skipped=result.skipped,
                     supported=result.supported, error=None)
            e["runs"] += 1
            if result.partial:
                e["status"] = "partial"
                e["errors"] += 1
                if not e["last_success"] or result.replace_on_partial:
                    e["data"] = copy.deepcopy(result.data)
                    e["collected_at"] = wall
            else:
                e.update(status="success", last_success=wall, collected_at=wall,
                         data=copy.deepcopy(result.data), _success_mono=mono)
            if not result.partial or result.replace_on_partial:
                self.states[name] = copy.deepcopy(result.state)
            self.revision += 1

    def fail(self, name, code, now=None, duration=0):
        with self.lock:
            e = self.entries[name]
            e.update(status="error", error=code, last_attempt=time.time() if now is None else now,
                     duration_seconds=duration, supported=code != "unsupported")
            e["runs"] += 1
            e["errors"] += 1
            self.revision += 1

    def previous(self, name):
        with self.lock:
            return copy.deepcopy(self.states.get(name))

    def view(self, now=None):
        mono = time.monotonic() if now is None else now
        wall = time.time() if now is None else now
        with self.lock:
            entries = copy.deepcopy(self.entries)
            snapshot_id = self.identity + ":" + str(self.revision)
        for name, e in entries.items():
            last = e.pop("_success_mono")
            poll = e.pop("_poll_mono", None)
            e["age_seconds"] = max(0, mono - last) if last is not None else None
            e["stale"] = last is None or e["age_seconds"] >= 2 * self.config["collectors"][name]["interval"]
            if name == "mdraid" and e["enabled"]:
                from .mdraid_metrics import expire_snapshot
                expire_snapshot(e)
                snapshot_id += ":" + e["data"]["source"]
            if name == "megaraid" and e["enabled"]:
                from .megaraid_metrics import expire_snapshot
                opts = self.config["collectors"][name]
                poll_expired = poll is None or mono - poll >= 2 * opts["interval"]
                expire_snapshot(e, wall, opts["max_age"], poll_expired)
                snapshot_id += ":" + e["data"]["source"]
            if name == "thin_pool" and e["enabled"]:
                from .thin_pool_metrics import expire_snapshot
                expire_snapshot(e, wall, self.config["collectors"][name]["max_age"])
                # Expiration can change inventory pages between collector runs.
                snapshot_id += ":" + e["data"]["source"]
        return {"schema_version": 1, "snapshot_id": snapshot_id,
                "generated_at": wall, "collectors": entries}

    def ready(self, now=None):
        return all(not e["stale"] and e["status"] == "success"
                   for e in self.view(now)["collectors"].values() if e["required"])


class Scheduler:
    def __init__(self, config, store):
        self.config, self.store = config, store
        self.stop_event = threading.Event()
        self.threads = []

    def _loop(self, name):
        opts = self.config["collectors"][name]
        collect = importlib.import_module("kolla_host_exporter.collectors." + name).collect
        while not self.stop_event.is_set():
            start = time.monotonic()
            try:
                result = run_isolated(collect, self.config, self.store.previous(name),
                    timeout=opts["timeout"], max_bytes=self.config["limits"]["max_snapshot_bytes"])
                self.store.update(name, result, duration=time.monotonic() - start)
            except CollectorFailure as e:
                self.store.fail(name, str(e), duration=time.monotonic() - start)
            except Exception:
                self.store.fail(name, "scheduler_failed", duration=time.monotonic() - start)
            self.stop_event.wait(max(0.1, opts["interval"] - (time.monotonic() - start)))

    def start(self):
        for name, opts in self.config["collectors"].items():
            if opts["enabled"]:
                thread = threading.Thread(target=self._loop, args=(name,), daemon=True, name="collector-" + name)
                thread.start()
                self.threads.append(thread)

    def stop(self):
        self.stop_event.set()
        for thread in self.threads:
            thread.join(timeout=max(o["timeout"] for o in self.config["collectors"].values()) + 2)
