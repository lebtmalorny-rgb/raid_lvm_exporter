"""Fetch exact references, refuse revision drift, verify and extract promtool only."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    versions = json.loads((ROOT / "versions.json").read_text())
    references = ROOT / "vendor-references"
    references.mkdir(exist_ok=True)
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    for name, ref in versions["upstream"].items():
        path = references / name
        if not path.exists():
            subprocess.run(["git", "init", str(path)], check=True)
            subprocess.run(["git", "-C", str(path), "fetch", "--depth=1", ref["url"], ref["commit"]], check=True)
            subprocess.run(["git", "-C", str(path), "checkout", "--detach", "FETCH_HEAD"], check=True)
        actual = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        if actual != ref["commit"]:
            raise SystemExit(f"Refusing to change existing revision in {path}")
    arch = {"x86_64": "amd64", "AMD64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine()]
    ref = versions["promtool"][platform.system().lower() + "-" + arch]
    archive = artifacts / ref["url"].rsplit("/", 1)[-1]
    if not archive.exists():
        with urllib.request.urlopen(ref["url"], timeout=60) as response, archive.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != ref["sha256"]:
        raise SystemExit(f"Checksum mismatch: {archive}; remove the failed download and retry")
    with tarfile.open(archive) as tar:
        member = next(x for x in tar.getmembers() if x.name.endswith("/promtool") and x.isfile())
        (artifacts / "promtool").write_bytes(tar.extractfile(member).read())
    (artifacts / "promtool").chmod(0o755)
    # JSON is valid YAML, avoiding another bootstrap parser dependency.
    (artifacts / "collections.yml").write_text(json.dumps({"collections": [
        {"name": name, "version": version} for name, version in versions["ansible_collections"].items()]}, indent=2))


if __name__ == "__main__":
    main()
