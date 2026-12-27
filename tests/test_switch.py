# Install, switch, undo and the board restart rules, on a pretend copy of
# the Hi's files. No printer and no fake boards needed.
# Run from the repo root: python3 -m unittest discover tests
import os
import subprocess
import sys
import time
import unittest

from test_switch_hi_copy import GOOD_RESTART, REPO, HiCopy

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
