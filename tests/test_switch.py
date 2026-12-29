# Install, switch, undo and the board restart rules, on a pretend copy of
# the Hi's files. No printer and no fake boards needed.
# Run from the repo root: python3 -m unittest discover tests
import io
import os
import struct
import subprocess
import sys
import tarfile
import time
import unittest
from unittest import mock

from test_switch_hi_copy import GOOD_RESTART, REPO, STOCK_INIT, HiCopy

sys.path.insert(0, str(REPO / 'install'))
sys.path.insert(0, str(REPO / 'klipper' / 'klippy'))
import configfile  # noqa: E402
import hi_switch  # noqa: E402
import make_installer  # noqa: E402
import make_update  # noqa: E402
import screen_on  # noqa: E402

# Stock's saved settings on a Hi (shape of hi_data/config/printer.cfg, with
# a nozzle PID like one of the owner's printers has)
STOCK_SAVED = """[printer]
kinematics: cartesian

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [heater_bed]
#*# max_power = 0.750000
#*#
#*# [box]
#*# cut_pos_x = 279.60
#*#
#*# [extruder]
#*# control = pid
#*# pid_kp = 24.100
#*# pid_ki = 1.800
#*# pid_kd = 80.200
#*#
#*# [input_shaper]
#*# shaper_type_x = mzv
#*# shaper_freq_x = 44.8
#*# shaper_type_y = zv
#*# shaper_freq_y = 37.4
#*#
#*# [bed_mesh default]
#*# version = 1
#*# points =
#*# \t  0.238000, 0.055000
#*# \t  0.297000, 0.093000
#*# x_count = 2
"""


def saved(path):
    """The SAVE_CONFIG block of a config file, as Klipper reads it."""
    with open(path) as f:
        regular, block = configfile.ConfigAutoSave._find_autosave_data(
            None, f.read())
    import configparser
    parser = configparser.RawConfigParser()
    parser.read_string(block)
    return {s: dict(parser.items(s)) for s in parser.sections()}

POWER = "power cycle the printer"


class SwitchTest(unittest.TestCase):
    def setUp(self):
        self.hi = HiCopy()
        self.addCleanup(self.hi.close)
        self.addCleanup(self.only_handshake_and_start)
        self.before = self.hi.stock_snapshot()

    def only_handshake_and_start(self):
        for line in self.hi.events():
            if line.startswith('mcu_util'):
                self.assertIn(line.split()[2:], (['-c'], ['-s']), line)

    def ok(self, name, *args):
        code, out = self.hi.run(name, *args)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, name, *args):
        code, out = self.hi.run(name, *args)
        self.assertEqual(code, 1, out)
        return out

    def link(self, name):
        return os.path.islink(str(self.hi.root / 'etc/rc.d' / name))

    def test_install_new_stock_undo_leaves_stock_identical(self):
        self.ok('install')
        self.assertTrue(self.link('S55klipper'))
        self.assertFalse(self.link('S55klipper_hi'))
        for target in ('new', 'stock', 'new', 'stock'):
            out = self.ok('switch', target)
            self.assertIn(POWER, out.strip().splitlines()[-1])
            self.assertEqual(self.link('S55klipper'), target == 'stock')
            self.assertEqual(self.link('S55klipper_hi'), target == 'new')
            self.ok('switch', 'verify')
        out = self.ok('undo')
        self.assertIn(POWER, out.strip().splitlines()[-1])
        self.assertEqual(self.hi.stock_snapshot(), self.before)
        self.assertFalse((self.hi.root / 'mnt/UDISK/klipper-hi').exists())
        # Nothing was started, stopped or sent to the boards
        self.assertEqual(self.hi.events(), [])

    def test_install_takes_the_printers_own_values_and_places_the_config(self):
        (self.hi.root / 'mnt/UDISK/printer_data/config/printer.cfg'
         ).write_text(STOCK_SAVED)
        out = self.ok('install')
        self.assertIn("Taken from stock's settings: [input_shaper]"
                      " shaper_freq_x = 44.8", out)
        base = self.hi.root / 'mnt/UDISK/klipper-hi'
        self.assertEqual(saved(str(base / 'config/printer.cfg')), {
            'input_shaper': {'shaper_type_x': 'mzv', 'shaper_freq_x': '44.8',
                             'shaper_type_y': 'zv', 'shaper_freq_y': '37.4'},
            'extruder': {'control': 'pid', 'pid_kp': '24.100',
                         'pid_ki': '1.800', 'pid_kd': '80.200'},
            'heater_bed': {'max_power': '0.750000'}})
        # The real files are in Fluidd's folder: Moonraker follows links
        real = self.hi.root / 'mnt/UDISK/printer_data/config/klipper-hi'
        self.assertFalse(real.is_symlink())
        self.assertTrue((real / 'printer.cfg').exists())
        self.assertEqual(os.readlink(str(base / 'config')), str(real))
        self.assertTrue(os.access(str(base / 'tools/klipper_cover.sh'),
                                  os.X_OK))
        self.ok('undo')
        self.assertFalse(os.path.lexists(str(real)))
        # Settings of someone else are never overwritten
        real.mkdir()
        self.assertIn("is in the way", self.refused('install'))
        self.assertFalse(base.exists())

    def one_paste(self, *args):
        """Run make_installer's file as INSTALL.md does over SSH."""
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w:gz') as tar:
            tar.add(str(self.hi.package), 'klipper-hi-package')
        python = self.hi.root / 'usr/share/klippy-env/bin/python'
        path = self.hi.root / 'mnt/UDISK/install_hi.py'
        # Windows line ends
        path.write_bytes(make_installer.text(data.getvalue()
                                             ).replace('\n', '\r\n').encode())
        res = subprocess.run([str(python), str(path)] + list(args),
                             env=self.hi.env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=200)
        self.assertFalse(path.exists())
        self.assertFalse((self.hi.root
                          / 'mnt/UDISK/klipper-hi-package').exists())
        return res.returncode, res.stdout.decode()

    def test_one_paste_install(self):
        # A stand-in for the new Klipper: there are no boards here
        self.hi.new_in_package()
        self.hi.boot_stock()
        code, out = self.one_paste()
        self.assertEqual(code, 0, out)
        self.assertIn("New Klipper is ready.", out)
        self.assertIn("HI_SETUP", out.strip().splitlines()[-1])
        self.assertEqual(self.hi.events(), GOOD_RESTART + ['start new'])
        self.assertTrue(self.link('S55klipper_hi'))
        self.assertFalse(self.link('S55klipper'))
        # Again: it is there already
        code, out = self.one_paste()
        self.assertEqual(code, 1, out)
        self.assertIn("Already installed", out)

    def test_touchscreen(self):
        before = self.hi.stock_snapshot()
        self.hi.new_in_package()
        self.hi.screen_in_package()
        self.hi.boot_stock()
        self.hi.creality_screen()
        code, out = self.one_paste()
        self.assertEqual(code, 0, out)
        self.assertIn("HelixScreen is on the touchscreen.", out)
        self.assertEqual(self.hi.on_screen(), ['helix-screen'])
        self.assertTrue(self.link('S99klipper_hi_screen'))
        # Back to stock: Creality's screen again
        code, out = self.hi.run('switch', 'stock', '--board-restart')
        self.assertEqual(code, 0, out)
        time.sleep(1.)
        self.assertEqual(self.hi.on_screen(), ['Monitor', 'display-server'])
        self.assertFalse(self.link('S99klipper_hi_screen'))
        self.assertEqual(self.display_switched_on(), 1)
        code, out = self.hi.run('switch', 'verify')
        self.assertEqual(code, 0, out)
        code, out = self.hi.run('undo')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hi.stock_snapshot(), before)
        self.assertEqual(self.hi.on_screen(), ['Monitor', 'display-server'])

    def test_touchscreen_program_crashes(self):
        # The new Klipper stays, and Creality's screen comes back
        self.hi.new_in_package()
        self.hi.screen_in_package()
        (self.hi.root / 'helix_crashes').write_text('')
        self.hi.boot_stock()
        self.hi.creality_screen()
        code, out = self.one_paste()
        self.assertEqual(code, 0, out)
        self.assertIn("New Klipper is ready.", out)
        self.assertIn("HelixScreen did not stay on", out)
        time.sleep(1.)
        self.assertEqual(self.hi.on_screen(), ['Monitor', 'display-server'])
        self.assertGreaterEqual(self.display_switched_on(), 1)

    def display_switched_on(self):
        # screen_on.py ran. The copy has no display, so it says so
        log = self.hi.root / 'mnt/UDISK/printer_data/logs/helix_boot.log'
        return log.read_text().count('/dev/fb0: ')

    def test_display_on(self):
        # HelixScreen's sleep switches both off (Hi 6, 2026-12-29)
        calls = []
        real = screen_on.fcntl.ioctl
        screen_on.fcntl.ioctl = lambda f, *args: calls.append(args)
        self.addCleanup(setattr, screen_on.fcntl, 'ioctl', real)
        for name in ('fb0', 'disp'):
            (self.hi.root / 'dev' / name).write_text('')
        with mock.patch.dict(os.environ, HI_ROOT=str(self.hi.root)):
            screen_on.main()
        self.assertEqual(calls, [
            (0x4611, 0), (0x104, struct.pack('@4L', 0, 0, 0, 0)),
            (0x102, struct.pack('@4L', 0, 204, 0, 0))])

    def test_touchscreen_left_alone(self):
        for case in ('--no-screen', 'HelixScreen is there already'):
            with self.subTest(case):
                self.hi.close()
                self.hi = HiCopy()
                self.hi.new_in_package()
                self.hi.screen_in_package()
                self.hi.boot_stock()
                self.hi.creality_screen()
                args = [case]
                if case != '--no-screen':
                    self.hi.script('etc/init.d/helixscreen', '#!/bin/sh\n')
                    args = []
                code, out = self.one_paste(*args)
                self.assertEqual(code, 0, out)
                self.assertEqual("It stays as it is" in out, not args, out)
                self.assertEqual(self.hi.on_screen(),
                                 ['Monitor', 'display-server'])
                self.assertFalse(self.link('S99klipper_hi_screen'))

    def test_one_paste_install_not_in_a_print(self):
        self.hi.stock(printing='printing')
        self.hi.boot_stock()
        code, out = self.one_paste()
        self.assertEqual(code, 1, out)
        self.assertIn("a print is running", out)
        self.assertIn("Nothing was changed.", out)
        self.assertEqual(self.hi.stock_snapshot(), self.before)
        self.assertFalse((self.hi.root / 'mnt/UDISK/klipper-hi').exists())
        self.assertEqual(self.hi.events(), [])

    def test_untested_board_firmware_changes_nothing(self):
        self.hi.boards(nozzle_mcu='abcdef12')
        out = self.refused('install')
        self.assertIn("nozzle_mcu: abcdef12 (tested: 23f337b2)", out)
        self.assertIn("Nothing was changed.", out)
        self.assertIn("--untested-boards", out)
        self.assertNotIn("  mcu:", out)
        self.assertFalse((self.hi.root / 'mnt/UDISK/klipper-hi').exists())
        self.assertEqual(self.hi.stock_snapshot(), self.before)
        out = self.ok('install', '--untested-boards')
        self.assertIn("Going on anyway", out)
        self.assertTrue((self.hi.root / 'mnt/UDISK/klipper-hi').exists())

    def test_board_firmware_not_in_the_log(self):
        self.hi.boards(bed_mcu=None)
        out = self.refused('install')
        self.assertIn("bed_mcu: not found", out)
        self.assertIn("RESTART", out)
        self.assertFalse((self.hi.root / 'mnt/UDISK/klipper-hi').exists())

    def test_install_says_cfs_is_not_supported(self):
        out = self.ok('install')
        self.assertIn("CFS", out)
        self.assertIn("Board firmware: the tested versions.", out)

    def test_one_paste_install_untested_boards(self):
        self.hi.new_in_package()
        self.hi.boot_stock()
        self.hi.boards(mcu='0000000-other')
        code, out = self.one_paste()
        self.assertEqual(code, 1, out)
        self.assertIn("mcu: 0000000-other", out)
        self.assertEqual(self.hi.events(), [])
        self.assertFalse((self.hi.root / 'mnt/UDISK/klipper-hi').exists())
        code, out = self.one_paste('--untested-boards')
        self.assertEqual(code, 0, out)
        self.assertIn("New Klipper is ready.", out)

    def test_printer_values_only_where_ours_has_none(self):
        stock = self.hi.tmp / 'stock.cfg'
        stock.write_text(STOCK_SAVED)
        ours = self.hi.tmp / 'ours.cfg'
        ours.write_text("[printer]\n\n" + hi_switch.SAVE_HEADER
                        + "#*# [input_shaper]\n#*# shaper_freq_x = 51.0\n"
                        "#*#\n#*# [hi_z_align]\n#*# top_position = 304.18\n"
                        "#*#\n#*# [bed_mesh default]\n#*# points =\n"
                        "#*# \t  0.1, 0.2\n#*# x_count = 2\n")
        taken = hi_switch.take_printer_values(str(stock), str(ours))
        self.assertNotIn('[input_shaper] shaper_freq_x = 44.8', taken)
        self.assertEqual(len(taken), 8, taken)
        values = saved(str(ours))
        self.assertEqual(values['input_shaper']['shaper_freq_x'], '51.0')
        self.assertEqual(values['input_shaper']['shaper_type_x'], 'mzv')
        self.assertEqual(values['hi_z_align'], {'top_position': '304.18'})
        self.assertEqual(values['bed_mesh default']['points'],
                         '\n0.1, 0.2')
        self.assertEqual(values['heater_bed'], {'max_power': '0.750000'})
        # Twice changes nothing
        text = ours.read_text()
        self.assertEqual(hi_switch.take_printer_values(str(stock),
                                                       str(ours)), [])
        self.assertEqual(ours.read_text(), text)
        # A stock config without a block, or none at all
        stock.write_text("[printer]\n")
        self.assertEqual(hi_switch.take_printer_values(str(stock),
                                                       str(ours)), [])
        self.assertEqual(hi_switch.take_printer_values(
            str(self.hi.tmp / 'none.cfg'), str(ours)), [])

    def test_saved_values_count(self):
        # Klipper ignores a saved value that the file itself has too
        ours = self.hi.tmp / 'ours.cfg'
        block = (hi_switch.SAVE_HEADER + "#*# [extruder]\n#*# pid_kp = 24.1\n"
                 "#*#\n#*# [hi_probe]\n#*# z_offset = 0.05\n")
        ours.write_text("[extruder]\npid_kp: 23.565\npid_ki: 1.765\n\n"
                        "[heater_bed]\npid_kp: 20\n\n"
                        "[hi_probe]\n# Hi file: 0\nz_offset: 0\n\n" + block)
        for i in range(2):
            hi_switch.use_saved_values(str(ours))
            self.assertEqual(ours.read_text(),
                             "[extruder]\n#pid_kp: 23.565\npid_ki: 1.765\n\n"
                             "[heater_bed]\npid_kp: 20\n\n"
                             "[hi_probe]\n# Hi file: 0\n#z_offset: 0\n\n"
                             + block)
        ours.write_text("[printer]\n")
        hi_switch.use_saved_values(str(ours))
        self.assertEqual(ours.read_text(), "[printer]\n")

    def test_power_on_waits_for_the_storage_and_the_boards(self):
        """The Hi runs its start scripts side by side. Stock's waits for
        fstab and mcu_update (DEPEND), so ours must too."""
        self.ok('install')
        self.ok('switch', 'new')
        self.hi.new()
        root = self.hi.root
        self.assertIn('\nDEPEND=fstab,mcu_update\n',
                      (root / 'etc/init.d/klipper_hi').read_text())
        klippy = root / 'mnt/UDISK/klipper-hi/klipper/klippy/klippy.py'
        away = klippy.with_name('away')
        os.rename(str(klippy), str(away))
        (root / 'proc/uptime').write_text('13.02 20.11\n')
        start = subprocess.Popen(
            ['sh', str(root / 'etc/rc.common'),
             str(root / 'etc/init.d/klipper_hi'), 'start'], env=self.hi.env)
        self.addCleanup(start.kill)
        self.hi.clear_events()
        time.sleep(1.5)
        os.rename(str(away), str(klippy))   # storage is there
        time.sleep(1.5)
        self.assertEqual(self.hi.events(), [])
        self.assertFalse((root / 'proc/mounts').exists())
        (root / 'tmp/.mcu_version').write_text('{}')   # boards are started
        self.assertEqual(start.wait(10), 0)
        self.assertEqual(self.hi.events(), ['start new'])
        self.assertIn('klipper ', (root / 'proc/mounts').read_text())
        # Later on it never waits, whatever is in /tmp
        self.hi.run_init('klipper_hi', 'stop')
        (root / 'tmp/.mcu_version').unlink()
        (root / 'proc/uptime').write_text('3600.5 20.11\n')
        self.hi.clear_events()
        begin = time.monotonic()
        self.hi.run_init('klipper_hi', 'start')
        self.assertLess(time.monotonic() - begin, 1.)
        self.assertEqual(self.hi.events(), ['start new'])

    def test_restarting_stock_restarts_the_new_one(self):
        self.ok('install')
        self.ok('switch', 'new')
        self.hi.new()
        self.hi.boot_new()
        init = self.hi.root / 'etc/init.d/klipper'
        self.assertNotEqual(init.read_text(), STOCK_INIT)
        # What Creality's programs and Fluidd's menu run
        self.hi.run_init('klipper', 'restart')
        self.hi.run_init('klipper', 'stop')
        self.hi.run_init('klipper', 'start')
        self.assertEqual(self.hi.events(), ['stop new', 'start new'] * 2)
        self.assertEqual(self.hi.stock_running(), [])
        self.assertTrue(self.hi.new_running())
        # verify reads the real stock file and leaves the cover on
        self.ok('switch', 'verify')
        self.assertNotEqual(init.read_text(), STOCK_INIT)
        self.hi.clear_events()
        self.ok('switch', 'stock', '--board-restart')
        self.assertEqual(self.hi.events(), ['stop new', 'start stock']
                         + GOOD_RESTART + ['start stock'])
        self.assertEqual(init.read_text(), STOCK_INIT)
        self.assertTrue(self.hi.stock_running())
        self.assertEqual(self.hi.new_running(), [])
        self.ok('switch', 'verify')
        self.hi.clear_events()
        self.hi.run_init('klipper', 'restart')
        self.assertEqual(self.hi.events(), ['stop stock', 'start stock'])

    def test_update_file_carries_the_tools_and_the_version(self):
        import base64
        import io
        import re
        import tarfile
        text = make_update.make(['config/macros.cfg'])
        data = re.search(r'DATA = """\n(.*)\n"""', text, re.S).group(1)
        tar = tarfile.open(fileobj=io.BytesIO(base64.b64decode(data)))
        names = tar.getnames()
        for name in ('update.py', 'files/config/macros.cfg',
                     'files/tools/hi_switch.py', 'files/tools/klipper_hi.init',
                     'files/tools/klipper_cover.sh',
                     'files/klipper/klippy/.version'):
            self.assertIn(name, names)
        self.assertTrue(tar.getmember('files/tools/klipper_cover.sh').mode
                        & 0o100)
        self.assertEqual(tar.extractfile('files/klipper/klippy/.version')
                         .read().decode().strip(), make_update.version())

    def test_undo_while_set_to_new_restores_stock_and_keeps_config(self):
        self.ok('install')
        self.ok('switch', 'new')
        cfg = self.hi.root / 'mnt/UDISK/klipper-hi/config/printer.cfg'
        cfg.write_text('# calibrated\n')
        self.ok('undo')
        self.assertEqual(self.hi.stock_snapshot(), self.before)
        saved = list((self.hi.root / 'mnt/UDISK/klipper-hi-saved')
                     .glob('config-*/printer.cfg'))
        self.assertEqual([p.read_text() for p in saved], ['# calibrated\n'])

    def test_switch_to_new_forgets_the_old_z(self):
        self.ok('install')
        z_pos = self.hi.root / 'mnt/UDISK/klipper-hi/hi_z_pos.json'
        z_pos.write_text('{"z_pos": 100}')
        self.ok('switch', 'new')
        self.assertFalse(z_pos.exists())

    def test_undo_after_a_half_done_install(self):
        self.ok('install')
        # The connection dropped before the last step
        (self.hi.root / 'etc/init.d/klipper_hi').unlink()
        self.ok('undo')
        self.assertEqual(self.hi.stock_snapshot(), self.before)

    def test_verify_reports_a_changed_stock_file(self):
        self.ok('install')
        (self.hi.root / 'etc/init.d/klipper').write_text('changed\n')
        self.assertIn('CHANGED: /etc/init.d/klipper',
                      self.refused('switch', 'verify'))

    def test_install_refuses_a_c_helper_that_does_not_load(self):
        lib = self.hi.package / 'lib/c_helper-softfp.so'
        lib.write_bytes(b'not a library')
        self.assertIn('Nothing was changed', self.refused('install'))
        self.assertEqual(self.hi.stock_snapshot(), self.before)
        self.assertFalse((self.hi.root / 'mnt/UDISK/klipper-hi').exists())

    def test_new_klipper_never_starts_next_to_the_stock_link(self):
        # A power cut in the middle of "switch new" leaves both links
        self.ok('install')
        os.symlink('../init.d/klipper_hi',
                   str(self.hi.root / 'etc/rc.d/S55klipper_hi'))
        subprocess.check_call(
            ['sh', str(self.hi.root / 'etc/rc.common'),
             str(self.hi.root / 'etc/init.d/klipper_hi'), 'start'],
            env=self.hi.env, stdout=subprocess.DEVNULL)
        self.assertNotIn('start new', self.hi.events())

    def test_board_restart_stock_to_stock(self):
        self.ok('install')
        self.hi.boot_stock()
        out = self.ok('switch', 'stock', '--board-restart')
        self.assertEqual(self.hi.events(), GOOD_RESTART + ['start stock'])
        self.assertIn('does not restart the X/Y motor drives', out)

    def test_board_restart_refused_unless_confirmed_idle(self):
        self.ok('install')
        self.hi.boot_stock()
        cases = [dict(printing='printing'), dict(printing='paused'),
                 dict(targets={'extruder': 0, 'heater_bed': 60}),
                 dict(state='startup')]
        for case in cases:
            with self.subTest(**case):
                self.hi.stock(**case)
                out = self.refused('switch', 'new', '--board-restart')
                self.assertIn('could not confirm', out)
                self.assertEqual(self.hi.events(), [])
                self.assertTrue(self.link('S55klipper'))

    def test_board_restart_after_a_stop(self):
        # Shutdown or a config error: it can't print or heat, so no idle
        # check. That is what brings it back without a power cycle.
        for state in ('shutdown', 'error'):
            with self.subTest(state=state):
                hi = HiCopy()
                self.addCleanup(hi.close)
                self.assertEqual(hi.run('install')[0], 0)
                self.assertEqual(hi.run('switch', 'new')[0], 0)
                hi.new(state=state, targets={'extruder': 200,
                                             'heater_bed': 0})
                hi.boot_new()
                hi.self_reset()
                run = subprocess.Popen(
                    hi.command('switch', 'new', '--board-restart'),
                    env=hi.env, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT)
                # Once stopped, the new Klipper comes back ready and cold
                end = time.monotonic() + 30
                while 'stop new' not in hi.events():
                    self.assertLess(time.monotonic(), end)
                    time.sleep(0.05)
                hi.new()
                out = run.communicate(timeout=120)[0].decode()
                self.assertEqual(run.returncode, 0, out)
                self.assertIn("New Klipper is in %s" % (state,), out)
                self.assertEqual(hi.events(), [
                    'stop new', 'start stock', 'stop stock',
                    'mcu_util /dev/ttyS2 -c', 'mcu_util /dev/ttyS4 -c',
                    'mcu_util /dev/ttyS3 -c', 'mcu_util /dev/ttyS2 -s',
                    'mcu_util /dev/ttyS4 -s', 'mcu_util /dev/ttyS3 -s',
                    'start new'])
                self.assertTrue(hi.new_running())
                self.assertEqual(hi.stock_running(), [])

    def test_board_restart_refused_from_new_while_printing(self):
        self.ok('install')
        self.ok('switch', 'new')
        for case in (dict(printing='printing'), dict(state='startup')):
            with self.subTest(**case):
                self.hi.new(**case)
                self.hi.boot_new()
                out = self.refused('switch', 'stock', '--board-restart')
                self.assertIn('could not confirm', out)
                self.assertEqual(self.hi.events(), [])
                self.hi.run_init('klipper_hi', 'stop')

    def test_board_that_does_not_answer(self):
        for broken in ('fail', 'hang'):
            for flag in ('-c', '-s'):
                with self.subTest(broken=broken, flag=flag):
                    hi = HiCopy()
                    self.addCleanup(hi.close)
                    self.assertEqual(hi.run('install')[0], 0)
                    hi.boot_stock()
                    hi.mcu({'/dev/ttyS4 ' + flag: broken})
                    code, out = hi.run('switch', 'stock', '--board-restart')
                    self.assertEqual(code, 1, out)
                    self.assertIn('bed_mcu (/dev/ttyS4)', out)
                    self.assertIn('Power cycle the printer', out)
                    events = hi.events()
                    self.assertNotIn('start stock', events)
                    self.assertNotIn('start new', events)
                    # The boards that answered were still started
                    self.assertIn('mcu_util /dev/ttyS2 -s', events)
                    self.assertIn('mcu_util /dev/ttyS3 -s', events)
                    self.assertEqual(hi.stock_running(), [])
                    self.assertTrue(all(e.split()[-1] in ('-c', '-s')
                                        for e in events if 'mcu_util' in e))

    def test_connect_test_board_failure_starts_neither(self):
        self.ok('install')
        self.hi.boot_stock()
        self.hi.mcu({'/dev/ttyS3 -c': 'fail'})
        out = self.refused('connect_test', '--apply')
        self.assertIn('nozzle_mcu (/dev/ttyS3)', out)
        self.assertNotIn('start stock', self.hi.events())
        self.assertEqual(self.hi.stock_running(), [])
        self.assertEqual(self.hi.new_running(), [])
        self.assertTrue(self.link('S55klipper'))

    def test_connect_test_refused_while_printing(self):
        self.ok('install')
        self.hi.boot_stock()
        self.hi.stock(printing='printing')
        out = self.refused('connect_test', '--apply')
        self.assertIn('a print is running', out)
        self.assertEqual(self.hi.events(), [])
        self.assertTrue(self.hi.stock_running())

    def test_connect_test_without_apply_does_nothing(self):
        self.ok('install')
        self.hi.boot_stock()
        out = self.ok('connect_test')
        self.assertIn('Nothing was done', out)
        self.assertEqual(self.hi.events(), [])

    def test_flashing_flag_is_impossible(self):
        sys.path.insert(0, str(REPO / 'install'))
        self.addCleanup(sys.path.remove, str(REPO / 'install'))
        import hi_switch
        for flag in ('-u', '-f', '-u x'):
            with self.assertRaises(AssertionError):
                hi_switch.mcu_util('/dev/ttyS2', flag)
        source = (REPO / 'install/hi_switch.py').read_text()
        self.assertNotIn("'-u'", source)


if __name__ == '__main__':
    unittest.main()
