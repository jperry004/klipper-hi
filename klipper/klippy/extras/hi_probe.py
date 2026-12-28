# Creality Hi nozzle probe support for klipper-hi.
#
# This file is part of klipper-hi and is distributed under the terms of the
# GNU GPLv3 license.
#
# Structure adapted from Klipper's extras/probe.py:
#   Copyright (C) 2017-2026 Kevin O'Connor <kevin@koconnor.net>
# and from K2-OpenKlipper extras/prtouch_mainline.py and
# extras/prtouch_open/endstop.py (commit 97d9eca):
#   Copyright (C) 2026 Grant Harkness <grantharkness0013@gmail.com>
# Both are distributed under the GNU GPLv3 license.
#
# The Hi probe is a nozzle pressure sensor on nozzle_mcu (PB13/PB14) whose
# trigger output is wired through nozzle_mcu:PA15 to the main MCU's !PC7.
# Probing must start the nozzle_mcu pressure sampling and step capture before
# moving; the MCU then drives PA15 and Klipper's PC7 endstop stops the move
# through trsync. The X home switch (nozzle_mcu PB0) also passes through those
# pins, so homing X and probing take turns: the shared PA15/PC7 pins are taken
# from hi_io_remap for the duration of a probe session (INTERFACES.md).
#
# Config keys actually used (no ignored keys):
#   step_swap_pin, pres_swap_pin, pres_cs0_pin, pres_tri_hold
#       Hi config [prtouch_v3] values (hi_data/config/printer.cfg).
#   z_offset, speed, lift_speed, samples, sample_retract_dist,
#   samples_result, samples_tolerance, samples_tolerance_retries
#       Standard Klipper probe keys; Hi config sets z_offset=0, speed=5,
#       samples=1, samples_result=median, samples_tolerance=0.5,
#       samples_tolerance_retries=5.
#       hi_probe refuses samples < 2 or samples_tolerance > 0.1 (see
#       MIN_SAMPLES), so the Hi's samples/tolerance can't be copied as is.
#   max_trigger_z
#       Absolute Z above which a trigger is an early reading. 0.75 mm is the
#       K2 prtouch_mainline.py probe_arm_below_z default (K2 value; needs a
#       Hi measurement to confirm).
#   probe_minimum_z
#       Lowest Z a probe may command when the sensor does not trigger.
#       -0.60 mm is the K2 prtouch_mainline.py probe_minimum_z default (K2
#       value; bounds the Hi's position_min=-5).
#   max_probe_travel
#       Maximum descent below the starting Z for a normal (non-G28) probe.
#       10 mm is K2 prtouch max_dis_bef_g28 default (K2 value).
#   hotend_fan, hotend_fan_speed
#       The nozzle's heater_fan runs at this speed while probing. 0.65 is the
#       Hi config's prth_min_fans.
#   pres_cfg_regs, pres_tri_fter, pres_ded_tkms, pres_release_timeout
#       K2 prtouch_open defaults (not in the Hi config yet).
# Unsupported Hi [prtouch_v3] keys (prth_dbg_ippt, prth_msg_show,
# prth_tmp_comp, prth_max_chps) are deliberately not read;
# remove them from the [hi_probe] section rather than having them ignored.

import logging

from . import manual_probe
from . import probe as probe_helpers
from . import hi_probe_mcu as mcu_proto

# INTERFACES.md: the name hi_probe holds the shared pins under.
REMAP_NAME = 'hi_probe'
# Hi config [prtouch_v3] values (hi_data/config/printer.cfg).
HI_DEFAULTS = {
    'step_swap_pin': '!PC7',
    'pres_swap_pin': 'nozzle_mcu:PA15',
    'pres_cs0_pin': 'nozzle_mcu:PB13, nozzle_mcu:PB14',
    'pres_tri_hold': '4000, 10000, 500',
}
# K2 prtouch_open sample period / defaults (not measured on a Hi yet).
SAMPLE_PERIOD = 0.00078125             # 0.78125 ms, K2 prtouch_open
DEFAULT_CFG_REGS = 60                  # K2 prtouch_open cfg.py
DEFAULT_TRI_FTER = (5.0, 1.0, 0.8)     # K2 prtouch_open cfg.py
DEFAULT_DEAD_TKMS = 128.0              # K2 prtouch_open cfg.py
DEFAULT_RELEASE_TIMEOUT = 0.25         # K2 prtouch_open cfg.py
# K2 prtouch_mainline.py defaults (K2 values).
DEFAULT_MAX_TRIGGER_Z = 0.75
DEFAULT_PROBE_MINIMUM_Z = -0.60
# K2 prtouch cfg.py max_dis_bef_g28 default (K2 value).
DEFAULT_MAX_PROBE_TRAVEL = 10.0
# Not a Hi value: the least checking that stops an uneven nozzle reading.
# The Hi's own samples=1 / samples_tolerance=0.5 accept touches 0.4 mm off
# (fake Hi probe_uneven); samples=2 with Klipper's default
# samples_tolerance=0.1 stops them on the fake.
MIN_SAMPLES = 2
MAX_SAMPLES_TOLERANCE = 0.1
# The sensor reacts to a change in load. If it starts while the nozzle still
# rests on the bed, lifting off reads as the next touch (real Hi).
# So let the nozzle hang still first, and start again if it reads early.
SETTLE_TIME = 0.15
ARM_TRIES = 3
# With a hot nozzle the sensor sometimes feels a touch in the air, just as the
# nozzle starts down again (real Hi: 2 of 13). Stock then feels
# again (its ZHOME), so do the same, after a longer wait. Something really
# lying on the bed is there every time.
EARLY_TRIES = 10
EARLY_WAIT = 1.


class _ProbeSessionGuard:
    """Wrap a probe session so a failed probe always releases the pins."""

    def __init__(self, session, release_cb):
        self._session = session
        self._release_cb = release_cb

    def run_probe(self, gcmd):
        try:
            self._session.run_probe(gcmd)
        except Exception:
            self._release_cb()
            raise

    def pull_probed_results(self):
        return self._session.pull_probed_results()

    def end_probe_session(self):
        try:
            self._session.end_probe_session()
        finally:
            self._release_cb()


def _parse_pin_mcu(pin_spec):
    """Split '[!]mcu:pin' into (mcu_name, bare_pin)."""
    s = pin_spec.strip()
    while s and s[0] in '!^~':
        s = s[1:]
    if ':' in s:
        mcu_name, bare = s.split(':', 1)
        return mcu_name.strip(), bare.strip()
    return 'mcu', s.strip()


class HiProbeEndstopWrapper:
    """Pressure-sensor probe endstop wrapper for the Creality Hi."""

    def __init__(self, config, probe_offsets, param_helper):
        self.printer = config.get_printer()
        # INTERFACES.md / load order: load hi_io_remap even if its section is
        # later in printer.cfg.
        self.remap = self.printer.load_object(config, 'hi_io_remap')
        # Hi config [stepper_z] homing_retract_dist: 5.0 (hi_data).
        self.homing_retract_dist = config.getsection('stepper_z').getfloat(
            'homing_retract_dist', 5.)
        self.probe_offsets = probe_offsets
        self.param_helper = param_helper
        self.z_min_position = probe_helpers.lookup_minimum_z(config)
        # Safety limits (defaults from K2, see file header).
        self.max_trigger_z = config.getfloat(
            'max_trigger_z', DEFAULT_MAX_TRIGGER_Z)
        self.probe_minimum_z = config.getfloat(
            'probe_minimum_z', DEFAULT_PROBE_MINIMUM_Z,
            minval=-5., maxval=0.)
        self.max_probe_travel = config.getfloat(
            'max_probe_travel', DEFAULT_MAX_PROBE_TRAVEL, above=0.)
        self.release_timeout = config.getfloat(
            'pres_release_timeout', DEFAULT_RELEASE_TIMEOUT,
            minval=0.01, maxval=2.0)
        # Hi config [prtouch_v3] pin map.
        step_swap_pin = config.get(
            'step_swap_pin', HI_DEFAULTS['step_swap_pin'])
        pres_swap_pin = config.get(
            'pres_swap_pin', HI_DEFAULTS['pres_swap_pin'])
        cs_pins = config.get(
            'pres_cs0_pin', HI_DEFAULTS['pres_cs0_pin'])
        cs_list = [p.strip() for p in cs_pins.split(',') if p.strip()]
        if len(cs_list) < 2:
            raise config.error(
                "pres_cs0_pin must list CLK,SDO pins; got %r" % (cs_pins,))
        pres_mcu_name, self.pres_swp_pin = _parse_pin_mcu(pres_swap_pin)
        _, self.step_swp_pin = _parse_pin_mcu(step_swap_pin)
        clk_mcu, self.clk_pin = _parse_pin_mcu(cs_list[0])
        sdo_mcu, self.sdo_pin = _parse_pin_mcu(cs_list[1])
        if clk_mcu != pres_mcu_name or sdo_mcu != pres_mcu_name:
            raise config.error(
                "hi_probe: pres_swap_pin and pres_cs0_pin must be on the"
                " same nozzle MCU")
        # Hi config [prtouch_v3] pres_tri_hold: min, max, add.
        tri = config.get('pres_tri_hold', HI_DEFAULTS['pres_tri_hold'])
        tri_vals = [int(v.strip()) for v in tri.split(',') if v.strip()]
        if len(tri_vals) < 3:
            raise config.error(
                "pres_tri_hold must be 'min, max, add'; got %r" % (tri,))
        self.min_hold, self.max_hold, self.add_hold = tri_vals[:3]
        self.cfg_regs = config.getint(
            'pres_cfg_regs', DEFAULT_CFG_REGS, minval=0, maxval=255)
        fter = config.get(
            'pres_tri_fter', '%s, %s, %s' % DEFAULT_TRI_FTER)
        fter_vals = [float(v.strip()) for v in fter.split(',')
                     if v.strip()]
        if len(fter_vals) < 3:
            raise config.error(
                "pres_tri_fter must be 'tftr, hftr, lftr'; got %r" % (fter,))
        self.ned_tftr = int(fter_vals[0])
        self.ned_hftr = int(fter_vals[1])
        self.ned_lftr = int(round(fter_vals[2] * 1000.0))
        self.dead_samples = int(round(config.getfloat(
            'pres_ded_tkms', DEFAULT_DEAD_TKMS, minval=0.0, maxval=2000.0)))

        ppins = self.printer.lookup_object('pins')
        # Main-MCU endstop on the Hi's step_swap_pin (!PC7).
        self.mcu_endstop = ppins.setup_pin('endstop', step_swap_pin)
        self.query_endstop = self.mcu_endstop.query_endstop
        self.step_mcu = self.mcu_endstop.get_mcu()
        self.pres_mcu = self.printer.lookup_object(
            'mcu' if pres_mcu_name == 'mcu' else 'mcu ' + pres_mcu_name)
        # OIDs and command wrappers are built in the MCU config callbacks.
        self.pres_oid = self.pres_mcu.create_oid()
        self.step_oid = self.step_mcu.create_oid()
        self.pres = None
        self.step = None
        self._step_oids = (None, None, None)
        self.pres_mcu.register_config_callback(self._build_pres_config)
        self.step_mcu.register_config_callback(self._build_step_config)
        self.printer.register_event_handler(
            'klippy:mcu_identify', self._handle_mcu_identify)
        self.printer.register_event_handler(
            'gcode:command_error', self._handle_command_error)
        self.printer.register_event_handler(
            'klippy:shutdown', self._handle_shutdown)
        self._acquired = False
        self._streams_active = False
        self._results = []
        # Stock slows the nozzle fan while it feels for the bed. Hi config
        # [prtouch_v3] prth_min_fans
        self.hotend_fan = config.get('hotend_fan', None)
        self.hotend_fan_speed = config.getfloat('hotend_fan_speed', 0.65,
                                                above=0., maxval=1.)
        self._fan_was = None
        self._pre_force_z = None
        # Set while HI_Z_TOP_FIND feels for the bed
        self._lowest = None

    def _handle_mcu_identify(self):
        toolhead = self.printer.lookup_object('toolhead')
        kin = toolhead.get_kinematics()
        oids = {}
        for stepper in kin.get_steppers():
            # HomingMove only uses an endstop whose get_steppers() is not
            # empty; register every active Z stepper (Hi has Z and Z1).
            if stepper.is_active_axis('z'):
                self.mcu_endstop.add_stepper(stepper)
            name = stepper.get_name()
            if name not in ('stepper_x', 'stepper_y', 'stepper_z'):
                continue
            if hasattr(stepper, 'get_oid'):
                oid = stepper.get_oid()
            else:
                oid = getattr(stepper, '_oid', None)
            if oid is not None:
                oids[name] = oid
        missing = [n for n in ('stepper_x', 'stepper_y', 'stepper_z')
                   if n not in oids]
        if missing:
            raise self.printer.config_error(
                "hi_probe: could not find stepper OIDs for %s"
                % (", ".join(missing),))
        self._step_oids = (oids['stepper_x'], oids['stepper_y'],
                           oids['stepper_z'])

    def _build_pres_config(self):
        self.pres = mcu_proto.PresCommands(self.pres_mcu, self.pres_oid)
        self.pres_mcu.add_config_cmd(
            "config_prtouch_pres oid=%d idx=0 swp_pin=%s clk_pin=%s"
            " sdo_pin=%s" % (
                self.pres_oid, self.pres_swp_pin, self.clk_pin, self.sdo_pin))

    def _build_step_config(self):
        if None in self._step_oids:
            raise self.printer.config_error(
                "hi_probe: step capture stepper OIDs were not found")
        self.step = mcu_proto.StepCommands(self.step_mcu, self.step_oid)
        self.step_mcu.add_config_cmd(
            "config_prtouch_step oid=%d oid_xstp=%d oid_ystp=%d"
            " oid_zstp=%d swp_pin=%s" % (
                self.step_oid, self._step_oids[0], self._step_oids[1],
                self._step_oids[2], self.step_swp_pin))

    def _acquire(self):
        if not self._acquired:
            self.remap.acquire(REMAP_NAME)
            self._acquired = True
            if self.hotend_fan:
                fan = self.printer.lookup_object(self.hotend_fan)
                self._fan_was = fan.fan_speed
                fan.fan_speed = min(self._fan_was, self.hotend_fan_speed)

    def _safe_release(self):
        if not self._acquired:
            return
        self._acquired = False
        if self._fan_was is not None:
            fan = self.printer.lookup_object(self.hotend_fan)
            fan.fan_speed, self._fan_was = self._fan_was, None
        try:
            self.remap.release(REMAP_NAME)
        except Exception:
            logging.exception("hi_probe: failed to release shared pins")

    def _handle_command_error(self):
        self._safe_release()

    def _handle_shutdown(self):
        self._streams_active = False
        self._safe_release()

    def _check_ack(self, label, ack):
        if not isinstance(ack, dict):
            raise self.printer.command_error(
                "hi_probe: %s did not confirm the sensor is measuring"
                " (no ack)" % (label,))
        if ack.get('err', 0):
            raise self.printer.command_error(
                "hi_probe: %s refused by the board (ack err=%s); sensor is"
                " not measuring" % (label, ack.get('err')))

    def _start_streams(self):
        if self.step is None or self.pres is None:
            raise self.printer.command_error(
                "hi_probe: board probe commands are not available")
        pres_tick = int(self.pres_mcu.seconds_to_clock(SAMPLE_PERIOD))
        step_tick = int(self.step_mcu.seconds_to_clock(SAMPLE_PERIOD))
        try:
            step_ack = self.step.start_capture(self.step_oid, step_tick)
            self._check_ack('start_prtouch_step', step_ack)
            pres_ack = self.pres.start_sampling(
                self.pres_oid, self.cfg_regs, pres_tick,
                self.ned_tftr, self.ned_hftr, self.ned_lftr,
                self.min_hold, self.max_hold, self.add_hold,
                self.dead_samples)
            self._check_ack('start_prtouch_pres', pres_ack)
        except Exception:
            self._stop_streams()
            raise
        self._streams_active = True

    def _stop_streams(self):
        if self.pres is not None:
            try:
                self.pres.stop_sampling(self.pres_oid, 1)
            except Exception:
                logging.warning("hi_probe: stop_prtouch_pres failed")
        if self.step is not None:
            try:
                self.step.stop_capture(self.step_oid)
            except Exception:
                logging.warning("hi_probe: stop_prtouch_step failed")
        self._streams_active = False

    def _arm(self, toolhead):
        reactor = self.printer.get_reactor()
        warmup = (self.dead_samples + 8) * SAMPLE_PERIOD
        toolhead.wait_moves()
        for attempt in range(ARM_TRIES):
            reactor.pause(reactor.monotonic() + SETTLE_TIME)
            self._start_streams()
            reactor.pause(reactor.monotonic() + warmup)
            if not self.query_endstop(toolhead.get_last_move_time()):
                return
            self._stop_streams()
        raise self.printer.command_error(
            "hi_probe: probe already triggered after arming (early reading),"
            " %d times; not moving" % (ARM_TRIES,))

    def _wait_swap_release(self):
        reactor = self.printer.get_reactor()
        deadline = reactor.monotonic() + self.release_timeout
        toolhead = self.printer.lookup_object('toolhead')
        while True:
            print_time = toolhead.get_last_move_time()
            if not self.query_endstop(print_time):
                return True
            now = reactor.monotonic()
            if now >= deadline:
                return False
            reactor.pause(min(deadline, now + 0.005))

    def start_probe_session(self, gcmd):
        self._results = []
        # Klipper's G28 via probe force-sets Z to a high value after this
        # call; remember the real Z before that so the descent can be
        # bounded relative to the physical start position.
        toolhead = self.printer.lookup_object('toolhead')
        self._pre_force_z = toolhead.get_position()[2]
        self._lowest = gcmd.get_float('LOWEST', None, minval=-5., maxval=0.)
        self._acquire()
        return self

    @staticmethod
    def _is_g28(gcmd):
        return (gcmd.get_command() == 'G28'
                or gcmd.get('HOME_ATTEMPT_NUM', None) is not None)

    def _g28_offset(self, gcmd, start_z):
        if not self._is_g28(gcmd):
            return 0.0
        attempt = gcmd.get('HOME_ATTEMPT_NUM', None)
        if attempt is not None and attempt != '1':
            # Klipper's second probe home starts after a retract move; its
            # logical Z is shifted by homing_retract_dist from the bed plane.
            return self.homing_retract_dist
        if self._pre_force_z is None:
            return 0.0
        return max(0.0, start_z - self._pre_force_z)

    def _descent_target(self, gcmd, start_z):
        # K2 prtouch_mainline.py probe_minimum_z is the finite no-trigger
        # abort target. For a normal probe also cap descent below start_z.
        # For G28, allow only the physical distance from the pre-force Z to
        # probe_minimum_z, even though Klipper force-raised the coordinate.
        if self._is_g28(gcmd):
            offset = self._g28_offset(gcmd, start_z)
            phys_start = start_z - offset
            allowed = max(0.0, phys_start - self.probe_minimum_z)
            target = start_z - allowed
        elif self._lowest is not None:
            target = self._lowest
        else:
            target = max(self.probe_minimum_z,
                         start_z - self.max_probe_travel)
        return max(target, self.z_min_position)

    def run_probe(self, gcmd):
        if not self._acquired:
            raise self.printer.command_error(
                "hi_probe: shared pins were not acquired")
        toolhead = self.printer.lookup_object('toolhead')
        phoming = self.printer.lookup_object('homing')
        start_pos = toolhead.get_position()
        start_z = start_pos[2]
        target_z = self._descent_target(gcmd, start_z)
        if target_z >= start_z:
            self._safe_release()
            raise self.printer.command_error(
                "hi_probe: probe start Z=%.3f is at or below the travel"
                " limit Z=%.3f" % (start_z, target_z))
        ok = False
        try:
            movepos = list(start_pos)
            movepos[2] = target_z
            params = self.param_helper.get_probe_params(gcmd)
            check_movement = (not phoming.check_probe_first_home(gcmd))
            for attempt in range(1, EARLY_TRIES + 1):
                self._arm(toolhead)
                moved = True
                try:
                    ppos = phoming.probing_move(
                        self.mcu_endstop, movepos, params['probe_speed'],
                        check_movement=check_movement)
                except self.printer.command_error as e:
                    if 'prior to movement' not in str(e):
                        raise
                    moved = False
                    ppos = toolhead.get_position()
                trigger_z = ppos[2]
                # Convert a G28 force-raised coordinate back to the real Z
                # frame.
                trigger_phys_z = trigger_z - self._g28_offset(gcmd, start_z)
                if moved and (self._lowest is not None
                              or self.max_trigger_z is None
                              or trigger_phys_z <= self.max_trigger_z):
                    break
                if attempt == EARLY_TRIES:
                    # Seen on a real Hi: a cold drop of plastic, 1.08 mm
                    raise self.printer.command_error(
                        "The nozzle touched something %.2f mm above the bed."
                        " Is the plate empty? Then it is plastic on the"
                        " nozzle: run NOZ_CLEAR and home again."
                        % (trigger_phys_z,))
                self._stop_streams()
                gcmd.respond_info("Probe: felt something at Z=%.2f, above the"
                                  " bed. Trying again" % (trigger_phys_z,))
                toolhead.manual_move([None, None, start_z],
                                     params['lift_speed'])
                toolhead.wait_moves()
                reactor = self.printer.get_reactor()
                reactor.pause(reactor.monotonic() + EARLY_WAIT)
            offsets = self.probe_offsets.get_offsets()
            self._results.append(
                manual_probe.create_probe_result(ppos, offsets))
            ok = True
        except Exception:
            self._safe_release()
            raise
        finally:
            if self._streams_active:
                self._stop_streams()
        if ok:
            if not self._wait_swap_release():
                logging.warning(
                    "hi_probe: contact line did not release within %.3fs"
                    % (self.release_timeout,))

    def pull_probed_results(self):
        res = self._results
        self._results = []
        return res

    def end_probe_session(self):
        try:
            self._results = []
        finally:
            self._safe_release()


def _check_sample_settings(config, param_helper):
    """Refuse settings that let an uneven nozzle reading through."""
    if (param_helper.sample_count < MIN_SAMPLES
            or param_helper.samples_tolerance > MAX_SAMPLES_TOLERANCE):
        raise config.error(
            "hi_probe: set samples to at least %d and samples_tolerance to"
            " at most %.2f, so an uneven nozzle reading stops the probe"
            " (the Hi's own samples: 1 and samples_tolerance: 0.5 let a"
            " 0.4 mm error through)" % (MIN_SAMPLES, MAX_SAMPLES_TOLERANCE))


class HiProbe:
    """PrinterProbe-compatible probe facade for the Creality Hi."""

    def __init__(self, config):
        self.printer = config.get_printer()
        self.probe_offsets = probe_helpers.ProbeOffsetsHelper(config)
        self.param_helper = probe_helpers.ProbeParameterHelper(config)
        _check_sample_settings(config, self.param_helper)
        self.mcu_probe = HiProbeEndstopWrapper(
            config, self.probe_offsets, self.param_helper)
        self.probe_session = probe_helpers.SampleAveragingHelper(
            config, self.param_helper, self.mcu_probe.start_probe_session)
        query_endstop = self.mcu_probe.query_endstop
        self.cmd_helper = probe_helpers.ProbeCommandHelper(
            config, self, query_endstop)
        probe_helpers.HomingViaProbeHelper(
            config, self.probe_offsets.get_offsets()[2], query_endstop)
        self.printer.add_object('probe', self)

    def get_probe_params(self, gcmd=None):
        return self.param_helper.get_probe_params(gcmd)

    def get_offsets(self, gcmd=None):
        return self.probe_offsets.get_offsets(gcmd)

    def get_status(self, eventtime):
        return self.cmd_helper.get_status(eventtime)

    def start_probe_session(self, gcmd):
        session = self.probe_session.start_probe_session(gcmd)
        return _ProbeSessionGuard(session, self.mcu_probe._safe_release)


def load_config(config):
    return HiProbe(config)
