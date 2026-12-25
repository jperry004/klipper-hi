# Brief: Joining agent (v2)

v1 still holds (you join all parts, run SPEC section 7, approve `INTERFACES.md` changes, never merge to `main`, never touch a printer). This adds where things stand.

## Already joined
- Branch `integrate-1-3`, draft PR #5: agents 1 (`af8d4e6`), 2 (`d9535ce`) and 3 (`2023c74`) merged on `main` `cb0a26c`. 88 tests pass with a throwaway `hi_io_remap` stub; without it the 2 tests in `tests/test_probe_fake.py` skip. Merge agents 4, 5 and 7 on top of it instead of starting again.

## Confirmed by the owner (2026-12-25)
- `hi_probe` refuses `samples` under 2 or `samples_tolerance` over 0.1.
- `probe_minimum_z` -0.60 (K2 value): the nozzle may press to 0.6 mm below the bed when the probe never triggers.
- `hi_motor`: lost replies alone only warn (K2 behaviour); a motor with its stall pin up that doesn't answer stops a print.

## Open points
- `!PC7` is both the Hi's X end stop and hi_probe's pin. On the fake both load with `PC7` in `[duplicate_pin_override]`; `hi_io_remap` (agent 4) decides which drives it.
- `HARDWARE.md` has X and Y homing since cb0a26c; it still needs Z via `z_align` and the board constants from PR #2. Agree the change with the owner.

## Section 7 with today's tools
1. Commands: the fake now runs on the real lists in `board_lists/` by default; a run that loads the final config is the command check.
2. Full short print: `fake_hi/run.py --scenario normal` with a short file that homes, probes, meshes, prints and ends.
3. Pause / resume / cancel (also cancel while paused): live fake runs with files that do these.
4. Every failure scenario stops safely: run all 11 `--scenario` values; `passed` must be true for each.
5. At least 10 real sliced files: `fake_hi/check_file.py` on each (files stay in `private/`).
6. Traffic: `--traffic out.jsonl`, then `fakehi.traffic.check_traffic_file('out.jsonl')` must return an empty list.
7. Hi computer: `sudo fake_hi/hi_computer/make_rootfs.sh /srv/hi-root` (slow, once), then `sudo python3 fake_hi/hi_computer/check.py --root /srv/hi-root`.
8. Stock -> new -> stock: agent 5's test.

Every one of these now uses the real command lists by default (`board_lists/`; only `rpi` is a stand-in, built from this repo). A run with `--dicts fake_hi/dicts` is logic only.
