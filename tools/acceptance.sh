#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
if [[ ${1:-} == storage-inventory ]]; then
    shift
    exec "${PYTHON:-python3}" -B "$project_dir/tools/storage_inventory.py" "$@"
fi
if [[ ${1:-} == storcli-report ]]; then
    shift
    exec "${PYTHON:-python3}" -B "$project_dir/tools/storcli_report.py" "$@"
fi
if [[ ${1:-} == disk ]]; then
    shift
    exec "${PYTHON:-python3}" "$project_dir/tools/disk_acceptance.py" "$@"
fi
exec "${PYTHON:-$project_dir/.venv/bin/python}" "$project_dir/tools/acceptance.py" "$@"
