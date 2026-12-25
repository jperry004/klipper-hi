# Tests for the Creality Hi nozzle probe (hi_probe).
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import sys
import types
import unittest

KLIPPY = pathlib.Path(__file__).parents[1] / "klipper" / "klippy"
sys.path.insert(0, str(KLIPPY))

import gcode as klipper_gcode  # noqa: E402
from extras import hi_probe  # noqa: E402


class CommandError(Exception):
    pass


class ConfigError(Exception):
    pass


class FakeGcmd:
    error = CommandError

    def __init__(self, command='', params=None, gcode=None):
        self.command = command
        self.params = dict(params or {})
        self._gcode = gcode
        self.messages = []

    def get_command(self):
        return self.command

    def get_commandline(self):
        return self.command

    def get_command_parameters(self):
        return dict(self.params)

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_float(self, name, default=None, **kw):
        v = self.get(name, default)
        if v is None:
            return None
        v = float(v)
        self._check_range(name, v, kw)
        return v

    def get_int(self, name, default=None, **kw):
        v = self.get(name, default)
        if v is None:
            return None
        v = int(v)
        self._check_range(name, v, kw)
        return v

    def _check_range(self, name, value, kw):
        if 'minval' in kw and value < kw['minval']:
            raise CommandError("Option '%s' below minval" % (name,))
        if 'maxval' in kw and value > kw['maxval']:
            raise CommandError("Option '%s' above maxval" % (name,))
        if 'above' in kw and value <= kw['above']:
            raise CommandError("Option '%s' must be above %s"
                               % (name, kw['above']))

    def respond_info(self, msg, log=True):
        self.messages.append(msg)
        if self._gcode is not None:
            self._gcode.info.append(msg)

    def respond_raw(self, msg):
        pass

    def ack(self):
        pass


class FakeGcode:
    Coord = klipper_gcode.Coord

    def __init__(self, printer):
        self.printer = printer
        self.commands = {}
        self.info = []

    def register_command(self, name, func, desc=None):
        self.commands[name] = func

    def create_gcode_command(self, command, commandline, params):
        return FakeGcmd(command, params, self)

    def respond_info(self, msg, log=True):
        self.info.append(msg)

    def respond_raw(self, msg):
        pass


class FakeConfig:
    DEFAULTS = {
        'x_offset': 0., 'y_offset': 0., 'z_offset': 0.,
        'speed': 5., 'lift_speed': 5.,
        'samples': 1, 'sample_retract_dist': 2.,
        'samples_result': 'average',
        'samples_tolerance': 0.1,
        'samples_tolerance_retries': 0,
        'minimum_z_position': 0.,
    }

    def __init__(self, printer, overrides=None, name='hi_probe'):
        self.printer = printer
        self.name = name
        self.values = dict(self.DEFAULTS)
        if overrides:
            self.values.update(overrides)

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, option, default=None, note_valid=True):
        return self.values.get(option, default)

    def getfloat(self, option, default=None, minval=None, maxval=None,
                 above=None, below=None, note_valid=True):
        v = self.values.get(option, default)
        if v is None:
            return None
        v = float(v)
        if minval is not None and v < minval:
            raise ConfigError("%s below minval" % (option,))
        if maxval is not None and v > maxval:
            raise ConfigError("%s above maxval" % (option,))
        if above is not None and not v > above:
            raise ConfigError("%s must be above %s" % (option, above))
        if below is not None and not v < below:
            raise ConfigError("%s must be below %s" % (option, below))
        return v

    def getint(self, option, default=None, minval=None, maxval=None,
               note_valid=True):
        v = self.values.get(option, default)
        if v is None:
            return None
        v = int(v)
        if minval is not None and v < minval:
            raise ConfigError("%s below minval" % (option,))
        if maxval is not None and v > maxval:
            raise ConfigError("%s above maxval" % (option,))
        return v

    def getchoice(self, option, choices, default=None):
        v = self.get(option, default)
        allowed = choices if isinstance(choices, (list, tuple)) \
            else list(choices.keys())
        if v not in allowed:
            raise ConfigError("bad choice for %s" % (option,))
        return v

    def has_section(self, name):
        return False

    def get_prefix_sections(self, prefix):
        return []

    def getsection(self, section):
        return self

    def error(self, msg):
        raise ConfigError(msg)


class FakePrinter:
    command_error = CommandError
    config_error = ConfigError

    def __init__(self):
        self.objects = {}
        self.handlers = {}
        self.shutdown = False
        self.reactor = FakeReactor()

    def add_object(self, name, obj):
        if name in self.objects:
            raise ConfigError("Printer object '%s' already created"
                              % (name,))
        self.objects[name] = obj

    def lookup_object(self, name, default=...):
        if name in self.objects:
            return self.objects[name]
        if default is not ...:
            return default
        raise CommandError("Unknown object '%s'" % (name,))

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def send_event(self, event, *args):
        for cb in list(self.handlers.get(event, [])):
            cb(*args)

    def get_reactor(self):
        return self.reactor

    def is_shutdown(self):
        return self.shutdown


class FakeReactor:
    def monotonic(self):
        return 0.


class FakeToolhead:
    def __init__(self, pos=(100., 100., 5.)):
        self.pos = list(pos)
        self.homed_axes = 'xyz'
        self.moves = []

    def get_position(self):
        return list(self.pos)

    def manual_move(self, coord, speed):
        for i in range(3):
            if coord[i] is not None:
                self.pos[i] = float(coord[i])
        self.moves.append((list(coord), speed))

    def wait_moves(self):
        pass

    def get_last_move_time(self):
        return 0.

    def get_status(self, eventtime):
        return {'homed_axes': self.homed_axes,
                'position': tuple(self.pos)}


class FakeHoming:
    def __init__(self, printer):
        self.printer = printer
        self.script = []
        self.calls = 0

    def check_probe_first_home(self, gcmd):
        return False

    def probing_move(self, mcu_probe, pos, speed, check_movement=True):
        self.calls += 1
        toolhead = self.printer.lookup_object('toolhead')
        if not self.script:
            raise CommandError("No trigger on probe after full movement")
        z = self.script.pop(0)
        if z is None:
            toolhead.pos[2] = float(pos[2])
            raise CommandError("No trigger on probe after full movement")
        toolhead.pos[2] = float(z)
        return list(toolhead.pos)


class FakeEndstop:
    def __init__(self, pin):
        self.pin = pin
        self.triggered = False
        self.steppers = []

    def add_stepper(self, stepper):
        self.steppers.append(stepper)

    def query_endstop(self, print_time):
        return self.triggered


class FakePins:
    def __init__(self):
        self.chips = {}
        self.endstops = []

    def register_chip(self, name, chip):
        self.chips[name] = chip

    def setup_pin(self, pin_type, pin_params):
        if pin_type != 'endstop':
            raise CommandError("unexpected pin type %s" % (pin_type,))
        endstop = FakeEndstop(pin_params)
        self.endstops.append(endstop)
        return endstop


class FakeRemap:
    def __init__(self):
        self.owner = None
        self.acquire_calls = []
        self.release_calls = []

    def acquire(self, owner):
        self.acquire_calls.append(owner)
        if self.owner is not None and self.owner != owner:
            raise CommandError(
                "hi_io_remap: shared pins are held by %s" % (self.owner,))
        self.owner = owner

    def release(self, owner):
        self.release_calls.append(owner)
        if self.owner == owner:
            self.owner = None


def make_probe(overrides=None):
    printer = FakePrinter()
    toolhead = FakeToolhead()
    gcode = FakeGcode(printer)
    remap = FakeRemap()
    homing = FakeHoming(printer)
    pins = FakePins()
    printer.objects.update({
        'pins': pins,
        'gcode': gcode,
        'toolhead': toolhead,
        'homing': homing,
        'hi_io_remap': remap,
    })
    config = FakeConfig(printer, overrides)
    probe = hi_probe.load_config(config)
    env = types.SimpleNamespace(
        printer=printer, toolhead=toolhead, gcode=gcode, remap=remap,
        homing=homing, pins=pins, config=config, probe=probe,
        endstop=pins.endstops[0])
    return env


def gcmd(env, command='PROBE', **params):
    return FakeGcmd(command, params, env.gcode)


class RegistrationTest(unittest.TestCase):
    def test_registers_as_probe_with_printer_probe_api(self):
        env = make_probe()
        self.assertIs(env.printer.objects['probe'], env.probe)
        for name in ('get_probe_params', 'get_offsets', 'get_status',
                     'start_probe_session'):
            self.assertTrue(callable(getattr(env.probe, name)))
        for cmd in ('PROBE', 'PROBE_ACCURACY', 'QUERY_PROBE',
                    'PROBE_CALIBRATE', 'Z_OFFSET_APPLY_PROBE'):
            self.assertIn(cmd, env.gcode.commands)

    def test_default_pin_is_the_hi_pressure_swap_pin(self):
        env = make_probe()
        # Hi 6 config [prtouch_v3]: pres_swap_pin: nozzle_mcu:PA15.
        self.assertEqual(env.endstop.pin, 'nozzle_mcu:PA15')
        env = make_probe({'pres_swap_pin': 'nozzle_mcu:PB13'})
        self.assertEqual(env.endstop.pin, 'nozzle_mcu:PB13')
        env = make_probe({'pin': 'nozzle_mcu:PB14',
                          'pres_swap_pin': 'nozzle_mcu:PB13'})
        self.assertEqual(env.endstop.pin, 'nozzle_mcu:PB14')

    def test_hi_prtouch_v3_config_keys_load(self):
        # Values copied from Hi 6 hi_data/config/printer.cfg [prtouch_v3].
        env = make_probe({
            'z_offset': 0, 'speed': 5, 'samples': 1,
            'samples_result': 'median', 'samples_tolerance_retries': 5,
            'samples_tolerance': 0.5,
            'step_swap_pin': '!PC7',
            'pres_swap_pin': 'nozzle_mcu:PA15',
            'pres_cs0_pin': 'nozzle_mcu:PB13, nozzle_mcu:PB14',
            'pres_tri_hold': '4000, 10000, 500',
            'prth_tmp_comp': '26,300,0,0.20',
            'prth_max_chps': 8, 'prth_min_fans': 0.65,
        })
        self.assertEqual(env.endstop.pin, 'nozzle_mcu:PA15')
        self.assertEqual(env.probe.get_offsets(), (0., 0., 0.))
        params = env.probe.get_probe_params()
        self.assertEqual(params['probe_speed'], 5.)
        self.assertEqual(params['samples'], 1)
        self.assertEqual(params['samples_result'], 'median')
        self.assertEqual(params['samples_tolerance'], 0.5)
        self.assertEqual(params['samples_tolerance_retries'], 5)
        hi_cfg = env.probe.mcu_probe.hi_config
        self.assertEqual(hi_cfg['step_swap_pin'], '!PC7')
        self.assertEqual(hi_cfg['pres_cs0_pin'],
                         'nozzle_mcu:PB13, nozzle_mcu:PB14')
        self.assertEqual(hi_cfg['pres_tri_hold'], '4000, 10000, 500')
        self.assertEqual(hi_cfg['prth_tmp_comp'], '26,300,0,0.20')
        self.assertEqual(hi_cfg['prth_max_chps'], 8)
        self.assertEqual(hi_cfg['prth_min_fans'], 0.65)

    def test_offsets_and_probe_params(self):
        env = make_probe({'x_offset': 1., 'y_offset': -2.,
                          'z_offset': 0.5, 'speed': 7.})
        self.assertEqual(env.probe.get_offsets(), (1., -2., 0.5))
        params = env.probe.get_probe_params()
        self.assertEqual(params['probe_speed'], 7.)
        self.assertEqual(params['samples'], 1)


class SingleProbeTest(unittest.TestCase):
    def test_probe_takes_and_returns_shared_pins(self):
        env = make_probe()
        env.homing.script = [0.42]
        result = gcmd(env)
        env.gcode.commands['PROBE'](result)
        self.assertEqual(env.remap.acquire_calls, ['hi_probe'])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)
        self.assertEqual(env.homing.calls, 1)
        status = env.probe.get_status(0.)
        self.assertAlmostEqual(status['last_probe_position'][2], 0.42)
        self.assertAlmostEqual(status['last_z_result'], 0.42)
        self.assertTrue(any('at 100.000,100.000 estimate contact'
                            in m for m in result.messages))

    def test_repeat_probe_averages_samples(self):
        env = make_probe({'samples': 3, 'samples_tolerance': 0.05,
                          'samples_result': 'average'})
        env.homing.script = [0.48, 0.50, 0.52]
        result = gcmd(env)
        env.gcode.commands['PROBE'](result)
        self.assertEqual(env.homing.calls, 3)
        status = env.probe.get_status(0.)
        self.assertAlmostEqual(status['last_probe_position'][2], 0.50)
        # Retracted between samples by sample_retract_dist.
        lift_zs = [m[0][2] for m in env.toolhead.moves
                   if m[0][2] is not None and m[0][2] > 1.]
        self.assertEqual(len(lift_zs), 2)
        self.assertAlmostEqual(lift_zs[0], 2.48)
        self.assertAlmostEqual(lift_zs[1], 2.50)
        self.assertEqual(env.remap.acquire_calls, ['hi_probe'])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_probe_accuracy_command_runs(self):
        env = make_probe()
        env.homing.script = [0.40, 0.41, 0.42]
        result = gcmd(env, 'PROBE_ACCURACY', SAMPLES=3)
        env.gcode.commands['PROBE_ACCURACY'](result)
        self.assertEqual(env.homing.calls, 3)
        self.assertTrue(any('probe accuracy results' in m
                            for m in result.messages))
        self.assertEqual(env.remap.acquire_calls, ['hi_probe'])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_mesh_session_probes_all_points(self):
        env = make_probe()
        env.homing.script = [0.40, 0.50, 0.60]
        session = env.probe.start_probe_session(gcmd(env, 'BED_MESH_CALIBRATE'))
        points = [(50., 50.), (100., 100.), (150., 150.)]
        for x, y in points:
            env.toolhead.manual_move([x, y, 5.], 100.)
            session.run_probe(gcmd(env, 'BED_MESH_CALIBRATE'))
        results = session.pull_probed_results()
        session.end_probe_session()
        self.assertEqual([(r.bed_x, r.bed_y) for r in results], points)
        self.assertEqual([round(r.bed_z, 4) for r in results],
                         [0.4, 0.5, 0.6])
        self.assertEqual(env.homing.calls, 3)
        # Pins are held once for the whole mesh, not per point.
        self.assertEqual(env.remap.acquire_calls, ['hi_probe'])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)


class BadReadingTest(unittest.TestCase):
    def test_uneven_readings_stop_and_release(self):
        env = make_probe({'samples': 3, 'samples_tolerance': 0.1,
                          'samples_tolerance_retries': 0})
        env.homing.script = [0.4, 0.6, 0.5]
        with self.assertRaisesRegex(CommandError, 'exceed'):
            env.gcode.commands['PROBE'](gcmd(env))
        # Stopped after the second sample; the third was never probed.
        self.assertEqual(env.homing.calls, 2)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)
        # Real G-code dispatch sends this after a command error.
        env.printer.send_event('gcode:command_error')
        self.assertIsNone(env.remap.owner)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])

    def test_early_trigger_before_move_does_not_move(self):
        env = make_probe()
        env.endstop.triggered = True
        env.homing.script = [0.0]
        with self.assertRaisesRegex(CommandError, 'early'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 0)
        self.assertEqual(env.toolhead.moves, [])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_trigger_above_early_limit_is_rejected(self):
        env = make_probe({'max_trigger_z': 1.0})
        env.homing.script = [2.0]
        with self.assertRaisesRegex(CommandError, 'early-trigger limit'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 1)
        self.assertEqual(env.probe.mcu_probe.homing_helper.results, [])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_missing_trigger_stops_and_releases(self):
        env = make_probe()
        env.homing.script = [None]
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 1)
        self.assertEqual(env.toolhead.pos[2], 0.)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_mesh_bad_reading_releases_pins(self):
        env = make_probe()
        env.homing.script = [0.40, None]
        session = env.probe.start_probe_session(gcmd(env, 'BED_MESH_CALIBRATE'))
        session.run_probe(gcmd(env, 'BED_MESH_CALIBRATE'))
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            session.run_probe(gcmd(env, 'BED_MESH_CALIBRATE'))
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_shared_pins_busy_refuses_probe(self):
        env = make_probe()
        env.remap.owner = 'other'
        with self.assertRaisesRegex(CommandError, 'held by other'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 0)
        self.assertEqual(env.remap.release_calls, [])
        self.assertEqual(env.remap.owner, 'other')


if __name__ == '__main__':
    unittest.main()
