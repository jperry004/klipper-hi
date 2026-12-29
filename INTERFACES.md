# Interfaces

How the parts talk to each other. Fixed, so five agents can work at once. A change needs the joining agent's OK, and every agent must be told.

## Motors: `[hi_motor]` (agent 2)
Object name `hi_motor`. `axis` is `'x'` or `'y'`. Every method raises `printer.command_error` if the motor doesn't answer.

| Method | Command | Does |
|---|---|---|
| `wake()` | `HI_MOTOR_WAKE` | Wakes both motors, and gives them stock's settings where they differ (after a power-on: 19 writes, to working memory only) |
| `settings(axis)` | `HI_MOTOR_SETTINGS` | Wanted and actual settings of both motors. Reads only |
| `arm_stall(axis)` | `HI_MOTOR_STALL AXIS=X ENABLE=1` | Stall mode 1, which stock uses while homing |
| `disarm_stall(axis)` | `HI_MOTOR_STALL AXIS=X ENABLE=0` | Stall mode 2, normal print protection |
| `read_status(axis)` | `HI_MOTOR_STATUS AXIS=X` | Returns `{'ok': bool, 'stall': bool, 'errors': [str], 'warnings': [str]}` |
| `clear_fault(axis)` | `HI_MOTOR_CLEAR AXIS=X` | Clears the fault codes |
| | `HI_MOTOR_FAULT_PAUSE ENABLE=1` | A fault pauses the print instead of stopping the printer. `START_PRINT` turns it on at its end; pause, cancel and the end of a print turn it off |
| | `HI_MOTOR_FAULT_TEST AXIS=X` | Acts once as if that motor faulted, to test the pause |

- On a fault during a move it sends the event `hi_motor:fault` with `(axis, errors)`, then stops the printer safely.
- With the fault pause on, a fault runs `_HI_FAULT_PAUSE` instead: only Z moves, because the head may not be where Klipper thinks it is. A second fault before X and Y are homed again, or a print that isn't paused within 10 seconds, still stops the printer. A fault while paused only marks the axis as lost. `RESUME` homes lost axes first.
- X and Y home with switches, not by stall (see `HARDWARE.md`). As stock does, arm both motors before homing and disarm both after.
- It watches the stall pins for faults: `x_stall_pin` and `y_stall_pin`, default `PA8` and `PA6`. Nothing else may use those pins.
- `get_status()` returns `{'awake': bool, 'fault_pause': bool, 'lost': ['x'], 'x': <status>, 'y': <status>}`.

## Shared RS-485 line: `hi_rs485`
`/dev/ttyS5` carries the X/Y motors and the CFS box. `[hi_motor]` opens the line (its `serial` and `baud` options) and adds it as printer object `hi_rs485`. Nothing else may open the port.
- `with line:` holds the one lock for several requests in a row. `line.test()` is true while someone holds it.
- `line.send(frame)`: a frame without reply. `line.query(frame, find, timeout, attempts=1)`: sends and waits with `reactor.pause` until `find(buf)` returns `(reply, rest)` with a reply, else `None`. A line error raises `printer.command_error`.
- `line.when_free(callback)`: runs `callback(eventtime)` once the line is free. `hi_motor` uses it for a check it skipped because the line was busy, so after a long box reply both motors are asked at once.
- No X or Y move while the box holds the line (a box reply can take 11 s): the box driver waits for the moves first.

## CFS box: `[hi_cfs]` (config/cfs.cfg)
On the shared line (`hi_rs485`), through `hi_cfs_proto`, which builds only the requests in `docs/CFS_WORK_PACKAGE.md` section 5 and never functions `06`, `07`, `25`, `56`, `f0` or address `eb`.

| Command | Does |
|---|---|
| `T0` to `T3` | Slot A to D, through `_HI_CFS_HOOK EVENT=tool`. In a print nothing raises: a failed change pauses, `RESUME` tries it again |
| `HI_CFS_LOAD SLOT=A [TEMP=] [FLUSH=0]` | Load one slot by hand (a change if another slot is in the head) |
| `HI_CFS_UNLOAD [TEMP=]`, `HI_CFS_CUT_UNLOAD` | Cut and give the filament back to the box; the second without the cut |
| `HI_CFS_FLUSH LENGTH=` | Flush at the chute, with a wipe after each part and a clog check |
| `HI_CFS_STATUS`, `HI_CFS_CONNECT`, `HI_CFS_REFRESH` | Show the box; look for it again; read slots and tags again |
| `HI_CFS_REFILL ENABLE=`, `HI_CFS_ENABLE ENABLE=` | Refill on or off; the box on or off for prints |
| `HI_CFS_SLOT SLOT= MATERIAL= COLOR=`, `HI_CFS_MAP TOOL= SLOT=` | A slot's material and colour (kept in `data_file`); a tool from another slot |
| `HI_CFS_EVENT EVENT=start\|end\|resume\|tool\|runout` | From the macros (`_HI_CFS_HOOK`): before and after a file, at RESUME, at T, at a runout |

- `printer.hi_cfs`: `connected`, `version`, `temperature`, `humidity`, `slots` (`present`, `material`, `color`, `label`, `remain`), `loaded`, `in_head`, `hub`, `place` (`head`, `hub`, `box`, `unknown`), `changing`, `refill`, `pending`, `last_error`.
- `printer.box`: stock's shape for HelixScreen and other tools: `state`, `enable`, `filament`, `auto_refill`, `filament_useup`, `cut_state`, `map`, `same_material`, `T1` to `T4`. `sn` and `uuid` stay empty.
- Macros `_HI_CFS_CUT` (refuses without a homed X and Y, a hot nozzle, a known `cut_x` and a released switch), `_HI_CFS_CHUTE`, `_HI_CFS_PAUSE`, and HelixScreen's stock commands (`BOX_EXTRUDE_MATERIAL TNN=`, `BOX_CUT_MATERIAL`, `BOX_RETRUDE_MATERIAL`, `BOX_MATERIAL_FLUSH`, `BOX_MODIFY_TN_DATA`, `BOX_MODIFY_TN`, ...) as thin macros.
- `macros.cfg` without a box: `_HI_CFS_HOOK` does nothing and `T0` to `T3` stay harmless.

## Driver reset: `[hi_driver_reset]`
- While a file prints, a reset of the extruder's TMC2208 and nothing else (GSTAT `reset`, no `drv_err`, no `uv_cp`, no error in `DRV_STATUS`) writes its registers again, starts its checks again and runs `_HI_DRIVER_RESET_PAUSE`. A real error, a second reset within 10 minutes, or a reset while not printing stops the printer as before. Z drivers are left alone: they stop as before.
- `HI_DRIVER_RESET_TEST`: the next check acts as a reset, to test the pause.
- `get_status()`: `{'resets': int}`.

## Probe: `[hi_probe]` (agent 3)
Registers itself as `probe`, with the same methods as Klipper's own `PrinterProbe` in `klipper/klippy/extras/probe.py`: `get_probe_params`, `get_offsets`, `get_status`, `start_probe_session`. `PROBE`, `PROBE_ACCURACY` and `BED_MESH_CALIBRATE` must work without changes to Klipper.

- A bad reading (early, missing, or too uneven) stops the move and raises `printer.command_error`.
- Waits until the nozzle hangs still before it starts the sensor, and starts again if the sensor reads early (at most 3 times). A touch above `max_trigger_z`, or before the nozzle moved, is not the bed: it goes back up, waits a second and feels again, at most 10 times. `hotend_fan` runs at `hotend_fan_speed` while it probes.
- `PROBE LOWEST=-1` may go down to that Z and accepts a touch at any height. `HI_Z_TOP_FIND` uses it.
- Takes the shared pins through `hi_io_remap` and always gives them back, also after an error.

## Z homing: `[hi_z_align]` (agent 4)
- `HI_HOME_Z_UP`: climbs with a normal Klipper homing move until both top switches trigger (each stops its own motor), lowers 3 mm, lifts 1 mm, and then lets Creality's board-side `query_z_align_up` do the last bit, at most 2.9 mm. The lift comes first because the board homing drives the direction pins itself. Any answer other than "found" stops with the Z motors off. Then it levels the gantry like stock: each side goes up by its number in the Hi's `stepper_adjustment.json` (no file: no levelling). Z is then `top_position` minus 3 mm. The remembered Z (`hi_z_pos.json`, like stock's `record_z_pos`) limits the climb. Without one, or when a climb finds no switch there (the gantry was moved by hand with the motors off), it climbs on, up to the full travel. So both top switches must work: check them by hand first. One switch found and the other one not: it stops.
- `HI_PROBE_Z_ZERO`: touches the bed at the current X/Y and makes that Z 0. Start 3 mm above the bed.
- `HI_Z_NOZZLE_TEMP TEMP=250`: corrects Z for a nozzle that is hotter, so longer, than at the touch. `START_PRINT` does it after heating. It moves Klipper's Z itself, so babysteps and `Z_OFFSET_APPLY_PROBE` work as usual.
- `HI_Z_TOP_FIND`: works out `top_position` by itself. It starts from stock's own height, feels for the bed with the nozzle sensor from 5 mm above to 1 mm below where that puts it, and takes the middle of 3 touches. Home X and Y and go to the middle of an empty bed first, then `SAVE_CONFIG`. `HI_Z_TOP_CALIBRATE` does the same by hand, with the nozzle already touching the bed. Each printer needs this once: until then `G28 Z`, plain `G28` and `HI_PROBE_Z_ZERO` refuse. `printer.hi_z_align.calibrated` says if it was done, `touch_temp` for which nozzle temperature Z 0 is right now. Z never goes above `top_position`.
- `G28` does all of this through `[homing_override]`. Klipper's own probe homing is not used.

## First-layer height: `[hi_z_guard]` (agent 4)
Only acts while printing a file.
- `HI_BED_SOAK` (at the end of `NOZ_CLEAR`): waits until the bed has held its temperature for `soak_time`, at most `soak_max_wait`. Beds under 50 C are not soaked. A cancel sent through Klipper's `pause_resume/cancel` (what Moonraker uses) ends the wait. A typed `CANCEL_PRINT` or a pause waits for the soak to end.
- `HI_Z_GUARD_CHECK` (end of `G28 Z`): compares the bed-to-top-switch distance with the median of this printer's last 15 good ones. Off by more than `height_tolerance`: cleans the nozzle and touches again, once per print. Still off: warns and prints on, like the owner's Z-guard for the stock Hi. The first 5 soaked prints only teach it the normal height. Without a soaked bed there is no check.
- `HI_Z_GUARD_RESET`: learn the normal height again, after a nozzle or bed change.
- Not possible here: stock's "soft contact" check. Those numbers come from Creality's own probe code.

## Restarts: `[hi_restart]`
- Turns the heaters fully off when Klipper restarts itself (`RESTART`, `SAVE_CONFIG`). Klipper leaves a heater on that runs below 5%, and then the board stops itself.
- `FIRMWARE_RESTART` (Fluidd's Firmware Restart button) runs `tools/switch.sh new --board-restart`: it stops Klipper, restarts the boards with Creality's `mcu_util` and starts Klipper again, in about a minute. It works in `ready`, `shutdown` and `error`, and refuses in a print.

## Refusals: `[hi_refuse]`
`_HI_REFUSE MSG="..."` ends the macro or print that runs it, with an error that says only `MSG`. Use it instead of `action_raise_error`: HelixScreen leaves that one's message out.

## No advice to flash: `[hi_old_boards]`
Klipper warns that the boards run "deprecated code" and recommends flashing. That goes to the log instead of Fluidd. No commands, no settings.

## Accelerometers: `[hi_lis2dw x]`, `[hi_lis2dw y]`
Klipper's normal accelerometer commands and `SHAPER_CALIBRATE`, with the Hi's two sensors: X on the nozzle board, Y on the bed board. Creality's boards only know the 2023 commands, so mainline's `[lis2dw]` can't be used.

## Shared probe pins: `[hi_io_remap]` (agent 4)
Object name `hi_io_remap`. Only the probe uses these pins now, so this is just a lock.
- `acquire(name)`: raises `printer.command_error` if someone else has them.
- `release(name)`: gives them back. Safe to call twice.

## Macros (`config/macros.cfg`, `config/ramming.cfg`)
- `CANCEL_PRINT`: the first one only pauses. A second one really cancels, but not within 5 seconds. `FORCE=1` cancels at once.
- `HI_SETUP`: once per printer, with an empty plate, and again after a plate of another thickness. Heats the bed, cleans the nozzle, runs `HI_Z_TOP_FIND` and `SAVE_CONFIG`.
- `NOZ_CLEAR`: cleans the nozzle like stock does. It presses the hot tip on the pad behind the plate, rubs it through the brush next to it, and rests it on the pad until 120 C. Then it waits for the bed over the chute. The nozzle stays at 120 C for `G28 Z` and the mesh.
- Cold grab: when filament is pushed in while the nozzle is cold, the gears turn 4 mm so they grip it (`_HI_FILAMENT_INSERTED`). `LOAD_MATERIAL` starts with it too, but only for filament that is new in the head. Never with filament in the nozzle already: the gears strip it. So there is no macro for it. The owner's HelixScreen build runs one named `GRAB_FILAMENT` before every load, if it finds one.
- `START_PRINT` and `RESUME` stop with an error if there is no filament in the head: the sensor only reports a change, so the print would run in the air. `SET_FILAMENT_SENSOR SENSOR=filament_sensor ENABLE=0` skips that.
- `LOAD_MATERIAL`, `QUIT_MATERIAL`: load and unload by hand, at 250 C, the nozzle's target or, in a pause, the print's temperature, whichever is highest. These are the stock names, which HelixScreen's buttons use. They take no parameters, because the screen would ask for them in a pop-up. `QUIT_MATERIAL` never homes: without a known position it goes up 10 mm and unloads there. HelixScreen's Creality Hi preset expects the part fan as `output_pin fan0`; it finds our `fan` by itself.
- `REMOVE_PART_DYNAMIC` and the other ramming macros: the owner's creality-hi-ramming, unchanged except for the message command. They push the part off the bed after a cool-down.
- `M300 S<Hz> P<ms>`: the Hi's buzzer, `[hi_beeper]`. It hangs on the printer's own computer, not on a board. Beeps play in the background.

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

Scenarios: `normal`, `motor_no_wake`, `motor_no_answer`, `x_fault`, `endstop_never`, `endstop_already`, `probe_early`, `probe_never`, `probe_uneven`, `probe_false`, `board_lost`, `heater_cold`, `z_switch_dead`.

`endstop_never` and `endstop_already` mean the X and Y home switches and the top Z switches, not the stall pins. `z_switch_dead`: only the second Z motor's top switch (PB14) never triggers.

A scenario that should fail passes only if Klipper stopped safely: heaters off, no more movement, clear message.

These are always broken rules: an unknown command, a board reset, motor function `07`, or a move outside the limits in `HARDWARE.md`.

## Switch (agent 5)
    install/switch.sh new
    install/switch.sh stock
    install/switch.sh status
    install/switch.sh new --board-restart

Without `--board-restart` it ends by telling the owner to power cycle. Never edits or deletes a stock file. Takes `HI_ROOT=<folder>`, so it can be tested on a copy.
- A board restart needs an idle Klipper, or one in `shutdown` or `error` (it can't print or heat then).
- While the new Klipper runs, `klipper_cover.sh` is bind-mounted over `/etc/init.d/klipper`, so anything that restarts stock's service restarts the new one. Nothing on disk changes, and it is gone after a power-off. `hi_switch.py` takes it off before it uses stock's script.
- Install and update copy stock's saved `[input_shaper]`, `[extruder]` PID and `[heater_bed] max_power` into the new config's SAVE_CONFIG block, only where it has none yet.
- The new Klipper starts with `/mnt/UDISK/printer_data/config/klipper-hi/printer.cfg`, a link to its config that install makes and undo removes.
