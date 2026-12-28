# Small tests for the X/Y motor module. The motor here only gives scripted
# answers; the full pretend motor belongs to fake_hi/.
# Run from the repo root: python3 -m unittest discover tests
import ast
import contextlib
import pathlib
import re
import sys
import termios
import unittest
from unittest import mock

KLIPPY = pathlib.Path(__file__).parents[1] / "klipper" / "klippy"
sys.path.insert(0, str(KLIPPY))

import mcu  # noqa: E402
from extras import hi_motor  # noqa: E402
from extras import hi_motor_proto as proto  # noqa: E402

POWER_ON_LOG = (pathlib.Path(__file__).parents[1] / "hi_data" / "log_excerpts"
                / "motors_after_power_on.txt")


def power_on_log():
    """[(sent, answer)] from stock's first start after a power-on (Hi log).
    sent is without its f7 head and crc, as the log shows it."""
    pairs = []
    for line in POWER_ON_LOG.read_text().splitlines():
        m = re.search(r"data_send:(b'.*') recv_result:(b'.*')$", line)
        if m:
            pairs.append((ast.literal_eval(m.group(1)),
                          ast.literal_eval(m.group(2))))
    return pairs


# Both captured from a Hi's klippy.log
HEALTHY = bytes.fromhex("f7 81 0b 00 0c 00 00 00 00 00 00 00 00 fb")
KEY789 = bytes.fromhex("f7 81 0b 02 0c 00 01 00 00 00 00 00 00 f4")


def reply(addr, status, func, payload):
    body = bytes([len(payload) + 3, status, func]) + bytes(payload)
    return bytes([0xf7, addr]) + body + bytes([proto.crc8(body)])



class ProtoTest(unittest.TestCase):
    def test_request_bytes(self):
        self.assertEqual(proto.build_request(0x81, proto.READ_STATUS)[:-1],
                         bytes.fromhex("f7 81 04 00 0c 0b"))

    def test_only_listed_requests_can_be_sent(self):
        for func in range(256):
            for arg in range(256):
                if (func, arg) not in proto.ALLOWED:
                    with self.assertRaises(ValueError):
                        proto.build_request(0x81, (func, arg))

    def test_function_07_is_never_allowed(self):
        self.assertNotIn(0x07, [request[0] for request in proto.ALLOWED])

    def test_healthy(self):
        (status, payload), rest = proto.find_reply(HEALTHY, 0x81, 0x0c)
        self.assertEqual(proto.decode_status(status, payload),
                         {'ok': True, 'stall': False,
                          'errors': [], 'warnings': []})

    def test_key789(self):
        (status, payload), rest = proto.find_reply(KEY789, 0x81, 0x0c)
        decoded = proto.decode_status(status, payload)
        self.assertFalse(decoded['ok'])
        self.assertEqual(decoded['errors'], ["position tracking error"])

    def test_skips_noise_and_wrong_replies(self):
        bad_crc = HEALTHY[:-1] + bytes([HEALTHY[-1] ^ 1])
        other = reply(0x82, 0, 0x0c, bytes(8))
        for junk in (b"\x00\xf7", b"\xf7\x81\x0b", bad_crc, other):
            found, rest = proto.find_reply(junk + KEY789, 0x81, 0x0c)
            self.assertIsNotNone(found, junk)
            self.assertEqual(found[0], 0x02)

    def test_waits_for_a_whole_reply(self):
        for cut in range(len(HEALTHY)):
            found, rest = proto.find_reply(HEALTHY[:cut], 0x81, 0x0c)
            self.assertIsNone(found)
            found, rest = proto.find_reply(rest + HEALTHY[cut:], 0x81, 0x0c)
            self.assertIsNotNone(found, cut)


class SettingsProtoTest(unittest.TestCase):
    def test_table_is_the_19_writes_from_the_log(self):
        writes = [(sent[0], sent[5], sent[6:]) for sent, answer
                  in power_on_log() if sent[3:5] == b'\x06\x01']
        self.assertEqual(len(writes), 19)
        self.assertEqual(writes, [(addr, pid, value)
                                  for addr in (0x81, 0x82)
                                  for pid, value in proto.SETTINGS[addr]])

    def test_only_table_writes_can_be_built(self):
        for addr in (0x81, 0x82):
            table = dict(proto.SETTINGS[addr])
            for pid in range(256):
                for value in (b'\x00\x00', b'\x00\x00\xc8\x42'):
                    request = proto.SETTING_WRITE + (pid,) + tuple(value)
                    if table.get(pid) != value:
                        with self.assertRaises(ValueError):
                            proto.build_request(addr, request)
                if pid not in table:
                    with self.assertRaises(ValueError):
                        proto.build_request(addr, proto.setting_read(pid))
        for pid in (0x09, 0x0a, 0x19, 0x5e):
            self.assertNotIn(pid, dict(proto.SETTINGS[0x81]))
            self.assertNotIn(pid, dict(proto.SETTINGS[0x82]))
        with self.assertRaises(ValueError):
            proto.build_request(0x83, proto.setting_read(0x46))

    def test_floats_match_with_slack(self):
        wanted = dict(proto.SETTINGS[0x82])[0x56]
        import struct
        self.assertTrue(proto.setting_matches(struct.pack('<f', 0.064999),
                                              wanted))
        self.assertFalse(proto.setting_matches(struct.pack('<f', 0.035),
                                               wanted))
        self.assertFalse(proto.setting_matches(b'\xaf', wanted))
        self.assertTrue(proto.setting_matches(b'\x01\x00', b'\x01\x00'))
        self.assertFalse(proto.setting_matches(b'\xff\x00', b'\x01\x00'))


class CommandError(Exception):
    pass


class Lock:
    held = False

    def test(self):
        return self.held

    def __enter__(self):
        self.held = True

    def __exit__(self, *args):
        self.held = False


class ScriptedLine:
    """Answers each request with what the test put in answers."""
    def __init__(self):
        self.sent = []
        self.answers = {}
        self.waiting = b''

    def reset_input_buffer(self):
        self.waiting = b''

    def write(self, frame):
        request = (frame[1], frame[4], frame[5])
        self.sent.append(request)
        self.waiting = self.answers.get(request, b'')

    def read(self, count):
        data, self.waiting = self.waiting, b''
        return data


class SettingsLine(ScriptedLine):
    """Also answers settings (06) like the Hi's motors after a power-on."""
    def __init__(self, power_on=True):
        ScriptedLine.__init__(self)
        self.frames = []
        # Stock's values, or the ones the motors start with at power-on
        self.params = {a: dict(proto.SETTINGS[a]) for a in (0x81, 0x82)}
        for sent, answer in power_on_log():
            if power_on and sent[3:5] == b'\x06\x02':
                self.params[sent[0]][sent[5]] = answer[5:-1]
        self.refuse = None

    def write(self, frame):
        self.frames.append(frame)
        addr = frame[1]
        if frame[4] != 0x06:
            return ScriptedLine.write(self, frame)
        self.sent.append((addr, frame[4], frame[5]))
        sub, data = frame[5], frame[6:-1]
        if sub == 0x02:
            payload = self.params[addr][data[0]]
        elif sub == 0x01:
            pid, value = data[0], data[1:]
            if (addr, pid) == self.refuse:
                value = bytes(len(value))
            self.params[addr][pid] = value
            payload = value
        else:
            payload = b'\x01'
        self.waiting = reply(addr, 0, 0x06, payload)


def healthy_answers():
    answers = {}
    for addr in (0x81, 0x82):
        answers[addr, 0x0e, 0x02] = reply(addr, 0, 0x0e, [addr])
        answers[addr, 0x0c, 0x0b] = reply(addr, 0, 0x0c, bytes(8))
        for mode in (1, 2):
            answers[addr, 0x11, mode] = reply(addr, 0, 0x11, [mode])
    return answers


class MotorTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.line = SettingsLine(power_on=False)
        self.line.answers = healthy_answers()
        self.objects = {name: mock.MagicMock() for name in (
            'gcode', 'pins', 'stepper_enable', 'toolhead', 'idle_timeout',
            'buttons', 'pause_resume', 'virtual_sdcard')}
        self.objects['pause_resume'].is_paused = False
        self.objects['virtual_sdcard'].is_active.return_value = False
        self.set_state('Idle')
        self.objects['gcode'].get_mutex.return_value = \
            contextlib.nullcontext()
        chip = mock.MagicMock()
        chip.create_oid.side_effect = range(10)
        self.objects['pins'].parse_pin.side_effect = \
            lambda desc, **kw: {'chip': chip, 'pin': desc.strip('!')}
        self.printer = mock.MagicMock()
        self.printer.command_error = CommandError
        self.printer.lookup_object.side_effect = \
            lambda name, *default: self.objects[name]
        self.printer.load_object.side_effect = \
            lambda config, name: self.objects[name]
        self.printer.get_start_args.return_value = {}
        self.printer.is_shutdown.return_value = False
        reactor = self.printer.get_reactor.return_value
        reactor.monotonic.side_effect = lambda: self.now
        reactor.pause.side_effect = self.pause
        reactor.mutex.side_effect = Lock
        # Pins from HARDWARE.md
        pins = {'stepper_x': {'step_pin': 'PB10', 'dir_pin': '!PB9'},
                'stepper_y': {'step_pin': 'PB8', 'dir_pin': 'PB7'}}
        config = mock.MagicMock()
        config.get_printer.return_value = self.printer
        config.get.side_effect = lambda name, default: default
        config.getint.side_effect = lambda name, default: default
        config.getfloat.side_effect = lambda name, default, **kw: default
        config.getsection.side_effect = pins.__getitem__
        patcher = mock.patch.object(hi_motor.serial, 'Serial',
                                    side_effect=lambda *a, **k: self.line)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.motor = hi_motor.HiMotor(config)
        self.levels = {'PB9': 1, 'PB10': 0, 'PB7': 0, 'PB8': 0}
        self.pin_writes = []
        self.motor.set_pin = mock.Mock()
        self.motor.set_pin.send.side_effect = self.write_pin
        self.motor.query_pin = mock.Mock()
        self.motor.query_pin.send.side_effect = \
            lambda args: {'status': self.levels[args[1]]}

    def pause(self, until):
        self.now = max(self.now, until)

    def write_pin(self, args):
        name = self.motor.wake_pins[args[0]][1]
        self.levels[name] = args[1]
        self.pin_writes.append((name, args[1]))

    def set_state(self, state):
        self.objects['idle_timeout'].get_status.return_value = {
            'state': state}

    def set_status(self, addr, status, errors=0):
        self.line.answers[addr, 0x0c, 0x0b] = reply(
            addr, status, 0x0c, errors.to_bytes(4, 'little') + bytes(4))

    def poll(self):
        self.line.sent.clear()
        self.motor._poll(self.now)

    def test_homing_gives_the_boards_more_time(self):
        # Klipper's own 25 ms was too short on a real Hi
        self.assertEqual(mcu.TRSYNC_TIMEOUT, 0.1)

    def test_wake_holds_the_address_pins_then_puts_them_back(self):
        before = dict(self.levels)
        self.motor.wake()
        self.assertTrue(self.motor.awake)
        self.assertEqual(dict(self.pin_writes[:4]),
                         {'PB9': 0, 'PB10': 0, 'PB7': 1, 'PB8': 0})
        self.assertEqual(self.levels, before)
        self.objects['stepper_enable'].motor_off.assert_called_once()

    def settings_line(self):
        line = SettingsLine()
        line.answers = self.line.answers
        self.line = line
        return line

    def test_first_wake_writes_stocks_19_settings(self):
        line = self.settings_line()
        self.motor.wake()
        self.assertTrue(self.motor.awake)
        # Byte for byte what stock sent after a power-on (Hi log)
        sent = [f[1:-1] for f in line.frames if f[4] == 0x06]
        self.assertEqual(sent, [s for s, a in power_on_log()])
        line.frames.clear()
        self.motor.wake()
        self.assertEqual([f for f in line.frames if f[4] == 0x06
                          and f[5] != 0x02], [])
        self.assertTrue(self.motor.awake)
        for axis in 'xy':
            for pid, wanted, have in self.motor.settings(axis):
                self.assertEqual(have, wanted)

    def test_refused_setting_stops_the_wake(self):
        line = self.settings_line()
        line.refuse = (0x82, 0x56)
        with self.assertRaisesRegex(CommandError,
                                    "Motor Y refused setting 0x56"):
            self.motor.wake()
        self.assertFalse(self.motor.awake)
        # Not tried again: the address check ran once
        self.assertEqual(line.sent.count((0x81, 0x0e, 0x02)), 1)
        # X finished with 06 03, Y never did
        self.assertIn((0x81, 0x06, 0x03), line.sent)
        self.assertNotIn((0x82, 0x06, 0x03), line.sent)

    def test_wake_without_answer(self):
        before = dict(self.levels)
        del self.line.answers[0x82, 0x0e, 0x02]
        with self.assertRaisesRegex(CommandError, "Motor Y does not answer"):
            self.motor.wake()
        self.assertFalse(self.motor.awake)
        self.assertEqual(self.levels, before)
        with self.assertRaisesRegex(CommandError, "not awake"):
            self.motor.arm_stall('x')

    def test_arm_and_disarm_one_axis(self):
        self.motor.wake()
        self.line.sent.clear()
        self.motor.arm_stall('x')
        self.assertEqual(self.line.sent[-1], (0x81, 0x11, 1))
        self.poll()
        self.assertEqual(self.line.sent, [])
        self.motor.disarm_stall('x')
        self.assertIn((0x81, 0x11, 2), self.line.sent)
        self.assertNotIn(0x82, [request[0] for request in self.line.sent])
        self.assertFalse(self.motor.armed)

    def test_arm_refuses_a_fault_that_stays(self):
        self.motor.wake()
        self.set_status(0x81, 2, 0x100)
        with self.assertRaisesRegex(CommandError, "will not clear"):
            self.motor.arm_stall('x')
        self.assertNotIn((0x81, 0x11, 1), self.line.sent)

    def test_lost_arm_reply_disarms(self):
        self.motor.wake()
        del self.line.answers[0x81, 0x11, 1]
        self.line.sent.clear()
        with self.assertRaisesRegex(CommandError, "does not answer"):
            self.motor.arm_stall('x')
        self.assertIn((0x81, 0x11, 2), self.line.sent)
        self.assertFalse(self.motor.armed)

    def test_disarm_with_a_fault_that_stays_keeps_the_watch_on(self):
        self.motor.wake()
        self.motor.arm_stall('x')
        self.set_status(0x81, 2, 0x100)
        with self.assertRaisesRegex(CommandError, "will not clear"):
            self.motor.disarm_stall('x')
        self.assertFalse(self.motor.armed)
        self.poll()
        self.assertIn((0x82, 0x0c, 0x0b), self.line.sent)

    def test_wake_disarms_first(self):
        self.motor.wake()
        self.motor.arm_stall('x')
        self.line.sent.clear()
        del self.line.answers[0x82, 0x0e, 0x02]
        with self.assertRaises(CommandError):
            self.motor.wake()
        self.assertLess(self.line.sent.index((0x81, 0x11, 2)),
                        self.line.sent.index((0xff, 0x0e, 1)))
        self.assertFalse(self.motor.armed)

    def test_failed_wake_remembers_a_motor_left_in_homing_mode(self):
        self.motor.wake()
        self.motor.arm_stall('x')
        self.line.answers.clear()
        with self.assertRaises(CommandError):
            self.motor.wake()
        self.assertEqual(self.motor.armed, {'x'})
        self.assertFalse(self.motor.awake)
        self.line.answers = healthy_answers()
        self.motor.wake()
        self.assertFalse(self.motor.armed)

    def test_arming_one_motor_sends_nothing_to_an_armed_one(self):
        self.motor.wake()
        self.motor.arm_stall('x')
        self.line.sent.clear()
        self.motor.arm_stall('y')
        self.assertEqual({request[0] for request in self.line.sent}, {0x82})

    def test_stall_pin_checks_at_once(self):
        calls = self.objects['buttons'].register_buttons.call_args_list
        self.assertEqual([call[0][0] for call in calls], [['PA8'], ['PA6']])
        self.motor.wake()
        self.set_state('Printing')
        self.line.answers[0x81, 0x0c, 0x0b] = KEY789
        for state in (1, 0):
            calls[0][0][1](self.now, state)
        for call in self.printer.get_reactor().register_callback.mock_calls:
            call[1][0](self.now)
        self.printer.invoke_shutdown.assert_called_once()

    def test_line_error_is_a_normal_error(self):
        self.motor.wake()
        self.line.reset_input_buffer = mock.Mock(
            side_effect=termios.error(5, "gone"))
        with self.assertRaisesRegex(CommandError, "failed"):
            self.motor.read_status('x')
        self.poll()

    def test_failed_homing_disarms(self):
        self.motor.wake()
        self.motor.arm_stall('x')
        self.motor._motor_off(0.)
        callback = self.printer.get_reactor().register_callback
        callback.call_args[0][0](self.now)
        self.assertEqual(self.motor.armed, set())
        self.assertIn((0x81, 0x11, 2), self.line.sent)

    def test_fault_while_moving_stops_the_printer(self):
        self.motor.wake()
        self.set_state('Printing')
        self.poll()
        self.printer.invoke_shutdown.assert_not_called()
        self.line.answers[0x81, 0x0c, 0x0b] = KEY789
        # Looking at the status first must not hide it from the watch
        self.motor.read_status('x')
        self.poll()
        self.poll()
        self.printer.send_event.assert_called_once_with(
            'hi_motor:fault', 'x', ["position tracking error"])
        self.printer.invoke_shutdown.assert_called_once_with(
            "Motor X fault: position tracking error")

    def test_fault_while_idle_only_needs_a_new_home(self):
        self.motor.wake()
        self.objects['stepper_enable'].motor_off.reset_mock()
        self.set_status(0x82, 2, 0x100)
        self.poll()
        self.poll()
        self.objects['stepper_enable'].motor_off.assert_called_once()
        self.printer.invoke_shutdown.assert_not_called()

    def test_lost_replies_only_warn(self):
        self.motor.wake()
        self.set_state('Printing')
        del self.line.answers[0x81, 0x0c, 0x0b]
        for i in range(5):
            self.poll()
        self.printer.invoke_shutdown.assert_not_called()
        self.objects['gcode'].respond_raw.assert_called_once_with(
            "!! Motor X does not answer")

    def test_silent_motor_with_its_stall_pin_up_stops_a_print(self):
        calls = self.objects['buttons'].register_buttons.call_args_list
        self.motor.wake()
        self.set_state('Printing')
        del self.line.answers[0x81, 0x0c, 0x0b]
        calls[0][0][1](self.now, 1)
        for call in self.printer.get_reactor().register_callback.mock_calls:
            call[1][0](self.now)
        self.printer.invoke_shutdown.assert_called_once_with(
            "Motor X raised its stall pin and does not answer")

    def test_silent_motor_with_its_stall_pin_down_only_warns(self):
        calls = self.objects['buttons'].register_buttons.call_args_list
        self.motor.wake()
        self.set_state('Printing')
        del self.line.answers[0x81, 0x0c, 0x0b]
        for state in (1, 0):
            calls[0][0][1](self.now, state)
        for i in range(5):
            self.poll()
        self.printer.invoke_shutdown.assert_not_called()

    def test_watch_leaves_a_busy_line_alone(self):
        self.motor.wake()
        with self.motor.bus_lock:
            self.poll()
        self.assertEqual(self.line.sent, [])


if __name__ == '__main__':
    unittest.main()
