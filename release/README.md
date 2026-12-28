# creality-hi-klipper

Mainline Klipper for the Creality Hi 3D printer. On the printer it is called
**klipper-hi**.

> **Beta. Use at your own risk.** A mistake can drive the nozzle into the bed
> or lock up the printer until you turn it off and on. No support is promised.
>
> **The CFS (the multi-colour box) is not supported.** It prints in one
> colour, from the spool holder.

Not affiliated with Creality or the Klipper project.

## What it is

It puts Klipper v0.14.0 on the Hi next to Creality's own Klipper. Creality's
files are never edited. You can switch back to stock at any time
([GOING_BACK.md](GOING_BACK.md)).

It is for people who know Klipper, can use SSH, and want mainline Klipper on
their Hi. If you want things to just work, stay on stock.

## What works

Tested on one real Hi:

- Homing, levelling, finding the bed with the nozzle sensor
- Bed mesh, bed soak and nozzle cleaning before each print
- Printing parts from normal sliced files
- Pause, resume and cancel
- Moving at full speed without printing, 300 mm/s at 12,000 mm/s² on both axes
- Loading filament
- Measuring input shaping, with the Hi's own two sensors
- Fluidd's Restart and Firmware Restart buttons
- A fault of an X or Y motor pauses the print
- The buzzer
- Switching between stock and klipper-hi, with a board restart both ways

It takes over what stock measured for your printer: input shaper, nozzle PID
and bed power.

## What is missing or untested

- **CFS:** not supported.
- **Creality's own screen and app:** don't start prints from them. They send
  stock commands that klipper-hi doesn't have.
- **Timelapse, and going on after a power cut:** not supported.
- **Untested on a real printer:** starting by itself after a power-on, many
  jobs in a row, the one-paste install, unloading, filament runout, printing
  faster than 250 mm/s, the grip when filament is pushed in on a cold nozzle,
  refusing to start or resume without filament, and heating to the print's
  temperature when loading in a pause.
- **HelixScreen** (a touchscreen program, not included): version 1.2 starts and
  connects on a real Hi. Its buttons were only tried on a simulated printer.
- **Other board firmware:** it was tested with one set of board firmware. The
  installer stops on any other ([HARDWARE.md](HARDWARE.md)).

## Read next

- [INSTALL.md](INSTALL.md): install it
- [USING.md](USING.md): slicer, pause, cancel, filament, first layer, options
- [GOING_BACK.md](GOING_BACK.md): back to stock
- [HARDWARE.md](HARDWARE.md): boards, pins and motor details
- [CHANGELOG.md](CHANGELOG.md)

Found a problem? Open an issue. Remove serial numbers and addresses from logs
first.

## Credits

By the klipper-hi contributors. Built on:

- [Klipper](https://github.com/Klipper3d/klipper) v0.14.0, by Kevin O'Connor
  and others (`klipper/`)
- [K2-OpenKlipper](https://github.com/grant0013/K2-OpenKlipper) by Hark Tech
  and Grant Harkness: the X/Y motor protocol and the nozzle probe
  (`hi_motor.py`, `hi_motor_proto.py`, `hi_probe.py`, `hi_probe_mcu.py`), and
  the accelerometers (`hi_lis2dw.py`)
- [Jacob10383's K2 Plus custom firmware](https://github.com/Jacob10383/k2-plus-custom-firmware),
  parts of which are in K2-OpenKlipper's motor code
- [k2-vanilla](https://github.com/night-gnida/k2-vanilla-public)

Each file keeps its own copyright notice.

## Licence

GPL-3.0, see [LICENSE](LICENSE). Creality's closed files are not included and
will not be.
