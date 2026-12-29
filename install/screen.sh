#!/bin/sh
# Keeps HelixScreen on the touchscreen (klipper_hi_screen.init starts this).
# It stops Creality's own screen first. Three crashes within 5 minutes, and
# the touchscreen goes back to Creality's program.
# HI_ROOT is only set in tests, on a copy of the Hi's files.
trap '' HUP
R=${HI_ROOT:-}
D=$R/mnt/UDISK/klipper-hi/screen
LOGS=$R/mnt/UDISK/printer_data/logs
PID=$R/tmp/klipper_hi_screen.pid
REDRAW=$R/tmp/klipper_hi_redraw
MONITOR=$R/tmp/klipper_hi_monitor
SELF=$$
echo $SELF > "$PID"
rm -f "$REDRAW"
up() { cut -d. -f1 "$R/proc/uptime" 2>/dev/null || echo 999; }
say() { echo "$(date) (on for $(up)s) $*" >> "$LOGS/helix_boot.log"; }

# Creality's screen is two programs. Monitor starts display-server again, so
# it goes first. Right after a power-on they ignore a normal stop.
stock_off() {
    M=$(pidof Monitor)
    M=${M%% *}
    [ -n "$M" ] && tr '\0' ' ' < "/proc/$M/cmdline" > "$MONITOR"
    killall Monitor 2>/dev/null
    sleep 1
    killall display-server 2>/dev/null
    sleep 2
    pidof Monitor >/dev/null && killall -9 Monitor
    pidof display-server >/dev/null && killall -9 display-server
}

say "start"
cd "$D" || exit 1
# After a power-on: wait until both run, or display-server alone for 15 s
i=0
while [ "$(up)" -lt 150 ] && [ $i -lt 15 ]; do
    if pidof display-server >/dev/null; then
        pidof Monitor >/dev/null && break
        i=$((i + 1))
    fi
    sleep 1
done
stock_off

# If they come back they draw over HelixScreen: stop them, draw it again
(
    n=0
    while [ $n -lt 5 ]; do
        if [ "$(up)" -lt 600 ]; then sleep 3; else sleep 30; fi
        [ "$(cat "$PID" 2>/dev/null)" = "$SELF" ] &&
            kill -0 $SELF 2>/dev/null || exit 0
        if pidof Monitor >/dev/null || pidof display-server >/dev/null; then
            n=$((n + 1))
            say "Creality's screen came back ($n): stopped it"
            stock_off
            touch "$REDRAW"
            killall helix-screen 2>/dev/null
        fi
    done
    say "Creality's screen came back 5 times: not stopping it any more"
) &

fails=0
since=$(up)
while true; do
    # Rotation 0: use the one in config/settings.json (270)
    HELIX_DATA_DIR=$D HELIX_DISPLAY_BACKEND=fbdev \
        HELIX_TOUCH_DEVICE=/dev/input/event0 \
        ./bin/helix-screen --moonraker ws://127.0.0.1:7125 --skip-splash \
        --skip-wizard --size 240x320 --rotate 0 --log-dest file \
        --log-file "$LOGS/helix.log" >> "$LOGS/helix_boot.log" 2>&1 </dev/null
    code=$?
    if [ -f "$REDRAW" ]; then
        rm -f "$REDRAW"
        continue
    fi
    say "helix-screen ended ($code)"
    now=$(up)
    [ $((now - since)) -gt 300 ] && fails=0 && since=$now
    fails=$((fails + 1))
    if [ $fails -ge 3 ]; then
        say "3 times within 5 minutes: back to Creality's screen"
        rm -f "$PID"
        "$R/usr/share/klippy-env/bin/python" "$D/../tools/screen_on.py" \
            >> "$LOGS/helix_boot.log" 2>&1
        C=$(cat "$MONITOR" 2>/dev/null)
        ${C:-$R/usr/bin/Monitor} >/dev/null 2>&1 </dev/null &
        exit 0
    fi
    sleep 2
done
