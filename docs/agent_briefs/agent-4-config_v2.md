# Brief: Agent 4, Config, macros, Z-up homing, pin swap (v2)

v1 still holds (branch `agent-4-config`, files you own, rules, done check). This adds what agents 1 to 3 built and what the Hi data (PR #2, `hi_data/`) shows.

Start `agent-4-config` from `integrate-1-3` (draft PR #5), which already has the fake, `hi_motor` and `hi_probe`, so your config can load them on the fake.

## Your inputs are mostly here now
- The Hi's real config and macros: `hi_data/config/` (Hi 6, not pure stock: `CCK` lines, `cck_zguard.cfg` and `ramming.cfg` are the owner's own). Merge PR #2 or read the `hi-data` branch.
- Logs of start, home, probe, mesh and a key789 fault: `hi_data/log_excerpts/`.
- **Still missing:** `z_align.py` and `io_remap.py`. The owner has them (Hi 3) but they carry no licence notice, so they must stay in `private/` and never be committed. Ask the owner to put them in `private/` for you. You may read them; write your own code.
- The exact formats of `config_z_align`, `query_z_align`, `z_align_status` and `query_ioRemap` are in the real board command lists (`board_lists/`). Don't guess them.
- **Changed by the owner (2026-12-26): Z homing relies on working top switches. It isn't designed around dead ones, so check both by hand before the first homing.** Klipper does the climb and the board only the last bit (PR #8). This replaces the next point.
- **Owner's decision (2026-12-25): Z homes with Creality's board-side `z_align_up`**, so dead top switches can't drive the gantry into the frame. No call may move more than the Hi's `risingDist`; any `z_align_status` flag other than 1 is a failure. The full list of changes is in the comments on PR #6.

## What the other parts need from your config
- **Motors (`[hi_motor]`, PR #1):** run `HI_MOTOR_WAKE` before the first home (check `printer.hi_motor.awake`). X and Y home on their switches (`main`'s `HARDWARE.md`: X `!PC7`, Y `^PB13`), not by motor stall. The Hi's `homing_override` (`hi_data/config/sensorless.cfg`) still sets stall mode 1 for the whole home (`MOTOR_STALL_MODE DATA=1`), back to 2 at the end, then checks the motors (`MOTOR_CHECK_PROTECTION_AFTER_HOME`): do the same with `HI_MOTOR_STALL AXIS=X/Y ENABLE=1/0`. Add `[duplicate_pin_override] pins: PA8,PA6,PB9,PB10,PB7,PB8` (Hi file), because hi_motor uses those pins too.
- **Probe (`[hi_probe]`, PR #3):** needs `[hi_io_remap]` loaded, with `acquire(owner)` / `release(owner)` exactly as in `INTERFACES.md`; agent 3 calls them with owner `hi_probe`. Ship this first. Take only `step_swap_pin`, `pres_swap_pin`, `pres_cs0_pin`, `pres_tri_hold` and the standard probe keys from the Hi's `[prtouch_v3]`; drop the `prth_*` keys (hi_probe refuses them).
- **Uneven probe readings:** with the Hi's `samples: 1`, a mesh accepts readings 0.8 mm apart (agent 1's review of PR #3). Set `samples: 2` or more with a tight `samples_tolerance`, unless agent 3 adds its own check. Say which in your PR.
- **`!PC7`:** the Hi's `[stepper_x]` uses `!PC7` as its end stop, and `hi_probe` sets up `!PC7` as its probe pin. Two `setup_pin` calls on one pin clash unless `PC7` is in `[duplicate_pin_override]` (that works on the fake). `hi_io_remap` decides which of the two drives the line (X switch or probe): design it with agent 3's `acquire`/`release` calls.
- **Real board lists (`board_lists/`):** your config must load on them. `[lis2dw x]` / `[lis2dw y]` can't as they are (nozzle board only has the old `config_lis2dw` / `query_lis2dw`: "MCU Protocol error"): leave them out or ask the owner about a small `hi_lis2dw` driver for the old commands. No pin may use `hardware_pwm: True` (no hardware PWM commands on the boards).
- **Homing safety (fake findings):** with `homing_retract_dist: 0` (Hi file) a stuck X switch is taken as home and the next long X move hits the far end; a switch that never triggers drives the head into the frame. Add a check before or after homing (for example a retract-and-recheck, or a short first move that must release the switch).
- **Probe samples:** `hi_probe` refuses `samples` under 2 or `samples_tolerance` over 0.1, so don't copy the Hi's `samples: 1` / `samples_tolerance: 0.5`. `samples: 2, samples_tolerance: 0.1` passes every fake scenario, `probe_uneven` included.
- **Leave out `[temperature_sensor mcu_temp]`** (or give it a calibration the new Klipper accepts): the new Klipper refuses it on gd32f303xe.
- Keep `[gcode_arcs] resolution: 1.0` (Hi file). Never use FIRMWARE_RESTART in a macro.
- Macro names on the Hi: `START_PRINT`, `END_PRINT`, `PAUSE`, `RESUME`, `CANCEL_PRINT` (gcode_macro.cfg), so `INTERFACES.md` needs no change for them.

## Testing on the fake
- Fast file check on every real sliced file you get (kept in `private/`, never committed): `python3 fake_hi/check_file.py --config config/printer.cfg --gcode private/<file> --report out.json`.
- Live fake with `--scenario normal` and the failure scenarios. The fake homes X on `!PC7` (X switch and the armed probe both drive it), Y on `^PB13`, and Z on the top switches PB15/PB14 as plain end stops; PA8/PA6 only show motor faults. It models Creality's `z_align` homing (see `fake_hi/README.md`, scenarios `endstop_never` and `z_switch_dead`); `io_remap` fails the run. List exactly what the fake needs to model in your PR, for the fake's owner.
- Batch mode skips some start-up checks (the mcu_temp one, for example). Always also do a live run.

## Done when (unchanged)
Config loads, all macros run, and real sliced gcode passes the fast file check. Add: it also starts on the live fake with the real command lists once agent 7 has them.
