# Homes the Creality Hi's Z to the two switches at the top of the frame.
#
# 1. Climb with a normal Klipper homing move until both switches trigger.
#    Each switch stops its own motor. The remembered Z limits the climb. With
#    no remembered Z, or with no switch found there (someone moved the gantry
#    by hand), it may use the full travel, so it relies on the switches.
# 2. Lower a little, then lift a little with normal moves.
# 3. Creality's own board-side z_align_up (Hi file [z_align], Hi log) does the
#    last few mm. Any answer other than "found" is a failure.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import logging
import os

import mcu
from . import homing, probe, z_tilt

# Formats from the Hi's real main board command list (board_lists/mcu.json)
CMD_CONFIG_UP = "config_z_align_up oid=%d"
CMD_CONFIG_UP_ADD = (
    "config_z_align_up_add oid=%d z_indx=%d zs_pin=%s zd_pin=%s"
    " zd_up=%d zes_pin=%s zes_untrig=%d"
)
CMD_QUERY_UP = (
    "query_z_align_up oid=%c enable=%c quickSpeed=%u slowSpeed=%u"
    " risingDist=%u filterCnt=%c"
)
RESP_STATUS = "z_align_status oid=%c flag=%i deltaError1=%i"
# Hi log: flag=0 while stepping, flag=1 when both switches were found.
# Nobody knows what a real board sends when it finds no switch, so any other
# flag, or no answer, is a failure.
FLAG_RUNNING, FLAG_DONE = 0, 1
# Hi log: risingDist=12000 steps = 15 mm at 32 microsteps, 200 full steps/rev
FULL_STEPS_PER_REV = 200
STEPPERS = ('stepper_z', 'stepper_z1')
# How far below the switches the last bit starts, and how much of that is a
# normal lift. Stock also lifts with a normal move just before the board
# homing (Hi log). The board firmware only knows the direction of the last
# normal move, and z_align drives the direction pin itself, so that last
# normal move has to be up, or the next move down would go up.
BACK_OFF = 3.
LIFT = 1.
# If z_align leaves the direction pin the other way after all, the back-off
# would go up. So check the switches after this much of it.
FIRST_BACK_OFF = 1.
# The two switches are not equally high. The Hi's own calibration says how far
# each side goes up after them (stock z_tilt.py, ADJUST_STEPPERS): 0.32 to
# 0.55 mm on the printers measured. Stay well below the switches with it.
MAX_ADJUST = 2.
# The nozzle gets longer while it heats, in mm per C. Hi file: prth_tmp_comp
# 26, 300, 0, 0.20
NOZZLE_GROWTH = 0.20 / (300. - 26.)
# Used until the real height is calibrated, if stock's own number can't be
# read. Only for homing to the top and for the calibration: G28 Z refuses
# without a calibrated top_position.
UNCALIBRATED_TOP = 294.
# Stock starts measuring its real_zmax 10 mm below the switches (z_align.py,
# cmd_ZDOWN)
STOCK_TOP_OFFSET = 10.
# HI_Z_TOP_FIND: where the touch may be around the expected bed. On one Hi it
# was 0.5 mm off, with another bed plate.
FIND_ABOVE, FIND_BELOW = 5., 1.
# How far a climb or a board command may go past where the switches should be
# (the fake allows 1 mm)
MARGIN = 0.9
# With a switch already pressed, only lower if there is this much room
MIN_ROOM = 10.
Z_RECORD_INTERVAL = 2.


def _bare_pin(text):
    return text.strip().lstrip('!^~').split(':', 1)[-1].strip()


class HiZAlign:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.config = config
        self.name = config.get_name()
        # All [z_align] values are from the Hi's printer.cfg unless noted.
        self.quick_speed = config.getfloat('quick_speed', 20., above=0.)
        self.slow_speed = config.getfloat('slow_speed', 5., above=0.)
        # Hi file: safe_rising_dist 15 mm; never send more than this to the
        # board in one command (Hi log: risingDist=12000 steps at 120 MHz).
        self.safe_rising_dist = config.getfloat('safe_rising_dist', 15.,
                                                above=0.)
        self.filter_cnt = config.getint('filter_cnt', 10, minval=1)
        self.timeout = config.getfloat('timeout', 30., above=0.)
        self.retries = config.getint('retries', 7, minval=0)
        # Hi file: retry_tolerance 10 steps difference between the two sides
        self.retry_tolerance = config.getint('retry_tolerance', 10, minval=0)
        self.zd_up = config.getint('zd_up', 0)
        self.zes_untrig = config.getint('zes_untrig', 0)
        pins = (config.get('endstop_pin_z', 'PB15'),
                config.get('endstop_pin_z1', 'PB14'))
        # Stock's toolhead.record_z_pos: where Z was left while unhomed
        z_cfg = config.getsection('stepper_z')
        self.step_dist = (z_cfg.getfloat('rotation_distance')
                          / (FULL_STEPS_PER_REV
                             * z_cfg.getfloat('microsteps')))
        self.position_min = z_cfg.getfloat('position_min')
        self.position_max = z_cfg.getfloat('position_max')
        # Nozzle height above the bed at the switches. Differs per printer:
        # calibrate it. More than 3 mm too high drives the nozzle into the bed.
        top = config.getfloat('top_position', None, minval=290.,
                              maxval=self.position_max)
        self.calibrated = top is not None
        self.stock_top = self._read_stock_top(config.get(
            'stock_zmax_file',
            '/mnt/UDISK/creality/userdata/config/real_zmax.json'))
        self.top_position = top or self.stock_top or UNCALIBRATED_TOP
        self.z_pos_file = config.get('z_pos_file',
                                     '/mnt/UDISK/klipper-hi/hi_z_pos.json')
        self.z_est = self._read_z_pos()
        self.adjust_file = config.get(
            'adjust_file',
            '/mnt/UDISK/creality/userdata/config/stepper_adjustment.json')
        self.adjuster = z_tilt.ZAdjustHelper(config, len(STEPPERS))
        # Klipper's file check mode: there are no switches or board steps
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.from_top = False
        # How far the bed was from Z 0 at the first touch after the top
        self.bed_shift = 0.
        # Nozzle temperature that Z 0 is right for
        self.touch_temp = None
        # True while Klipper's Z is the real height
        self.z_known = False
        self._status = None
        self._mcu = mcu.get_printer_mcu(self.printer, 'mcu')
        self.oid = self._mcu.create_oid()
        self._mcu.register_config_callback(self._build_config)
        self._mcu.register_serial_response(
            self._handle_status, RESP_STATUS, self.oid)
        ppins = self.printer.lookup_object('pins')
        query = self.printer.load_object(config, 'query_endstops')
        self.endstops = []
        for name, pin in zip(STEPPERS, pins):
            endstop = ppins.setup_pin('endstop', pin)
            query.register_endstop(endstop, 'top_' + name[8:])
            self.endstops.append((endstop, name))
        if self.endstops[0][0].get_mcu() is not self.endstops[1][0].get_mcu():
            raise config.error("hi_z_align: both switches must be on one mcu")
        self.printer.register_event_handler('klippy:mcu_identify',
                                            self._attach_steppers)
        self.printer.register_event_handler('stepper_enable:motor_off',
                                            self._handle_motor_off)
        self.printer.register_event_handler('klippy:shutdown',
                                            self._handle_shutdown)
        reactor = self.printer.get_reactor()
        reactor.register_timer(self._record_timer, reactor.NOW)
        gcode = self.printer.lookup_object('gcode')
        for name in ('HI_HOME_Z_UP', 'HI_PROBE_Z_ZERO', 'HI_Z_NOZZLE_TEMP',
                     'HI_Z_TOP_FIND', 'HI_Z_TOP_CALIBRATE'):
            func = getattr(self, 'cmd_' + name)
            gcode.register_command(name, func, desc=func.__doc__)

    def _build_config(self):
        self._mcu.add_config_cmd(CMD_CONFIG_UP % (self.oid,))
        for z_indx, name in enumerate(STEPPERS):
            sec = self.config.getsection(name)
            self._mcu.add_config_cmd(CMD_CONFIG_UP_ADD % (
                self.oid, z_indx, _bare_pin(sec.get('step_pin')),
                _bare_pin(sec.get('dir_pin')), self.zd_up,
                _bare_pin(self.endstops[z_indx][0]._pin), self.zes_untrig))
        self._query_cmd = self._mcu.lookup_command(CMD_QUERY_UP)
        self.quick_ticks = self._mcu.seconds_to_clock(
            self.step_dist / self.quick_speed)
        self.slow_ticks = self._mcu.seconds_to_clock(
            self.step_dist / self.slow_speed)
        dist = min(BACK_OFF - LIFT + MARGIN, self.safe_rising_dist)
        self.rising_steps = int(dist / self.step_dist)

    def _attach_steppers(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        steppers = {s.get_name(): s for s in kin.get_steppers()}
        for endstop, name in self.endstops:
            if name not in steppers:
                raise self.printer.config_error("hi_z_align needs [%s]"
                                                % (name,))
            endstop.add_stepper(steppers[name])
        # Never move above the switches. Nobody has checked how much room there
        # is above them.
        kin.rails[2].position_max = self.top_position

    def _read_stock_top(self, path):
        try:
            with open(path) as f:
                top = float(json.load(f)['zmax']) + STOCK_TOP_OFFSET
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return top if 290. <= top <= self.position_max else None

    # ---- remembered Z (stock's record_z_pos)
    def _read_z_pos(self):
        try:
            with open(self.z_pos_file) as f:
                return float(json.load(f)['z_pos'])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write_z_pos(self, z):
        try:
            tmp = self.z_pos_file + '.tmp'
            with open(tmp, 'w') as f:
                json.dump({'z_pos': round(z, 3)}, f)
            os.replace(tmp, self.z_pos_file)
            self.z_est = z
        except (OSError, ValueError, TypeError) as e:
            logging.warning("hi_z_align: could not record Z position: %s", e)

    def _forget_z_pos(self):
        self.z_est = None
        try:
            os.unlink(self.z_pos_file)
        except FileNotFoundError:
            pass
        except OSError as e:
            logging.warning("hi_z_align: could not remove Z position: %s", e)

    def _handle_motor_off(self):
        self.from_top = False
        if self.z_known:
            self.z_known = False
            self._write_z_pos(self.printer.lookup_object('toolhead')
                              .get_position()[2])

    def _handle_shutdown(self):
        # Moves were cut off, so Klipper's Z is not where the gantry is
        if self.z_known:
            self.z_known = False
            self._forget_z_pos()

    def _record_timer(self, eventtime):
        if self.z_known:
            z = self.printer.lookup_object('toolhead').get_position()[2]
            if self.z_est is None or abs(z - self.z_est) >= .5:
                self._write_z_pos(z)
        return eventtime + Z_RECORD_INTERVAL

    # ---- board-side Z homing
    def _handle_status(self, params):
        self._status = params

    def _query_up(self):
        reactor = self.printer.get_reactor()
        self._status = None
        self._query_cmd.send([self.oid, 1, self.quick_ticks, self.slow_ticks,
                              self.rising_steps, self.filter_cnt])
        end = reactor.monotonic() + self.timeout
        while self._status is None or self._status['flag'] == FLAG_RUNNING:
            if reactor.monotonic() > end:
                raise self.printer.command_error(
                    "hi_z_align: no z_align_status after %g s" % (self.timeout,))
            reactor.pause(reactor.monotonic() + 0.005)
        return self._status['flag'], self._status['deltaError1']

    def _fail(self, msg):
        self.toolhead.wait_moves()
        enable = self.printer.lookup_object('stepper_enable')
        enable.set_motors_enable(list(STEPPERS), False)
        self.toolhead.get_kinematics().clear_homing_state('z')
        raise self.printer.command_error(msg)

    def _pressed(self):
        print_time = self.toolhead.get_last_move_time()
        return [bool(endstop.query_endstop(print_time))
                for endstop, name in self.endstops]

    def _set_z(self, z):
        # Only leaves room to move; the real zero comes from the probe
        pos = self.toolhead.get_position()
        pos[2] = z
        self.toolhead.set_position(pos, homing_axes='z')

    def _move_z(self, dist, speed):
        z = self.toolhead.get_position()[2]
        self.toolhead.manual_move([None, None, z + dist], speed)
        self.toolhead.wait_moves()

    def _back_off(self):
        self._set_z(self.top_position)
        self._move_z(-FIRST_BACK_OFF, self.slow_speed)
        if any(self._pressed()):
            self._fail("A Z top switch is still pressed after moving down by"
                       " %g mm: it is stuck, or Z moved the wrong way"
                       % (FIRST_BACK_OFF,))
        self._move_z(FIRST_BACK_OFF - BACK_OFF, self.slow_speed)

    def _level(self):
        try:
            with open(self.adjust_file) as f:
                data = json.load(f)
            up = [float(data[name + '_adjustment']) for name in STEPPERS]
        except FileNotFoundError:
            return  # never calibrated: stock leaves it too
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.printer.lookup_object('gcode').respond_info(
                "Z is not levelled: can't read %s (%s)" % (self.adjust_file, e))
            return
        if not abs(up[0] - up[1]) <= MAX_ADJUST:
            self._fail("Z levelling of %g and %g mm is more than %g mm apart"
                       % (up[0], up[1], MAX_ADJUST))
        self.adjuster.adjust_steppers(up, self.slow_speed)
        self.toolhead.wait_moves()

    def _climb_by(self, dist):
        # The real height is not known yet, so only the distance matters
        self._set_z(self.top_position - dist)
        pos = self.toolhead.get_position()
        pos[2] = self.top_position
        homing.HomingMove(self.printer, self.endstops).homing_move(
            pos, self.quick_speed)

    def _climb(self):
        full = self.position_max - self.position_min
        if self.z_est is not None:
            try:
                self._climb_by(min(max(self.top_position - self.z_est, 0.)
                                   + MARGIN, full))
                return
            except self.printer.command_error as e:
                # The remembered Z can't be trusted, so don't use it again
                self._forget_z_pos()
                if any(self._pressed()):
                    # One side is at the top. The other one is not level with
                    # it, or its switch doesn't work.
                    self._fail("Z top switches not found: %s. Only one side"
                               " is at the top. Check both top switches by"
                               " hand before homing again: the next climb can"
                               " use the full travel." % (e,))
            # With the motors off the gantry can be moved by hand
            self.printer.lookup_object('gcode').respond_info(
                "Z was moved by hand. Looking for the top switches.")
        try:
            self._climb_by(full)
        except self.printer.command_error as e:
            self._fail("Z top switches not found: %s." % (e,))

    def _find_top(self):
        toolhead = self.toolhead
        toolhead.wait_moves()
        if self.z_known:
            self.z_known = False
            self._write_z_pos(toolhead.get_position()[2])
        if any(self._pressed()):
            if self.z_est is None or self.z_est < MIN_ROOM:
                self._fail("A Z top switch is already pressed. If the gantry"
                           " is not at the top, the switch is stuck")
            self._set_z(self.top_position)
            self._move_z(-BACK_OFF, self.slow_speed)
            if any(self._pressed()):
                self._fail("A Z top switch is stuck: still pressed after"
                           " moving down by %g mm" % (BACK_OFF,))
            # It let go, so this was the top, whatever was remembered
            self._write_z_pos(self.top_position - BACK_OFF)
        self._climb()
        for _ in range(self.retries + 1):
            self._back_off()
            self._move_z(LIFT, self.slow_speed)
            self._write_z_pos(self.top_position - BACK_OFF + LIFT)
            flag, delta = self._query_up()
            if flag != FLAG_DONE:
                self._fail("The board did not find both Z top switches"
                           " (z_align flag=%s)" % (flag,))
            if abs(delta) <= self.retry_tolerance:
                break
        else:
            self._fail("Z top switches are %s steps apart (limit %s)"
                       % (delta, self.retry_tolerance))
        # The board moved Z outside Klipper, so set Klipper's Z (as stock
        # does with SET_KINEMATIC_POSITION)
        self._back_off()
        self._level()
        self._write_z_pos(self.top_position - BACK_OFF)
        self.z_known = True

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
        else:
            pos = self.toolhead.get_position()
            pos[2] = self.top_position
            self.toolhead.set_position(pos, homing_axes='z')
        self.from_top = True

    def cmd_HI_HOME_Z_UP(self, gcmd):
        "Home Z to the two switches at the top of the frame"
        self.home_up()

    def cmd_HI_PROBE_Z_ZERO(self, gcmd):
        "Touch the bed here and make that Z 0"
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        if 'z' not in toolhead.get_status(curtime)['homed_axes']:
            raise gcmd.error("Run HI_HOME_Z_UP first")
        if not self.get_status(curtime)['calibrated']:
            raise gcmd.error("Calibrate the Z top switches first (steps in"
                             " printer.cfg)")
        result = probe.run_single_probe(self.printer.lookup_object('probe'),
                                        gcmd)
        pos = toolhead.get_position()
        pos[2] -= result.bed_z
        toolhead.set_position(pos, homing_axes='z')
        if self.from_top:
            self.bed_shift = 0.
        self.bed_shift += result.bed_z
        self.from_top = False
        self.touch_temp = self.printer.lookup_object('extruder').get_status(
            curtime)['temperature']
        gcmd.respond_info("Z was %.3f mm off" % (result.bed_z,))

    def cmd_HI_Z_NOZZLE_TEMP(self, gcmd):
        "The nozzle is at TEMP now, not as at the touch: correct Z for it"
        temp = gcmd.get_float('TEMP', minval=0.)
        if self.touch_temp is None:
            return
        # A longer nozzle hangs lower than Klipper thinks. Not done with
        # SET_GCODE_OFFSET, so Z_OFFSET_APPLY_PROBE only saves the user's part.
        toolhead = self.printer.lookup_object('toolhead')
        pos = toolhead.get_position()
        pos[2] -= (temp - self.touch_temp) * NOZZLE_GROWTH
        toolhead.set_position(pos, homing_axes='z')
        self.touch_temp = temp

    def bed_to_top(self):
        # Measured by the last HI_PROBE_Z_ZERO
        return self.top_position - self.bed_shift

    def cmd_HI_Z_TOP_FIND(self, gcmd):
        "Feel for the bed here and save the height of the top switches"
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        homed = toolhead.get_status(curtime)['homed_axes']
        if 'x' not in homed or 'y' not in homed:
            raise gcmd.error("Run G28 X Y first, then move the nozzle over"
                             " the middle of the bed")
        if not self.calibrated and self.stock_top is None:
            raise gcmd.error("Stock's own height was not found, so this can't"
                             " feel for the bed. Use HI_Z_TOP_CALIBRATE")
        if not self.from_top:
            self.home_up()
        toolhead.manual_move([None, None, FIND_ABOVE], self.quick_speed)
        gcode = self.printer.lookup_object('gcode')
        result = probe.run_single_probe(
            self.printer.lookup_object('probe'),
            gcode.create_gcode_command('PROBE', 'PROBE', {
                'SAMPLES': '3', 'LOWEST': str(-FIND_BELOW)}))
        toolhead.manual_move([None, None, FIND_ABOVE], self.slow_speed)
        self._save_top(gcmd, result.bed_z)

    def cmd_HI_Z_TOP_CALIBRATE(self, gcmd):
        "Nozzle touches the bed now: save the height of the top switches"
        if not self.from_top:
            raise gcmd.error("Run HI_HOME_Z_UP first, then lower the nozzle"
                             " with G1 Z moves until it touches the bed."
                             " Don't turn the motors off or move Z by hand")
        z = self.printer.lookup_object('toolhead').get_position()[2]
        if z < self.position_min + .01:
            raise gcmd.error("Z is at its lowest limit, so the nozzle may not"
                             " touch the bed. Nothing was saved")
        self._save_top(gcmd, z)

    def _save_top(self, gcmd, z):
        top = self.top_position - z
        if not 290. <= top <= self.position_max:
            raise gcmd.error("Z is %.2f, so the top switches would be at %.2f."
                             " Expected 290 to %g"
                             % (z, top, self.position_max))
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'top_position', "%.3f" % (top,))
        gcmd.respond_info("Top switches are %.3f mm above the bed (was %.3f)."
                          " Run SAVE_CONFIG to keep it."
                          % (top, self.top_position))

    def get_status(self, eventtime):
        return {'top_position': self.top_position,
                'touch_temp': self.touch_temp,
                'calibrated': self.calibrated or self.file_check}


def load_config(config):
    return HiZAlign(config)
