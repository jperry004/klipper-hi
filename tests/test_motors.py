# Small tests for the X/Y motor module. The motor here only gives scripted
# answers; the full pretend motor belongs to fake_hi/.
# Run from the repo root: python3 -m unittest discover tests
import contextlib
import pathlib
import sys
import termios
import unittest
from unittest import mock

KLIPPY = pathlib.Path(__file__).parents[1] / "klipper" / "klippy"
sys.path.insert(0, str(KLIPPY))

import mcu  # noqa: E402
from extras import hi_motor  # noqa: E402
from extras import hi_motor_proto as proto  # noqa: E402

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
        self.line = ScriptedLine()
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
                                    return_value=self.line)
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
