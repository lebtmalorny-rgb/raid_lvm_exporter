"""Run the same replay on the Kolla AIO and record independently observed service state."""
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID as GuestUUID

HERE = Path(__file__).resolve().parent
KIT = HERE.parent
PIN = "d56a50d0a67684cd29a5e204e627cfc833c60df3d3a9743349817232b6979d86"
UUID = str(GuestUUID(os.environ["LAB_AIO_UUID"]))
CONTROL_UUID = str(GuestUUID(os.environ["LAB_CONTROL_UUID"]))
VMID = int(os.environ["LAB_AIO_VMID"])
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR", "-o", "StrictHostKeyChecking=yes",
       "-o", "ConnectTimeout=5"]
AIO = SSH + ["--", os.environ["LAB_AIO_SSH"]]
CONTROL = SSH + ["--", os.environ["LAB_CONTROL_SSH"]]
SERVICE_STATE = """docker inspect --format '{{.Name}} {{.State.Status}} {{.State.Health.Status}} {{.State.StartedAt}} {{.RestartCount}}' nova_api nova_compute cinder_volume mariadb keystone"""


def read(connection, command):
    return subprocess.check_output(connection + [command], text=True).strip()


def health():
    lines = read(AIO, "hostname && cat /sys/class/dmi/id/product_uuid /proc/sys/kernel/random/boot_id && "
                 + SERVICE_STATE).splitlines()
    containers = {}
    for line in lines[3:]:
        name, status, condition, started_at, restarts = line.split()
        containers[name.lstrip("/")] = dict(status=status, health=condition, started_at=started_at, restarts=int(restarts))
    return dict(host=lines[0], uuid=lines[1], boot_id=lines[2], containers=containers)


def source_bundle():
    return subprocess.check_output([sys.executable, str(KIT / "bundle.py")])


def pack(path, additions, compression):
    with tarfile.open(path, "w:gz", compresslevel=compression) as archive, tarfile.open(fileobj=io.BytesIO(source_bundle())) as src:
        for member in src:
            archive.addfile(member, src.extractfile(member))
        for item in additions:
            archive.add(item, arcname=item.name, recursive=False)
    return path


def capture_storage(folder):
    command = """set -eu
test "$(cat /sys/class/dmi/id/product_uuid)" = %s
temp=$(mktemp -d /var/tmp/kolla-storage-read.XXXXXXXX)
trap 'rm -rf -- "$temp"' EXIT
tar -xzf - -C "$temp"
PYTHONPATH="$temp/lib" /usr/bin/python3 -B "$temp/live_storage.py"
""" % UUID
    with tempfile.TemporaryDirectory() as temp:
        path = pack(Path(temp) / "source.tar.gz", [HERE / "live_storage.py"], 1)
        with path.open("rb") as stream:
            data = json.loads(subprocess.check_output(AIO + [command], stdin=stream))
    assert data["uuid"] == UUID
    with (folder / "live-storage.json").open("x") as output:
        output.write(json.dumps(data, indent=2) + "\n")


def bundle(work):
    binary = work / "prometheus.gz"
    with binary.open("wb") as stream:
        subprocess.run(CONTROL + ["set -o pipefail; test \"$(cat /sys/class/dmi/id/product_uuid)\" = "
                                  f"{CONTROL_UUID} && "
                                  "docker exec prometheus_server cat /opt/prometheus/prometheus | gzip -1c"],
                       stdout=stream, check=True)
    return pack(work / "kit.tar.gz", [binary], 0)


def run():
    inventory = read(SSH + ["--", os.environ["LAB_PVE_SSH"]],
                     f"qm status {VMID} && qm config {VMID} | grep -E '^(name|smbios1):'")
    before = health()
    assert before["uuid"] == UUID and UUID in inventory and "status: running" in inventory
    assert set(before["containers"]) == {"nova_api", "nova_compute", "cinder_volume", "mariadb", "keystone"}
    assert all(c["status"] == "running" and c["health"] == "healthy" for c in before["containers"].values())
    guest_command = "bash -c %s replay %s %s" % (shlex.quote((KIT / "guest.sh").read_text()), UUID, PIN)
    with tempfile.TemporaryDirectory(prefix="kolla-aio-replay-") as temp:
        work = Path(temp)
        with bundle(work).open("rb") as archive, tempfile.TemporaryFile() as raw:
            with subprocess.Popen(AIO + [guest_command], stdin=archive, stdout=raw, stderr=subprocess.PIPE) as proc:
                log = []
                for line in proc.stderr:
                    message = line.decode().strip()
                    print(message, file=sys.stderr, flush=True)
                    log.append(message)
                if proc.wait():
                    raise RuntimeError("guest replay failed")
            raw.seek(0)
            data = json.load(raw)
    remote_dir, = [x.removeprefix("private_run=") for x in log if x.startswith("private_run=")]
    assert re.fullmatch(r"/var/tmp/kolla-vd-replay\.[A-Za-z0-9]+", remote_dir)
    assert remote_dir + "/prometheus: OK" in log
    ns, = [m[1] for line in log if (m := re.fullmatch(r"net:\[(\d+)\]", line))]
    cleanup = read(AIO, "set -eu; test ! -e " + shlex.quote(remote_dir) +
                   "; namespaces=$(lsns -t net -n -o NS); if grep -qw " + ns +
                   " <<< \"$namespaces\"; then exit 1; fi; echo removed")
    after = health()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = HERE / ("run-" + stamp)
    folder.mkdir()
    (folder / "result.json").write_text(json.dumps(data, indent=2) + "\n")
    environment = dict(vmid=VMID, ssh_target=os.environ["LAB_AIO_SSH"], pve_inventory=inventory.splitlines(),
                       prometheus_sha256=PIN, scenario_sha256=hashlib.sha256((KIT / "replay.py").read_bytes()).hexdigest(),
                       before=before, after=after, guest_temp=remote_dir, guest_net_namespace=int(ns),
                       cleanup=cleanup)
    (folder / "environment.json").write_text(json.dumps(environment, indent=2) + "\n")
    print(folder, flush=True)
    assert before == after and cleanup == "removed"
    assert data["host"] == before["host"] and data["events"][-1]["phase"] == "restored"
    capture_storage(folder)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "--storage-only":
        folder = Path(sys.argv[2]).resolve(strict=True)
        assert json.loads((folder / "environment.json").read_text())["before"]["uuid"] == UUID
        capture_storage(folder)
    else:
        sys.exit("usage: run.py [--storage-only RUN_DIRECTORY]")
