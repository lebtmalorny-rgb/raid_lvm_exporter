from pathlib import Path
import subprocess
import tempfile

from kolla_host_exporter.model import Unsupported
from .common import read, bounded


def parse_dpkg(text):
    items = []
    for paragraph in text.split("\n\n"):
        fields = {}
        for line in paragraph.splitlines():
            if line and not line[0].isspace() and ":" in line:
                key, value = line.split(":", 1)
                fields[key] = value.strip()
        if fields.get("Status") == "install ok installed":
            items.append({"name": fields["Package"], "version": fields["Version"],
                          "architecture": fields.get("Architecture", "unknown")})
    return sorted(items, key=lambda x: (x["name"], x["architecture"], x["version"]))


def parse_rpm(text):
    items = []
    for line in text.splitlines():
        name, epoch, version, release, arch = line.split("\t")
        full = version + "-" + release
        if epoch not in ("0", "(none)", ""):
            full = epoch + ":" + full
        items.append({"name": name, "version": full, "architecture": arch})
    return sorted(items, key=lambda x: (x["name"], x["architecture"], x["version"]))


def collect(config, previous=None):
    status = Path(config["paths"]["dpkg_status"])
    if status.exists():
        return bounded(parse_dpkg(read(status, config)), config, manager="dpkg")
    db = Path(config["paths"]["rpm_db"])
    if not (db / "rpmdb.sqlite").is_file():
        raise Unsupported("rpm_sqlite_database_unavailable")
    opts = config.get("collectors", {}).get("packages", {})
    binary = opts.get("rpm_binary", "/usr/bin/rpm")
    if not Path(binary).is_file():
        raise Unsupported("rpm_tool_unavailable")
    cmd = [binary, "--dbpath", str(db), "-qa", "--qf",
           "%{NAME}\t%{EPOCH}\t%{VERSION}\t%{RELEASE}\t%{ARCH}\n"]
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc = subprocess.run(cmd, stdout=stdout, stderr=stderr,
                              timeout=opts.get("timeout", 30), check=False,
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        if proc.returncode:
            raise Unsupported("rpm_query_failed_or_incompatible")
        stdout.seek(0)
        limit = config.get("limits", {}).get("max_file_bytes", 16777216)
        raw = stdout.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("source_size_limit")
    return bounded(parse_rpm(raw.decode("utf-8")), config, manager="rpm")
