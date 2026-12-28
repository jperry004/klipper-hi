# A built install_hi.py from a release, on a pretend copy of the Hi's files:
# install in one paste, back to stock, undo, stock files unchanged.
# Only runs when HI_RELEASE_FILE names the file:
#   HI_RELEASE_FILE=install_hi.py python3 -m unittest tests.test_release_file
# The file's c_helper.so is built for the Hi's ARM computer, and there are no
# boards here. So the test swaps in this computer's c_helper.so and a
# stand-in Klipper, and checks the rest of the package as it is.
import base64
import io
import os
import re
import sys
import tarfile
import unittest

from test_switch_hi_copy import GOOD_RESTART, NEW_KLIPPY, REPO, HiCopy, \
    host_c_helper

sys.path.insert(0, str(REPO / 'install'))
import make_installer  # noqa: E402

FILE = os.environ.get('HI_RELEASE_FILE')
PKG = 'klipper-hi-package/'


def package(text):
    data = re.search(r'DATA = """\n(.*?)\n"""', text, re.S).group(1)
    return tarfile.open(fileobj=io.BytesIO(base64.b64decode(data)))


def arm_library(data):
    # ELF, 32 bit, machine 0x28 (ARM)
    return (data[:5] == b'\x7fELF\x01'
            and int.from_bytes(data[18:20], 'little') == 0x28)


@unittest.skipUnless(FILE, "HI_RELEASE_FILE not set")
class ReleaseFileTest(unittest.TestCase):
    def setUp(self):
        with open(FILE) as f:
            self.text = f.read()
        self.tar = package(self.text)
        self.files = {m.name: self.tar.extractfile(m).read()
                      for m in self.tar.getmembers() if m.isfile()}

    def test_package_holds_what_the_printer_needs(self):
        for name in ('klipper/klippy/klippy.py', 'tools/hi_switch.py',
                     'tools/klipper_hi.init', 'config/printer.cfg',
                     'config/options.cfg', 'LICENSE'):
            self.assertIn(PKG + name, self.files)
        for abi in ('softfp', 'hardfp'):
            self.assertTrue(arm_library(
                self.files[PKG + 'lib/c_helper-%s.so' % (abi,)]), abi)
        options = self.files[PKG + 'config/options.cfg'].decode()
        self.assertIn('variable_cancel_pauses_first: 0\n', options)
        self.assertIn('\n#[include ramming.cfg]\n', options)
        # Nothing else is a library
        libs = [n for n in self.files if n.endswith('.so')]
        self.assertEqual(len(libs), 2, libs)

    def stand_in(self):
        """The same file, with this computer's c_helper.so and a stand-in
        Klipper, because there is no Hi computer and no boards here."""
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode='w:gz') as tar:
            for member in self.tar.getmembers():
                data = self.files.get(member.name)
                if member.name == PKG + 'lib/c_helper-softfp.so':
                    data = host_c_helper().read_bytes()
                elif member.name == PKG + 'klipper/klippy/klippy.py':
                    data = NEW_KLIPPY.encode()
                if data is not None:
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
                else:
                    tar.addfile(member)
        return make_installer.text(out.getvalue())

    def test_install_back_to_stock_and_undo(self):
        import subprocess
        hi = HiCopy()
        self.addCleanup(hi.close)
        before = hi.stock_snapshot()
        (hi.root / 'new.json').write_text(
            '{"state": "ready", "print": "standby",'
            ' "targets": {"extruder": 0, "heater_bed": 0}}')
        hi.boot_stock()
        res = subprocess.run(
            [str(hi.root / 'usr/share/klippy-env/bin/python'), '-'],
            env=hi.env, input=self.stand_in().replace('\n', '\r\n').encode(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=200)
        out = res.stdout.decode()
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("CFS", out)
        self.assertIn("Board firmware: the tested versions.", out)
        self.assertIn("New Klipper is ready.", out)
        self.assertEqual(hi.events(), GOOD_RESTART + ['start new'])
        base = hi.root / 'mnt/UDISK/klipper-hi'
        self.assertEqual(
            (base / 'config/options.cfg').read_bytes(),
            self.files[PKG + 'config/options.cfg'])
        hi.clear_events()
        code, out = hi.run('switch', 'stock', '--board-restart')
        self.assertEqual(code, 0, out)
        self.assertIn("Stock Klipper is ready.", out)
        code, out = hi.run('switch', 'verify')
        self.assertEqual(code, 0, out)
        code, out = hi.run('undo')
        self.assertEqual(code, 0, out)
        self.assertIn("klipper-hi is removed", out)
        self.assertFalse(base.exists())
        self.assertEqual(hi.stock_snapshot(), before)


if __name__ == '__main__':
    unittest.main()
