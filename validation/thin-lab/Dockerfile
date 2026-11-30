FROM python:3.11-bookworm
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y qemu-system-arm linux-image-arm64 initramfs-tools busybox kmod dmsetup lvm2 thin-provisioning-tools && rm -rf /var/lib/apt/lists/*
COPY hook /etc/initramfs-tools/hooks/thinlab
COPY init /opt/thinlab-init
COPY reader.py /opt/thinlab-reader.py
RUN chmod +x /etc/initramfs-tools/hooks/thinlab /opt/thinlab-init && mkdir /lab && k=$(ls -1 /lib/modules | sort -V | tail -1) && mkinitramfs -o /lab/initrd "$k" && cp "/boot/vmlinuz-$k" /lab/kernel
