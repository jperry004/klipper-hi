# Creality Hi nozzle probe support for klipper-hi.
#
# This file is part of klipper-hi and is distributed under the terms of the
# GNU GPLv3 license.
#
# Structure adapted from Klipper's extras/probe.py:
#   Copyright (C) 2017-2026 Kevin O'Connor <kevin@koconnor.net>
# and from K2-OpenKlipper extras/prtouch_mainline.py:
#   Copyright (C) 2026 Grant Harkness <grantharkness0013@gmail.com>
#
# The Hi uses a nozzle contact sensor on nozzle_mcu PB13/PB14 and the shared
# pins from the Hi's io_remap (HARDWARE.md: swap !PC7 and
# nozzle_mcu:PA15). The trigger pin is exposed to Klipper as an ordinary
# endstop for now; the shared pins are taken from hi_io_remap for the duration
# of a probe session (INTERFACES.md).
#
# Hi 6 config facts are from hi_data/config/printer.cfg [prtouch_v3]:
#   step_swap_pin: !PC7
#   pres_swap_pin: nozzle_mcu:PA15
#   pres_cs0_pin: nozzle_mcu:PB13, nozzle_mcu:PB14
#   pres_tri_hold: 4000, 10000, 500
#   prth_tmp_comp: 26,300,0,0.20
#   prth_max_chps: 8, prth_min_fans: 0.65
# The real probe driver (prtouch_v3_wrapper) is a closed .so, so this module
# currently drives a stand-in endstop on the trigger line. The Hi pressure
# keys are still read so a config copied from the Hi loads unchanged.
#
# Config keys:
#   pin              endstop pin override for the probe; defaults to
#                    pres_swap_pin (nozzle_mcu:PA15, Hi config)
#   pres_swap_pin    Hi pressure swap pin (Hi config default nozzle_mcu:PA15)
#   step_swap_pin    Hi step swap pin (Hi config default !PC7)
#   pres_cs0_pin, pres_tri_hold, prth_tmp_comp, prth_max_chps,
#   prth_min_fans    Hi [prtouch_v3] values, read for config compatibility
#   max_trigger_z    optional absolute Z above which a trigger is an early
#                    reading and rejected; no Hi value known yet, so off
#                    unless set
#   plus Klipper's standard [probe] keys (x_offset, y_offset, z_offset,
#   speed, lift_speed, samples, sample_retract_dist, samples_result,
#   samples_tolerance, samples_tolerance_retries)

import logging

from . import probe as probe_helpers

# INTERFACES.md: hi_probe is the owner string for the shared pins.
REMAP_OWNER = 'hi_probe'
# Hi 6 config [prtouch_v3]: pressure trigger swap pin (HARDWARE.md:
# nozzle_mcu:PA15).
DEFAULT_PIN = 'nozzle_mcu:PA15'
# Hi 6 config [prtouch_v3]: value defaults for config compatibility.
HI_DEFAULTS = {
    'step_swap_pin': '!PC7',
    'pres_swap_pin': 'nozzle_mcu:PA15',
    'pres_cs0_pin': 'nozzle_mcu:PB13, nozzle_mcu:PB14',
    'pres_tri_hold': '4000, 10000, 500',
    'prth_tmp_comp': '26,300,0,0.20',
    'prth_max_chps': 8,
    'prth_min_fans': 0.65,
}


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


class HiProbeEndstopWrapper:
    """Probe endstop wrapper that takes and returns the shared pins."""

    def __init__(self, config, probe_offsets, param_helper):
        self.printer = config.get_printer()
        self.remap = self.printer.lookup_object('hi_io_remap')
        # No Hi value known for the early-trigger limit yet; optional.
        self.max_trigger_z = config.getfloat('max_trigger_z', None)
        self._acquired = False
        # Hi 6 config [prtouch_v3] values (hi_data/config/printer.cfg).
        self.hi_config = {
            'step_swap_pin': config.get(
                'step_swap_pin', HI_DEFAULTS['step_swap_pin']),
            'pres_swap_pin': config.get(
                'pres_swap_pin', HI_DEFAULTS['pres_swap_pin']),
            'pres_cs0_pin': config.get(
                'pres_cs0_pin', HI_DEFAULTS['pres_cs0_pin']),
            'pres_tri_hold': config.get(
                'pres_tri_hold', HI_DEFAULTS['pres_tri_hold']),
            'prth_tmp_comp': config.get(
                'prth_tmp_comp', HI_DEFAULTS['prth_tmp_comp']),
            'prth_max_chps': config.getint(
                'prth_max_chps', HI_DEFAULTS['prth_max_chps']),
            'prth_min_fans': config.getfloat(
                'prth_min_fans', HI_DEFAULTS['prth_min_fans']),
        }
        ppins = self.printer.lookup_object('pins')
        # Stand-in trigger pin: the Hi's pres_swap_pin unless overridden.
        pin = config.get('pin', self.hi_config['pres_swap_pin'])
        self.mcu_endstop = ppins.setup_pin('endstop', pin)
        self.query_endstop = self.mcu_endstop.query_endstop
        self.homing_helper = probe_helpers.DescendToEndstopHelper(
            config, self.mcu_endstop, probe_offsets, param_helper)
        self.printer.register_event_handler(
            'gcode:command_error', self._handle_command_error)
        self.printer.register_event_handler(
            'klippy:shutdown', self._handle_shutdown)

    def _acquire(self):
        if not self._acquired:
            self.remap.acquire(REMAP_OWNER)
            self._acquired = True

    def _safe_release(self):
        if not self._acquired:
            return
        self._acquired = False
        try:
            self.remap.release(REMAP_OWNER)
        except Exception:
            logging.exception("hi_probe: failed to release shared pins")

    def _handle_command_error(self):
        self._safe_release()

    def _handle_shutdown(self):
        self._safe_release()

    def start_probe_session(self, gcmd):
        self.homing_helper.clear_trigger_positions()
        self._acquire()
        return self

    def run_probe(self, gcmd):
        if not self._acquired:
            raise self.printer.command_error(
                "hi_probe: shared pins were not acquired")
        toolhead = self.printer.lookup_object('toolhead')
        print_time = toolhead.get_last_move_time()
        # Fail closed: a line already triggered before the move would report
        # the start height as the bed (early or stuck reading).
        if self.query_endstop(print_time):
            self._safe_release()
            raise self.printer.command_error(
                "hi_probe: probe already triggered before the move"
                " (early reading); not moving")
        try:
            self.homing_helper.descend_until_trigger(gcmd)
            results = self.homing_helper.results
            if results and self.max_trigger_z is not None:
                trigger_z = results[-1].test_z
                if trigger_z > self.max_trigger_z:
                    self.homing_helper.clear_trigger_positions()
                    raise self.printer.command_error(
                        "hi_probe: probe triggered at Z=%.4f, above the"
                        " early-trigger limit Z=%.4f"
                        % (trigger_z, self.max_trigger_z))
        except Exception:
            self._safe_release()
            raise

    def pull_probed_results(self):
        return self.homing_helper.pull_trigger_positions()

    def end_probe_session(self):
        try:
            self.homing_helper.clear_trigger_positions()
        finally:
            self._safe_release()


class HiProbe:
    """PrinterProbe-compatible probe facade for the Creality Hi."""

    def __init__(self, config):
        self.printer = config.get_printer()
        self.probe_offsets = probe_helpers.ProbeOffsetsHelper(config)
        self.param_helper = probe_helpers.ProbeParameterHelper(config)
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
