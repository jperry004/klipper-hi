# Spec: new Klipper for the Creality Hi

Written 2026-12-25. Status 2026-12-27: all parts are built, and install day (section 8) steps 1 to 4 passed on one Hi. What is left, and today's rules, are in `docs/HANDOVER.md`.
Pins, addresses and motor values are in `HARDWARE.md`.

## 1. Goal

Run mainline Klipper on the Creality Hi in place of Creality's old closed version, so owners can fix and update it themselves for the long term.

**How:** write everything in software, test it against a fake Hi, then do one install on one printer.

**Version 1 is done when** one Hi prints a normal single-colour file from start to finish, can pause, resume and cancel, and can be switched back to stock.

**Not in version 1:** CFS, input shaper calibration, other printer models. (Since then: the CFS, in `docs/CFS_WORK_PACKAGE.md`, works on the fake Hi, not yet on a printer.)

## 2. Rules

1. Never flash the control boards.
2. Never write to the motors' permanent memory. No motor command with function `07` (flash read/write) or any save or calibrate command.
3. Never send a board reset. On the Hi, FIRMWARE_RESTART locks the printer until a power cycle.
4. Stock Klipper stays installed and unchanged. New files go in their own folder.
5. No agent touches a printer, except the test printer under the rules in `docs/HANDOVER.md` (owner, 2026-12-27).
6. If a fact about the Hi is missing, stop and ask. Don't copy the K2 value and hope.

**Rule 3 needs a code change.** Mainline Klipper resets a board by itself when it finds the board already set up by another Klipper. That is exactly the case after switching from stock. So:
- the new Klipper must have automatic board resets turned off, and show "power cycle the printer" instead
- every switch, in either direction, ends with a power cycle
- config edits that change how a board is set up (pins, for example) also need a power cycle, for the same reason

## 3. What we build

| Part | What it does | Start from |
|---|---|---|
| Base | Mainline Klipper `v0.14.0`, plus the reset change above | Klipper |
| X/Y motors | Wakes the motors, sets the stall mode, reads faults | K2-OpenKlipper `k2_motor_bus.py`, `k2_motor_proto.py` |
| Nozzle probe | Finds the bed with the nozzle, for Z and bed mesh | K2-OpenKlipper `prtouch_mainline.py`, `prtouch_open/` |
| Z-up homing | Homes Z to the two top switches | The Hi's `z_align.py` |
| Pin swap | Shares the pins that the X home switch and the probe both need | The Hi's `io_remap.py` |
| Config and macros | Start, end, pause, resume, cancel | The Hi's `printer.cfg` and macros |
| Switch | Changes between stock and new | New |
| Fake Hi | Lets us test without a printer | New |

`v0.14.0` (owner's decision, 2026-12-26) replaces `d7cea5bb`, the version K2-OpenKlipper used on a K2. It has later fixes to homing timing, board communication and a crash in step generation. The connect test passed on it on a real Hi, both ways (2026-12-26). Heating, homing, probing and a small print work on it on a real Hi (2026-12-27).

K2-OpenKlipper is the main source because it has full prints on a K2. k2-vanilla is the second opinion when something is unclear. The K2 is CoreXY and the Hi has a moving bed, so homing code can't be copied as is.

## 4. The fake Hi

Two test tools, because each catches different problems.

**A. Fast file check.** Klipper's built-in test mode reads a whole gcode file and works out every move without a printer. It runs much faster than a real print. It catches bad config, macro errors and moves outside the limits. It can't test homing, probing or faults, because nothing answers back.

**B. Live fake.** The real new Klipper connects to pretend parts that answer it:
- three boards (main, nozzle, bed), using the Hi's real command lists
- two X/Y motors on their own data line: wake, status, stall, faults
- a simple machine: axis positions, X and Y home switches, top Z switches, bed height, temperatures

It runs at normal speed, so it uses short test files.

It must be able to fake these failures on request:
- motor doesn't wake, or doesn't answer
- motor fault during a move (the real key789 reply)
- home switch or top switch never triggers, or is already triggered
- probe triggers too early, never, or at uneven heights
- a board disconnects
- a heater doesn't heat

**An unknown command must fail the test.** The fake must never answer "OK" to something it doesn't understand.

**C. Hi computer check.** Run the program on an emulated copy of the Hi's system (ARM, Python 3.9.12, glibc 2.29) to prove it starts there. This says nothing about speed.

### What the fake can't prove
- that the probe is accurate
- that the motors really wake, home and stop
- that the Hi's 2-core computer keeps up
- heating and print quality

## 5. What we need from a real Hi

| Item | How | Blocks |
|---|---|---|
| Config and macros from the test printer | Copy from the printer | Config work |
| Its Klipper source | Copy from the printer | Z-up homing, pin swap |
| Command list from each of the 3 boards | Needs a small read-only script | Final fake Hi, go/no-go |
| Logs of a normal start, home, mesh and print | Copy from the printer | Realistic fake answers |

**The command list is the go/no-go.** If the boards don't support what this Klipper needs, we stop and rethink. Nothing is installed or changed to read it, but stock Klipper has to be stopped for a moment, so do it on an idle printer and power cycle afterwards.

Until the lists arrive, agents can work with stand-in lists made from Klipper's own build for similar chips plus the K2 probe commands. A pass on stand-in lists doesn't count for section 7.

## 6. Splitting it between agents

**One agent sets up, five work at the same time, one joins it together.**

### First: setup (done)
Base Klipper with resets blocked, `AGENTS.md` (rules) and `INTERFACES.md`. The cleaned Hi data from section 5 is still missing.

### Then: five side by side

The `hi_*` files live in `klipper/klippy/extras/`.

| Agent | Builds | Owns only | Done when |
|---|---|---|---|
| **1. Fake Hi** | Live fake, fast file check, Hi computer check | `fake_hi/` | Plain Klipper connects to all 3 boards, reads temperatures and moves Z; every failure in section 4 can be triggered |
| **2. Motors** | X/Y motor module | `hi_motor*`, its tests | Wake, home, fault stop and "no answer" all behave; tests prove function `07` is never sent |
| **3. Probe** | Nozzle probe and bed mesh | `hi_probe*`, its tests | Single probe, repeat probe and mesh work; every bad reading stops the move |
| **4. Config** | Config, macros, Z-up homing, pin swap | `config/`, `hi_z_align*`, `hi_io_remap*`, their tests | Config loads; all macros run; real sliced gcode passes the fast file check |
| **5. Switch** | Switch script, install package, undo | `install/` | On a copy of the Hi's files: stock → new → stock leaves every stock file identical |

### Last: joining (one agent)
Merges all five, runs everything in section 7, and fixes what breaks between parts.

### Rules for the agents
- **This repo is public.** Never commit Creality's closed files (`.so`), raw logs, backups, serial numbers, IP addresses, passwords or customer gcode. Real files stay in `private/`, which git ignores. Tests use small cleaned samples.
- Own branch, own folder. Never edit another agent's files. Ask for the change instead.
- Interfaces are fixed at setup. A change needs the joining agent's OK, and all agents are told.
- Agents 2 and 3 write their own small tests, so they don't wait for the fake.
- The agent who writes a driver never writes the fake for it. Otherwise one misunderstanding ends up in both and the test still passes.
- Every value about the Hi says where it came from: Hi file, Hi log, or K2 code.
- "Done" means the tests ran and passed, with the output shown.

### Interfaces
See `INTERFACES.md`.

## 7. Before it goes on a printer

All of these must pass, using the Hi's **real** command lists:

1. All 3 boards support every command we use.
2. A full short print runs on the live fake: home, probe, mesh, print, end.
3. Pause, resume and cancel work, including cancel while paused.
4. Every fake failure stops safely: heaters off, no more movement, clear message.
5. At least 10 different real sliced files pass the fast file check, with no move outside X -19..285, Y -7..273, Z 310, or into the filament cutter near X 280 except on purpose.
6. No board reset, function `07` or flash command was ever sent, checked in the recorded traffic.
7. It starts on the emulated Hi computer.
8. Stock → new → stock leaves every stock file identical.

## 8. Install day

One install, one printer, owner standing next to it. Go in this order and stop at the first problem:

1. Power cycle. Boards connect, temperatures look right. Nothing moves or heats.
2. X/Y wake and home. Z homes to the top.
3. First probes: slow, low force, hand on the power switch.
4. Heat, then print one small part.
5. Pause, resume and cancel on a real print.

**To go back:** switch to stock, then power cycle.

After that, one printer runs it for months before any others.

## 9. Main risks

| Risk | What we do |
|---|---|
| Boards lack a needed command | Check first, before most of the work |
| Probe is wrong and pushes the nozzle into the bed | Force and distance limits, slow first tests |
| Motor fault stops the main board until a power cycle (reported on the K2) | Copy the K2 projects' false-alarm protections; test with the key789 reply |
| Hi computer too slow (seen on the K2 as "Timer too close") | Klipper on the second core, arc resolution 1.0, measure on install day |
| A later Klipper drops old board firmware | Stay on a fixed release (`v0.14.0`). Before moving to a later one, run the tests with the real board lists and the connect test again |
| Fake Hi is wrong | Build it from real Hi logs; treat a pass as "logic works", not "printer works" |

## Sources
- Klipper: https://github.com/Klipper3d/klipper (`v0.14.0`)
- K2-OpenKlipper: https://github.com/grant0013/K2-OpenKlipper (`97d9eca`)
- k2-vanilla: https://github.com/night-gnida/k2-vanilla-public (`834642d`)

All GPL-3. Keep their copyright and licence notices on any code taken from them.
