#!/bin/sh
set -eu
[ "$0" = /scenario/boot.sh ] && grep -q ' /lab tmpfs ' /proc/mounts || exit 125
cd /lab
mkdir -p overlay/opt/kit/tools overlay/opt/kit/src/kolla_host_exporter/collectors overlay/usr/bin
cp /source/package/*.py overlay/opt/kit/src/kolla_host_exporter/
cp /source/package/collectors/*.py overlay/opt/kit/src/kolla_host_exporter/collectors/
cp /source/tools/storcli*.py /source/tools/megaraid_snapshot.py overlay/opt/kit/tools/
cp /scenario/guest.sh overlay/mdlab-init
if test -e /scenario/vendor.sh; then cp /scenario/vendor.sh /scenario/controllers.json /scenario/volumes.json /scenario/verify_vendor.py overlay/opt/; fi
cp /scenario/check.py overlay/opt/check.py
cp /source/tools/acceptance.sh overlay/opt/kit/tools/
if [ -f /source/tools/storage_inventory.py ]; then cp /source/tools/storage_inventory.py overlay/opt/kit/tools/; fi
# The supplied kit wrapper uses Bash; special initramfs has just BusyBox.
cp -L /bin/bash overlay/usr/bin/bash
for lib in $(ldd /bin/bash | awk '$3 ~ /^\// {print $3}'); do
    real=$(readlink -f "$lib")
    [ "$(basename "$lib")" = libtinfo.so.6 ] || continue
    mkdir -p "overlay$(dirname "$real")"
    cp -L "$lib" "overlay$(dirname "$real")/$(basename "$lib")"
done
chmod 755 overlay/mdlab-init
(cd overlay/opt/kit && sha256sum tools/acceptance.sh tools/storage_inventory.py src/kolla_host_exporter/collectors/disk.py src/kolla_host_exporter/collectors/mdraid.py)
(cd overlay && find . -print0 | cpio --null --create --format=newc --quiet | gzip -1) > extra.cpio.gz
cat /opt/mdlab/boot/initrd extra.cpio.gz > initrd
case "$1" in
  md)
    for disk in a b c; do truncate -s 64M "disk-$disk"; done
    set -- "$1" -device virtio-scsi-device,id=scsi \
       -drive if=none,id=a,file=disk-a,format=raw -device scsi-hd,drive=a,bus=scsi.0,scsi-id=0,rotation_rate=1,serial=MDLAB-a \
       -drive if=none,id=b,file=disk-b,format=raw -device scsi-hd,drive=b,bus=scsi.0,scsi-id=1,rotation_rate=1,serial=MDLAB-b \
       -drive if=none,id=c,file=disk-c,format=raw -device scsi-hd,drive=c,bus=scsi.0,scsi-id=2,rotation_rate=1,serial=MDLAB-c
    ;;
  megasas)
    truncate -s 64M volume
    set -- "$1" -device megasas-gen2,id=raid,addr=3,romfile=,use_jbod=off \
       -drive if=none,id=vd0,file=volume,format=raw -device scsi-hd,drive=vd0,bus=raid.0,scsi-id=0,serial=VIRT-VD0,wwn=0x5000000000000001
    ;;
  *) exit 125 ;;
esac
mode=$1
shift
qemu-system-aarch64 --version | head -1
exec timeout 180 qemu-system-aarch64 -machine virt,highmem=off,accel=tcg -cpu cortex-a72 -smp 2 -m 640 \
  -nodefaults -no-reboot -nographic -serial stdio -monitor none -nic none \
  -kernel /opt/mdlab/boot/kernel -initrd initrd \
  -append "console=ttyAMA0 loglevel=4 rdinit=/mdlab-init storage_scratch=1 storage_mode=$mode storage_run=${LAB_RUN:?} panic=1" "$@"
