# Interfaces

How the parts talk to each other. Fixed, so five agents can work at once. A change needs the joining agent's OK, and every agent must be told.

## Motors: `[hi_motor]` (agent 2)
Object name `hi_motor`. `axis` is `'x'` or `'y'`. Every method raises `printer.command_error` if the motor doesn't answer.

| Method | Command | Does |
|---|---|---|
| `wake()` | `HI_MOTOR_WAKE` | Wakes both motors |
| `arm_stall(axis)` | `HI_MOTOR_STALL AXIS=X ENABLE=1` | Stall pin acts as the home switch |
| `disarm_stall(axis)` | `HI_MOTOR_STALL AXIS=X ENABLE=0` | Back to normal print protection |
| `read_status(axis)` | `HI_MOTOR_STATUS AXIS=X` | Returns `{'ok': bool, 'stall': bool, 'errors': [str], 'warnings': [str]}` |
| `clear_fault(axis)` | `HI_MOTOR_CLEAR AXIS=X` | Clears the fault codes |

- On a fault during a move it sends the event `hi_motor:fault` with `(axis, errors)`, then stops the printer safely.
- The stall pins are ordinary Klipper `endstop_pin`s, set in the config (agent 4).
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

## Config (agent 4)
`config/printer.cfg` is the main file. Macros: `START_PRINT`, `END_PRINT`, `PAUSE`, `RESUME`, `CANCEL_PRINT`. If the Hi's own files or the slicer use other names, keep those and update this page.

## Fake Hi (agent 1)
    python3 fake_hi/run.py --scenario normal --config config/printer.cfg --gcode test.gcode --report out.json
    python3 fake_hi/check_file.py --config config/printer.cfg --gcode big_file.gcode --report out.json

`run.py` is the live fake. `check_file.py` is the fast file check. Both exit 0 on a pass and 1 on a fail.

Report: `{"passed": bool, "position": {"x", "y", "z"}, "temperatures": {"nozzle", "bed"}, "broken_rules": [str], "klipper_errors": [str]}`

Scenarios: `normal`, `motor_no_wake`, `motor_no_answer`, `x_fault`, `endstop_never`, `endstop_already`, `probe_early`, `probe_never`, `probe_uneven`, `board_lost`, `heater_cold`.

A scenario that should fail passes only if Klipper stopped safely: heaters off, no more movement, clear message.

These are always broken rules: an unknown command, a board reset, motor function `07`, or a move outside the limits in `HARDWARE.md`.

## Switch (agent 5)
    install/switch.sh new
    install/switch.sh stock
    install/switch.sh status

Always ends by telling the owner to power cycle. Never edits or deletes a stock file. Takes `HI_ROOT=<folder>`, so it can be tested on a copy.
