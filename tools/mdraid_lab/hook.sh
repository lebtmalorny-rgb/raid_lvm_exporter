#!/bin/sh
set -e
case "$1" in prereqs) exit 0 ;; esac
. /usr/share/initramfs-tools/hook-functions
for mod in virtio_mmio virtio_scsi sd_mod raid1 ext4; do
    manual_add_modules "$mod"
done
copy_exec /usr/sbin/mdadm /sbin/mdadm
copy_exec /usr/sbin/mke2fs /opt/mdlab/mke2fs
copy_file config /etc/mke2fs.conf
copy_exec /usr/bin/python3.11 /usr/bin/python3.11
# copy_exec also brings the shared libraries required by native Python modules.
for lib in /usr/lib/*-linux-gnu/libssl.so.3 /usr/lib/*-linux-gnu/libcrypto.so.3; do
    copy_exec "$lib"
done
mkdir -p "$DESTDIR/usr/lib" "$DESTDIR/opt/mdlab"
cp -a /usr/lib/python3.11 "$DESTDIR/usr/lib/"
cp -a /opt/mdlab/deps "$DESTDIR/opt/mdlab/deps"
