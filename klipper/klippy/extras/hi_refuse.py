# _HI_REFUSE MSG="...": ends the macro or the print that runs it, with an error
# that says only MSG.
#
# Klipper's own action_raise_error puts "Error evaluating 'gcode_macro ...'" in
# front of the message, and HelixScreen then leaves the message itself out.
#
# This file may be distributed under the terms of the GNU GPLv3 license.


class HiRefuse:
    def __init__(self, config):
        gcode = config.get_printer().lookup_object('gcode')
        gcode.register_command('_HI_REFUSE', self.cmd_HI_REFUSE)

    def cmd_HI_REFUSE(self, gcmd):
        raise gcmd.error(gcmd.get('MSG'))


def load_config(config):
    return HiRefuse(config)
