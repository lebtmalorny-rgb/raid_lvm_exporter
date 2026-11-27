"""Validated configuration; deployment only supplies addressing and host access."""

import copy
import ipaddress
import math
import re
from pathlib import Path

import yaml


DEFAULTS = {
    "http": {"listen": "127.0.0.1", "port": 9188, "inventory_enabled": False,
             "inventory_token_file": "", "metrics_token_file": "", "tls_cert": "",
             "tls_key": "", "workers": 16, "request_timeout": 5},
    "host": {"name": "", "nova_name": "", "node_instance": "", "libvirt_instance": "",
             "cadvisor_instance": "", "bmc_instance": "", "storage_instance": ""},
    "paths": {"proc": "/host/proc", "sys": "/host/sys", "etc": "/host/etc",
              "dpkg_status": "/host/var/lib/dpkg/status", "rpm_db": "/host/var/lib/rpm"},
    "limits": {"max_records": 10000, "max_file_bytes": 16777216,
               "max_snapshot_bytes": 8388608, "max_response_bytes": 4194304,
               "max_page_size": 500},
    "network": {"interfaces": [], "expected_interfaces": [], "expected_bonds": []},
    "disk": {"expected": [], "consumers": []},
    "collectors": {
        "megaraid": {"enabled": False, "required": False, "interval": 15, "timeout": 5,
                     "snapshot_path": "/run/kolla-megaraid/status.json", "max_age": 180},
        "mdraid": {"enabled": False, "required": False, "interval": 15, "timeout": 5,
                   "expected_arrays": []},
        "disk": {"enabled": False, "required": False, "interval": 60, "timeout": 5},
        "thin_pool": {"enabled": False, "required": False, "interval": 15, "timeout": 5,
                      "snapshot_path": "/run/kolla-thin-pools/status.json", "max_age": 90,
                      "expected_pools": []},
        "network": {"enabled": False, "required": False, "interval": 15, "timeout": 5,
                    "max_interfaces": 256, "max_bonds": 64},
        "ovs": {"enabled": False, "required": False, "interval": 15, "timeout": 5,
                "socket": "/run/host-network-reader/api.sock", "max_rows": 4096},
        "system": {"enabled": True, "required": True, "interval": 300, "timeout": 5},
        "hardware": {"enabled": True, "required": False, "interval": 300, "timeout": 5},
        "packages": {"enabled": True, "required": False, "interval": 300, "timeout": 30,
                     "allowlist": [], "rpm_binary": "/usr/bin/rpm"},
        "processes": {"enabled": True, "required": False, "interval": 30, "timeout": 5,
                      "groups": {}},
        "containers": {"enabled": False, "required": False, "interval": 30, "timeout": 5,
                       "engine": "docker", "socket": "/run/docker.sock", "url": "",
                       "ca_file": ""},
    },
}


def merge(base, extra, path=""):
    if not isinstance(extra, dict):
        raise ValueError("configuration sections must be mappings: " + path)
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if key not in base:
            raise ValueError("unknown configuration key: " + path + key)
        if isinstance(base[key], dict) and key != "groups":
            out[key] = merge(base[key], value, path + key + ".")
        else:
            out[key] = copy.deepcopy(value)
    return out


def positive(value, name, maximum=1e9):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= maximum:
        raise ValueError("invalid positive value: " + name)


def validate(data):
    c = merge(DEFAULTS, data)
    h = c["http"]
    ip = ipaddress.ip_address(h["listen"])
    for name in ["port", "workers"]:
        if type(h[name]) is not int:
            raise ValueError("integer required: " + name)
        positive(h[name], name, 65535 if name == "port" else 256)
    positive(h["request_timeout"], "request_timeout", 120)
    if type(h["inventory_enabled"]) is not bool:
        raise ValueError("inventory_enabled must be boolean")
    if bool(h["tls_cert"]) != bool(h["tls_key"]):
        raise ValueError("TLS certificate and key must be configured together")
    if h["inventory_enabled"] and not ip.is_loopback and not (h["tls_cert"] and h["inventory_token_file"]):
        raise ValueError("network inventory requires TLS and a token file")
    for name, value in c["limits"].items():
        if type(value) is not int:
            raise ValueError("integer required: " + name)
        positive(value, name, 67108864)
    for name, path in c["paths"].items():
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError("absolute host path required: " + name)
    for name, value in c["host"].items():
        if not isinstance(value, str) or len(value) > 512 or any(ord(x) < 32 for x in value):
            raise ValueError("invalid host metadata: " + name)
    for name, opts in c["collectors"].items():
        for flag in ["enabled", "required"]:
            if type(opts[flag]) is not bool:
                raise ValueError("boolean required: " + name + "." + flag)
        if opts["required"] and not opts["enabled"]:
            raise ValueError("required collector cannot be disabled: " + name)
        positive(opts["interval"], "interval", 86400)
        positive(opts["timeout"], "timeout", 300)
        if opts["timeout"] > opts["interval"]:
            raise ValueError("timeout exceeds interval: " + name)
    groups = c["collectors"]["processes"]["groups"]
    if not isinstance(groups, dict) or len(groups) > 128:
        raise ValueError("process groups must be a bounded mapping")
    for name, patterns in groups.items():
        if not isinstance(name, str) or not name or len(name) > 64 or not isinstance(patterns, list):
            raise ValueError("invalid process group")
        for pattern in patterns:
            if not isinstance(pattern, str) or len(pattern) > 256:
                raise ValueError("invalid process pattern")
            re.compile(pattern)
    packages = c["collectors"]["packages"]
    if not isinstance(packages["allowlist"], list) or len(packages["allowlist"]) > 256 or any(not isinstance(x, str) or len(x) > 256 for x in packages["allowlist"]):
        raise ValueError("invalid package allowlist")
    if not isinstance(packages["rpm_binary"], str) or not Path(packages["rpm_binary"]).is_absolute():
        raise ValueError("rpm_binary must be absolute")
    runtime = c["collectors"]["containers"]
    if runtime["engine"] not in ("docker", "podman"):
        raise ValueError("unsupported runtime engine")
    if runtime["url"]:
        from urllib.parse import urlsplit
        url = urlsplit(runtime["url"])
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("runtime URL must be a plain HTTP(S) origin")
    elif not isinstance(runtime["socket"], str) or not Path(runtime["socket"]).is_absolute():
        raise ValueError("runtime socket must be absolute")
    from .network_config import validate_network
    validate_network(c)
    from .disk_config import validate_disk
    validate_disk(c)
    from .collectors.mdraid import ARRAY_NAME, MAX_ARRAYS
    md = c["collectors"]["mdraid"]
    if md["enabled"] and not c["host"]["name"].strip():
        raise ValueError("mdraid requires an explicit host.name")
    arrays = md["expected_arrays"]
    if (not isinstance(arrays, list) or len(arrays) > MAX_ARRAYS
            or any(not isinstance(a, str) or not ARRAY_NAME.fullmatch(a) for a in arrays)
            or len(set(arrays)) != len(arrays)):
        raise ValueError("mdraid.expected_arrays must list unique kernel MD array names")
    for name in ("thin_pool", "megaraid"):
        opts = c["collectors"][name]
        if opts["enabled"] and not c["host"]["name"].strip():
            raise ValueError(f"{name} requires an explicit host.name")
        positive(opts["max_age"], f"{name}.max_age", 86400)
        if not isinstance(opts["snapshot_path"], str) or not Path(opts["snapshot_path"]).is_absolute():
            raise ValueError(f"{name}.snapshot_path must be absolute")
    pools = c["collectors"]["thin_pool"]["expected_pools"]
    if (not isinstance(pools, list) or len(pools) > 128
            or any(not isinstance(p, str) or not re.fullmatch(r"[A-Za-z0-9+_.-]{1,127}", p) for p in pools)
            or len(set(pools)) != len(pools)):
        raise ValueError("thin_pool.expected_pools must list unique device-mapper names")
    return c


class UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ValueError("duplicate YAML key")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load(path):
    with open(path, "rb") as f:
        raw = f.read(1048577)
    if len(raw) > 1048576:
        raise ValueError("configuration too large")
    return validate(yaml.load(raw, Loader=UniqueLoader) or {})
