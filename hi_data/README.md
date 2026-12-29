# Creality Hi files (cleaned)

Read-only reference copies from real Hi printers. They are not meant to be loaded as they are.

| File | Taken |
|---|---|
| `config/*.cfg` | 2026-12-25 |
| `klippy_extras/prtouch*.py` | 2026-10-10 |
| `log_excerpts/start.txt` | 2026-12-25 |
| `log_excerpts/home.txt` | 2026-12-24 |
| `log_excerpts/probe.txt` | 2026-12-24 |
| `log_excerpts/mesh.txt` | 2026-12-24 |
| `log_excerpts/key789_x_motor_fault.txt` | 2026-12-25 |
| `log_excerpts/motors_after_power_on.txt` | 2026-11-28 |
| `log_excerpts/cfs_change.txt` | 2026-12-24 |

They come from more than one printer. Times are the printer's own clock, which can be wrong.

Top Z switches: 294.575 mm above the bed on one printer. This is the owner's own measurement, not a stock value: the distance from Z 0 (nozzle touching the middle of the bed) up to the switches, worked out from stock's homing values. Middle value of 15 homes.

## Cleaned
- The owner's own changes to the config and the log lines they caused were removed, and stock values put back where they were noted. The config may still differ a little from stock.
- `config/printer.cfg`: one IP address in a comment replaced by `<ip>`, and `127.0.0.1` by `localhost`.
- `log_excerpts/start.txt`: the four `build_machine_uid` values removed.
- Log excerpts: only the lines that matter. Web requests, statistics, config dumps, tool paths, print gcode and repeated lines are left out. `...` marks the bigger gaps.
- `klippy_extras/`: unchanged, licence notices kept.

## Missing
- `z_align.py`, `io_remap.py`: we have them, but they carry no licence notice, so they are not included.
- The real probe and motor code: compiled `.so` files, never included. `prtouch_v2.py` and `prtouch_v3.py` only load them.
- The script that starts stock Klipper: not in the backups.
- The boards' full command lists.
