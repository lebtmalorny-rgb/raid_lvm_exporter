#!/bin/sh
set -eu
[ "$0" = /scenario/boot.sh ] && grep -q ' /lab tmpfs ' /proc/mounts || exit 125
cd /lab
mkdir -p overlay/opt/mdlab/kolla_host_exporter/collectors
cp /source/*.py overlay/opt/mdlab/kolla_host_exporter/
cp /source/collectors/*.py overlay/opt/mdlab/kolla_host_exporter/collectors/
cp /scenario/guest.sh overlay/mdlab-init
cp /scenario/probe.py overlay/opt/mdlab/probe.py
chmod 755 overlay/mdlab-init
(cd overlay && find . -print0 | cpio --null --create --format=newc --quiet | gzip -1) > extra.cpio.gz
cat /opt/mdlab/boot/initrd extra.cpio.gz > initrd
for disk in a b c; do truncate -s 64M "disk-$disk"; done
exec timeout 240 qemu-system-aarch64 -machine virt,accel=tcg -cpu cortex-a72 -smp 2 -m 640 \
    -nodefaults -no-reboot -nographic -serial stdio -monitor none -nic none \
    -kernel /opt/mdlab/boot/kernel -initrd initrd \
    -append 'console=ttyAMA0 loglevel=3 rdinit=/mdlab-init mdlab_scratch=1 panic=1' \
    -device virtio-scsi-device,id=scsi \
    -drive if=none,id=a,file=disk-a,format=raw -device scsi-hd,drive=a,bus=scsi.0,scsi-id=0,rotation_rate=1,serial=MDLAB-a \
    -drive if=none,id=b,file=disk-b,format=raw -device scsi-hd,drive=b,bus=scsi.0,scsi-id=1,rotation_rate=1,serial=MDLAB-b \
    -drive if=none,id=c,file=disk-c,format=raw -device scsi-hd,drive=c,bus=scsi.0,scsi-id=2,rotation_rate=1,serial=MDLAB-c
