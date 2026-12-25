# The Hi config, macros, Z homing and pin sharing (agent 4), run as a real
# print from a file on the live fake Hi with the Hi's real board lists.
# Slow: set FAKE_HI_SKIP_LIVE=1 to run only the fast checks.
# Run from the repo root: python3 -m unittest discover tests
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "fake_hi"))
sys.path.insert(0, str(ROOT / "klipper" / "klippy"))

from extras import hi_io_remap  # noqa: E402
from extras import hi_z_align  # noqa: E402
from fakehi.config import Config, copy_for_fake  # noqa: E402
from fakehi.filecheck import check  # noqa: E402
from fakehi.hi import FakeHi  # noqa: E402
from fakehi.klipper_api import Klippy  # noqa: E402
from fakehi.scenarios import Scenario  # noqa: E402

SKIP = os.environ.get('FAKE_HI_SKIP_LIVE') == '1'
BOARD_LISTS = str(ROOT / "board_lists")

# The start G-code that the Hi's OrcaSlicer profile sends, cooler and with a
# small square instead of a part
START = """
M140 S30
M104 S170
G28 X Y
NOZ_CLEAR
PRINT_PREPARED
SET_STEPPER_ENABLE STEPPER=extruder ENABLE=0
G28 Z
BED_MESH_CLEAR
BED_MESH_CALIBRATE
M104 S180
START_PRINT EXTRUDER_TEMP=180 BED_TEMP=30
T0
G90
M83
M204 S2000
G92 E0
G1 Z3 F600
G1 X0 Y150 F12000
G1 Z0.2 F600
G1 X0 Y0 E9 F1800
"""
PRINT = START + """
M106 P2 S255
M106 S128
G1 Z0.4 F600
G1 X160 Y100 F12000
G1 X160 Y160 E2 F6000
G1 X100 Y160 E2
G1 X100 Y100 E2
"""


def make_config(folder):
    text = (ROOT / "config" / "printer.cfg").read_text()
    text = text.replace("/mnt/UDISK/printer_data/gcodes", folder)
    # The fake's switches are at 310
    assert "top_position: 305" in text
    text = text.replace("top_position: 305", "top_position: 310")
    path = os.path.join(folder, "printer.cfg")
    pathlib.Path(path).write_text(text)
    shutil.copy(str(ROOT / "config" / "macros.cfg"), folder)
    return path


class Printer:
    """Klipper with the Hi config on the live fake."""
    def __init__(self, scenario='normal', saved_z=None):
        self.scenario = scenario
        self.saved_z = saved_z

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "config")
        work = os.path.join(self.tmp.name, "work")
        os.mkdir(self.folder)
        os.mkdir(work)
        path = make_config(self.folder)
        if self.saved_z is not None:
            # A printer that homed successfully before: hi_z_align
            # remembers the last Z next to printer.cfg, and the fake
            # copies this folder for Klippy.
            pathlib.Path(self.folder, "hi_z_last.dat").write_text(
                "%.3f\n" % (self.saved_z,))
        self.hi = FakeHi(Config(path), Scenario(self.scenario), BOARD_LISTS)
        self.machine = self.hi.machine
        copy = copy_for_fake(path, work, self.hi.ports(), self.hi.bus.port)
        self.hi.start()
        self.klippy = Klippy(copy, work)
        self.klippy.connect(60.)
        state, message = self.klippy.wait_ready(60.)
        assert state == 'ready', message
        self.machine.gcode_started = time.monotonic()
        return self

    def __exit__(self, *args):
        self.klippy.close()
        self.hi.stop()
        self.tmp.cleanup()

    def stuck(self, axes, pressed):
        real = self.machine.switch_pressed
        self.machine.switch_pressed = \
            lambda axis: pressed if axis in axes else real(axis)

    def gcode(self, line):
        self.klippy.gcode(line, timeout=300.)

    def query(self, name):
        return self.klippy.request('objects/query', {
            'objects': {name: None}})['status'][name]

    def start(self, gcode):
        pathlib.Path(self.folder, "test.gcode").write_text(gcode)
        self.gcode("SDCARD_PRINT_FILE FILENAME=test.gcode")

    def wait(self, *states):
        end = time.monotonic() + 400.
        while time.monotonic() < end:
            stats = self.query('print_stats')
            if stats['state'] in states:
                # The bed takes over a second to switch off
                time.sleep(3.)
                return stats
            time.sleep(.2)
        raise AssertionError("still %s" % (stats,))


class FastTest(unittest.TestCase):
    def test_pin_sharing(self):
        class Error(Exception):
            pass

        class FakePrinter:
            command_error = Error

        class FakeConfig:
            def get_printer(self):
                return FakePrinter()
        remap = hi_io_remap.load_config(FakeConfig())
        remap.acquire('a')
        remap.acquire('a')
        with self.assertRaises(Error):
            remap.acquire('b')
        remap.release('b')
        self.assertEqual(remap.get_status(0.)['owner'], 'a')
        remap.release('a')
        remap.release('a')
        remap.acquire('b')

    def test_z_align_board_conversions(self):
        # Hi file [stepper_z]: 200 full steps x 32 microsteps / 8 mm
        steps_per_mm = 800.
        # Hi log: safe_rising_dist 15 mm is sent as risingDist 12000
        self.assertEqual(
            hi_z_align.steps_for_mm(15., steps_per_mm), 12000)
        self.assertEqual(hi_z_align.steps_for_mm(1., steps_per_mm), 800)
        self.assertEqual(hi_z_align.steps_for_mm(0.5, steps_per_mm), 400)
        # Hi log: quick_speed 20 mm/s is 7500 ticks, slow_speed 5 mm/s
        # is 30000 ticks, at the main board's 120 MHz clock.
        clock = 120000000.
        self.assertEqual(
            hi_z_align.ticks_for_speed(20., steps_per_mm, clock), 7500)
        self.assertEqual(
            hi_z_align.ticks_for_speed(5., steps_per_mm, clock), 30000)

    def test_file_check(self):
        with tempfile.TemporaryDirectory() as folder:
            gcode = os.path.join(folder, "test.gcode")
            pathlib.Path(gcode).write_text(PRINT + "END_PRINT\n")
            report = check(make_config(folder), gcode)
            self.assertTrue(report['passed'], report)


@unittest.skipIf(SKIP, "FAKE_HI_SKIP_LIVE=1")
class LiveTest(unittest.TestCase):
    def assert_safe(self, printer):
        self.assertEqual(printer.hi.traffic.broken_rules, [])
        self.assertEqual(printer.machine.heaters_on(), [])

    def test_whole_print(self):
        with Printer() as p:
            p.start(PRINT + "END_PRINT\n")
            stats = p.wait('complete', 'error')
            self.assertEqual(stats['state'], 'complete', stats)
            self.assert_safe(p)
            pos = p.machine.position()
            self.assertAlmostEqual(pos['x'], 0., delta=.05)
            self.assertAlmostEqual(pos['y'], 260., delta=.05)
            self.assertAlmostEqual(pos['z'], 50.4, delta=.3)
            self.assertAlmostEqual(p.machine.pos['z'], p.machine.pos['z1'],
                                   delta=.05)

    def test_pause_resume_cancel(self):
        with Printer() as p:
            p.start(START + "G1 X100 Y100 F6000\nPAUSE\n"
                    "G1 X150 E2\nPAUSE\nG1 Y150 E2\nEND_PRINT\n")
            p.wait('paused')
            self.assertGreater(p.machine.position()['z'], 49.)
            self.assertEqual(p.query('extruder')['target'], 140.)
            self.assertEqual(p.query('heater_bed')['target'], 30.)
            p.gcode("PAUSE")
            p.gcode("RESUME")
            p.wait('paused')
            p.gcode("CANCEL_PRINT")
            self.assertEqual(p.query('print_stats')['state'], 'cancelled')
            time.sleep(3.)
            self.assert_safe(p)
            with self.assertRaises(Exception):
                p.gcode("G1 X100 Y100 F6000")

    def check_print_fails(self, scenario, message, stuck=None, broken=[],
                          saved_z=None):
        with Printer(scenario, saved_z=saved_z) as p:
            if stuck is not None:
                p.stuck(*stuck)
            p.start(PRINT + "END_PRINT\n")
            stats = p.wait('complete', 'error')
            self.assertEqual(stats['state'], 'error', stats)
            if isinstance(message, (tuple, list)):
                self.assertTrue(
                    any(m in stats['message'] for m in message), stats)
            else:
                self.assertIn(message, stats['message'])
            self.assertEqual(p.hi.traffic.broken_rules, broken)
            self.assertEqual(p.machine.heaters_on(), [])

    def test_motor_does_not_wake(self):
        self.check_print_fails('motor_no_wake', "does not answer")

    def test_probe_never(self):
        self.check_print_fails('probe_never', "No trigger")

    def test_probe_early(self):
        self.check_print_fails('probe_early', "early-trigger limit")

    def test_probe_uneven(self):
        self.check_print_fails('probe_uneven', "samples_tolerance")

    def test_all_switches_stuck(self):
        self.check_print_fails('endstop_already', "stuck")

    def test_x_switch_stuck(self):
        self.check_print_fails('normal', "still triggered after retract",
                               ('x', True))

    def test_x_switch_dead(self):
        # The switch is on the nozzle board, the motor on the main board,
        # so a dead switch can also surface as a homing timeout across
        # the two boards. Either message means it stopped safely.
        self.check_print_fails(
            'normal',
            ("No trigger on stepper_x",
             "Communication timeout during homing"),
            ('x', False))

    def test_one_z_switch_stuck(self):
        self.check_print_fails('normal', "Only one Z top switch works",
                               (('z1',), True))

    def test_one_z_switch_dead(self):
        # The dead side is only driven level_dist past its switch point
        # in the final board call, so this stops with no broken rule.
        self.check_print_fails('normal', "Only one Z top switch works",
                               (('z',), False))

    def test_z_switch_dead_scenario(self):
        # The fake's named scenario: only the second Z motor's top
        # switch (PB14) never triggers.
        self.check_print_fails('z_switch_dead',
                               "Only one Z top switch works")

    def test_both_z_switches_dead(self):
        # Both top switches dead, on a printer that homed before (the
        # fake machine sits at Z 150, remembered from its last park):
        # the board approach stops after the remembered travel, short
        # of the frame, with no broken rule.
        self.check_print_fails('normal', "No Z top switch triggered",
                               (('z', 'z1'), False), saved_z=150.)


if __name__ == '__main__':
    unittest.main()
