# Keep Klipper's advice to flash the boards out of Fluidd
#
# The Hi's boards run Creality's firmware, which is older than this Klipper
# and works with it. Klipper shows a "deprecated code" warning for that and
# recommends flashing. Never do that on a Hi. The warnings go to the log.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging


class HiOldBoards:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler("klippy:ready", self._handle_ready)

    def _handle_ready(self):
        pconfig = self.printer.lookup_object('configfile')
        others = []
        for warning in pconfig.status_warnings:
            if warning['type'] == 'deprecated_mcu_code':
                logging.info("Not shown: %s", warning['message'])
            else:
                others.append(warning)
        pconfig.status_warnings = others


def load_config(config):
    return HiOldBoards(config)
