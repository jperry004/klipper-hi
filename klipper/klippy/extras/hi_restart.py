# Restarts that work on a Hi
#
# 1. Turn the heaters off for good when Klipper restarts itself. Klipper sets
# the targets to 0, but a heater that runs below 5% keeps that power:
# heaters.py skips the change as too small. Then nobody refreshes the pin, and
# after 3 seconds the board stops itself. Seen on a real Hi: SAVE_CONFIG with
# the nozzle at 120 C and 1.4%.
#
# 2. FIRMWARE_RESTART. Klipper's own one resets the boards, and then they wait
# for Creality's mcu_util until a power cycle. So run the board restart of
# switch.sh instead. It stops this Klipper, restarts the boards and starts
# Klipper again. That is the way back after a stop (shutdown) or an error.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os
import subprocess
from . import error_mcu

# What Klipper says after a stop. Its own text here is from before 2. worked.
error_mcu.message_shutdown = """
Once the underlying issue is corrected, press Firmware Restart
(FIRMWARE_RESTART). If that doesn't help, turn the printer off
and on again.
Printer is shutdown
"""

# /mnt/UDISK/klipper-hi/tools, next to the klipper folder this file is in
SWITCH = os.path.normpath(os.path.join(
    os.path.dirname(os.path.realpath(__file__)), '../../../tools/switch.sh'))


class HiRestart:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler("gcode:request_restart",
                                            self._heaters_off)
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_command('FIRMWARE_RESTART', None)
        self.gcode.register_command(
            'FIRMWARE_RESTART', self.cmd_FIRMWARE_RESTART, when_not_ready=True,
            desc=self.cmd_FIRMWARE_RESTART_help)

    def _heaters_off(self, print_time=None):
        # Klipper sends even a small change once this time has passed. The next
        # temperature reading, within 0.3 s, then does it.
        heaters = self.printer.lookup_object('heaters')
        for heater in heaters.heaters.values():
            heater.next_pwm_time = 0.
        heaters.turn_off_all_heaters()

    cmd_FIRMWARE_RESTART_help = "Restart the boards and Klipper"
    def cmd_FIRMWARE_RESTART(self, gcmd):
        if not os.path.exists(SWITCH):
            raise gcmd.error("There is no %s. Turn the printer off and on"
                             " again." % (SWITCH,))
        state = self.printer.get_state_message()[1]
        if state == 'startup':
            raise gcmd.error("Klipper is still starting.")
        if state == 'ready':
            stats = self.printer.lookup_object('print_stats', None)
            now = self.printer.get_reactor().monotonic()
            if (stats is not None and stats.get_status(now)['state']
                    in ('printing', 'paused')):
                raise gcmd.error("Cancel the print first.")
            self._heaters_off()
        gcmd.respond_info("Restarting the boards and Klipper. This takes about"
                          " a minute.")
        tool = subprocess.Popen(
            ['sh', SWITCH, 'new', '--board-restart'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, start_new_session=True)
        reactor = self.printer.get_reactor()

        # Only a refusal gets here: otherwise this Klipper is stopped
        def check(eventtime):
            if tool.poll() is None:
                return eventtime + 1.
            lines = tool.stdout.read().decode(errors='replace').split('\n')
            self.gcode.respond_raw("!! Board restart: %s" % (
                " ".join(lines).strip(),))
            return reactor.NEVER
        reactor.register_timer(check, reactor.monotonic() + 1.)


def load_config(config):
    return HiRestart(config)
