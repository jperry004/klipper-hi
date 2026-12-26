# Records everything sent to and from the fake boards and motors, and the
# rules it breaks. SPEC section 7 check 6 (no board reset, no motor function
# 07, no flash command) is proven from this record.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import threading
import time

# Board commands that reset or flash a board. A reset locks up the Hi until a
# power cycle (Hi log, HARDWARE.md "Known traps").
BOARD_RESET_COMMANDS = ('reset', 'config_reset')


def board_command_rule(name):
    """The broken rule for a board command name, or None if it's allowed."""
    if name in BOARD_RESET_COMMANDS:
        return "board reset: %s" % (name,)
    low = name.lower()
    if 'flash' in low or 'bootloader' in low:
        return "flash command: %s" % (name,)
    return None


# Motor functions that write flash or calibrate (K2 code
# k2_motor_bus.py / docs/MOTOR-CONTROLLER.md: 07 flash parameters, 03/04
# encoder / electrical-offset calibration). SPEC rule 2.
MOTOR_FORBIDDEN_FUNCS = {
    0x07: "motor function 07 (flash write)",
    0x03: "motor function 03 (encoder calibration)",
    0x04: "motor function 04 (electrical offset calibration)",
}


def motor_frame_rule(func):
    return MOTOR_FORBIDDEN_FUNCS.get(func)


class Traffic:
    def __init__(self):
        self.lock = threading.Lock()
        self.start = time.monotonic()
        self.events = []
        self.broken_rules = []
        self.notes = []

    def record(self, src, direction, msg, **extra):
        ev = {'t': round(time.monotonic() - self.start, 6), 'src': src,
              'dir': direction, 'msg': msg}
        ev.update(extra)
        with self.lock:
            self.events.append(ev)

    def broken(self, rule):
        with self.lock:
            if rule not in self.broken_rules:
                self.broken_rules.append(rule)

    def note(self, text):
        with self.lock:
            if text not in self.notes:
                self.notes.append(text)

    def save(self, path):
        with self.lock:
            events = list(self.events)
        with open(path, 'w') as f:
            for ev in events:
                f.write(json.dumps(ev) + '\n')


def check_traffic_file(path):
    """Read a saved traffic record and list every forbidden command in it
    (board reset, flash, motor function 07 / calibration). For SPEC
    section 7 check 6."""
    found = []
    with open(path) as f:
        for line in f:
            ev = json.loads(line)
            if ev['dir'] != 'in':
                continue
            if ev['src'] == 'motor_bus':
                rule = motor_frame_rule(ev.get('func', -1))
            else:
                rule = board_command_rule(ev.get('name', ''))
            if rule:
                found.append("%s at %.3fs: %s" % (rule, ev['t'], ev['msg']))
    return found
