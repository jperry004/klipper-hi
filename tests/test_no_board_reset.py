# A board reset locks up the Creality Hi, so Klipper must never send one.
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import sys
import unittest
from unittest import mock

KLIPPY = pathlib.Path(__file__).parents[1] / "klipper" / "klippy"
sys.path.insert(0, str(KLIPPY))

import gcode  # noqa: E402
import mcu  # noqa: E402

METHODS = [None, 'arduino', 'cheetah', 'command', 'rpi_usb']


def make_helper(method):
    helper = mcu.MCURestartHelper.__new__(mcu.MCURestartHelper)
    helper._name = 'mcu'
    helper._printer = mock.Mock()
    helper._restart_method = method
    helper._is_mcu_bridge = False
    helper._reset_cmd = mock.Mock()
    helper._config_reset_cmd = mock.Mock()
    helper._clocksync = mock.Mock()
    helper._conn_helper = mock.Mock()
    helper._conn_helper.get_serialport.return_value = ('/dev/null', 230400)
    helper._reactor = mock.Mock()
    helper._serial = mock.Mock()
    return helper


class NoBoardResetTest(unittest.TestCase):
    def test_firmware_restart_event_sends_nothing(self):
        for method in METHODS:
            for force in (False, True):
                helper = make_helper(method)
                with mock.patch.object(mcu, 'serialhdl') as serialhdl, \
                        mock.patch.object(mcu, 'chelper') as chelper:
                    helper._firmware_restart(force)
                self.assertEqual(serialhdl.mock_calls, [])
                self.assertEqual(chelper.mock_calls, [])
                helper._reset_cmd.send.assert_not_called()
                helper._config_reset_cmd.send.assert_not_called()

    def test_changed_config_asks_for_power_cycle(self):
        helper = make_helper('command')
        with self.assertRaisesRegex(mcu.error, "power cycle"):
            helper.check_restart_on_crc_mismatch()
        helper._printer.request_exit.assert_not_called()

    def test_command_is_refused(self):
        gcmd = mock.Mock(error=gcode.CommandError)
        handler = mock.Mock()
        with self.assertRaisesRegex(gcode.CommandError, "off and on"):
            gcode.GCodeDispatch.cmd_FIRMWARE_RESTART(handler, gcmd)
        handler.request_restart.assert_not_called()


if __name__ == '__main__':
    unittest.main()
