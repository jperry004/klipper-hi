#!/bin/sh
# Make the emulated Hi computer for fake_hi/hi_computer/check.py:
# an ARM (armhf) Ubuntu 19.04 root with glibc 2.29 and Python 3.9.12 built
# from source, run through qemu-user. (Hi file: Allwinner T113, Python
# 3.9.12, glibc 2.29.) It says nothing about speed.
#
#   sudo fake_hi/hi_computer/make_rootfs.sh /srv/hi-root
#
# Needs: debootstrap, qemu-user-static, git, network. Takes a while: the
# Python build runs under emulation (about 20-40 minutes on 4 cores).
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
set -eu
ROOT=${1:?usage: make_rootfs.sh ROOT_DIR}
MIRROR=http://old-releases.ubuntu.com/ubuntu
PY_TAG=v3.9.12

# qemu for ARM binaries, if the kernel doesn't have it registered yet
if [ ! -e /proc/sys/fs/binfmt_misc/qemu-arm ]; then
    [ -e /proc/sys/fs/binfmt_misc/register ] || \
        mount binfmt_misc -t binfmt_misc /proc/sys/fs/binfmt_misc
    cat /usr/lib/binfmt.d/qemu-arm.conf > /proc/sys/fs/binfmt_misc/register
fi

if [ ! -x "$ROOT/bin/sh" ]; then
    # Ubuntu 19.04 "disco" ships glibc 2.29, like the Hi
    debootstrap --arch=armhf --variant=minbase \
        --include=gcc,g++,make,libc6-dev,libffi-dev,libssl-dev,zlib1g-dev,ca-certificates \
        disco "$ROOT" "$MIRROR" /usr/share/debootstrap/scripts/gutsy
fi

if [ ! -x "$ROOT/opt/python3.9/bin/python3.9" ]; then
    [ -d "$ROOT/opt/cpython-src" ] || git clone --depth 1 --branch "$PY_TAG" \
        https://github.com/python/cpython "$ROOT/opt/cpython-src"
    chroot "$ROOT" /bin/sh -c 'cd /opt/cpython-src &&
        ./configure --prefix=/opt/python3.9 >/opt/py-configure.log 2>&1 &&
        make -j"$(nproc)" >/opt/py-make.log 2>&1 &&
        make install >/opt/py-install.log 2>&1'
fi

# Klipper's Python packages (AGENTS.md), installed through the host's proxy
# settings if it has any
cp /etc/resolv.conf "$ROOT/etc/resolv.conf" 2>/dev/null || true
CA=${SSL_CERT_FILE:-${REQUESTS_CA_BUNDLE:-}}
if [ -n "$CA" ] && [ -f "$CA" ]; then
    cp "$CA" "$ROOT/opt/host-ca.crt"
    PIPCA="--cert /opt/host-ca.crt"
else
    PIPCA=""
fi
chroot "$ROOT" /usr/bin/env -i PATH=/usr/bin:/bin HOME=/root \
    HTTPS_PROXY="${HTTPS_PROXY:-}" HTTP_PROXY="${HTTP_PROXY:-}" \
    /opt/python3.9/bin/python3.9 -m pip install $PIPCA -q \
    cffi greenlet jinja2 pyserial
echo "emulated Hi computer ready in $ROOT"
