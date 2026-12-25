# Homes the Creality Hi's Z to the two switches at the top of the frame
# with Creality's own board-side z_align commands (Hi file [z_align], Hi log).
#
# The board steps both Z motors itself, up to risingDist steps per command
# (Hi log: 12000 steps = 15 mm, the Hi file's safe_rising_dist). A command
# that comes back without both switches stops immediately with the Z motors
# off, so a dead switch can't drive the frame into the gantry. For the last
# stretch risingDist is shrunk to 0.9 mm, so one dead switch can only overrun
# by that much even when the other side has reached the top.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import logging
import os

import mcu
from . import probe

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
# ASSUMED (no Hi data): flag=2 when a motor used up risingDist. Any flag
# other than 1 is treated as a failure.
FLAG_RUNNING, FLAG_DONE = 0, 1
# Hi log: risingDist=12000 steps = 15 mm at 32 microsteps, 200 full steps/rev
FULL_STEPS_PER_REV = 200
STEPPERS = ('stepper_z', 'stepper_z1')
# The Hi's board command moves at most 15 mm; use much smaller steps near the
# top so one dead switch cannot overrun the frame (fake allows 1 mm past 310).
# The board needs filterCnt polls after reaching a switch to report FLAG_DONE,
# so the last command also leaves that many steps of headroom.
FINAL_RISING_DIST = 0.9
FILTER_HEADROOM = 2
BACK_OFF = 3.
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
        # Nozzle height above the bed at the switches. 305 is what the Hi's
        # own homing macro assumes. Differs per printer: calibrate it.
        self.top_position = config.getfloat('top_position', 305.,
                                            minval=290., maxval=320.)
        # Stock's toolhead.record_z_pos: where Z was left while unhomed
        z_cfg = config.getsection('stepper_z')
        self.step_dist = (z_cfg.getfloat('rotation_distance')
                          / (FULL_STEPS_PER_REV
                             * z_cfg.getfloat('microsteps')))
        self.z_pos_file = config.get('z_pos_file',
                                     '/mnt/UDISK/printer_data/config/'
                                     'hi_z_pos.json')
        self.z_est = self._read_z_pos()
        # Klipper's file check mode: there are no switches or board steps
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.from_top = False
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
        self.printer.register_event_handler('toolhead:set_position',
                                            self._record_toolhead_z)
        self.printer.register_event_handler('toolhead:manual_move',
                                            self._record_toolhead_z)
        reactor = self.printer.get_reactor()
        reactor.register_timer(self._record_timer, reactor.NOW)
        gcode = self.printer.lookup_object('gcode')
        for name in ('HI_HOME_Z_UP', 'HI_PROBE_Z_ZERO',
                     'HI_Z_TOP_CALIBRATE'):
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
        self.safe_steps = int(self.safe_rising_dist / self.step_dist)
        self.final_steps = max(int(FINAL_RISING_DIST / self.step_dist), 1)
        self.headroom = self.filter_cnt + FILTER_HEADROOM

    def _attach_steppers(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        steppers = {s.get_name(): s for s in kin.get_steppers()}
        for endstop, name in self.endstops:
            if name not in steppers:
                raise self.printer.config_error("hi_z_align needs [%s]"
                                                % (name,))
            endstop.add_stepper(steppers[name])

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

    def _record_toolhead_z(self, eventtime=None):
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        if 'z' not in toolhead.get_status(curtime)['homed_axes']:
            return
        z = toolhead.get_position()[2]
        if self.z_est is None or abs(z - self.z_est) >= 1.:
            self._write_z_pos(z)

    def _record_timer(self, eventtime):
        try:
            self._record_toolhead_z(eventtime)
        except Exception as e:
            logging.warning("hi_z_align: Z position record failed: %s", e)
        return eventtime + Z_RECORD_INTERVAL

    # ---- board-side Z homing
    def _handle_status(self, params):
        self._status = params

    def _query_up(self, rising_steps):
        reactor = self.printer.get_reactor()
        self._status = None
        self._query_cmd.send([self.oid, 1, self.quick_ticks,
                              self.slow_ticks, rising_steps, self.filter_cnt])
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

    def _find_top(self):
        toolhead = self.toolhead
        enable = self.printer.lookup_object('stepper_enable')
        toolhead.wait_moves()
        enable.set_motors_enable(list(STEPPERS), True)
        curtime = self.printer.get_reactor().monotonic()
        if 'z' in toolhead.get_status(curtime)['homed_axes']:
            z_est = toolhead.get_position()[2]
        elif self.z_est is not None:
            z_est = self.z_est
        else:
            # No remembered Z (first start after install): assume Z is near
            # the top and use only short steps. Slow, but safe from any start.
            logging.warning("hi_z_align: no remembered Z; using short steps")
            z_est = max(self.top_position - self.safe_rising_dist, 0.)
        z_est = max(z_est, 0.)
        while True:
            remaining = self.top_position - z_est
            if remaining <= 0.:
                # The board never reported both switches. Check the two
                # switches directly: one pressed means one side is dead.
                pressed = self._pressed()
                if any(pressed) and not all(pressed):
                    dead = [self.endstops[i][1] for i, p in enumerate(pressed)
                            if not p]
                    self._fail("Only one Z top switch works (%s did not"
                               " trigger)" % (', '.join(dead),))
                self._fail("Z top switches did not trigger (already at %g mm)"
                           % (z_est,))
            remaining_steps = max(int(remaining / self.step_dist), 1)
            # Switch to short steps 3 mm before the last full 15 mm command,
            # so a slightly stale remembered Z still starts short steps early.
            if remaining_steps > self.safe_steps + int(3. / self.step_dist):
                steps = self.safe_steps
            else:
                # Last stretch: enough steps to reach the switch plus the
                # board's filterCnt polls, but at most FINAL_RISING_DIST so
                # a dead side cannot drive past the top.
                steps = min(remaining_steps + self.headroom,
                            self.final_steps)
            flag, delta = self._query_up(steps)
            if flag != FLAG_DONE:
                if delta not in (0, None):
                    self._fail("Only one Z top switch works, or the gantry is"
                               " out of level (z_align deltaError1=%s)"
                               % (delta,))
                # Neither side found a switch: both stepped to risingDist.
                z_est += steps * self.step_dist
                self._write_z_pos(z_est)
                continue
            # Both switches found. If the two sides are uneven, retry a few
            # times as stock does before giving up.
            for _ in range(self.retries):
                if abs(delta) <= self.retry_tolerance:
                    break
                flag, delta = self._query_up(self.final_steps)
                if flag != FLAG_DONE:
                    self._fail("Z top switch failed while levelling"
                               " (z_align flag=%s)" % (flag,))
            if abs(delta) > self.retry_tolerance:
                self._fail("Z top switches are %s steps apart (limit %s)"
                           % (delta, self.retry_tolerance))
            break
        # The board stepped Z outside Klipper; reset Klipper's Z position
        # (as stock does with SET_KINEMATIC_POSITION) so the step counters
        # agree with the real position.
        self._set_z(self.top_position)
        self.toolhead.manual_move([None, None, self.top_position - BACK_OFF],
                                  self.slow_speed)
        self.toolhead.wait_moves()
        if any(self._pressed()):
            self._fail("A Z top switch is stuck: still pressed after moving"
                       " down by %g mm" % (BACK_OFF,))
        self._write_z_pos(self.top_position - BACK_OFF)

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
