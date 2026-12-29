# The Hi config, macros, Z homing and pin sharing (agent 4), run as a real
# print from a file on the live fake Hi with the Hi's real board lists.
# Slow: set FAKE_HI_SKIP_LIVE=1 to run only the fast checks.
# Run from the repo root: python3 -m unittest discover tests
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "fake_hi"))
sys.path.insert(0, str(ROOT / "klipper" / "klippy"))

from extras import hi_io_remap  # noqa: E402
from fakehi import machine  # noqa: E402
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


def make_config(folder, z_pos=150., top=310., zmax=None):
    text = (ROOT / "config" / "printer.cfg").read_text()
    text = text.replace("/mnt/UDISK/printer_data/gcodes", folder)
    text = text.replace("/mnt/UDISK/printer_data/config", folder)
    text = text.replace("/mnt/UDISK/creality/userdata/config", folder)
    # The fake's switches are at 310
    text = text.replace("/mnt/UDISK/klipper-hi/hi_z", folder + "/hi_z")
    if top is not None:
        text = text.replace("[hi_z_align]\n",
                            "[hi_z_align]\ntop_position: %g\n" % (top,))
    path = os.path.join(folder, "printer.cfg")
    pathlib.Path(path).write_text(text)
    for name in ("macros.cfg", "options.cfg", "ramming.cfg"):
        shutil.copy(str(ROOT / "config" / name), folder)
    # Stock's record_z_pos: the fake starts at z=150 (fake_hi/README.md)
    if z_pos is not None:
        pathlib.Path(folder, "hi_z_pos.json").write_text(
            json.dumps({'z_pos': z_pos}))
    if zmax is not None:
        pathlib.Path(folder, "real_zmax.json").write_text(
            json.dumps({'zmax': zmax}))
    return path


class Printer:
    """Klipper with the Hi config on the live fake."""
    def __init__(self, scenario='normal', z_pos=150., top=310., zmax=None):
        self.top = top
        self.zmax = zmax
        self.scenario = scenario
        self.z_pos = z_pos

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "config")
        work = os.path.join(self.tmp.name, "work")
        os.mkdir(self.folder)
        os.mkdir(work)
        path = make_config(self.folder, self.z_pos, self.top, self.zmax)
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
        end = time.monotonic() + 600.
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
        self.assertEqual(remap.get_status(0.)['holder'], 'a')
        remap.release('a')
        remap.release('a')
        remap.acquire('b')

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
            # It touched the bed at 120 C and printed at 180
            z = p.query('toolhead')['position'][2]
            self.assertAlmostEqual(pos['z'] - z, 60. * .2 / 274, delta=.01)
            # Creality's board-side Z homing was used, never more than the
            # Hi's 15 mm safe_rising_dist (12000 steps) per command
            z_cmds = [e for e in p.hi.traffic.events
                      if e['dir'] == 'in' and e.get('name') in
                      ('config_z_align_up', 'config_z_align_up_add',
                       'query_z_align_up')]
            self.assertTrue(z_cmds)
            q = [e['msg'] for e in z_cmds
                 if e['name'] == 'query_z_align_up']
            self.assertTrue(q)
            limits = [int(m) for m in
                      re.findall(r'risingDist=(\d+)', '\n'.join(q))]
            self.assertLessEqual(max(limits), 12000)
            self.assertGreater(min(limits), 0)

    def test_false_touches_are_felt_again(self):
        with Printer('probe_false') as p:
            p.start(PRINT + "END_PRINT\n")
            stats = p.wait('complete', 'error')
            self.assertEqual(stats['state'], 'complete', stats)
            self.assert_safe(p)
            log = pathlib.Path(p.tmp.name, "work", "klippy.log").read_text()
            self.assertGreater(log.count("felt something"), 3)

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

    def assert_homed(self, printer):
        printer.gcode("M400")
        self.assertEqual(printer.query('toolhead')['homed_axes'], 'xyz')
        self.assertEqual(printer.hi.traffic.broken_rules, [])
        pos = printer.machine.pos
        self.assertAlmostEqual(pos['z'], 10., delta=.3)
        self.assertAlmostEqual(pos['z'], pos['z1'], delta=.05)

    def test_home_twice(self):
        with Printer() as p:
            p.gcode("G28")
            p.gcode("G1 Z60 F1200")
            p.gcode("M84")
            p.gcode("G28")
            self.assert_homed(p)

    def test_home_after_failed_probe(self):
        with Printer() as p:
            p.gcode("G28")
            normal = p.machine.scenario
            for motors_off in (False, True):
                p.machine.scenario = Scenario('probe_never')
                with self.assertRaisesRegex(Exception, "No trigger on probe"):
                    p.gcode("G28 Z")
                p.machine.scenario = normal
                if motors_off:
                    p.gcode("M84")
                p.gcode("HI_HOME_Z_UP")
                p.gcode("G28 Z")
                self.assert_homed(p)

    def test_first_homing_ever(self):
        with Printer(z_pos=None) as p:
            p.gcode("G28")
            self.assert_homed(p)

    def test_wrong_remembered_z(self):
        # Gantry lowered by hand: it keeps looking for the top
        with Printer(z_pos=200.) as p:
            p.gcode("G28")
            self.assert_homed(p)

    def test_already_at_top_with_old_remembered_z(self):
        # One switch dead: the climb must start from the top, not from 150
        with Printer(z_pos=150.) as p:
            p.machine.pos['z'] = p.machine.pos['z1'] = 310.
            p.stuck(('z1',), False)
            with self.assertRaisesRegex(Exception, "Z top switches not found"):
                p.gcode("HI_HOME_Z_UP")
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_top_position_too_low_is_safe(self):
        with Printer(z_pos=None, top=294.) as p:
            with self.assertRaisesRegex(Exception, "No trigger on probe"):
                p.gcode("G28")
            self.assertEqual(p.hi.traffic.broken_rules, [])
            self.assertGreater(p.machine.pos['z'], 10.)

    def test_no_probing_until_calibrated(self):
        # The config as shipped
        with Printer(z_pos=None, top=None) as p:
            for cmd in ("G28", "G28 Z", "HI_HOME_Z_UP\nHI_PROBE_Z_ZERO"):
                with self.assertRaisesRegex(Exception, "Calibrate the Z top"):
                    p.gcode(cmd)
            self.assertGreater(p.machine.pos['z'], 100.)
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_levels_the_two_sides(self):
        with Printer() as p:
            pos = p.machine.pos
            file = pathlib.Path(p.folder, "stepper_adjustment.json")
            for left, right in ((.55, 0.), (0., .35)):
                file.write_text(json.dumps({'stepper_z_adjustment': left,
                                            'stepper_z1_adjustment': right}))
                p.gcode("HI_HOME_Z_UP")
                self.assertAlmostEqual(pos['z'], 307. + left, delta=.02)
                self.assertAlmostEqual(pos['z1'], 307. + right, delta=.02)
            p.gcode("G28")
            self.assertAlmostEqual(pos['z1'] - pos['z'], .35, delta=.02)
            for text in ("{}", "nonsense"):
                file.write_text(text)
                p.gcode("HI_HOME_Z_UP")
                self.assertAlmostEqual(pos['z'], pos['z1'], delta=.02)
            file.write_text(json.dumps({'stepper_z_adjustment': 3.,
                                        'stepper_z1_adjustment': 0.}))
            with self.assertRaisesRegex(Exception, "more than 2 mm apart"):
                p.gcode("HI_HOME_Z_UP")
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_never_above_the_switches(self):
        with mock.patch.object(machine, 'Z_TOP', 294.6), \
                Printer(top=294.6) as p:
            p.gcode("G28")
            with self.assertRaisesRegex(Exception, "out of range"):
                p.gcode("G1 Z300 F1200")
            p.gcode("G1 Z294 F1200")
            p.gcode("M400")
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_shutdown_forgets_z(self):
        with Printer() as p:
            p.gcode("HI_HOME_Z_UP")
            path = pathlib.Path(p.folder, "hi_z_pos.json")
            self.assertTrue(path.exists())
            p.klippy.request('emergency_stop', {})
            end = time.monotonic() + 10
            while path.exists() and time.monotonic() < end:
                time.sleep(.1)
            self.assertFalse(path.exists())

    def test_calibrate_top_position(self):
        # The steps in config/printer.cfg, with the config as shipped
        with mock.patch.object(machine, 'Z_TOP', 297.), \
                Printer(z_pos=None, top=None) as p:
            p.gcode("G28 X Y")
            p.gcode("G90")
            p.gcode("G1 X130 Y130 F6000")
            p.gcode("G1 Z20 F1200")
            p.gcode("G1 Z-3 F300")
            p.gcode("M400")
            self.assertAlmostEqual(p.machine.pos['z'], 0., delta=.05)
            p.gcode("HI_Z_TOP_CALIBRATE")
            saved = p.query('configfile')['save_config_pending_items']
            self.assertAlmostEqual(
                float(saved['hi_z_align']['top_position']), 297., delta=.01)
            p.gcode("M84")
            with self.assertRaisesRegex(Exception, "Run HI_HOME_Z_UP first"):
                p.gcode("HI_Z_TOP_CALIBRATE")
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_find_top_position(self):
        # Real Hi: stock's number is 294.68, measured from 10 mm below the
        # switches, and the switches were 304.18 mm above the bed
        with mock.patch.object(machine, 'Z_TOP', 304.18), \
                Printer(z_pos=None, top=None, zmax=294.68) as p:
            with self.assertRaisesRegex(Exception, "Run G28 X Y first"):
                p.gcode("HI_Z_TOP_FIND")
            p.gcode("G28 X Y")
            p.gcode("G1 X130 Y130 F12000")
            p.gcode("HI_Z_TOP_FIND")
            saved = p.query('configfile')['save_config_pending_items']
            self.assertAlmostEqual(
                float(saved['hi_z_align']['top_position']), 304.18, delta=.02)
            p.machine.scenario = Scenario('probe_never')
            with self.assertRaisesRegex(Exception, "No trigger on probe"):
                p.gcode("HI_Z_TOP_FIND")
            self.assertGreater(p.machine.nozzle_z(), -1.6)
        with Printer(z_pos=None, top=None) as p:
            p.gcode("G28 X Y")
            with self.assertRaisesRegex(Exception, "own height was not found"):
                p.gcode("HI_Z_TOP_FIND")
            self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_last_move_before_board_homing_is_up(self):
        # z_align drives the direction pins itself. The fake can't show a
        # wrong direction, so check what was sent: the last normal move
        # before it must go the other way than the back-off after it.
        with Printer() as p:
            p.gcode("HI_HOME_Z_UP")
            msgs = [e['msg'] for e in p.hi.traffic.events
                    if e['dir'] == 'in' and e.get('src') == 'mcu'
                    and 'msg' in e]
            self.assertEqual(
                [m for m in msgs if 'query_z_align_up' in m][1:], [])
            query = [i for i, m in enumerate(msgs)
                     if 'query_z_align_up' in m][0]
            for pin in ('PB4', 'PB6'):
                oid = [re.search(r'oid=(\d+)', m).group(1) for m in msgs
                       if m.startswith('config_stepper ')
                       and 'step_pin=%s ' % (pin,) in m][0]
                dirs = [(i, m[-1]) for i, m in enumerate(msgs)
                        if m.startswith('set_next_step_dir oid=%s ' % (oid,))]
                before = [d for i, d in dirs if i < query]
                after = [d for i, d in dirs if i > query]
                self.assertTrue(before and after)
                self.assertNotEqual(before[-1], after[0])

    def check_print_fails(self, scenario, messages, stuck=None, broken=[]):
        if isinstance(messages, str):
            messages = (messages,)
        with Printer(scenario) as p:
            if stuck is not None:
                p.stuck(*stuck)
            p.start(PRINT + "END_PRINT\n")
            stats = p.wait('complete', 'error')
            self.assertEqual(stats['state'], 'error', stats)
            self.assertTrue(any(m in stats['message'] for m in messages),
                            stats)
            self.assertEqual(p.hi.traffic.broken_rules, broken)
            self.assertEqual(p.machine.heaters_on(), [])

    def test_motor_does_not_wake(self):
        self.check_print_fails('motor_no_wake', "does not answer")

    def test_probe_never(self):
        # NOZ_CLEAR finds out: it goes on to Z -4, and the fake's pad is at -1.5
        self.check_print_fails('probe_never', "No trigger", broken=[
            "nozzle pushed more than 1 mm into the bed"])

    def test_probe_early(self):
        self.check_print_fails('probe_early', "touched something")

    def test_probe_uneven(self):
        self.check_print_fails('probe_uneven', "samples_tolerance")

    def test_all_switches_stuck(self):
        self.check_print_fails('endstop_already', "stuck")

    def test_x_switch_stuck(self):
        self.check_print_fails('normal', "still triggered after retract",
                               ('x', True))

    def test_x_switch_dead(self):
        # PR #6 review: stall homing can end with either message
        self.check_print_fails('normal',
                               ("No trigger on stepper_x",
                                "Communication timeout during homing"),
                               ('x', False))

    def test_one_z_switch_stuck(self):
        self.check_print_fails('normal', "A Z top switch is stuck",
                               (('z1',), True))

    def test_one_z_switch_dead(self):
        self.check_print_fails('normal', "Z top switches not found",
                               (('z',), False))

    def test_both_z_switches_dead(self):
        # Looks the same as a gantry that was lowered by hand, so it climbs
        # on and pushes against the top until the full travel is done
        self.check_print_fails('normal', "Z top switches not found",
                               (('z', 'z1'), False), broken=[
                                   "Z driven more than 1 mm past the top (310)"])


if __name__ == '__main__':
    unittest.main()
