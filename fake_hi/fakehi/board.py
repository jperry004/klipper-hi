# A pretend Klipper control board on a pseudo-terminal.
#
# It speaks Klipper's serial protocol (message blocks, sequence numbers,
# CRC16) with a command list (data dictionary) loaded from a JSON file, and
# acts on the commands like Klipper's own board firmware does (src/ in
# Klipper d7cea5bb: command.c, basecmd.c, stepper.c, endstop.c, trsync.c,
# adccmds.c, gpiocmds.c, tmcuart.c). Pins are passed to the Machine, which
# says what the pretend printer does with them.
#
# Any command the fake doesn't understand fails the test: it is recorded as
# a broken rule and the board shuts down with "Invalid command". It never
# answers OK to something it doesn't know.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import math
import os
import pty
import struct
import termios
import time
import tty
import zlib

import msgproto  # Klipper's own message format (klipper/klippy)

from . import DICTS_DIR, machine
from .traffic import board_command_rule

# Commands real firmware still runs while shut down (DECL_COMMAND_FLAGS
# HF_IN_SHUTDOWN in Klipper src/)
IN_SHUTDOWN = ('identify', 'get_config', 'get_clock', 'get_uptime',
               'emergency_stop', 'clear_shutdown', 'debug_nop', 'debug_ping',
               'debug_read', 'debug_write', 'reset', 'config_reset')
# Free move slots after finalize_config, when the command list doesn't say
# (fake)
STAND_IN_MOVE_COUNT = 1024
POSITION_BIAS = 0x40000000


class Move:
    __slots__ = ('interval', 'count', 'add', 'dir')

    def __init__(self, interval, count, add, direction):
        self.interval = interval
        self.count = count
        self.add = add
        self.dir = direction


class Stepper:
    def __init__(self, board, oid, step_pin, dir_pin, invert_step):
        self.board = board
        self.oid = oid
        self.step_pin = step_pin
        self.dir_pin = dir_pin
        self.moves = []
        self.next_dir = 0
        self.need_reset = False
        # Like the firmware, step times are 32-bit board clocks that wrap
        self.next32 = 0
        self.count = 0
        self.interval = self.add = 0
        self.cur_dir = 0
        self.position = 0  # steps, +1 per step with the dir pin high
        self.axis = board.machine.attach_stepper(board.name, step_pin,
                                                 dir_pin)

    def queue_step(self, interval, count, add):
        if not count:
            self.board.shutdown("Invalid count parameter")
            return
        if self.need_reset and not self.count and not self.moves:
            return  # firmware drops moves until reset_step_clock
        self.moves.append(Move(interval, count, add, self.next_dir))

    def reset_clock(self, clock32):
        if self.count or self.moves:
            self.board.shutdown("Can't reset time when stepper active")
            return
        self.next32 = clock32 & 0xffffffff
        self.need_reset = False

    def stop(self):
        self.moves = []
        self.count = 0
        self.need_reset = True

    def advance(self, until):
        """Take every step due up to clock `until`."""
        axis = self.axis
        while True:
            if not self.count:
                if not self.moves:
                    return
                m = self.moves.pop(0)
                self.interval, self.count, self.add = m.interval, m.count, \
                    m.add
                self.cur_dir = m.dir
                self.board.machine.set_level(self.board.name, self.dir_pin,
                                             m.dir)
            t32 = (self.next32 + self.interval) & 0xffffffff
            diff = (t32 - until) & 0xffffffff
            if diff >= 0x80000000:
                diff -= 0x100000000
            if diff > 0:
                return
            t = until + diff
            self.next32 = t32
            self.interval = (self.interval + self.add) & 0xffffffff
            self.count -= 1
            self.position += 1 if self.cur_dir else -1
            if axis is not None:
                axis.step(self.cur_dir, self.board.real_time(t))


class Trsync:
    def __init__(self, board, oid):
        self.board = board
        self.oid = oid
        self.can_trigger = False
        self.reason = 0
        self.next_report = None
        self.report_ticks = 0
        self.expire_time = None
        self.expire_reason = 0
        self.signals = []

    def trigger(self, reason, clock):
        if not self.can_trigger:
            return
        self.can_trigger = False
        self.reason = reason
        self.expire_time = None
        for func in self.signals:
            func()
        self.signals = []
        self.board.send('trsync_state', oid=self.oid, can_trigger=0,
                        trigger_reason=reason, clock=clock & 0xffffffff)

    def poll(self, now):
        if self.expire_time is not None and now >= self.expire_time:
            self.trigger(self.expire_reason, now)
        if self.next_report is not None and now >= self.next_report:
            self.board.send('trsync_state', oid=self.oid,
                            can_trigger=int(self.can_trigger),
                            trigger_reason=self.reason,
                            clock=now & 0xffffffff)
            while self.next_report <= now:
                self.next_report += max(self.report_ticks, 1)


class Endstop:
    def __init__(self, board, oid, pin, pull_up):
        self.board = board
        self.oid = oid
        self.pin = pin
        self.homing = False
        self.start = 0
        self.rest = 0
        self.pin_value = 1
        self.trsync = None
        self.reason = 0
        self.next_clock = 0

    def poll(self, now):
        if not self.homing or now < self.start:
            return
        level = self.board.machine.read_pin(self.board.name, self.pin)
        self.next_clock = now + self.rest
        if level == self.pin_value:
            self.homing = False
            self.trsync.trigger(self.reason, now)


class DigitalOut:
    def __init__(self, board, oid, pin, value, default, max_duration,
                 hard_pwm=False, cycle_ticks=0):
        self.board = board
        self.oid = oid
        self.pin = pin
        self.default = default
        self.max_duration = max_duration
        self.hard_pwm = hard_pwm
        self.cycle_ticks = cycle_ticks
        self.events = []
        self.value = 0.
        self.last_event = board.clock()
        self.set(value if not hard_pwm else value / board.pwm_max)

    def set(self, duty):
        self.value = max(0., min(1., float(duty)))
        self.board.machine.set_output(self.board.name, self.pin, self.value)

    def default_duty(self):
        if self.hard_pwm:
            return self.default / self.board.pwm_max
        return float(self.default)

    def queue(self, clock64, raw):
        self.events.append((clock64, raw))
        self.events.sort(key=lambda e: e[0])

    def poll(self, now):
        while self.events and self.events[0][0] <= now:
            clock64, raw = self.events.pop(0)
            if self.hard_pwm:
                self.set(raw / self.board.pwm_max)
            elif self.cycle_ticks:
                self.set(raw / self.cycle_ticks)
            else:
                self.set(1. if raw else 0.)
            self.last_event = clock64
        if (self.max_duration and not self.events
                and abs(self.value - self.default_duty()) > 1e-9
                and now > self.last_event + self.max_duration):
            self.board.shutdown(
                "Missed scheduling of next hard pwm event" if self.hard_pwm
                else "Missed scheduling of next digital out event")


class AnalogIn:
    def __init__(self, board, oid, pin):
        self.board = board
        self.oid = oid
        self.pin = pin
        self.sample_count = 0

    def query(self, p):
        self.next_begin = self.board.ext(p['clock'])
        self.sample_ticks = p['sample_ticks']
        self.sample_count = p['sample_count']
        self.rest_ticks = p['rest_ticks']
        self.bytes_per_report = max(p.get('bytes_per_report', 2), 2)
        self.min_value = p['min_value']
        self.max_value = p['max_value']
        self.range_check_count = p['range_check_count']
        self.invalid = 0
        self.data = bytearray()

    def poll(self, now):
        if not self.sample_count:
            return
        board = self.board
        while now >= self.next_begin + self.sample_ticks * self.sample_count:
            frac = board.machine.read_adc(board.name, self.pin,
                                          self.min_value, self.max_value,
                                          self.sample_count, board.adc_max)
            value = int(round(frac * board.adc_max)) * self.sample_count
            value = max(0, min(0xffff, value))
            if self.min_value <= value <= self.max_value:
                self.invalid = 0
            else:
                self.invalid += 1
                if self.invalid >= self.range_check_count:
                    board.shutdown("ADC out of range")
                    return
            self.next_begin += self.rest_ticks
            if board.old_analog:
                # Older firmware, like the Hi's (Hi log): one value a report
                board.send('analog_in_state', oid=self.oid,
                           next_clock=self.next_begin & 0xffffffff,
                           value=value)
                continue
            self.data += struct.pack('<H', value)
            if len(self.data) + 2 > self.bytes_per_report:
                board.send('analog_in_state', oid=self.oid,
                           next_clock=self.next_begin & 0xffffffff,
                           values=bytes(self.data))
                self.data = bytearray()


class Buttons:
    """Input pins reported on change, like Klipper's src/buttons.c."""
    def __init__(self, board, oid, count):
        self.board = board
        self.oid = oid
        self.pins = []
        self.rest = 0
        self.next_check = None

    def query(self, p):
        self.next_check = self.board.ext(p['clock'])
        self.rest = p['rest_ticks']
        self.pressed = self.last = p['invert']
        self.ack_count = 0
        self.reports = []
        self.retransmit_ticks = max(p['retransmit_count'], 1) * self.rest
        self.last_send = None
        if not self.rest:
            self.next_check = None

    def ack(self, count):
        self.ack_count = (self.ack_count + count) & 0xff
        self.reports = self.reports[count:]

    def send(self, now):
        self.last_send = now
        self.board.send('buttons_state', oid=self.oid,
                        ack_count=self.ack_count, state=bytes(self.reports))

    def poll(self, now):
        if self.next_check is None:
            return
        while now >= self.next_check:
            status = 0
            for i, pin in enumerate(self.pins):
                if self.board.machine.read_pin(self.board.name, pin):
                    status |= 1 << i
            diff = status ^ self.pressed
            if diff:
                debounced = ~(status ^ self.last) & 0xff
                if diff & debounced:
                    self.pressed = (self.pressed & ~debounced) | (
                        status & debounced)
                    if len(self.reports) < 8:
                        self.reports.append(self.pressed & 0xff)
                        self.send(now)
            self.last = status
            self.next_check += self.rest
        if (self.reports and self.last_send is not None
                and now - self.last_send > self.retransmit_ticks):
            self.send(now)


def hi_log_move_count(name):
    """The move count the Hi log shows for a board, kept in its stand-in
    list (a real board's dictionary doesn't say it)."""
    path = os.path.join(DICTS_DIR, name + '.json')
    try:
        with open(path) as f:
            return json.load(f).get('fake_hi_move_count', STAND_IN_MOVE_COUNT)
    except (OSError, ValueError):
        return STAND_IN_MOVE_COUNT


class ZAlign:
    """Creality's board-side Z homing to the top switches (z_align and
    z_align_up objects). Formats: the Hi's real board lists. What it does
    is worked out from the Hi log (hi_data/log_excerpts/home.txt), so parts
    are ASSUMED and marked:
    - Each motor listed with *_add steps towards its switch (dir level =
      not zd_up, Hi file: "level that moves away from the switch") every
      quickSpeed board ticks, until its switch (zes_pin, level != zes_untrig)
      reads triggered filterCnt times in a row.
    - A motor stops after risingDist steps at most (Hi log: 12000 steps =
      the Hi file's safe_rising_dist 15 mm).
    - Reply z_align_status flag=0 at the start, then flag=1 with
      deltaError1 = steps of the first motor minus the second when both
      found their switch (Hi log). ASSUMED: flag=2 when a motor used up
      risingDist without its switch. slowSpeed is not modelled."""
    FLAG_RUNNING, FLAG_DONE, FLAG_NOT_FOUND = 0, 1, 2

    def __init__(self, board, oid):
        self.board = board
        self.oid = oid
        self.motors = {}
        self.running = False

    def add(self, p):
        m = self.board.machine
        self.motors[p['z_indx']] = {
            'axis': m.attach_stepper(self.board.name, p['zs_pin'],
                                     p['zd_pin']),
            'dir_pin': p['zd_pin'], 'up_level': int(not p['zd_up']),
            'switch': p['zes_pin'], 'untrig': p['zes_untrig'],
            'steps': 0, 'hits': 0, 'done': False}
        m.config_input(self.board.name, p['zes_pin'])

    def start(self, p, now):
        if not p['enable']:
            self.running = False
            return
        self.interval = max(int(p['quickSpeed']), 1)
        self.limit = int(p['risingDist'])
        self.filter = max(int(p['filterCnt']), 1)
        self.next_step = now + self.interval
        for mo in self.motors.values():
            mo.update(steps=0, hits=0, done=False)
            self.board.machine.set_level(self.board.name, mo['dir_pin'],
                                         mo['up_level'])
        self.running = True
        self.board.send('z_align_status', oid=self.oid,
                        flag=self.FLAG_RUNNING, deltaError1=0)

    def poll(self, now):
        if not self.running:
            return
        m = self.board.machine
        while self.running and self.next_step <= now:
            t = self.board.real_time(self.next_step)
            for mo in self.motors.values():
                if mo['done']:
                    continue
                level = m.read_pin(self.board.name, mo['switch'])
                if int(bool(level)) != mo['untrig']:
                    mo['hits'] += 1
                    if mo['hits'] >= self.filter:
                        mo['done'] = 'found'
                        continue
                else:
                    mo['hits'] = 0
                if mo['steps'] >= self.limit:
                    mo['done'] = 'limit'
                    continue
                if mo['axis'] is not None:
                    mo['axis'].step(mo['up_level'], t)
                mo['steps'] += 1
            self.next_step += self.interval
            if all(mo['done'] for mo in self.motors.values()):
                self.finish()

    def finish(self):
        self.running = False
        motors = [self.motors[k] for k in sorted(self.motors)]
        if any(mo['done'] != 'found' for mo in motors):
            flag, delta = self.FLAG_NOT_FOUND, 0
        else:
            flag = self.FLAG_DONE
            delta = (motors[0]['steps'] - motors[-1]['steps']
                     if len(motors) > 1 else 0)
        self.board.send('z_align_status', oid=self.oid, flag=flag,
                        deltaError1=delta)


class Lis2dw:
    """An accelerometer behind an SPI cs pin, with the 2023 lis2dw commands
    (Klipper then: src/sensor_lis2dw.c). It feels the axis shake on a spring.
    What it can't do is lose samples."""
    RATE = 1600.
    SCALE = 9.80665 * 1.952 / 4  # mm/s^2 per count at +-16 g (datasheet)

    def __init__(self, board, oid, spi):
        self.board = board
        self.oid = oid
        self.axis = machine.ACCEL_PINS[(board.name, spi.pin)]
        self.running = False
        self.data = b''
        self.sequence = 0

    def query(self, p, now):
        if p['rest_ticks']:
            omega = 2. * math.pi * machine.RESONANCE[self.axis]
            self.decay = machine.DAMPING * omega
            self.omega = omega * math.sqrt(1. - machine.DAMPING**2)
            self.start = self.board.ext(p['clock'])
            self.count = self.sequence = 0
            self.data = b''
            self.pos, self.vel = self.board.machine.pos[self.axis], 0.
            self.running = True
        else:
            self.running = False
            if self.data:
                self.report()
            self.status(p, now)

    def status(self, p, now):
        self.board.send('lis2dw_status', oid=p['oid'],
                        clock=now & 0xffffffff, query_ticks=100,
                        next_sequence=self.sequence & 0xffff,
                        buffered=len(self.data), fifo=0, limit_count=0)

    def report(self):
        self.board.send('lis2dw_data', oid=self.oid,
                        sequence=self.sequence & 0xffff, data=self.data)
        self.sequence += 1
        self.data = b''

    def poll(self, now):
        step = self.board.freq / self.RATE
        while self.running and self.start + (self.count + 1) * step <= now:
            # The weight on its spring for one sample, exactly
            t, base = 1. / self.RATE, self.board.machine.pos[self.axis]
            y, v, d, w = self.pos - base, self.vel, self.decay, self.omega
            b = (v + d * y) / w
            e, c, s = math.exp(-d * t), math.cos(w * t), math.sin(w * t)
            y2 = e * (y * c + b * s)
            v2 = -d * y2 + e * w * (b * c - y * s)
            self.pos, self.vel = y2 + base, v2
            accel = -(w * w + d * d) * y2 - 2. * d * v2
            counts = [accel / self.SCALE, 0., 9806.65 / self.SCALE]
            self.data += struct.pack('<3h', *[
                max(-32768, min(32767, int(round(n)))) for n in counts])
            self.count += 1
            if len(self.data) >= 48:
                self.report()


class Spi:
    """An SPI device: the registers of a LIS2DW chip."""
    def __init__(self, pin):
        self.pin = pin
        self.regs = {0x0f: 0x44}  # who am I (datasheet)

    def transfer(self, data):
        reg = data[0]
        if reg & 0x80:
            return bytes([0]) + bytes([self.regs.get(reg & 0x7f, 0)]
                                      * (len(data) - 1))
        self.regs[reg] = data[1]
        return bytes(len(data))


class FakeBoard:
    def __init__(self, name, dict_path, machine, traffic):
        self.name = name
        self.machine = machine
        self.traffic = traffic
        with open(dict_path, 'rb') as f:
            raw = f.read()
        info = json.loads(raw)
        self.stand_in = info.get('fake_hi_stand_in')
        # A real board's dictionary doesn't say this; the Hi log numbers
        # are kept in the stand-in lists
        self.dict_move_count = info.get('fake_hi_move_count',
                                        hi_log_move_count(name))
        self.parser = msgproto.MessageParser(warn_prefix="fake %s: " % name)
        self.parser.process_identify(raw, decompress=False)
        self.zdict = zlib.compress(raw)
        self.commands = set()
        for fmt in info['commands']:
            self.commands.add(fmt.split()[0])
        self.responses = {fmt.split()[0] for fmt in info['responses']}
        self.old_analog = any(f.startswith('analog_in_state ')
                              and ' value=' in f for f in info['responses'])
        cfg = self.parser.config
        self.freq = float(cfg['CLOCK_FREQ'])
        self.adc_max = float(cfg.get('ADC_MAX', 4095))
        self.pwm_max = float(cfg.get('PWM_MAX', 255))
        # Board clocks start at an odd value, like a board that has been on
        # for a while, so 32-bit clock wrap-around gets exercised.
        self.t_base = time.monotonic() - 50. - 7.3 * len(name)
        master, slave = pty.openpty()
        tty.setraw(slave, termios.TCSANOW)
        os.set_blocking(master, False)
        self.master, self.slave = master, slave
        self.port = os.ttyname(slave)
        self.next_seq = msgproto.MESSAGE_DEST
        self.inbuf = bytearray()
        self.lost = False       # board_lost: unplugged, says nothing
        self.locked_up = False  # after a reset command, like the real Hi
        self.power_on()
        self.handlers = {
            'identify': self.cmd_identify,
            'get_config': self.cmd_get_config,
            'allocate_oids': self.cmd_allocate_oids,
            'finalize_config': self.cmd_finalize_config,
            'get_clock': self.cmd_get_clock,
            'get_uptime': self.cmd_get_uptime,
            'emergency_stop': lambda p: self.shutdown("Command request"),
            'clear_shutdown': self.cmd_clear_shutdown,
            'debug_nop': lambda p: None,
            'debug_ping': lambda p: self.send('pong', data=p['data']),
            'reset': self.cmd_reset,
            'config_reset': self.cmd_reset,
            'config_stepper': self.cmd_config_stepper,
            'queue_step': self.cmd_queue_step,
            'set_next_step_dir': self.cmd_set_next_step_dir,
            'reset_step_clock': self.cmd_reset_step_clock,
            'stepper_get_position': self.cmd_stepper_get_position,
            'stepper_stop_on_trigger': self.cmd_stepper_stop_on_trigger,
            'config_trsync': self.cmd_config_trsync,
            'trsync_start': self.cmd_trsync_start,
            'trsync_set_timeout': self.cmd_trsync_set_timeout,
            'trsync_trigger': self.cmd_trsync_trigger,
            'config_endstop': self.cmd_config_endstop,
            'endstop_home': self.cmd_endstop_home,
            'endstop_query_state': self.cmd_endstop_query_state,
            'config_digital_out': self.cmd_config_digital_out,
            'set_digital_out_pwm_cycle': self.cmd_set_pwm_cycle,
            'queue_digital_out': self.cmd_queue_digital_out,
            'update_digital_out': self.cmd_update_digital_out,
            'set_digital_out': self.cmd_set_digital_out,
            'config_pwm_out': self.cmd_config_pwm_out,
            'queue_pwm_out': self.cmd_queue_pwm_out,
            'set_pwm_out': self.cmd_set_pwm_out,
            'config_analog_in': self.cmd_config_analog_in,
            'query_analog_in': self.cmd_query_analog_in,
            'config_tmcuart': self.cmd_config_tmcuart,
            'tmcuart_send': self.cmd_tmcuart_send,
            'config_buttons': self.cmd_config_buttons,
            'buttons_add': self.cmd_buttons_add,
            'buttons_query': self.cmd_buttons_query,
            'buttons_ack': self.cmd_buttons_ack,
            # K2 pin read (stand-in list only, K2 code)
            'query_gpio_status': self.cmd_query_gpio_status,
            # The accelerometers
            'config_spi': self.cmd_config_spi,
            'spi_set_software_bus': lambda p: self.obj(p['oid'], Spi),
            'spi_send': self.cmd_spi_send,
            'spi_transfer': self.cmd_spi_transfer,
            'config_lis2dw': self.cmd_config_lis2dw,
            'query_lis2dw': self.cmd_query_lis2dw,
            'query_lis2dw_status': self.cmd_query_lis2dw_status,
            # Creality's board-side Z homing (Hi's real board lists)
            'config_z_align': self.cmd_config_z_align,
            'config_z_align_up': self.cmd_config_z_align,
            'config_z_align_add': self.cmd_z_align_add,
            'config_z_align_up_add': self.cmd_z_align_add,
            'query_z_align': self.cmd_query_z_align,
            'query_z_align2': self.cmd_query_z_align,
            'query_z_align_up': self.cmd_query_z_align,
            # K2 probe commands (stand-in list only, K2 code)
            'config_prtouch_pres': self.cmd_prtouch_config,
            'start_prtouch_pres': self.cmd_prtouch_pres_start,
            'stop_prtouch_pres': self.cmd_prtouch_pres_stop,
            'config_prtouch_step': self.cmd_prtouch_config,
            'start_prtouch_step': self.cmd_prtouch_ack,
            'stop_prtouch_step': self.cmd_prtouch_ack,
            'config_prtouch_apax': self.cmd_prtouch_config,
            'start_prtouch_apax': self.cmd_prtouch_ack,
            'stop_prtouch_apax': self.cmd_prtouch_ack,
        }

    def power_on(self):
        """Forget everything, as after a power cycle or a board restart."""
        self.is_shutdown = False
        self.shutdown_reason = None
        self.oids = None
        self.move_count = 0
        self.config_crc = 0
        self.objs = {}
        self.steppers = []
        self.timed = []

    # ---- clocks
    def clock(self, t_real=None):
        if t_real is None:
            t_real = time.monotonic()
        return int((t_real - self.t_base) * self.freq)

    def real_time(self, clock64):
        return self.t_base + clock64 / self.freq

    def ext(self, clock32):
        """Widen a 32-bit clock from Klipper to the board's 64-bit clock."""
        now = self.clock()
        diff = (clock32 - now) & 0xffffffff
        if diff >= 0x80000000:
            diff -= 0x100000000
        return now + diff

    # ---- wire
    def fileno(self):
        return self.master

    def send(self, name, **params):
        if self.lost or self.locked_up:
            return
        fmt = self.parser.messages_by_name[name]
        cmd = fmt.encode_by_name(**params)
        self._write_block(cmd)
        self.traffic.record(self.name, 'out', fmt.format_params(params),
                            name=name)

    def _write_block(self, cmd):
        out = [msgproto.MESSAGE_MIN + len(cmd), self.next_seq] + list(cmd)
        out += msgproto.crc16_ccitt(out)
        out.append(msgproto.MESSAGE_SYNC)
        try:
            os.write(self.master, bytes(out))
        except (BlockingIOError, OSError):
            pass

    def read_input(self):
        try:
            data = os.read(self.master, 4096)
        except (BlockingIOError, OSError):
            return
        if self.lost or self.locked_up:
            return
        self.inbuf += data
        while self.inbuf:
            n = self.parser.check_packet(self.inbuf)
            if n == 0:
                return
            if n < 0:
                # Bad block: skip to the next sync byte and ask again
                i = self.inbuf.find(bytes([msgproto.MESSAGE_SYNC]))
                if i < 0:
                    self.inbuf = bytearray()
                else:
                    self.inbuf = self.inbuf[i + 1:]
                self._write_block([])
                continue
            block = bytes(self.inbuf[:n])
            self.inbuf = self.inbuf[n:]
            if block[msgproto.MESSAGE_POS_SEQ] != self.next_seq:
                self._write_block([])  # NAK: wait for the retransmit
                continue
            self.next_seq = (((block[msgproto.MESSAGE_POS_SEQ] + 1)
                              & msgproto.MESSAGE_SEQ_MASK)
                             | msgproto.MESSAGE_DEST)
            self.dispatch(block)
            if not self.locked_up:
                self._write_block([])  # ack

    def dispatch(self, block):
        parser = self.parser
        pos = msgproto.MESSAGE_HEADER_SIZE
        end = len(block) - msgproto.MESSAGE_TRAILER_SIZE
        while pos < end:
            msgid, _ = parser.msgid_parser.parse(block, pos)
            mid = parser.messages_by_id.get(msgid)
            if mid is None or not hasattr(mid, 'name') \
                    or mid.name not in self.commands:
                self.traffic.record(self.name, 'in', 'unknown id %d'
                                    % (msgid,), name='#unknown')
                self.traffic.broken("unknown command id %d sent to %s"
                                    % (msgid, self.name))
                self.shutdown("Invalid command")
                return
            params, pos = mid.parse(block, pos)
            name = mid.name
            self.traffic.record(self.name, 'in', mid.format_params(params),
                                name=name)
            rule = board_command_rule(name)
            if rule:
                self.traffic.broken("%s sent to %s" % (rule, self.name))
            if self.is_shutdown and name not in IN_SHUTDOWN:
                self.send('is_shutdown',
                          static_string_id=self.shutdown_reason)
                continue
            handler = self.handlers.get(name)
            if handler is None:
                self.traffic.broken(
                    "command the fake doesn't understand: %s on %s"
                    % (name, self.name))
                self.shutdown("Invalid command")
                return
            handler(params)
            if self.locked_up:
                return

    def shutdown(self, reason):
        if self.is_shutdown:
            return
        ids = self.parser.enumerations.get('static_string_id', {})
        self.is_shutdown = True
        # Sent as the text; msgproto turns it into the board's string id
        self.shutdown_reason = reason if reason in ids else "Invalid command"
        for s in self.steppers:
            s.stop()
        for obj in self.objs.values():
            if isinstance(obj, DigitalOut):
                obj.events = []
                obj.set(obj.default_duty())
            elif isinstance(obj, AnalogIn):
                obj.sample_count = 0
            elif isinstance(obj, Endstop):
                obj.homing = False
            elif isinstance(obj, Trsync):
                obj.can_trigger = False
                obj.next_report = obj.expire_time = None
        self.machine.board_shutdown(self.name, reason)
        self.send('shutdown', clock=self.clock() & 0xffffffff,
                  static_string_id=self.shutdown_reason)

    # ---- timing, called by the machine loop
    def advance_steppers(self, t_real):
        # A lost board (cable cut) keeps running its firmware, so its own
        # max_duration checks still turn its heater off. A locked-up one
        # doesn't.
        if self.locked_up:
            return
        now = self.clock(t_real)
        for s in self.steppers:
            s.advance(now)

    def poll(self, t_real):
        if self.locked_up:
            return
        now = self.clock(t_real)
        for obj in self.timed:
            obj.poll(now)

    # ---- basic commands
    def cmd_identify(self, p):
        off, count = p['offset'], p['count']
        self.send('identify_response', offset=off,
                  data=self.zdict[off:off + count])

    def cmd_get_config(self, p):
        self.send('config', is_config=int(self.move_count > 0),
                  crc=self.config_crc, is_shutdown=int(self.is_shutdown),
                  move_count=self.move_count)

    def cmd_allocate_oids(self, p):
        if self.oids is not None:
            self.shutdown("oids already allocated")
            return
        self.oids = p['count']

    def cmd_finalize_config(self, p):
        self.move_count = self.dict_move_count
        self.config_crc = p['crc']

    def cmd_get_clock(self, p):
        self.send('clock', clock=self.clock() & 0xffffffff)

    def cmd_get_uptime(self, p):
        now = self.clock()
        self.send('uptime', high=(now >> 32) & 0xffffffff,
                  clock=now & 0xffffffff)

    def cmd_clear_shutdown(self, p):
        if not self.is_shutdown:
            self.shutdown("Shutdown cleared when not shutdown")
            return
        self.is_shutdown = False

    def cmd_reset(self, p):
        # The Hi locks up on a board reset until a power cycle (Hi log,
        # HARDWARE.md). The fake does the same: it goes silent.
        self.locked_up = True
        self.machine.board_shutdown(self.name, "board reset: locked up")

    def add_obj(self, oid, obj, timed=False):
        if self.oids is None or oid >= self.oids or oid in self.objs:
            self.shutdown("Can't assign oid")
            return
        self.objs[oid] = obj
        if timed:
            self.timed.append(obj)

    def obj(self, oid, kind):
        o = self.objs.get(oid)
        if not isinstance(o, kind):
            self.shutdown("Invalid oid type")
            return None
        return o

    # ---- steppers
    def cmd_config_stepper(self, p):
        s = Stepper(self, p['oid'], p['step_pin'], p['dir_pin'],
                    p['invert_step'])
        self.add_obj(p['oid'], s)
        self.steppers.append(s)

    def cmd_queue_step(self, p):
        s = self.obj(p['oid'], Stepper)
        if s:
            s.queue_step(p['interval'], p['count'], p['add'])

    def cmd_set_next_step_dir(self, p):
        s = self.obj(p['oid'], Stepper)
        if s:
            s.next_dir = p['dir']

    def cmd_reset_step_clock(self, p):
        s = self.obj(p['oid'], Stepper)
        if s:
            s.reset_clock(p['clock'])

    def cmd_stepper_get_position(self, p):
        s = self.obj(p['oid'], Stepper)
        if s:
            self.send('stepper_position', oid=s.oid, pos=s.position)

    def cmd_stepper_stop_on_trigger(self, p):
        s = self.obj(p['oid'], Stepper)
        ts = self.obj(p['trsync_oid'], Trsync)
        if s and ts:
            ts.signals.append(s.stop)

    # ---- trsync and endstops
    def cmd_config_trsync(self, p):
        self.add_obj(p['oid'], Trsync(self, p['oid']), timed=True)

    def cmd_trsync_start(self, p):
        ts = self.obj(p['oid'], Trsync)
        if not ts:
            return
        ts.signals = []
        ts.can_trigger = True
        ts.reason = 0
        ts.expire_time = None
        ts.report_ticks = p['report_ticks']
        ts.next_report = (self.ext(p['report_clock']) if p['report_ticks']
                          else None)
        ts.expire_reason = p['expire_reason']

    def cmd_trsync_set_timeout(self, p):
        ts = self.obj(p['oid'], Trsync)
        if ts and ts.can_trigger:
            ts.expire_time = self.ext(p['clock'])

    def cmd_trsync_trigger(self, p):
        ts = self.obj(p['oid'], Trsync)
        if not ts:
            return
        if ts.can_trigger:
            ts.can_trigger = False
            ts.reason = p['reason']
            for func in ts.signals:
                func()
            ts.signals = []
        ts.next_report = ts.expire_time = None
        self.send('trsync_state', oid=ts.oid, can_trigger=0,
                  trigger_reason=ts.reason, clock=0)

    def cmd_config_endstop(self, p):
        e = Endstop(self, p['oid'], p['pin'], p['pull_up'])
        self.add_obj(p['oid'], e, timed=True)
        self.machine.config_input(self.name, p['pin'])

    def cmd_endstop_home(self, p):
        e = self.obj(p['oid'], Endstop)
        if not e:
            return
        if not p['sample_count']:
            e.homing = False
            e.trsync = None
            return
        ts = self.obj(p['trsync_oid'], Trsync)
        if not ts:
            return
        e.start = self.ext(p['clock'])
        e.rest = p['rest_ticks']
        e.pin_value = p['pin_value']
        e.trsync = ts
        e.reason = p['trigger_reason']
        e.homing = True
        e.next_clock = e.start
        self.machine.probe_homing = True

    def cmd_endstop_query_state(self, p):
        e = self.obj(p['oid'], Endstop)
        if e:
            self.send('endstop_state', oid=e.oid, homing=int(e.homing),
                      next_clock=e.next_clock & 0xffffffff,
                      pin_value=self.machine.read_pin(self.name, e.pin))

    # ---- outputs
    def cmd_config_digital_out(self, p):
        d = DigitalOut(self, p['oid'], p['pin'], p['value'],
                       p['default_value'], p['max_duration'])
        self.add_obj(p['oid'], d, timed=True)

    def cmd_set_pwm_cycle(self, p):
        d = self.obj(p['oid'], DigitalOut)
        if not d:
            return
        if d.events:
            self.shutdown("Can not set soft pwm cycle ticks while updates"
                          " pending")
            return
        d.cycle_ticks = p['cycle_ticks']

    def cmd_queue_digital_out(self, p):
        d = self.obj(p['oid'], DigitalOut)
        if d:
            d.queue(self.ext(p['clock']), p['on_ticks'])

    def cmd_update_digital_out(self, p):
        d = self.obj(p['oid'], DigitalOut)
        if not d:
            return
        if d.events:
            self.shutdown("update_digital_out not valid with active queue")
            return
        d.set(1. if p['value'] else 0.)
        d.last_event = self.clock()

    def cmd_set_digital_out(self, p):
        self.machine.set_output(self.name, p['pin'],
                                1. if p['value'] else 0.)

    def cmd_config_pwm_out(self, p):
        d = DigitalOut(self, p['oid'], p['pin'], p['value'],
                       p['default_value'], p['max_duration'], hard_pwm=True,
                       cycle_ticks=p['cycle_ticks'])
        self.add_obj(p['oid'], d, timed=True)

    def cmd_queue_pwm_out(self, p):
        d = self.obj(p['oid'], DigitalOut)
        if d:
            d.queue(self.ext(p['clock']), p['value'])

    def cmd_set_pwm_out(self, p):
        self.machine.set_output(self.name, p['pin'],
                                p['value'] / self.pwm_max)

    # ---- analog inputs
    def cmd_config_analog_in(self, p):
        self.add_obj(p['oid'], AnalogIn(self, p['oid'], p['pin']), timed=True)

    def cmd_query_analog_in(self, p):
        a = self.obj(p['oid'], AnalogIn)
        if a:
            a.query(p)

    # ---- TMC driver uart (tmc2208 on Z and Z1, Hi file)
    def cmd_config_tmcuart(self, p):
        self.add_obj(p['oid'], ('tmcuart', p['rx_pin'], p['tx_pin']))

    def cmd_tmcuart_send(self, p):
        o = self.objs.get(p['oid'])
        if not (isinstance(o, tuple) and o[0] == 'tmcuart'):
            self.shutdown("Invalid oid type")
            return
        reply = self.machine.tmc_transfer(self.name, o[1], bytes(p['write']),
                                          p['read'])
        self.send('tmcuart_response', oid=p['oid'], read=reply)

    # ---- buttons (input pins reported when they change)
    def cmd_config_buttons(self, p):
        self.add_obj(p['oid'], Buttons(self, p['oid'], p['button_count']),
                     timed=True)

    def cmd_buttons_add(self, p):
        b = self.obj(p['oid'], Buttons)
        if b:
            b.pins.append(p['pin'])
            self.machine.config_input(self.name, p['pin'])

    def cmd_buttons_query(self, p):
        b = self.obj(p['oid'], Buttons)
        if b:
            b.query(p)

    def cmd_buttons_ack(self, p):
        b = self.obj(p['oid'], Buttons)
        if b:
            b.ack(p['count'])

    # ---- accelerometers
    def cmd_config_spi(self, p):
        self.add_obj(p['oid'], Spi(p['pin']))

    def cmd_spi_send(self, p):
        spi = self.obj(p['oid'], Spi)
        if spi:
            spi.transfer(bytes(p['data']))

    def cmd_spi_transfer(self, p):
        spi = self.obj(p['oid'], Spi)
        if spi:
            self.send('spi_transfer_response', oid=p['oid'],
                      response=spi.transfer(bytes(p['data'])))

    def cmd_config_lis2dw(self, p):
        spi = self.obj(p['spi_oid'], Spi)
        if spi:
            self.add_obj(p['oid'], Lis2dw(self, p['oid'], spi), timed=True)

    def cmd_query_lis2dw(self, p):
        chip = self.obj(p['oid'], Lis2dw)
        if chip:
            chip.query(p, self.clock())

    def cmd_query_lis2dw_status(self, p):
        chip = self.obj(p['oid'], Lis2dw)
        if chip:
            chip.status(p, self.clock())

    # ---- K2 pin read (stand-in list only; K2 code, unproven on Hi)
    def cmd_query_gpio_status(self, p):
        self.send('gpio_status', oid=p['oid'],
                  status=self.machine.pin_level(self.name, p['gpio_pin']))

    # ---- Creality's Z homing (formats: Hi's real board lists)
    def cmd_config_z_align(self, p):
        self.add_obj(p['oid'], ZAlign(self, p['oid']), timed=True)

    def cmd_z_align_add(self, p):
        z = self.obj(p['oid'], ZAlign)
        if z:
            z.add(p)

    def cmd_query_z_align(self, p):
        z = self.obj(p['oid'], ZAlign)
        if z:
            z.start(p, self.clock())

    # ---- K2 probe commands (stand-in list only; K2 code, unproven on Hi)
    def cmd_prtouch_config(self, p):
        self.add_obj(p['oid'], ('prtouch', p))
        self.send('ack_prtouch', oid=p['oid'], err=0, expar0=0, expar1=0)

    def cmd_prtouch_ack(self, p):
        self.send('ack_prtouch', oid=p['oid'], err=0, expar0=0, expar1=0)

    def cmd_prtouch_pres_start(self, p):
        self.machine.probe_arm(True)
        self.cmd_prtouch_ack(p)

    def cmd_prtouch_pres_stop(self, p):
        self.machine.probe_arm(False)
        self.cmd_prtouch_ack(p)
