#!/bin/sh
set -eux
# This file is PID 1 only in the purpose-built VM created by boot.sh.
[ "$$" = 1 ] && [ "$0" = /mdlab-init ] || exit 125
export PATH=/sbin:/usr/sbin:/bin:/usr/bin
export PYTHONPATH=/opt/mdlab:/opt/mdlab/deps PYTHONDONTWRITEBYTECODE=1
p=/opt/mdlab/probe.py
mkdir -p /proc /sys /dev
mount -t proc proc /proc
grep -qw mdlab_scratch=1 /proc/cmdline || exit 125
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev
mkdir -p /run /dev/shm /srv/md-lab /tmp
mount -t tmpfs tmpfs /run
mount -t tmpfs tmpfs /dev/shm
chmod 1777 /dev/shm /tmp
modprobe virtio_mmio
modprobe virtio_scsi
modprobe sd_mod
modprobe ext4
modprobe raid1
ip link set lo up
for i in $(seq 1 10); do test -b /dev/sdc && break; sleep 1; done
# SCSI INQUIRY VPD page 0x80 begins with a four-byte header.
for drive in a b c; do
    test -b "/dev/sd$drive" || exit 125
    tail -c +5 "/sys/block/sd$drive/device/vpd_pg80" | tr -d '[:space:]\000' >> /run/mdlab-serials
    echo >> /run/mdlab-serials
    test "$(cat "/sys/block/sd$drive/size")" = 131072 || exit 125
done
test "$(sort /run/mdlab-serials)" = "$(printf 'MDLAB-a\nMDLAB-b\nMDLAB-c\n')" || exit 125
trap 'poweroff -f' EXIT
uname -r
mdadm --version
/opt/mdlab/mke2fs -t ext4 -q /dev/sdc
mount /dev/sdc /srv/md-lab
mkdir /srv/md-lab/volume
/usr/bin/python3.11 "$p" serve standalone &
server=$!
/usr/bin/python3.11 "$p" observe standalone "$server"
kill "$server"
wait "$server"
umount /srv/md-lab
mdadm --create /dev/md0 --run --metadata=1.2 --level=1 --raid-devices=2 --bitmap=none /dev/sda /dev/sdb
mdadm --wait /dev/md0 || test "$(cat /sys/block/md0/md/sync_action)" = idle
/opt/mdlab/mke2fs -t ext4 -q /dev/md0
mount /dev/md0 /srv/md-lab
mkdir /srv/md-lab/volume
echo intact > /srv/md-lab/volume/sentinel
sync
/usr/bin/python3.11 "$p" serve expected &
server=$!
/usr/bin/python3.11 "$p" observe healthy "$server"
mdadm /dev/md0 --fail /dev/sdb
/usr/bin/python3.11 "$p" observe faulty "$server"
mdadm /dev/md0 --remove /dev/sdb
/usr/bin/python3.11 "$p" observe degraded "$server"
# Clearing only the removed, disposable member forces a complete rebuild.
mdadm --zero-superblock /dev/sdb
echo 1000 > /sys/block/md0/md/sync_speed_min
echo 2000 > /sys/block/md0/md/sync_speed_max
mdadm /dev/md0 --add /dev/sdb
/usr/bin/python3.11 "$p" observe recovering "$server"
echo 200000 > /sys/block/md0/md/sync_speed_max
mdadm --wait /dev/md0 || test "$(cat /sys/block/md0/md/sync_action)" = idle
/usr/bin/python3.11 "$p" observe recovered "$server"
test "$(cat /srv/md-lab/volume/sentinel)" = intact
umount /srv/md-lab
mdadm --stop /dev/md0
mount /dev/sdc /srv/md-lab
/usr/bin/python3.11 "$p" observe missing "$server"
kill "$server"
wait "$server"
echo MDRAID_LAB_OK
