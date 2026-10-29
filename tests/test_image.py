from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
KOLLA = Path(sys.executable).parent / "kolla-build"


def test_kolla_discovers_custom_image_and_parents():
    assert (ROOT / "kolla/docker/prometheus-host-exporter/Dockerfile.j2").is_file(), "image template missing"
    proc = subprocess.run([str(KOLLA), "--docker-dir", str(ROOT / "kolla/docker"),
                           "--list-images", "^prometheus-host-exporter$"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "prometheus-host-exporter" in proc.stdout + proc.stderr


def test_reader_is_native_kolla_child_with_root_uid(tmp_path):
    p = subprocess.run([str(KOLLA), '--docker-dir', str(ROOT / 'kolla/docker'), '--template-only',
                        '--base', 'ubuntu', '--work-dir', str(tmp_path), '--tag', 'network-test',
                        '^prometheus-host-network-reader$'], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    files = list(tmp_path.rglob('prometheus-host-network-reader/Dockerfile'))
    assert len(files) == 1
    rendered = files[0].read_text()
    assert 'FROM kolla/prometheus-host-exporter:network-test' in rendered
    assert 'USER root' in rendered


@pytest.mark.parametrize("distro", ["ubuntu", "debian", "rocky"])
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_native_kolla_renders_build_context(tmp_path, distro, arch):
    assert (ROOT / "kolla/docker/prometheus-host-exporter/Dockerfile.j2").is_file(), "image template missing"
    proc = subprocess.run([str(KOLLA), "--docker-dir", str(ROOT / "kolla/docker"),
        "--template-only", "--base", distro, "--base-arch", arch,
        "--work-dir", str(tmp_path), "--tag", "test", "^prometheus-host-exporter$"],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    files = list(tmp_path.rglob("prometheus-host-exporter/Dockerfile"))
    assert len(files) == 1
    rendered = files[0].read_text()
    assert "FROM kolla/prometheus-base:test" in rendered
    assert "USER prometheus" in rendered
    assert "python3 -m venv /opt/host-exporter" in rendered
    assert "ENTRYPOINT" not in rendered
    assert "rpm" in rendered if distro == "rocky" else "python3-venv" in rendered
