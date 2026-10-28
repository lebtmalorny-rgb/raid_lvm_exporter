import importlib
import json
import os
import socketserver
import threading
import tempfile
from http.server import BaseHTTPRequestHandler

import pytest


def module(name):
    try:
        return importlib.import_module("kolla_host_exporter.collectors." + name)
    except ModuleNotFoundError:
        pytest.fail("collector is not implemented: " + name)


def put(root, path, text):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def cfg(root):
    return {"paths": {"proc": str(root / "proc"), "sys": str(root / "sys"),
                      "etc": str(root / "etc"), "dpkg_status": str(root / "status"),
                      "rpm_db": str(root / "rpm")},
            "limits": {"max_records": 1000, "max_file_bytes": 1048576},
            "host": {"name": "inventory-name"}, "collectors": {}}


def test_system_reads_host_not_container(tmp_path):
    m = module("system")
    put(tmp_path, "etc/hostname", "compute-1\n")
    put(tmp_path, "etc/os-release", 'ID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n')
    put(tmp_path, "proc/sys/kernel/osrelease", "6.8.0-test\n")
    put(tmp_path, "proc/stat", "cpu 10 20 30\nbtime 1700000000\n")
    result = m.collect(cfg(tmp_path))
    assert result.data["hostname"] == "compute-1"
    assert result.data["kernel"] == "6.8.0-test"
    assert result.data["os_id"] == "ubuntu"
    assert result.data["boot_time_seconds"] == 1700000000
    assert result.partial is False


def test_system_missing_os_is_not_success(tmp_path):
    with pytest.raises(OSError):
        module("system").collect(cfg(tmp_path))


def test_hardware_cpu_numa_and_optional_dmi(tmp_path):
    m = module("hardware")
    put(tmp_path, "sys/devices/system/cpu/online", "0-1,4-5\n")
    put(tmp_path, "sys/devices/system/cpu/cpu0/topology/physical_package_id", "0\n")
    put(tmp_path, "sys/devices/system/cpu/cpu0/topology/core_id", "0\n")
    put(tmp_path, "sys/devices/system/cpu/cpu0/topology/thread_siblings_list", "0,4\n")
    put(tmp_path, "sys/devices/system/node/node0/cpulist", "0-1\n")
    put(tmp_path, "sys/class/dmi/id/bios_vendor", "Example BIOS\n")
    r = m.collect(cfg(tmp_path))
    assert r.data["online_cpus"] == [0, 1, 4, 5]
    assert r.data["numa"][0] == {"node": 0, "cpus": [0, 1]}
    assert r.data["dmi"]["bios_vendor"] == "Example BIOS"
    assert r.data["cpus"][0]["siblings"] == [0, 4]


def test_dpkg_only_installed_preserves_multiarch(tmp_path):
    m = module("packages")
    put(tmp_path, "status", "Package: libx\nStatus: install ok installed\nVersion: 1:2.3-4\nArchitecture: amd64\nDescription: hello\n continued\n\nPackage: libx\nStatus: install ok installed\nVersion: 1:2.3-4\nArchitecture: i386\n\nPackage: old\nStatus: deinstall ok config-files\nVersion: 9\n\n")
    r = m.collect(cfg(tmp_path))
    assert r.data["manager"] == "dpkg"
    assert r.data["items"] == [
        {"name": "libx", "version": "1:2.3-4", "architecture": "amd64"},
        {"name": "libx", "version": "1:2.3-4", "architecture": "i386"}]


def test_rpm_keeps_epoch_release_and_architecture():
    r = module("packages").parse_rpm("qemu\t2\t8.2\t7.el9\tx86_64\nlibx\t(none)\t1.2\t3\taarch64\n")
    assert r == [
        {"name": "libx", "version": "1.2-3", "architecture": "aarch64"},
        {"name": "qemu", "version": "2:8.2-7.el9", "architecture": "x86_64"}]


def test_record_limit_is_explicit_partial(tmp_path):
    put(tmp_path, "status", "".join(f"Package: p{i}\nStatus: install ok installed\nVersion: 1\nArchitecture: all\n\n" for i in range(3)))
    c = cfg(tmp_path)
    c["limits"]["max_records"] = 2
    r = module("packages").collect(c)
    assert len(r.data["items"]) == 2
    assert r.partial and r.skipped == 1


def stat(pid=42, comm="qemu (vm) worker", ticks=150, start=1000):
    # fields 3..24: state, ppid..cmajflt, utime, stime, cutime, cstime,
    # priority, nice, num_threads, itrealvalue, starttime, vsize, rss.
    fields = ["S", "1", "1", "1", "0", "0", "0", "0", "0", "0", "0",
              str(ticks), "50", "0", "0", "20", "0", "3", "0", str(start), "8192", "2"]
    return f"{pid} ({comm}) " + " ".join(fields)


def test_proc_stat_comm_and_pid_reuse(tmp_path):
    m = module("processes")
    put(tmp_path, "proc/42/stat", stat())
    put(tmp_path, "proc/42/status", "Name:\tqemu\nUid:\t1000\t1000\t1000\t1000\n")
    c = cfg(tmp_path)
    c["collectors"]["processes"] = {"groups": {"virtual-machines": ["qemu.*"]}}
    a = m.collect(c)
    assert a.data["items"][0]["name"] == "qemu (vm) worker"
    assert a.data["items"][0]["cpu_seconds"] == 200 / os.sysconf("SC_CLK_TCK")
    assert a.data["items"][0]["rss_bytes"] == 2 * os.sysconf("SC_PAGE_SIZE")
    assert a.data["groups"][0]["name"] == "virtual-machines"
    put(tmp_path, "proc/42/stat", stat(ticks=1, start=9000))
    b = m.collect(c, a.state)
    assert b.data["groups"][0]["cpu_ratio"] == 0
    assert "cmdline" not in json.dumps(b.data)


def test_malformed_process_does_not_hide_good_process(tmp_path):
    put(tmp_path, "proc/42/stat", stat())
    put(tmp_path, "proc/99/stat", "broken")
    r = module("processes").collect(cfg(tmp_path))
    assert len(r.data["items"]) == 1
    assert r.partial and r.skipped == 1


def test_container_get_lists_stopped_without_inspection_secrets(tmp_path):
    m = module("containers")
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            body = json.dumps([{"Id": "a" * 64, "Names": ["/nova_compute"],
                               "Image": "registry/nova:tag", "ImageID": "sha256:abc",
                               "State": "exited", "Status": "Exited (0)", "Created": 123,
                               "Labels": {"secret": "must-not-leak"}}]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass
    class Server(socketserver.UnixStreamServer):
        pass
    # macOS limits sockaddr_un paths to 104 bytes; pytest node paths exceed it.
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="khe-") as short:
        path = short + "/api.sock"
        server = Server(path, Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        c = cfg(tmp_path)
        c["collectors"]["containers"] = {"socket": path, "timeout": 2, "engine": "docker"}
        r = m.collect(c)
        server.shutdown()
        thread.join()
        server.server_close()
    assert seen == ["/containers/json?all=1"]
    assert r.data["items"][0]["state"] == "exited"
    assert r.data["items"][0]["name"] == "nova_compute"
    assert "must-not-leak" not in json.dumps(r.data)
