# Changelog

## 0.1.0-beta.1

First public beta.

- Klipper v0.14.0 for the Creality Hi, next to stock, with a switch both ways
- Install in one paste, `HI_SETUP` for the bed height
- Takes over stock's input shaper, nozzle PID and bed power
- Nozzle sensor probing, bed mesh, bed soak, nozzle cleaning, first-layer
  height check
- X/Y motor settings written after each power-on, as stock does
- A motor fault or an extruder driver reset pauses the print
- Pause, resume, cancel, load, unload, buzzer
- A print doesn't start or resume without filament in the head
- Load and unload at 250 C, or in a pause at the print's own temperature if
  that is higher
- Load and unload don't go up to the top to home first
- Measuring input shaping with the Hi's own sensors
- Fluidd's Restart and Firmware Restart buttons both work
- Options in `options.cfg`: cancel that first pauses, ramming (both off)
- The installer stops on board firmware it was not tested with
- HelixScreen on the touchscreen, with pages that fit the Hi
- CFS (one box): on a simulated printer only, not yet on a real one
- Not supported: Creality's screen and app, timelapse, going on after a
  power cut
