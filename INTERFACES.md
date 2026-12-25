# Interfaces

How the parts talk to each other. Fixed, so five agents can work at once. A change needs the joining agent's OK, and every agent must be told.

## Motors: `[hi_motor]` (agent 2)
Object name `hi_motor`. `axis` is `'x'` or `'y'`. Every method raises `printer.command_error` if the motor doesn't answer.

| Method | Command | Does |
|---|---|---|
| `wake()` | `HI_MOTOR_WAKE` | Wakes both motors |
| `arm_stall(axis)` | `HI_MOTOR_STALL AXIS=X ENABLE=1` | Stall mode 1, which stock uses while homing |
| `disarm_stall(axis)` | `HI_MOTOR_STALL AXIS=X ENABLE=0` | Stall mode 2, normal print protection |
| `read_status(axis)` | `HI_MOTOR_STATUS AXIS=X` | Returns `{'ok': bool, 'stall': bool, 'errors': [str], 'warnings': [str]}` |
| `clear_fault(axis)` | `HI_MOTOR_CLEAR AXIS=X` | Clears the fault codes |

- On a fault during a move it sends the event `hi_motor:fault` with `(axis, errors)`, then stops the printer safely.
- X and Y home with switches, not by stall (see `HARDWARE.md`). As stock does, arm both motors before homing and disarm both after.
- It watches the stall pins for faults: `x_stall_pin` and `y_stall_pin`, default `PA8` and `PA6`. Nothing else may use those pins.
- `get_status()` returns `{'awake': bool, 'x': <status>, 'y': <status>}`.

## Probe: `[hi_probe]` (agent 3)
Registers itself as `probe`, with the same methods as Klipper's own `PrinterProbe` in `klipper/klippy/extras/probe.py`: `get_probe_params`, `get_offsets`, `get_status`, `start_probe_session`. `PROBE`, `PROBE_ACCURACY` and `BED_MESH_CALIBRATE` must work without changes to Klipper.

- A bad reading (early, missing, or too uneven) stops the move and raises `printer.command_error`.
- Takes the shared pins through `hi_io_remap` and always gives them back, also after an error.

## Z-up homing: `[hi_z_align]` (agent 4)
Command `HI_HOME_Z_UP`. Homes both Z motors to the top switches. Afterwards Z is homed at the top position.

## Pin swap: `[hi_io_remap]` (agent 4)
Object name `hi_io_remap`.
- `acquire(owner)`: gives the shared pins to `owner` (a string). Raises `printer.command_error` if someone else has them.
- `release(owner)`: gives them back. Safe to call twice.

## Homing X and Y (agent 4)
- `endstop_pin` is `!PC7` for X and `^PB13` for Y.
- X needs the pin swap: take it through `hi_io_remap` before homing X and always give it back, also after an error.
- A switch that is stuck on must stop the homing. Without a retract, Klipper takes a stuck switch as "home", and the head then drives into the far end. A `homing_retract_dist` above 0 makes Klipper check. If that can't work for X, check in the macro that the switch lets go after moving away.

## Config (agent 4)
`config/printer.cfg` is the main file. Macros: `START_PRINT`, `END_PRINT`, `PAUSE`, `RESUME`, `CANCEL_PRINT`. If the Hi's own files or the slicer use other names, keep those and update this page.

## Fake Hi (agent 1)
    python3 fake_hi/run.py --scenario normal --config config/printer.cfg --gcode test.gcode --report out.json
    python3 fake_hi/check_file.py --config config/printer.cfg --gcode big_file.gcode --report out.json

`run.py` is the live fake. `check_file.py` is the fast file check. Both exit 0 on a pass and 1 on a fail.

Report: `{"passed": bool, "position": {"x", "y", "z"}, "temperatures": {"nozzle", "bed"}, "broken_rules": [str], "klipper_errors": [str]}`

Scenarios: `normal`, `motor_no_wake`, `motor_no_answer`, `x_fault`, `endstop_never`, `endstop_already`, `probe_early`, `probe_never`, `probe_uneven`, `board_lost`, `heater_cold`, `z_switch_dead`.

`endstop_never` and `endstop_already` mean the X and Y home switches and the top Z switches, not the stall pins. `z_switch_dead`: only the second Z motor's top switch (PB14) never triggers.

A scenario that should fail passes only if Klipper stopped safely: heaters off, no more movement, clear message.

These are always broken rules: an unknown command, a board reset, motor function `07`, or a move outside the limits in `HARDWARE.md`.

## Switch (agent 5)
    install/switch.sh new
    install/switch.sh stock
    install/switch.sh status

Always ends by telling the owner to power cycle. Never edits or deletes a stock file. Takes `HI_ROOT=<folder>`, so it can be tested on a copy.
