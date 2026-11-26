import json
import os
from pathlib import Path
import sys
import time

import pytest


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))


@pytest.fixture
def capture():
    import storcli_capture
    return storcli_capture


def fake_storcli(directory, body):
    path = directory / "storcli fixture"
    path.write_text(f"#!{sys.executable}\n" + body)
    path.chmod(0o700)
    return path


def test_capture_uses_exact_commands_and_discards_vendor_logs(tmp_path, monkeypatch, capture):
    monkeypatch.setenv("STORCLI_FIXTURE_SECRET", "secret")
    calls = tmp_path / "calls"
    tool = fake_storcli(tmp_path, f"""
import json, os, sys
from pathlib import Path
assert os.environ['LC_ALL'] == 'C'
assert 'STORCLI_FIXTURE_SECRET' not in os.environ
assert sys.stdin.read() == ''
with open({str(calls)!r}, 'a') as stream:
    print(json.dumps(sys.argv[1:]), file=stream)
Path('storcli.log').write_text('vendor diagnostic')
print(json.dumps({{'command': sys.argv[1], 'cwd': os.getcwd()}}))
""")
    controller, volumes = capture.read_reports(tool)
    assert [controller["command"], volumes["command"]] == ["/call", "/call/vall"]
    assert [json.loads(line) for line in calls.read_text().splitlines()] == [
        ["/call", "show", "all", "J", "nolog"], ["/call/vall", "show", "all", "J", "nolog"],
    ]
    assert not Path(controller["cwd"]).exists()
    assert not Path(volumes["cwd"]).exists()


@pytest.mark.parametrize("location,reason", [
    ("storcli", "invalid_executable"), ("missing", "not_found"), ("nonexecutable", "permission_denied"),
])
def test_explicit_executable_required(tmp_path, capture, location, reason):
    path = tmp_path / location
    if location == "nonexecutable":
        path.write_text("print('{}')\n")
    with pytest.raises(capture.CaptureError) as error:
        capture.read_reports("storcli" if location == "storcli" else path)
    assert error.value.code == reason


def test_nonzero_second_command_never_returns_first_result(tmp_path, capfd, capture):
    tool = fake_storcli(tmp_path, """
import sys
print('{"private": "vendor identifier"}')
print('private diagnostic', file=sys.stderr)
sys.exit(1 if sys.argv[1] == '/call/vall' else 0)
""")
    with pytest.raises(capture.CaptureError) as error:
        capture.read_reports(tool)
    assert error.value.code == str(error.value) == "command_failed"
    assert capfd.readouterr() == ("", "")


@pytest.mark.parametrize("action", [
    "time.sleep(10)", "os.close(1); time.sleep(10)",
    "child = os.fork()\nif child: os._exit(0)\ntime.sleep(0.9)\nmarker.touch()",
], ids=["pipe-open", "pipe-closed", "descendant-holds-pipe"])
def test_timeout_includes_exit_and_pipe_holders(tmp_path, monkeypatch, capture, action):
    monkeypatch.setattr(capture, "COMMAND_TIMEOUT", 0.3)
    marker = tmp_path / "descendant-finished"
    tool = fake_storcli(tmp_path, "import os, time\nfrom pathlib import Path\n"
                       + f"marker = Path({str(marker)!r})\n" + action)
    started = time.monotonic()
    with pytest.raises(capture.CaptureError) as error:
        capture.read_reports(tool)
    assert error.value.code == "timeout"
    assert time.monotonic() - started < 3
    if "fork" in action:
        time.sleep(1)
        assert not marker.exists()


@pytest.mark.parametrize("source", ["capture", "file"])
def test_exact_size_limit_accepts_complete_json_and_denies_one_extra_byte(tmp_path, monkeypatch, capture, source):
    monkeypatch.setattr(capture, "MAX_REPORT_BYTES", 128)
    file = tmp_path / "input.json"
    tool = fake_storcli(tmp_path, f"import sys\nfrom pathlib import Path\nsys.stdout.buffer.write(Path({str(file)!r}).read_bytes())\n")
    read = (lambda: capture.read_reports(tool)[0]) if source == "capture" else (lambda: capture.read_report_file(file))
    file.write_bytes(b"{}" + b" " * 126)
    assert read() == {}
    with file.open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(capture.CaptureError) as error:
        read()
    assert error.value.code == "output_limit"


@pytest.mark.parametrize("bad", [
    b'{"a":{"x":1,"\\u0078":2}}', b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}',
    b'{"x":1e999}', b'{"x":' + b'9' * 5000 + b'}', b'{"x":', b'{}{}', b'[]', b'{"x":"\xff"}',
    b'{"x":' + b'[' * 3000 + b'0' + b']' * 3000 + b'}',
])
def test_strict_json_reader_rejects_ambiguous_or_malformed_report(tmp_path, capture, bad):
    file = tmp_path / "input.json"
    file.write_bytes(bad)
    with pytest.raises(capture.CaptureError) as error:
        capture.read_report_file(file)
    assert error.value.code == str(error.value) == "invalid_json"


def test_live_capture_also_rejects_ambiguous_json(tmp_path, capture):
    tool = fake_storcli(tmp_path, """print('{"c":1,"c":2}')""")
    with pytest.raises(capture.CaptureError) as error:
        capture.read_reports(tool)
    assert error.value.code == "invalid_json"


def test_saved_report_refuses_dense_or_deep_structures_below_byte_limit(tmp_path, capture):
    file = tmp_path / "input.json"
    for payload in (b'{"x":[' + b'0,' * 500_000 + b'0]}',
                    b'{"x":' + b'[' * 100 + b'0' + b']' * 100 + b'}'):
        file.write_bytes(payload)
        with pytest.raises(capture.CaptureError) as error:
            capture.read_report_file(file)
        assert error.value.code == "invalid_json"


def test_json_complexity_limits_ignore_punctuation_in_strings(tmp_path, capture):
    file = tmp_path / "input.json"
    sample = {'detail': 'a"\\\\' + '[,' * 260_000, 'rows': [[1, 2]]}
    file.write_text(json.dumps(sample))
    assert capture.read_report_file(file) == sample


def test_saved_report_rejects_fifo_without_waiting_for_writer(tmp_path, capture):
    file = tmp_path / "report"
    os.mkfifo(file)
    with pytest.raises(capture.CaptureError) as error:
        capture.read_report_file(file)
    assert error.value.code == "not_regular_file"


def test_saved_report_file_not_found(tmp_path, capture):
    with pytest.raises(capture.CaptureError) as error:
        capture.read_report_file(tmp_path / "missing")
    assert error.value.code == "not_found"
