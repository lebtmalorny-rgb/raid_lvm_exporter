#!/bin/sh
set -euxx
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

for drive in a b c; do
  echo "DEVICE $drive"
  cat "/sys/block/sd$drive/size"
  od -A n -tx1 "/sys/block/sd$drive/device/vpd_pg80"
done
/usr/bin/python3.11 -c 'import os; os.setgid(65534); os.setuid(65534); print("mountinfo bytes readable", len(open("/proc/1/mountinfo").read()))'
poweroff -f
