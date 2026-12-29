# The pretend printer behind the fake boards: axis positions, end stops,
# stall pins, top Z switches, the nozzle probe line, the bed, heaters and
# the Z drivers' uart registers.
#
# Where the numbers come from (every Hi value says so):
#   Hi file  = the Hi's printer.cfg / klippy.log, via HARDWARE.md
#   fake     = made up for the fake, not a fact about the Hi
# The fake learns pins, step sizes and directions from the config it is
# given, so a pass means "the parts agree with each other", not "this is
# how the Hi is wired".
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import os
import random

from . import KLIPPY_DIR
from .config import Config, parse_pin

# Hi file: travel X -19..285, Y -7..273, Z max 310, filament cutter near X 280
TRAVEL = {'x': (-19., 285.), 'y': (-7., 273.)}
Z_TOP = 310.
CUTTER_X = 280.
# fake: how far past the top switch Z may go (homing overshoot) before it
# counts as a broken rule, and where the frame physically stops it
Z_TOP_ALLOWANCE = 1.
# MADE UP (no Hi measurement): the X and Y frame ends this far past the home
# switch, so a homing move may coast a little past the switch at speed
HOME_OVERTRAVEL = 2.
Z_TOP_HARD = 312.
# Hi file (HARDWARE.md): stall pins X PA8, Y PA6 (not home switches: they
# show motor trouble); top Z switches PB15 (Z) and PB14 (Z1).
STALL_PINS = {('mcu', 'PA8'): 'x', ('mcu', 'PA6'): 'y'}
Z_TOP_PINS = {('mcu', 'PB15'): 'z', ('mcu', 'PB14'): 'z1'}
# Hi file: X home switch on nozzle_mcu PB0 (pull-up, reads 0 when pressed,
# [io_remap] comment), passed on by the nozzle board through its PA15 to the
# main board's !PC7 (active low). The probe drives the same PA15/PC7 line.
# Y home switch on ^PB13 (reads 1 when pressed).
X_SWITCH_PIN = ('nozzle_mcu', 'PB0')
Y_SWITCH_PIN = ('mcu', 'PB13')
PROBE_PIN = ('mcu', 'PC7')
SWAP_PIN = ('nozzle_mcu', 'PA15')
PROBE_PIN_ACTIVE_LOW = True
HOME_SWITCHES = {X_SWITCH_PIN: 'x', Y_SWITCH_PIN: 'y'}
# Hi file: the head's filament sensor !nozzle_mcu:PB15 (reads 0 with
# filament), and the cutter switch !nozzle_mcu:PB1 (box.cfg switch_pin,
# reads 0 when the cutter is pressed)
HEAD_SENSOR_PIN = ('nozzle_mcu', 'PB15')
CUT_SWITCH_PIN = ('nozzle_mcu', 'PB1')
# fake: X presses the cutter lever from here on (stock saved cut_pos_x
# 279.60 on one Hi: work package), and a nozzle below this is too cold to cut
CUT_SWITCH_X = 278.5
COLD_CUT = 170.
MODELLED_INPUTS = (set(STALL_PINS) | set(Z_TOP_PINS) | set(HOME_SWITCHES)
                   | {PROBE_PIN, SWAP_PIN, HEAD_SENSOR_PIN, CUT_SWITCH_PIN})
# fake: where the head starts (machine was left mid-way), bed shape,
# how deep the nozzle may press into the bed before it's a crash
START = {'x': 133., 'y': 133., 'z': 150., 'z1': 150., 'e': 0.}
BED_TILT_X = 0.0008
BED_TILT_Y = -0.0005
BED_CENTER = (133., 133.)
# Behind the plate: the pad where the nozzle is cleaned. Real Hi, 2026-12-27
PAD_Y = 262.
PAD_Z = -1.5
CRASH_DEPTH = 1.0
# Hi file: the accelerometers' cs pins, X on the nozzle board, Y on the bed's
ACCEL_PINS = {('nozzle_mcu', 'PA4'): 'x', ('bed_mcu', 'PA4'): 'y'}
# fake: each axis shakes like a weight on a spring, Hz and damping ratio
RESONANCE = {'x': 41., 'y': 57.}
DAMPING = 0.08
AMBIENT = 25.
# fake heating: degrees per second at full power from cold, and heat loss
# per second per degree above ambient
HEAT_MODEL = {'extruder': (6.0, 0.02), 'heater_bed': (1.0, 0.006)}
DEFAULT_HEAT = (2.0, 0.01)
TEMPERATURE_SENSORS_CFG = os.path.join(KLIPPY_DIR, 'extras',
                                       'temperature_sensors.cfg')
# TMC2208 register numbers (Trinamic datasheet)
TMC_GSTAT, TMC_IFCNT, TMC_IOIN = 0x01, 0x02, 0x06
TMC2208_VERSION = 0x20


class Axis:
    def __init__(self, machine, name, section, mcu, step_pin, dir_invert,
                 step_dist):
        self.machine = machine
        self.name = name
        self.section = section
        self.mcu = mcu
        self.step_pin = step_pin
        self.dir_invert = dir_invert
        self.step_dist = step_dist

    def step(self, dir_level, t):
        forward = bool(dir_level) != self.dir_invert
        self.machine.move(self.name,
                          self.step_dist if forward else -self.step_dist, t)


class Heater:
    def __init__(self, name, out_pin, sensor_pin, thermistor):
        self.name = name
        self.out_pin = out_pin
        self.sensor_pin = sensor_pin
        self.thermistor = thermistor
        self.temp = AMBIENT
        self.duty = 0.
        self.gain, self.loss = HEAT_MODEL.get(name, DEFAULT_HEAT)


def _gear_ratio(text):
    ratio = 1.
    if not text:
        return ratio
    for pair in text.split(','):
        a, b = pair.split(':')
        ratio *= float(a) / float(b)
    return ratio


def _thermistor_params(cfg, sensor_type):
    """Steinhart-Hart points for a thermistor name, from the config's own
    [thermistor] sections or Klipper's temperature_sensors.cfg."""
    sec = 'thermistor ' + sensor_type
    for c in (cfg, Config(TEMPERATURE_SENSORS_CFG)):
        if sec in c.sections:
            s = c.sections[sec]
            if 'beta' in s:
                return {'t1': float(s['temperature1']),
                        'r1': float(s['resistance1']),
                        'beta': float(s['beta'])}
            pts = sorted((float(s['temperature%d' % i]),
                          float(s['resistance%d' % i])) for i in (1, 2, 3))
            return {'t1': pts[0][0], 'r1': pts[0][1], 't2': pts[1][0],
                    'r2': pts[1][1], 't3': pts[2][0], 'r3': pts[2][1]}
    return None


class Machine:
    def __init__(self, cfg, scenario, traffic, allow_cutter=False):
        self.cfg = cfg
        self.scenario = scenario
        self.traffic = traffic
        self.allow_cutter = allow_cutter
        self.bus = None
        self.boards = {}
        # Filament at the head's sensor. Set by the pretend box, or tests
        self.head_filament = True
        self.cuts = 0
        self.pos = dict(START)
        self.x_travel = 0.
        self.last_step_time = None
        self.step_count = 0
        self.gcode_started = None
        self.shutdowns = []
        self.probe_armed = self.probe_started_low = False
        self.probe_false_z = None
        self.probe_homing = False
        self.probe_offset = 0.
        self.rng = random.Random(789)
        self.outputs = {}
        self.levels = {}  # last level driven on each output pin
        self.unknown_inputs = set()
        self.tmc_regs = {}
        self.last_poll = None
        self.axes = {}
        self._load_axes()
        self.heaters = {}
        self._load_heaters()
        self.inverted = self._find_inversions()

    # ---- set up from the config
    def _load_axes(self):
        for sec, s in self.cfg.sections.items():
            if not (sec.startswith('stepper_') or sec == 'extruder'
                    or sec.startswith('extruder_stepper')
                    or sec.startswith('extruder')):
                continue
            if 'step_pin' not in s:
                continue
            name = sec[len('stepper_'):] if sec.startswith('stepper_') \
                else 'e'
            mcu, step_pin, _, _ = parse_pin(s['step_pin'])
            _, _, dir_invert, _ = parse_pin(s['dir_pin'])
            rot = float(s.get('rotation_distance', 40.))
            full = float(s.get('full_steps_per_rotation', 200))
            micro = float(s.get('microsteps', 16))
            step_dist = rot / (full * micro * _gear_ratio(s.get('gear_ratio')))
            self.axes[(mcu, step_pin)] = Axis(self, name, sec, mcu, step_pin,
                                              dir_invert, step_dist)
            self.pos.setdefault(name, 0.)

    def _load_heaters(self):
        for sec, s in self.cfg.sections.items():
            if not (sec in ('extruder', 'heater_bed')
                    or sec.startswith('heater_generic ')):
                continue
            if 'heater_pin' not in s or 'sensor_pin' not in s:
                continue
            out = parse_pin(s['heater_pin'])[:2]
            sensor = parse_pin(s['sensor_pin'])[:2]
            params = _thermistor_params(self.cfg, s.get('sensor_type', ''))
            therm = None
            if params is not None:
                from extras import thermistor
                therm = thermistor.Thermistor(
                    float(s.get('pullup_resistor', 4700.)),
                    float(s.get('inline_resistor', 0.)))
                if 'beta' in params:
                    therm.setup_coefficients_beta(params['t1'], params['r1'],
                                                  params['beta'])
                else:
                    therm.setup_coefficients(
                        params['t1'], params['r1'], params['t2'],
                        params['r2'], params['t3'], params['r3'])
            else:
                self.traffic.note("fake: sensor type %r of [%s] is not"
                                  " modelled" % (s.get('sensor_type'), sec))
            self.heaters[sec] = Heater(sec, out, sensor, therm)

    def _find_inversions(self):
        """Which modelled input pins the config treats as active low."""
        inv = {}
        for sec, s in self.cfg.sections.items():
            for key, val in s.items():
                if not isinstance(val, str) or '\n' in val:
                    continue
                for part in val.split(','):
                    part = part.strip()
                    if not part or len(part) > 40 or ' ' in part:
                        continue
                    try:
                        mcu, pin, invert, _ = parse_pin(part)
                    except ValueError:
                        continue
                    key2 = (mcu, pin)
                    if key2 in STALL_PINS or key2 in Z_TOP_PINS \
                            or key2 == Y_SWITCH_PIN:
                        inv[key2] = invert
        return inv

    # ---- called by the boards
    def attach_stepper(self, mcu, step_pin, dir_pin):
        axis = self.axes.get((mcu, step_pin))
        if axis is None:
            self.traffic.note("fake: stepper on %s:%s is not in the config,"
                              " its steps move nothing" % (mcu, step_pin))
        return axis

    def config_input(self, mcu, pin):
        key = (mcu, pin)
        if key not in MODELLED_INPUTS:
            self.unknown_inputs.add(key)

    def set_output(self, mcu, pin, duty):
        self.outputs[(mcu, pin)] = duty
        self.levels[(mcu, pin)] = int(duty >= 0.5)
        for h in self.heaters.values():
            if h.out_pin == (mcu, pin):
                h.duty = duty

    def set_level(self, mcu, pin, level):
        self.levels[(mcu, pin)] = int(level)

    def pin_level(self, mcu, pin):
        """Level of a pin as the board would read it back."""
        key = (mcu, pin)
        if key in MODELLED_INPUTS:
            return self.read_pin(mcu, pin)
        return self.levels.get(key, 0)

    def board_shutdown(self, name, reason):
        self.shutdowns.append((name, reason))
        self.traffic.note("fake: %s shut down: %s" % (name, reason))

    def probe_arm(self, on):
        self.probe_armed = on
        # Real Hi, 2026-12-27: started while the nozzle still rests on the bed,
        # the sensor takes lifting off for a touch
        self.probe_started_low = on and self.nozzle_z() <= self.bed_surface(
            self.pos['x'], self.pos['y'])
        self.probe_homing = False
        self.probe_false_z = None
        sc = self.scenario
        if (on and sc.name == 'probe_false'
                and self.heaters['extruder'].temp > sc.probe_false_temp
                and self.rng.random() < sc.probe_false_share):
            self.probe_false_z = self.nozzle_z() - self.rng.choice(
                (0., self.rng.uniform(0., sc.probe_false_mm)))
        if on and self.scenario.name == 'probe_uneven':
            lim = self.scenario.probe_uneven_mm
            self.probe_offset = self.rng.uniform(-lim, lim)

    # ---- the physics
    def bed_surface(self, x, y):
        if y > PAD_Y:
            return PAD_Z
        return (BED_TILT_X * (x - BED_CENTER[0])
                + BED_TILT_Y * (y - BED_CENTER[1]))

    def nozzle_z(self):
        if 'z1' in self.pos and any(a.name == 'z1'
                                    for a in self.axes.values()):
            return (self.pos['z'] + self.pos['z1']) / 2.
        return self.pos['z']

    def at_limit(self, axis):
        """At the frame: past the home switch at the low end."""
        lo, hi = TRAVEL[axis]
        lo -= HOME_OVERTRAVEL
        p = self.pos[axis]
        return p <= lo + 1e-6 or p >= hi - 1e-6

    def move(self, name, delta, t):
        self.last_step_time = t
        self.step_count += 1
        bus = self.bus
        if name in TRAVEL:
            if bus is not None and not bus.follows_steps(name):
                return  # faulted or disabled motor doesn't follow steps
            if bus is not None and bus.box is not None and bus.box.holding():
                self.traffic.broken("%s moved while the box held the line"
                                    % (name.upper(),))
            new = self.pos[name] + delta
            lo, hi = TRAVEL[name]
            lo -= HOME_OVERTRAVEL  # the home switch end has some room
            if new < lo - 1e-9 or new > hi + 1e-9:
                new = max(lo, min(hi, new))
                if not (bus is not None and bus.stall_armed(name)):
                    self.traffic.broken(
                        "%s driven past its end of travel (%g..%g)"
                        % (name.upper(), lo, hi))
            if name == 'x':
                # x_fault counts travel outside stall homing, so the fault
                # comes during an ordinary move
                if bus is None or not bus.stall_armed('x'):
                    self.x_travel += abs(new - self.pos['x'])
                if new > CUTTER_X and not self.allow_cutter:
                    self.traffic.broken("X moved into the filament cutter"
                                        " zone (X > %g)" % (CUTTER_X,))
                if self.pos['x'] < CUT_SWITCH_X <= new:
                    self.cuts += 1
                    if self.extruder_temp() < COLD_CUT:
                        self.traffic.broken("filament cut with a cold nozzle"
                                            " (below %g C)" % (COLD_CUT,))
                if (self.scenario.name == 'x_fault' and bus is not None
                        and self.x_travel >= self.scenario.fault_after_mm):
                    bus.fault('x')
            self.pos[name] = new
        elif name in ('z', 'z1'):
            new = self.pos[name] + delta
            if new > Z_TOP + Z_TOP_ALLOWANCE:
                self.traffic.broken("Z driven more than %g mm past the top"
                                    " (%g)" % (Z_TOP_ALLOWANCE, Z_TOP))
                new = min(new, Z_TOP_HARD)
            self.pos[name] = new
            bed = self.bed_surface(self.pos['x'], self.pos['y'])
            if self.nozzle_z() < bed - CRASH_DEPTH:
                self.traffic.broken("nozzle pushed more than %g mm into the"
                                    " bed" % (CRASH_DEPTH,))
                self.pos[name] -= delta  # the bed stops it
        else:
            self.pos[name] = self.pos.get(name, 0.) + delta

    def stall_pin_active(self, axis):
        bus = self.bus
        if bus is None:
            return False
        if bus.has_fault(axis):
            # Assumption (no Hi log): a faulted motor raises its stall pin.
            # Stock looks at the motors when the pin changes (Hi log, key789)
            return True
        # A motor in stall mode 1 that is pushed against the frame stalls
        return bus.stall_armed(axis) and self.at_limit(axis)

    def switch_pressed(self, axis):
        """Home switches (X, Y) and top Z switches. The endstop_never and
        endstop_already scenarios act here (INTERFACES.md), not on the stall
        pins."""
        sc = self.scenario.name
        if sc == 'endstop_never':
            return False
        if sc == 'endstop_already':
            return True
        if sc == 'z_switch_dead' and axis == 'z1':
            return False
        if axis in TRAVEL:
            # Home switches at the low end of travel (Hi file: X homes to
            # -19, Y to -7)
            return self.pos[axis] <= TRAVEL[axis][0] + 1e-6
        if not any(a.name == axis for a in self.axes.values()):
            axis = 'z'
        return self.pos[axis] >= Z_TOP - 1e-9

    def swap_line_active(self):
        """The nozzle board's PA15, seen as !PC7 on the main board: the X
        switch passed through by io_remap, or the probe while it measures.
        The fake doesn't model io_remap's own board commands (formats
        unknown); it always passes the X switch through."""
        return self.switch_pressed('x') or self.probe_contact()

    def probe_contact(self):
        sc = self.scenario
        if not self.probe_armed or sc.name == 'probe_never':
            return False
        trigger = self.bed_surface(self.pos['x'], self.pos['y'])
        if sc.name == 'probe_early':
            trigger += sc.probe_early_mm
        elif sc.name == 'probe_uneven':
            trigger += self.probe_offset
        if (self.probe_homing and self.probe_false_z is not None
                and self.nozzle_z() <= self.probe_false_z + 1e-6):
            return True
        return self.probe_started_low or self.nozzle_z() <= trigger

    def read_pin(self, mcu, pin):
        """The level a board reads on an input pin."""
        key = (mcu, pin)
        if key in STALL_PINS:
            active = self.stall_pin_active(STALL_PINS[key])
            return int(active != self.inverted.get(key, False))
        if key in Z_TOP_PINS:
            active = self.switch_pressed(Z_TOP_PINS[key])
            return int(active != self.inverted.get(key, False))
        if key == Y_SWITCH_PIN:
            return int(self.switch_pressed('y'))  # ^PB13: high when pressed
        if key == X_SWITCH_PIN:
            return int(not self.switch_pressed('x'))  # pull-up, low pressed
        if key in (PROBE_PIN, SWAP_PIN):
            return int(self.swap_line_active() != PROBE_PIN_ACTIVE_LOW)
        if key == HEAD_SENSOR_PIN:
            return int(not self.head_filament)
        if key == CUT_SWITCH_PIN:
            return int(self.pos['x'] < CUT_SWITCH_X)
        return 0

    def extruder_temp(self):
        h = self.heaters.get('extruder')
        return h.temp if h is not None else AMBIENT

    def read_adc(self, mcu, pin, min_value, max_value, count, adc_max):
        for h in self.heaters.values():
            if h.sensor_pin == (mcu, pin) and h.thermistor is not None:
                return h.thermistor.calc_adc(h.temp)
        # Anything else (MCU temperature etc.): a reading in the middle of
        # the allowed range
        return (min_value + max_value) / 2. / (count * adc_max)

    def poll(self, t):
        if self.last_poll is None:
            self.last_poll = t
            return
        dt = t - self.last_poll
        self.last_poll = t
        sc = self.scenario
        for h in self.heaters.values():
            power = h.duty
            if sc.name == 'heater_cold' and h.name == sc.cold_heater:
                power = 0.
            h.temp += (h.gain * power - h.loss * (h.temp - AMBIENT)) * dt
        if (sc.name == 'board_lost' and self.gcode_started is not None
                and t >= self.gcode_started + sc.lost_after):
            b = self.boards.get(sc.lost_board)
            if b is not None and not b.lost:
                b.lost = True
                self.traffic.note("fake: %s disconnected (board_lost)"
                                  % (sc.lost_board,))

    # ---- TMC2208 uart (Z, Z1 and extruder drivers, Hi file)
    def driver_fault(self, mcu, uart, gstat):
        """A TMC2208 that reset itself (GSTAT reset, datasheet: it then has
        its power-on registers) or reports an error (GSTAT drv_err/uv_cp)."""
        found = [k for k in self.tmc_regs if k[:2] == (mcu, uart)]
        assert found, (mcu, uart, sorted(self.tmc_regs))
        for key in found:
            regs = self.tmc_regs[key]
            if gstat & 1:
                for reg in list(regs):
                    if reg not in (TMC_IFCNT, TMC_IOIN):
                        regs[reg] = 0
            regs[TMC_GSTAT] = gstat
        self.traffic.note("fake: driver %s %s GSTAT=%d" % (mcu, uart, gstat))

    def tmc_transfer(self, mcu, uart, write, read):
        bits = int.from_bytes(write, 'little')
        nbytes = (len(write) * 8) // 10
        data = [(bits >> (10 * i + 1)) & 0xff for i in range(nbytes)]
        if len(data) < 4 or data[-1] != _tmc_crc(data[:-1]):
            self.traffic.note("fake: bad TMC uart datagram on %s" % (mcu,))
            return b''
        addr, reg = data[1], data[2]
        regs = self.tmc_regs.setdefault((mcu, uart, addr), {
            TMC_GSTAT: 0, TMC_IFCNT: 0, TMC_IOIN: TMC2208_VERSION << 24})
        if reg & 0x80 and len(data) >= 8:
            reg &= 0x7f
            val = (data[3] << 24) | (data[4] << 16) | (data[5] << 8) | data[6]
            if reg == TMC_GSTAT:
                val = 0  # write 1 to clear
            regs[reg] = val
            regs[TMC_IFCNT] = (regs[TMC_IFCNT] + 1) & 0xff
            return b''
        if not read:
            return b''
        val = regs.get(reg, 0)
        msg = [0x05, 0xff, reg, (val >> 24) & 0xff, (val >> 16) & 0xff,
               (val >> 8) & 0xff, val & 0xff]
        msg.append(_tmc_crc(msg))
        out = 0
        for i, d in enumerate(msg):
            out |= ((d << 1) | 0x200) << (10 * i)
        return out.to_bytes(10, 'little')

    # ---- report
    def temperatures(self):
        out = {}
        for name, key in (('nozzle', 'extruder'), ('bed', 'heater_bed')):
            h = self.heaters.get(key)
            out[name] = round(h.temp, 1) if h else None
        return out

    def heaters_on(self):
        return [h.name for h in self.heaters.values() if h.duty > 0.]

    def position(self):
        return {'x': round(self.pos['x'], 3), 'y': round(self.pos['y'], 3),
                'z': round(self.nozzle_z(), 3)}


def _tmc_crc(data):
    # Trinamic uart CRC8 (datasheet), bit order as in the TMC22xx datagram
    crc = 0
    for b in data:
        for _ in range(8):
            if (crc >> 7) ^ (b & 0x01):
                crc = ((crc << 1) ^ 0x07) & 0xff
            else:
                crc = (crc << 1) & 0xff
            b >>= 1
    return crc

