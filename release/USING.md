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

`T0` to `T3` do nothing: there is one nozzle and no CFS. Timelapse commands
are skipped.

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

- `LOAD_MATERIAL`: push the filament in until it stops, then run it. It heats
  to 220 C and pushes filament through at the chute.
- `QUIT_MATERIAL`: heats and pulls the filament out in one piece. There is no
  filament cutter here.

When you push filament in on a cold nozzle, the gears turn 4 mm so they hold
it. This is always on.

Both refuse during a print. Pause first.

## First-layer height

Once with an empty plate: `HI_SETUP` ([INSTALL.md](INSTALL.md)).

If the first layer is still too high or too low: change the height with
babysteps in Fluidd during a print. Then type `Z_OFFSET_APPLY_PROBE` and
`SAVE_CONFIG`. Klipper restarts after `SAVE_CONFIG`, so do it after the print.

Before each print it compares the bed height with this printer's normal one.
If it is off, it cleans the nozzle and measures again. Dirt on the nozzle tip
is the usual cause.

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

## Never

- `FIRMWARE_RESTART`: it locks up the Hi until a power cycle. Use `RESTART`.
- Flashing the boards. klipper-hi works with the firmware they have.
