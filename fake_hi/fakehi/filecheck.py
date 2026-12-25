# Fast file check: run a whole gcode file through Klipper's batch (file)
# mode, with the Hi's travel limits set in a copy of the config, so Klipper
# itself refuses any move outside them, macros included.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from . import DICTS_DIR, FAKE_HI_DIR
from .config import Config
from .machine import CUTTER_X, TRAVEL, Z_TOP

WRAPPER = os.path.join(FAKE_HI_DIR, 'fakehi', 'batch_wrapper.py')
OUT_OF_RANGE = re.compile(r'Move out of range: (-?[\d.]+) (-?[\d.]+) '
                          r'(-?[\d.]+)')
SAVE_CONFIG_MARK = '#*# <---------------------- SAVE_CONFIG'


def _limits(cfg, allow_cutter, notes):
    """The [stepper_*] limits to force on the config copy."""
    want = {'stepper_x': (TRAVEL['x'][0],
                          TRAVEL['x'][1] if allow_cutter else CUTTER_X),
            'stepper_y': TRAVEL['y'],
            'stepper_z': (None, Z_TOP)}
    out = {}
    for sec, (lo, hi) in want.items():
        s = cfg.sections.get(sec)
        if s is None:
            notes.append("no [%s] in the config" % (sec,))
            continue
        cmin = float(s.get('position_min', 0.))
        cmax = float(s['position_max']) if 'position_max' in s else None
        endstop = s.get('position_endstop')
        endstop = float(endstop) if endstop is not None else None
        new_lo = cmin if lo is None else max(cmin, lo)
        new_hi = hi if cmax is None else min(cmax, hi)
        if lo is not None and cmin < lo:
            notes.append("config lets %s go to %g, below the Hi's %g"
                         % (sec, cmin, lo))
        if cmax is not None and cmax > (TRAVEL['x'][1] if sec == 'stepper_x'
                                        else hi):
            notes.append("config lets %s go to %g, past the Hi's limit"
                         % (sec, cmax))
        if endstop is not None and not new_lo <= endstop <= new_hi:
            # Klipper refuses an end stop outside the limits; keep the
            # config's own limit on that side
            if endstop > new_hi:
                new_hi = cmax
            else:
                new_lo = cmin
            notes.append("%s position_endstop %g is outside the checked"
                         " limits, so that side is not checked"
                         % (sec, endstop))
        out[sec] = (new_lo, new_hi)
    return out


def _write_copy(cfg_path, work, limits):
    src_dir = os.path.dirname(os.path.abspath(cfg_path))
    dst_dir = os.path.join(work, 'config')
    shutil.copytree(src_dir, dst_dir, ignore=shutil.ignore_patterns(
        '*.log', '*.serial', '__pycache__'))
    main = os.path.join(dst_dir, os.path.basename(cfg_path))
    with open(main) as f:
        text = f.read()
    extra = ["", "# Added by fake_hi/check_file.py: the Hi's travel limits"]
    for sec, (lo, hi) in limits.items():
        extra.append("[%s]" % (sec,))
        if lo is not None:
            extra.append("position_min: %g" % (lo,))
        if hi is not None:
            extra.append("position_max: %g" % (hi,))
    block = "\n".join(extra) + "\n"
    i = text.find(SAVE_CONFIG_MARK)
    text = (text + block) if i < 0 else (text[:i] + block + "\n" + text[i:])
    with open(main, 'w') as f:
        f.write(text)
    return main


def check(config_path, gcode_path, dicts_dir=DICTS_DIR, allow_cutter=False,
          timeout=600., python=None, log=print):
    cfg = Config(config_path)
    notes = []
    work = tempfile.mkdtemp(prefix='fake_hi_check_')
    try:
        limits = _limits(cfg, allow_cutter, notes)
        main = _write_copy(config_path, work, limits)
        args = [python or sys.executable, WRAPPER,
                os.path.join(work, 'result.json'), main,
                '-i', os.path.abspath(gcode_path),
                '-o', os.path.join(work, 'out.serial'),
                '-l', os.path.join(work, 'klippy.log')]
        for name in cfg.mcu_names():
            path = os.path.join(dicts_dir, name + '.json')
            if not os.path.exists(path):
                raise ValueError("no command list for board %r (looked for"
                                 " %s)" % (name, path))
            args += ['-d', path if name == 'mcu' else '%s=%s' % (name, path)]
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=timeout)
            output = proc.stdout.decode(errors='replace')
            code = proc.returncode
        except subprocess.TimeoutExpired:
            output, code = '', None
        try:
            with open(os.path.join(work, 'result.json')) as f:
                res = json.load(f)
        except (OSError, ValueError):
            res = {'errors': [], 'unknown_commands': [], 'state_errors': [],
                   'position': None, 'targets': {}}
        broken, errors = [], []
        for msg in res['errors']:
            m = OUT_OF_RANGE.match(msg)
            if m:
                x, y, z = (float(v) for v in m.groups())
                if not allow_cutter and CUTTER_X < x <= TRAVEL['x'][1]:
                    broken.append("move into the filament cutter zone"
                                  " (X > %g): %s" % (CUTTER_X, msg))
                else:
                    broken.append("move outside the Hi's limits (X %g..%g,"
                                  " Y %g..%g, Z max %g): %s"
                                  % (TRAVEL['x'] + TRAVEL['y']
                                     + (Z_TOP, msg)))
            else:
                errors.append(msg)
        for msg in res['state_errors']:
            if msg not in errors:
                errors.append(msg)
        errors += res['unknown_commands']
        if code is None:
            errors.append("file check timed out after %.0f s" % (timeout,))
        elif code != 0 and not (errors or broken):
            errors.append("klippy exited with code %s: %s"
                          % (code, output.strip()[-500:]))
        for note in notes:
            log("note: " + note)
        pos = res.get('position') or {}
        targets = res.get('targets', {})
        report = {
            'passed': not broken and not errors,
            'position': {k: (round(v, 3) if v is not None else None)
                         for k, v in (('x', pos.get('x')),
                                      ('y', pos.get('y')),
                                      ('z', pos.get('z')))},
            'temperatures': {'nozzle': targets.get('extruder'),
                             'bed': targets.get('heater_bed')},
            'broken_rules': broken,
            'klipper_errors': errors,
        }
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)
