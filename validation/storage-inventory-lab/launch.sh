#!/bin/bash
set -eu
here=$(cd "$(dirname "$0")" && pwd)
project=$(cd "$here/../.." && pwd)
run=$1
mode=$2
log="$here/$run-$mode.log"
docker run --rm --platform linux/arm64 --network=none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --tmpfs /lab:rw,nosuid,nodev,size=420m \
    --env "LAB_RUN=$run" \
    --mount "type=bind,src=$project/src/kolla_host_exporter,dst=/source/package,readonly" \
    --mount "type=bind,src=$project/tools,dst=/source/tools,readonly" \
    --mount "type=bind,src=$here,dst=/scenario,readonly" \
    kolla-host-exporter-test/mdraid-lab:bookworm sh /scenario/boot.sh "$mode" > "$log" 2>&1
if [[ $run == preflight ]]; then
    tr -d '\r' < "$log" | grep -Fxq STORAGE_VM_PREFLIGHT_OK
else
    tr -d '\r' < "$log" | grep -Fxq STORAGE_VM_ACCEPTANCE_OK
fi
