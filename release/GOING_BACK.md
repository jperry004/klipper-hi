# Back to stock

Stock's files are never edited. Only what starts at boot changes. So stock
is always one step away. Creality's screen comes back with it.

Connect with `ssh root@PRINTER` and go to the tools:

    cd /mnt/UDISK/klipper-hi/tools

## With a power cycle (the normal way)

    sh switch.sh stock

It ends by asking you to power cycle. Turn the printer off, wait 10 seconds,
turn it on. Stock starts.

## Without a power cycle

The printer must be idle with the heaters off:

    sh switch.sh stock --board-restart

It restarts the boards and starts stock. When it worked, it ends with
`Stock Klipper is ready.`

The X/Y motors are only reset by a power cycle. Power cycle once when you can.

## Switch to klipper-hi again

    sh switch.sh new

and power cycle, or `sh switch.sh new --board-restart` without one.

## See what runs

    sh switch.sh status

shows what starts at boot and what is running.

    sh switch.sh verify

checks stock's files against the checksums taken at install. When none
changed, it says `All ... stock files are as they were at install.`

## Remove klipper-hi

First switch to stock and power cycle, as above. Then:

    sh /mnt/UDISK/klipper-hi/tools/undo.sh

It ends with `klipper-hi is removed. The printer starts stock Klipper.` Your
klipper-hi settings are kept in `/mnt/UDISK/klipper-hi-saved/`. Power cycle.

## When nothing starts

1. Press **Firmware Restart** in Fluidd and wait a minute.
2. Power cycle. This fixes most things.
3. If Fluidd still shows no ready Klipper, connect with SSH and run
   `sh /mnt/UDISK/klipper-hi/tools/switch.sh stock`, then power cycle.
   Stock starts.
4. klipper-hi's log is `/mnt/UDISK/printer_data/logs/klippy_hi.log`. Logs of
   the switch tools are in `/mnt/UDISK/klipper-hi/logs/`.
