#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
python_executable=${PYTHON:-python3}
kolla_build=${KOLLA_BUILD:-kolla-build}
mkdir -p "$project_dir/artifacts" "$project_dir/dist"
"$python_executable" -m build --sdist --no-isolation --outdir "$project_dir/dist" "$project_dir"
build_config=$(mktemp "$project_dir/artifacts/kolla-build.XXXXXX.conf")
trap 'rm -f -- "$build_config"' EXIT
cat > "$build_config" <<EOF
[prometheus-host-exporter]
type = local
location = $project_dir/dist/kolla_host_exporter-0.5.0.tar.gz
EOF
"$kolla_build" --config-file "$build_config" --docker-dir "$project_dir/kolla/docker" "$@" '^prometheus-host-(exporter|network-reader)$'
