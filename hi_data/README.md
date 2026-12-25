# Creality Hi files (cleaned)

Read-only reference copies from real Hi printers. They are not meant to be loaded as they are.

| File | Printer | Taken |
|---|---|---|
| `config/*.cfg` | Hi 6 | 2026-12-25 10:14 |
| `klippy_extras/prtouch*.py` | Hi 3 | 2026-10-10 12:37 |
| `log_excerpts/start.txt` | Hi 2 | 2026-12-25 08:24 |
| `log_excerpts/home.txt` | Hi 6 | 2026-12-24 09:02 and 09:09 |
| `log_excerpts/probe.txt` | Hi 6 | 2026-12-24 09:10 |
| `log_excerpts/mesh.txt` | Hi 6 | 2026-12-24 09:19 |
| `log_excerpts/key789_x_motor_fault.txt` | Hi 2 | 2026-12-25 11:39 |

Times are the printer's own clock. Hi 6's log clock runs 19 hours behind Bangkok time. The config time is the PC's.

## Not stock
Hi 6's config carries the owner's changes. They are marked `CCK`, plus all of `cck_zguard.cfg` and `ramming.cfg`.
`cck_zguard` and "CCK dirsync" lines in the logs also come from the owner's changes, not from Creality.

## Cleaned
- `config/printer.cfg`: one IP address in a comment replaced by `<ip>`, and `127.0.0.1` by `localhost`.
- `log_excerpts/start.txt`: the four `build_machine_uid` values removed.
- Log excerpts: only the lines that matter. Web requests, statistics, config dumps, tool paths, print gcode and repeated lines are left out. `...` marks the bigger gaps.
- `klippy_extras/`: unchanged, licence notices kept.

## Missing
- `z_align.py`, `io_remap.py`: we have them (Hi 3), but they carry no licence notice, so they are not included.
- The real probe and motor code: compiled `.so` files, never included. `prtouch_v2.py` and `prtouch_v3.py` only load them.
- The script that starts stock Klipper: not in the backups.
- Python files from Hi 6: only Hi 3's were ever copied.
- A Klipper start on Hi 6: its saved logs don't contain one.
- The boards' full command lists.
