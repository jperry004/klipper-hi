# Updates klipper-hi in place, on a printer that runs it. Runs on the printer,
# from the file that make_update.py makes. Keeps the calibration that is saved
# in printer.cfg, and the old files. Restarts Klipper, and the boards too when
# they need that: the new settings use other pins, or a board had stopped.
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = HERE + '/files'
sys.dont_write_bytecode = True
# The tools that come with the update, else the installed ones
sys.path.insert(0, os.path.dirname(HERE) + '/tools')
if os.path.exists(FILES + '/tools/hi_switch.py'):
    sys.path.insert(0, FILES + '/tools')
import hi_switch as hs  # noqa: E402

MARK = '\n#*# <---------------------- SAVE_CONFIG ---------------------->'
# The printer's own choices: an update never replaces them
KEEP = ('config/options.cfg',)


def update():
    if hs.boot() != 'new' or not hs.running(hs.NEW_KLIPPY):
        raise hs.Fail("The new Klipper is not running. Nothing was changed.")
    # After a config error or a stop it can't print or heat. An update must
    # work then too: it may be what fixes it.
    if hs.klipper_state(hs.SOCK) not in ('error', 'shutdown'):
        hs.check_idle(hs.SOCK, "the new")
    old = '%s/before-update-%s' % (hs.BASE, time.strftime('%Y%m%d-%H%M%S'))
    with open(hs.NEW_CONFIG) as f:
        saved = f.read().partition(MARK)
    # The CFS stays on when it was on
    cfs_on = hs.CFS_INCLUDE in [l.strip() for l in saved[0].split('\n')]
    old_cut = hs.cut_x_of(os.path.dirname(hs.NEW_CONFIG) + '/cfs.cfg')
    new = []
    for top, dirs, names in os.walk(FILES):
        for name in names:
            src = os.path.join(top, name)
            rel = os.path.relpath(src, FILES)
            if rel in KEEP and os.path.exists(hs.BASE + '/' + rel):
                hs.say("Kept this printer's %s" % (rel,))
                continue
            new.append((src, rel))
    for src, rel in new:
        dest = hs.BASE + '/' + rel
        if os.path.exists(dest):
            os.makedirs(os.path.dirname(old + '/' + rel), exist_ok=True)
            shutil.copy2(dest, old + '/' + rel)
    for src, rel in new:
        dest = hs.BASE + '/' + rel
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        # copy2 keeps the mode: klipper_cover.sh must stay executable
        shutil.copy2(src, dest + '.new')
        if dest == hs.NEW_CONFIG and saved[1]:
            with open(dest + '.new', 'a') as f:
                f.write(saved[1] + saved[2])
        os.replace(dest + '.new', dest)
        if rel == 'tools/klipper_hi.init':
            shutil.copyfile(src, hs.NEW_INIT + '.new')
            os.chmod(hs.NEW_INIT + '.new', 0o755)
            os.replace(hs.NEW_INIT + '.new', hs.NEW_INIT)
    for line in hs.take_printer_values(hs.STOCK_CONFIG, hs.NEW_CONFIG):
        hs.say("Taken from stock's settings: " + line)
    hs.use_saved_values(hs.NEW_CONFIG)
    for line in hs.setup_cfs(os.path.dirname(hs.NEW_CONFIG), cfs_on,
                             old_cut):
        hs.say(line)
    # So Fluidd can show and edit the new Klipper's settings
    hs.place_config()
    os.sync()
    hs.say("%d files updated. The old ones are in %s" % (len(new), old))
    hs.say("Restarting the new Klipper (not the boards)...")
    hs.run_init(hs.NEW_INIT, 'stop')
    if not hs.wait_gone(hs.NEW_KLIPPY):
        raise hs.Fail("It did not stop. " + hs.POWER_CYCLE)
    hs.start_new()
    state = hs.wait_state(hs.SOCK, ('ready', 'error', 'shutdown'),
                          hs.READY_TIMEOUT)
    if state == 'error' and "mcu '" in hs.api(hs.SOCK, 'info')[
            'state_message'].lower():
        hs.say("The boards have to restart too.")
        hs.switch('new', True)
        state = hs.klipper_state(hs.SOCK)
    if state != 'ready':
        raise hs.Fail("It is not ready (%s). %s" % (state, hs.POWER_CYCLE))
    st = hs.query(hs.SOCK, {'hi_z_align': None})
    hs.say("UPDATED. The new Klipper is ready. Top height %.3f mm (%s)" % (
        st['hi_z_align']['top_position'], "calibrated"
        if st['hi_z_align']['calibrated'] else "NOT calibrated yet"))


lock = hs.locked()
try:
    update()
except hs.Fail as e:
    hs.say(str(e))
    sys.exit(1)
