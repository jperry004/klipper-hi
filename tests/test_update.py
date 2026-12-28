# install/make_update.py and update.py: update the new Klipper while it runs on
# the live fake Hi. Slow: set FAKE_HI_SKIP_LIVE=1 to skip it.
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "fake_hi"),
                str(ROOT / "install")]

import hi_switch  # noqa: E402
import make_update  # noqa: E402
from fakehi import machine  # noqa: E402
from fakehi.config import Config, copy_for_fake  # noqa: E402
from fakehi.hi import FakeHi  # noqa: E402
from fakehi.scenarios import Scenario  # noqa: E402
from test_switch_hi_copy import GOOD_RESTART, HiCopy  # noqa: E402

SAVED = """
#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [hi_z_align]
#*# top_position = 296.000
"""


@unittest.skipIf(os.environ.get('FAKE_HI_SKIP_LIVE') == '1',
                 "FAKE_HI_SKIP_LIVE=1")
class UpdateTest(unittest.TestCase):
    def test_update_keeps_the_calibration(self):
        hi = HiCopy()
        self.addCleanup(hi.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = hi.root / "mnt/UDISK/klipper-hi"
        gcodes = hi.root / "mnt/UDISK/printer_data/gcodes"
        gcodes.mkdir(parents=True)
        # The config, with this copy's paths and the fake's ports
        folder = pathlib.Path(tmp.name, "config")
        shutil.copytree(str(ROOT / "config"), str(folder))
        cfg = folder / "printer.cfg"
        cfg.write_text(cfg.read_text().replace(
            "/mnt/UDISK/klipper-hi/hi_z", str(base / "hi_z")).replace(
            "/mnt/UDISK/printer_data/gcodes", str(gcodes)))
        for patch in (mock.patch.object(machine, 'Z_TOP', 296.),
                      mock.patch.dict(os.environ, HI_ROOT=str(hi.root))):
            patch.start()
            self.addCleanup(patch.stop)
        fake = FakeHi(Config(str(cfg)), Scenario('normal'),
                      str(ROOT / "board_lists"))
        work = pathlib.Path(tmp.name, "files")
        work.mkdir()
        copy_for_fake(str(cfg), str(work), fake.ports(), fake.bus.port)
        fake.start()
        self.addCleanup(fake.stop)
        # Install it, calibrated, with an older macro file, and start it
        code, out = hi.run('install')
        self.assertEqual(code, 0, out)
        # As installed before 2026-12-28: a link in Fluidd's folder
        real = hi.root / "mnt/UDISK/printer_data/config/klipper-hi"
        (base / "config").unlink()
        shutil.rmtree(str(real))
        real.symlink_to(base / "config")
        shutil.copytree(str(work / "config"), str(base / "config"))
        with open(str(base / "config/printer.cfg"), 'a') as f:
            f.write(SAVED)
        with open(str(base / "config/macros.cfg"), 'a') as f:
            f.write("\n[gcode_macro OLD_ONE]\ngcode:\n")
        # This printer's own choice, which an update keeps
        options = base / "config/options.cfg"
        mine = options.read_text().replace(
            "cancel_pauses_first: 1", "cancel_pauses_first: 0")
        self.assertNotEqual(mine, options.read_text())
        options.write_text(mine)
        hi.boot_stock()
        hi.env.update(HI_SETTLE_TIMEOUT='30', HI_READY_TIMEOUT='60')
        code, out = hi.run('switch', 'new', '--board-restart')
        self.assertEqual(code, 0, out)
        events = hi.events()

        def update():
            # As it comes through "type FILE | ssh": Windows line ends
            text = make_update.make(["config/macros.cfg", "config/options.cfg",
                                     "config/printer.cfg"], str(work))
            run = subprocess.run(
                [str(hi.root / "usr/share/klippy-env/bin/python"), "-"],
                input=text.replace("\n", "\r\n").encode(), env=dict(
                    hi.env, HI_ROOT=str(hi.root)), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT)
            return run.returncode, run.stdout.decode()
        code, out = update()
        self.assertEqual(code, 0, out)
        self.assertIn("UPDATED", out)
        self.assertIn("296.000 mm (calibrated)", out)
        self.assertIn("Kept this printer's config/options.cfg", out)
        self.assertEqual(options.read_text(), mine)
        self.assertNotIn("OLD_ONE", (base / "config/macros.cfg").read_text())
        old = list(base.glob("before-update-*/config/macros.cfg"))
        self.assertEqual(len(old), 1)
        self.assertIn("OLD_ONE", old[0].read_text())
        # Now the real files are in Fluidd's folder
        self.assertFalse(real.is_symlink())
        self.assertTrue((real / "printer.cfg").exists())
        self.assertEqual(os.readlink(str(base / "config")), str(real))
        # Klipper was restarted, the boards were not
        self.assertEqual(hi.events()[len(events):], ['stop new', 'start new'])
        # A broken update can be followed by a good one
        macros = work / "config/macros.cfg"
        good = macros.read_text()
        macros.write_text(good + "\n[no_such_part]\n")
        code, out = update()
        self.assertEqual(code, 1, out)
        self.assertIn("It is not ready (error)", out)
        macros.write_text(good)
        code, out = update()
        self.assertEqual(code, 0, out)
        self.assertIn("296.000 mm (calibrated)", out)
        # The fake's boards forget everything at a board restart
        done = threading.Event()
        self.addCleanup(done.set)

        def boards_restart():
            while not done.wait(.05):
                if hi.events()[-1:] == ["mcu_util /dev/ttyS3 -s"]:
                    for board in fake.boards.values():
                        board.power_on()
                    time.sleep(1.)
        threading.Thread(target=boards_restart, daemon=True).start()
        sock = str(hi.root / "tmp/klippy_uds")
        board_restart = ['stop new', 'start stock'] + GOOD_RESTART + [
            'start new']
        # Settings that use another pin: the update restarts the boards
        printer_cfg = work / "config/printer.cfg"
        printer_cfg.write_text(printer_cfg.read_text().replace(
            "[hi_restart]", "[output_pin more]\npin: nozzle_mcu:PB1\n\n"
            "[hi_restart]"))
        hi.clear_events()
        code, out = update()
        self.assertEqual(code, 0, out)
        self.assertIn("The boards have to restart too", out)
        self.assertIn("296.000 mm (calibrated)", out)
        self.assertEqual(hi.events(), ['stop new', 'start new']
                         + board_restart)
        # Fluidd's Firmware Restart button: the board restart, first from a
        # running Klipper, then from a stopped one
        for stop in (False, True):
            if stop:
                hi_switch.api(sock, 'emergency_stop')
                self.assertEqual(hi_switch.wait_state(sock, ('shutdown',), 20.),
                                 'shutdown')
            hi.clear_events()
            hi_switch.api(sock, 'gcode/firmware_restart')
            end = time.monotonic() + 90.
            while time.monotonic() < end and not (
                    'start new' in hi.events()
                    and hi_switch.klipper_state(sock) == 'ready'):
                time.sleep(.5)
            log = (base / "logs/switch.log").read_text()
            self.assertEqual(hi_switch.klipper_state(sock), 'ready', log)
            self.assertEqual(hi.events(), board_restart, log)
        self.assertEqual(fake.traffic.broken_rules, [])


if __name__ == '__main__':
    unittest.main()
