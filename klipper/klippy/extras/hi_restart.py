# Turn the heaters off for good when Klipper restarts itself
#
# Klipper sets the targets to 0, but a heater that runs below 5% keeps that
# power: heaters.py skips the change as too small. Then nobody refreshes the
# pin, and after 3 seconds the board stops itself. On a Hi only a board restart
# or a power cycle brings it back. Seen on a real Hi (2026-12-27): SAVE_CONFIG
# with the nozzle at 120 C and 1.4%.
#
# This file may be distributed under the terms of the GNU GPLv3 license.


class HiRestart:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler("gcode:request_restart",
                                            self._handle_request_restart)

    def _handle_request_restart(self, print_time):
        # Klipper sends even a small change once this time has passed. The next
        # temperature reading, within 0.3 s, then does it.
        for heater in self.printer.lookup_object('heaters').heaters.values():
            heater.next_pwm_time = 0.


def load_config(config):
    return HiRestart(config)
