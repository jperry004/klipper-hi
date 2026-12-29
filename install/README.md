# Switch between stock and new Klipper

**The connect test, with a board restart both ways, passed once on one real Hi (2026-12-26). The new Klipper printed its first part there on 2026-12-27.**

## A new printer in one paste (PC, Linux or Git Bash)
    pip install ziglang
    sh install/get_screen.sh helix.tar.gz
    SCREEN=helix.tar.gz python3 install/make_installer.py install_hi.py

Then, with the printer on and idle, on Windows (`cat` instead of `type` elsewhere):

    type install_hi.py | ssh root@PRINTER "cat > /mnt/UDISK/install_hi.py && /usr/share/klippy-env/bin/python /mnt/UDISK/install_hi.py"

It refuses in a print or with a heater on, and on board firmware other than the tested one (`HARDWARE.md`). Add `--untested-boards` at the end, before the last quote, to go on anyway. It puts HelixScreen on the touchscreen, unless there is one already or you add `--no-screen`. It installs, takes over the printer's own input shaper, nozzle PID and bed power, restarts the boards and starts the new Klipper. After that, once, with an empty plate, type `HI_SETUP` in Fluidd's console: it finds the height of the bed and saves it. Tested on a copy of the Hi's files and on the fake Hi, not yet on a printer.

Back to stock: `sh switch.sh stock --board-restart` in `/mnt/UDISK/klipper-hi/tools`.

## The same in steps
`sh install/make_package.sh` makes `klipper-hi-package.tar.gz`. Copy it to `/mnt/UDISK/` on the Hi, then:

    cd /mnt/UDISK && tar xzf klipper-hi-package.tar.gz
    sh klipper-hi-package/tools/install.sh
    cd /mnt/UDISK/klipper-hi/tools

Installing changes nothing at boot. The commands below do.

## Update a printer that already runs the new Klipper (PC)
    python3 install/make_update.py update.py

It holds the files of `klipper/` and `config/` that differ from `origin/main` (or from another commit you name), all of `install/` and the version Fluidd shows. For the printers installed from `f50b756`:

    python3 install/make_update.py update.py f50b756

Then, on Windows (`cat` instead of `type` elsewhere), with the printer idle:

    type update.py | ssh root@PRINTER "/usr/share/klippy-env/bin/python -"

It keeps the calibration, puts the old files in `before-update-<date>/`, and restarts Klipper. It restarts the boards too when they need it: the new settings use other pins, or a board had stopped. A `RESTART` alone is not enough after changed `hi_*.py` files. The settings are in Fluidd's config folder, under `klipper-hi`.

| Command | Does |
|---|---|
| `sh switch.sh status` | Shows what starts at boot and what is running |
| `sh switch.sh verify` | Compares stock files with their checksums from install time |
| `sh connect_test.sh` | Shows what the connect test will do |
| `sh connect_test.sh --apply` | Runs it |
| `sh switch.sh new` / `stock` | Changes what starts at boot. Then **power cycle** |
| `sh switch.sh new --board-restart` / `stock --board-restart` | Also restarts the boards and starts that Klipper now |
| `sh undo.sh` | Removes klipper-hi. Your new-Klipper config is kept in `/mnt/UDISK/klipper-hi-saved/` |

A power cycle is the normal way. A board restart is for when nobody can power cycle.
It does not restart the X/Y motor drives. If any board does not answer, neither
Klipper is started: power cycle.

If SSH drops during a switch or connect test, it keeps running. Read
`/mnt/UDISK/klipper-hi/logs/`. Connect test results are in
`/mnt/UDISK/klipper-hi/connect_test/`.

A board restart needs a running Klipper that is idle. Coming from the new Klipper,
it starts stock first, which resets the boards by itself. If stock comes up not ready, that check is
skipped, because it was started seconds ago and can't be printing.

Fluidd's **Firmware Restart** button runs `switch.sh new --board-restart`, so after a stop or an
error nobody needs SSH. It refuses in a print. Its log is `/mnt/UDISK/klipper-hi/logs/switch.log`.

## What changes on the printer
- New: `/mnt/UDISK/klipper-hi/`, `/etc/init.d/klipper_hi`, the folder `/mnt/UDISK/printer_data/config/klipper-hi` with the settings
- While switched to new: the link `/etc/rc.d/S55klipper` is replaced by `S55klipper_hi`
- No stock file is edited. `mcu_update` is not touched. `mcu_util` is only run with `-c` and `-s`
- The new Klipper logs to `/mnt/UDISK/printer_data/logs/klippy_hi.log`

## At power-on
The Hi runs its start scripts side by side. Like stock's, ours waits until the storage is mounted (`fstab`, about 11 s) and the boards are started (`mcu_update`, about 35 s). It talks to the boards on the same lines, so starting earlier could disturb it. Tested on a copy of the Hi's files, not yet on a printer.

## Stock's service while the new Klipper runs
At its start the new Klipper mounts `tools/klipper_cover.sh` over
`/etc/init.d/klipper`. Then the screen, Fluidd's service menu or anything else
that restarts stock's service restarts the new one instead. Nothing on disk
changes, and it is gone after a power-off. Tested on a copy of the Hi's files,
not yet on a printer.

A board restart also works when the new Klipper is stopped (`shutdown` or
`error`): `sh switch.sh new --board-restart` brings it back without a power cycle.
