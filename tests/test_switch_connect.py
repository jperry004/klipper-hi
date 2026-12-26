# The connect test and the board restarts with the real new Klipper, on the
# fake Hi (fake_hi/, agent 1). Skipped while fake_hi/ is not in the tree.
import json
import os
import signal
import subprocess
import sys
import time
import tty
import unittest

from test_switch_hi_copy import GOOD_RESTART, REPO, HiCopy

FAKE_HI = REPO / 'fake_hi'
if FAKE_HI.is_dir():
    sys.path.insert(0, str(FAKE_HI))
    from fakehi.config import Config
    from fakehi.hi import FakeHi
    from fakehi.scenarios import Scenario


@unittest.skipUnless(FAKE_HI.is_dir(), "fake_hi/ is not on this branch")
class ConnectTest(unittest.TestCase):
    def setUp(self):
        self.hi = HiCopy()
        self.addCleanup(self.hi.close)
        self.fake = FakeHi(Config(str(REPO / 'install/connect_test.cfg')),
                           Scenario('normal'))
        self.fake.start()
        self.addCleanup(self.fake.stop)
        ports = self.fake.ports()
        for name, dev in (('mcu', 'ttyS2'), ('bed_mcu', 'ttyS4'),
                          ('nozzle_mcu', 'ttyS3')):
            os.symlink(ports[name], str(self.hi.root / 'dev' / dev))
        code, out = self.hi.run('install')
        self.assertEqual(code, 0, out)
        self.hi.boot_stock()
        self.before = self.hi.stock_snapshot()
        self.addCleanup(self.check_traffic)

    def check_traffic(self):
        self.assertEqual(self.fake.traffic.broken_rules, [])
        for line in self.hi.events():
            if line.startswith('mcu_util'):
                self.assertIn(line.split()[2:], (['-c'], ['-s']), line)

    def result(self):
        out = self.hi.root / 'mnt/UDISK/klipper-hi/connect_test'
        run_dir, = out.iterdir()
        return run_dir, json.loads((run_dir / 'result.json').read_text())

    def assert_back_on_stock(self):
        self.assertTrue(self.hi.stock_running())
        self.assertEqual(self.hi.new_running(), [])
        self.assertEqual(self.hi.stock_snapshot(), self.before)

    def silence(self, dev):
        """A serial port that is there but never answers."""
        master, slave = os.openpty()
        tty.setraw(slave)
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        link = str(self.hi.root / 'dev' / dev)
        os.unlink(link)
        os.symlink(os.ttyname(slave), link)

    def test_connects_saves_and_goes_back(self):
        code, out = self.hi.run('connect_test', '--apply')
        self.assertEqual(code, 0, out)
        self.assertIn('PASSED', out)
        run_dir, result = self.result()
        self.assertTrue(result['ready'] and result['back_to_stock'])
        # The fake only models heater temperatures: a sensor on its own
        # reads a made-up value, so only check that readings arrived
        self.assertEqual(sorted(result['temperatures']),
                         ['temperature_sensor bed', 'temperature_sensor nozzle'])
        for name, value in result['temperatures'].items():
            self.assertIsInstance(value['temperature'], float, name)
        log = (run_dir / 'klippy.log').read_text()
        self.assertIn("Loaded MCU 'bed_mcu'", log)
        # Klipper used the shipped c_helper.so and did not rebuild it
        lib = 'mnt/UDISK/klipper-hi/klipper/klippy/chelper/c_helper.so'
        self.assertEqual((self.hi.root / lib).stat().st_mtime, 1000000001)
        self.assertEqual(self.hi.events(), GOOD_RESTART + [
            'start stock',                       # reset-capable stock
            ] + GOOD_RESTART + ['start stock'])
        self.assert_back_on_stock()

    def test_new_klipper_never_ready(self):
        self.silence('ttyS4')
        self.hi.env['HI_READY_TIMEOUT'] = '8'
        code, out = self.hi.run('connect_test', '--apply')
        self.assertEqual(code, 1, out)
        _, result = self.result()
        self.assertFalse(result['ready'])
        self.assertEqual(result['state'], 'startup')
        self.assertTrue(result['back_to_stock'], out)
        self.assert_back_on_stock()

    def test_stock_in_error_after_new_still_gets_reset(self):
        # Boards set up by the new Klipper can leave stock in an error
        proc = self.start(['connect_test', '--apply'])
        self.wait_event('mcu_util /dev/ttyS3 -s')
        self.hi.stock(state='error')
        self.hi.env['HI_READY_TIMEOUT'] = '8'
        out = proc.communicate(timeout=200)[0].decode()
        self.assertEqual(self.hi.events().count('firmware_restart'), 2, out)
        # Stock stays in error here, so the tool must say what to do
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn('power cycle', out.lower())

    def test_stock_starts_a_new_log_at_midnight(self):
        (self.hi.root / 'new_log').write_text('')
        self.test_stock_resets_the_boards_by_itself()

    def test_stock_resets_the_boards_by_itself(self):
        # What a real Hi did on 2026-12-26
        self.hi.env['HI_SETTLE_TIMEOUT'] = '30'
        # An old reset in the log must not count
        log = self.hi.root / 'mnt/UDISK/printer_data/logs/klippy.log'
        log.write_text('old line\n' * 1000 + ''.join("Attempting MCU '%s' reset command\n" % (n,)
                               for n in ('mcu', 'nozzle_mcu', 'bed_mcu')))
        proc = self.start(['connect_test', '--apply'])
        self.wait_event('mcu_util /dev/ttyS3 -s')
        self.hi.self_reset()
        out = proc.communicate(timeout=200)[0].decode()
        self.assertEqual(proc.returncode, 0, out)
        # No second firmware_restart on the way back
        self.assertEqual(self.hi.events(), GOOD_RESTART + ['start stock']
                         + GOOD_RESTART[1:] + ['start stock'])
        self.assert_back_on_stock()

    def test_board_fails_on_the_way_back(self):
        proc = self.start(['connect_test', '--apply'])
        self.wait_event('mcu_util /dev/ttyS3 -s')
        self.hi.mcu({'/dev/ttyS2 -c': 'fail'})
        out = proc.communicate(timeout=200)[0].decode()
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn('Board did not answer: mcu (/dev/ttyS2)', out)
        self.assertEqual(self.hi.events()[-1], 'mcu_util /dev/ttyS3 -s')
        self.assertEqual(self.hi.stock_running(), [])
        self.assertEqual(self.hi.new_running(), [])

    def test_lost_ssh_connection(self):
        proc = self.start(['connect_test', '--apply'])
        self.wait_event('mcu_util /dev/ttyS2 -c')
        # What a dropped SSH session does: hang up the whole process group
        os.killpg(proc.pid, signal.SIGHUP)
        proc.communicate(timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        log = self.hi.root / 'mnt/UDISK/klipper-hi/logs/connect_test.log'
        end = time.monotonic() + 150
        while ('Connect test PASSED' not in log.read_text()
               and time.monotonic() < end):
            time.sleep(0.5)
        self.assertIn('Connect test PASSED', log.read_text())
        self.assert_back_on_stock()

    def test_switch_to_new_and_back_with_board_restarts(self):
        code, out = self.hi.run('switch', 'new', '--board-restart')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hi.events(), GOOD_RESTART + ['start new'])
        self.assertTrue(self.hi.new_running())
        self.assertEqual(self.hi.stock_running(), [])
        self.hi.clear_events()
        code, out = self.hi.run('switch', 'stock', '--board-restart')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hi.events(), ['stop new', 'start stock']
                         + GOOD_RESTART + ['start stock'])
        self.assert_back_on_stock()

    def start(self, args):
        return subprocess.Popen(
            self.hi.command(*args), env=self.hi.env, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def wait_event(self, event):
        end = time.monotonic() + 60
        while event not in self.hi.events():
            self.assertLess(time.monotonic(), end, self.hi.events())
            time.sleep(0.05)


if __name__ == '__main__':
    unittest.main()
