# The shared RS-485 line (hi_rs485): one port and one lock for the X/Y
# motors and the CFS box. Fast, with a scripted line.
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import sys
import termios
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import test_motors  # noqa: E402
from test_motors import KEY789, CommandError  # noqa: E402
from extras import hi_rs485  # noqa: E402


class MotorsOnSharedLine(unittest.TestCase):
    """hi_motor as in test_motors, with something else holding the line."""
    setUp = test_motors.MotorTest.setUp
    pause = test_motors.MotorTest.pause
    write_pin = test_motors.MotorTest.write_pin
    set_state = test_motors.MotorTest.set_state
    poll = test_motors.MotorTest.poll

    def run_callbacks(self):
        callback = self.printer.get_reactor().register_callback
        calls, callback.mock_calls[:] = list(callback.mock_calls), []
        for call in calls:
            call[1][0](self.now)

    def test_motors_make_the_line_and_share_its_lock(self):
        self.printer.add_object.assert_called_once_with('hi_rs485',
                                                        self.motor.line)
        self.assertIs(self.motor.bus_lock, self.motor.line)

    def test_a_long_hold_sends_nothing_then_checks_both_motors(self):
        self.motor.wake()
        self.set_state('Printing')
        self.run_callbacks()
        self.line.sent.clear()
        self.line.answers[0x81, 0x0c, 0x0b] = KEY789
        calls = self.objects['buttons'].register_buttons.call_args_list
        with self.motor.line:
            # 11 s of box reply: polls and the stall pin find it busy
            for second in range(11):
                self.now += 1.
                self.poll()
            calls[0][0][1](self.now, 1)
            self.run_callbacks()
            self.assertEqual(self.line.sent, [])
            self.printer.invoke_shutdown.assert_not_called()
        # As soon as the line is free both motors are asked
        self.run_callbacks()
        self.assertEqual(self.line.sent, [(0x81, 0x0c, 0x0b),
                                          (0x82, 0x0c, 0x0b)])
        self.printer.invoke_shutdown.assert_called_once_with(
            "Motor X fault: position tracking error")

    def test_a_free_line_checks_once(self):
        self.motor.wake()
        self.run_callbacks()
        with self.motor.line:
            self.poll()
            self.poll()
        self.line.sent.clear()
        self.run_callbacks()
        self.assertEqual(self.line.sent, [(0x81, 0x0c, 0x0b),
                                          (0x82, 0x0c, 0x0b)])
        self.line.sent.clear()
        self.run_callbacks()
        self.assertEqual(self.line.sent, [])

    def test_motor_requests_wait_for_the_lock(self):
        self.motor.wake()
        line = self.motor.line
        with line:
            self.assertTrue(line.test())
            self.assertTrue(self.motor.bus_lock.test())
        self.assertFalse(line.test())


class LineTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.printer = mock.MagicMock()
        self.printer.command_error = CommandError
        reactor = self.printer.get_reactor.return_value
        reactor.monotonic.side_effect = lambda: self.now
        reactor.pause.side_effect = self.pause
        reactor.mutex.side_effect = test_motors.Lock
        self.port = test_motors.ScriptedLine()
        patcher = mock.patch.object(hi_rs485.serial, 'Serial',
                                    side_effect=lambda *a, **k: self.port)
        self.opened = patcher.start()
        self.addCleanup(patcher.stop)
        self.line = hi_rs485.Line(self.printer, '/dev/ttyS5', 230400)

    def pause(self, until):
        self.now = max(self.now, until)

    def find(self, buf):
        return (buf or None), b''

    def test_opens_once_exclusive(self):
        self.line.send(b'\xf7\x01\x03\xff\x0a\x5c')
        self.line.send(b'\xf7\x01\x03\xff\x0a\x5c')
        self.opened.assert_called_once_with('/dev/ttyS5', 230400, timeout=0,
                                            exclusive=True)

    def test_a_late_reply_is_waited_for(self):
        # The box holds its unload reply 10.7 s (Hi log)
        frame = b'\xf7\x01\x05\xff\x11\x01\x01\xe7'
        self.port.answers[0x01, 0x11, 0x01] = b'\xf7\x01\x03\x00\x11\xca'
        late = {'reads': 0}
        real_read = self.port.read

        def slow_read(count):
            late['reads'] += 1
            if self.now < 10.7:
                return b''
            return real_read(count)
        self.port.read = slow_read
        reply = self.line.query(frame, self.find, 15.)
        self.assertEqual(reply, b'\xf7\x01\x03\x00\x11\xca')
        self.assertGreaterEqual(self.now, 10.7)
        self.assertLess(self.now, 10.8)

    def test_no_reply_is_none(self):
        self.assertIsNone(self.line.query(b'\xf7\x01\x03\xff\x0a\x5c',
                                          self.find, .5, attempts=2))
        self.assertEqual(len(self.port.sent), 2)
        self.assertFalse(self.line.test())

    def test_line_errors_are_command_errors(self):
        self.port.write = mock.Mock(side_effect=termios.error(5, "gone"))
        with self.assertRaisesRegex(CommandError, "line /dev/ttyS5 failed"):
            self.line.send(b'\xf7\x01\x03\xff\x0a\x5c')
        self.assertFalse(self.line.test())

    def test_waiting_callbacks_run_once_after_release(self):
        callback = mock.Mock()
        register = self.printer.get_reactor().register_callback
        with self.line:
            self.line.when_free(callback)
            self.line.when_free(callback)
            register.assert_not_called()
        register.assert_called_once_with(callback)
        register.reset_mock()
        with self.line:
            pass
        register.assert_not_called()
        self.line.when_free(callback)
        register.assert_called_once_with(callback)

    def test_hold_time_is_kept(self):
        with self.line:
            self.now += 10.7
        self.assertAlmostEqual(self.line.longest_hold, 10.7)

    def test_disconnect_closes(self):
        self.line.send(b'\xf7\x01\x03\xff\x0a\x5c')
        handler = [c[0][1] for c in
                   self.printer.register_event_handler.call_args_list
                   if c[0][0] == 'klippy:disconnect'][0]
        self.port.close = mock.Mock()
        handler()
        self.port.close.assert_called_once()
        self.assertIsNone(self.line.serial)


if __name__ == '__main__':
    unittest.main()
