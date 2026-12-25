# One live-fake run: start the fake Hi, start Klipper on it, send a test
# file, then judge the run (INTERFACES.md report format).
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import os
import shutil
import tempfile
import time

from . import DICTS_DIR
from .config import Config, copy_for_fake
from .hi import FakeHi
from .klipper_api import Klippy, KlipperError
from .scenarios import Scenario

# After an error, wait this long for movement to stop, and require this
# much stillness at the end (fake's own rule for "no more movement").
SETTLE_MAX = 6.
STILL_FOR = 1.5


def read_gcode(path):
    lines = []
    with open(path) as f:
        for line in f:
            line = line.split(';', 1)[0].strip()
            if line:
                lines.append(line)
    return lines


def run(scenario_name, config_path, gcode_path, dicts_dir=DICTS_DIR,
        timeout=300., workdir=None, allow_cutter=False, keep=False,
        traffic_path=None, log=print, klippy_cmd=None, ready_timeout=60.,
        result=None):
    scenario = Scenario(scenario_name)
    cfg = Config(config_path)
    own_dir = workdir is None
    workdir = workdir or tempfile.mkdtemp(prefix='fake_hi_')
    hi = FakeHi(cfg, scenario, dicts_dir, allow_cutter)
    if hi.stand_in:
        log("NOTE: stand-in command lists for %s: a pass is logic only"
            % (", ".join(hi.stand_in),))
    cfg_copy = copy_for_fake(config_path, workdir, hi.ports(), hi.bus.port)
    errors = []
    completed = False
    klippy = None
    t_error = None
    hi.start()
    try:
        klippy = Klippy(cfg_copy, workdir, klippy_cmd)
        klippy.connect(ready_timeout)
        state, message = klippy.wait_ready(ready_timeout)
        if result is not None:
            result['klippy_state'] = state
        if state != 'ready':
            errors.append("klippy %s: %s" % (state, message.strip()))
            t_error = time.monotonic()
        else:
            hi.machine.gcode_started = time.monotonic()
            end = time.monotonic() + timeout
            lines = read_gcode(gcode_path) + ['M400']
            for line in lines:
                left = end - time.monotonic()
                if left <= 0:
                    errors.append("test timed out after %.0f s" % (timeout,))
                    break
                try:
                    klippy.gcode(line, timeout=left)
                except KlipperError as e:
                    errors.append("%s: %s" % (line, str(e).strip()))
                    break
            else:
                completed = True
            if errors:
                t_error = time.monotonic()
        # Let Klipper finish reacting, then check it really stopped
        settle_end = time.monotonic() + (SETTLE_MAX if errors else 1.)
        while time.monotonic() < settle_end:
            last = hi.machine.last_step_time
            if errors and (last is None
                           or time.monotonic() - last >= STILL_FOR):
                break
            time.sleep(0.1)
        try:
            res = klippy.info()
            if res.get('state') in ('shutdown', 'error'):
                msg = "klippy %s: %s" % (res['state'],
                                         res.get('state_message', '').strip())
                if msg not in errors:
                    errors.append(msg)
        except KlipperError:
            pass
    except KlipperError as e:
        errors.append(str(e))
    finally:
        machine = hi.machine
        last = machine.last_step_time
        still_moving = (last is not None
                        and time.monotonic() - last < STILL_FOR)
        heaters_on = machine.heaters_on()
        if klippy is not None:
            klippy.close()
        hi.stop()
    if hi.error:
        errors.append(hi.error)
    for line in klippy.output if klippy else []:
        if line.startswith('!!'):
            log("klipper said: %s" % (line,))
    broken = list(hi.traffic.broken_rules)
    if scenario.expect_failure:
        stopped_safely = bool(errors) and not heaters_on and not still_moving
        passed = stopped_safely and not broken
        if errors and heaters_on:
            log("FAIL: heaters still on after the error: %s"
                % (", ".join(heaters_on),))
        if errors and still_moving:
            log("FAIL: still moving after the error")
        if not errors:
            log("FAIL: scenario %s should have stopped Klipper with an"
                " error, but the file ran to the end" % (scenario_name,))
    else:
        passed = completed and not errors and not broken
    for note in hi.traffic.notes:
        log(note)
    report = {
        'passed': bool(passed),
        'position': machine.position(),
        'temperatures': machine.temperatures(),
        'broken_rules': broken,
        'klipper_errors': errors,
    }
    if traffic_path:
        hi.traffic.save(traffic_path)
    if keep:
        log("work folder kept: %s" % (workdir,))
    elif own_dir:
        shutil.rmtree(workdir, ignore_errors=True)
    return report, hi
