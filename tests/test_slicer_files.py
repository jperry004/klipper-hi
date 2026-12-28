# Files sliced with the plain Creality Hi profiles of OrcaSlicer and Creality
# Print pass the file check, with this repo's options and the release's.
import os
import pathlib
import shutil
import tempfile
import unittest

import test_hi_config as hi_config

SAMPLES = hi_config.ROOT / "fake_hi" / "samples"
FILES = ["orca_plain_hi_profile_PLA_7m.gc", "creality_print_block_PLA_17m.gc"]
OPTIONS = {"this repo": None,
           "release": hi_config.ROOT / "release/config/options.cfg"}


class SlicerFileTest(unittest.TestCase):
    def test_plain_profiles_pass(self):
        for name in FILES:
            for kind, options in OPTIONS.items():
                with self.subTest(file=name, options=kind), \
                        tempfile.TemporaryDirectory() as folder:
                    cfg = hi_config.make_config(folder)
                    if options:
                        shutil.copy(str(options), folder)
                    gcode = os.path.join(folder, "test.gcode")
                    shutil.copy(str(SAMPLES / name), gcode)
                    report = hi_config.check(cfg, gcode)
                    self.assertTrue(report['passed'], report)


if __name__ == '__main__':
    unittest.main()
