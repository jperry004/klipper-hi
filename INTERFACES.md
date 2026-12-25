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

## Z homing: `[hi_z_align]` (agent 4)
- `HI_HOME_Z_UP`: homes Z up with Creality's board-side `config_z_align_up` / `query_z_align_up` (`z_align_status` flag 1 = both top switches found; any other flag is a failure). No board call moves more than `safe_rising_dist` (15 mm, Hi file). The approach runs in `approach_step` (1 mm) board calls, checking the switches between calls, for at most the approach budget: from the remembered Z (`hi_z_last.dat` next to `printer.cfg`, saved by `HI_Z_REMEMBER` at print end/cancel/pause, after a successful home and at shutdown) when there is one, else the full travel from `stepper_z` `position_min`. Once a switch triggers, one last call of `level_dist` (0.5 mm) levels the other side, so a dead switch overruns by at most that much. Afterwards Z is `top_position`, backed off 3 mm, and both switches must read released or homing fails as stuck.
- `HI_Z_REMEMBER`: saves the current Z height for the next startup's approach budget. A no-op when Z is not homed.
- `HI_PROBE_Z_ZERO`: touches the bed at the current X/Y and makes that Z 0. Start 3 mm above the bed.
- `HI_Z_TOP_CALIBRATE`: with the nozzle touching the bed, works out `top_position`. Each printer needs this once. If it is more than about 0.6 mm wrong, probing stops with an error.
- `G28` does all of this through `[homing_override]`. Klipper's own probe homing is not used.

## Shared probe pins: `[hi_io_remap]` (agent 4)
Object name `hi_io_remap`. Only the probe uses these pins now, so this is just a lock.
- `acquire(owner)`: raises `printer.command_error` if someone else has them.
- `release(owner)`: gives them back. Safe to call twice.

## Homing X and Y (agent 4)
- X reads its switch directly: `^!nozzle_mcu:PB0`. Creality's copy on `PC7` is not used, so X and the probe don't share a pin. Y is `^PB13`.
- `homing_retract_dist` is above 0 on both, so a switch that is stuck on stops the homing.

## Config (agent 4)
`config/printer.cfg` is the main file. Macros: `START_PRINT`, `END_PRINT`, `PAUSE`, `RESUME`, `CANCEL_PRINT`. The slicer also calls `NOZ_CLEAR`, `PRINT_PREPARED` and `T0`. Files already sliced for the Hi use these names, so keep them.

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
