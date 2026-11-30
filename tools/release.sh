#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$project_dir"
mkdir -p dist
# Includes only committed deliverables; no credentials, venv, cache or images.
if [[ -n "$(git status --porcelain --untracked-files=normal)" ]]; then
    echo 'Commit reviewed changes before creating a release' >&2
    exit 1
fi
kit=dist/kolla-host-exporter-kit-0.6.0.tar.gz
git archive --format=tar --prefix=kolla-host-exporter-0.6.0/ HEAD -- . \
    ':(exclude)packages' ':(exclude)validation' | gzip -n > "$kit"
"${PYTHON:-python3}" - "$kit" <<'PY'
import hashlib
import sys
from pathlib import Path
p = Path(sys.argv[1])
Path(str(p) + '.sha256').write_text(hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + p.name + '\n')
PY
