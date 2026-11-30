"""Build the small source-only replay tarball on stdout using this checkout's venv."""
import importlib
import importlib.metadata
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def files(archive, directory, dest):
    for path in sorted(directory.rglob("*.py")):
        archive.add(path, arcname=str(Path(dest) / path.relative_to(directory)), recursive=False)


with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
    files(archive, ROOT / "src/kolla_host_exporter", "lib/kolla_host_exporter")
    for pkg, dist, version in (("yaml", "PyYAML", "6.0.2"), ("prometheus_client", "prometheus-client", "0.21.1")):
        assert importlib.metadata.version(dist) == version
        files(archive, Path(importlib.import_module(pkg).__file__).parent, "lib/" + pkg)
    for tool in ("megaraid_snapshot", "storage_inventory", "storcli_capture", "storcli_parser"):
        archive.add(ROOT / "tools" / (tool + ".py"), arcname="lib/" + tool + ".py")
    for path in (ROOT / "monitoring/megaraid.rules.yml", ROOT / "examples/storcli/controllers.json",
                 ROOT / "examples/storcli/volumes.json", HERE / "prototype.yml", HERE / "replay.py"):
        archive.add(path, arcname=path.name)
