#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$project_dir"
export ANSIBLE_COLLECTIONS_PATH="$project_dir/.cache/collections"
export ANSIBLE_LOCAL_TEMP="$project_dir/.cache/ansible-tmp"
.venv/bin/python -m pytest -q
.venv/bin/python -m build --no-isolation
if [[ -d .git ]]; then git diff --check; fi
