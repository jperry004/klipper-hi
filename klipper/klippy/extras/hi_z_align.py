# Homes the Creality Hi's Z to the two switches at the top of the frame
#
# Moving up is the only safe direction while Z is unknown. Each side stops
# on its own switch, which also levels the gantry. Uses only normal Klipper
# endstops, not Creality's z_align board commands. The nozzle probe then
# gives the exact zero.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

import mcu
from . import homing
from . import probe

# How far one side may be behind the other at the top (mm)
MAX_TILT = 3.
BACK_OFF = 3.
STEPPERS = ('stepper_z', 'stepper_z1')


class FirstSwitch:
    """Stops both Z steppers together on whichever switch triggers first, so
    that one dead switch can't tilt the gantry. Used by HomingMove."""
    def __init__(self, endstops):
        self.endstops = endstops
        self.mcu = endstops[0].get_mcu()
        self.dispatch = mcu.TriggerDispatch(self.mcu)
        self.add_stepper = self.dispatch.add_stepper
        self.get_steppers = self.dispatch.get_steppers

    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        clock = self.mcu.print_time_to_clock(print_time)
        rest_ticks = self.mcu.seconds_to_clock(rest_time)
        completion = self.dispatch.start(print_time)
        for endstop in self.endstops:
            endstop._home_cmd.send(
                [endstop._oid, clock, self.mcu.seconds_to_clock(sample_time),
                 sample_count, rest_ticks, triggered ^ endstop._invert,
                 self.dispatch.get_oid(), mcu.MCU_trsync.REASON_ENDSTOP_HIT],
                reqclock=clock)
        return completion

    def home_wait(self, home_end_time):
        self.dispatch.wait_end(home_end_time)
        for endstop in self.endstops:
            endstop._home_cmd.send([endstop._oid, 0, 0, 0, 0, 0, 0, 0])
        res = self.dispatch.stop()
        if res >= mcu.MCU_trsync.REASON_COMMS_TIMEOUT:
            raise self.mcu.get_printer().command_error(
                "Communication timeout during homing")
        # The exact moment doesn't matter: a slow approach follows
        hit = res == mcu.MCU_trsync.REASON_ENDSTOP_HIT
        return home_end_time if hit else 0.


class HiZAlign:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        # Pins and speeds: Hi file, [z_align]
        pins = (config.get('endstop_pin_z', 'PB15'),
                config.get('endstop_pin_z1', 'PB14'))
        self.quick_speed = config.getfloat('quick_speed', 20., above=0.)
        self.slow_speed = config.getfloat('slow_speed', 5., above=0.)
        # Nozzle height above the bed at the switches. 305 is what the Hi's
        # own homing macro assumes. Differs per printer: calibrate it.
        self.top_position = config.getfloat('top_position', 305.,
                                            minval=290., maxval=320.)
        # Klipper's file check mode: there are no switches
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.from_top = False
        ppins = self.printer.lookup_object('pins')
        query = self.printer.load_object(config, 'query_endstops')
        self.endstops = []
        for name, pin in zip(STEPPERS, pins):
            endstop = ppins.setup_pin('endstop', pin)
            query.register_endstop(endstop, 'top_' + name[8:])
            self.endstops.append((endstop, name))
        if self.endstops[0][0].get_mcu() is not self.endstops[1][0].get_mcu():
            raise config.error("hi_z_align: both switches must be on one mcu")
        self.first_switch = FirstSwitch([e for e, name in self.endstops])
        self.printer.register_event_handler('klippy:mcu_identify',
                                            self._attach_steppers)
        gcode = self.printer.lookup_object('gcode')
        for name in ('HI_HOME_Z_UP', 'HI_PROBE_Z_ZERO',
                     'HI_Z_TOP_CALIBRATE'):
            func = getattr(self, 'cmd_' + name)
            gcode.register_command(name, func, desc=func.__doc__)

    def _attach_steppers(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        steppers = {s.get_name(): s for s in kin.get_steppers()}
        for endstop, name in self.endstops:
            if name not in steppers:
                raise self.printer.config_error("hi_z_align needs [%s]"
                                                % (name,))
            endstop.add_stepper(steppers[name])
            self.first_switch.add_stepper(steppers[name])

    def _pressed(self):
        print_time = self.toolhead.get_last_move_time()
        return [bool(endstop.query_endstop(print_time))
                for endstop, name in self.endstops]

    def _set_z(self, z):
        # The height is unknown here: only leaves room to move
        pos = self.toolhead.get_position()
        pos[2] = z
        self.toolhead.set_position(pos, homing_axes='z')

    def _move_up(self, endstops, start_z, distance, speed):
        self._set_z(start_z)
        pos = self.toolhead.get_position()
        pos[2] += distance
        homing.HomingMove(self.printer, endstops).homing_move(pos, speed)

    def home_up(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        self.from_top = False
        if not self.file_check:
            try:
                self._find_top()
            except self.printer.command_error:
                # The height is not known: make sure nothing uses it
                self.printer.lookup_object('stepper_enable').motor_off()
                raise
        pos = self.toolhead.get_position()
        pos[2] = self.top_position
        self.toolhead.set_position(pos, homing_axes='z')
        self.toolhead.manual_move([None, None, self.top_position - BACK_OFF],
                                  self.quick_speed)
        self.from_top = True

    def _find_top(self):
        if not any(self._pressed()):
            # Travel: Hi file, stepper_z position_min -5 and position_max 310
            self._move_up([(self.first_switch, 'Z top switches')],
                          -5., 315., self.quick_speed)
        # One side is there (or its switch is stuck). The other must follow.
        try:
            self._move_up(self.endstops, 0., MAX_TILT, self.slow_speed)
        except self.printer.command_error as e:
            logging.warning("hi_z_align: %s", e)
            raise self.printer.command_error(
                "Only one Z top switch works, or the gantry is more than"
                " %d mm out of level: %s" % (MAX_TILT, e))
        self._set_z(BACK_OFF)
        self.toolhead.manual_move([None, None, 0.], self.slow_speed)
        self.toolhead.wait_moves()
        if any(self._pressed()):
            raise self.printer.command_error(
                "A Z top switch is stuck: still pressed after moving down")
        self._move_up(self.endstops, 0., BACK_OFF * 2., self.slow_speed)

    def cmd_HI_HOME_Z_UP(self, gcmd):
        "Home Z to the two switches at the top of the frame"
        self.home_up()

    def cmd_HI_PROBE_Z_ZERO(self, gcmd):
        "Touch the bed here and make that Z 0"
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        if 'z' not in toolhead.get_status(curtime)['homed_axes']:
            raise gcmd.error("Run HI_HOME_Z_UP first")
        result = probe.run_single_probe(self.printer.lookup_object('probe'),
                                        gcmd)
        pos = toolhead.get_position()
        pos[2] -= result.bed_z
        toolhead.set_position(pos, homing_axes='z')
        self.from_top = False
        gcmd.respond_info("Z was %.3f mm off" % (result.bed_z,))

    def cmd_HI_Z_TOP_CALIBRATE(self, gcmd):
        "Nozzle touches the bed now: save the height of the top switches"
        if not self.from_top:
            raise gcmd.error("Run HI_HOME_Z_UP first, then lower the nozzle"
                             " by hand until it touches the bed")
        z = self.printer.lookup_object('toolhead').get_position()[2]
        top = self.top_position - z
        if abs(z) > 15. or not 290. <= top <= 320.:
            raise gcmd.error("Z is %.2f, too far from 0 for this" % (z,))
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'top_position', "%.3f" % (top,))
        gcmd.respond_info("Top switches are %.3f mm above the bed (was %.3f)."
                          " Run SAVE_CONFIG to keep it."
                          % (top, self.top_position))

    def get_status(self, eventtime):
        return {'top_position': self.top_position}


def load_config(config):
    return HiZAlign(config)
