# A driver that resets itself pauses the print (package 7), and the motor
# settings after a power-on (package 1): real prints on the live fake Hi.
# Slow: set FAKE_HI_SKIP_LIVE=1 to skip them.
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import test_hi_config as hi_config  # noqa: E402
from test_hi_extras import LONG, START  # noqa: E402

# GSTAT bits (TMC2208 datasheet): reset, drv_err
RESET, DRV_ERR = 1, 2
# Driver uart pins (Hi file): extruder on the nozzle board, Z on the main one
EXTRUDER = ('nozzle_mcu', 'PB11')
Z = ('mcu', 'PC2')


@unittest.skipIf(hi_config.SKIP, "FAKE_HI_SKIP_LIVE=1")
class DriverResetTest(unittest.TestCase):
    def printing(self, p):
        p.start(START % ("",) + LONG * 3)
        end = time.monotonic() + 300
        while not p.query('hi_motor')['fault_pause']:
            self.assertLess(time.monotonic(), end, p.klippy.output[-20:])
            time.sleep(.1)
        time.sleep(3.)

    def state(self, p):
        return p.klippy.request('info', {})

    def until_stopped(self, p, text):
        end = time.monotonic() + 30
        while self.state(p)['state'] != 'shutdown':
            self.assertLess(time.monotonic(), end, p.klippy.output[-20:])
            time.sleep(.2)
        self.assertIn(text, self.state(p)['state_message'])

    def test_reset_pauses_and_a_second_one_stops(self):
        with hi_config.Printer() as p:
            self.printing(p)
            # Package 1: the first wake wrote stock's 19 settings, no more
            writes = {m.axis: m.writes for m in p.hi.bus.motors}
            self.assertEqual((len(writes['x']), len(writes['y'])), (8, 11))
            p.machine.driver_fault(*EXTRUDER, gstat=RESET)
            p.wait('paused')
            self.assertEqual(self.state(p)['state'], 'ready')
            self.assertEqual(p.query('hi_driver_reset')['resets'], 1)
            # Said once the head is parked
            end = time.monotonic() + 60
            while not any("driver reset itself" in line
                          for line in p.klippy.output):
                self.assertLess(time.monotonic(), end, p.klippy.output[-20:])
                time.sleep(.2)
            # Set up again: its registers are written, GSTAT is cleared
            regs = [r for k, r in p.machine.tmc_regs.items()
                    if k[:2] == EXTRUDER][0]
            self.assertEqual(regs[0x01], 0)
            self.assertNotEqual(regs.get(0x00, 0), 0)
            p.gcode("RESUME")
            time.sleep(3.)
            self.assertEqual(p.query('print_stats')['state'], 'printing')
            p.machine.driver_fault(*EXTRUDER, gstat=RESET)
            self.until_stopped(p, "within 10 minutes")
            # A second wake writes nothing: the motors kept them
            self.assertEqual(sum(len(w) for w in writes.values()), 19)
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_real_error_and_test_command(self):
        with hi_config.Printer() as p:
            p.gcode("G28")
            # Second wake on a running printer: no writes
            p.gcode("HI_MOTOR_WAKE")
            p.gcode("G28 X Y")
            self.assertEqual(sum(len(m.writes) for m in p.hi.bus.motors), 19)
            self.printing(p)
            p.gcode("HI_DRIVER_RESET_TEST")
            p.wait('paused')
            self.assertEqual(p.query('hi_driver_reset')['resets'], 1)
            p.gcode("RESUME")
            time.sleep(3.)
            p.machine.driver_fault(*EXTRUDER, gstat=RESET | DRV_ERR)
            self.until_stopped(p, "drv_err")
            self.assertEqual(p.query('hi_driver_reset')['resets'], 1)

    def test_z_driver_and_idle_reset_still_stop(self):
        with hi_config.Printer() as p:
            self.printing(p)
            p.machine.driver_fault(*Z, gstat=RESET)
            self.until_stopped(p, "stepper_z")
        with hi_config.Printer() as p:
            # Idle: nothing to pause
            p.gcode("G28")
            p.gcode("M83")
            p.gcode("M104 S180")
            p.gcode("M109 S180")
            p.gcode("G1 E1 F300")
            # Its checks start a moment after it is turned on
            end = time.monotonic() + 10
            while p.query('tmc2208 extruder')['drv_status'] is None:
                self.assertLess(time.monotonic(), end)
                time.sleep(.2)
            p.machine.driver_fault(*EXTRUDER, gstat=RESET)
            self.until_stopped(p, "not printing")


if __name__ == '__main__':
    unittest.main()
