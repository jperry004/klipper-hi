# Make one text file that updates klipper-hi on a printer that already runs it.
# Runs on a PC:
#   python3 install/make_update.py OUT.py [BASE]
# It holds the files of klipper/ and config/ that differ from BASE, the commit
# or branch the printer was installed from (default: origin/main), all of
# install/ (as tools/, with /etc/init.d/klipper_hi) and the version that
# Fluidd shows.
# Then, on Windows ("cat" instead of "type" on Linux and Mac):
#   type OUT.py | ssh root@PRINTER "/usr/share/klippy-env/bin/python -"
import base64
import io
import os
import subprocess
import sys
import tarfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TEXT = '''# Updates klipper-hi on a printer that already runs it. Keeps its calibration.
import base64, io, os, shutil, subprocess, sys, tarfile
DEST = os.environ.get('HI_ROOT', '') + '/mnt/UDISK/klipper-hi/update'
DATA = """
%s
"""
shutil.rmtree(DEST, ignore_errors=True)
os.makedirs(DEST)
tarfile.open(fileobj=io.BytesIO(base64.b64decode(DATA))).extractall(DEST)
sys.exit(subprocess.call([sys.executable, DEST + '/update.py']))
'''


def git(*args):
    return subprocess.check_output(('git', '-C', REPO) + args).decode().split()


def version():
    """What Klipper shows as its version: it reads klippy/.version."""
    try:
        return subprocess.check_output(
            ('git', '-C', REPO, 'describe', '--tags', '--always', '--dirty'),
            stderr=subprocess.DEVNULL).decode().strip()
    except (OSError, subprocess.CalledProcessError):
        return '?'


def make(names, root=REPO, tools=True):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        tar.add(HERE + '/update.py', 'update.py')
        for name in names:
            tar.add(os.path.join(root, name), 'files/' + name)
        if tools:
            for name in sorted(os.listdir(HERE)):
                path = os.path.join(HERE, name)
                if os.path.isfile(path) and not name.endswith('.pyc'):
                    tar.add(path, 'files/tools/' + name)
        data = (version() + '\n').encode()
        info = tarfile.TarInfo('files/klipper/klippy/.version')
        info.size = len(data)
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(data))
    # Short lines, so it survives a Windows pipe
    data = base64.b64encode(buf.getvalue()).decode()
    return TEXT % '\n'.join(textwrap.wrap(data, 100))


if __name__ == '__main__':
    base = sys.argv[2] if len(sys.argv) > 2 else 'origin/main'
    names = sorted(set(
        git('diff', '--name-only', '--diff-filter=d', base, '--',
            'klipper', 'config')
        + git('ls-files', '--others', '--exclude-standard',
              'klipper', 'config')))
    with open(sys.argv[1], 'w', newline='\n') as f:
        f.write(make(names))
    print("Wrote %s (version %s) with install/ and %d files:\n%s"
          % (sys.argv[1], version(), len(names), '\n'.join(names)))
