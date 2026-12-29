# The installer and the CFS box: cfs.cfg is turned on when stock's log shows
# a box, and gets stock's cutter position. On a copy of a Hi's files.
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import test_switch  # noqa: E402
from test_switch import STOCK_SAVED  # noqa: E402
from test_switch_hi_copy import REPO  # noqa: E402
import hi_switch  # noqa: E402

# A line stock writes only when a box answers (Hi log, cfs_change.txt)
BOX_LINE = ("[INFO] 2026-12-24 09:12:00,100 [root] [box_wrapper:x:1]"
            " measuring_wheel = -179242\n")
INCLUDE = "[include cfs.cfg]"


class CfsInstallTest(unittest.TestCase):
    setUp = test_switch.SwitchTest.setUp
    only_handshake_and_start = test_switch.SwitchTest.only_handshake_and_start
    ok = test_switch.SwitchTest.ok

    def package_with_cfs(self):
        config = self.hi.package / 'config'
        shutil.copy(str(REPO / 'config' / 'cfs.cfg'), str(config))
        cfg = config / 'printer.cfg'
        cfg.write_text(cfg.read_text() + "\n#" + INCLUDE + "\n")

    def installed(self, name):
        return (self.hi.root / 'mnt/UDISK/printer_data/config/klipper-hi'
                / name).read_text()

    def test_a_box_in_stocks_log_turns_it_on(self):
        self.package_with_cfs()
        (self.hi.root / 'mnt/UDISK/printer_data/config/printer.cfg'
         ).write_text(STOCK_SAVED)
        self.hi.boards()
        log = self.hi.root / 'mnt/UDISK/printer_data/logs/klippy.log'
        log.write_text(log.read_text() + BOX_LINE)
        out = self.ok('install')
        self.assertIn("CFS box seen in stock's log", out)
        self.assertIn("[box] cut_pos_x = 279.60", out)
        cfg = self.installed('printer.cfg')
        lines = cfg.split('\n')
        self.assertIn(INCLUDE, lines)
        self.assertNotIn('#' + INCLUDE, lines)
        # Before the SAVE_CONFIG block
        self.assertLess(cfg.index(INCLUDE), cfg.index('#*# <----'))
        self.assertIn("variable_cut_x: 279.60\n", self.installed('cfs.cfg'))

    def test_no_box_leaves_it_off(self):
        self.package_with_cfs()
        self.hi.boards()
        out = self.ok('install')
        self.assertIn("No CFS box", out)
        self.assertIn('#' + INCLUDE, self.installed('printer.cfg').split('\n'))
        self.assertIn("variable_cut_x: 0\n", self.installed('cfs.cfg'))


class SetupCfsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp))
        self.config = self.tmp / 'config'
        self.config.mkdir()
        shutil.copy(str(REPO / 'config' / 'cfs.cfg'), str(self.config))
        (self.config / 'printer.cfg').write_text(
            "[printer]\n\n#" + INCLUDE + "\n" + hi_switch.SAVE_HEADER
            + "#*# [hi_z_align]\n#*# top_position = 304.18\n")
        for name, value in (('STOCK_LOG', self.tmp / 'klippy.log'),
                            ('STOCK_CONFIG', self.tmp / 'stock.cfg')):
            patcher = mock.patch.object(hi_switch, name, str(value))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_an_update_keeps_it_on_and_keeps_cut_x(self):
        # No box in today's log, no position in stock's settings
        done = hi_switch.setup_cfs(str(self.config), was_on=True,
                                   old_cut=279.1)
        self.assertEqual(done[0], hi_switch.CFS_ON)
        self.assertIn("Kept this printer's cut_x 279.10", done[1])
        cfg = (self.config / 'printer.cfg').read_text()
        self.assertIn("\n" + INCLUDE + "\n", cfg)
        self.assertIn("top_position = 304.18", cfg)
        # Twice changes nothing
        self.assertEqual(hi_switch.setup_cfs(str(self.config), True), [])
        self.assertEqual((self.config / 'printer.cfg').read_text(), cfg)

    def test_a_cut_position_past_280_is_not_taken(self):
        (self.tmp / 'klippy.log').write_text(BOX_LINE)
        (self.tmp / 'stock.cfg').write_text(
            STOCK_SAVED.replace("279.60", "283.50"))
        done = hi_switch.setup_cfs(str(self.config))
        self.assertIn("won't cut", done[1])
        self.assertIn("variable_cut_x: 0\n",
                      (self.config / 'cfs.cfg').read_text())


if __name__ == '__main__':
    unittest.main()
