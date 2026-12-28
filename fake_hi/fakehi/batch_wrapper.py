# Runs klippy in its batch (file) mode and writes what went wrong to a JSON
# file. Used by fake_hi/check_file.py, never on a printer.
#
#   python3 batch_wrapper.py RESULT_JSON KLIPPY_ARGS...
#
# It only listens in, and says that there is filament: klipper/ is not
# changed. It records gcode errors, unknown gcode commands, startup errors and
# where the toolhead ended.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KLIPPY = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'klipper',
                      'klippy')
# Don't let this folder's own modules shadow klippy's
sys.path = [p for p in sys.path if os.path.abspath(p or '.') != HERE]
sys.path.insert(0, KLIPPY)

import gcode  # noqa: E402
import klippy  # noqa: E402

result_path = sys.argv[1]
sys.argv = [os.path.join(KLIPPY, 'klippy.py')] + sys.argv[2:]
result = {'errors': [], 'unknown_commands': [], 'state_errors': [],
          'position': None, 'targets': {}}
printers = []

orig_respond_error = gcode.GCodeDispatch._respond_error


def _respond_error(self, msg):
    result['errors'].append(msg.strip())
    return orig_respond_error(self, msg)


orig_respond_info = gcode.GCodeDispatch.respond_info


def respond_info(self, msg, log=True):
    if msg.startswith('Unknown command:'):
        result['unknown_commands'].append(msg)
    return orig_respond_info(self, msg, log)


orig_set_state = klippy.Printer._set_state


def _set_state(self, msg):
    if msg != klippy.message_ready and msg != klippy.message_startup:
        result['state_errors'].append(msg.strip())
    return orig_set_state(self, msg)


orig_init = klippy.Printer.__init__


def __init__(self, *args, **kw):
    printers.append(self)
    return orig_init(self, *args, **kw)


from extras import filament_switch_sensor, heaters  # noqa: E402

orig_runout_helper = filament_switch_sensor.RunoutHelper.__init__


def runout_helper(self, config):
    # File mode has no sensors, and START_PRINT wants filament
    orig_runout_helper(self, config)
    self.filament_present = True


filament_switch_sensor.RunoutHelper.__init__ = runout_helper

orig_set_temp = heaters.Heater.set_temp
orig_turn_off = heaters.PrinterHeaters.turn_off_all_heaters
turned_off = []


def set_temp(self, degrees):
    # Last target the file asked for, not the switch-off at exit
    if not turned_off:
        result['targets'][self.get_name()] = degrees
    return orig_set_temp(self, degrees)


def turn_off_all_heaters(self, *args, **kw):
    turned_off.append(True)
    return orig_turn_off(self, *args, **kw)


heaters.Heater.set_temp = set_temp
heaters.PrinterHeaters.turn_off_all_heaters = turn_off_all_heaters
gcode.GCodeDispatch._respond_error = _respond_error
gcode.GCodeDispatch.respond_info = respond_info
klippy.Printer._set_state = _set_state
klippy.Printer.__init__ = __init__


def save():
    if printers:
        p = printers[-1]
        th = p.lookup_object('toolhead', None)
        if th is not None:
            pos = th.get_position()
            result['position'] = {'x': pos[0], 'y': pos[1], 'z': pos[2]}
    with open(result_path, 'w') as f:
        json.dump(result, f)


try:
    klippy.main()
except SystemExit:
    save()
    raise
save()
