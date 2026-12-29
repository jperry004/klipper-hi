# Make one text file that puts klipper-hi on a Hi that still runs stock
# Klipper, and switches it over without a power cycle.
# Runs on a PC (Linux or Git Bash):
#   pip install ziglang
#   python3 install/make_installer.py OUT.py
# SCREEN=helix.tar.gz puts HelixScreen in it (install/get_screen.sh gets it).
# Then, with the printer on and idle, on Windows ("cat" instead of "type" on
# Linux and Mac):
#   type OUT.py | ssh root@PRINTER "cat > /mnt/UDISK/install_hi.py &&
#       /usr/share/klippy-env/bin/python /mnt/UDISK/install_hi.py"
# (in one line). At the end, before the last quote:
#   --untested-boards  install on board firmware klipper-hi wasn't tested with
#   --no-screen        leave Creality's screen on, without live values
import base64
import io
import os
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# The package is in comment lines at the end, because it is big: Python skips
# them, and the script reads them one by one from its own file.
MARK = '# ---- package ----'
TEXT = '''# Puts klipper-hi on a Creality Hi that runs stock Klipper, and starts it.
import base64, os, shutil, subprocess, sys, tarfile
FOLDER = os.environ.get('HI_ROOT', '') + '/mnt/UDISK'
PACKAGE = FOLDER + '/klipper-hi-package'
MARK = '%s'


class Package:
    def __init__(self, lines):
        self.lines, self.data = lines, b''

    def read(self, size):
        while len(self.data) < size:
            line = next(self.lines, None)
            if line is None:
                break
            self.data += base64.b64decode(line[1:])
        out, self.data = self.data[:size], self.data[size:]
        return out


if not os.path.isfile(__file__):
    sys.exit("Save this file on the printer first: use the whole command from"
             " INSTALL.md. Nothing was changed.")
print("Unpacking...", flush=True)
shutil.rmtree(PACKAGE, ignore_errors=True)
with open(__file__) as f:
    lines = iter(f)
    while next(lines).strip() != MARK:
        pass
    with tarfile.open(fileobj=Package(lines), mode='r|gz') as tar:
        tar.extractall(FOLDER)
code = subprocess.call([sys.executable, PACKAGE + '/tools/hi_switch.py',
                        'setup'] + sys.argv[1:])
shutil.rmtree(PACKAGE)
os.unlink(__file__)
sys.exit(code)
%s
%s
'''


def text(package):
    """The file for a package (tar.gz) that make_package.sh made."""
    data = base64.b64encode(package).decode()
    return TEXT % (MARK, MARK, '\n'.join('#' + data[i:i + 120] for i in
                                         range(0, len(data), 120)))


def package(text):
    """The package in such a file, open to read."""
    lines = text.split('\n' + MARK + '\n')[1].splitlines()
    return tarfile.open(fileobj=io.BytesIO(
        b''.join(base64.b64decode(line[1:]) for line in lines)))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        path = tmp + '/package.tar.gz'
        subprocess.check_call(['sh', HERE + '/make_package.sh', path])
        with open(path, 'rb') as f:
            data = f.read()
    with open(sys.argv[1], 'w', newline='\n') as f:
        f.write(text(data))
    print("Wrote %s" % (sys.argv[1],))
