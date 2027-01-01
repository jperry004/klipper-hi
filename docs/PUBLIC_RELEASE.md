# Work package: public release in a new repo

Written 2026-12-27, for one agent. No printer needed.

**Result:** a new, clean public repo from which a stranger with a Creality Hi can install this Klipper, print with it, and go back to stock.

This repo (`klipper-hi`) stays the place where the work happens. The new repo only gets finished releases.

## 1. Start here

- Newest code: branch `fully-working` (pull request 22). It is the top of a stack: 12 <- 13 <- ... <- 22, all unmerged. Look for newer ones first. Branch off the top.
- Read `AGENTS.md` (rules), `docs/HANDOVER.md` section 1 (what works), `install/README.md`, `HARDWARE.md`. That is enough.
- Test setup: `docs/HANDOVER.md` section 2.

## 2. The new repo

- **Name:** `creality-hi-klipper`, like the owner's other `creality-hi-...` repos, unless he picks another. He creates it empty and **private**, and gives you access. He makes it public himself at the end.
- **Fresh history.** One first commit. Never push, fork or mirror the history of `klipper-hi`: old commits hold private details that were later removed.
- **Licence:** GPL-3.0, same `LICENSE`. Keep every notice in the files:

| Files | Come from |
|---|---|
| `klipper/` | Klipper v0.14.0, Kevin O'Connor and others |
| `hi_motor.py`, `hi_motor_proto.py` | K2-OpenKlipper (Hark Tech), with parts of Jacob10383's K2 Plus firmware |
| `hi_probe.py`, `hi_probe_mcu.py` | Klipper's `probe.py`, K2-OpenKlipper (Grant Harkness) |
| `hi_driver_reset.py` | Klipper's `tmc.py` |
| `hi_lis2dw.py` | K2-OpenKlipper (Hark Tech), after Creality's `lis2dw.py` (Zhou.XianMing, Kevin O'Connor) |

- README says: not affiliated with Creality or the Klipper project, use at your own risk, no support promised.

## 3. What goes in

| In git | Only as a file on the release page | Stays out |
|---|---|---|
| `klipper/`, `config/`, `install/`, `LICENSE` | `install_hi.py` from `install/make_installer.py` | `AGENTS.md`, `SPEC.md`, `INTERFACES.md`, all of `docs/` |
| `HARDWARE.md`, reworded | `update_hi.py` from `install/make_update.py`, from the second release on | `hi_data/`, `board_lists/`, `fake_hi/`, `tests/` |
| The new docs (section 5) | `SHA256SUMS` | Every `.so`, log, gcode and backup |

`install_hi.py` contains `c_helper.so`. That is Klipper's own code, built with zig, so it may be shared. Never put a `.so` in git.

## 4. Changes for other people's printers

Do these here in `klipper-hi`, as pull requests, so both repos stay the same. The owner's printers must keep working as they do now.

1. **Check the boards before installing.** Only one set of board firmware was ever tested (table in `HARDWARE.md`). Stock's `klippy.log` has a line `Loaded MCU '<name>' ... (<version>` per board. `install()` and `setup()` in `install/hi_switch.py`: if a version differs or isn't found, stop, change nothing, and print the versions so people can report them. `--untested-boards` goes on anyway.
2. **CFS (the multi-colour box) is not supported.** Say so in the first lines of the README and in the installer's output. Single colour from the spool holder only.
3. **The owner's habits become settings.** In the release they are off:

| What | Now | In the release |
|---|---|---|
| First Cancel only pauses (`CANCEL_PRINT`) | always | a variable, off |
| Ramming (`config/ramming.cfg`, pushes parts off with the head), with `MOTOR_SYS_PARAM` | included | the `[include]` line is commented out, with a warning |
| 5 minutes bed soak before each print (`soak_time`) | 300 | 300, explained in the docs |
| Gears grip filament when it is pushed in | always | always, explained |

   Make one file, `config/options.cfg`, that holds these. The owner's version has his values, the release has the other ones.
4. **Motor settings.** The table of 19 values comes from five printers of one owner. If a motor on another Hi refuses one, `hi_motor` already stops with an error. Check that this error tells people what to send in (`HI_MOTOR_SETTINGS` output).
5. **Comments.** Reword "the owner", "the owner's ...", dates and "Hi 2" in `klipper/klippy/extras/hi_*.py`, `config/`, `install/` and `HARDWARE.md`: "measured on a Hi" is enough.
6. **Slicers.** Our `START_PRINT` homes, cleans and measures by itself when the slicer has not done it. Check with the file check (`fake_hi/check_file.py`) that a file sliced with the plain Hi profiles of OrcaSlicer and Creality Print passes. One of each is in `fake_hi/samples/`: `orca_plain_hi_profile_PLA_7m.gc` (OrcaSlicer, WaveOverhangs build 2.4.0-dev) and `creality_print_block_PLA_17m.gc` (Creality Print 5.1.7, November 2024; newer versions may use other start code). Both pass. Like the rest of `fake_hi/`, they stay out of the new repo.

## 5. Docs to write

Short, plain sentences. After every command: what it shows when it worked.

| File | Holds |
|---|---|
| `README.md` | What it is, who it is for, what works, what doesn't, the risk, credits |
| `INSTALL.md` | Turn on root in the printer's menu (the printer shows the password: don't print it here), the one paste, `HI_SETUP` on an empty plate, first print |
| `GOING_BACK.md` | Back to stock with and without a power cycle, `undo.sh`, what to do when nothing starts |
| `USING.md` | Slicer start and end code, pause, cancel, load and unload, first-layer height, options |
| `CHANGELOG.md` | From `0.1.0-beta.1` on |
| `.github/ISSUE_TEMPLATE` | Asks for the version, the board versions and the log, and to remove serial numbers and addresses first |

**Say honestly what is missing or untested:** CFS, printing from Creality's own screen and app, timelapse, going on after a power cut. Anything you can't find in `docs/HANDOVER.md` as working on a real printer counts as untested.

## 6. Steps

1. `tools/export_release.py REF FOLDER` here in `klipper-hi`: writes the tree of section 3 for a commit, then scans it and fails on a hit. Next releases are then one command.
2. The scan looks for IP and MAC addresses, e-mail addresses that aren't in a copyright line, `/Users/`, `C:\`, `owner`, serial-like numbers, and every word in a private list given with `--words FILE`. **That list never goes in any repo.** The owner has it.
3. The changes of section 4.
4. The docs of section 5, kept here in `release/` and exported from there.
5. In the new repo a GitHub Action: on a tag it builds `install_hi.py`, writes `SHA256SUMS`, and makes a **draft** release.
6. Try the built file on the copy of the Hi's files (`tests/test_switch.py`, `one_paste`): install, use, back to stock, stock files unchanged.
7. Give the owner a short list: what is in it, what he should read himself, what is still open.

## 7. Before it goes public

| Gate | Who | On 2026-12-29 |
|---|---|---|
| Power off and on, twice: starts by itself, motor settings written | someone at the printer | done |
| Ten jobs in a row without help | test printer | done 2027-01-01 on the second Hi: 10 in a row, about 3.5 hours each, no errors in the log |
| One-paste install on a second Hi that still runs stock, and back again | owner | not done |
| Runout. Load, Unload and Fluidd's Restart are done | someone at the printer | done 2026-12-29 on a second Hi: paused by itself, loaded, resumed |
| Pull request 24 merged, and the next export in the release repo | owner | open |
| Scan clean, licence notices checked | you | |

Everything else can be ready before that. Until the gates are passed the repo stays private, and the version stays `0.1.0-beta.1`.

## 8. Rules

- No printers. This package needs none.
- Never flash a board, never send motor function `07`, never a motor save or calibrate command, and no code or doc that tells people to.
- A Hi value is missing? Ask. Don't guess, and don't take it from the K2.
- Ask before changing Klipper code outside the `hi_*` files.
- Don't merge, don't make the repo public, don't publish the release, don't post about it anywhere. The owner does.
- Nothing about the owner, his shop, his printers' names or addresses in the new repo.

## 9. Questions for the owner

| Question | Until he answers |
|---|---|
| Name of the repo | `creality-hi-klipper` |
| A beta before the gates are passed? | no, private until then |
| Ramming in the release? | in, switched off |
| Name for the credits | "the klipper-hi contributors" |
| Who answers issues? | README: no support promised |

**Done when** the new repo holds one clean commit, the draft release has a tested `install_hi.py`, the docs are complete, the scan is clean, and only the gates of section 7 are open.

## 10. Making a release

Built in pull request 21. In this repo:

    python3 tools/export_release.py REF FOLDER --words WORDS.txt

It writes the tree of section 3 for REF into FOLDER: `klipper/`, `config/`, `install/` (without its README), `LICENSE`, `HARDWARE.md`, and then every file of `release/` over it at the same path. So `release/config/options.cfg` (all options off) replaces the owner's `config/options.cfg`, and `release/.github/workflows/release.yml` is the new repo's Action. Then it scans the tree and removes it again on any hit. The scan never prints a private word, only its line number in the list.

Copy FOLDER over a clone of the new repo, commit, push a branch. A tag `v*` there builds `install_hi.py` and `SHA256SUMS` and makes a draft release.

`HI_RELEASE_FILE=install_hi.py python3 -m unittest discover -s tests -p test_release_file.py` tries a built file on the copy of the Hi's files.

`tests/test_slicer_files.py` runs the file check on both sliced files in `fake_hi/samples/`, with this repo's options and with the release's. Both pass.

## 11. Second export: what changed since the first one

Written 2026-12-28. The release repo's branch `first-release` (commit `63bc02e`) is exactly the export of `public-release` (pull request 21). Pull request 22, branch `fully-working`, is newer and goes over it. Nothing was published yet, so the version stays `0.1.0-beta.1`.

**15 files change, 3 of them are new** (`hi_lis2dw.py`, `hi_old_boards.py`, `hi_refuse.py`):

| Change | Files | On a real printer |
|---|---|---|
| Fluidd's Firmware Restart restarts the boards with `mcu_util -c` and `-s`. It was blocked before | `hi_restart.py` | yes, idle and after an emergency stop, 38 seconds |
| Heaters off for good before a restart. A warm nozzle stopped its board | `hi_restart.py` | yes |
| The settings really are in Fluidd's config folder, a link stays at the old place | `install/hi_switch.py`, `install/update.py` | yes, by an update. Not yet by a fresh install |
| No advice in Fluidd to flash the boards. It goes to the log | `hi_old_boards.py` | yes |
| Input shaping can be measured | `hi_lis2dw.py`, `config/printer.cfg` | yes |
| No print starts or resumes without filament | `config/macros.cfg` | no |
| Load makes no cold grab any more, only pushing filament in does. `GRAB_FILAMENT` is gone | `config/macros.cfg` | yes |
| Load and unload in a pause heat as hot as the print | `config/macros.cfg` | no |
| Refusals say only their message | `hi_refuse.py`, `config/macros.cfg` | no |
| Plain words when the nozzle touches something too early | `hi_probe.py` | no, only the stop itself |

The docs in `release/` say the same.

**Tried already, for the export of `fully-working`:** scan clean, 259 files. `install_hi.py` builds, and `test_release_file.py` passes with it (2 tests). `test_slicer_files.py` passes.

**Do**
1. Export `fully-working` (section 10). It must say `Scan clean: 259 files`.
2. In the release repo: a new branch from `first-release`, delete everything but `.git`, copy the export in, one commit, a pull request into `first-release`. No force push.
3. Run the `release` Action on that branch by hand (`workflow_dispatch`, no tag). Try its `install_hi.py` with `test_release_file.py`.
4. Review the 15 files as a stranger would. First `hi_restart.py`: only `-c` and `-s`, never `-u`, and it refuses in a print. Then the notice in `hi_lis2dw.py`, and that the README claims nothing that is "no" in the table.
5. A mistake? Fix it here in `klipper-hi`, as a pull request into `fully-working`, and export again. Never only in the release repo.

Since 2026-12-29 the owner's HelixScreen build is part of the release: `install/get_screen.sh` downloads it from the release `hi-1.2.0-beta.3` of `jperry004/helixscreen-hi`, which he has to publish first.
