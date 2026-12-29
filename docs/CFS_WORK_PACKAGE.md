# Work package: the CFS on klipper-hi

Written 2026-12-29. For one agent. Everything here comes from our files, from a stock log of a real Hi with a CFS, or from the open projects in section 4. Where something is not known, it says so.

## 1. Goal

A Hi with one CFS prints on the new Klipper as it did on stock. In this order:

1. **Pick a spool.** A one-colour file starts, the right slot is loaded, it prints. This is how the owner uses his CFS nearly always: four spools ready, one colour per print.
2. **Spool empty.** The print goes on by itself from another slot with the same material and colour. If there is none, it pauses.
3. **Multi-colour.** `T0` to `T3` inside a file: cut, unload, load, flush, print on.

A Hi without a CFS must behave exactly as today.

**Not in this package:** more than one box, updating the box's own firmware, drying, writing RFID tags, a colour picker in the slicer.

## 2. Rules

`AGENTS.md` and section 3 of `docs/HANDOVER.md` apply. On top of that:

- **You don't touch a printer.** Everything is built and tested on the fake Hi. Section 9 is run later, with the owner.
- **Send the box only what is on the list in section 5.** The driver holds that list and refuses anything else, like `hi_motor_proto.py` does for the motors.
- **Never send the box** functions `06`, `07`, `25`, `56` or `f0`, or anything to address `eb`. They drive its motors directly, reset it, or belong to its bootloader. A wrong step there can leave the box dead.
- The rule about motor function `07` stays: motors and box share one line (section 6).
- This repo is public. No serial numbers, box ids, addresses or raw logs. Box replies to `14`, `a1` and `a2` contain ids: don't log them in full, don't put them in tests. Make ids up.
- Don't merge. One pull request per part in section 8, or one for a few parts together.

## 3. Start here

Branch off `cfs`. It sits on `unload-in-place` (PR 24), which has the current Load, Unload and touchscreen work. If PR 24 is merged by then, rebase `cfs` on `main` first.

Read: `AGENTS.md`, this file, `HARDWARE.md`, `INTERFACES.md`, `hi_data/config/box.cfg` (stock's CFS settings and macros), `hi_data/log_excerpts/cfs_change.txt` (a real change, every frame), `klipper/klippy/extras/hi_motor.py`, `config/macros.cfg`. Set-up and test commands: `docs/HANDOVER.md` section 2.

## 4. Open work to build on

All GPL-3, so code may be adapted. Keep their copyright lines and name them in the README.

| Project | Commit | Good for | Watch out |
|---|---|---|---|
| [creality-cfs-klipper](https://github.com/gitstonelabs/creality-cfs-klipper) | `16309d8` | Made on a Creality Hi. Load, unload, cut and flush, error texts, status in stock's shape, tests, raw captures | Its authors say this module itself has not yet driven a box. It opens the port itself, so as it is it can't run next to `hi_motor`. 3800 lines: take what is needed |
| [K2-OpenKlipper](https://github.com/grant0013/K2-OpenKlipper) `k2_cfs.py`, `docs/CFS-PROTOCOL.md` | `97d9eca` | Prints with a CFS on mainline Klipper, on a K2. Same shared line. Faults, pause and refill logic, resume, tests | K2 positions, sensors and cutter. Copy no numbers |
| [k1c-cfs-klipper](https://github.com/tomaspakosta/k1c-cfs-klipper) | `127ed02` | Small, clear protocol file, and a test plan for the first steps on a real box | K1C |

Our own log is the judge. Where a project says something else than `cfs_change.txt`, follow the log.

## 5. What the box speaks

Frame: `f7 <address> <length> <first byte> <function> <data...> <crc8>`. The same as the motors, and `crc8` in `hi_motor_proto.py` is the right one. The length counts everything after it. All 143 frames in `cfs_change.txt` fit this.

- The box is address `01`. The first byte of a request is `ff`. Only the address functions `a0` to `a3` and `0b` use `00`. The motors always use `00`.
- In a reply the first byte is a status: `00` fine, `30` an event, others an error.
- Slots are bits: A `01`, B `02`, C `04`, D `08`.

**Allowed requests:**

| Request | What | Seen on our Hi |
|---|---|---|
| `0a` | State. Reply: temperature C, humidity %, slot bits, mode | Every 4 s. Mode `02` prints, `00` idle |
| `0e 01` | Measuring wheel. Reply: a big-endian float in mm. It goes down as filament goes in | Every 3 s in a print. 70 mm of flush moved it 69.1 |
| `08 00` | Slots that have filament, as bits | `0f` with four spools |
| `08 01` | Slot whose filament is in the hub | `01` for slot A |
| `05` | Buffer: `00` middle, `01` full, `02` empty | `00` after each load. The other two: gitstonelabs. K2-OpenKlipper reads them differently |
| `02 <bits>`, `03 <bits>` | RFID text, and % left per slot | Once |
| `04 00 01` | No slot active. Before each unload | yes |
| `04 <slot> 00` | This slot prints. After each load | yes |
| `0d 0f 00` + `0f 01` | Just before a file starts | yes |
| `0f 00` | When the file ends or is cancelled | yes |
| `0d 0f 01` + `0f 00` | After an unload by hand | yes |
| `11 <slot> 00`, `11 <slot> 01` | Unload, first and second half | yes |
| `10 <slot> <stage> <value>` | Load, in stages | yes |
| `14` | Version and serial number | Take the version only |
| `a0`, `a1`, `a2`, `a3`, `0b 01` | Find the box and give it its address. It forgets the address when its power goes off | Stock's `auto_addr`. Both projects above have it |

**Events:** the box answers `0a` once with status `30` and four bytes, one per slot: 1 put in, 2 taken out, 3 tag read. Our log has all three. Ask again for the normal reply.

**Where the projects disagree with our log:**
- `0f`: K2-OpenKlipper sends `0f 00` to start following the extruder. gitstonelabs sends `0f 01` before each load and `0f 00` after it. Our Hi: `0f 01` once before the file, `0f 00` once after it, nothing during a change. **Do what our Hi does.**
- `0a`: gitstonelabs calls the first two bytes meaningless. They are temperature and humidity: stock shows the same numbers.

### One change on a real Hi, slot A to B, 91 seconds

| Seconds | What |
|---|---|
| 1 | `T1B` starts |
| 3 to 9 | Cut: the head goes to the cutter, the cutter switch is seen, the head returns, and the switch is checked again |
| 12.2 | `04 00 01`, `08 00` |
| 12.4 | `11 01 00`. The box answers after 0.8 s |
| 15 to 22 | Waits for 250 C at the chute |
| 22.5 | The extruder pulls 15 mm back at 6 mm/s |
| 25.4 | `08 01`, then `11 01 01`. **The box answers only when it is done, 10.7 s later.** The head's filament sensor went off after 0.7 s |
| 37.3 | `10 02 00 00`. Answer after 4.4 s |
| 41.7 | `10 02 04 00` |
| 41.8 | `10 02 05 00` every 2 s, until the head's sensor sees filament (47.7) |
| 47.7 | At once `10 02 06 00`, then one more `10 02 05 00` |
| 52.1 | `10 02 07 03` |
| 56.6 | `05`, then `04 02 00` |
| 57 to 91 | Flush 144 mm at 6 mm/s in two parts, with a wipe after each |

**Flush length** (worked out from two changes, exact in both): `(flush volume + nozzle volume 183) / 2.4` mm. 163 gave 144.17, 60 gave 101.25. First part 70 mm, the next parts 60 to 80 (`box.cfg`). Stock's speed is 6 mm/s at this temperature.

**Clog check:** stock reads the wheel before and after each part of the flush. It must move about as far as the extruder.

## 6. Traps on the Hi

1. **One line for motors and box.** `/dev/ttyS5` also has the X and Y motors (`81`, `82`). `hi_motor` opens it for itself alone and asks both motors every second. That has to become one shared line with one lock (part A).
2. **A box reply can take 11 seconds, and nobody may talk meanwhile.** So the motors can't be asked in that time. This is only fine because X and Y stand still at the chute then. Keep it so: no X or Y move while the box holds the line, and check both motors right after.
3. **Klipper must not wait with everything.** Use `reactor.pause`, as `hi_motor._query` does. Heaters, the camera and Pause must go on.
4. **The head's filament sensor changes at every change.** On our side that sets off three things that must stay off meanwhile: the runout pause, the cold grab for Load (`_HI_FILAMENT_INSERTED`) and "No filament in the head" (`_HI_NEED_FILAMENT`). Stock turns the sensor off during a change too.
5. **`START_PRINT` refuses without filament.** With a CFS the first `T` comes after `START_PRINT`, so an empty head is normal there.
6. **The box pushes filament without Klipper's cold-nozzle check.** Never start a load or a cut below the print temperature.
7. **A cut is a hard push at X 280.** Without a homed X, a hot nozzle and a working cutter switch it must refuse. How far X must go differs per printer: stock measured and saved 279.60 on one Hi.
8. **Files say the tool twice.** The owner's sliced files send `T1` right after `START_PRINT` and again before the first layer. The slot that is loaded already: do nothing.
9. **`T0` to `T3`** are empty macros in `config/macros.cfg` today. Without a box they must stay harmless.
10. **The Hi's shell is BusyBox.** It behaves differently from the one on your computer. `tests/test_switch_hi_copy.py` uses BusyBox when it is installed: install it.

## 7. How it should look

| File | Does |
|---|---|
| `klipper/klippy/extras/hi_rs485.py` | The shared line: port, lock, frames, waiting. Nothing about motors or box |
| `klipper/klippy/extras/hi_cfs_proto.py` | Box requests (the allowed list) and replies. No Klipper code in it |
| `klipper/klippy/extras/hi_cfs.py` | `[hi_cfs]`: finds the box, state, load, unload, refill, faults, commands |
| `config/cfs.cfg` | Positions and macros: cut, chute, wipe, flush, `T0` to `T3`. Only included when there is a box |
| `fake_hi/fakehi/cfs.py` | A pretend box on the pretend line |

**Commands**

| Command | Does |
|---|---|
| `T0` to `T3` | Slot A to D: change to it if it isn't loaded |
| `HI_CFS_LOAD SLOT=A [TEMP=]`, `HI_CFS_UNLOAD` | One spool in or out, by hand |
| `HI_CFS_STATUS` | Box, slots, material, humidity, buffer, last error |
| `HI_CFS_REFILL ENABLE=1` | Go on from another slot when a spool is empty |
| `HI_CFS_CONNECT` | Look for the box again, for example after it was plugged in |

**Status.** `printer.hi_cfs` for our macros, and `printer.box` in stock's shape. HelixScreen and the owner's farm software already read `box`: `state`, `enable`, `filament`, `auto_refill`, `filament_useup`, `cut_state`, `map`, `same_material`, and `T1` to `T4` with `state`, `temperature`, `dry_and_humidity`, `version`, `material_type`, `color_value`, `remain_len`, `vender`. gitstonelabs builds it in `_flat_box_status`. Two mistakes there: it fills in temperature, humidity and colours as 0, and `map` must be names (`"T1A": "T1A"`), not numbers. Leave `sn` and `uuid` empty.

**Load and Unload buttons.** `LOAD_MATERIAL` and `QUIT_MATERIAL` go on working for the spool holder. With filament from the box in the head, `QUIT_MATERIAL` gives it back to the box.

**Positions, all from `hi_data/config/box.cfg`:** cutter approach X 240 Y 130, cutter up to X 280 at most, chute X -18.5 Y 130, wiper X 0 to -5 at Y 130, way round to the chute over Y 261, cutter switch `!nozzle_mcu:PB1`, part fan 50 while flushing. `config/macros.cfg` already has the chute and wipe moves: `_HI_CHUTE`, `_HI_WIPE`.

## 8. The parts

Each part ends with passing tests. Part A first. B to D can overlap.

**A. One shared line.** Move the port out of `hi_motor` into `hi_rs485`. No change in what the motors get: `tests/test_motors.py` passes unchanged. Something that waits for the box must never stop a fault from being noticed once the head moves again.

**B. A pretend box.** Written from `cfs_change.txt` and section 5, **not** from the driver, so that a mistake can't be in both. It answers with the real delays (shorter on request), tracks four slots, hub, buffer and wheel, and switches the pretend head sensor. It must be able to: not answer, answer late, answer with a bad checksum, jam on the way in, not let go on the way out, run empty in a print, lose power and come back without an address, start in its bootloader, and send the three events.

**C. The driver without moves.** Find the box, poll, events, slots, both status objects, `HI_CFS_STATUS`. No box: one line in the log and nothing else changes. A box that disappears while idle: a message. In a print: pause.

**D. Load, unload, cut, flush.** In the order and with the frames of section 5. Test: replay part 1 and 2 of `cfs_change.txt` and compare the requests. Each step has a time limit and ends in one of: done, or stopped with a clear message, with the filament's place known (in the head, in the hub, in the box, unknown).

**E. In a print.**
- `T0` to `T3` from a file, the second `T1`, the first load after `START_PRINT`, fan and temperature back afterwards, the head back over the part without touching it. Print height, fan and speed must be exactly as before.
- Anything that goes wrong pauses. It never cancels and never prints in the air. `RESUME` tries the same change again. The first Cancel still only pauses.
- Pause pressed during a change: finish the change, then pause.
- Spool empty: use up what is left in the tube as far as is safe, then change to the next slot with the same material and colour. None: pause.
- A motor fault during a change: as today.
- Flush amount: from the slicer. OrcaSlicer can put it into its filament change code as `{flush_length}`, in mm (see `config/ORCA-K2-PROFILE.cfg` in K2-OpenKlipper). Write down what the user must enter in `release/USING.md`. Without it: the formula in section 5 with 163 for another colour and 60 for the same.

**F. Touchscreen.** HelixScreen has a CFS page that goes by the `box` object. Read `docs/devel/FILAMENT_BACKEND_CFS.md` in [helixscreen-hi](https://github.com/jperry004/helixscreen-hi). It sends stock commands (`BOX_EXTRUDE_MATERIAL TNN=T1A` and others). List which ones its buttons use and offer those as thin macros on top of ours. Check that it recognises the Hi. Change HelixScreen only if there is no other way, as a separate pull request there.

**G. Install and docs.** The installer includes `cfs.cfg` when stock's log shows a box, and takes `cut_pos_x` from stock's saved `[box]` block (`take_printer_values` in `install/hi_switch.py`). Change the "not supported" texts in the installer, `release/README.md`, `release/USING.md` and `SPEC.md` to what is true then: **works on the fake Hi, not yet on a printer.** Add the new facts to `HARDWARE.md` and the interface to `INTERFACES.md`.

**Done:** all tests pass, old and new. One test prints a small three-colour file on the fake Hi from start to finish, and one prints a one-colour file whose spool runs empty halfway.

## 9. Later, on the printer (not you)

With the owner, in this order, each step only after the one before it was fine:

1. Look only: find the box, state, slots, humidity, for an hour, motors watched as before.
2. Read a tag. Put a spool in, take one out.
3. Load slot A into an empty head, flush in the chute.
4. Unload without a cut, nozzle hot.
5. Cut, unload, load B. Ten times.
6. A one-colour print from slot C.
7. A spool that runs empty.
8. A small two-colour print.

The owner has one CFS. It is on a Hi that still runs stock. The first test printer's filament sensor is cut, so it can't be used for this: loading depends on that sensor.

## 10. Not known yet

| What | Why it matters | How to find out |
|---|---|---|
| Extruder moves between stage `06`, `07` and `05` (gaps of 4.2 and 4.5 s) | They pull the filament into the gears. On a K2: 5 mm, then 9 mm | Watch the extruder position on the Hi with stock while it changes a spool. Read only. Ask the owner. Until then take the K2's order and mark it as K2 |
| Cutter: speed, and how far past the switch | A half cut jams the unload | Same way, X position |
| Buffer codes `01` and `02` | Late or early warning in a print | On the printer, moving the buffer by hand |
| What a box reports when its spool runs empty | Refill. K2 notes: status `50` with mode 2 | A stock log from the owner with a spool that ran empty |
| Newer box firmware | Only 1.2.2 was seen | Accept others, and say in the log which one it is |

**Ask the owner before part E:** should refill be on from the start? Stock has it on. Plan with "on, same material and same colour only".

If you miss a value for the Hi, stop and ask. Don't guess.
