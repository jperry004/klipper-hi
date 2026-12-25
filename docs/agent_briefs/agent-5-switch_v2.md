# Brief: Agent 5, Switch between stock and new (v2)

v1 still holds (branch `agent-5-switch`, you own `install/` and `tests/test_switch*.py`, the switch rules, done check). This adds what the Hi data (PR #2, `hi_data/`) shows about the printer's layout.

## Known paths (Hi log / Hi file)
- Stock Klipper's Python: `/usr/share/klipper/klippy/` (from a traceback in `hi_data/log_excerpts/key789_x_motor_fault.txt`).
- Printer data: `/mnt/UDISK/printer_data/` with `gcodes/` and `logs/` (Hi config `[virtual_sdcard]` and the cck_zguard log path).
- The host board process listens on `/tmp/klipper_host_mcu` (Hi config `[mcu rpi]`).
- The host board firmware was built with an OpenWrt toolchain (Hi log), so the shell is most likely BusyBox `ash`: write POSIX `sh`, no bash-only syntax. Confirm on the owner's file copy.

## Still missing (ask the owner)
- The script or service that starts stock Klipper (not in the backups, `hi_data/README.md`). Without it you can't know what to switch. Ask the owner for a cleaned copy of `/etc/init.d/` (or wherever Klipper is started), the config folder path stock Klipper reads, and a file list of `/usr/share/klipper/`.
- Where the Hi keeps its active `printer.cfg` (path), and whether anything else (screen app, Moonraker-like service) talks to Klipper's socket.

## What the new Klipper needs on the printer
- `klipper/` from this repo (host software only), with its compiled helper `klipper/klippy/chelper/c_helper.so` built for ARM. Agent 1's Hi computer check builds it under emulation: `sudo fake_hi/hi_computer/make_rootfs.sh /srv/hi-root` then `sudo python3 fake_hi/hi_computer/check.py --root /srv/hi-root`. The package can ship that `.so` (it's built from Klipper's GPL source, not a Creality file) or build it on the printer if the printer has `gcc`; find out which.
- Python packages `cffi greenlet jinja2 pyserial` for Python 3.9.12. Check whether the Hi already has them before adding any.
- `config/` from agent 4.

## Done when (unchanged)
On a copy of the Hi's files, stock -> new -> stock leaves every stock file identical, proven with checksums in a test. Every switch ends with "power cycle the printer".
