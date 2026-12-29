# Pretend X/Y closed-loop motors on their RS-485 line (/dev/ttyS5 on the Hi).
#
# Where the facts come from:
# - Hi file / HARDWARE.md: line /dev/ttyS5 at 230400, X at 0x81, Y at 0x82.
# - Hi log (hi_data/log_excerpts in PR #2: start.txt, home.txt,
#   key789_x_motor_fault.txt), checked byte for byte in the tests:
#   frame f7 <addr> <len> <status> <func> <data> <crc8>, the wake broadcast
#   to 0xff (no reply), 0e 02 address read, 0c 0b status, 0c 05 clear (no
#   reply), 11 01/11 02 stall mode (echoed), 06 02 parameter read (answers
#   the raw value: 2 bytes integer or 4 bytes float), 06 01 write (echoes
#   the value), 06 03 end (answers 01), 05 01 disable (no reply), and the
#   key789 reply f7 81 0b 02 0c 00 01 00 00 00 00 00 00 f4.
# - K2 docs (K2-OpenKlipper 97d9eca docs/MOTOR-CONTROLLER.md), unproven on
#   the Hi: crc8 poly 0x07 over [len .. data] (it matches every Hi log
#   frame), status latch bits (1 stall, 2 error, 4 warning), 08 get value,
#   01 reboot, 11 04 read stall mode.
# The fake was written from the logs and docs, not from any driver code, so
# a mistake in a driver can't end up here too.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import os
import pty
import struct
import termios
import time
import tty

from . import FAKE_HI_DIR
from .traffic import motor_frame_rule

PARAMS_FILE = os.path.join(FAKE_HI_DIR, 'hi_log', 'motor_params.json')

HEAD = 0xf7
BROADCAST = (0xfe, 0xff)
X_ADDR, Y_ADDR = 0x81, 0x82          # Hi file
STATUS_STALL, STATUS_ERROR, STATUS_WARNING = 0x01, 0x02, 0x04  # K2 docs
ERR_TRACKING = 1 << 8                # key789, Hi log decoded with K2 notes
FUNC_REBOOT = 0x01
FUNC_CONTROL = 0x05
FUNC_PARAM = 0x06
FUNC_GET = 0x08
FUNC_PROTECT = 0x0c
FUNC_ADDR = 0x0e
FUNC_VERSION = 0x0f
FUNC_STALL = 0x11
STALL_HOMING, STALL_PRINT = 0x01, 0x02
# Each motor's step and dir lines on the main board (Hi file). At the wake
# a motor takes the address 0x81 + dir + 2 * step from their levels (K2
# docs; it gives X 0x81 and Y 0x82 with the levels in the Hi's
# motor_control.cfg: X dir !PB9 1, step PB10 0, Y dir PB7 1, step PB8 0).
MOTOR_LINES = {'x': ('PB10', 'PB9'), 'y': ('PB8', 'PB7')}
# Factory calibration values (K2 docs): never written
CALIBRATION_PARAMS = (0x09, 0x0a, 0x19)
# Speed loop FAL: on the K2 it knocked the motors off the bus (HARDWARE.md)
FAL_PARAM = 0x5e
NOT_READABLE = 0xaf


def crc8(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xff
            else:
                crc = (crc << 1) & 0xff
    return crc


def frame(addr, status, func, payload=b''):
    body = bytes([len(payload) + 3, status, func]) + bytes(payload)
    return bytes([HEAD, addr]) + body + bytes([crc8(body)])


class Motor:
    def __init__(self, axis, addr):
        self.axis = axis
        self.addr = addr
        self.awake = False
        self.answering = True
        self.stall_mode = STALL_PRINT
        self.error = 0
        self.warning = 0
        self.stall_latched = False
        self.asleep_until = 0.
        # Raw parameter values (function 06) as the Hi's motors answered
        # them at start-up (Hi log). Ids not in the log answer "not
        # readable" (06 af, K2 docs).
        # After a power-on some of them differ: the motors start with those
        # (Hi log, power_on), and stock's 19 writes are the only ones they
        # take here (stock_writes).
        with open(PARAMS_FILE) as f:
            data = json.load(f)
        key = '0x%02x' % (addr,)
        table = dict(data['params'].get(key, {}))
        table.update(data['power_on'].get(key, {}))
        self.params = {int(k, 16): bytes.fromhex(v) for k, v in table.items()}
        self.stock_writes = {int(k, 16): bytes.fromhex(v) for k, v
                             in data['stock_writes'].get(key, {}).items()}
        self.writes = []
        self.enabled = True

    def status(self):
        s = 0
        if self.stall_latched:
            s |= STATUS_STALL
        if self.error:
            s |= STATUS_ERROR
        if self.warning:
            s |= STATUS_WARNING
        return s


class MotorBus:
    def __init__(self, machine, traffic, scenario):
        self.machine = machine
        self.traffic = traffic
        self.scenario = scenario
        self.motors = [Motor('x', X_ADDR), Motor('y', Y_ADDR)]
        master, slave = pty.openpty()
        tty.setraw(slave, termios.TCSANOW)
        os.set_blocking(master, False)
        self.master, self.slave = master, slave
        self.port = os.ttyname(slave)
        self.inbuf = bytearray()
        # The CFS box on the same line (fakehi/cfs.py), when there is one
        self.box = None

    def fileno(self):
        return self.master

    def motor(self, axis):
        for m in self.motors:
            if m.axis == axis:
                return m
        return None

    def wake(self):
        """Wake broadcast: each motor takes its address from its lines."""
        for m in self.motors:
            step, dirp = MOTOR_LINES[m.axis]
            m.addr = (0x81 + self.machine.pin_level('mcu', dirp)
                      + 2 * self.machine.pin_level('mcu', step))
            m.awake = True
        addrs = [m.addr for m in self.motors]
        if len(set(addrs)) < len(addrs):
            self.traffic.note("fake: both motors took address 0x%02x at the"
                              " wake (step/dir pins not held), their replies"
                              " collide" % (addrs[0],))
        elif addrs != [X_ADDR, Y_ADDR]:
            self.traffic.note("fake: motors took addresses %s at the wake"
                              % (", ".join("0x%02x" % a for a in addrs),))

    # ---- what the machine asks
    def stall_armed(self, axis):
        m = self.motor(axis)
        return bool(m and m.awake and m.stall_mode == STALL_HOMING
                    and not m.error)

    def fault(self, axis):
        """x_fault: latch the key789 tracking error (Hi log) on a motor."""
        m = self.motor(axis)
        if m and not m.error:
            m.error |= ERR_TRACKING
            self.traffic.note("fake: %s motor fault latched (error bit 8,"
                              " like key789)" % (axis,))

    def has_fault(self, axis):
        m = self.motor(axis)
        return bool(m and m.error)

    def follows_steps(self, axis):
        """A faulted or disabled (05 01) motor stops following its steps."""
        m = self.motor(axis)
        return m is None or (m.enabled and not m.error)

    def set_stall_latched(self, axis):
        m = self.motor(axis)
        if m:
            m.stall_latched = True

    # ---- wire
    def read_input(self):
        try:
            data = os.read(self.master, 4096)
        except (BlockingIOError, OSError):
            return
        self.inbuf += data
        while True:
            i = self.inbuf.find(bytes([HEAD]))
            if i < 0:
                self.inbuf = bytearray()
                return
            del self.inbuf[:i]
            if len(self.inbuf) < 3:
                return
            total = self.inbuf[2] + 3
            if self.inbuf[2] < 3:
                del self.inbuf[:1]
                continue
            if len(self.inbuf) < total:
                return
            raw = bytes(self.inbuf[:total])
            if crc8(raw[2:-1]) != raw[-1]:
                self.traffic.record('motor_bus', 'in', raw.hex(' '),
                                    bad_crc=True)
                del self.inbuf[:1]
                continue
            del self.inbuf[:total]
            self.handle(raw)

    def send(self, data):
        self.traffic.record('motor_bus', 'out', data.hex(' '))
        try:
            os.write(self.master, data)
        except (BlockingIOError, OSError):
            pass

    def poll(self, t):
        if self.box is not None:
            self.box.poll(t)

    def handle(self, raw):
        addr = raw[1]
        payload = raw[3:-1]  # status, func, data...
        func = payload[1] if len(payload) > 1 else -1
        # The box's frames (fakehi/cfs.py): its address 01, the box
        # broadcast fe, and 0b to everyone. Motors ignore those (stock
        # sends them on this same line)
        if len(raw) >= 6 and (addr in (0x01, 0xfe, 0xeb)
                              or (addr == 0xff and func == 0x0b)):
            if self.box is not None:
                self.box.handle(raw)
            else:
                self.traffic.record('box', 'in', raw.hex(' '), func=func)
            return
        if self.box is not None and self.box.busy():
            self.traffic.broken("motor 0x%02x asked while the box held the"
                                " line: %s" % (addr, raw.hex(' ')))
        self.traffic.record('motor_bus', 'in', raw.hex(' '), addr=addr,
                            func=func)
        rule = motor_frame_rule(func)
        if rule:
            self.traffic.broken("%s sent to motor 0x%02x" % (rule, addr))
            return
        if len(payload) < 2:
            self.traffic.broken("motor frame too short: %s" % (raw.hex(' '),))
            return
        data = payload[2:]
        sc = self.scenario
        if addr in BROADCAST:
            if func == FUNC_ADDR and data[:1] == b'\x01':
                if sc.name == 'motor_no_wake':
                    self.traffic.note("fake: motors ignored the wake"
                                      " (motor_no_wake)")
                    return
                self.wake()
                return
            self.traffic.broken("motor broadcast the fake doesn't understand:"
                                " %s" % (raw.hex(' '),))
            return
        here = [m for m in self.motors if m.addr == addr and m.awake]
        if len(here) != 1:
            return  # nobody there, or two motors talking over each other
        m = here[0]
        now = time.monotonic()
        if not m.awake or not m.answering or now < m.asleep_until:
            return
        if sc.name == 'motor_no_answer' and not (
                func == FUNC_ADDR and data[:1] == b'\x02'):
            # The motor answers its address check after the wake, then goes
            # silent at the first other command (X and Y home on switches,
            # so stall homing can't be the trigger)
            m.answering = False
            self.traffic.note("fake: motor 0x%02x stopped answering"
                              " (motor_no_answer)" % (addr,))
            return
        self.answer(m, func, data, raw)

    def answer(self, m, func, data, raw):
        def reply(payload=b''):
            self.send(frame(m.addr, m.status(), func, payload))
        sub = data[0] if data else None
        if func == FUNC_ADDR and sub == 0x02:
            reply(bytes([m.addr]))
        elif func == FUNC_PROTECT and sub == 0x0b:
            reply(struct.pack('<II', m.error, m.warning))
        elif func == FUNC_PROTECT and sub == 0x05:
            m.error = m.warning = 0  # clear, no reply (K2 docs)
            m.stall_latched = False
        elif func == FUNC_STALL and sub in (STALL_HOMING, STALL_PRINT):
            m.stall_mode = sub
            m.stall_latched = False
            reply(bytes([sub]))
        elif func == FUNC_STALL and sub == 0x04:
            reply(bytes([m.stall_mode]))
        elif func == FUNC_PARAM and sub == 0x02 and len(data) >= 2:
            pid = data[1]
            if pid in m.params:
                reply(m.params[pid])
            else:
                reply(bytes([NOT_READABLE]))
        elif func == FUNC_PARAM and sub == 0x01 and len(data) >= 2:
            pid = data[1]
            if pid in CALIBRATION_PARAMS:
                self.traffic.broken("motor 0x%02x calibration value 0x%02x"
                                    " written" % (m.addr, pid))
            elif pid == FAL_PARAM:
                self.traffic.broken("motor 0x%02x parameter 0x5e (speed loop"
                                    " FAL) written" % (m.addr,))
            elif m.stock_writes.get(pid) != bytes(data[2:]):
                self.traffic.broken("motor 0x%02x setting 0x%02x written with"
                                    " %s, not stock's value"
                                    % (m.addr, pid, bytes(data[2:]).hex()))
            m.writes.append((pid, bytes(data[2:])))
            m.params[pid] = bytes(data[2:])
            reply(bytes(data[2:]))  # RAM write, echoed (Hi log)
        elif func == FUNC_PARAM and sub == 0x03:
            reply(b'\x01')
        elif func == FUNC_GET and sub is not None:
            # 05 position, 06 speed, 07 id, 08 iq, 11 temperature (K2 docs).
            # Made-up quiet values: no Hi log yet.
            value = 35.0 if sub == 0x11 else 0.0
            reply(struct.pack('<f', value))
        elif func == FUNC_CONTROL and sub == 0x01:
            # Stock sends 05 01 to both motors after a fault ("motor_control
            # disable", no reply; Hi log)
            m.enabled = False
        elif func == FUNC_REBOOT:
            # Reboot: forgets faults, deaf for 1 s (K2 code REBOOT_WAIT)
            m.error = m.warning = 0
            m.stall_latched = False
            m.stall_mode = STALL_PRINT
            m.enabled = True
            m.asleep_until = time.monotonic() + 1.
        else:
            self.traffic.broken("motor command the fake doesn't understand:"
                                " %s" % (raw.hex(' '),))
