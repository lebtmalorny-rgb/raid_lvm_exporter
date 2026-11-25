#!/usr/bin/env bash
# Only the VM sees block devices. Its three SCSI disks are files on a container tmpfs.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
project=$(cd -- "$here/../.." && pwd)
out=${1:-"$project/artifacts"}
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp "$project/requirements.txt" "$here/lab.Dockerfile" "$here/hook.sh" "$tmp/"
tag=kolla-host-exporter-test/mdraid-lab:bookworm
docker build --platform linux/arm64 \
    --build-arg "LAB_BASE=${MDRAID_LAB_BASE:-python:3.11-bookworm}" \
    --file "$tmp/lab.Dockerfile" --tag "$tag" "$tmp"
docker run --rm --platform linux/arm64 --network=none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --tmpfs /lab:rw,nosuid,nodev,size=420m \
    --mount "type=bind,src=$project/src/kolla_host_exporter,dst=/source,readonly" \
    --mount "type=bind,src=$here,dst=/scenario,readonly" \
    "$tag" sh /scenario/boot.sh | tee "$tmp/console"
tr -d '\r' < "$tmp/console" > "$out/mdraid-lab-console.log"
grep -Fxq 'MDRAID_LAB_OK' "$out/mdraid-lab-console.log"
sed -n 's/^MDRAID_OBSERVATION //p' "$out/mdraid-lab-console.log" > "$tmp/results"
test "$(wc -l < "$tmp/results")" -eq 7
cp "$tmp/results" "$out/mdraid-lab-observations.jsonl"
echo "Guest console and seven observations saved under $out"
