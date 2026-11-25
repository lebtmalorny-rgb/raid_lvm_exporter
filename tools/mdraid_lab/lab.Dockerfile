ARG LAB_BASE=python:3.11-bookworm
FROM ${LAB_BASE}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y \
    qemu-system-arm linux-image-arm64 initramfs-tools busybox kmod e2fsprogs mdadm python3.11 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/mdlab/requirements.txt
RUN python -m pip install --no-cache-dir --target /opt/mdlab/deps -r /opt/mdlab/requirements.txt
COPY hook.sh /etc/initramfs-tools/hooks/mdlab
RUN chmod +x /etc/initramfs-tools/hooks/mdlab && mkdir -p /opt/mdlab/boot \
    && k=$(ls -1 /lib/modules | sort -V | tail -1) \
    && mkinitramfs -o /opt/mdlab/boot/initrd "$k" && cp "/boot/vmlinuz-$k" /opt/mdlab/boot/kernel
