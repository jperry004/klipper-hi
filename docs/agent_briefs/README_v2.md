# klipper-hi agent briefs (v2, 2026-12-25)

v1 briefs are still valid for anything v2 doesn't change. v2 adds what agents 1 to 3 actually built and what the Hi data in PR #2 showed.

| File | Agent | State |
|---|---|---|
| agent-1-fake-hi_v1.md | 1 Fake Hi | Done: draft PR #4 |
| agent-2-motors_v1.md | 2 X/Y motors | PR #1, review points fixed |
| agent-3-probe_v1.md | 3 Probe + mesh | PR #3, review points fixed |
| integration | 1 + 2 + 3 joined | branch `integrate-1-3`, draft PR #5, 88 tests pass (see agent-6 v2) |
| agent-4-config_v2.md | 4 Config, Z-up, pin swap | PR #6, reviewed; fix list in its comments |
| agent-5-switch_v2.md | 5 Switch | Can start; real paths partly known |
| agent-7-board-reader_v2.md | 7 Board command-list reader (new, nobody owned it) | Done: real lists on `main` in `board_lists/` |
| agent-6-joining_v2.md | Joining | After 4, 5, 7 |

## What we know now (PR #2, `hi_data/`)
- Real board constants (Hi log): `mcu` and `nozzle_mcu` run at 120 MHz (gd32f303xe / xb), `bed_mcu` at 72 MHz (gd32e230x8). 117 / 113 / 94 / 104 commands on mcu / nozzle_mcu / bed_mcu / rpi. The full command lists are now on `main` in `board_lists/`, and the fake uses them by default. Go/no-go on the fake: go, except `[lis2dw]` (old accelerometer commands only) and `[temperature_sensor mcu_temp]`; no `hardware_pwm` on any pin.
- The Hi homes X on `!PC7`, Y on `^PB13`, and Z with Creality's own board commands (`config_z_align`, `query_z_align`, `z_align_status`). `[io_remap]` (nozzle_mcu `query_ioRemap`) shares PC7 between the X switch path and the probe. `HARDWARE.md` on `main` now says this for X and Y (commit cb0a26c); Z is still to do.
- The new Klipper refuses the Hi's `[temperature_sensor mcu_temp]`: "MCU temperature not supported on gd32f303xe".
- The Hi's boards send the old single-value `analog_in_state`; the new Klipper still reads it.
- The motor line in the Hi log matches agent 2's frames and the fake byte for byte.

- Stock homing (`hi_data/config/sensorless.cfg`) sets motor stall mode 1 for the whole home, 2 after, then checks the motors. With stall mode 1 the fake lets a homing move hit the frame safely; without it, a switch that never triggers drives X into the frame (broken rule).

## How to test anything now
    python3 fake_hi/run.py --scenario normal --config config/printer.cfg --gcode test.gcode --report out.json
    python3 fake_hi/check_file.py --config config/printer.cfg --gcode big_file.gcode --report out.json
Read `fake_hi/README.md` first: what the fake models, and what it can't yet (io_remap, SPI, I2C, accelerometers, CFS). It does model Creality's `z_align` Z homing. A command the fake doesn't understand fails the run on purpose. If you need the fake to model something, ask for it in your PR; don't edit `fake_hi/` yourself.
