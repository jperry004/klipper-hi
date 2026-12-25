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
        self.owner = None

    def acquire(self, owner):
        if self.owner not in (None, owner):
            raise self.printer.command_error(
                "Shared probe pins are in use by %s" % (self.owner,))
        self.owner = owner

    def release(self, owner):
        if self.owner == owner:
            self.owner = None

    def get_status(self, eventtime):
        return {'owner': self.owner}


def load_config(config):
    return HiIoRemap(config)
