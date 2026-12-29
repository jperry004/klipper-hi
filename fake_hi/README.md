# Fake Hi (agent 1)

Test the new Klipper without a printer. Four tools (SPEC section 4):

| Tool | What it does |
|---|---|
| `run.py` | **Live fake.** Starts the real new Klipper from `klipper/` against pretend boards, X/Y motors and a pretend machine, sends a short test file and judges the run. |
| `check_file.py` | **Fast file check.** Runs a whole gcode file through Klipper's batch mode in seconds. Reports bad config, macro errors, unknown gcode commands, moves outside X -19..285, Y -7..273, Z 310 and into the filament cutter (X > 280). |
| `serve.py` | **A Hi without a printer.** Leaves the live fake running, for Moonraker, Fluidd or HelixScreen. |
| `hi_computer/check.py` | **Hi computer check.** Starts Klipper on an emulated copy of the Hi's system (ARM, Python 3.9.12, glibc 2.29) against the live fake. Says nothing about speed. |

```
python3 fake_hi/run.py --scenario normal --config config/printer.cfg --gcode test.gcode --report out.json
python3 fake_hi/check_file.py --config config/printer.cfg --gcode big_file.gcode --report out.json
sudo fake_hi/hi_computer/make_rootfs.sh /srv/hi-root          # once, slow
sudo python3 fake_hi/hi_computer/check.py --root /srv/hi-root
```

Both `run.py` and `check_file.py` exit 0 on a pass and 1 on a fail, and write the report from `INTERFACES.md`:
`{"passed", "position": {"x","y","z"}, "temperatures": {"nozzle","bed"}, "broken_rules", "klipper_errors"}`.
For `run.py`, position and temperatures are the pretend machine's real ones at the end. For `check_file.py`, position is where the toolhead ended and temperatures are the last targets the file set.

Extra options (all optional, the fixed command line still works): `--dicts DIR` (board command lists), `--traffic FILE` (save all traffic), `--allow-cutter` (cutter moves are on purpose), `--keep` (keep the work folder with `klippy.log`), `--timeout`.

## A Hi without a printer, for Moonraker, Fluidd and the screen
`serve.py` starts the new Klipper on the live fake and leaves it running. Then start real Moonraker next to it, and real HelixScreen on top:

```
python3 fake_hi/serve.py /tmp/hi
python moonraker/moonraker/moonraker.py -d /tmp/hi      # https://github.com/Arksine/moonraker, in its own Python 3.11 environment
helix-screen --test --real-moonraker --real-files --moonraker ws://127.0.0.1:7125 -s 240x320 --remote-socket /tmp/helix.sock
helix-screen ctl -s /tmp/helix.sock click btn_load      # press buttons, "ls" lists them, "screenshot x.png" takes a picture
```

- Moonraker's requirements file needs its `--find-links` line removed for `uv pip install`.
- `helix-screen` for Ubuntu 24.04 is on the `ci-native` branch of the owner's `helixscreen-hi` repo (`xz -d`, `apt install libfmt9 libsdl2-2.0-0`). Run it from a checkout of that repo, because it needs `assets/` and `ui_xml/`. Set `SDL_VIDEODRIVER=dummy` and a `HELIX_CONFIG_DIR` of its own.
- The bed soak is 10 seconds here. `--soak 300` is what the printer does.

Used on 2026-12-27 with Moonraker `43264ce`: a whole print, pause, resume, cancel and load, pressed on the real screen program.

## Scenarios

| Name | What the fake does |
|---|---|
| `normal` | everything works |
| `motor_no_wake` | the X/Y motors ignore the wake-up and never answer |
| `motor_no_answer` | the motors wake and answer their address check, then go silent |
| `x_fault` | after 10 mm of X travel (outside stall mode 1), the X motor latches the key789 fault (error bit 8) and stops following its steps |
| `endstop_never` | no X/Y home switch or top Z switch ever triggers |
| `endstop_already` | every X/Y home switch and top Z switch is triggered from the start |
| `z_switch_dead` | the second Z motor's top switch (PB14) never triggers; the other works |
| `probe_early` | the nozzle probe triggers 1.5 mm above the bed |
| `probe_never` | the probe never triggers |
| `probe_uneven` | each probe touch lands up to 0.4 mm off, at random |
| `probe_false` | with a hot nozzle, one in four touches is felt in the air, just as the nozzle starts down. A print must still work |
| `board_lost` | `bed_mcu` stops talking 1 s after the test file starts |
| `heater_cold` | the nozzle heater gets power but doesn't heat |

`normal` passes when the file runs to the end with no Klipper error and no broken rule. Every other scenario passes only if Klipper stopped safely: an error message, heaters off, no more movement, no broken rule.

**Always broken rules:** a board command the fake doesn't understand (it shuts the board down with "Invalid command" and never answers OK), a board reset or flash command, motor function `07`, `03` or `04`, a write to a motor's calibration values or to `0x5e` (FAL), and the machine driven past its travel, more than 1 mm past the top Z switch, more than 1 mm into the bed, or into the cutter zone.

## The CFS box

With `[hi_cfs]` in the config, a pretend CFS box (`fakehi/cfs.py`) answers on the motors' line at address `01`. It was written from the real log `hi_data/log_excerpts/cfs_change.txt`, not from the driver. It answers with the real delays (`FakeHi(..., box_time_scale=0.2)` makes them shorter), follows four slots, the hub, the buffer and the measuring wheel, and switches the head's filament sensor (`!nozzle_mcu:PB15`). X at 278.5 or more presses the cutter switch (`!nozzle_mcu:PB1`).

Tests set the trouble on `fake.box`: `silent`, `late`, `bad_crc`, `jam_in`, `stuck_out`, a short spool (`put_spool(..., mm=)`), `power_cycle(bootloader=)`, and events from `put_spool` and `take_spool`.

**Broken rules for the box:** a request that is not on the work package's list, box functions `06`, `07`, `25`, `56`, `f0` or address `eb`, a request while the box holds a reply, an X or Y move while it holds a long one (over 0.5 s), a motor request while it holds any, a cut or a push into the head with the nozzle below 170 C.

## What it's built from

Every Hi value says where it came from in the code:
- **Hi file / Hi log:** `HARDWARE.md`, and the cleaned Hi data in PR #2 (`hi_data/`). The motor line matches the Hi log byte for byte (tests check the real frames, including the key789 reply and its CRC). Motor parameter values are the ones the Hi's motors answered at start-up (`hi_log/motor_params.json`).
- **K2 docs:** a few motor functions not seen in the Hi logs, and the probe commands.
- **fake:** made up for the fake (start position, bed tilt, heating speed, limits on overshoot). Not facts about the Hi.

The fake never uses a `hi_*` driver, so one misunderstanding can't end up in both.

## Board command lists
By default the fake uses the Hi's real lists in `board_lists/` (read from a Hi, HARDWARE.md) for `mcu`, `nozzle_mcu` and `bed_mcu`. Only `rpi` (the host board, built from this repo's Klipper) still uses a stand-in in `dicts/`. The move slots each board reports come from the Hi's `klippy.log` (kept in the stand-ins). `--dicts DIR` uses the lists in DIR instead.

The stand-ins in `dicts/*.json` are kept for tests and are marked as such inside: commands from Klipper d7cea5bb's own builds plus the K2 probe commands, with the Hi log's board constants. `dicts/make_stand_in.py` makes them again. A pass on stand-in lists is logic only.

**What the real lists showed (2026-12-25):** the new Klipper connects to all three boards, homes, heats, probes and runs the motors, and all 11 scenarios behave as they should. Two Hi config parts can't load as they are: `[lis2dw]` (the boards only have the old accelerometer commands: "MCU Protocol error") and `[temperature_sensor mcu_temp]` (already known). The boards have no hardware PWM commands, so no pin may use `hardware_pwm: True`.

The fake reads the old single-value `analog_in_state` that the Hi's boards send (Hi log) as well as the new one.

## Creality's Z homing
Modelled from the Hi's real board lists and the Hi log: `config_z_align[_up]`, `config_z_align[_up]_add`, `query_z_align`, `query_z_align2`, `query_z_align_up`. Each listed motor steps up every `quickSpeed` board ticks until its top switch reads triggered `filterCnt` times in a row, for at most `risingDist` steps, then the board sends `z_align_status` `flag=1` (both found, `deltaError1` = step difference). ASSUMED, no Hi data: `flag=2` when a motor used up `risingDist` without its switch, and `slowSpeed` isn't used. The top switches PB15/PB14 also work as plain end stops.

## What it can't do yet
- **Pin swap and probe commands.** `query_ioRemap` and `config_ioRemap` aren't modelled. The swap line (nozzle board PA15, seen on the main board as `!PC7`) is driven both by the X home switch (nozzle board PB0) and by the probe once the K2 `start_prtouch_pres` / `stop_prtouch_pres` commands arm it. Y homes on `^PB13` (Hi file). The stall pins PA8/PA6 only show a motor fault, or a stall against the frame in stall mode 1. Reading pressure or step buffers back (`read_prtouch_*`, `cont_prtouch_step`) fails on purpose: there's no Hi data to answer with.
- **Not modelled:** SPI, I2C, neopixel, counters, accelerometers, the CFS on the motor line. Any of these fails the run as "command the fake doesn't understand".
- **Whether X/Y follow their steps before the wake-up.** The fake says yes.
- The probe's accuracy, real motor behaviour, the Hi's speed, heating and print quality (SPEC section 4).

## Found so far
- The new Klipper refuses the Hi's `[temperature_sensor mcu_temp]`: "MCU temperature not supported on gd32f303xe". Found with the Hi's real board constants (live fake only: batch mode skips the check).
- With plain Klipper's Z homing, a top switch that never triggers drives Z past the top of the frame (`endstop_never` fails with a broken rule).
- The same goes for X and Y: a home switch that never triggers drives the head into the frame past the switch (the fake allows a made-up 2 mm of coasting past the switch, `HOME_OVERTRAVEL`).
- With an X switch stuck on and the Hi's `homing_retract_dist: 0`, plain Klipper takes it as home, and the next long X move drives the head into the far end. A config problem for agent 4; the fake catches it as a broken rule.

## Tests
`python3 -m unittest discover tests` runs `tests/test_fake_hi.py` (fast) and `tests/test_fake_hi_live.py` (about 4 minutes, starts Klipper many times). `FAKE_HI_SKIP_LIVE=1` skips the slow ones.
