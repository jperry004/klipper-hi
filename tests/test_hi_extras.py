# Pause on a motor fault, Cancel pauses first, load and unload, cold grab,
# buzzer and ramming: real prints on the live fake Hi.
# Slow: set FAKE_HI_SKIP_LIVE=1 to run only the fast checks.
import contextlib
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import test_hi_config as hi_config  # noqa: E402
from fakehi import machine  # noqa: E402
from fakehi.klipper_api import KlipperError  # noqa: E402
from fakehi.motors import ERR_TRACKING  # noqa: E402

MAKE_CONFIG = hi_config.make_config
# A shorter start than a sliced file's (test_hi_config prints a whole one)
START = """
M140 S30
M104 S180
G28
%s
PRINT_PREPARED
START_PRINT EXTRUDER_TEMP=180 BED_TEMP=30
T0
G90
M83
G1 Z0.4 F600
"""
LONG = ("G1 X200 Y100 E1 F3000\nG1 X200 Y160 E1\nG1 X100 Y160 E1\n"
        "G1 X100 Y100 E1\n" * 60) + "END_PRINT\n"
RAM = ("REMOVE_PART_DYNAMIC CENTER_X=130 CENTER_Y=100 TOP_Z=40"
       " PART_MIN_X=80 PART_MAX_X=180 PART_MAX_Y=130 %s\nEND_PRINT\n")


class RammingFastTest(unittest.TestCase):
    def test_file_check(self):
        # With the whole 10 minute cool-down
        with tempfile.TemporaryDirectory() as folder:
            gcode = os.path.join(folder, "test.gcode")
            pathlib.Path(gcode).write_text(START % "" + RAM % "")
            report = hi_config.check(MAKE_CONFIG(folder), gcode)
            self.assertTrue(report['passed'], report)


@unittest.skipIf(hi_config.SKIP, "FAKE_HI_SKIP_LIVE=1")
class ExtrasTest(unittest.TestCase):
    def printer(self, options=None):
        """A printer with a folder for a buzzer, and a quicker mesh.
        options: another options.cfg, such as the release's."""
        def quicker(folder, *args):
            path = MAKE_CONFIG(folder, *args)
            if options:
                shutil.copy(str(options), folder + "/options.cfg")
            os.makedirs(folder + "/pwm/pwm6")
            text = pathlib.Path(path).read_text()
            for old, new in (
                    ("[hi_beeper]\n",
                     "[hi_beeper]\npwm_chip: %s/pwm\n" % (folder,)),
                    ("probe_count: 5, 5\n", "probe_count: 3, 3\n")):
                assert text.count(old) == 1, old
                text = text.replace(old, new)
            pathlib.Path(path).write_text(text)
            return path
        hi_config.make_config = quicker
        self.addCleanup(setattr, hi_config, 'make_config', MAKE_CONFIG)
        return hi_config.Printer()

    def pwm(self, p, name):
        try:
            return pathlib.Path(p.folder, "pwm", "pwm6", name).read_text()
        except OSError:
            return None

    def said(self, p, text):
        return sum(text in line for line in p.klippy.output)

    def until(self, p, check, seconds=300.):
        end = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), end, p.klippy.output[-20:])
            time.sleep(.1)

    def printing(self, p, extra=""):
        """Start a long print and wait until it lays down plastic."""
        p.start(START % (extra,) + LONG)
        self.until(p, lambda: p.query('hi_motor')['fault_pause'])
        time.sleep(4.)

    def cancel(self, p):
        # As Moonraker does it
        p.klippy.request('pause_resume/cancel', {}, timeout=60.)

    def state(self, p):
        return p.klippy.request('info', {})['state']

    def filament(self, p, present):
        real = type(p.machine).read_pin
        p.machine.read_pin = lambda mcu, pin: (
            int(not present) if (mcu, pin) == ('nozzle_mcu', 'PB15')
            else real(p.machine, mcu, pin))

    def clean(self, p):
        self.assertEqual(p.hi.traffic.broken_rules, [])

    def test_fault_pauses_and_resumes(self):
        with self.printer() as p:
            self.printing(p, "BED_MESH_CALIBRATE")
            mesh = p.query('bed_mesh')['profile_name']
            self.assertTrue(mesh)
            p.hi.bus.fault('x')
            p.wait('paused')
            p.gcode("M400")
            time.sleep(.5)
            self.assertEqual(self.state(p), 'ready')
            self.assertTrue(self.said(p, "Pausing the print"))
            self.assertEqual(p.query('hi_motor')['lost'], ['x'])
            self.assertAlmostEqual(p.machine.pos['z'], 50., delta=1.)
            self.assertEqual(p.query('extruder')['target'], 140.)
            self.assertEqual(p.query('heater_bed')['target'], 30.)
            self.assertEqual(self.pwm(p, 'period'), str(10**9 // 4200))
            # Only Z moved: Y is where the print stopped, not at the back
            self.assertLess(p.machine.position()['y'], 200.)
            p.gcode("RESUME")
            self.assertEqual(p.query('hi_motor')['lost'], [])
            self.assertEqual(p.query('bed_mesh')['profile_name'], mesh)
            self.assertTrue(p.query('hi_motor')['fault_pause'])
            self.assertFalse(p.hi.bus.has_fault('x'))
            time.sleep(3.)
            self.assertEqual(p.query('print_stats')['state'], 'printing')
            # The head is where Klipper thinks it is again
            p.gcode("PAUSE")
            p.gcode("M400")
            time.sleep(.5)
            self.assertAlmostEqual(p.machine.position()['x'], 0., delta=.1)
            self.assertAlmostEqual(p.machine.position()['y'], 260., delta=.1)
            self.clean(p)

    def test_fault_then_cancel(self):
        with self.printer() as p:
            self.printing(p)
            p.hi.bus.fault('y')
            p.wait('paused')
            before = p.query('toolhead')['position'][:2]
            self.cancel(p)
            p.wait('cancelled')
            # X and Y are not driven with a motor that lost its place
            self.assertEqual(p.query('toolhead')['position'][:2], before)
            self.assertEqual(p.query('toolhead')['homed_axes'], '')
            self.assertEqual(p.machine.heaters_on(), [])
            self.clean(p)

    def test_fault_that_stays_keeps_it_paused(self):
        with self.printer() as p:
            self.printing(p)
            p.hi.bus.fault('x')
            p.wait('paused')
            motor = type(p.hi.bus.motor('x'))
            motor.error = property(
                lambda m: ERR_TRACKING if m.axis == 'x' else 0,
                lambda m, value: None)
            self.addCleanup(delattr, motor, 'error')
            with self.assertRaises(Exception) as e:
                p.gcode("RESUME")
            self.assertIn("will not clear", str(e.exception))
            self.assertEqual(p.query('print_stats')['state'], 'paused')
            self.assertTrue(p.query('pause_resume')['is_paused'])
            self.assertEqual(p.query('hi_motor')['lost'], ['x'])
            self.clean(p)

    def test_fault_while_paused_keeps_the_print(self):
        # Somebody pushes the bed by hand, for example
        with self.printer() as p:
            self.printing(p)
            p.gcode("PAUSE")
            p.gcode("M400")
            time.sleep(2.)
            p.hi.bus.fault('y')
            self.until(p, lambda: p.query('hi_motor')['lost'] == ['y'], 10.)
            self.assertEqual(p.query('toolhead')['homed_axes'], 'xyz')
            with self.assertRaises(Exception) as e:
                p.gcode("LOAD_MATERIAL")
            self.assertIn("resume or cancel first", str(e.exception))
            p.gcode("RESUME")
            time.sleep(3.)
            self.assertEqual(p.query('print_stats')['state'], 'printing')
            self.assertEqual(p.query('hi_motor')['lost'], [])
            self.clean(p)

    def test_fault_while_probing_still_stops(self):
        with self.printer() as p:
            p.start(START % ("BED_MESH_CALIBRATE",) + LONG)
            self.until(p, lambda: self.said(p, "probe: at") > 2)
            p.hi.bus.fault('x')
            self.until(p, lambda: self.state(p) == 'shutdown', 30.)
            self.assertIn("press Firmware Restart", p.klippy.request(
                'info', {})['state_message'])
            time.sleep(3.)
            self.assertEqual(p.machine.heaters_on(), [])

    def test_first_cancel_pauses(self):
        with self.printer() as p:
            self.printing(p)
            self.cancel(p)
            self.cancel(p)  # a double press changes nothing
            p.wait('paused')
            self.assertTrue(self.said(p, "Only just paused"))
            p.gcode("RESUME")
            time.sleep(2.)
            self.assertEqual(p.query('print_stats')['state'], 'printing')
            with self.assertRaises(Exception) as e:
                p.gcode("LOAD_MATERIAL")
            self.assertIn("Pause the print first", str(e.exception))
            self.cancel(p)
            p.wait('paused')
            time.sleep(6.)
            self.cancel(p)
            p.wait('cancelled')
            self.assertEqual(p.machine.heaters_on(), [])
            self.assertFalse(p.query('hi_motor')['fault_pause'])
            self.clean(p)

    def test_release_options_cancel_at_once(self):
        with self.printer(hi_config.ROOT / "release/config/options.cfg") as p:
            self.printing(p)
            self.cancel(p)
            p.wait('cancelled')
            self.assertFalse(self.said(p, "Paused, not cancelled"))
            self.assertEqual(p.machine.heaters_on(), [])
            # Ramming is off
            objects = p.klippy.request('objects/list', {})['objects']
            self.assertIn('gcode_macro CANCEL_PRINT', objects)
            self.assertNotIn('gcode_macro REMOVE_PART_DYNAMIC', objects)
            self.clean(p)

    def test_pause_left_over_from_before(self):
        # An old pause must not keep a new print from pausing
        with self.printer() as p:
            p.gcode("PAUSE")
            self.assertTrue(p.query('pause_resume')['is_paused'])
            self.printing(p)
            self.assertFalse(p.query('pause_resume')['is_paused'])
            self.cancel(p)
            p.wait('paused')
            self.clean(p)

    def test_no_filament(self):
        with self.printer() as p:
            # No print starts without it
            self.filament(p, False)
            time.sleep(2.)
            p.start(START % "" + LONG)
            p.wait('error')
            self.assertIn("No filament", p.query('print_stats')['message'])
            self.assertEqual(p.machine.heaters_on(), [])
            self.filament(p, True)
            time.sleep(2.)
            # It runs out in a print that is hotter than 220 C
            self.printing(p)
            p.gcode("M104 S230")
            time.sleep(1.)
            self.filament(p, False)
            p.wait('paused')
            with self.assertRaises(Exception) as e:
                p.gcode("RESUME")
            self.assertIn("No filament", str(e.exception))
            self.assertTrue(p.query('pause_resume')['is_paused'])
            self.assertEqual(p.query('extruder')['target'], 140.)
            # New filament, loaded as hot as the print
            before = p.machine.pos['e']
            self.filament(p, True)
            time.sleep(2.)
            self.assertAlmostEqual(p.machine.pos['e'], before, delta=.01)
            peak = [0.]
            done = threading.Event()

            def watch():
                while not done.wait(.05):
                    peak[0] = max(peak[0], p.machine.temperatures()['nozzle'])
            thread = threading.Thread(target=watch, daemon=True)
            thread.start()
            p.gcode("LOAD_MATERIAL")
            done.set()
            thread.join(10.)
            self.assertGreater(peak[0], 228.)
            self.assertAlmostEqual(p.machine.pos['e'], before + 66., delta=.1)
            self.assertEqual(p.query('extruder')['target'], 140.)
            p.gcode("RESUME")
            time.sleep(2.)
            self.assertEqual(p.query('print_stats')['state'], 'printing')
            self.assertEqual(p.query('extruder')['target'], 230.)
            self.clean(p)

    def test_grab_load_and_unload(self):
        with self.printer() as p:
            def e():
                return p.machine.pos['e']

            def sensor():
                return p.query('filament_switch_sensor filament_sensor')
            self.filament(p, False)
            self.until(p, lambda: not sensor()['filament_detected'], 10.)
            time.sleep(2.)
            start = e()
            # HelixScreen's Hi build would run it before every load
            self.assertNotIn('gcode_macro grab_filament',
                             p.query('configfile')['settings'])
            self.assertIn('gcode_macro load_material',
                          p.query('configfile')['settings'])
            # Pushed in by hand with a cold nozzle: the gears turn 4 mm
            self.filament(p, True)
            self.until(p, lambda: e() > start + 3.9, 10.)
            time.sleep(1.)
            self.assertAlmostEqual(e() - start, 4., delta=.05)
            self.assertEqual(p.query('extruder')['target'], 0.)
            # Load turns the gears 4 mm more on the cold nozzle, because the
            # filament is new, then heats and pushes 66 mm through
            cold = []

            def watch():
                while p.machine.temperatures()['nozzle'] < 200.:
                    cold.append(e())
                    time.sleep(.05)
            thread = threading.Thread(target=watch, daemon=True)
            thread.start()
            p.gcode("LOAD_MATERIAL")
            thread.join(10.)
            self.assertAlmostEqual(max(cold) - start, 8., delta=.05)
            self.assertAlmostEqual(e() - start, 74., delta=.1)
            self.assertAlmostEqual(p.query('gcode_move')['position'][0], 0.,
                                   delta=.1)
            self.assertEqual(p.query('extruder')['target'], 0.)
            # Loaded now: another Load does not turn the cold gears, which
            # would strip the filament
            def fresh():
                return p.query('gcode_macro _HI_FILAMENT_INSERTED')['new']
            self.assertEqual(fresh(), 0)
            # The filament leaves the sensor on the way out
            top = e()

            def leave():
                while e() < top + 9. or e() > top - 80.:
                    if e() < top - 80.:
                        break
                    time.sleep(.05)
                self.filament(p, False)
            thread = threading.Thread(target=leave, daemon=True)
            thread.start()
            p.gcode("QUIT_MATERIAL")
            thread.join(10.)
            self.assertAlmostEqual(e() - top, -90., delta=.1)
            self.assertEqual(fresh(), 1)
            time.sleep(2.)
            self.assertEqual(sensor(), {'filament_detected': False,
                                        'enabled': True})
            self.assertFalse(p.query('pause_resume')['is_paused'])
            self.assertEqual(p.query('extruder')['target'], 0.)
            self.clean(p)

    def test_load_and_unload_stay_away_from_the_top(self):
        with self.printer() as p:
            def moved(before):
                return [p.machine.pos[a] - before[a]
                        for a in ('x', 'y', 'z', 'z1', 'e')]

            def near(found, wanted):
                for a, b in zip(found, wanted):
                    self.assertAlmostEqual(a, b, delta=.1)
            # Unload right after a start: up 10 mm where the head is
            before = dict(p.machine.pos)
            p.gcode("QUIT_MATERIAL")
            near(moved(before), (0., 0., 10., 10., -90.))
            self.assertEqual(p.query('toolhead')['homed_axes'], '')
            # Load: up 10 mm, then only X and Y home, for the chute. The
            # filament is new in the head, so 4 mm of cold grab come first.
            before = dict(p.machine.pos)
            p.gcode("LOAD_MATERIAL")
            near(moved(before)[2:], (10., 10., 70.))
            self.assertEqual(p.query('toolhead')['homed_axes'], 'xy')
            # G28 X Y still goes up first
            p.gcode("G28 X Y")
            p.gcode("M84")
            # At the top, and Klipper doesn't know: the switches stop the lift
            p.gcode("SET_KINEMATIC_POSITION Z=0 CLEAR_HOMED=XYZ")
            before = dict(p.machine.pos)
            p.gcode("_HI_LIFT_UNHOMED")
            for up in moved(before)[2:4]:
                self.assertLess(up, 4.1)
            p.gcode("_HI_HOME_XY_HERE")
            p.gcode("SET_KINEMATIC_POSITION Z=0 SET_HOMED=Z CLEAR_HOMED=Z")
            p.gcode("_HI_CHUTE")
            p.gcode("G28")
            self.assertEqual(p.query('toolhead')['homed_axes'], 'xyz')
            self.clean(p)

    def test_measures_input_shaping(self):
        with self.printer() as p:
            # Nothing to see in Fluidd: no advice to flash the boards
            self.assertEqual(p.query('configfile')['warnings'], [])
            p.gcode("G28")
            p.gcode("SHAPER_CALIBRATE FREQ_START=30 FREQ_END=70 HZ_PER_SEC=2")
            found = p.query('configfile')['save_config_pending_items'][
                'input_shaper']
            for axis, freq in machine.RESONANCE.items():
                self.assertAlmostEqual(float(found['shaper_freq_' + axis]),
                                       freq, delta=2.)
            self.clean(p)

    def test_buzzer(self):
        with self.printer() as p:
            p.gcode("M300 S2000 P300")
            time.sleep(.15)
            self.assertEqual(self.pwm(p, 'period'), '500000')
            self.assertEqual(self.pwm(p, 'duty_cycle'), '250000')
            self.assertEqual(self.pwm(p, 'enable'), '1')
            time.sleep(.5)
            self.assertEqual(self.pwm(p, 'enable'), '0')
            # Odd values in a file never stop it
            for line in ("M300", "M300 S0 P0", "M300 S440.5 P99999999"):
                p.gcode(line)

    def test_ramming(self):
        with self.printer() as p:
            low = []
            p.start(START % "" + RAM %
                    "WAIT=5 PEEL_HITS=1 SWEEP_HITS=1 LANES=1")
            while p.query('print_stats')['state'] in ('standby', 'printing'):
                pos = p.machine.position()
                if self.said(p, "RAM: Y") and pos['y'] < 20:
                    low.append(pos['z'])
                time.sleep(.05)
            self.assertEqual(p.query('print_stats')['state'], 'complete',
                             p.klippy.output[-5:])
            # A 40 mm part: one push at 9 mm, one at 2 mm
            self.assertAlmostEqual(min(low), 2., delta=.3)
            self.assertTrue([z for z in low if abs(z - 9.) < .3], low)
            self.assertEqual(p.machine.heaters_on(), [])
            self.clean(p)

    def test_restart_with_a_warm_nozzle(self):
        # Klipper itself leaves a heater on that runs below 5%, and then the
        # board stops itself
        with self.printer() as p:
            p.gcode("M104 S34")
            self.until(p, lambda: p.query('extruder')['temperature'] > 33.)
            self.until(p, lambda: .001 < p.query('extruder')['power'] < .045)
            with contextlib.suppress(KlipperError):
                p.gcode("RESTART")
            time.sleep(6.)
            p.klippy.connect()
            self.until(p, lambda: self.state(p) != 'startup')
            self.assertEqual(self.state(p), 'ready', p.klippy.output[-5:])
            self.assertEqual(p.machine.shutdowns, [])
            self.assertEqual(p.machine.heaters_on(), [])

    def test_setup_of_a_new_printer(self):
        # As it is after the install: nothing calibrated, only stock's number
        with mock.patch.object(machine, 'Z_TOP', 304.18), \
                hi_config.Printer(z_pos=None, top=None, zmax=294.68) as p:
            with contextlib.suppress(KlipperError):
                p.gcode("HI_SETUP BED=40 SOAK=1")
            time.sleep(6.)
            p.klippy.connect()
            self.until(p, lambda: self.state(p) != 'startup')
            self.assertEqual(self.state(p), 'ready', p.klippy.output[-5:])
            z = p.query('hi_z_align')
            self.assertTrue(z['calibrated'])
            self.assertAlmostEqual(z['top_position'], 304.18, delta=.03)
            self.assertEqual(p.machine.shutdowns, [])
            self.clean(p)

    def test_nozzle_clean(self):
        with self.printer() as p:
            p.gcode("G28 X Y")
            seen = []
            clean = threading.Thread(target=p.gcode, args=("NOZ_CLEAR\nM400",))
            clean.start()
            while clean.is_alive():
                seen.append((p.machine.position(),
                             p.machine.heaters['extruder'].temp))
                time.sleep(.02)
            pad = [(pos, temp) for pos, temp in seen if pos['y'] > 265.5
                   and pos['z'] < 0.]
            # Pressed hot along the pad, rubbed in the brush while it cooled,
            # and lifted cold
            hot = [pos['x'] for pos, temp in pad if temp > 172.]
            self.assertLess(min(hot), 104.)
            self.assertGreater(max(hot), 125.)
            brush = [(pos, temp) for pos, temp in pad if pos['x'] > 150.]
            self.assertGreater(max(pos['x'] for pos, temp in brush), 160.)
            self.assertGreater(max(pos['y'] for pos, temp in brush), 267.5)
            self.assertAlmostEqual(
                min(pos['z'] for pos, temp in brush), -1.3, delta=.1)
            self.assertLess(max(temp for pos, temp in brush), 172.)
            self.assertLess(pad[-1][1], 123.)
            self.assertGreater(min(pos['z'] for pos, temp in seen), -1.7)
            self.assertAlmostEqual(p.machine.position()['x'], -18.5, delta=.1)
            self.assertEqual(p.query('extruder')['target'], 120.)
            p.gcode("TURN_OFF_HEATERS")
            self.clean(p)

    def test_photo_after_a_print(self):
        # The owner's farm app homes Y after a print and moves the bed for a
        # photo. The camera sits on the gantry, so Z has to stay there.
        photo = "G28 Y\nG90\nG1 Y130 F6000\nM400"
        with self.printer() as p:
            p.start(START % "" + "G1 X200 Y100 E1 F3000\nEND_PRINT\n")
            self.until(p, lambda: p.query('print_stats')['state']
                       not in ('standby', 'printing'))
            self.assertEqual(p.query('print_stats')['state'], 'complete')
            z = p.machine.position()['z']
            self.assertLess(z, 60.)
            for i in range(2):
                p.gcode(photo)
                self.assertAlmostEqual(p.machine.position()['z'], z, delta=.1)
                self.assertEqual(p.query('toolhead')['homed_axes'], 'y')
                p.gcode("G1 Y260 F6000\nM400\nM84")
            # Z homes as always, and after that nobody parked the head
            p.gcode("G28\nG1 Z10 F600\nM400\nM84")
            p.gcode(photo)
            self.assertGreater(p.machine.position()['z'], 290.)
            self.clean(p)


if __name__ == '__main__':
    unittest.main()
