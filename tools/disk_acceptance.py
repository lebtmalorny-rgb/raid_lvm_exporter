"""Read-only verification of Kolla SSD monitoring from the monitored Linux host."""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request


DISK_RULES = {
    "kolla_host_disk:expected", "kolla_host_disk:smart_target_up", "kolla_host_disk:smart_device",
    "kolla_host_disk:smart_readable", "kolla_host_disk:smart_failed", "KollaHostDiskSmartTargetMissing",
    "KollaHostDiskSmartDataMissing", "KollaHostDiskSmartHealthFailed",
}


class CheckError(Exception):
    pass


def backing_disks(roots, devno):
    """lsblk repeats an LV under each parent. Keep every parent of this mount."""
    found = {}

    def walk(node, disk):
        if node["type"] == "disk":
            disk = node
        if node["maj:min"] == devno:
            if not disk or not disk.get("serial") or not disk.get("kname"):
                raise CheckError("backing device has no independent Linux disk identity")
            name, serial = disk["kname"], disk["serial"].strip()
            if not serial or (name in found and found[name] != serial):
                raise CheckError("empty or inconsistent Linux disk serial")
            found[name] = serial
        for child in node.get("children", []):
            walk(child, disk)

    for root in roots:
        walk(root, None)
    if not found:
        raise CheckError("mount device is absent from the local lsblk tree")
    return found


def local_paths(consumers):
    def read_json(command):
        result = subprocess.run(command, timeout=15, check=True, capture_output=True)
        return json.loads(result.stdout)

    devices = read_json(["lsblk", "--json", "--tree", "--output", "NAME,KNAME,TYPE,MAJ:MIN,SERIAL"])
    local = {}
    for consumer in consumers:
        name, sep, path = consumer.partition("=")
        if not sep or not name or not name.isprintable() or name in local or not Path(path).is_absolute():
            raise CheckError("supply each consumer once as NAME=/canonical/host/path")
        try:
            canonical = Path(path).resolve(strict=True)
        except OSError:
            raise CheckError(f"{name}: local path is missing or inaccessible") from None
        if str(canonical) != path:
            raise CheckError(f"{name}: path must be canonical and exist on this host")
        mounts = read_json(["findmnt", "--json", "--output", "TARGET,MAJ:MIN", "--target", path])
        rows = mounts["filesystems"]
        if len(rows) != 1:
            raise CheckError(f"{name}: findmnt did not identify one mount")
        local[name] = rows[0]["target"], backing_disks(devices["blockdevices"], rows[0]["maj:min"])
    return local


def check_rules(response):
    groups = [g for g in response["data"]["groups"] if g["name"] == "kolla-host-disk"]
    if len(groups) != 1:
        raise CheckError("expected one loaded kolla-host-disk rule group")
    healthy = {r["name"] for r in groups[0]["rules"] if r["health"] == "ok"}
    if DISK_RULES - healthy:
        raise CheckError("missing or unevaluated SSD rule: " + ", ".join(sorted(DISK_RULES - healthy)))


def check(host, local, vector):
    job = "host-exporter-" + host

    def select(metric, **labels):
        return [(r["metric"], float(r["value"][1])) for r in vector
                if r["metric"]["__name__"] == metric
                and all(r["metric"].get(k) == v for k, v in labels.items())]

    exporter = select("up", job=job, exporter_host=host)
    smart = select("up", job="host-optional", source="smartctl", host=host)
    for label, target in (("host exporter", exporter), ("SMART exporter", smart)):
        if len(target) != 1 or target[0][1] != 1:
            raise CheckError(f"{label}: expected exactly one reachable scrape target")

    source = {"host": host, "job": job, "instance": exporter[0][0]["instance"]}
    expected = {(r["model_name"], r["serial_number"]) for r, value in
                select("kolla_host_disk_expected_info", **source) if value == 1}
    if not expected or any(not model or not serial for model, serial in expected):
        raise CheckError("no complete expected SSD inventory for this exporter")
    if select("kolla_host_disk:smart_failed", host=host):
        raise CheckError("SMART reports a critical condition on an expected disk")
    # A previous recording-rule sample may briefly survive a new SMART scrape.
    observed = {(r.get("model_name"), r.get("serial_number"), r.get("device")) for r, value in
                select("smartctl_device", host=host, instance=smart[0][0]["instance"],
                       job="host-optional", source="smartctl") if value == 1}
    readable = {}
    for r, value in select("kolla_host_disk:smart_readable", host=host):
        if value == 1 and (r["model_name"], r["serial_number"], r["device"]) in observed:
            readable.setdefault((r["model_name"], r["serial_number"]), set()).add(r["device"])
    if expected != set(readable):
        raise CheckError("expected and readable SMART identities differ")

    for name, (mount, disks) in local.items():
        states = select("kolla_host_disk_consumer_status", **source, consumer=name)
        if len(states) != 1 or states[0][0]["status"] != "mapped" or states[0][1] != 1:
            raise CheckError(f"{name}: exporter has no current mapped topology")
        links = select("kolla_host_disk_consumer_info", **source, consumer=name)
        if not links or any(r["mountpoint"] != mount or value != 1 for r, value in links):
            raise CheckError(f"{name}: exporter and findmnt disagree on the mount")
        bindings = {r["device"] for r, _ in links}
        leaves = {dev for dev in bindings if not re.fullmatch(r"nvme[0-9]+", dev)}
        if leaves != set(disks):
            raise CheckError(f"{name}: exporter and lsblk disagree on backing devices")
        for dev, serial in disks.items():
            identities = [identity for identity in expected if identity[1] == serial]
            if len(identities) != 1:
                raise CheckError(f"{name}: Linux disk serial is missing or ambiguous in SMART inventory")
            smart_devices = readable[identities[0]]
            # SATA uses the kernel disk name. For NVMe smartctl can open the controller.
            aliases = {dev}
            if len(disks) == 1 and re.fullmatch(r"nvme[0-9]+n[0-9]+", dev):
                aliases.update(k for k in bindings if re.fullmatch(r"nvme[0-9]+", k))
            if not aliases.intersection(smart_devices):
                raise CheckError(f"{name}: SMART device does not match the local backing disk")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetcher(origin, ca_file, token_file):
    url = urllib.parse.urlsplit(origin)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.password is not None or url.query or url.fragment or url.path not in ("", "/")):
        raise CheckError("expected an HTTP(S) Prometheus origin without credentials")
    headers = {}
    if token_file:
        try:
            loopback = ipaddress.ip_address(url.hostname).is_loopback
        except ValueError:
            loopback = False
        if url.scheme != "https" and not loopback:
            raise CheckError("TLS is required for tokens outside loopback")
        with Path(token_file).open("rb") as f:
            token = f.read(4097)
        if len(token) > 4096 or not re.fullmatch(rb"[!-~]+", token.strip()):
            raise CheckError("invalid bearer token file")
        headers["Authorization"] = "Bearer " + token.strip().decode("ascii")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_file)))

    def get(route, params):
        request = urllib.request.Request(origin.rstrip("/") + "/api/v1/" + route
                                         + "?" + urllib.parse.urlencode(params), headers=headers)
        with opener.open(request, timeout=10) as response:
            data = response.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise CheckError("Prometheus response exceeds 8 MiB")
        result = json.loads(data)
        if result.get("status") != "success" or result.get("warnings"):
            raise CheckError("Prometheus returned an error or partial query response")
        return result

    return get


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prometheus_url", help="Prometheus origin")
    parser.add_argument("--host", required=True, help="Kolla inventory hostname of this Linux node")
    parser.add_argument("--consumer", required=True, action="append", help="NAME=/canonical/host/path (repeatable)")
    parser.add_argument("--ca-file")
    parser.add_argument("--token-file", help="Prometheus bearer token file")
    args = parser.parse_args(argv)
    try:
        get = fetcher(args.prometheus_url, args.ca_file, args.token_file)
        local = local_paths(args.consumer)
        check_rules(get("rules", {"rule_group[]": "kolla-host-disk"}))
        host = json.dumps(args.host, ensure_ascii=False)
        job = json.dumps("host-exporter-" + args.host, ensure_ascii=False)
        names = "kolla_host_disk_expected_info|kolla_host_disk_consumer_info|kolla_host_disk_consumer_status"
        query = (f'{{__name__=~"{names}",job={job},host={host}}}'
                 f' or {{__name__=~"kolla_host_disk:smart_readable|kolla_host_disk:smart_failed",host={host}}}'
                 f' or smartctl_device{{job="host-optional",source="smartctl",host={host}}}'
                 f' or up{{job="host-optional",source="smartctl",host={host}}}'
                 f' or up{{job={job},exporter_host={host}}}')
        data = get("query", {"query": query})["data"]
        if data["resultType"] != "vector":
            raise CheckError("Prometheus did not return an instant vector")
        check(args.host, local, data["result"])
        for name, (mountpoint, disks) in local.items():
            print(f"PASS {name} → {mountpoint} → {', '.join(sorted(disks))} (SMART)")
        return 0
    except CheckError as error:
        print("FAIL " + str(error), file=sys.stderr)
    except subprocess.CalledProcessError as error:
        print(f"FAIL {error.cmd[0]} exited with status {error.returncode}", file=sys.stderr)
    except urllib.error.HTTPError as error:
        print(f"FAIL Prometheus HTTP {error.code}", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print("FAIL could not read Linux or Prometheus evidence (" + type(error).__name__ + ")", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
