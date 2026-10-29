#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
exec "${PYTHON:-$project_dir/.venv/bin/python}" "$project_dir/tools/acceptance.py" "$@"
