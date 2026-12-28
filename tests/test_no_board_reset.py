# A board reset locks up the Creality Hi, so Klipper must never send one.
# FIRMWARE_RESTART runs the board restart of install/switch.sh instead.
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import sys
import unittest
from unittest import mock

KLIPPY = pathlib.Path(__file__).parents[1] / "klipper" / "klippy"
sys.path.insert(0, str(KLIPPY))

import gcode  # noqa: E402
import mcu  # noqa: E402
from extras import hi_restart  # noqa: E402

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


class FirmwareRestartTest(unittest.TestCase):
    def run_(self, state, print_state='standby', tool=True):
        printer = mock.Mock()
        printer.get_state_message.return_value = ('', state)
        printer.get_reactor.return_value.monotonic.return_value = 0.
        self.heater = mock.Mock(next_pwm_time=99.)
        objects = {'gcode': mock.Mock(), 'heaters': mock.Mock(
            heaters={'extruder': self.heater}), 'print_stats': mock.Mock()}
        objects['print_stats'].get_status.return_value = {'state': print_state}
        printer.lookup_object.side_effect = \
            lambda name, default=None: objects[name]
        restart = hi_restart.load_config(
            mock.Mock(get_printer=mock.Mock(return_value=printer)))
        self.assertEqual(objects['gcode'].register_command.mock_calls[0],
                         mock.call('FIRMWARE_RESTART', None))
        with mock.patch.object(hi_restart.subprocess, 'Popen') as popen, \
                mock.patch.object(hi_restart.os.path, 'exists',
                                  return_value=tool):
            self.popen = popen
            restart.cmd_FIRMWARE_RESTART(mock.Mock(error=gcode.CommandError))
        self.heaters = objects['heaters']

    def test_runs_the_board_restart(self):
        for state in ('ready', 'shutdown', 'error'):
            self.run_(state)
            args, = self.popen.call_args[0]
            self.assertEqual(args, ['sh', hi_restart.SWITCH, 'new',
                                    '--board-restart'])
            # Only a running Klipper has heaters to turn off
            self.assertEqual(self.heaters.turn_off_all_heaters.called,
                             state == 'ready')
            self.assertEqual(self.heater.next_pwm_time == 0.,
                             state == 'ready')

    def test_refuses(self):
        for args, message in (
                (('ready', 'printing'), "Cancel the print"),
                (('ready', 'paused'), "Cancel the print"),
                (('startup',), "still starting"),
                (('shutdown', 'standby', False), "off and on")):
            with self.assertRaisesRegex(gcode.CommandError, message):
                self.run_(*args)
            self.popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
