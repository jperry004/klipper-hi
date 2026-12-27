# fake_hi/serve.py: starts, answers on its socket, prints a file and stops.
# Slow: set FAKE_HI_SKIP_LIVE=1 to skip it.
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "install"))

import hi_switch as hs  # noqa: E402


@unittest.skipIf(os.environ.get('FAKE_HI_SKIP_LIVE') == '1',
                 "FAKE_HI_SKIP_LIVE=1")
class ServeTest(unittest.TestCase):
    def test_serves_until_stopped(self):
        with tempfile.TemporaryDirectory() as data:
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "fake_hi/serve.py"), data],
                stdout=subprocess.PIPE, universal_newlines=True)
            self.addCleanup(proc.stdout.close)
            self.addCleanup(proc.kill)
            self.assertIn("Klipper is ready", proc.stdout.readline())
            folder = pathlib.Path(data)
            conf = (folder / "config/moonraker.conf").read_text()
            sock = re.search("klippy_uds_address: (.*)", conf).group(1)
            (folder / "gcodes/x.gcode").write_text("M117 hello\n")
            hs.api(sock, 'gcode/script',
                   {'script': "SDCARD_PRINT_FILE FILENAME=x.gcode"}, 30.)
            time.sleep(2.)
            st = hs.query(sock, {'print_stats': None, 'display_status': None})
            self.assertEqual(st['print_stats']['state'], 'complete')
            self.assertEqual(st['display_status']['message'], 'hello')
            self.assertTrue((folder / "config/klipper-hi/macros.cfg").exists())
            proc.send_signal(signal.SIGTERM)
            proc.wait(20)
            self.assertFalse((folder / "config/klipper-hi").is_symlink())


if __name__ == '__main__':
    unittest.main()
