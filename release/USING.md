# Using klipper-hi

## Slicer start and end code

Start code:

    START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single]

End code:

    END_PRINT

The plain Creality Hi profiles of OrcaSlicer and Creality Print already use
these. `START_PRINT` homes,
cleans the nozzle and probes the bed by itself when the slicer's code has not
done it. Files already sliced for the stock Hi mostly work too.

Without a CFS box, `T0` to `T3` do nothing. With one, see CFS below.
Timelapse commands are skipped.

Z never goes above the top switches, so parts can be about 290 mm tall at
most. Set that in the slicer.

## Pause and resume

`PAUSE` in Fluidd lifts the head and parks it. `RESUME` heats again, pushes
some filament out at the chute behind the plate, wipes the nozzle and prints
on.

## Cancel

`CANCEL_PRINT` cancels and turns the heaters off. See `cancel_pauses_first`
under Options if you want a first Cancel to only pause.

## Load and unload

- `LOAD_MATERIAL`: push the filament in until the gears grip it, then run it.
  It heats to 250 C and pushes filament through at the chute.
- `QUIT_MATERIAL`: heats and pulls the filament out in one piece. There is no
  filament cutter here.

When you push filament in on a cold nozzle, the gears turn 4 mm so they hold
it. This is always on. `LOAD_MATERIAL` starts with the same 4 mm, before it
heats, for filament that is new in the head. So with a warm nozzle, hold the
filament and run `LOAD_MATERIAL`.

Neither goes up to the top to home. Without a known position the head goes up
10 mm: `QUIT_MATERIAL` unloads right there, `LOAD_MATERIAL` homes X and Y at
that height to get to the chute. Take a tall part off the plate first.

Both refuse during a print. Pause first. In a pause they heat to the print's
own temperature if that is higher than 250 C.

When the filament runs out, the print pauses. Push new filament in, run
`LOAD_MATERIAL`, then `RESUME`. No print starts or resumes without filament in
the head. If the sensor is broken, `SET_FILAMENT_SENSOR SENSOR=filament_sensor
ENABLE=0` turns it off until the next restart.

## CFS (the multi-colour box)

**Works on a simulated printer, not yet on a real one.** One box.

The installer turns it on when stock's log shows a box, and takes your
printer's cutter position from stock's settings. Otherwise take the `#` off
the last line of `printer.cfg`, `[include cfs.cfg]`, and set `cut_x` in
`cfs.cfg`.

- `T0` to `T3` load slot A to D. A slot that is in the head already is left
  as it is, so a file may say it twice. In a print the head cuts the
  filament, the box takes it back, loads the next slot, pushes the old colour
  out at the chute, and the print goes on where it was.
- Flush length: by default 144 mm to another colour and 101 mm to the same
  one, as stock. To use the slicer's own amount, put this line in
  OrcaSlicer's Printer settings, Multimaterial, Change filament G-code. The
  next `T` then flushes that much, in mm:

      SET_GCODE_VARIABLE MACRO=_HI_CFS_NEXT VARIABLE=flush VALUE={flush_length}

- A print may start with an empty head: its first `T` loads. A file that
  starts printing without choosing a slot pauses.
- When a spool runs empty, the print uses up the filament in the tube, then
  goes on from another slot with the same material and colour. With none, it
  pauses. `HI_CFS_REFILL ENABLE=0` turns that off. A slot's material and colour
  come from its tag, or from the touchscreen, or from
  `HI_CFS_SLOT SLOT=A MATERIAL=PETG COLOR=0FF0000`.
- Anything that goes wrong in a change pauses the print, never cancels it.
  The message says where the filament is. `RESUME` tries the same change again.
  A pause pressed during a change waits for the change to finish.
- By hand: `HI_CFS_LOAD SLOT=A`, `HI_CFS_UNLOAD`, `HI_CFS_STATUS`,
  `HI_CFS_CONNECT` (after the box was plugged in). `QUIT_MATERIAL` gives
  filament from the box back to the box. `LOAD_MATERIAL` is for the spool
  holder.
- The touchscreen's CFS page works with it.

## First-layer height

Once with an empty plate: `HI_SETUP` ([INSTALL.md](INSTALL.md)).

If the first layer is still too high or too low: change the height with
babysteps in Fluidd during a print. Then type `Z_OFFSET_APPLY_PROBE` and
`SAVE_CONFIG`. Klipper restarts after `SAVE_CONFIG`, so do it after the print.

Before each print it compares the bed height with this printer's normal one.
If it is off, it cleans the nozzle and measures again. Dirt on the nozzle tip
is the usual cause.

If `G28` stops with "The nozzle touched something", look at the plate. If it
is empty, plastic sticks to the nozzle, often after loading filament. Run
`NOZ_CLEAR`, then `G28` again.

## Options

Your own choices are in `options.cfg`. Fluidd shows it in its config folder,
under `klipper-hi`. Change it there, then type `RESTART`. An update keeps
this file as it is.

| Option | Default | Does |
|---|---|---|
| `cancel_pauses_first` | 0 | 1: the first Cancel in a print only pauses. A second Cancel, 5 seconds later or more, cancels. |
| Ramming (`[include ramming.cfg]`) | off | After a print, the head pushes the parts off the plate. Only for files whose end code calls `REMOVE_PART_DYNAMIC`. It hits the parts on purpose: tall, thin or heavy parts can break or jam it, and parts land on the floor. |

The bed soak is `soak_time` in `[hi_z_guard]` in `printer.cfg`: 300 seconds.
The bed plate still moves while it warms through. A shorter soak can give a
worse first layer.

## Motor errors

If an X or Y motor refuses its settings, klipper-hi stops with a message that
starts with `Motor X` or `Motor Y`. Turn the printer off and on. If it happens
again, open an issue with that message and `klippy_hi.log`.

`HI_MOTOR_SETTINGS` shows the motors' settings. It only reads.

## Input shaping

The values stock measured are taken over at the install. To measure them
again, with an empty plate, type in Fluidd's console, one after the other:

    G28
    SHAPER_CALIBRATE
    SAVE_CONFIG

It shakes X, then Y, about 1.5 minutes each, and takes 5 minutes in all. It
shows what it found for each shaper type and picks one. `SAVE_CONFIG` keeps
that one and restarts Klipper.

On the Hi it can pick `3hump_ei`. That leaves the least ringing but rounds
corners more. `mzv` is a good middle way: after `SAVE_CONFIG`, put `mzv` and
its frequency from the list into the last block of `printer.cfg`, then type
`RESTART`.

## Restart buttons

- **Restart** (`RESTART`): Klipper only, about 10 seconds. For changed settings.
- **Firmware Restart** (`FIRMWARE_RESTART`): the boards too, about a minute. This
  is the way back after an error or an emergency stop. It refuses in a print.

## Never

Flash the boards. klipper-hi works with the firmware they have.
