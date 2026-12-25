# Homes the Creality Hi's Z to the two switches at the top of the frame
#
# The board does the lifting, not Klipper: Creality's own z_align_up
# commands on the main board (the Hi's real board list, formats below).
# Each motor steps up on the board until its switch reads triggered
# filter_cnt times in a row, for at most risingDist steps per call, then
# the board answers z_align_status. Flag 1 means both switches were
# found. Any other flag is a failure (owner's decision, 2026-12-25), so
# a dead switch can only move its side by the last call's risingDist.
#
# Moving up is the only safe direction while Z is unknown. The approach
# runs in small board calls, checking the switches between them, and
# stops after a budgeted travel (see _find_top). The nozzle probe then
# gives the exact zero.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import os

from . import probe

BACK_OFF = 3.
STEPPERS = ('stepper_z', 'stepper_z1')
STATUS_FORMAT = "z_align_status oid=%c flag=%i deltaError1=%i"
QUERY_FORMAT = ("query_z_align_up oid=%c enable=%c quickSpeed=%u"
                " slowSpeed=%u risingDist=%u filterCnt=%c")
# Saved Z position, next to printer.cfg. Stock keeps the same idea in
# its record_z_pos (Hi log); the format here is our own: one float.
MEMORY_NAME = 'hi_z_last.dat'


def steps_for_mm(dist_mm, steps_per_mm):
    return max(1, int(round(dist_mm * steps_per_mm)))


def ticks_for_speed(speed_mm_s, steps_per_mm, clock_freq):
    # Board ticks per step, as in the Hi log: 20 mm/s at 800 steps/mm
    # and a 120 MHz board clock is 7500 ticks (5 mm/s: 30000).
    return max(1, int(round(clock_freq / (speed_mm_s * steps_per_mm))))


def _pin_parts(spec):
    """Split '[!]mcu:pin' into (mcu_name, bare_pin)."""
    s = spec.strip()
    while s and s[0] in '!^~':
        s = s[1:]
    if ':' in s:
        name, bare = s.split(':', 1)
        return name.strip(), bare.strip()
    return 'mcu', s


class HiZAlign:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.config = config
        self.name = config.get_name()
        # Pins and speeds: Hi file, [z_align]
        pins = (config.get('endstop_pin_z', 'PB15'),
                config.get('endstop_pin_z1', 'PB14'))
        self.quick_speed = config.getfloat('quick_speed', 20., above=0.)
        self.slow_speed = config.getfloat('slow_speed', 5., above=0.)
        self.safe_rising_dist = config.getfloat(
            'safe_rising_dist', 15., above=0.)
        self.filter_cnt = config.getint('filter_cnt', 10,
                                        minval=1, maxval=127)
        self.timeout = config.getfloat('timeout', 30., above=0.)
        self.retries = config.getint('retries', 7, minval=0, maxval=20)
        # Hi file: retry_tolerance is in steps (10 steps of 0.00125 mm)
        self.retry_tolerance = config.getint('retry_tolerance', 10,
                                             minval=0)
        self.zd_up = config.getint('zd_up', 0, minval=0, maxval=1)
        self.zes_untrig = config.getint('zes_untrig', 0,
                                        minval=0, maxval=1)
        # Our choice, not Hi values: how far one approach call may move,
        # and the last stretch after a switch triggers. The approach
        # step bounds how far past its switch a dead side can be driven
        # before the host checks the switches; the level distance
        # bounds the dead side's overrun in the final call.
        self.approach_step = config.getfloat('approach_step', 1.,
                                             above=0.)
        self.level_dist = config.getfloat('level_dist', 0.5, above=0.)
        if self.approach_step > self.safe_rising_dist:
            raise config.error(
                "hi_z_align: approach_step %.3f is more than"
                " safe_rising_dist %.3f; one board call may not move"
                " more than that" % (self.approach_step,
                                    self.safe_rising_dist))
        if self.level_dist > self.safe_rising_dist:
            raise config.error(
                "hi_z_align: level_dist %.3f is more than"
                " safe_rising_dist %.3f" % (self.level_dist,
                                            self.safe_rising_dist))
        # Nozzle height above the bed at the switches. 305 is what the Hi's
        # own homing macro assumes. Differs per printer: calibrate it.
        self.top_position = config.getfloat('top_position', 305.,
                                            minval=290., maxval=320.)
        # Z steps per mm, from [stepper_z] (Hi file values in printer.cfg)
        self.steps_per_mm = self._section_steps_per_mm('stepper_z')
        if abs(self._section_steps_per_mm('stepper_z1')
               - self.steps_per_mm) > 1e-9:
            raise config.error(
                "hi_z_align: stepper_z and stepper_z1 must have the"
                " same steps per mm for board-side homing")
        self.position_min_z = config.getsection(
            'stepper_z').getfloat('position_min', -5.)
        # Step/dir pins for the board's _add lines, from the Hi file
        # [stepper_z] / [stepper_z1] sections.
        self.motor_pins = []
        for sec_name in STEPPERS:
            sec = config.getsection(sec_name)
            self.motor_pins.append((sec.get('step_pin'),
                                    sec.get('dir_pin')))
        # Klipper's file check mode: there are no switches and no board
        # answers, so HI_HOME_Z_UP only sets the position.
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.from_top = False
        self.toolhead = None
        self._query_cmd = None
        self._quick_ticks = self._slow_ticks = None
        self._completion = None
        self._remembered = None
        ppins = self.printer.lookup_object('pins')
        query = self.printer.load_object(config, 'query_endstops')
        self.endstops = []
        for name, pin in zip(STEPPERS, pins):
            endstop = ppins.setup_pin('endstop', pin)
            query.register_endstop(endstop, 'top_' + name[8:])
            self.endstops.append((endstop, name))
        self.mcu = self.endstops[0][0].get_mcu()
        if self.endstops[1][0].get_mcu() is not self.mcu:
            raise config.error("hi_z_align: both switches must be on one mcu")
        self._check_pins_on_mcu(pins)
        self.oid = self.mcu.create_oid()
        self.mcu.register_config_callback(self._build_config)
        self.mcu.register_serial_response(self._handle_status,
                                          STATUS_FORMAT, self.oid)
        self._memory_path = self._find_memory_path()
        self._remembered = self._read_remembered()
        self.printer.register_event_handler('klippy:mcu_identify',
                                            self._attach_steppers)
        self.printer.register_event_handler('klippy:shutdown',
                                            self._handle_shutdown)
        gcode = self.printer.lookup_object('gcode')
        for name in ('HI_HOME_Z_UP', 'HI_PROBE_Z_ZERO',
                     'HI_Z_TOP_CALIBRATE', 'HI_Z_REMEMBER'):
            func = getattr(self, 'cmd_' + name)
            gcode.register_command(name, func, desc=func.__doc__)

    def _section_steps_per_mm(self, sec_name):
        sec = self.config.getsection(sec_name)
        rotation = sec.getfloat('rotation_distance', 40.)
        microsteps = sec.getfloat('microsteps', 16.)
        full_steps = sec.getfloat('full_steps_per_rotation', 200.)
        return full_steps * microsteps / rotation

    def _check_pins_on_mcu(self, endpins):
        # The board's _add lines name bare pins; they must all be on the
        # switches' board (Hi file: everything here is on 'mcu').
        mcu_name = _pin_parts(endpins[0])[0]
        specs = [p for pair in self.motor_pins for p in pair]
        specs += list(endpins)
        for spec in specs:
            name, _bare = _pin_parts(spec)
            if name != mcu_name:
                raise self.config.error(
                    "hi_z_align: pin %r is not on %s, but board-side Z"
                    " homing needs every pin on one mcu"
                    % (spec, mcu_name))
        self._mcu_name = mcu_name
        self._endstop_pins = [_pin_parts(p)[1] for p in endpins]
        self._motor_bare_pins = [(_pin_parts(s)[1], _pin_parts(d)[1])
                                 for s, d in self.motor_pins]

    def _find_memory_path(self):
        config_file = self.printer.get_start_args().get('config_file')
        if not config_file:
            return None
        folder = os.path.dirname(os.path.abspath(config_file))
        return os.path.join(folder, MEMORY_NAME)

    def _build_config(self):
        clock_freq = self.mcu.get_constant_float('CLOCK_FREQ')
        self._quick_ticks = ticks_for_speed(
            self.quick_speed, self.steps_per_mm, clock_freq)
        self._slow_ticks = ticks_for_speed(
            self.slow_speed, self.steps_per_mm, clock_freq)
        self._query_cmd = self.mcu.lookup_command(QUERY_FORMAT)
        self.mcu.add_config_cmd(
            "config_z_align_up oid=%d" % (self.oid,))
        for indx, ((step_pin, dir_pin), end_pin) in enumerate(
                zip(self._motor_bare_pins, self._endstop_pins)):
            self.mcu.add_config_cmd(
                "config_z_align_up_add oid=%d z_indx=%d zs_pin=%s"
                " zd_pin=%s zd_up=%d zes_pin=%s zes_untrig=%d"
                % (self.oid, indx, step_pin, dir_pin, self.zd_up,
                   end_pin, self.zes_untrig))

    def _attach_steppers(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        names = {s.get_name() for s in kin.get_steppers()}
        for name in STEPPERS:
            if name not in names:
                raise self.printer.config_error("hi_z_align needs [%s]"
                                                % (name,))

    def _handle_status(self, params):
        # Runs in the serial reader thread. Flag 0 is "running" (Hi
        # log); the first reply with any other flag ends the call.
        if params.get('flag', 0) == 0:
            return
        completion = self._completion
        if completion is not None:
            self.printer.get_reactor().async_complete(completion, params)

    def _board_call(self, dist_mm):
        """One query_z_align_up call. Returns (flag, deltaError1)."""
        if dist_mm > self.safe_rising_dist + 1e-9:
            raise self.printer.command_error(
                "hi_z_align internal error: %.3f mm is more than"
                " safe_rising_dist %.3f mm" % (dist_mm,
                                               self.safe_rising_dist))
        if self._query_cmd is None:
            raise self.printer.command_error(
                "hi_z_align: board commands are not built yet")
        if self._quick_ticks is None:
            raise self.printer.command_error(
                "hi_z_align: board clock is not known yet")
        reactor = self.printer.get_reactor()
        self._completion = reactor.completion()
        steps = steps_for_mm(dist_mm, self.steps_per_mm)
        params = [self.oid, 1, self._quick_ticks, self._slow_ticks,
                  steps, self.filter_cnt]
        try:
            self._query_cmd.send(params)
            result = self._completion.wait(reactor.monotonic()
                                           + self.timeout)
        finally:
            self._completion = None
        if result is None:
            # Tell the board to stop, then fail. The motors are turned
            # off by home_up's error path.
            try:
                self._query_cmd.send([self.oid, 0, self._quick_ticks,
                                      self._slow_ticks, steps,
                                      self.filter_cnt])
            except Exception:
                logging.exception("hi_z_align: could not stop the board")
            raise self.printer.command_error(
                "Z top switches did not answer within %.0f s"
                " (board-side homing timed out)" % (self.timeout,))
        return int(result.get('flag', 0)), int(result.get('deltaError1', 0))

    def _board_level(self):
        # The last stretch: one side is already at its switch. The other
        # side only gets level_dist to find its switch, so a dead switch
        # overruns by at most that far past the switch point.
        for _attempt in range(self.retries + 1):
            flag, delta = self._board_call(self.level_dist)
            if flag != 1:
                raise self.printer.command_error(
                    "Only one Z top switch works, or the gantry is more"
                    " than %.2f mm out of level at the top (board flag"
                    " %d): check both top switches (PB15/PB14) with"
                    " QUERY_ENDSTOPS"
                    % (self.level_dist, flag))
            if abs(delta) <= self.retry_tolerance:
                return
            logging.info("hi_z_align: Z sides %.3f mm apart at the"
                         " switches, leveling again" % (
                             abs(delta) / self.steps_per_mm,))
        raise self.printer.command_error(
            "Z top switches found, but the gantry is still out of level"
            " after %d retries" % (self.retries,))

    def _pressed(self):
        print_time = self.toolhead.get_last_move_time()
        return [bool(endstop.query_endstop(print_time))
                for endstop, name in self.endstops]

    def _read_remembered(self):
        path = self._memory_path
        if path is None or not os.path.exists(path):
            return None
        try:
            with open(path) as f:
                value = float(f.readline().strip())
        except (IOError, OSError, ValueError):
            logging.warning("hi_z_align: cannot read remembered Z from"
                            " %s, ignoring it" % (path,))
            return None
        if not self.position_min_z - 1e-9 <= value <= \
                self.top_position + 1e-9:
            logging.warning("hi_z_align: remembered Z %.3f is outside"
                            " %.3f..%.3f, ignoring it" % (
                                value, self.position_min_z,
                                self.top_position))
            return None
        return value

    def _save_remembered(self, z=None):
        if z is None:
            toolhead = self.printer.lookup_object('toolhead')
            curtime = self.printer.get_reactor().monotonic()
            if 'z' not in toolhead.get_status(curtime)['homed_axes']:
                return
            z = toolhead.get_position()[2]
        if self.file_check or self._memory_path is None:
            return
        self._remembered = z
        tmp_path = self._memory_path + '.tmp'
        try:
            with open(tmp_path, 'w') as f:
                f.write("%.3f\n" % (z,))
            os.rename(tmp_path, self._memory_path)
        except (IOError, OSError):
            logging.warning("hi_z_align: cannot save Z %.3f to %s" % (
                z, self._memory_path))

    def _handle_shutdown(self):
        try:
            self._save_remembered()
        except Exception:
            logging.exception("hi_z_align: cannot save Z at shutdown")

    def _enable_z_motors(self):
        # The board steps the motors itself, so Klipper must have them
        # enabled (stock enables stepper_z/z1 by hand before UP_SAFE_Z,
        # Hi log).
        try:
            enable = self.printer.lookup_object('stepper_enable')
        except self.printer.config_error:
            enable = self.printer.load_object(self.config, 'stepper_enable')
        enable.set_motors_enable(list(STEPPERS), True)

    def home_up(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        self.from_top = False
        if not self.file_check:
            try:
                self._find_top()
                # Sit at the assumed top, back off, and check that both
                # switches let go. A stuck switch still reads pressed
                # here even though the board reported it found.
                pos = self.toolhead.get_position()
                pos[2] = self.top_position
                self.toolhead.set_position(pos, homing_axes='z')
                self.toolhead.manual_move(
                    [None, None, self.top_position - BACK_OFF],
                    self.quick_speed)
                self.toolhead.wait_moves()
                if any(self._pressed()):
                    raise self.printer.command_error(
                        "A Z top switch is stuck: still pressed after"
                        " moving down from the top")
            except self.printer.command_error:
                # The height is not known: make sure nothing uses it
                self.printer.lookup_object('stepper_enable').motor_off()
                raise
        else:
            pos = self.toolhead.get_position()
            pos[2] = self.top_position
            self.toolhead.set_position(pos, homing_axes='z')
            self.toolhead.manual_move(
                [None, None, self.top_position - BACK_OFF],
                self.quick_speed)
            self.toolhead.wait_moves()
        self.from_top = True
        self._save_remembered()

    def _find_top(self):
        self._enable_z_motors()
        if any(self._pressed()):
            # One side is already at its switch (or a switch is stuck).
            # Only the short leveling call may run from here.
            self._board_level()
            return
        remembered = self._read_remembered()
        self._remembered = remembered
        if remembered is not None:
            # The gantry was last parked at the remembered height and
            # has not moved while off (leadscrews hold it). Only that
            # far may be travelled: two dead switches then stop at the
            # top switch point instead of driving past it into the
            # frame, and a gantry lowered by hand while off simply
            # fails this homing safely.
            budget = self.top_position - remembered
        else:
            # First homing ever (or no memory file): the gantry can be
            # anywhere, so allow the full travel from the bed. Two dead
            # switches can still drive into the frame on this first
            # homing; check both switches by hand before it (see the
            # config comments).
            budget = self.top_position - self.position_min_z
        budget = max(budget, self.approach_step)
        logging.info("hi_z_align: approaching the top switches in"
                     " %.2f mm board calls, budget %.1f mm%s" % (
                         self.approach_step, budget,
                         "" if remembered is None else
                         " (remembered Z %.2f)" % (remembered,)))
        traveled = 0.
        while traveled < budget - 1e-9:
            step = min(self.approach_step, budget - traveled,
                       self.safe_rising_dist)
            flag, delta = self._board_call(step)
            traveled += step
            if flag == 1:
                if abs(delta) > self.retry_tolerance:
                    logging.info("hi_z_align: Z sides %.3f mm apart at"
                                 " the switches" % (
                                     abs(delta) / self.steps_per_mm,))
                return
            if any(self._pressed()):
                self._board_level()
                return
        remembered_text = ("" if remembered is None
                           else "%.2f " % (remembered,))
        raise self.printer.command_error(
            "No Z top switch triggered after %.1f mm of lifting:"
            " both top switches may be dead, or the gantry is lower"
            " than the remembered Z %s. Raise the gantry by hand"
            " near the top and home again" % (traveled,
                                              remembered_text))

    def cmd_HI_HOME_Z_UP(self, gcmd):
        "Home Z to the two switches at the top of the frame"
        self.home_up()

    def cmd_HI_Z_REMEMBER(self, gcmd):
        "Save the current Z height for the next startup's Z homing"
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        if 'z' not in toolhead.get_status(curtime)['homed_axes']:
            logging.info("hi_z_align: Z not homed, nothing to remember")
            return
        self._save_remembered()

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
        self._save_remembered()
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
        return {'top_position': self.top_position,
                'remembered_z': self._remembered}


def load_config(config):
    return HiZAlign(config)
