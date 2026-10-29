#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$project_dir"
python_executable=${PYTHON:-python3}
if [[ ! -x .venv/bin/python ]]; then
    "$python_executable" -m venv .venv
fi
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    .venv/bin/python -m ensurepip
fi
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python tools/bootstrap-references.py
.venv/bin/python -m pip install -e . -e vendor-references/kolla -e vendor-references/kolla-ansible
mkdir -p .cache/collections .cache/ansible-tmp
export ANSIBLE_LOCAL_TEMP="$project_dir/.cache/ansible-tmp"
.venv/bin/ansible-galaxy collection install -r artifacts/collections.yml -p .cache/collections
.venv/bin/ansible-galaxy collection install ./vendor-references/ansible-collection-kolla -p .cache/collections
