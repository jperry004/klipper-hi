#!/usr/bin/env python3
# Install, switch, undo and connect test for klipper-hi on the Creality Hi.
# Run through the .sh files next to this one. Python 3.9 (the Hi's).
#
# Stock files are never edited. The only stock thing that changes is the
# boot link /etc/rc.d/S55klipper, which "switch stock" and "undo" put back
# exactly as it was.
#
# HI_ROOT=<folder> runs everything on a copy of the Hi's files.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

ROOT = os.environ.get('HI_ROOT', '').rstrip('/')
HERE = os.path.dirname(os.path.abspath(__file__))


def hi(path):
    return ROOT + path


# Paths, read from a Hi
PYTHON = hi('/usr/share/klippy-env/bin/python')
STOCK_KLIPPY = hi('/usr/share/klipper/klippy/klippy.py')
STOCK_INIT = hi('/etc/init.d/klipper')
STOCK_LINK = hi('/etc/rc.d/S55klipper')
SOCK = hi('/tmp/klippy_uds')
STOCK_LOG = hi('/mnt/UDISK/printer_data/logs/klippy.log')
STOCK_CONFIG = hi('/mnt/UDISK/printer_data/config/printer.cfg')
MOUNTS = hi('/proc/mounts')
# Ours
BASE = hi('/mnt/UDISK/klipper-hi')
SAVED = hi('/mnt/UDISK/klipper-hi-saved')
NEW_KLIPPY = BASE + '/klipper/klippy/klippy.py'
NEW_CONFIG = BASE + '/config/printer.cfg'
NEW_INIT = hi('/etc/init.d/klipper_hi')
NEW_LINK = hi('/etc/rc.d/S55klipper_hi')
# Mounted over STOCK_INIT while the new Klipper runs (klipper_hi.init)
COVER = BASE + '/tools/klipper_cover.sh'
# The new Klipper's settings are here, in Fluidd's config folder, and
# BASE/config is a link to it. Not the other way round: the Hi's Moonraker
# follows links, and then says the settings are outside its folder.
CONFIG = hi('/mnt/UDISK/printer_data/config/klipper-hi')
# HelixScreen, for the touchscreen (screen.sh). Only there if the package has it
SCREEN = BASE + '/screen'
SCREEN_INIT = hi('/etc/init.d/klipper_hi_screen')
SCREEN_LINK = hi('/etc/rc.d/S99klipper_hi_screen')
SCREEN_PID = hi('/tmp/klipper_hi_screen.pid')
LINK_RECORD = BASE + '/stock_link'
MANIFEST = BASE + '/stock_files.sha256'
# The new Klipper's remembered Z (hi_z_align)
Z_POS = BASE + '/hi_z_pos.json'
TEST_SOCK = hi('/tmp/klippy_hi_test_uds')
# HARDWARE.md: mcu, bed_mcu, nozzle_mcu (this order on purpose)
PORTS = [('mcu', '/dev/ttyS2'), ('bed_mcu', '/dev/ttyS4'),
         ('nozzle_mcu', '/dev/ttyS3')]

READY_TIMEOUT = float(os.environ.get('HI_READY_TIMEOUT', 120))
SETTLE_TIMEOUT = float(os.environ.get('HI_SETTLE_TIMEOUT', 30))
MCU_UTIL_TIMEOUT = float(os.environ.get('HI_MCU_UTIL_TIMEOUT', 10))
# HelixScreen is on when it ran this long without a restart
SCREEN_STAYS = float(os.environ.get('HI_SCREEN_STAYS', 12))
SCREEN_TIMEOUT = float(os.environ.get('HI_SCREEN_TIMEOUT', 60))

POWER_CYCLE = "Now power cycle the printer (turn it off and on again)."
# The only board firmware klipper-hi was tested with (HARDWARE.md, Hi log:
# stock's "Loaded MCU" lines)
TESTED_BOARDS = {
    'mcu': 'cf1eac2d-dirty-20250210_192534-ubuntu',
    'nozzle_mcu': '23f337b2',
    'bed_mcu': '54872883-dirty-20240605_163644-longer-virtual-machine',
}
UNTESTED_FLAG = '--untested-boards'
NO_SCREEN_FLAG = '--no-screen'
NO_CFS = ("No CFS box (the multi-colour box) in stock's log: printing in one"
          " colour, from the spool holder. To use a box later, take the #"
          " off the last [include cfs.cfg] line in printer.cfg.")
CFS_ON = ("CFS box seen in stock's log: cfs.cfg is on. CFS support works on"
          " the fake Hi, not yet on a printer.")
MOTORS_NOTE = ("NOTE: a board restart does not restart the X/Y motor drives."
               " Only a power cycle does.")


class Fail(Exception):
    pass


class BoardFail(Fail):
    """A board did not answer: start neither Klipper."""


def say(msg):
    print(msg, flush=True)


# ---- Klipper's API socket

def api(sock_path, method, params=None, timeout=5.):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        msg = {'id': 1, 'method': method, 'params': params or {}}
        s.sendall(json.dumps(msg).encode() + b'\x03')
        buf = b''
        while True:
            data = s.recv(65536)
            if not data:
                raise Fail("Klipper closed the connection")
            buf += data
            while b'\x03' in buf:
                raw, buf = buf.split(b'\x03', 1)
                reply = json.loads(raw)
                if reply.get('id') != 1:
                    continue
                if 'error' in reply:
                    raise Fail(reply['error'].get('message', 'API error'))
                return reply.get('result', {})
    finally:
        s.close()


def klipper_state(sock_path):
    try:
        return api(sock_path, 'info').get('state')
    except (OSError, ValueError, Fail):
        return None


def query(sock_path, objects):
    return api(sock_path, 'objects/query', {'objects': objects})['status']


def check_idle(sock_path, name):
    """Refuse unless Klipper confirms: no print, every heater target 0."""
    try:
        state = klipper_state(sock_path)
        if state != 'ready':
            raise Fail("state is %s" % (state or "not answering",))
        st = query(sock_path, {'print_stats': ['state'],
                               'virtual_sdcard': ['is_active'],
                               'pause_resume': ['is_paused'],
                               'heaters': ['available_heaters']})
        printing = (st.get('print_stats', {}).get('state')
                    in ('printing', 'paused')
                    or st.get('virtual_sdcard', {}).get('is_active')
                    or st.get('pause_resume', {}).get('is_paused'))
        if printing:
            raise Fail("a print is running or paused")
        heaters = st['heaters']['available_heaters']
        if heaters:
            temps = query(sock_path, {h: ['target'] for h in heaters})
            hot = [h for h in heaters if temps[h]['target'] != 0]
            if hot:
                raise Fail("heater target not 0: %s" % (", ".join(hot),))
    except (OSError, ValueError, KeyError, Fail) as e:
        raise Fail("No board restart: could not confirm %s Klipper is idle"
                   " (%s)." % (name, e))


def wait_state(sock_path, states, timeout, proc=None):
    """Return the first state in `states`, else the last one seen."""
    end = time.monotonic() + timeout
    state = None
    while time.monotonic() < end:
        state = klipper_state(sock_path) or state
        if state in states:
            break
        if proc is not None and proc.poll() is not None:
            return 'exited'
        time.sleep(0.5)
    return state


# ---- Starting and stopping

def running(klippy_path):
    """Process ids running this klippy.py."""
    found = []
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                args = f.read().split(b'\0')
        except OSError:
            continue
        if klippy_path.encode() in args[1:3]:
            found.append(int(pid))
    return found


def run_init(script, action):
    cmd = [script, action]
    if ROOT:
        cmd = ['sh', hi('/etc/rc.common')] + cmd
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail("%s %s did not work: %s" % (script, action, e))
    if res.returncode:
        raise Fail("%s %s failed (%d)" % (script, action, res.returncode))


def wait_gone(klippy_path, timeout=20.):
    end = time.monotonic() + timeout
    while running(klippy_path):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def covered():
    """Is klipper_cover.sh mounted over stock's init script?"""
    try:
        with open(MOUNTS) as f:
            return any(line.split()[1:2] == [STOCK_INIT] for line in f)
    except OSError:
        return False


def uncover():
    """Take klipper_cover.sh off stock's init script, before using it."""
    for attempt in range(5):
        if not covered():
            return
        subprocess.run(['umount', STOCK_INIT], stdin=subprocess.DEVNULL)
    raise Fail("Could not take klipper-hi's cover off %s. %s"
               % (STOCK_INIT, POWER_CYCLE))


def cover():
    """Put the cover back (klipper_hi does this itself at its start)."""
    if covered() or not os.path.exists(COVER):
        return
    res = subprocess.run(['mount', '-o', 'bind', COVER, STOCK_INIT],
                         stdin=subprocess.DEVNULL)
    if res.returncode or not covered():
        say("NOTE: could not cover %s again" % (STOCK_INIT,))


def stop_stock():
    say("Stopping stock Klipper...")
    uncover()
    run_init(STOCK_INIT, 'stop')
    if not wait_gone(STOCK_KLIPPY):
        raise Fail("Stock Klipper did not stop. " + POWER_CYCLE)


def stop_new(proc=None):
    say("Stopping the new Klipper...")
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)
    elif os.path.exists(NEW_INIT):
        run_init(NEW_INIT, 'stop')
    if not wait_gone(NEW_KLIPPY):
        raise Fail("The new Klipper did not stop. " + POWER_CYCLE)


def start_stock():
    say("Starting stock Klipper...")
    uncover()
    run_init(STOCK_INIT, 'start')


def start_new():
    say("Starting the new Klipper...")
    run_init(NEW_INIT, 'start')


# ---- Board restart

def find_mcu_util():
    path = os.environ.get('MCU_UTIL')
    if not path:
        path = hi('/usr/bin/mcu_util') if ROOT else shutil.which('mcu_util')
    if not path or not os.access(path, os.X_OK):
        raise Fail("mcu_util not found, so no board restart is possible.")
    return path


def mcu_util(port, flag):
    # Only handshake (-c) and start (-s). NEVER -u: it flashes the board.
    if flag not in ('-c', '-s'):
        raise AssertionError("mcu_util flag %r is not allowed" % (flag,))
    if running(STOCK_KLIPPY) or running(NEW_KLIPPY):
        raise Fail("A Klipper is running, so the boards were left alone. "
                   + POWER_CYCLE)
    try:
        res = subprocess.run([find_mcu_util(), '-i', hi(port), flag],
                             stdin=subprocess.DEVNULL,
                             timeout=MCU_UTIL_TIMEOUT)
    except subprocess.TimeoutExpired:
        say("mcu_util %s on %s gave no answer" % (flag, port))
        return False
    return res.returncode == 0


def start_boards():
    say("Handshaking the boards...")
    failed = []
    answered = []
    for name, port in PORTS:
        (answered if mcu_util(port, '-c') else failed).append((name, port))
    say("Starting the board programs...")
    for name, port in answered:
        if not mcu_util(port, '-s'):
            failed.append((name, port))
    if failed:
        raise BoardFail("Board did not answer: %s. Neither Klipper was started."
                   " Power cycle the printer."
                   % (", ".join("%s (%s)" % f for f in failed),))


def restart_boards():
    """With stock Klipper running: reset the boards, stop stock, start the
    board programs. Leaves no Klipper running."""
    say("Asking stock Klipper for a firmware_restart...")
    try:
        api(SOCK, 'gcode/firmware_restart')
    except (OSError, ValueError, Fail) as e:
        # Klipper may exit before it replies. If the boards were not reset,
        # the handshake below fails and says so.
        say("(no reply: %s)" % (e,))
    time.sleep(5)
    stop_stock()
    start_boards()
    time.sleep(2)


def log_size():
    try:
        return os.path.getsize(STOCK_LOG)
    except OSError:
        return 0


def stock_reset_boards(offset):
    """Has stock logged a reset of all 3 boards since `offset`?"""
    try:
        with open(STOCK_LOG, 'rb') as f:
            # A new log was started (at midnight on the printer's clock)
            if os.fstat(f.fileno()).st_size < offset:
                offset = 0
            f.seek(offset)
            log = f.read()
    except OSError:
        return False
    return all(b"Attempting MCU '%s' reset command" % (name.encode(),) in log
               for name, port in PORTS)


def restart_from_new(proc=None):
    """Board restart while the boards are set up by the new Klipper: stop it
    and let stock do the reset. Leaves no Klipper running.
    Hi log: stock sees the different setup ("CRC mismatch") about
    12 s after its start and resets the boards by itself. About 8 s after that
    it talks to them again, and then they no longer answer mcu_util. So stop
    it right after the reset, start the boards 5 s after it, as
    restart_boards() does, and don't ask for another one."""
    stop_new(proc)
    offset = log_size()
    start_stock()
    say("Waiting for stock Klipper to reset the boards...")
    end = time.monotonic() + SETTLE_TIMEOUT
    state = None
    while time.monotonic() < end:
        if stock_reset_boards(offset):
            say("Stock Klipper reset the boards by itself.")
            boards_at = time.monotonic() + 5
            time.sleep(1)  # it logs each reset just before sending it
            stop_stock()
            time.sleep(max(0., boards_at - time.monotonic()))
            start_boards()
            time.sleep(2)
            return
        state = klipper_state(SOCK) or state
        if state in ('ready', 'error', 'shutdown'):
            break
        time.sleep(0.2)
    # Stock did not reset them (a board in shutdown, for example): ask for it
    if state is None:
        raise Fail("Stock Klipper does not answer. " + POWER_CYCLE)
    # Not ready is expected here, and it was started seconds ago: no print
    if state == 'ready':
        check_idle(SOCK, "stock")
    restart_boards()


def report_ready(name, sock_path):
    state = wait_state(sock_path, ('ready', 'error', 'shutdown'),
                       READY_TIMEOUT)
    if state != 'ready':
        raise Fail("%s Klipper is not ready (state: %s). %s"
                   % (name, state or "not answering", POWER_CYCLE))
    say("%s Klipper is ready." % (name,))


# ---- Each printer's own values

SAVE_HEADER = (
    '#*# <---------------------- SAVE_CONFIG ---------------------->\n'
    '#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n'
    '#*#\n')
# What stock measured and saved for this printer (Hi file, the SAVE_CONFIG
# block of stock's printer.cfg). They differ a lot between printers.
PRINTER_VALUES = [
    ('input_shaper', ('shaper_type_x', 'shaper_freq_x',
                      'shaper_type_y', 'shaper_freq_y')),
    ('extruder', ('control', 'pid_kp', 'pid_ki', 'pid_kd')),
    ('heater_bed', ('max_power',)),
]


def _saved_sections(block):
    """The SAVE_CONFIG block's lines as [[section, [line, ...]], ...], each
    line without its '#*# ' and with continuation lines kept as they are."""
    sections = []
    for line in block.split('\n'):
        line = line[4:] if line.startswith('#*# ') else ''
        if line.startswith('[') and line.rstrip().endswith(']'):
            sections.append([line.strip()[1:-1].strip(), []])
        elif line.strip() and sections:
            sections[-1][1].append(line)
    return sections


def _options(lines):
    return {l.split('=', 1)[0].strip(): l.split('=', 1)[1].strip()
            for l in lines if '=' in l and not l[:1].isspace()}


def take_printer_values(stock_cfg, our_cfg):
    """Copy stock's saved input shaper, nozzle PID and bed power into our
    SAVE_CONFIG block, only where ours has none yet. Returns what it took."""
    try:
        with open(stock_cfg) as f:
            stock = f.read().partition(SAVE_HEADER)
    except OSError:
        return []
    if not stock[1]:
        return []
    have = {name: _options(lines) for name, lines
            in _saved_sections(stock[2])}
    with open(our_cfg) as f:
        regular, header, block = f.read().partition(SAVE_HEADER)
    ours = _saved_sections(block) if header else []
    taken = []
    for name, keys in PRINTER_VALUES:
        add = [k for k in keys if k in have.get(name, {})]
        section = [s for s in ours if s[0] == name]
        if section:
            add = [k for k in add if k not in _options(section[0][1])]
        if not add:
            continue
        if not section:
            section = [[name, []]]
            ours.append(section[0])
        for k in add:
            section[0][1].append('%s = %s' % (k, have[name][k]))
            taken.append('[%s] %s = %s' % (name, k, have[name][k]))
    if not taken:
        return []
    lines = []
    for name, opts in ours:
        lines += ['#*# [%s]' % (name,)] + ['#*# ' + l for l in opts]
        lines.append('#*#')
    text = regular.rstrip('\n') + '\n\n' + SAVE_HEADER + '\n'.join(
        lines[:-1]) + '\n'
    with open(our_cfg + '.new', 'w') as f:
        f.write(text)
    os.replace(our_cfg + '.new', our_cfg)
    return taken


# ---- The CFS box

CFS_INCLUDE = '[include cfs.cfg]'
# Lines that only a box that answers puts in stock's log (Hi log,
# cfs_change.txt)
BOX_LOG_LINES = (b'measuring_wheel = ', b'buffer_state: ')


def stock_has_box():
    try:
        with open(STOCK_LOG, 'rb') as f:
            for line in f:
                if any(mark in line for mark in BOX_LOG_LINES):
                    return True
    except OSError:
        pass
    return False


def stock_cut_x():
    """Stock's measured cutter position, from the [box] section of its
    SAVE_CONFIG block (Hi file), or None."""
    try:
        with open(STOCK_CONFIG) as f:
            stock = f.read().partition(SAVE_HEADER)
    except OSError:
        return None
    for name, lines in _saved_sections(stock[2]):
        if name == 'box':
            try:
                value = float(_options(lines).get('cut_pos_x', ''))
            except ValueError:
                return None
            # box.cfg check_cut_pos_x_max 280
            return value if 0 < value <= 280 else None
    return None


def cut_x_of(cfs_cfg):
    """The cutter position set in a cfs.cfg, or None."""
    try:
        with open(cfs_cfg) as f:
            m = re.search(r'^variable_cut_x: ([\d.]+)$', f.read(), re.M)
    except OSError:
        return None
    value = float(m.group(1)) if m else 0.
    return value if 0 < value <= 280 else None


def setup_cfs(config_dir, was_on=False, old_cut=None):
    """Turn cfs.cfg on when stock's log shows a box, or it was on before
    an update, and give it stock's cutter position (or the one it had
    before an update). Returns what it did."""
    our_cfg = config_dir + '/printer.cfg'
    cfs_cfg = config_dir + '/cfs.cfg'
    if not os.path.exists(cfs_cfg) or not (was_on or stock_has_box()):
        return []
    done = []
    with open(our_cfg) as f:
        regular, header, block = f.read().partition(SAVE_HEADER)
    lines = regular.split('\n')
    if CFS_INCLUDE not in [l.strip() for l in lines]:
        if '#' + CFS_INCLUDE in [l.strip() for l in lines]:
            lines = [CFS_INCLUDE if l.strip() == '#' + CFS_INCLUDE else l
                     for l in lines]
        else:
            lines = '\n'.join(lines).rstrip('\n').split('\n') + [
                CFS_INCLUDE, '']
        with open(our_cfg + '.new', 'w') as f:
            f.write('\n'.join(lines) + header + block)
        os.replace(our_cfg + '.new', our_cfg)
        done.append(CFS_ON)
    cut = stock_cut_x()
    taken = cut is not None
    if cut is None:
        cut = old_cut
    with open(cfs_cfg) as f:
        text = f.read()
    if cut is not None and re.search(r'^variable_cut_x: 0$', text, re.M):
        text = re.sub(r'^variable_cut_x: 0$', 'variable_cut_x: %.2f' % (cut,),
                      text, flags=re.M)
        with open(cfs_cfg + '.new', 'w') as f:
            f.write(text)
        os.replace(cfs_cfg + '.new', cfs_cfg)
        done.append("Taken from stock's settings: [box] cut_pos_x = %.2f"
                    % (cut,) if taken else "Kept this printer's cut_x %.2f"
                    % (cut,))
    elif cut is None and re.search(r'^variable_cut_x: 0$', text, re.M):
        done.append("No cutter position in stock's settings: the CFS can"
                    " load into an empty head, but won't cut. Set cut_x in"
                    " cfs.cfg.")
    return done


def use_saved_values(our_cfg):
    """Klipper ignores a saved value while the file itself has that option
    too. So comment those out, as its own SAVE_CONFIG does."""
    with open(our_cfg) as f:
        regular, header, block = f.read().partition(SAVE_HEADER)
    saved = {(name, key) for name, lines in _saved_sections(block)
             for key in _options(lines)}
    out, section = [], None
    for line in regular.splitlines(True):
        head = re.match(r'\[([^]]+)\]', line)
        if head:
            section = head.group(1).strip()
        option = re.match(r'(\w+)\s*[:=]', line)
        if option and (section, option.group(1)) in saved:
            line = '#' + line
        out.append(line)
    with open(our_cfg + '.new', 'w') as f:
        f.write(''.join(out) + header + block)
    os.replace(our_cfg + '.new', our_cfg)


# ---- Boot link

def require_installed():
    if not os.path.exists(LINK_RECORD):
        raise Fail("klipper-hi is not installed. Run install.sh first.")


def stock_link_target():
    with open(LINK_RECORD) as f:
        return f.read().strip()


def boot():
    stock, new = os.path.islink(STOCK_LINK), os.path.islink(NEW_LINK)
    if new and not stock:
        return 'new'
    return 'stock' if stock else 'nothing'


def set_boot(target):
    # Ordered so that a power cut in the middle always boots stock:
    # klipper_hi refuses to start while the stock link exists.
    if target == 'new':
        if not os.path.islink(NEW_LINK):
            os.symlink('../init.d/klipper_hi', NEW_LINK)
        if os.path.isdir(SCREEN) and not os.path.islink(SCREEN_LINK):
            os.symlink('../init.d/klipper_hi_screen', SCREEN_LINK)
        if os.path.islink(STOCK_LINK):
            os.unlink(STOCK_LINK)
    else:
        if not os.path.islink(STOCK_LINK):
            os.symlink(stock_link_target(), STOCK_LINK)
        for link in (NEW_LINK, SCREEN_LINK):
            if os.path.islink(link):
                os.unlink(link)
    os.sync()


# ---- The touchscreen

def helix_running():
    """Process id of HelixScreen, ours or another one, or an empty text."""
    return subprocess.run(['pidof', 'helix-screen'], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE).stdout.decode().strip()


def start_screen():
    """HelixScreen on, Creality's screen off. Never stops the switch."""
    if not os.path.isdir(SCREEN):
        return
    say("Starting HelixScreen. The touchscreen goes dark for a moment...")
    run_init(SCREEN_INIT, 'start')
    seen, since = None, 0.
    end = time.monotonic() + SCREEN_TIMEOUT
    while time.monotonic() < end:
        now = helix_running()
        if now and now == seen and time.monotonic() - since > SCREEN_STAYS:
            say("HelixScreen is on the touchscreen.")
            return
        if now != seen:
            seen, since = now, time.monotonic()
        time.sleep(0.5)
    stop_screen()
    say("NOTE: HelixScreen did not stay on, so Creality's screen is back. It"
        " shows old values. The new Klipper works: use Fluidd. What happened"
        " is in helix.log and helix_boot.log in Fluidd's log folder.")


def stop_screen():
    """Creality's screen back on, if HelixScreen from here is running."""
    if os.path.exists(SCREEN_PID):
        run_init(SCREEN_INIT, 'stop')


# ---- Commands

def switch(target, board_restart):
    require_installed()
    if target == 'new' and not os.path.exists(NEW_CONFIG):
        raise Fail("No %s, so the new Klipper can't be used." % (NEW_CONFIG,))
    if target == 'new' and not running(NEW_KLIPPY) and os.path.exists(Z_POS):
        os.unlink(Z_POS)  # stock may have moved Z since
    if not board_restart:
        set_boot(target)
        say("The printer now starts %s Klipper at boot." % (target,))
        say(POWER_CYCLE)
        return
    find_mcu_util()
    if running(NEW_KLIPPY):
        current = 'new'
    elif running(STOCK_KLIPPY):
        current = 'stock'
    else:
        raise Fail("No Klipper is running, so no board restart is possible."
                   " Run without --board-restart, then power cycle.")
    # After a stop (shutdown) or a config error Klipper can't print or heat,
    # and a board restart is what brings it back without a power cycle
    state = klipper_state(SOCK)
    if state in ('shutdown', 'error'):
        say("%s Klipper is in %s: it can't print or heat." % (
            current.capitalize(), state))
    else:
        check_idle(SOCK, current)
    set_boot(target)
    say("The printer now starts %s Klipper at boot." % (target,))
    say("Board restart.")
    if current == 'stock':
        restart_boards()
    else:
        restart_from_new()
    if target == 'new':
        start_new()
        report_ready("New", SOCK)
        start_screen()
    else:
        stop_screen()
        start_stock()
        report_ready("Stock", SOCK)
    say(MOTORS_NOTE)


def status():
    say("At boot:  %s Klipper" % (boot(),))
    say("Running:  stock %s, new %s"
        % ("yes" if running(STOCK_KLIPPY) else "no",
           "yes" if running(NEW_KLIPPY) else "no"))
    say("Installed: %s" % ("yes" if os.path.exists(LINK_RECORD) else "no",))


def stock_files():
    """{path: checksum or link target} of the stock files we care about."""
    out = {}
    tops = ['/etc/init.d', '/etc/rc.d', '/usr/share/klipper',
            '/usr/share/moonraker/moonraker.conf']
    ours = (NEW_INIT, NEW_LINK, SCREEN_INIT, SCREEN_LINK)
    for top in map(hi, tops):
        paths = [top]
        if os.path.isdir(top):
            paths = [os.path.join(d, n) for d, dirs, files in os.walk(top)
                     for n in files + [x for x in dirs
                                       if os.path.islink(os.path.join(d, x))]]
        for p in paths:
            if p in ours or p.endswith('.pyc') or not os.path.lexists(p):
                continue
            if os.path.islink(p):
                value = 'link:' + os.readlink(p)
            else:
                with open(p, 'rb') as f:
                    value = hashlib.sha256(f.read()).hexdigest()
            out[p[len(ROOT):]] = value
    return out


def verify():
    require_installed()
    with open(MANIFEST) as f:
        before = dict(line.rstrip('\n').split('  ', 1)[::-1] for line in f)
    # Stock's init script reads as the cover while the new Klipper runs
    was_covered = covered()
    uncover()
    try:
        now = stock_files()
    finally:
        if was_covered:
            cover()
    if boot() == 'new':
        # Expected while switched to new
        before.pop('/etc/rc.d/S55klipper', None)
    diff = sorted(p for p in set(before) | set(now)
                  if before.get(p) != now.get(p))
    for p in diff:
        say("CHANGED: %s" % (p,))
    if diff:
        raise Fail("%d stock file(s) differ from install time." % len(diff))
    say("All %d stock files are as they were at install." % len(before))


def board_versions():
    """{board: firmware version} from the newest "Loaded MCU" lines in
    stock's log."""
    found = {}
    try:
        with open(STOCK_LOG, 'rb') as f:
            for line in f:
                m = re.search(rb"Loaded MCU '([^']+)' \d+ commands \((\S+)",
                              line)
                if m:
                    found[m.group(1).decode(errors='replace')] = (
                        m.group(2).decode(errors='replace'))
    except OSError:
        pass
    return found


def check_boards(untested_ok):
    """Refuse board firmware that klipper-hi was never tested with."""
    found = board_versions()
    lines = []
    for name in sorted(TESTED_BOARDS):
        have = found.get(name)
        if have != TESTED_BOARDS[name]:
            lines.append("  %s: %s (tested: %s)" % (
                name, have or "not found", TESTED_BOARDS[name]))
    if not lines:
        say("Board firmware: the tested versions.")
        return
    say("Board firmware that klipper-hi was not tested with:")
    for line in lines:
        say(line)
    if any(name not in found for name in TESTED_BOARDS):
        say("A version that is not found may only mean that stock's log was"
            " started again (at midnight). Type RESTART in Fluidd's console,"
            " wait until stock Klipper is ready, and try again.")
    if untested_ok:
        say("Going on anyway (%s). At your own risk." % (UNTESTED_FLAG,))
        return
    raise Fail("Nothing was changed. Please report these versions in an"
               " issue. To install anyway, at your own risk, add %s."
               % (UNTESTED_FLAG,))


def load_test(lib):
    code = "import cffi, sys; cffi.FFI().dlopen(sys.argv[1])"
    return subprocess.run([PYTHON, '-c', code, lib],
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def place_config():
    """Settings that are still in BASE/config go to Fluidd's folder."""
    if os.path.islink(BASE + '/config') or not os.path.isdir(BASE + '/config'):
        return
    if os.path.islink(CONFIG):  # an older install
        os.unlink(CONFIG)
    os.rename(BASE + '/config', CONFIG)
    os.symlink(CONFIG, BASE + '/config')


def install(untested_ok=False, screen=True):
    package = os.path.dirname(HERE)
    if os.path.exists(BASE) or os.path.exists(NEW_INIT):
        raise Fail("Already installed. Run undo.sh first.")
    if os.path.isdir(CONFIG) and not os.path.islink(CONFIG):
        raise Fail("The folder %s is in the way. Move it away first. Nothing"
                   " was changed." % (CONFIG,))
    check_boards(untested_ok)
    for need in (PYTHON, STOCK_INIT, package + '/klipper/klippy/klippy.py'):
        if not os.path.exists(need):
            raise Fail("Missing: %s" % (need,))
    if not os.path.islink(STOCK_LINK):
        raise Fail("%s is not a link. Nothing was changed." % (STOCK_LINK,))
    if subprocess.run([PYTHON, '-c',
                       'import cffi, greenlet, jinja2, serial']).returncode:
        raise Fail("A Python package Klipper needs is missing.")
    libs = [package + '/lib/' + n
            for n in ('c_helper-softfp.so', 'c_helper-hardfp.so')]
    good = [p for p in libs if os.path.exists(p) and load_test(p)]
    if not good:
        raise Fail("No c_helper.so in this package loads on this computer."
                   " Nothing was changed.")
    uncover()
    before = stock_files()
    tmp = BASE + '.tmp'
    shutil.rmtree(tmp, ignore_errors=True)
    skip = shutil.ignore_patterns('__pycache__', '*.pyc', '*.so', '*.o')
    shutil.copytree(package + '/klipper', tmp + '/klipper', ignore=skip)
    shutil.copytree(HERE, tmp + '/tools', ignore=skip)
    if os.path.isdir(package + '/config'):
        shutil.copytree(package + '/config', tmp + '/config')
        for line in take_printer_values(STOCK_CONFIG,
                                        tmp + '/config/printer.cfg'):
            say("Taken from stock's settings: " + line)
        use_saved_values(tmp + '/config/printer.cfg')
        for line in setup_cfs(tmp + '/config') or [NO_CFS]:
            say(line)
    if screen and os.path.isdir(package + '/screen'):
        if helix_running() or glob.glob(hi('/etc/init.d/*helix*')):
            say("HelixScreen is on this printer already. It stays as it is.")
        else:
            shutil.copytree(package + '/screen', tmp + '/screen')
    os.mkdir(tmp + '/logs')
    # Klipper rebuilds c_helper.so (and the Hi has no gcc) unless it is newer
    # than every source file, so set the times ourselves
    chelper = tmp + '/klipper/klippy/chelper'
    for name in os.listdir(chelper):
        os.utime(chelper + '/' + name, (1000000000, 1000000000))
    shutil.copyfile(good[0], chelper + '/c_helper.so')
    os.utime(chelper + '/c_helper.so', (1000000001, 1000000001))
    with open(tmp + '/stock_link', 'w') as f:
        f.write(os.readlink(STOCK_LINK) + '\n')
    with open(tmp + '/stock_files.sha256', 'w') as f:
        for path, value in sorted(before.items()):
            f.write('%s  %s\n' % (value, path))
    # Last, so that undo works if the connection drops in between
    os.rename(tmp, BASE)
    shutil.copyfile(HERE + '/klipper_hi.init', NEW_INIT)
    os.chmod(NEW_INIT, 0o755)
    os.chmod(COVER, 0o755)
    if os.path.isdir(SCREEN):
        shutil.copyfile(HERE + '/klipper_hi_screen.init', SCREEN_INIT)
        os.chmod(SCREEN_INIT, 0o755)
    place_config()
    os.sync()
    say("Installed in %s. The printer still starts stock Klipper." % (BASE,))
    if not os.path.exists(NEW_CONFIG):
        say("No printer config in this package: only connect_test.sh works.")


def setup(untested_ok=False, screen=True):
    """A new printer in one go: install, switch, restart the boards."""
    try:
        check_idle(SOCK, "stock")
    except Fail as e:
        raise Fail("%s Nothing was changed." % (e,))
    install(untested_ok, screen)

    def go():
        switch('new', True)
        say("One thing left, once, with an empty plate: type HI_SETUP in"
            " Fluidd's console. It cleans the nozzle, finds the height of the"
            " bed and saves it, in about 10 minutes.")
    return detached('switch', go)


def undo():
    require_installed()
    if running(NEW_KLIPPY):
        raise Fail("The new Klipper is still running. Run switch.sh stock,"
                   " power cycle, then run undo again.")
    uncover()
    set_boot('stock')
    stop_screen()
    place_config()
    if os.path.isdir(CONFIG):
        keep = '%s/config-%s' % (SAVED, time.strftime('%Y%m%d-%H%M%S'))
        os.makedirs(SAVED, exist_ok=True)
        os.rename(CONFIG, keep)
        say("Your new-Klipper config was kept in %s" % (keep,))
    for init in (NEW_INIT, SCREEN_INIT):
        if os.path.exists(init):
            os.unlink(init)
    shutil.rmtree(BASE)
    os.sync()
    say("klipper-hi is removed. The printer starts stock Klipper.")
    say(POWER_CYCLE)


PLAN = """Connect test. It will:
  1. check that stock Klipper is ready, not printing, all heaters at 0
  2. board restart (stock firmware_restart, stop stock, mcu_util -c and -s)
  3. start the new Klipper with a sensors-only config: no motors, homing,
     probe, macros or heaters
  4. wait until it is ready (at most %d s), save temperatures and log
  5. go back to stock with a second board restart (also after an error)
What starts at boot is not changed: a power cycle always brings stock back.
Worked both ways on one real Hi.
""" + MOTORS_NOTE


def connect_test():
    out = '%s/connect_test/%s' % (BASE, time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(out, exist_ok=True)
    with open(HERE + '/connect_test.cfg') as f:
        cfg = f.read()
    cfg_path = out + '/connect_test.cfg'
    with open(cfg_path, 'w') as f:
        f.write(cfg.replace('serial: /dev/', 'serial: %s/dev/' % (ROOT,)))
    result = {'ready': False, 'back_to_stock': False}
    proc = None
    board_failed = False
    check_idle(SOCK, "stock")
    try:
        restart_boards()
        say("Starting the new Klipper (test config)...")
        proc = subprocess.Popen(
            [PYTHON, NEW_KLIPPY, cfg_path, '-l', out + '/klippy.log',
             '-a', TEST_SOCK], stdin=subprocess.DEVNULL)
        state = wait_state(TEST_SOCK, ('ready', 'error', 'shutdown'),
                           READY_TIMEOUT, proc)
        result['state'] = state
        if state != 'ready':
            try:
                result['message'] = api(TEST_SOCK, 'info')['state_message']
            except (OSError, ValueError, KeyError, Fail):
                pass
            raise Fail("The new Klipper did not get ready (state: %s). %s"
                       % (state, result.get('message', '')))
        time.sleep(3)  # let a few temperature readings arrive
        result['temperatures'] = query(TEST_SOCK, {
            'temperature_sensor nozzle': ['temperature'],
            'temperature_sensor bed': ['temperature']})
        result['ready'] = True
        say("The new Klipper connected to all 3 boards.")
        for name, value in result['temperatures'].items():
            say("  %s: %.1f C" % (name, value['temperature']))
    except Exception as e:
        board_failed = isinstance(e, BoardFail)
        result['error'] = str(e)
        say("ERROR: %s" % (e,))
    finally:
        try:
            # A board that failed its restart means: start neither Klipper
            if board_failed:
                say("Not going back to stock by software.")
            else:
                if proc is None:
                    say("The new Klipper was never started.")
                    if running(STOCK_KLIPPY):
                        stop_stock()
                    start_stock()
                    wait_state(SOCK, ('ready',), SETTLE_TIMEOUT)
                    check_idle(SOCK, "stock")
                    restart_boards()
                else:
                    restart_from_new(proc)
                start_stock()
                report_ready("Stock", SOCK)
                result['back_to_stock'] = True
        except Exception as e:
            result['back_to_stock_error'] = str(e)
            say("ERROR going back to stock: %s" % (e,))
        with open(out + '/result.json', 'w') as f:
            json.dump(result, f, indent=2)
    say("Saved in %s" % (out,))
    say(MOTORS_NOTE)
    if not (result['ready'] and result['back_to_stock']):
        say(POWER_CYCLE)
        raise Fail("Connect test FAILED.")
    say("Connect test PASSED.")


# ---- Running work that must survive a lost SSH connection

def locked():
    fd = os.open(hi('/tmp/klipper_hi.lock'), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise Fail("Another klipper-hi command is still running.")
    return fd


def detached(name, work):
    """Run work() in its own session, writing to a log file. This process
    only shows the log, so losing it (SSH dropped) stops nothing."""
    log = '%s/logs/%s.log' % (BASE, name)
    out = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    sys.stdout.flush()
    pid = os.fork()
    if not pid:
        os.setsid()
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGPIPE):
            signal.signal(sig, signal.SIG_IGN)

        def terminated(signum, frame):
            signal.signal(signum, signal.SIG_IGN)
            raise Fail("Stopped by signal %d" % (signum,))
        signal.signal(signal.SIGTERM, terminated)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(out, 1)
        os.dup2(out, 2)
        code = 1
        try:
            work()
            code = 0
        except Fail as e:
            say(str(e))
        except BaseException as e:
            say("ERROR: %r. %s" % (e, POWER_CYCLE))
        finally:
            sys.stdout.flush()
            os._exit(code)
    os.close(out)
    say("(If the connection drops, this keeps running. Log: %s)" % (log,))
    with open(log) as f:
        while True:
            done, status_ = os.waitpid(pid, os.WNOHANG)
            sys.stdout.write(f.read())
            sys.stdout.flush()
            if done:
                return os.waitstatus_to_exitcode(status_)
            time.sleep(0.3)


def main(argv):
    usage = ("usage: install.sh [%s] [%s] | switch.sh new|stock"
             " [--board-restart] | switch.sh status|verify | undo.sh |"
             " connect_test.sh [--apply]" % (UNTESTED_FLAG, NO_SCREEN_FLAG))
    cmd, args = (argv[0], argv[1:]) if argv else ('', [])
    try:
        if cmd == 'switch' and args == ['status']:
            status()
        elif cmd == 'switch' and args == ['verify']:
            verify()
        elif (cmd == 'switch' and args[:1] in (['new'], ['stock'])
              and args[1:] in ([], ['--board-restart'])):
            require_installed()
            lock = locked()  # noqa: F841 (held until exit)
            return detached('switch', lambda: switch(args[0], bool(args[1:])))
        elif cmd == 'connect_test' and args in ([], ['--apply']):
            say(PLAN % (READY_TIMEOUT,))
            if not args:
                say("Nothing was done. Run again with --apply.")
                return 0
            require_installed()
            if boot() != 'stock' or running(NEW_KLIPPY):
                raise Fail("Switch to stock and power cycle first.")
            find_mcu_util()
            lock = locked()  # noqa: F841
            return detached('connect_test', connect_test)
        elif cmd in ('setup', 'install') and not (
                set(args) - {UNTESTED_FLAG, NO_SCREEN_FLAG}):
            lock = locked()  # noqa: F841
            how = (UNTESTED_FLAG in args, NO_SCREEN_FLAG not in args)
            if cmd == 'setup':
                return setup(*how)
            install(*how)
        elif cmd == 'undo' and not args:
            lock = locked()  # noqa: F841
            undo()
        else:
            say(usage)
            return 2
    except Fail as e:
        say(str(e))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
