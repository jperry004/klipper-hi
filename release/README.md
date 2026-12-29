# creality-hi-klipper

Mainline Klipper for the Creality Hi 3D printer. On the printer it is called
**klipper-hi**.

> **Beta. Use at your own risk.** A mistake can drive the nozzle into the bed
> or lock up the printer until you turn it off and on. No support is promised.
>
> **The CFS (the multi-colour box) works on a simulated printer, not yet on
> a real one.** Without a box it prints in one colour, from the spool holder.

Not affiliated with Creality or the Klipper project.

## What it is

It puts Klipper v0.14.0 on the Hi next to Creality's own Klipper. Creality's
files are never edited. You can switch back to stock at any time
([GOING_BACK.md](GOING_BACK.md)).

The touchscreen gets [HelixScreen](https://github.com/prestonbrown/helixscreen),
in a version with pages that fit the Hi. Creality's own screen gets no live data
from klipper-hi.

It is for people who know Klipper, can use SSH, and want mainline Klipper on
their Hi. If you want things to just work, stay on stock.

## What works

Tested on two real Hi's, most of it on one:

- Homing, levelling, finding the bed with the nozzle sensor
- Bed mesh, bed soak and nozzle cleaning before each print
- Printing parts from normal sliced files
- Pause, resume and cancel
- Moving at full speed without printing, 300 mm/s at 12,000 mm/s² on both axes
- Loading and unloading filament
- Filament runout: it pauses by itself, and goes on after new filament is loaded
- The one-paste install and `HI_SETUP`
- Measuring input shaping, with the Hi's own two sensors
- Fluidd's Restart and Firmware Restart buttons
- A fault of an X or Y motor pauses the print
- The buzzer
- Starting by itself after a power-on
- HelixScreen on the touchscreen: temperatures, homing, load and unload
- Switching between stock and klipper-hi, with a board restart both ways

It takes over what stock measured for your printer: input shaper, nozzle PID
and bed power.

## What is missing or untested

- **CFS:** one box. Picking a slot, refill when a spool runs empty, and
  multi-colour files work on a simulated printer only, not yet on a real one
  ([USING.md](USING.md)). Not there: more than one box, the box's own
  firmware update, drying, writing tags.
- **Creality's own screen and app:** not supported. The screen shows old values,
  and both send stock commands that klipper-hi doesn't have.
- **Timelapse, and going on after a power cut:** not supported.
- **Untested on a real printer:** many jobs in a row, printing faster than
  250 mm/s, refusing to start or resume without filament, heating above 250 C
  when loading in a pause, and the touchscreen part of the one-paste install
  since its last fix.
- **HelixScreen:** its buttons during a print were only tried on a simulated
  printer.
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

- [HelixScreen](https://github.com/prestonbrown/helixscreen), copyright 356C LLC,
  GPL-3.0. The installer has the Hi version; its source is
  [here](https://github.com/jperry004/helixscreen-hi).

Each file keeps its own copyright notice.

## Licence

GPL-3.0, see [LICENSE](LICENSE). Creality's closed files are not included and
will not be.
