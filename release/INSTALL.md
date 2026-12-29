# Install

About 20 minutes. You need a PC with SSH (Windows 10 and later have it) and
a Hi that runs stock firmware.

Read [GOING_BACK.md](GOING_BACK.md) first, so you know the way back.

## 1. Turn on root

In the printer's settings menu, turn on root access. The printer shows the
root password. Write it down. You type it each time you connect.

Find the printer's address in its network settings. Below it is `PRINTER`.

Check that SSH works:

    ssh root@PRINTER

It asks for the password, then shows a prompt on the printer. Type `exit`.

## 2. Download the installer

From the release page, download `install_hi.py` and `SHA256SUMS` into one
folder. Check the file. On Windows:

    certutil -hashfile install_hi.py SHA256

On Linux or Mac:

    sha256sum install_hi.py

The number must be the same as in `SHA256SUMS`. If it isn't, don't use the
file.

## 3. The one paste

The printer must be on, idle, with all heaters off, and stock Klipper ready.
In the folder with the file, on Windows:

    type install_hi.py | ssh root@PRINTER "cat > /mnt/UDISK/install_hi.py && /usr/share/klippy-env/bin/python /mnt/UDISK/install_hi.py"

On Linux or Mac, use `cat` instead of `type`.

It checks the board firmware, installs, takes over stock's input shaper,
nozzle PID and bed power, restarts the boards and starts klipper-hi. Then the
touchscreen changes to HelixScreen. If the connection drops, it keeps running.

When it worked, it says `New Klipper is ready.` and `HelixScreen is on the
touchscreen.`, and ends with a line about `HI_SETUP`.

HelixScreen replaces Creality's own screen, which gets no live data from
klipper-hi and shows old values. To leave Creality's screen on, add
` --no-screen` at the end of the command, before the last `"`. If HelixScreen
is on the printer already, it stays as it is.

It changes nothing and stops when:

- a print runs or a heater is on. Wait, then run it again.
- the board firmware is not the tested one. It prints the versions it found.
  Please report them in an issue. To install anyway, at your own risk, add
  ` --untested-boards` at the end of the command, before the last `"`.

- a board version is not found. Type `RESTART` in Fluidd's console, wait
  until stock is ready, and run it again.
- it is installed already. See [GOING_BACK.md](GOING_BACK.md) to remove it
  first.

## 4. HI_SETUP, once

Take everything off the plate. Open Fluidd (the printer's address in a
browser) and type in its console:

    HI_SETUP

It heats the bed, cleans the nozzle, waits 5 minutes for the bed to warm
through, finds the height of the bed and saves it. It takes about 10 minutes.
Klipper restarts at the end. Fluidd then shows klipper-hi as ready.

Do this again after you change the nozzle or put on a plate of another
thickness.

## 5. First print

Slice a small part and set the slicer's start and end code as in
[USING.md](USING.md). Start it from Fluidd. Watch the first layer.

Before each print the bed soaks for 5 minutes, then the printer homes, cleans
the nozzle and probes the bed. A cold start takes about 12 minutes.

If the first layer is too high or too low, see "First-layer height" in
[USING.md](USING.md).
