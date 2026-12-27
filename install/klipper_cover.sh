#!/bin/sh /etc/rc.common
# Covers stock's /etc/init.d/klipper while the new Klipper runs, so a
# "klipper restart" from Creality's screen, web or update programs, Fluidd
# or the owner's tool restarts the new Klipper instead of starting stock next
# to it. klipper_hi mounts this file over stock's at its start (a bind mount:
# nothing on disk changes, and it is gone after a power-off). hi_switch.py
# takes it away before it uses stock's script.
# Installed as /mnt/UDISK/klipper-hi/tools/klipper_cover.sh.
START=55

# HI_ROOT is only set in tests, on a copy of the Hi's files
hi_init() {
    if [ -n "${HI_ROOT:-}" ]; then
        sh "$HI_ROOT/etc/rc.common" "$HI_ROOT/etc/init.d/klipper_hi" "$1"
    else
        /etc/init.d/klipper_hi "$1"
    fi
}
start() { hi_init start; }
stop() { hi_init stop; }
restart() { hi_init restart; }
reload() { restart; }
boot() { start; }
# Would add or remove stock's boot link: what boots is switch.sh's job
enable() { echo "klipper-hi runs: use switch.sh to change what boots"; }
disable() { enable; }
