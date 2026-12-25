# Run hi_probe against agent 1's live fake Hi when fake_hi/ is present.
# Skipped while either fake_hi/ or hi_io_remap.py is not on this branch.
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
FAKE_HI = ROOT / "fake_hi"
REMAP = ROOT / "klipper" / "klippy" / "extras" / "hi_io_remap.py"
SKIP = (os.environ.get("FAKE_HI_SKIP_LIVE") == "1"
        or not (FAKE_HI / "run.py").exists()
        or not REMAP.exists())


def make_config(text, path, uneven=False):
    text = text.replace("max_z_velocity: 10", "max_z_velocity: 100")
    text = text.replace(
        "endstop_pin: PB15\nposition_endstop: 310\nposition_max: 310\n"
        "position_min: -5\nhoming_positive_dir: true",
        "endstop_pin: probe:z_virtual_endstop\nposition_max: 310\n"
        "position_min: -5")
    # Hi config stepper_z1 has no endstop_pin; dual Z follows Z via probe.
    text = text.replace(
        "[stepper_z1]\n"
        "# Hi file: step PB6, dir PB5, enable !PA11. HARDWARE.md: top switch PB14.\n"
        "step_pin: PB6\ndir_pin: PB5\nenable_pin: !PA11\nendstop_pin: PB14\n",
        "[stepper_z1]\nstep_pin: PB6\ndir_pin: PB5\nenable_pin: !PA11\n")
    text = text.replace(
        "[mcu rpi]\n# Hi file: /tmp/klipper_host_mcu\n"
        "serial: /tmp/klipper_host_mcu",
        "[mcu rpi]\nserial: /tmp/klipper_host_mcu\nbaud: 115200")
    samples = 3 if uneven else 1
    tol = 0.1 if uneven else 0.5
    retries = 0 if uneven else 5
    text += """
[hi_io_remap]

[hi_probe]
z_offset: 0
speed: 5
samples: %d
samples_result: median
samples_tolerance: %s
samples_tolerance_retries: %d
step_swap_pin: !PC7
pres_swap_pin: nozzle_mcu:PA15
pres_cs0_pin: nozzle_mcu:PB13, nozzle_mcu:PB14
pres_tri_hold: 4000, 10000, 500

[bed_mesh]
speed: 100
horizontal_move_z: 3
mesh_min: 40, 40
mesh_max: 220, 220
probe_count: 3, 3
""" % (samples, tol, retries)
    pathlib.Path(path).write_text(text)


def run_fake(d, scenario, cfg, gcode):
    report = os.path.join(d, scenario + ".json")
    proc = subprocess.run(
        [sys.executable, str(FAKE_HI / "run.py"), "--scenario", scenario,
         "--config", cfg, "--gcode", gcode, "--report", report,
         "--timeout", "180"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=300)
    import json
    with open(report) as f:
        rep = json.load(f)
    return proc.returncode, rep, proc.stderr.decode()


@unittest.skipIf(SKIP, "fake_hi or hi_io_remap.py not present")
class HiProbeFakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.base = (FAKE_HI / "samples" / "test_printer.cfg").read_text()
        self.cfg = os.path.join(self.d, "printer.cfg")
        make_config(self.base, self.cfg)
        self.uneven_cfg = os.path.join(self.d, "uneven.cfg")
        make_config(self.base, self.uneven_cfg, uneven=True)
        self.probe_gc = os.path.join(self.d, "probe.gc")
        pathlib.Path(self.probe_gc).write_text(
            "SET_KINEMATIC_POSITION X=133 Y=133 Z=150\n"
            "G1 Z5 F6000\nPROBE\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_probe_scenarios(self):
        rc, rep, _ = run_fake(self.d, "normal", self.cfg, self.probe_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])
        self.assertAlmostEqual(rep["position"]["z"], 0., delta=0.2)

        rc, rep, _ = run_fake(self.d, "probe_never", self.cfg, self.probe_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])
        self.assertAlmostEqual(rep["position"]["z"], -0.6, delta=0.05)
        self.assertTrue(any("No trigger" in e
                            for e in rep["klipper_errors"]))

        rc, rep, _ = run_fake(self.d, "probe_early", self.cfg, self.probe_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])
        self.assertTrue(any("early-trigger limit" in e
                            for e in rep["klipper_errors"]))

        rc, rep, _ = run_fake(self.d, "probe_uneven", self.uneven_cfg,
                              self.probe_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])
        self.assertTrue(any("samples_tolerance" in e
                            for e in rep["klipper_errors"]))

    def test_mesh_and_g28(self):
        mesh_gc = os.path.join(self.d, "mesh.gc")
        pathlib.Path(mesh_gc).write_text(
            "SET_KINEMATIC_POSITION X=133 Y=133 Z=150\n"
            "G1 Z10 F6000\nBED_MESH_CALIBRATE\n")
        rc, rep, _ = run_fake(self.d, "normal", self.cfg, mesh_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])

        fast = os.path.join(self.d, "fast.cfg")
        pathlib.Path(fast).write_text(
            pathlib.Path(self.cfg).read_text().replace("speed: 5\n",
                                                       "speed: 50\n"))
        g28_gc = os.path.join(self.d, "g28.gc")
        pathlib.Path(g28_gc).write_text(
            "SET_KINEMATIC_POSITION X=133 Y=133 Z=150\n"
            "G1 Z300 F6000\nG28 Z\n")
        rc, rep, _ = run_fake(self.d, "normal", fast, g28_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])

        rc, rep, _ = run_fake(self.d, "probe_never", fast, g28_gc)
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["broken_rules"], [])
        self.assertAlmostEqual(rep["position"]["z"], -0.6, delta=0.05)


if __name__ == "__main__":
    unittest.main()
