# Keeps the nozzle board's PA15 and the main board's PC7 to one user at a time
#
# Only the probe needs these pins: the X home switch is read directly from
# the nozzle board (config/printer.cfg), so Creality's pin copying
# (config_ioRemap) is not used at all.
#
# This file may be distributed under the terms of the GNU GPLv3 license.


class HiIoRemap:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.holder = None

    def acquire(self, name):
        if self.holder not in (None, name):
            raise self.printer.command_error(
                "Shared probe pins are in use by %s" % (self.holder,))
        self.holder = name

    def release(self, name):
        if self.holder == name:
            self.holder = None

    def get_status(self, eventtime):
        return {'holder': self.holder}


def load_config(config):
    return HiIoRemap(config)
