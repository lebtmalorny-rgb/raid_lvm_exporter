import json
from pathlib import Path
import stat
import subprocess
import sys
import time

import pytest


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import thin_pool_snapshot as snapshot


def executable(tmp_path, source):
    path = tmp_path / "fixture-dmsetup"
    path.write_text(f"#!{sys.executable}\n" + source)
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("output", [
    "vg-pool-tpool: 0 4096 thin-pool 1 2/64 63/512 - rw discard_passdown queue_if_no_space - 2\n",
    "",
    "No devices found\n",
])
def test_publishes_raw_success_with_fixed_command_and_clean_environment(tmp_path, monkeypatch, output):
    monkeypatch.setenv("DM_DEV_DIR", "foreign-directory")
    dmsetup = executable(tmp_path, """
import os, sys
assert sys.argv[1:] == ['status', '--target', 'thin-pool', '--noflush']
assert os.environ.get('LC_ALL') == 'C'
assert 'DM_DEV_DIR' not in os.environ
""" + f"sys.stdout.write({output!r})\n")
    destination = tmp_path / "status.json"
    before = time.time()
    assert snapshot.run(destination, (tmp_path / "missing", dmsetup)) == 0
    data = json.loads(destination.read_text())
    assert int(before) <= data["observed_at"] <= time.time()
    assert data == {"version": 1, "observed_at": data["observed_at"], "ok": True, "status": output}
    assert stat.S_IMODE(destination.stat().st_mode) == 0o644


@pytest.mark.parametrize(("source", "timeout", "error"), [
    (None, 5, "unavailable"),
    ("print('partial output')\nraise SystemExit(2)", 5, "status 2"),
    ("import os\nos.write(1, bytes([255]))", 5, "decode"),
    ("import os\nwhile True: os.write(1, b'x' * 16384)", 5, "exceeded"),
    ("import time\ntime.sleep(20)", 0.3, "timed out"),
    ("import os, time\nos.close(1)\ntime.sleep(20)", 0.3, "timed out"),
], ids=["missing-executable", "failed-scan", "invalid-text", "output-limit", "timeout", "closed-stdout-timeout"])
def test_failed_scan_atomically_replaces_last_success_and_returns_promptly(tmp_path, capsys, source, timeout, error):
    dmsetup = tmp_path / "missing" if source is None else executable(tmp_path, source)
    destination = tmp_path / "status.json"
    old = '{"version":1,"observed_at":1,"ok":true,"status":"old"}'
    destination.write_text(old)
    started = time.monotonic()
    before = int(time.time())
    with destination.open() as previous:
        assert snapshot.run(destination, (dmsetup,), timeout=timeout) != 0
        assert previous.read() == old
    assert time.monotonic() - started < timeout + 3
    assert error in capsys.readouterr().err
    data = json.loads(destination.read_text())
    assert before <= data["observed_at"] <= time.time()
    assert data == {"version": 1, "observed_at": data["observed_at"], "ok": False, "status": ""}


def test_failed_publish_preserves_old_snapshot_and_cleans_temporary_file(tmp_path, monkeypatch):
    destination = tmp_path / "status.json"
    destination.write_text("old snapshot")
    dmsetup = executable(tmp_path, "print('new status')")

    def refuse_replace(src, dst):
        raise OSError("cannot replace snapshot")

    monkeypatch.setattr(snapshot.os, "replace", refuse_replace)
    assert snapshot.run(destination, (dmsetup,)) != 0
    assert destination.read_text() == "old snapshot"
    assert set(tmp_path.iterdir()) == {destination, dmsetup}


def test_cli_rejects_supplied_paths_before_running_dmsetup(tmp_path):
    destination = tmp_path / "status.json"
    result = subprocess.run([sys.executable, str(TOOLS / "thin_pool_snapshot.py"), str(destination)],
                            capture_output=True)
    assert result.returncode == 2
    assert b"usage" in result.stderr.lower()
    assert not destination.exists()
