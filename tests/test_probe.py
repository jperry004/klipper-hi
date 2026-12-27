# Tests for the Creality Hi nozzle probe (hi_probe / hi_probe_mcu).
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import sys
import types
import unittest
from unittest import mock

KLIPPY = pathlib.Path(__file__).parents[1] / "klipper" / "klippy"
sys.path.insert(0, str(KLIPPY))

import gcode as klipper_gcode  # noqa: E402
from extras import hi_probe  # noqa: E402


class CommandError(Exception):
    pass


class ConfigError(Exception):
    pass


ACK_OK = {'oid': 0, 'err': 0, 'expar0': 0, 'expar1': 0}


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
        if 'below' in kw and value >= kw['below']:
            raise CommandError("Option '%s' must be below %s"
                               % (name, kw['below']))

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
        # Hi config [stepper_z] position_min: -5
        'minimum_z_position': -5.,
    }

    def __init__(self, printer, overrides=None, name='hi_probe'):
        self.printer = printer
        self.name = name
        self.values = dict(self.DEFAULTS)
        self.read = []
        if overrides:
            self.values.update(overrides)

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, option, default=None, note_valid=True):
        self.read.append(option)
        return self.values.get(option, default)

    def getfloat(self, option, default=None, minval=None, maxval=None,
                 above=None, below=None, note_valid=True):
        self.read.append(option)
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
        self.read.append(option)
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
        self.read.append(option)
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


class FakeReactor:
    def __init__(self):
        self.now = 0.

    def monotonic(self):
        return self.now

    def pause(self, until):
        self.now = max(self.now, until)
        return self.now


class FakePrinter:
    command_error = CommandError
    config_error = ConfigError

    def __init__(self):
        self.objects = {}
        self.loadables = {}
        self.handlers = {}
        self.shutdown = False
        self.reactor = FakeReactor()
        self.load_object_calls = []

    def add_object(self, name, obj):
        if name in self.objects:
            raise ConfigError("Printer object '%s' already created"
                              % (name,))
        self.objects[name] = obj

    def load_object(self, config, name, default=...):
        self.load_object_calls.append(name)
        if name in self.objects:
            return self.objects[name]
        if name in self.loadables:
            obj = self.loadables[name]
            self.objects[name] = obj
            return obj
        if default is not ...:
            return default
        raise ConfigError("Unable to load module '%s'" % (name,))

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


class FakeStepper:
    def __init__(self, name, oid):
        self.name = name
        self.oid = oid

    def get_name(self):
        return self.name

    def get_oid(self):
        return self.oid

    def is_active_axis(self, axis):
        return axis == 'z' and self.name in ('stepper_z', 'stepper_z1')


class FakeKinematics:
    def get_steppers(self):
        return [FakeStepper('stepper_x', 10),
                FakeStepper('stepper_y', 11),
                FakeStepper('stepper_z', 12),
                FakeStepper('stepper_z1', 13)]


class FakeToolhead:
    def __init__(self, pos=(100., 100., 5.)):
        self.pos = list(pos)
        self.homed_axes = 'xyz'
        self.moves = []
        self.kin = FakeKinematics()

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

    def get_kinematics(self):
        return self.kin


class FakeHoming:
    def __init__(self, printer):
        self.printer = printer
        self.script = []
        self.calls = 0
        self.targets = []

    def check_probe_first_home(self, gcmd):
        return (gcmd.get_command() == 'G28'
                and gcmd.get('HOME_ATTEMPT_NUM', None) == '1')

    def probing_move(self, mcu_probe, pos, speed, check_movement=True):
        self.calls += 1
        self.targets.append(float(pos[2]))
        toolhead = self.printer.lookup_object('toolhead')
        if not self.script:
            raise CommandError("No trigger on probe after full movement")
        z = self.script.pop(0)
        if z == 'no move':
            raise CommandError("Probe triggered prior to movement")
        if z is None:
            toolhead.pos[2] = float(pos[2])
            raise CommandError("No trigger on probe after full movement")
        toolhead.pos[2] = float(z)
        return list(toolhead.pos)


class FakeQuery:
    def __init__(self, mcu, name, fmt, resp_fmt, oid):
        self.mcu = mcu
        self.name = name
        self.fmt = fmt
        self.resp_fmt = resp_fmt
        self.oid = oid

    def send(self, data=(), minclock=0, reqclock=0, retry=True):
        self.mcu.sent.append((self.name, tuple(data)))
        q = self.mcu.responses.get(self.name, self.mcu.default_response)
        if callable(q):
            q = q(data)
        if isinstance(q, BaseException):
            raise q
        if isinstance(q, list):
            q = q.pop(0) if q else self.mcu.default_response
        if isinstance(q, dict):
            return dict(q)
        return q


class FakeCommand:
    def __init__(self, mcu, name):
        self.mcu = mcu
        self.name = name

    def send(self, data=(), minclock=0, reqclock=0):
        self.mcu.sent.append((self.name, tuple(data)))


class FakeMCU:
    def __init__(self, printer, name):
        self.printer = printer
        self.name = name
        self.oid = 0
        self.config_cmds = []
        self.callbacks = []
        self.query_formats = []
        self.sent = []
        self.responses = {}
        self.default_response = dict(ACK_OK)

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def is_fileoutput(self):
        return False

    def create_oid(self):
        oid = self.oid
        self.oid += 1
        return oid

    def add_config_cmd(self, cmd):
        self.config_cmds.append(cmd)

    def register_config_callback(self, cb):
        self.callbacks.append(cb)

    def _run_callbacks(self):
        for cb in self.callbacks:
            cb()

    def lookup_query_command(self, cmd_format, resp_format, oid=None,
                             cq=None, is_async=False):
        self.query_formats.append((cmd_format, resp_format, oid))
        return FakeQuery(self, cmd_format.split()[0], cmd_format,
                         resp_format, oid)

    def lookup_command(self, cmd_format, cq=None):
        return FakeCommand(self, cmd_format.split()[0])

    def seconds_to_clock(self, sec):
        return int(round(sec * 120000000))

    def estimated_print_time(self, eventtime):
        return eventtime

    def sent_names(self):
        return [name for name, data in self.sent]


class FakeEndstop:
    def __init__(self, pin, mcu):
        self.pin = pin
        self.mcu = mcu
        self.triggered = False
        self.steppers = []

    def get_mcu(self):
        return self.mcu

    def add_stepper(self, stepper):
        self.steppers.append(stepper)

    def get_steppers(self):
        return list(self.steppers)

    def query_endstop(self, print_time):
        return self.triggered


class FakePins:
    def __init__(self, main_mcu):
        self.main_mcu = main_mcu
        self.chips = {}
        self.endstops = []

    def register_chip(self, name, chip):
        self.chips[name] = chip

    def setup_pin(self, pin_type, pin_params):
        if pin_type != 'endstop':
            raise CommandError("unexpected pin type %s" % (pin_type,))
        endstop = FakeEndstop(pin_params, self.main_mcu)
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


def make_probe(overrides=None, check_samples=False):
    # Most tests script one touch per probe, so they turn off hi_probe's
    # minimum sample settings; the sample check has its own tests.
    if not check_samples:
        saved = hi_probe.MIN_SAMPLES, hi_probe.MAX_SAMPLES_TOLERANCE
        hi_probe.MIN_SAMPLES, hi_probe.MAX_SAMPLES_TOLERANCE = 1, 1e9
        try:
            return make_probe(overrides, check_samples=True)
        finally:
            hi_probe.MIN_SAMPLES, hi_probe.MAX_SAMPLES_TOLERANCE = saved
    printer = FakePrinter()
    toolhead = FakeToolhead()
    gcode = FakeGcode(printer)
    remap = FakeRemap()
    homing = FakeHoming(printer)
    main_mcu = FakeMCU(printer, 'mcu')
    nozzle_mcu = FakeMCU(printer, 'nozzle_mcu')
    pins = FakePins(main_mcu)
    # hi_io_remap is deliberately not in objects; load_object() must load it.
    printer.loadables['hi_io_remap'] = remap
    printer.objects.update({
        'pins': pins,
        'gcode': gcode,
        'toolhead': toolhead,
        'homing': homing,
        'mcu': main_mcu,
        'mcu nozzle_mcu': nozzle_mcu,
    })
    config = FakeConfig(printer, overrides)
    probe = hi_probe.load_config(config)
    printer.send_event('klippy:mcu_identify')
    main_mcu._run_callbacks()
    nozzle_mcu._run_callbacks()
    env = types.SimpleNamespace(
        printer=printer, toolhead=toolhead, gcode=gcode, remap=remap,
        homing=homing, pins=pins, config=config, probe=probe,
        main_mcu=main_mcu, nozzle_mcu=nozzle_mcu,
        endstop=pins.endstops[0])
    return env


def gcmd(env, command='PROBE', **params):
    return FakeGcmd(command, params, env.gcode)


def sent_count(mcu, name):
    return sum(1 for n, data in mcu.sent if n == name)


def sent_args(mcu, name):
    return [data for n, data in mcu.sent if n == name]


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

    def test_hi_io_remap_is_loaded_with_load_object(self):
        env = make_probe()
        self.assertIn('hi_io_remap', env.printer.load_object_calls)
        self.assertIs(env.printer.objects['hi_io_remap'], env.remap)

    def test_hi_sample_settings_are_refused(self):
        # Hi config: samples 1, samples_tolerance 0.5. Either lets the fake
        # Hi's probe_uneven (touches up to 0.4 mm off) through.
        for over in ({'samples': 1, 'samples_tolerance': 0.1},
                     {'samples': 2, 'samples_tolerance': 0.5}):
            with self.assertRaises(ConfigError) as cm:
                make_probe(over, check_samples=True)
            self.assertIn('samples_tolerance', str(cm.exception))
        env = make_probe({'samples': 2, 'samples_tolerance': 0.1},
                         check_samples=True)
        self.assertEqual(env.probe.get_probe_params()['samples'], 2)

    def test_hi_config_values_build_sensor_commands(self):
        # Values from hi_data/config/printer.cfg [prtouch_v3].
        env = make_probe({
            'z_offset': 0, 'speed': 5, 'samples': 1,
            'samples_result': 'median', 'samples_tolerance_retries': 5,
            'samples_tolerance': 0.5,
            'step_swap_pin': '!PC7',
            'pres_swap_pin': 'nozzle_mcu:PA15',
            'pres_cs0_pin': 'nozzle_mcu:PB13, nozzle_mcu:PB14',
            'pres_tri_hold': '4000, 10000, 500',
        })
        self.assertEqual(env.endstop.pin, '!PC7')
        self.assertEqual(env.probe.get_offsets(), (0., 0., 0.))
        params = env.probe.get_probe_params()
        self.assertEqual(params['probe_speed'], 5.)
        self.assertEqual(params['samples'], 1)
        self.assertEqual(params['samples_result'], 'median')
        self.assertEqual(params['samples_tolerance'], 0.5)
        self.assertEqual(params['samples_tolerance_retries'], 5)
        pres_cfg = [c for c in env.nozzle_mcu.config_cmds
                    if c.startswith('config_prtouch_pres')]
        self.assertEqual(len(pres_cfg), 1)
        self.assertIn('swp_pin=PA15', pres_cfg[0])
        self.assertIn('clk_pin=PB13', pres_cfg[0])
        self.assertIn('sdo_pin=PB14', pres_cfg[0])
        step_cfg = [c for c in env.main_mcu.config_cmds
                    if c.startswith('config_prtouch_step')]
        self.assertEqual(len(step_cfg), 1)
        self.assertIn('oid_xstp=10 oid_ystp=11 oid_zstp=12', step_cfg[0])
        self.assertIn('swp_pin=PC7', step_cfg[0])
        # Both Hi Z steppers must be attached to the probe endstop.
        self.assertEqual(
            [s.get_name() for s in env.endstop.steppers],
            ['stepper_z', 'stepper_z1'])

    def test_offsets_and_probe_params(self):
        env = make_probe({'x_offset': 1., 'y_offset': -2.,
                          'z_offset': 0.5, 'speed': 7.})
        self.assertEqual(env.probe.get_offsets(), (1., -2., 0.5))
        params = env.probe.get_probe_params()
        self.assertEqual(params['probe_speed'], 7.)
        self.assertEqual(params['samples'], 1)


class SingleProbeTest(unittest.TestCase):
    def test_probe_uses_sensor_commands_and_shared_pins(self):
        env = make_probe()
        env.homing.script = [0.42]
        result = gcmd(env)
        env.gcode.commands['PROBE'](result)
        self.assertEqual(env.remap.acquire_calls, ['hi_probe'])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)
        self.assertEqual(env.homing.calls, 1)
        self.assertEqual(env.homing.targets, [-0.6])
        self.assertEqual(env.main_mcu.sent_names()[0], 'start_prtouch_step')
        self.assertEqual(env.nozzle_mcu.sent_names()[0], 'start_prtouch_pres')
        self.assertIn('stop_prtouch_pres', env.nozzle_mcu.sent_names())
        self.assertIn('stop_prtouch_step', env.main_mcu.sent_names())
        start = sent_args(env.nozzle_mcu, 'start_prtouch_pres')[0]
        # oid, cfg_regs, acq_tick, tftr, hftr, lftr, min, max, add, dead
        self.assertEqual(start[1], 60)
        self.assertEqual(start[2],
                         int(round(hi_probe.SAMPLE_PERIOD * 120000000)))
        self.assertEqual(start[3:6], (5, 1, 800))
        self.assertEqual(start[6:9], (4000, 10000, 500))
        self.assertEqual(start[9], 128)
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
        self.assertEqual(sent_count(env.nozzle_mcu, 'start_prtouch_pres'), 3)
        self.assertEqual(sent_count(env.nozzle_mcu, 'stop_prtouch_pres'), 3)
        status = env.probe.get_status(0.)
        self.assertAlmostEqual(status['last_probe_position'][2], 0.50)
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
        self.assertEqual(sent_count(env.nozzle_mcu, 'start_prtouch_pres'), 3)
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
        self.assertEqual(sent_count(env.nozzle_mcu, 'start_prtouch_pres'), 3)
        self.assertEqual(env.remap.acquire_calls, ['hi_probe'])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)


class SensorSafetyTest(unittest.TestCase):
    def test_sensor_refuses_start_does_not_move(self):
        env = make_probe()
        env.nozzle_mcu.responses['start_prtouch_pres'] = {
            'oid': 0, 'err': 1, 'expar0': 0, 'expar1': 0}
        env.homing.script = [0.42]
        with self.assertRaisesRegex(CommandError, 'not measuring'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 0)
        self.assertEqual(env.toolhead.moves, [])
        self.assertEqual(sent_count(env.nozzle_mcu, 'start_prtouch_pres'), 1)
        self.assertEqual(sent_count(env.nozzle_mcu, 'stop_prtouch_pres'), 1)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_sensor_no_ack_does_not_move(self):
        for cmd, mcu_attr, overrides in (
                ('start_prtouch_pres', 'nozzle_mcu', {}),
                ('start_prtouch_step', 'main_mcu', {})):
            with self.subTest(cmd=cmd):
                env = make_probe(overrides)
                getattr(env, mcu_attr).responses[cmd] = None
                env.homing.script = [0.42]
                with self.assertRaisesRegex(CommandError,
                                            'not confirm|not measuring'):
                    env.gcode.commands['PROBE'](gcmd(env))
                self.assertEqual(env.homing.calls, 0)
                self.assertEqual(env.remap.release_calls, ['hi_probe'])
                self.assertIsNone(env.remap.owner)

    def test_sensor_timeout_does_not_move(self):
        env = make_probe()
        env.nozzle_mcu.responses['start_prtouch_pres'] = CommandError(
            "Timeout on wait for 'ack_prtouch' response")
        env.homing.script = [0.42]
        with self.assertRaisesRegex(CommandError, 'Timeout'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 0)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])

    def test_missing_trigger_stops_at_probe_minimum_z(self):
        env = make_probe()
        env.homing.script = [None]
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 1)
        # Floor is -0.60 (K2 default), not the Hi position_min=-5.
        self.assertEqual(env.homing.targets, [-0.6])
        self.assertEqual(env.toolhead.pos[2], -0.6)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_probe_travel_limit_caps_descent(self):
        env = make_probe({'max_probe_travel': 10.0})
        env.toolhead.pos = [100., 100., 20.]
        env.homing.script = [None]
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.targets, [10.0])
        self.assertGreaterEqual(env.homing.targets[0], 20.0 - 10.0)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])

    def test_g28_z_descent_uses_probe_floor(self):
        env = make_probe()
        env.toolhead.pos = [100., 100., 465.]
        env.homing.script = [None]
        result = gcmd(env, 'G28', HOME_ATTEMPT_NUM='1')
        session = env.probe.start_probe_session(result)
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            session.run_probe(result)
        self.assertAlmostEqual(env.homing.targets[0], -0.6)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])

    def test_g28_forced_coordinate_bounds_physical_descent(self):
        env = make_probe()
        env.toolhead.pos = [100., 100., 200.]
        result = gcmd(env, 'G28', HOME_ATTEMPT_NUM='1')
        session = env.probe.start_probe_session(result)
        # Klipper force-sets Z to 465 after start_probe_session().
        env.toolhead.pos[2] = 465.
        env.homing.script = [None]
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            session.run_probe(result)
        # Physical travel is 200 mm to bed plus the 0.6 mm floor.
        self.assertAlmostEqual(465. - env.homing.targets[0], 200.6)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])

    def test_g28_second_attempt_uses_retract_offset(self):
        env = make_probe()
        env.toolhead.pos = [100., 100., 200.]
        env.toolhead.pos[2] = 10.
        result = gcmd(env, 'G28', HOME_ATTEMPT_NUM='2')
        session = env.probe.start_probe_session(result)
        env.homing.script = [None]
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            session.run_probe(result)
        # Logical bed plane is 5 mm (homing_retract_dist); floor is -0.6.
        self.assertAlmostEqual(env.homing.targets[0], 4.4)
        self.assertAlmostEqual(10. - env.homing.targets[0], 5.6)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])

    def test_g28_trigger_is_checked_in_physical_z(self):
        env = make_probe()
        env.toolhead.pos = [100., 100., 200.]
        result = gcmd(env, 'G28', HOME_ATTEMPT_NUM='1')
        session = env.probe.start_probe_session(result)
        env.toolhead.pos[2] = 465.
        # Bed contact at physical Z=0 is commanded Z=265 after the offset.
        env.homing.script = [265.]
        session.run_probe(result)
        results = session.pull_probed_results()
        session.end_probe_session()
        self.assertEqual(len(results), 1)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])


class BadReadingTest(unittest.TestCase):
    def test_uneven_readings_stop_and_release(self):
        env = make_probe({'samples': 3, 'samples_tolerance': 0.1,
                          'samples_tolerance_retries': 0})
        env.homing.script = [0.4, 0.6, 0.5]
        with self.assertRaisesRegex(CommandError, 'exceed'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 2)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)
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
        self.assertEqual(sent_count(env.nozzle_mcu, 'stop_prtouch_pres'),
                         hi_probe.ARM_TRIES)
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_one_early_reading_starts_again(self):
        env = make_probe()
        env.homing.script = [0.1]
        early = [True]
        env.probe.mcu_probe.query_endstop = \
            lambda print_time: bool(early) and early.pop()
        env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 1)
        self.assertEqual(sent_count(env.nozzle_mcu, 'start_prtouch_pres'), 2)

    def test_trigger_above_default_early_limit_is_rejected(self):
        env = make_probe()
        env.homing.script = [1.0] * hi_probe.EARLY_TRIES
        with self.assertRaisesRegex(CommandError, 'early-trigger limit'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, hi_probe.EARLY_TRIES)
        self.assertEqual(env.probe.mcu_probe._results, [])
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)

    def test_false_touch_in_the_air_is_tried_again(self):
        env = make_probe()
        env.homing.script = [1.6, 0.1]
        env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 2)
        self.assertEqual([coord for coord, speed in env.toolhead.moves],
                         [[None, None, 5.]])
        self.assertAlmostEqual(env.probe.get_status(0.)['last_z_result'], 0.1)

    def test_touch_before_moving_is_tried_again(self):
        env = make_probe()
        env.homing.script = ['no move', 0.1]
        env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 2)
        self.assertAlmostEqual(env.probe.get_status(0.)['last_z_result'], 0.1)

    def test_fan_is_slow_only_while_probing(self):
        env = make_probe({'hotend_fan': 'heater_fan hotend_fan'})
        fan = env.printer.objects['heater_fan hotend_fan'] = mock.Mock(
            fan_speed=1.)
        seen = []
        real = env.homing.probing_move
        env.homing.probing_move = lambda *a, **k: (seen.append(fan.fan_speed),
                                                   real(*a, **k))[1]
        for script, error in (([0.1], None), ([None], 'No trigger')):
            env.homing.script = script
            if error is None:
                env.gcode.commands['PROBE'](gcmd(env))
            else:
                with self.assertRaisesRegex(CommandError, error):
                    env.gcode.commands['PROBE'](gcmd(env))
            self.assertEqual(fan.fan_speed, 1.)
        self.assertEqual(seen, [.65, .65])

    def test_mesh_bad_reading_releases_pins(self):
        env = make_probe()
        env.homing.script = [0.40, None]
        session = env.probe.start_probe_session(gcmd(env, 'BED_MESH_CALIBRATE'))
        session.run_probe(gcmd(env, 'BED_MESH_CALIBRATE'))
        with self.assertRaisesRegex(CommandError, 'No trigger'):
            session.run_probe(gcmd(env, 'BED_MESH_CALIBRATE'))
        self.assertEqual(env.remap.release_calls, ['hi_probe'])
        self.assertIsNone(env.remap.owner)
        self.assertIn('stop_prtouch_step', env.main_mcu.sent_names())

    def test_shared_pins_busy_refuses_probe(self):
        env = make_probe()
        env.remap.owner = 'other'
        with self.assertRaisesRegex(CommandError, 'held by other'):
            env.gcode.commands['PROBE'](gcmd(env))
        self.assertEqual(env.homing.calls, 0)
        self.assertEqual(env.remap.release_calls, [])
        self.assertEqual(env.remap.owner, 'other')
        self.assertEqual(env.nozzle_mcu.sent, [])


if __name__ == '__main__':
    unittest.main()
