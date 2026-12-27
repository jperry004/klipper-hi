# Make one text file that puts klipper-hi on a Hi that still runs stock
# Klipper, and switches it over without a power cycle.
# Runs on a PC (Linux or Git Bash):
#   pip install ziglang
#   python3 install/make_installer.py OUT.py
# Then, with the printer on and idle, on Windows ("cat" instead of "type" on
# Linux and Mac):
#   type OUT.py | ssh root@PRINTER "/usr/share/klippy-env/bin/python -"
# Add --untested-boards after the "-" to install on board firmware that
# klipper-hi was not tested with.
import base64
import os
import subprocess
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
TEXT = '''# Puts klipper-hi on a Creality Hi that runs stock Klipper, and starts it.
import base64, io, os, shutil, subprocess, sys, tarfile
FOLDER = os.environ.get('HI_ROOT', '') + '/mnt/UDISK'
PACKAGE = FOLDER + '/klipper-hi-package'
DATA = """
%s
"""
shutil.rmtree(PACKAGE, ignore_errors=True)
tarfile.open(fileobj=io.BytesIO(base64.b64decode(DATA))).extractall(FOLDER)
code = subprocess.call([sys.executable, PACKAGE + '/tools/hi_switch.py',
                        'setup'] + sys.argv[1:])
shutil.rmtree(PACKAGE)
sys.exit(code)
'''


def text(package):
    """The file for a package (tar.gz) that make_package.sh made."""
    return TEXT % '\n'.join(textwrap.wrap(base64.b64encode(package).decode(),
                                          120))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        package = tmp + '/package.tar.gz'
        subprocess.check_call(['sh', HERE + '/make_package.sh', package])
        with open(package, 'rb') as f:
            data = f.read()
    with open(sys.argv[1], 'w', newline='\n') as f:
        f.write(text(data))
    print("Wrote %s" % (sys.argv[1],))
