#!/bin/sh
# See README.md in this folder. HI_ROOT=<folder> works on a copy.
DIR=$(cd "$(dirname "$0")" && pwd) || exit 1
PYTHONDONTWRITEBYTECODE=1 exec "${HI_ROOT:-}/usr/share/klippy-env/bin/python" \
    "$DIR/hi_switch.py" connect_test "$@"
