# Read a Klipper config (with [include ...]) the way the fake needs it, and
# make a copy that points every board and the motor line at the fake.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import configparser
import glob
import io
import os
import re
import shutil
import tempfile

# Hi file (printer.cfg) / HARDWARE.md: the X/Y motor RS-485 line
MOTOR_SERIAL = '/dev/ttyS5'
# INTERFACES.md: agent 2's motor section
MOTOR_SECTION = 'hi_motor'


def _read_text(path, seen):
    path = os.path.abspath(path)
    if path in seen:
        raise ValueError("config include loop at %s" % (path,))
    seen = seen | {path}
    with open(path) as f:
        text = f.read()
    # Klipper stops reading at the SAVE_CONFIG block's comment lines; they
    # are comments, so configparser skips them anyway.
    out = []
    section_re = re.compile(r'^\[include\s+(.+?)\]\s*$')
    for line in text.splitlines():
        m = section_re.match(line.strip())
        if m:
            pattern = os.path.join(os.path.dirname(path), m.group(1).strip())
            for inc in sorted(glob.glob(pattern)):
                out.append(_read_text(inc, seen))
            out.append('[fake_hi_after_include %d]' % (len(out),))
            continue
        out.append(line)
    return '\n'.join(out)


class Config:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        cp = configparser.RawConfigParser(
            strict=False, inline_comment_prefixes=(';', '#'))
        cp.optionxform = str
        cp.read_file(io.StringIO(_read_text(path, set())), path)
        self.sections = {}
        for name in cp.sections():
            if name.startswith('fake_hi_after_include'):
                continue
            sec = self.sections.setdefault(name, {})
            sec.update(cp.items(name))

    def get(self, section, key, default=None):
        return self.sections.get(section, {}).get(key, default)

    def getfloat(self, section, key, default=None):
        v = self.get(section, key)
        if v is None:
            return default
        return float(v)

    def mcu_names(self):
        names = []
        for sec in self.sections:
            if sec == 'mcu':
                names.append('mcu')
            elif sec.startswith('mcu '):
                names.append(sec[4:].strip())
        return names


def parse_pin(desc, default_mcu='mcu'):
    """'^!nozzle_mcu:PB13' -> ('nozzle_mcu', 'PB13', invert, pullup)."""
    desc = desc.strip()
    invert = pullup = False
    while desc and desc[0] in '^~!':
        if desc[0] == '!':
            invert = not invert
        else:
            pullup = True
        desc = desc[1:].strip()
    mcu = default_mcu
    if ':' in desc:
        mcu, desc = [s.strip() for s in desc.split(':', 1)]
    return mcu, desc, invert, pullup


def copy_for_fake(cfg_path, out_dir, ports, motor_port):
    """Copy the config folder to out_dir with each [mcu] serial set to the
    fake board's port and the motor line set to the fake motor line.
    Returns the path of the copied main config file."""
    src_dir = os.path.dirname(os.path.abspath(cfg_path))
    dst_dir = os.path.join(out_dir, 'config')
    out_real = os.path.realpath(out_dir)
    if (out_real + os.sep).startswith(os.path.realpath(src_dir) + os.sep) \
            or os.path.realpath(src_dir) == os.path.realpath(
                tempfile.gettempdir()):
        raise ValueError("put the config in a folder of its own: the fake"
                         " copies the whole folder (%s)" % (src_dir,))
    shutil.copytree(src_dir, dst_dir, ignore=shutil.ignore_patterns(
        '*.log', '*.serial', '__pycache__'))
    for path in glob.glob(os.path.join(dst_dir, '**', '*.cfg'),
                          recursive=True):
        with open(path) as f:
            lines = f.read().split('\n')
        section = None
        motor_header = None
        motor_has_serial = False
        for i, line in enumerate(lines):
            m = re.match(r'^\[([^\]]+)\]', line)
            if m:
                section = m.group(1).strip()
                if section == MOTOR_SECTION:
                    motor_header = i
                continue
            if section == MOTOR_SECTION and re.match(r'^serial\s*[:=]', line):
                motor_has_serial = True
            if section is None:
                continue
            name = None
            if section == 'mcu':
                name = 'mcu'
            elif section.startswith('mcu '):
                name = section[4:].strip()
            km = re.match(r'^(serial|canbus_uuid)\s*[:=]', line)
            if name is not None and km and name in ports:
                lines[i] = 'serial: %s' % (ports[name],)
                continue
            if MOTOR_SERIAL in line:
                lines[i] = line.replace(MOTOR_SERIAL, motor_port)
        if motor_header is not None and not motor_has_serial:
            # [hi_motor] uses /dev/ttyS5 when it has no serial line
            lines.insert(motor_header + 1, 'serial: %s' % (motor_port,))
        with open(path, 'w') as f:
            f.write('\n'.join(lines))
    return os.path.join(dst_dir, os.path.basename(cfg_path))
