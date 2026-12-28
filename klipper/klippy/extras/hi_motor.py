# X/Y closed-loop motors of the Creality Hi
#
# Klipper moves these motors with normal step/dir pulses. This module uses
# their RS-485 line for the rest: waking them, stall mode, faults. X and Y
# home with switches, not with this module.
#
# Adapted from K2-OpenKlipper's k2_motor_bus.py and hark_safety.py (97d9eca)
#   https://github.com/grant0013/K2-OpenKlipper
#   Copyright (C) 2026  Hark Tech
# which has portions adapted from Jacob10383's K2 Plus custom firmware
#   https://github.com/Jacob10383/k2-plus-custom-firmware
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import termios

import mcu
import serial

from . import hi_motor_proto as proto

# What to send in when a motor refuses its settings
REPORT = ("If it happens again, please report this message and"
          " klippy_hi.log in an issue.")
ADDRS = {'x': 0x81, 'y': 0x82}          # Hi config
STALL_PINS = {'x': 'PA8', 'y': 'PA6'}   # Hi config
# termios.error is not an OSError
LINE_ERRORS = (OSError, ValueError, termios.error)

# Timings below: K2 code. Not yet checked on a Hi.
REPLY_TIMEOUT = 0.2
PIN_SETTLE_TIME = 0.7
WAKE_TIME = 2.2
WAKE_ATTEMPTS = 3
STALL_RELEASE_TIME = 0.3
# A lost reply is not a fault (K2 code), so only tell the user. But a motor
# that raises its stall pin and then doesn't answer is treated as a fault
# while printing, since nothing else would catch it.
MISSED_REPLIES_WARN = 3
# X's switch is on the nozzle board and its motor on the main board, so
# Klipper stops homing when one of them is late. Its limit of 25 ms is too
# short for the Hi's computer: 1 of 4 homings failed on a real Hi.
# In this time X moves 3 mm at its homing speed.
HOMING_LINK_TIMEOUT = 0.1
# A print that isn't paused this long after a fault is stopped instead
FAULT_PAUSE_TIME = 10.


class HiMotor:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.port = config.get('serial', '/dev/ttyS5')      # Hi config
        self.baud = config.getint('baud', 230400)           # Hi config
        self.poll_interval = config.getfloat('poll_interval', 1., above=0.)
        # Klipper's file check mode: there are no motors to talk to
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.serial = None
        self.bus_lock = self.reactor.mutex()
        self.awake = False
        # Motors that are, or may be, in homing mode
        self.armed = set()
        self.missed = {'x': 0, 'y': 0}
        self.pin_active = {'x': False, 'y': False}
        self.reported = set()
        # Set by the macros while a print is laying down plastic
        self.fault_pause = False
        # Axes that lost their place in a fault. Homing them clears it.
        self.lost = set()
        self.fault_test = None
        self._refused = None
        self.status = {a: {'ok': False, 'stall': False,
                           'errors': [], 'warnings': []} for a in ADDRS}
        self._setup_wake_pins(config)
        self._setup_stall_pins(config)
        mcu.TRSYNC_TIMEOUT = max(mcu.TRSYNC_TIMEOUT, HOMING_LINK_TIMEOUT)
        self.printer.load_object(config, 'idle_timeout')
        self.printer.load_object(config, 'stepper_enable')
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.printer.register_event_handler('klippy:disconnect', self._close)
        self.printer.register_event_handler('stepper_enable:motor_off',
                                            self._motor_off)
        self.printer.register_event_handler('homing:home_rails_end',
                                            self._homed)
        for name in ('WAKE', 'STALL', 'STATUS', 'CLEAR', 'FAULT_PAUSE',
                     'FAULT_TEST', 'SETTINGS'):
            func = getattr(self, 'cmd_HI_MOTOR_' + name)
            self.gcode.register_command('HI_MOTOR_' + name, func,
                                        desc=func.__doc__)

    # Wake pins. Each motor takes its address from its own step and dir pins
    # at wake: 0x81 + dir + 2 * step (K2 code; gives the same levels as
    # motor_control.cfg on the Hi). So those pins are held at the right level
    # during the wake.
    def _setup_wake_pins(self, config):
        ppins = self.printer.lookup_object('pins')
        self.wake_pins = []
        for axis, addr in sorted(ADDRS.items()):
            stepper = config.getsection('stepper_' + axis)
            levels = (('dir_pin', (addr - 0x81) & 1),
                      ('step_pin', (addr - 0x81) >> 1))
            for option, level in levels:
                pin = ppins.parse_pin(stepper.get(option), can_invert=True)
                self.wake_pins.append((pin['chip'], pin['pin'], level))
        self.mcu = self.wake_pins[0][0]
        if any(chip is not self.mcu for chip, pin, level in self.wake_pins):
            raise config.error("hi_motor: X and Y must be on the same mcu")
        self.pin_oids = []
        for chip, pin, level in self.wake_pins:
            oid = self.mcu.create_oid()
            # 0 is also the level Klipper gives a stepper's pins at start
            self.mcu.add_config_cmd(
                "config_digital_out oid=%d pin=%s value=0 default_value=0"
                " max_duration=0" % (oid, pin))
            self.pin_oids.append(oid)
        self.mcu.register_config_callback(self._build_config)

    # A motor signals trouble on its stall pin, so look at once instead of
    # waiting for the next poll. Stock does its check from a pin event too
    # (Hi log). Any change counts, so polarity doesn't matter.
    def _setup_stall_pins(self, config):
        buttons = self.printer.load_object(config, 'buttons')
        for axis in sorted(ADDRS):
            pin = config.get(axis + '_stall_pin', STALL_PINS[axis])
            buttons.register_buttons(
                [pin], lambda e, state, a=axis: self._stall_pin_changed(a,
                                                                       state))

    def _stall_pin_changed(self, axis, state=1):
        self.pin_active[axis] = bool(state)
        if self.awake and not self.armed:
            self.reactor.register_callback(lambda e: self._watch_motor(axis))

    def _build_config(self):
        if self.file_check:
            return
        self.set_pin = self.mcu.lookup_command(
            "update_digital_out oid=%c value=%c")
        # Creality's own board command (K2 code), not in normal Klipper
        self.query_pin = self.mcu.lookup_query_command(
            "query_gpio_status oid=%c gpio_pin=%c",
            "gpio_status oid=%c status=%c", oid=self.pin_oids[0])

    def _read_pins(self):
        return [self.query_pin.send([self.pin_oids[0], pin])['status']
                for chip, pin, level in self.wake_pins]

    def _write_pins(self, levels):
        for oid, level in zip(self.pin_oids, levels):
            self.set_pin.send([oid, level])

    # RS-485 line
    def _close(self):
        if self.serial is not None:
            self.serial.close()
            self.serial = None

    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)

    def _write(self, addr, request):
        frame = proto.build_request(addr, request)
        try:
            if self.serial is None:
                self.serial = serial.Serial(self.port, self.baud, timeout=0,
                                            exclusive=True)
            self.serial.reset_input_buffer()
            self.serial.write(frame)
        except LINE_ERRORS as e:
            raise self.printer.command_error(
                "Motor line %s failed: %s" % (self.port, e))

    def _send(self, addr, request):
        """Send a request that has no reply."""
        with self.bus_lock:
            self._write(addr, request)
            # Let it finish before the next one
            self._pause(.050)

    def _query(self, axis, request):
        """Send a request and return its (status, payload)."""
        addr = ADDRS[axis]
        with self.bus_lock:
            for attempt in range(2):
                self._write(addr, request)
                deadline = self.reactor.monotonic() + REPLY_TIMEOUT
                buf = b''
                while self.reactor.monotonic() < deadline:
                    self._pause(.005)
                    try:
                        buf += self.serial.read(256)
                    except LINE_ERRORS as e:
                        raise self.printer.command_error(
                            "Motor line %s failed: %s" % (self.port, e))
                    reply, buf = proto.find_reply(buf, addr, request[0])
                    if reply is not None:
                        return reply
        raise self.printer.command_error(
            "Motor %s does not answer" % (axis.upper(),))

    def _set_stall_mode(self, axis, mode):
        if mode == proto.STALL_HOMING:
            # Before sending: the motor may arm and only the reply get lost
            self.armed.add(axis)
        status, payload = self._query(axis, mode)
        if payload[:1] != bytes(mode[1:]):
            raise self.printer.command_error(
                "Motor %s refused stall mode %d" % (axis.upper(), mode[1]))
        if mode == proto.STALL_PRINTING:
            self.armed.discard(axis)

    # Interface, see INTERFACES.md
    def wake(self):
        """Wake both motors. Turns the steppers off, so home afterwards."""
        for axis in sorted(self.armed):
            self._disarm_quietly(axis)
        self.awake = False
        # Nothing may step while the step and dir pins are held. motor_off()
        # queues the disable behind any moves, so wait after it, not before
        self.printer.lookup_object('stepper_enable').motor_off()
        self.printer.lookup_object('toolhead').wait_moves()
        if self.file_check:
            self.awake = True
            return
        for attempt in range(1, WAKE_ATTEMPTS + 1):
            self._refused = None
            try:
                self._wake_once()
                break
            except self.printer.command_error as e:
                logging.warning("hi_motor: wake %d of %d failed: %s",
                                attempt, WAKE_ATTEMPTS, e)
                # A motor that refuses a setting won't take it the next time
                if attempt == WAKE_ATTEMPTS or self._refused:
                    raise
        self.awake = True

    def _wake_once(self):
        # Klipper flips the dir pin from whatever level it had, so the old
        # levels must come back or later moves would go the wrong way
        before = self._read_pins()
        try:
            self._write_pins([level for chip, pin, level in self.wake_pins])
            self._pause(PIN_SETTLE_TIME)
            self._send(proto.BROADCAST, proto.WAKE)
            self._pause(WAKE_TIME)
            for axis, addr in sorted(ADDRS.items()):
                status, payload = self._query(axis, proto.READ_ADDR)
                if payload != bytes((addr,)):
                    raise self.printer.command_error(
                        "Motor %s has the wrong address" % (axis.upper(),))
        finally:
            self._write_pins(before)
        for axis in sorted(ADDRS):
            self._apply_settings(axis)
        for axis in sorted(ADDRS):
            self._set_stall_mode(axis, proto.STALL_PRINTING)
            self._clear_and_check(axis)

    # After a power-on the motors start on other settings than stock prints
    # with (HARDWARE.md). Stock corrects them at its first start, so do the
    # same: only what differs, into working memory, never anything else.
    def _read_setting(self, axis, pid):
        status, payload = self._query(axis, proto.setting_read(pid))
        return payload

    def _apply_settings(self, axis):
        addr = ADDRS[axis]
        written = 0
        for pid, wanted in proto.SETTINGS[addr]:
            have = self._read_setting(axis, pid)
            if proto.setting_matches(have, wanted):
                continue
            status, echo = self._query(axis, proto.setting_write(addr, pid))
            if echo != wanted:
                self._refused = axis
                raise self.printer.command_error(
                    "Motor %s refused setting 0x%02x (sent %s, it answered"
                    " %s). Turn the printer off and on again. %s"
                    % (axis.upper(), pid, wanted.hex(), echo.hex(), REPORT))
            written += 1
        if not written:
            return
        status, payload = self._query(axis, proto.SETTING_END)
        if payload != b'\x01':
            self._refused = axis
            raise self.printer.command_error(
                "Motor %s did not take its new settings (answered %s). Turn"
                " the printer off and on again. %s" % (axis.upper(),
                                                       payload.hex(), REPORT))
        logging.info("hi_motor: motor %s: %d settings written", axis,
                     written)

    def settings(self, axis):
        """[(id, wanted, actual)] for HI_MOTOR_SETTINGS. Reads only."""
        self._check_awake()
        out = []
        for pid, wanted in proto.SETTINGS[ADDRS[axis]]:
            if self.file_check:
                have = wanted
            else:
                have = self._read_setting(axis, pid)
            out.append((pid, wanted, have))
        return out

    def arm_stall(self, axis):
        """Stall mode 1, which stock sets on both motors while homing."""
        self._check_awake()
        self.printer.lookup_object('toolhead').wait_moves()
        if self.file_check:
            return
        # Never start homing with an old stall or fault
        status = self.read_status(axis)
        if status['stall'] or status['errors']:
            self._set_stall_mode(axis, proto.STALL_PRINTING)
            self._pause(STALL_RELEASE_TIME)
            self._clear_and_check(axis)
        # No status checks while armed: they broke stall homing on the K2
        try:
            self._set_stall_mode(axis, proto.STALL_HOMING)
        except self.printer.command_error:
            self._disarm_quietly(axis)
            raise

    def disarm_stall(self, axis):
        """Back to normal print protection."""
        self._check_awake()
        self.printer.lookup_object('toolhead').wait_moves()
        if self.file_check:
            return
        self._set_stall_mode(axis, proto.STALL_PRINTING)
        self._pause(STALL_RELEASE_TIME)
        self._clear_and_check(axis)

    def read_status(self, axis):
        if self.file_check:
            return {'ok': True, 'stall': False, 'errors': [], 'warnings': []}
        status, payload = self._query(axis, proto.READ_STATUS)
        if len(payload) != 8:
            raise self.printer.command_error(
                "Motor %s sent a bad status" % (axis.upper(),))
        self.status[axis] = proto.decode_status(status, payload)
        if not self.status[axis]['errors']:
            self.reported.discard(axis)
        return self.status[axis]

    def clear_fault(self, axis):
        if self.file_check:
            return
        # No reply. Creality sends it twice (K2 code)
        self._send(ADDRS[axis], proto.CLEAR_FAULTS)
        self._send(ADDRS[axis], proto.CLEAR_FAULTS)
        self.read_status(axis)

    def get_status(self, eventtime):
        return {'awake': self.awake, 'fault_pause': self.fault_pause,
                'lost': sorted(self.lost),
                'x': self.status['x'], 'y': self.status['y']}

    def _check_awake(self):
        if not self.awake:
            raise self.printer.command_error(
                "X/Y motors are not awake. Run HI_MOTOR_WAKE first")

    def _clear_and_check(self, axis):
        self.clear_fault(axis)
        status = self.status[axis]
        if status['stall'] or status['errors']:
            raise self.printer.command_error(
                "Motor %s fault will not clear: %s. Check the axis moves"
                " freely, then turn the printer off and on again"
                % (axis.upper(), ", ".join(status['errors']) or "stall"))

    def _disarm_quietly(self, axis):
        try:
            self.disarm_stall(axis)
        except self.printer.command_error as e:
            if axis in self.armed:
                # Not usable until it is woken again
                self.awake = False
            logging.warning("hi_motor: could not disarm %s: %s", axis, e)

    # Klipper turns the steppers off when homing fails. Don't leave a motor
    # in homing mode then: it has no print protection.
    def _motor_off(self, *args):
        if self.armed:
            self.reactor.register_callback(self._disarm_all)

    def _disarm_all(self, eventtime):
        for axis in sorted(self.armed):
            self._disarm_quietly(axis)

    # Fault watch
    def _ready(self):
        if not self.file_check:
            self.reactor.register_timer(self._poll, self.reactor.NOW)

    def _poll(self, eventtime):
        for axis in sorted(ADDRS):
            self._watch_motor(axis)
        return self.reactor.monotonic() + self.poll_interval

    def _watch_motor(self, axis):
        # A busy line may be an arm request: never queue up behind it
        if (not self.awake or self.armed or self.printer.is_shutdown()
                or self.bus_lock.test()):
            return
        try:
            status = self.read_status(axis)
        except self.printer.command_error as e:
            self.missed[axis] += 1
            if self.pin_active[axis] and self._printing():
                text = ("Motor %s raised its stall pin and does not answer"
                        % (axis.upper(),))
                logging.error("hi_motor: %s", text)
                self.printer.send_event('hi_motor:fault', axis, [text])
                self.printer.invoke_shutdown(text)
                return
            if self.missed[axis] == MISSED_REPLIES_WARN:
                logging.warning("hi_motor: %s", e)
                self.gcode.respond_raw("!! %s" % (e,))
            return
        self.missed[axis] = 0
        if axis == self.fault_test:
            self.fault_test = None
            status = dict(status, errors=['only a test'])
        if not status['errors'] or axis in self.reported or self.armed:
            return
        self.reported.add(axis)
        text = "Motor %s fault: %s" % (axis.upper(),
                                       ", ".join(status['errors']))
        logging.error("hi_motor: %s", text)
        if self._printing():
            self.printer.send_event('hi_motor:fault', axis, status['errors'])
            if self._can_pause():
                self.lost.add(axis)
                self._pause_print(text)
            else:
                self.printer.invoke_shutdown(text)
            return
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if pause_resume is not None and pause_resume.is_paused:
            # Turning the motors off would lose Z, and the print with it
            self.lost.add(axis)
            self.gcode.respond_raw("!! %s. Resume homes X and Y first"
                                   % (text,))
            return
        # Not in use: only make sure it is homed again before it moves
        self.gcode.respond_raw("!! %s. Home again before moving" % (text,))
        with self.gcode.get_mutex():
            self.printer.lookup_object('stepper_enable').motor_off()

    # Pausing is only for the part of a print where the head just follows the
    # file. During homing, probing or a pause a fault still stops the printer,
    # and so does a second fault before X and Y are homed again.
    def _can_pause(self):
        if not self.fault_pause or self.lost:
            return False
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        return sdcard is not None and sdcard.is_active()

    def _pause_print(self, text):
        sdcard = self.printer.lookup_object('virtual_sdcard')
        pause_resume = self.printer.lookup_object('pause_resume')

        def too_late(eventtime):
            self.printer.invoke_shutdown(text + " (could not pause in time)")
            return self.reactor.NEVER
        timer = self.reactor.register_timer(
            too_late, self.reactor.monotonic() + FAULT_PAUSE_TIME)

        def pause(eventtime):
            self.gcode.respond_raw("!! %s. Pausing the print" % (text,))
            try:
                # Stops reading the file first, then waits for its last line
                pause_resume.send_pause_command()
                self.gcode.run_script("_HI_FAULT_PAUSE")
                if sdcard.is_active():
                    raise self.printer.command_error("the print goes on")
            except self.printer.command_error as e:
                self.printer.invoke_shutdown("%s (could not pause: %s)"
                                             % (text, e))
            self.reactor.unregister_timer(timer)
        self.reactor.register_callback(pause)

    def _homed(self, homing_state, rails):
        self.lost.difference_update([r.get_name(short=True) for r in rails])

    def _printing(self):
        idle = self.printer.lookup_object('idle_timeout')
        return idle.get_status(self.reactor.monotonic())['state'] == 'Printing'

    # Commands
    def _get_axis(self, gcmd):
        axis = gcmd.get('AXIS').lower()
        if axis not in ADDRS:
            raise gcmd.error("AXIS must be X or Y")
        return axis

    def cmd_HI_MOTOR_WAKE(self, gcmd):
        "Wake the X/Y motors"
        self.wake()
        gcmd.respond_info("X/Y motors are awake")

    def cmd_HI_MOTOR_STALL(self, gcmd):
        "Set stall mode for homing (1) or printing (0): AXIS=X|Y ENABLE=0|1"
        axis = self._get_axis(gcmd)
        if gcmd.get_int('ENABLE', minval=0, maxval=1):
            self.arm_stall(axis)
        else:
            self.disarm_stall(axis)

    def cmd_HI_MOTOR_STATUS(self, gcmd):
        "Read a motor's faults: AXIS=X|Y"
        axis = self._get_axis(gcmd)
        status = self.read_status(axis)
        found = status['errors'] + ["warning: " + w
                                    for w in status['warnings']]
        if status['stall']:
            found.append("stall")
        gcmd.respond_info("Motor %s: %s" % (axis.upper(),
                                            ", ".join(found) or "ok"))

    def cmd_HI_MOTOR_FAULT_PAUSE(self, gcmd):
        "On a motor fault in a print: pause (1) or stop the printer (0)"
        self.fault_pause = bool(gcmd.get_int('ENABLE', minval=0, maxval=1))

    def cmd_HI_MOTOR_FAULT_TEST(self, gcmd):
        "Act once as if a motor faulted, to test the pause: AXIS=X|Y"
        self.fault_test = self._get_axis(gcmd)

    def cmd_HI_MOTOR_SETTINGS(self, gcmd):
        "Show the X/Y motor settings: wanted (stock's) and actual. Reads only"
        lines = []
        for axis in sorted(ADDRS):
            for pid, wanted, have in self.settings(axis):
                try:
                    actual = "%.6g" % (proto.setting_value(have),)
                except ValueError:
                    actual = "unreadable (%s)" % (have.hex(),)
                lines.append("%s 0x%02x: wanted %.6g, actual %s%s" % (
                    axis.upper(), pid, proto.setting_value(wanted), actual,
                    "" if proto.setting_matches(have, wanted)
                    else "  DIFFERENT"))
        gcmd.respond_info("\n".join(lines))

    def cmd_HI_MOTOR_CLEAR(self, gcmd):
        "Clear a motor's faults: AXIS=X|Y"
        self.clear_fault(self._get_axis(gcmd))


def load_config(config):
    return HiMotor(config)
