# A pretend copy of the Hi's files for the switch tests: stand-in stock
# Klipper, init system and mcu_util, all writing to one event log.
# (Holds no tests itself.)
import atexit
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parents[1]

STOCK_KLIPPY = r'''
import json, os, socket, sys, threading, time
root = sys.argv[1]
self_reset = os.path.exists(root + '/self_reset')

def reset_boards():
    # Hi log: stock resets the boards by itself, and about 8 s later it talks
    # to them again. After that they don't answer mcu_util.
    time.sleep(1)
    log = root + '/mnt/UDISK/printer_data/logs/klippy.log'
    if os.path.exists(root + '/new_log'):
        os.rename(log, log + '.old')
    with open(log, 'a') as f:
        for name in ('mcu', 'nozzle_mcu', 'bed_mcu'):
            f.write("Attempting MCU '%s' reset command\n" % name)
    time.sleep(7.7)
    with open(root + '/mcu.json', 'w') as f:
        json.dump({'/dev/ttyS%d -c' % n: 'fail' for n in (2, 3, 4)}, f)

if self_reset:
    os.unlink(root + '/self_reset')
    threading.Thread(target=reset_boards, daemon=True).start()
path = root + '/tmp/klippy_uds'
if os.path.exists(path):
    os.unlink(path)
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(path)
server.listen(5)
while True:
    conn, _ = server.accept()
    data = b''
    while not data.endswith(b'\x03'):
        more = conn.recv(4096)
        if not more:
            break
        data += more
    if not data:
        continue
    req = json.loads(data[:-1])
    with open(root + '/stock.json') as f:
        st = json.load(f)
    result = {}
    if req['method'] == 'info':
        result = {'state': 'startup' if self_reset else st['state'],
                  'state_message': ''}
    elif req['method'] == 'gcode/firmware_restart':
        with open(root + '/events', 'a') as f:
            f.write('firmware_restart\n')
    elif req['method'] == 'objects/query':
        have = {'print_stats': {'state': st['print']},
                'virtual_sdcard': {'is_active': st['print'] == 'printing'},
                'pause_resume': {'is_paused': st['print'] == 'paused'},
                'heaters': {'available_heaters': list(st['targets'])}}
        for name, target in st['targets'].items():
            have[name] = {'target': target}
        result = {'status': {k: have[k] for k in req['params']['objects']}}
    conn.sendall(json.dumps({'id': req['id'], 'result': result}).encode()
                 + b'\x03')
    conn.close()
'''

# The new Klipper for tests that need no fake boards: same API, state in
# new.json
NEW_KLIPPY = (STOCK_KLIPPY
              .replace("root = sys.argv[1]", "root = os.environ['HI_ROOT']")
              .replace("/stock.json", "/new.json"))

STOCK_INIT = r'''#!/bin/sh /etc/rc.common
START=55
start() {
    echo "start stock" >> "$HI_ROOT/events"
    "$HI_ROOT/usr/share/klippy-env/bin/python" \
        "$HI_ROOT/usr/share/klipper/klippy/klippy.py" "$HI_ROOT" \
        >/dev/null 2>&1 &
    echo $! > "$HI_ROOT/tmp/stock.pid"
}
stop() {
    echo "stop stock" >> "$HI_ROOT/events"
    [ -f "$HI_ROOT/tmp/stock.pid" ] && kill "$(cat "$HI_ROOT/tmp/stock.pid")"
    rm -f "$HI_ROOT/tmp/stock.pid"
}
'''

# Stand-in for OpenWrt's /etc/rc.common, with just enough of procd
RC_COMMON = r'''
script=$1
action=$2
pidfile="$HI_ROOT/tmp/$(basename "$script").pid"
procd_open_instance() { :; }
procd_set_param() {
    [ "$1" = command ] || return 0
    shift
    CMD="$*"
}
# OpenWrt's default, which an init script may replace
restart() { stop; start; }
procd_close_instance() {
    echo "start new" >> "$HI_ROOT/events"
    $CMD >/dev/null 2>&1 &
    echo $! > "$pidfile"
}
. "$script"
case $action in
    start) if [ -n "${USE_PROCD:-}" ]; then start_service; else start; fi ;;
    restart)
        if [ -n "${USE_PROCD:-}" ]; then
            sh "$HI_ROOT/etc/rc.common" "$script" stop
            sh "$HI_ROOT/etc/rc.common" "$script" start
        else
            restart
        fi ;;
    stop)
        if [ -n "${USE_PROCD:-}" ]; then
            echo "stop new" >> "$HI_ROOT/events"
            [ -f "$pidfile" ] && kill "$(cat "$pidfile")"
            rm -f "$pidfile"
        else
            stop
        fi ;;
esac
'''

# Stand-ins for mount -o bind and umount of one file: the mount point gets the
# file's content until umount, and $HI_ROOT/proc/mounts lists it
MOUNT = r'''
import os, shutil, sys
root = os.environ['HI_ROOT']
mounts = root + '/proc/mounts'
lines = open(mounts).read().splitlines() if os.path.exists(mounts) else []
if os.path.basename(sys.argv[0]) == 'mount':
    assert sys.argv[1:3] == ['-o', 'bind'], sys.argv
    src, dst = sys.argv[3:5]
    assert os.path.isfile(src) and os.path.isfile(dst)
    shutil.copyfile(dst, '%s/proc/under.%d' % (root, len(lines)))
    shutil.copyfile(src, dst)
    lines.append('udisk %s ext4 rw 0 0' % dst)
else:
    dst = sys.argv[1]
    at = [i for i, l in enumerate(lines) if l.split()[1] == dst]
    if not at:
        sys.exit(1)
    shutil.copyfile('%s/proc/under.%d' % (root, at[-1]), dst)
    del lines[at[-1]]
with open(mounts, 'w') as f:
    f.write(''.join(l + '\n' for l in lines))
'''

MCU_UTIL = r'''
import json, os, sys, time
root = os.environ['HI_ROOT']
assert sys.argv[1] == '-i'
port, flags = sys.argv[2][len(root):], sys.argv[3:]
with open(root + '/events', 'a') as f:
    f.write('mcu_util %s %s\n' % (port, ' '.join(flags)))
with open(root + '/mcu.json') as f:
    what = json.load(f).get(port + ' ' + flags[0])
if what == 'hang':
    time.sleep(60)
sys.exit(1 if what == 'fail' else 0)
'''

# Stand-ins for the Hi's pidof and killall that only see the copy's programs
PROCESSES = r'''
import os, signal, sys
root = os.environ['HI_ROOT']
args = sys.argv[1:]
sig = signal.SIGKILL if '-9' in args else signal.SIGTERM
name = args[-1]
found = []
for pid in filter(str.isdigit, os.listdir('/proc')):
    try:
        with open('/proc/%s/cmdline' % pid, 'rb') as f:
            cmd = f.read().split(b'\0')
        with open('/proc/%s/environ' % pid, 'rb') as f:
            ours = ('HI_ROOT=' + root).encode() in f.read().split(b'\0')
    except OSError:
        continue
    if ours and any(os.path.basename(c.decode(errors='replace')) == name
                    for c in cmd[:2]):
        found.append(int(pid))
if os.path.basename(sys.argv[0]) == 'pidof':
    print(' '.join(map(str, found)))
else:
    for pid in found:
        os.kill(pid, sig)
sys.exit(not found)
'''

# Creality's screen: Monitor starts display-server again, and display-server
# ignores a normal stop, as on a Hi right after a power-on
MONITOR = '''#!/bin/sh
while :; do
    "$HI_ROOT/usr/bin/display-server"
    sleep 0.2
done
'''
DISPLAY_SERVER = '''#!/bin/sh
trap '' TERM
while :; do sleep 0.2; done
'''
HELIX = '''#!/bin/sh
echo "$@" >> "$HI_ROOT/helix_started"
[ -f "$HI_ROOT/helix_crashes" ] && exit 1
while :; do sleep 0.2; done
'''

GOOD_RESTART = ['firmware_restart', 'stop stock',
                'mcu_util /dev/ttyS2 -c', 'mcu_util /dev/ttyS4 -c',
                'mcu_util /dev/ttyS3 -c', 'mcu_util /dev/ttyS2 -s',
                'mcu_util /dev/ttyS4 -s', 'mcu_util /dev/ttyS3 -s']


_C_HELPER = []


def host_c_helper():
    """c_helper.so for the computer running the tests."""
    src = REPO / 'klipper' / 'klippy' / 'chelper'
    if not _C_HELPER:
        # A new folder each run, so an old build is never reused
        out = pathlib.Path(tempfile.mkdtemp(prefix='chelper_')) / 'c_helper.so'
        subprocess.check_call(
            'gcc -O2 -shared -fPIC -o %s *.c -lm -lpthread' % (out,),
            shell=True, cwd=str(src))
        atexit.register(shutil.rmtree, str(out.parent), True)
        _C_HELPER.append(out)
    return _C_HELPER[0]


class HiCopy:
    def __init__(self):
        # Short: unix socket paths are limited to about 100 characters
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='hi_'))
        self.root = self.tmp / 'root'
        r = self.root
        for d in ('etc/init.d', 'etc/rc.d', 'usr/bin', 'tmp', 'dev', 'proc',
                  'usr/share/klipper/klippy', 'usr/share/klippy-env/bin',
                  'usr/share/moonraker', 'mnt/UDISK/printer_data/logs',
                  'mnt/UDISK/printer_data/config'):
            (r / d).mkdir(parents=True)
        self.script('etc/rc.common', RC_COMMON)
        self.script('etc/init.d/klipper', STOCK_INIT)
        self.script('etc/init.d/mcu_update', '#!/bin/sh\n# boards\n')
        os.symlink('../init.d/klipper', str(r / 'etc/rc.d/S55klipper'))
        os.symlink('../init.d/mcu_update', str(r / 'etc/rc.d/S13mcu_update'))
        self.script('usr/share/klipper/klippy/klippy.py', STOCK_KLIPPY)
        self.script('usr/share/moonraker/moonraker.conf', '[server]\n')
        self.script('mnt/UDISK/printer_data/config/printer.cfg', '# stock\n')
        self.script('usr/share/klippy-env/bin/python',
                    '#!/bin/sh\nexec %s "$@"\n' % (sys.executable,))
        self.script('usr/bin/mcu_util',
                    '#!%s\n%s' % (sys.executable, MCU_UTIL))
        self.script('usr/bin/Monitor', MONITOR)
        self.script('usr/bin/display-server', DISPLAY_SERVER)
        self.stock(state='ready')
        self.boards()
        self.mcu({})
        (r / 'events').write_text('')
        self.package = self.tmp / 'package'
        skip = shutil.ignore_patterns('__pycache__', '*.so', '*.o')
        shutil.copytree(str(REPO / 'klipper'), str(self.package / 'klipper'),
                        ignore=skip)
        shutil.copytree(str(REPO / 'install'), str(self.package / 'tools'),
                        ignore=skip)
        (self.package / 'config').mkdir()
        cfg = (REPO / 'install' / 'connect_test.cfg').read_text()
        (self.package / 'config' / 'printer.cfg').write_text(
            cfg.replace('serial: /dev/', 'serial: %s/dev/' % (r,)))
        (self.package / 'lib').mkdir()
        shutil.copy(str(host_c_helper()),
                    str(self.package / 'lib' / 'c_helper-softfp.so'))
        bin_dir = self.tmp / 'bin'
        bin_dir.mkdir()
        for name in ('mount', 'umount'):
            p = bin_dir / name
            p.write_text('#!%s\n%s' % (sys.executable, MOUNT))
            p.chmod(0o755)
        for name in ('pidof', 'killall'):
            p = bin_dir / name
            p.write_text('#!%s\n%s' % (sys.executable, PROCESSES))
            p.chmod(0o755)
        # The Hi's shell is BusyBox's, and it differs from this computer's
        busybox = shutil.which('busybox')
        if busybox:
            os.symlink(busybox, str(bin_dir / 'sh'))
        self.env = dict(os.environ, HI_ROOT=str(r), HI_SETTLE_TIMEOUT='3',
                        HI_READY_TIMEOUT='30', HI_MCU_UTIL_TIMEOUT='3',
                        HI_SCREEN_STAYS='2', HI_SCREEN_TIMEOUT='20',
                        PATH='%s:%s' % (bin_dir, os.environ['PATH']))
        self.env.pop('MCU_UTIL', None)

    def script(self, path, text):
        p = self.root / path
        p.write_text(text)
        p.chmod(0o755)

    def stock(self, state='ready', printing='standby', targets=None):
        (self.root / 'stock.json').write_text(json.dumps(
            {'state': state, 'print': printing,
             'targets': targets or {'extruder': 0, 'heater_bed': 0}}))

    def new(self, state='ready', printing='standby', targets=None):
        """Swap the installed new Klipper for a stand-in, with this state."""
        (self.root / 'new.json').write_text(json.dumps(
            {'state': state, 'print': printing,
             'targets': targets or {'extruder': 0, 'heater_bed': 0}}))
        self.script('mnt/UDISK/klipper-hi/klipper/klippy/klippy.py',
                    NEW_KLIPPY)

    def new_in_package(self):
        """The same stand-in, but before it is installed."""
        (self.root / 'new.json').write_text(json.dumps(
            {'state': 'ready', 'print': 'standby',
             'targets': {'extruder': 0, 'heater_bed': 0}}))
        (self.package / 'klipper/klippy/klippy.py').write_text(NEW_KLIPPY)

    def screen_in_package(self):
        """A stand-in for HelixScreen in the package."""
        (self.package / 'screen/bin').mkdir(parents=True)
        path = self.package / 'screen/bin/helix-screen'
        path.write_text(HELIX)
        path.chmod(0o755)

    def creality_screen(self):
        subprocess.Popen([str(self.root / 'usr/bin/Monitor')], env=self.env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def on_screen(self):
        """Which of the touchscreen's programs run."""
        return [name for name in ('Monitor', 'display-server', 'helix-screen')
                if subprocess.run(['pidof', name], env=self.env,
                                  stdout=subprocess.DEVNULL).returncode == 0]

    def boot_new(self):
        """What a power cycle with the new Klipper set to boot leaves."""
        subprocess.check_call(
            ['sh', str(self.root / 'etc/rc.common'),
             str(self.root / 'etc/init.d/klipper_hi'), 'start'],
            env=self.env)
        end = time.monotonic() + 10
        while not (self.root / 'tmp/klippy_uds').exists():
            assert time.monotonic() < end
            time.sleep(0.05)
        self.clear_events()

    def run_init(self, name, action):
        subprocess.check_call(
            ['sh', str(self.root / 'etc/rc.common'),
             str(self.root / 'etc/init.d' / name), action], env=self.env)

    def boards(self, **versions):
        """Stock's log with a "Loaded MCU" line per board (Hi log format).
        Tested versions unless named; None leaves a board out."""
        sys.path.insert(0, str(REPO / 'install'))
        import hi_switch
        have = dict(hi_switch.TESTED_BOARDS, **versions)
        lines = ["[INFO] 2026-12-25 08:24:16,960 [root] [mcu:_mcu_identify:895]"
                 " Loaded MCU '%s' 117 commands (%s / gcc: 9.2.1)\n"
                 % (name, version)
                 for name, version in sorted(have.items()) if version]
        (self.root / 'mnt/UDISK/printer_data/logs/klippy.log').write_text(
            ''.join(lines))

    def mcu(self, behaviour):
        (self.root / 'mcu.json').write_text(json.dumps(behaviour))

    def self_reset(self):
        """The next stock start finds a different board setup."""
        (self.root / 'self_reset').write_text('')

    def events(self):
        return (self.root / 'events').read_text().splitlines()

    def clear_events(self):
        (self.root / 'events').write_text('')

    def command(self, name, *args):
        tools = self.package / 'tools'
        if name != 'install':
            tools = self.root / 'mnt/UDISK/klipper-hi/tools'
            if not tools.exists():
                tools = self.package / 'tools'
        return ['sh', str(tools / (name + '.sh'))] + list(args)

    def run(self, name, *args):
        res = subprocess.run(self.command(name, *args), env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=200)
        return res.returncode, res.stdout.decode(errors='replace')

    def boot_stock(self):
        """What a power cycle with stock set to boot would leave running."""
        subprocess.check_call(
            ['sh', str(self.root / 'etc/rc.common'),
             str(self.root / 'etc/init.d/klipper'), 'start'], env=self.env)
        end = time.monotonic() + 10
        while not (self.root / 'tmp/klippy_uds').exists():
            assert time.monotonic() < end
            time.sleep(0.05)
        self.clear_events()

    def running(self, part):
        found = []
        for pid in os.listdir('/proc'):
            try:
                with open('/proc/%s/cmdline' % pid, 'rb') as f:
                    args = f.read().split(b'\0')
            except OSError:
                continue
            if str(self.root / part).encode() in args[1:3]:
                found.append(int(pid))
        return found

    def stock_running(self):
        return self.running('usr/share/klipper/klippy/klippy.py')

    def new_running(self):
        return self.running('mnt/UDISK/klipper-hi/klipper/klippy/klippy.py')

    def stock_snapshot(self):
        """Every file a stock Hi has, with content or link target."""
        out = {}
        for top in ('etc', 'usr', 'mnt/UDISK/printer_data/config'):
            for d, dirs, files in os.walk(str(self.root / top)):
                for n in files + dirs:
                    p = os.path.join(d, n)
                    if os.path.islink(p):
                        out[p] = 'link:' + os.readlink(p)
                    elif os.path.isfile(p):
                        with open(p, 'rb') as f:
                            out[p] = f.read()
        return out

    def close(self):
        for pid in self.stock_running() + self.new_running():
            os.kill(pid, 9)
        for name in ('screen.sh', 'Monitor', 'display-server',
                     'helix-screen'):
            subprocess.run(['killall', '-9', name], env=self.env)
        shutil.rmtree(str(self.tmp), ignore_errors=True)
