set -eu
expected_uuid=$1
test "$(cat /sys/class/dmi/id/product_uuid)" = "$expected_uuid"
lab=$(mktemp -d /var/tmp/kolla-vd-replay.XXXXXXXX)
trap 'rm -rf -- "$lab"' EXIT
echo "private_run=$lab" >&2
tar -xzf - -C "$lab"
if [ "$#" -eq 2 ]; then
    gzip -dc "$lab/prometheus.gz" > "$lab/prometheus"
    printf '%s  %s\n' "$2" "$lab/prometheus" | sha256sum -c - >&2
else
    docker cp prometheus_server:/opt/prometheus/prometheus "$lab/prometheus"
fi
chmod 755 "$lab" "$lab/prometheus"
install -d -m 700 -o nobody -g nobody "$lab/work"
cd "$lab/work"
export TMPDIR="$lab/work" PYTHONPATH="$lab/lib" PYTHONDONTWRITEBYTECODE=1
timeout --kill-after=10s 420s unshare --net --pid --fork --kill-child -- sh -ec '
    ip link set lo up
    readlink /proc/self/ns/net >&2
    exec setpriv --reuid=nobody --regid=nobody --clear-groups --no-new-privs \
        /usr/bin/python3 "$1/replay.py"
' sh "$lab"
