#!/usr/bin/env python3
# Hi computer check (SPEC section 4C and section 7 check 7): start the new
# Klipper on an emulated copy of the Hi's system (ARM, Python 3.9.12,
# glibc 2.29) against the live fake Hi, and prove it starts. It says
# nothing about speed: qemu is much slower than the Hi.
#
#   sudo fake_hi/hi_computer/make_rootfs.sh /srv/hi-root     (once)
#   sudo python3 fake_hi/hi_computer/check.py --root /srv/hi-root
#
# The fake boards run on this computer; only klippy runs in the emulated
# system, from a copy of klipper/ (so its compiled ARM helper never mixes
# with this computer's). Needs root for chroot and bind mounts.
# Exit 0 when klippy got to "ready" there and the test file passed.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_HI = os.path.dirname(HERE)
REPO = os.path.dirname(FAKE_HI)
sys.path.insert(0, FAKE_HI)

from fakehi.live import run  # noqa: E402

PYTHON = '/opt/python3.9/bin/python3.9'
COPY = '/opt/klipper-hi/klipper'
# Hi file (HARDWARE.md)
WANT = {'machine': 'armv7l', 'glibc': '2.29', 'python': '3.9.12'}


def in_root(root, args):
    out = subprocess.run(['chroot', root] + args, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=300)
    return out.stdout.decode(errors='replace').strip()


def mount(root, path):
    target = os.path.join(root, path.lstrip('/'))
    os.makedirs(target, exist_ok=True)
    with open('/proc/mounts') as f:
        if any(line.split()[1] == target for line in f):
            return
    subprocess.check_call(['mount', '--bind', path, target])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', required=True,
                    help="emulated Hi system made by make_rootfs.sh")
    ap.add_argument('--config',
                    default=os.path.join(FAKE_HI, 'samples',
                                         'test_printer.cfg'))
    ap.add_argument('--gcode',
                    default=os.path.join(FAKE_HI, 'samples', 'home_z.gc'))
    ap.add_argument('--report', help="write the result here (JSON)")
    args = ap.parse_args()
    root = os.path.abspath(args.root)

    info = json.loads(in_root(root, [PYTHON, '-c', (
        "import json, platform, sys;"
        "print(json.dumps({'machine': platform.machine(),"
        " 'glibc': platform.libc_ver()[1],"
        " 'python': platform.python_version()}))")]).splitlines()[-1])
    print("emulated system:", info)
    ok_system = all(info.get(k) == v for k, v in WANT.items())
    if not ok_system:
        print("FAIL: not the Hi's system, want %s" % (WANT,))

    # Fresh copy of klipper/ inside the emulated system
    dst = os.path.join(root, COPY.lstrip('/'))
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(os.path.join(REPO, 'klipper'), dst,
                    ignore=shutil.ignore_patterns('*.so', '*.o',
                                                  '__pycache__'))
    for path in ('/dev', '/dev/pts', '/proc', '/tmp'):
        mount(root, path)

    work = tempfile.mkdtemp(prefix='fake_hi_hicheck_', dir='/tmp')
    result = {}
    report, _ = run('normal', args.config, args.gcode, workdir=work,
                    keep=True, ready_timeout=900., timeout=900.,
                    klippy_cmd=['chroot', root, PYTHON,
                                COPY + '/klippy/klippy.py'],
                    result=result)
    started = result.get('klippy_state') == 'ready'
    out = {'system': info, 'system_matches_hi': ok_system,
           'klippy_started': started, 'test_file': report}
    print(json.dumps(out, indent=2))
    log = os.path.join(work, 'klippy.log')
    if os.path.exists(log):
        with open(log) as f:
            lines = f.read().splitlines()
        for line in lines:
            if line.startswith(('Python:', 'Start printer', 'Build file')):
                print("klippy.log:", line[:200])
    if args.report:
        with open(args.report, 'w') as f:
            json.dump(out, f, indent=2)
    shutil.rmtree(work, ignore_errors=True)
    sys.exit(0 if ok_system and started and report['passed'] else 1)


if __name__ == '__main__':
    main()
