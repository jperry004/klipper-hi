# The first-layer Z-guard (hi_z_guard): real prints on the live fake Hi.
# Slow: set FAKE_HI_SKIP_LIVE=1 to skip.
import json
import os
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import test_hi_config as hi_config  # noqa: E402

NORMAL = 310.
SOAK = 4
MAKE_CONFIG = hi_config.make_config
# The start G-code of a sliced file up to Z homing, with a bed that needs a
# soak. test_hi_config prints a whole file.
PRINT = """
M140 S50
M104 S170
G28 X Y
NOZ_CLEAR
PRINT_PREPARED
G28 Z
END_PRINT
"""


@unittest.skipIf(hi_config.SKIP, "FAKE_HI_SKIP_LIVE=1")
class ZGuardTest(unittest.TestCase):
    def printer(self, heights=(NORMAL,) * 5, soak=SOAK):
        make_config = MAKE_CONFIG

        def with_guard(folder, *args):
            path = make_config(folder, *args)
            text = pathlib.Path(path).read_text()
            assert "soak_time: 300\n" in text
            pathlib.Path(path).write_text(text.replace(
                "soak_time: 300\n", "soak_time: %d\n" % (soak,)))
            pathlib.Path(folder, "hi_z_guard.json").write_text(
                json.dumps({'heights': list(heights)}))
            return path
        hi_config.make_config = with_guard
        self.addCleanup(setattr, hi_config, 'make_config', make_config)
        return hi_config.Printer()

    def said(self, p, text):
        return sum(text in line for line in p.klippy.output)

    def wait_for(self, p, text):
        end = time.monotonic() + 200.
        while not self.said(p, text):
            self.assertLess(time.monotonic(), end, p.klippy.output)
            time.sleep(.05)

    def raise_bed(self, p, height):
        # Dirt on the nozzle makes it touch early, like a higher bed
        real = type(p.machine).bed_surface
        p.machine.bed_surface = lambda x, y: real(p.machine, x, y) + height

    def finish(self, p):
        stats = p.wait('complete', 'error', 'cancelled')
        self.assertEqual(stats['state'], 'complete', stats)
        self.assertEqual(p.hi.traffic.broken_rules, [])
        self.assertEqual(p.machine.heaters_on(), [])

    def heights(self, p):
        with open(os.path.join(p.folder, "hi_z_guard.json")) as f:
            return json.load(f)['heights']

    def test_good_print_soaks_once(self):
        # Longer than the nozzle cleaning, which comes first
        with self.printer(soak=120) as p:
            p.start(PRINT)
            self.finish(p)
            self.assertTrue(self.said(p, "Bed soak:"), p.klippy.output)
            self.assertEqual(self.said(p, "Z-guard: height OK"), 1)
            self.assertEqual(self.said(p, "Cleaning the nozzle"), 0)
            self.assertEqual(len(self.heights(p)), 6)
            self.assertAlmostEqual(self.heights(p)[-1], NORMAL, delta=.05)

    def test_dirty_nozzle_is_cleaned_again(self):
        with self.printer() as p:
            self.raise_bed(p, .2)
            p.start(PRINT)
            self.wait_for(p, "Cleaning the nozzle")
            self.assertEqual(self.said(p, "mm too high"), 1)
            self.raise_bed(p, 0.)
            self.finish(p)
            self.assertEqual(self.said(p, "Z-guard: height OK"), 1)
            self.assertAlmostEqual(self.heights(p)[-1], NORMAL, delta=.05)

    def test_still_off_prints_on_with_a_warning(self):
        for height, word in ((.2, "high"), (-.2, "low")):
            with self.subTest(word), self.printer() as p:
                self.raise_bed(p, height)
                p.start(PRINT)
                self.finish(p)
                self.assertEqual(self.said(p, "Cleaning the nozzle"), 1)
                self.assertEqual(self.said(p, "still off"), 1)
                self.assertEqual(self.said(p, "mm too " + word), 2)
                # A bad height never becomes the normal one
                self.assertEqual(self.heights(p), [NORMAL] * 5)

    def test_learns_then_starts_over(self):
        with self.printer(heights=[]) as p:
            p.start(PRINT)
            self.finish(p)
            self.assertEqual(self.said(p, "learning"), 1)
            self.assertEqual(len(self.heights(p)), 1)
            # A second print, with the motors off in between
            p.start(PRINT)
            self.finish(p)
            first, second = self.heights(p)
            self.assertAlmostEqual(first, second, delta=.03)
            p.gcode("HI_Z_GUARD_RESET")
            self.assertEqual(self.heights(p), [])

    def test_cancel_during_the_soak(self):
        with self.printer(soak=600) as p:
            p.start(PRINT)
            self.wait_for(p, "s left")
            start = time.monotonic()
            p.klippy.request('pause_resume/cancel', {})
            self.assertLess(time.monotonic() - start, 30.)
            self.assertEqual(p.query('print_stats')['state'], 'cancelled')
            time.sleep(3.)
            self.assertEqual(p.hi.traffic.broken_rules, [])
            self.assertEqual(p.machine.heaters_on(), [])

    def test_not_in_a_print(self):
        with self.printer(soak=600) as p:
            p.gcode("M140 S50")
            p.gcode("NOZ_CLEAR")
            p.gcode("G28 Z")
            self.assertEqual(self.said(p, "Bed soak:"), 0)
            self.assertEqual(self.said(p, "Z-guard:"), 0)


if __name__ == '__main__':
    unittest.main()
