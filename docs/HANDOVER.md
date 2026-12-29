# Handover: finish klipper-hi

Written 2026-12-27, after the first day on a real Hi. This is the whole remaining job. One agent can take all of it. Packages 6, 10 and 11 can also run side by side with the rest.

What is written here was checked in the code, in logs, on the fake Hi or on the printer. Where it wasn't, it says so.

## 1. Where it stands

The new Klipper runs on one real Hi, the **test printer**.

| Works on the real printer | Works on the fake Hi only |
|---|---|
| Levels, homes, finds the bed (10 cold touches within 0.0075 mm) | |
| A normal job of the owner from start to finish by itself: 2 h 7 min, part gone after the first of 12 pushes, heaters and motors off | First-layer guard (`hi_z_guard`), past learning |
| Printed two boxes, 50 and 100 layers | |
| The start code of the owner's sliced files on an empty plate, 12 minutes from cold: bed soak, home, bed mesh, chute purge | |
| Pause, resume, first Cancel (pauses), second Cancel (cancels, heaters off) | |
| The nozzle cleaning macro, a first layer with `z_offset` 0 | |
| A faked motor fault pauses, resume prints on | |
| Buzzer, 7 to 14% CPU, no lost messages | |
| Full speed without printing: 300 mm/s at 12000 mm/s² on X and Y, 18% CPU, no stall, no motor fault | |
| Load. `RESTART` with a nozzle at 120 C | |
| On a second Hi (2026-12-29): one-paste install, `HI_SETUP`, unload, load, runout pause, load in the pause, resume | |

Since then (2026-12-29) also: starts after a power-on, and HelixScreen on the touchscreen. The first test printer's filament sensor is cut: it always reads "filament", so runout and the grab can't work there. Never tried: printing faster than 250 mm/s.

**Done means:** the owner sends his normal sliced files to the test printer, and it prints them and pushes the parts off by itself, day after day. After that the same on his other Hi's, one at a time.

## 2. Start here

    main <- zguard (PR 12) <- first-run-fixes (PR 13) <- hi-extras (PR 14) <- handover (this)

Branch off `handover`, open a pull request per package or group. Merge nothing: the owner does.

Read `AGENTS.md`, this file, `HARDWARE.md`, `INTERFACES.md`. `SPEC.md` is the original plan, `docs/agent_briefs/` is history.

Set up (Linux or WSL, needs gcc):

    pip install uv
    uv venv -p 3.9 ../v39                     # the Hi has Python 3.9
    uv pip install -p ../v39 cffi greenlet jinja2 pyserial
    export PYTHONWARNINGS=ignore
    FAKE_HI_SKIP_LIVE=1 ../v39/bin/python -m unittest discover tests    # fast
    ../v39/bin/python -m unittest tests.test_hi_config                  # one slow file

| Test file | Minutes |
|---|---|
| `test_hi_config` | about 40 |
| `test_z_guard` | 21 |
| `test_hi_extras` | 18 |
| `test_fake_hi_live`, `test_probe_fake` | 4 each |
| the rest | under 2 each |

They run in real time and use little CPU: run three or four files side by side. Don't start two at once the very first time, because both build Klipper's C helper.

## 3. Rules

The rules in `AGENTS.md`, plus what the owner decided on 2026-12-27:

1. Only the test printer. No other printer.
2. It may heat, move and print with nobody next to it. **Only rule: print nothing that the ramming can't push off.** Purge in the chute, never on the plate.
3. No more test squares or patterns on the bed. Use real parts.
4. No measuring jobs and no scripts for the owner. Do it yourself, and save up what needs him.
5. He types the printer's password himself. So code updates are one line that he pastes: put many changes in one update.
6. Never flash a board. Never motor function `07`, never a motor save or calibrate command. Board resets only through the board restart in `install/hi_switch.py`.
7. On the printer only `RESTART`, `SAVE_CONFIG` or our own `FIRMWARE_RESTART` (it runs the board restart).
8. Ask before changing Klipper code outside the `hi_*` files.
9. Talk to him in short, plain sentences. Don't ask twice for something he already said yes to.

## 4. Using the test printer

Address and private paths come from the owner, not from this repo.

- **It runs** `hi-extras` as of 2026-12-27 13:50. Missing there: `MOTOR_SYS_PARAM`, and load without a pop-up.
- **Commands and prints** go through Moonraker: `/printer/gcode/script`, `/server/files/upload`, `/printer/print/start`. Behind Fluidd's port the web server gives up after 60 seconds while the command goes on. Use Moonraker's own port, or add `RESPOND MSG="my tag"` after the command and look for the tag in `/server/gcode_store`.
- **Before every print:** idle, and an empty plate. Look at the camera.
- **Settings only** (`macros.cfg`, `ramming.cfg`, `printer.cfg`): the update made a link `klipper-hi` in Fluidd's config folder. Upload there and `RESTART`. Worked on the fake with real Moonraker, not tried on the printer.
- **Python code:** `python3 install/make_update.py OUT.py f50b756`, then the owner pastes the line from `install/README.md`. `f50b756` is what the test printer was installed from. Without it the tool compares with `origin/main`, and once these pull requests are merged that would leave files out.
- **Logs:** `/server/files/logs/klippy_hi.log`.

## 5. The work

| # | Package | Needs | Size |
|---|---|---|---|
| 1 | **Motor settings after a power-on** | nothing | small, first |
| 2 | Start again after a stop, without a power cycle | nothing | small |
| 3 | Each printer's own input shaper and PID | nothing | small |
| 4 | Nothing may start stock Klipper next to the new one | nothing | medium |
| 5 | Finish install and update, clear the Moonraker warnings | nothing | small |
| 6 | Touchscreen | nothing | medium |
| 7 | A driver that resets itself pauses the print | nothing | small |
| 8 | First real prints | printer, remote | large |
| 9 | Ramming | nothing | proven, no tests |
| 10 | One-paste install for the next printers | nothing | medium |
| 11 | Measure input shaping | nothing | works on the printer |
| 12 | Faster print start | printer | optional |
| 13 | The owner's own tools | his private repos | medium |
| 14 | Public release in a new repo: [PUBLIC_RELEASE.md](PUBLIC_RELEASE.md) | nothing to start | large |

Order: 1 to 5 and 7 in **one** update, then 8, then one visit (section 7), then 10 and 13. 6 fits in anywhere. 11 and 12 last.

## 6. Packages

### 1. Motor settings after a power-on
**Problem.** After every power-on the X/Y motors start on other settings than stock prints with: three times the position gain, a weaker speed loop, and a fault at a third of the position error. Stock corrects 19 of them at its first start (table in `HARDWARE.md`, frames in `hi_data/log_excerpts/motors_after_power_on.txt`). Ours never does. On the test printer it went well so far because stock had set them that morning and the printer has not been off since.

**Until this is in: leave the test printer on. If it was off, don't print on it.**

**Do**
- `hi_motor_proto.py`: read `06 02 <id>`, write `06 01 <id> <value>` (the motor echoes the value), end `06 03` (answer `01`). Build writes only from the fixed table; anything else raises. These writes go to working memory only. Never `07`, never ids `09`, `0a`, `19` (factory calibration) or `5e`.
- `hi_motor.py`, `_wake_once()`, after the addresses are checked and the pins are back: per motor read each setting, write it if it differs, check the echo, finish with `06 03`. Compare floats with 0.01% slack (Y's `0x56` can read 0.064999). A motor that refuses: clear error, not awake.
- `HI_MOTOR_SETTINGS`: print wanted and actual values. Reads only.
- Fake Hi: start the motors with the power-on values. A write outside the table is a broken rule.

**Done when** the first wake makes exactly the 19 writes from the log, byte for byte, a second wake makes none, and a refused write stops with a clear message. On the printer `HI_MOTOR_SETTINGS` shows stock's values, and after the power cycle (section 7) the log shows the 19 writes.

### 2. Start again after a stop, without a power cycle
**Problem.** Any shutdown (motor fault while homing, heater error, "Timer too close") leaves the boards stopped until a power cycle, and nobody may be there. `switch.sh new --board-restart` can already restart the boards and worked on the real printer. `restart_from_new()` also expects a stopped board. But `check_idle()` refuses when Klipper is in `shutdown` or `error`.

**Do.** In `switch()` skip `check_idle()` in those two states: Klipper can't print or heat then. Keep refusing for `startup`, a running or paused print and a hot target. `test_board_restart_refused_unless_confirmed_idle` expects the refusal today: change it, and add a test that starts from the new Klipper in `shutdown`.

**Done when** the tests pass, and in the visit `M112` on the idle, cold printer followed by the command brings it back. Don't try it with nobody there: if it fails, the printer is out until someone comes.

### 3. Each printer's own input shaper and PID
**Problem.** Our config has no `[input_shaper]`, so it prints without. Stock measured and saved it per printer, and the owner's six differ a lot: X from 28 to 46 Hz, Y from 23 to 69 Hz. One of them also has its own nozzle PID.

**Do.** At install and at update, read the SAVE_CONFIG block of stock's `/mnt/UDISK/printer_data/config/printer.cfg`: `[input_shaper]` type and frequency for X and Y, `[extruder]` PID, `[heater_bed]` `max_power`. Put them in the SAVE_CONFIG block of our `printer.cfg`, only where it has none yet. Add an empty `[input_shaper]` to `config/printer.cfg` (off without a frequency).

**Done when** a test does this with a sample file, and on the printer `configfile.settings.input_shaper` shows the numbers.

### 4. Nothing may start stock Klipper next to the new one
**Problem.** Creality's screen, web and update programs all contain `/etc/init.d/klipper restart`. Fluidd's service menu and the owner's tool can run it too. That starts stock next to ours. It can't take the boards' ports, because both lock them. But it takes over `/tmp/klippy_uds`, so Fluidd and the screen lose the running print: no pause, no cancel. (Read in the code and the programs, not tried.)

**Do** (suggestion). While the new Klipper runs, cover `/etc/init.d/klipper` with a bind mount of a two-line script that passes its argument to `klipper_hi`. "Restart Klipper" then restarts the right one. `klipper_hi.init` mounts it at start. `hi_switch.py` unmounts it before it uses stock's script (`start_stock`, `stop_stock`, `stock_files`, `undo`). Nothing on disk changes, and it is gone after a power-off. Check first that the printer's `mount` can do this.

**Done when** on the copy of the Hi's files a `klipper restart` never starts stock while ours runs, stock -> new -> stock still leaves every stock file identical, and on the printer a restart from Fluidd restarts ours.

### 5. Finish install and update
- `make_update.py` carries only `klipper/` and `config/`. Add `install/` (to `tools/`) and `/etc/init.d/klipper_hi`, or packages 2 to 4 never reach the printer.
- Write `git describe` to `klipper/klippy/.version` in the package and the update. Klipper reads that file by itself, so Fluidd shows which version runs.
- Three Moonraker warnings go away (checked with real Moonraker on the fake) if Klipper is started with `/mnt/UDISK/printer_data/config/klipper-hi/printer.cfg`, the path through the link, and if `klipper/config/` and `klipper/docs/` exist (one README each). `SAVE_CONFIG` works through the link. Make the link at install, remove it at undo.
- "Deprecated code" warnings about the boards: `hi_old_boards` keeps them out of Fluidd. Their firmware is old, and we don't flash.

### 6. Touchscreen
`fake_hi/serve.py` runs the new Klipper without a printer. With real Moonraker and the owner's HelixScreen build on top, every button can be pressed from a script (`fake_hi/README.md`).

Pressed on the fake, with HelixScreen 1.2 (the owner's `helixscreen-hi`, with its pull request 2):

| Button | Result |
|---|---|
| Cancel | The first one pauses, and Resume and Cancel stay on the screen. The second one cancels. While it resumes: it waits, then pauses |
| Load, Unload | Run `LOAD_MATERIAL` and `QUIT_MATERIAL`, nothing else |
| Filament runs out | A dialog with Load, Unload, Purge, Cancel and Resume. Resume without filament says so and stays paused |
| Light, part fan, home, jog, temperatures | Work |
| Bed mesh | Asks if the bed is clear and for a name, heats, probes, offers to save |
| The last print on the home page | Starts that file again at one tap. The owner made it so |
| Stop (red) | Asks, then stops the printer. Then a dialog with Firmware Restart |

Two traps in it:
- It runs a macro named `GRAB_FILAMENT` before every load. So we have none.
- When a macro stops with `action_raise_error`, it leaves out the message itself. So our macros use `_HI_REFUSE`.

On the test printer since 28 December: it starts, stays on and connects. **Left:** the same presses on the real screen, and a motor fault. The package comes with the K2's `config/settings.json`: replace it with `assets/config/presets/hi.json`.

### 7. A driver that resets itself pauses the print
A short dip in power resets the extruder's driver, and Klipper stops the whole printer. The owner has a fix for this on his stock printers and wants it here.

**Do.** A new `hi_*` module, not a change in `tmc.py`. Wrap `_do_periodic_check` of the extruder's error check: `lookup_object('tmc2208 extruder').get_status.__self__.echeck_helper`. If a print runs and only the reset flag is set (no `drv_err`, no `uv_cp`, no error in `DRV_STATUS`): write the registers again, start the checks again, pause. Stop as now for a real error, a second reset within 10 minutes, or a Z driver, because Z has lost its height then. Add a test command like `HI_MOTOR_FAULT_TEST`.

**Done when** the fake shows all four cases.

### 8. First real prints
The owner wants no test prints. An empty plate shows homing, mesh, purge, pause and cancel. The rest shows in the jobs he prints anyway.

1. After the update, on an empty plate with a warm bed: `HI_Z_GUARD_RESET`, `NOZ_CLEAR`, `G1 X130 Y130 F6000`, `HI_Z_TOP_FIND`, `SAVE_CONFIG`. The saved bed height is from before the nozzle cleaning, and maybe from another plate.
2. In his next job: false touches ("Probe: felt something at"), mesh, minutes to the first layer, first layer on the camera, the end, plate empty.
3. In a job at full speed (300 mm/s, 12000 mm/s²): CPU, `print_stall` and `bytes_retransmit` in the log.

**Done when** ten jobs in a row need nobody, have no errors, and their first layers look good.

Stock's mesh on this printer, for comparison (hot, normal plate, X 10/70/130/190/250; two points not known):

| Y | | | | | |
|---|---|---|---|---|---|
| 10 | -0.163 | -0.273 | -0.288 | -0.205 | -0.041 |
| 70 | 0.093 | -0.015 | -0.060 | 0.039 | 0.338 |
| 130 | 0.176 | 0.093 | -0.026 | 0.074 | 0.290 |
| 190 | ? | 0.098 | -0.041 | 0.024 | 0.246 |
| 250 | ? | -0.136 | -0.206 | -0.091 | 0.025 |

If the first layer is off: babysteps, `Z_OFFSET_APPLY_PROBE`, `SAVE_CONFIG`. The first tests looked best 0.10 mm lower, but that was a drop of plastic on the nozzle tip (HARDWARE.md). Since `NOZ_CLEAR` cleans the tip like stock does, it is back to stock's 0.

### 9. Ramming
The macros are the owner's `creality-hi-ramming`, unchanged, and proven on hundreds of his parts. **No tests needed.** The one part that flew off backwards here was a hollow 20 mm box on a bed that was still 55 C: too low and too warm.

### 10. One-paste install for the next printers
Built: `install/make_installer.py` makes one file for one pasted line, and `HI_SETUP` finds and saves the bed height (`install/README.md`). It passes on the copy of the Hi's files and on the fake Hi.

**Done when** it worked on the second printer. That one comes after the test printer has run for a week or two, and only when the owner says so.

### 11. Measure input shaping
The boards only know the old accelerometer commands, so Klipper's `lis2dw.py` can't be used. K2-OpenKlipper's `lis2dw_k2.py` speaks them and works with Klipper's normal `SHAPER_CALIBRATE`: bring it over as `hi_lis2dw.py`, keep its licence notice. Two sensors, pins and axes in `hi_data/config/printer.cfg` (`[lis2dw x]` on the nozzle board, `[lis2dw y]` on the bed board, `[resonance_tester]`). The fake needs SPI and these commands.

**Done** on the test printer, 28 December 2026. Both sensors work, `SHAPER_CALIBRATE` takes 5 minutes:

| | zv | mzv | ei | Klipper recommends | Stock had saved |
|---|---|---|---|---|---|
| X | 48.8 Hz, 26% left | 41.8 Hz, 6% | 51.6 Hz, 7% | `3hump_ei` 68.6 Hz | `zv` 33.4 Hz |
| Y | 30.2 Hz, 22% left | 25.0 Hz, 7% | 30.4 Hz, 5% | `3hump_ei` 50.6 Hz | `zv` 68.8 Hz |

Stock's Y looks wrong: the owner's other Hi's have 23 to 40 Hz there, and this printer had 29.8 before stock measured again. `3hump_ei` leaves the least ringing but rounds corners more. The owner chose `mzv` for both. It is saved on the test printer.

### 12. Faster print start (optional)
The mesh takes 142 s on the fake; stock takes 71 s with one touch per point. Ideas: one touch per point and feel again only where a point doesn't fit its neighbours, and a faster lift. Only after package 8.

### 13. The owner's own tools
In his private repos, so details come from him.
- His printer tool patches stock's files and restarts stock's service. On a printer whose Moonraker lists the object `hi_motor` it must not do that. **Until then nobody should use its buttons on the test printer.**
- His farm app cancels with `CANCEL_PRINT FORCE=1`, which works here. After each print it homes Y for a photo. The camera sits on the gantry, so Z has to stay where `END_PRINT` left it, or the plate is out of the picture (`_HI_PARKED` in `config/macros.cfg`).

## 7. One visit to the printer

About 15 minutes, all at once, after package 8:
1. Off, 10 seconds, on. Does it come up by itself, with the motor settings written? Then a print. Do this twice.
2. Unload, push filament in cold, pull it out during a print. (Load is done.)
3. The screen: does a press hit the right button? Then package 6.
4. A part next to the same part from another Hi: first layer, ringing.

Done from far away, 28 December: Firmware Restart, idle and after an emergency stop. Ready again after 38 seconds both times.

## 8. Questions for the owner

| Question | Until he answers |
|---|---|
| Is the plate empty, and is the normal plate back on? | Look at the camera. No print without an empty plate |
| Ramming: later pushes from the very back? | Leave his macro as it is |
| Two of his Hi's run with the motors' overload protection off, on purpose. Here it is on for every printer. OK? | On |

## 9. Traps
- Stock's height counts from 10 mm **below** the top switches. The two sides are not equally high either; stock corrects that after every homing, and so do we.
- Start the nozzle sensor only when the nozzle hangs still. With a hot nozzle, 2 of 13 touches were felt in the air.
- X's switch and motor are on different boards. Klipper's 25 ms limit was too short, so `hi_motor` sets 100 ms.
- `RESTART` loads settings again, not Python code.
- `G28 Z` needs `top_position` in the saved settings. A new config file must keep the SAVE_CONFIG block (the update does).
- A cancel during the bed soak is a real cancel. Later in a print the first one only pauses.
- The fake Hi proves logic, not that the printer works. Everything that went wrong on the first day had passed on the fake. When the printer does something new, teach it to the fake first, then fix it.

## 10. Not now
CFS and multi-colour (K2-OpenKlipper has an open driver, `k2_cfs.py`), going on after a power cut, timelapse, a newer Klipper.
