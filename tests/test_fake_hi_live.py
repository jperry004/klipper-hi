# Live fake Hi with the real new Klipper (klipper/), and the fast file
# check. Agent 1. Slow (a few minutes): each run starts Klipper.
# Set FAKE_HI_SKIP_LIVE=1 to skip these.
# Run from the repo root: python3 -m unittest discover tests
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
FAKE_HI = ROOT / "fake_hi"
sys.path.insert(0, str(FAKE_HI))

from fakehi.live import run  # noqa: E402
from fakehi.machine import START  # noqa: E402
from fakehi.filecheck import check  # noqa: E402
from fakehi.traffic import check_traffic_file  # noqa: E402

CFG = str(FAKE_HI / "samples" / "test_printer.cfg")
HOME_Z = str(FAKE_HI / "samples" / "home_z.gc")
X_MOVE = str(FAKE_HI / "samples" / "x_move.gc")
SKIP = os.environ.get('FAKE_HI_SKIP_LIVE') == '1'
quiet = lambda msg: None  # noqa: E731


def write(text):
    f = tempfile.NamedTemporaryFile('w', suffix='.gc', delete=False)
    f.write(text)
    f.close()
    return f.name


@unittest.skipIf(SKIP, "FAKE_HI_SKIP_LIVE=1")
class LiveTest(unittest.TestCase):
    def test_done_check_plain_klipper_connects_heats_moves_z(self):
        # Agent 1 done check: plain Klipper connects to all 3 boards (and
        # the host board), reads temperatures and moves Z.
        with tempfile.TemporaryDirectory() as d:
            traffic = os.path.join(d, 'traffic.jsonl')
            report, hi = run('normal', CFG, HOME_Z, traffic_path=traffic,
                             log=quiet)
            self.assertEqual(report['broken_rules'], [])
            self.assertEqual(report['klipper_errors'], [])
            self.assertTrue(report['passed'])
            self.assertAlmostEqual(report['position']['z'], 300., 1)
            self.assertGreater(report['temperatures']['nozzle'], 55.)
            self.assertGreater(report['temperatures']['bed'], 26.)
            # every board was set up and talked to
            names = {(e['src'], e.get('name'))
                     for e in hi.traffic.events}
            for b in ('mcu', 'nozzle_mcu', 'bed_mcu', 'rpi'):
                self.assertIn((b, 'finalize_config'), names)
            self.assertIn(('nozzle_mcu', 'analog_in_state'), names)
            self.assertIn(('mcu', 'analog_in_state'), names)  # bed sensor
            # SPEC section 7 check 6 on the recorded traffic
            self.assertEqual(check_traffic_file(traffic), [])

    def test_endstop_never_and_already(self):
        report, _ = run('endstop_already', CFG, HOME_Z, log=quiet)
        self.assertTrue(report['passed'], report)
        self.assertIn('still triggered', report['klipper_errors'][0])
        # Plain Klipper's Z homing doesn't stop short of the frame: the
        # fake sees Z driven past the top and fails the run.
        report, _ = run('endstop_never', CFG, HOME_Z, log=quiet)
        self.assertFalse(report['passed'])
        self.assertIn('No trigger', report['klipper_errors'][0])
        self.assertTrue(any('past the top' in r
                            for r in report['broken_rules']))

    def test_stuck_x_switch_without_retract_is_caught(self):
        # PR #4 review: with homing_retract_dist 0 (Hi file) plain Klipper
        # takes a stuck X switch as home, and the head then drives into the
        # far end. That's a config problem (agent 4); the fake must catch it.
        report, _ = run('endstop_already', CFG,
                        write('G28 X\nG1 X280 F6000\n'),
                        log=quiet)
        self.assertFalse(report['passed'])
        self.assertEqual(report['klipper_errors'], [])
        self.assertTrue(any('X driven past its end of travel' in r
                            for r in report['broken_rules']), report)

    def test_accelerometer_needs_old_board_commands(self):
        # Real board lists (board_lists/): nozzle_mcu only has the old
        # config_lis2dw / query_lis2dw, so the new Klipper's [lis2dw]
        # (Hi file pins) can't talk to it. A finding for agent 4.
        # In its own folder: the fake copies the config's whole folder
        cfg = os.path.join(tempfile.mkdtemp(), 'printer.cfg')
        with open(cfg, 'w') as f:
            f.write(open(CFG).read() + """
[lis2dw x]
cs_pin: nozzle_mcu:PA4
spi_software_sclk_pin: nozzle_mcu:PA5
spi_software_mosi_pin: nozzle_mcu:PA7
spi_software_miso_pin: nozzle_mcu:PA6
""")
        report, _ = run('normal', cfg, HOME_Z, log=quiet)
        self.assertFalse(report['passed'])
        self.assertIn('MCU Protocol error', report['klipper_errors'][0])

    def test_heater_cold_stops_safely(self):
        report, _ = run('heater_cold', CFG, HOME_Z, log=quiet)
        self.assertTrue(report['passed'], report)
        self.assertIn('not heating at expected rate',
                      report['klipper_errors'][0])
        self.assertLess(report['temperatures']['nozzle'], 30.)

    def test_board_lost_stops_safely(self):
        report, hi = run('board_lost', CFG, HOME_Z, log=quiet)
        self.assertTrue(report['passed'], report)
        self.assertTrue(any("Lost communication with MCU 'bed_mcu'" in e
                            for e in report['klipper_errors']))

    def test_x_fault_is_injected(self):
        # Plain Klipper doesn't watch the motors, so it carries on: the run
        # fails, which is the point (agent 2's driver must stop it).
        report, hi = run('x_fault', CFG, X_MOVE, log=quiet)
        self.assertFalse(report['passed'])
        self.assertTrue(hi.bus.has_fault('x'))
        # the fault latches after 10 mm and X stops following its steps
        self.assertAlmostEqual(report['position']['x'], START['x'] + 10., 0)

    def test_unknown_gcode_board_command_fails(self):
        # A config part the fake doesn't model (here neopixel) must fail
        # the run, never be answered "OK".
        with tempfile.TemporaryDirectory() as d:
            cfg_dir = os.path.join(d, 'cfg')
            os.mkdir(cfg_dir)
            with open(CFG) as f:
                text = f.read()
            text += ("\n[neopixel lights]\npin: PC13\n")
            cfg = os.path.join(cfg_dir, 'printer.cfg')
            with open(cfg, 'w') as f:
                f.write(text)
            report, _ = run('normal', cfg, HOME_Z, log=quiet)
        self.assertFalse(report['passed'])
        self.assertTrue(any("doesn't understand: config_neopixel" in r
                            for r in report['broken_rules']))

    def test_his_mcu_temperature_sensor_is_refused(self):
        # Found with the Hi's real board constants (Hi log): the new Klipper
        # has no MCU temperature for gd32f303xe, so the Hi's own
        # [temperature_sensor mcu_temp] stops it from starting. (Batch mode
        # skips this check, so only the live fake catches it.)
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, 'printer.cfg')
            with open(CFG) as f:
                text = f.read()
            text += ("\n[temperature_sensor mcu_temp]\nsensor_type:"
                     " temperature_mcu\nmin_temp: 0\nmax_temp: 100\n")
            with open(cfg, 'w') as f:
                f.write(text)
            report, _ = run('normal', cfg, HOME_Z, log=quiet)
        self.assertFalse(report['passed'])
        self.assertIn('MCU temperature not supported on gd32f303xe',
                      report['klipper_errors'][0])

    def test_run_py_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'out.json')
            proc = subprocess.run(
                [sys.executable, str(FAKE_HI / 'run.py'), '--scenario',
                 'endstop_already', '--config', CFG, '--gcode', HOME_Z,
                 '--report', out], stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=300)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            with open(out) as f:
                report = json.load(f)
        self.assertEqual(sorted(report), ['broken_rules', 'klipper_errors',
                                          'passed', 'position',
                                          'temperatures'])


@unittest.skipIf(SKIP, "FAKE_HI_SKIP_LIVE=1")
class FileCheckTest(unittest.TestCase):
    def test_good_file_passes(self):
        report = check(CFG, HOME_Z, log=quiet)
        self.assertTrue(report['passed'], report)
        self.assertEqual(report['temperatures'], {'nozzle': 60., 'bed': 40.})

    def test_limits_and_cutter(self):
        g = write("G28\nG1 X100 Y100 Z50 F6000\nG1 X282 F6000\n")
        report = check(CFG, g, log=quiet)
        self.assertFalse(report['passed'])
        self.assertIn('filament cutter', report['broken_rules'][0])
        self.assertTrue(check(CFG, g, allow_cutter=True, log=quiet)['passed'])
        g = write("G28\nG1 Z320 F600\n")
        report = check(CFG, g, log=quiet)
        self.assertIn("outside the Hi's limits", report['broken_rules'][0])
        g = write("G28\nG1 Y-8 F600\n")
        self.assertFalse(check(CFG, g, log=quiet)['passed'])

    def test_macro_error_and_unknown_command(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, 'printer.cfg')
            with open(CFG) as f:
                text = f.read()
            text += ("\n[gcode_macro BAD]\ngcode:\n  {% set x = nothing.y %}"
                     "\n  G1 X{x}\n")
            with open(cfg, 'w') as f:
                f.write(text)
            report = check(cfg, write("G28\nBAD\n"), log=quiet)
            self.assertFalse(report['passed'])
            self.assertTrue(report['klipper_errors'])
            report = check(cfg, write("G28\nNO_SUCH_MACRO\n"), log=quiet)
            self.assertIn('Unknown command', report['klipper_errors'][0])

    def test_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, 'printer.cfg')
            with open(CFG) as f:
                text = f.read().replace('rotation_distance: 40',
                                        'rotation_distance: -5', 1)
            with open(cfg, 'w') as f:
                f.write(text)
            report = check(cfg, HOME_Z, log=quiet)
        self.assertFalse(report['passed'])
        self.assertIn('rotation_distance', report['klipper_errors'][0])


if __name__ == '__main__':
    unittest.main()
