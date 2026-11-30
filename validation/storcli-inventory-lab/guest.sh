#!/bin/sh
set -eu
[ "$$" = 1 ] && [ "$0" = /mdlab-init ] || exit 125
export PATH=/sbin:/usr/sbin:/bin:/usr/bin PYTHON=/usr/bin/python3.11 PYTHONDONTWRITEBYTECODE=1
mkdir -p /proc /sys /dev
mount -t proc proc /proc
grep -qw storage_scratch=1 /proc/cmdline || exit 125
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev
mkdir -p /run /srv/data /tmp
mount -t tmpfs tmpfs /run
chmod 1777 /tmp
trap 'poweroff -f' EXIT
uname -r
modprobe sd_mod
modprobe ext4
if grep -qw storage_mode=md /proc/cmdline; then
    modprobe virtio_mmio
    modprobe virtio_scsi
    modprobe raid1
    for i in $(seq 1 12); do test -b /dev/sdc && break; sleep 1; done
    for drive in a b c; do
        test "$(tail -c +5 "/sys/block/sd$drive/device/vpd_pg80" | tr -d '[:space:]\000')" = "MDLAB-$drive"
        test "$(cat "/sys/block/sd$drive/size")" = 131072
    done
else
    modprobe megaraid_sas
    for i in $(seq 1 40); do test -b /dev/sda && break; sleep 1; done
    echo "PCI diagnostic"
    for d in /sys/bus/pci/devices/*; do echo "$d $(cat "$d/class") $(cat "$d/vendor") $(cat "$d/device") $(readlink "$d/driver" || true)"; done
    dmesg | grep -Ei 'megaraid|scsi [0-9]|Attached SCSI' | tail -80
    test -b /dev/sda
    test ! -b /dev/sdb
    test "$(cat /sys/block/sda/size)" = 131072
    echo "Linux SCSI identity: $(cat /sys/block/sda/device/wwid || true)"
    echo "Visible disk $(readlink -f /sys/block/sda)"
    test "$(readlink -f /sys/block/sda | grep -c '0000:00:03.0/')" = 1
fi
if grep -qw storage_run=preflight /proc/cmdline; then
    echo STORAGE_VM_PREFLIGHT_OK
    exit 0
fi
observe() {
    stage=$1
    rc=0
    /usr/bin/python3.11 -c 'import os; os.setgroups([]); os.setgid(65534); os.setuid(65534); print("Inventory credentials", os.geteuid(), os.getegid(), os.getgroups(), next(line.strip() for line in open("/proc/self/status") if line.startswith("CapEff:")), file=__import__("sys").stderr, flush=True); os.execv("/opt/kit/tools/acceptance.sh", ["acceptance.sh", "storage-inventory", "--consumer", "lab=/srv/data/volumes"])' > /run/inventory.json || rc=$?
    /usr/bin/python3.11 /opt/check.py "$stage" "$rc" /run/inventory.json
}
if grep -qw storage_mode=md /proc/cmdline; then
    /opt/mdlab/mke2fs -t ext4 -q /dev/sdc
    mount /dev/sdc /srv/data
    mkdir /srv/data/volumes
    observe standalone
    umount /srv/data
    mdadm --create /dev/md0 --run --metadata=1.2 --level=1 --raid-devices=2 --bitmap=none /dev/sda /dev/sdb
    mdadm --wait /dev/md0 || test "$(cat /sys/block/md0/md/sync_action)" = idle
    /opt/mdlab/mke2fs -t ext4 -q /dev/md0
    mount /dev/md0 /srv/data
    mkdir /srv/data/volumes
    observe healthy
    mdadm /dev/md0 --fail /dev/sdb
    mdadm /dev/md0 --remove /dev/sdb
    observe degraded
else
    /opt/mdlab/mke2fs -t ext4 -q /dev/sda
    mount /dev/sda /srv/data
    mkdir /srv/data/volumes
    observe megasas
    /usr/bin/python3.11 /opt/verify_vendor.py
fi
echo STORAGE_VM_ACCEPTANCE_OK
