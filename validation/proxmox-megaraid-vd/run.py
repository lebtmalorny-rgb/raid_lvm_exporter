"""Replay on the verified lab control VM and keep only a fully validated result."""
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

here = Path(__file__).resolve().parent
target = os.environ["LAB_CONTROL_SSH"]
uuid = str(UUID(os.environ["LAB_CONTROL_UUID"]))
ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5", "--", target]
bundle = subprocess.check_output([sys.executable, str(here / "bundle.py")])
with tarfile.open(fileobj=io.BytesIO(bundle)) as archive:
    assert archive.getmember("replay.py").isfile()
command = "bash -c %s replay %s" % (shlex.quote((here / "guest.sh").read_text()), shlex.quote(uuid))
capture = subprocess.run(ssh + [command], input=bundle, stdout=subprocess.PIPE, check=True)
data = json.loads(capture.stdout)
assert data["events"][-1]["phase"] == "restored"
stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
out = here / ("result-" + stamp + ".json")
with out.open("x") as stream:
    stream.write(json.dumps(data, indent=2) + "\n")
print(out)
