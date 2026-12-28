#!/usr/bin/env python3
# A Hi without a printer: starts the new Klipper on the live fake and leaves
# it running, so Moonraker, Fluidd or HelixScreen can be used with it.
#
#   python3 fake_hi/serve.py FOLDER [--scenario normal] [--soak 300]
#
# FOLDER becomes a printer_data folder: config/ (with a moonraker.conf and the
# running Klipper settings in klipper-hi/), gcodes/ and logs/. Stop with
# Ctrl-C. See fake_hi/README.md for what to start next to it.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import argparse
import json
import os
import shutil
import signal
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from fakehi.config import Config, copy_for_fake  # noqa: E402
from fakehi.hi import FakeHi  # noqa: E402
from fakehi.klipper_api import Klippy  # noqa: E402
from fakehi.scenarios import SCENARIOS, Scenario  # noqa: E402

MOONRAKER = """[server]
host: 127.0.0.1
port: 7125
klippy_uds_address: %s
[machine]
provider: none
validate_service: False
validate_config: False
[authorization]
trusted_clients:
  127.0.0.0/8
cors_domains:
  *
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('folder')
    ap.add_argument('--scenario', default='normal', choices=sorted(SCENARIOS))
    ap.add_argument('--soak', type=int, default=10,
                    help="seconds of bed soak (the printer: 300)")
    args = ap.parse_args()
    data = os.path.abspath(args.folder)
    for name in ('config', 'gcodes', 'logs'):
        os.makedirs(os.path.join(data, name), exist_ok=True)
    tmp = tempfile.TemporaryDirectory()
    source = tmp.name + '/config'
    shutil.copytree(ROOT + '/config', source)
    cfg = source + '/printer.cfg'
    with open(cfg) as f:
        text = f.read()
    for old, new in (
            ('/mnt/UDISK/printer_data', data),
            ('/mnt/UDISK/klipper-hi/hi_z', data + '/hi_z'),
            ('/mnt/UDISK/creality/userdata/config', data),
            # The fake's nozzle is clean and its top switches are at 310
            ('\nz_offset: 0.10\n', '\nz_offset: 0\n'),
            ('[hi_z_align]\n', '[hi_z_align]\ntop_position: 310\n'),
            ('soak_time: 300', 'soak_time: %d' % (args.soak,))):
        assert old in text, old
        text = text.replace(old, new)
    with open(cfg, 'w') as f:
        f.write(text)
    # Stock's record_z_pos: the fake starts at 150
    with open(data + '/hi_z_pos.json', 'w') as f:
        json.dump({'z_pos': 150.}, f)
    hi = FakeHi(Config(cfg), Scenario(args.scenario), ROOT + '/board_lists')
    work = tmp.name + '/work'
    os.mkdir(work)
    copy = copy_for_fake(cfg, work, hi.ports(), hi.bus.port)
    link = data + '/config/klipper-hi'
    if os.path.islink(link):
        os.unlink(link)
    os.symlink(os.path.dirname(copy), link)
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    hi.start()
    klippy = Klippy(link + '/printer.cfg', work)
    try:
        klippy.connect(60.)
        state, message = klippy.wait_ready(60.)
        with open(data + '/config/moonraker.conf', 'w') as f:
            f.write(MOONRAKER % (klippy.sock_path,))
        print("Klipper is %s. Start Moonraker with: -d %s" % (state, data),
              flush=True)
        if state != 'ready':
            sys.exit(message)
        hi.machine.gcode_started = time.monotonic()
        told = 0
        while klippy.proc.poll() is None:
            time.sleep(1.)
            broken = hi.traffic.broken_rules
            for rule in broken[told:]:
                print("BROKEN RULE: %s" % (rule,), flush=True)
            told = len(broken)
    except KeyboardInterrupt:
        pass
    finally:
        klippy.close()
        hi.stop()
        os.unlink(link)
        tmp.cleanup()


if __name__ == '__main__':
    main()
