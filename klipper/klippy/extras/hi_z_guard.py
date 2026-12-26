# First-layer height guard for the Creality Hi.
#
# 1. Bed soak: before the nozzle clean of a print, wait until the bed has held
#    its temperature. A bed that is still warming up measures low.
# 2. Height check: after a print's Z homing, compare the bed-to-top-switch
#    distance with this printer's normal one. Dirt on the nozzle makes it
#    shorter (first layer too high). If it is off: clean and home once more.
#    Still off: warn and print on.
#
# The limits are the ones in the owner's Z-guard for the stock Hi, set from
# his Hi logs.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import logging
import os

# Beds colder than this are not soaked
SOAK_MIN_TARGET = 50.
# "At temperature" from this close, and lost again at three times this
SOAK_TOLERANCE = 2.
# Only judge the height when the bed held for this part of the soak time
SOAKED_PART = .8
# Normal height: median of the last good ones, once there are enough
KEEP_HEIGHTS = 15
MIN_HEIGHTS = 5
REPORT_INTERVAL = 30.


class HiZGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.soak_time = config.getfloat('soak_time', 300., minval=0.)
        self.soak_max_wait = config.getfloat('soak_max_wait', 1200.,
                                             minval=0.)
        self.tolerance = config.getfloat('height_tolerance', .06, above=0.)
        self.heights_file = config.get(
            'heights_file', '/mnt/UDISK/klipper-hi/hi_z_guard.json')
        self.heights = self._read_heights()
        self.z_align = self.printer.load_object(config, 'hi_z_align')
        self.sdcard = self.printer.load_object(config, 'virtual_sdcard')
        self.print_stats = self.printer.load_object(config, 'print_stats')
        self.bed = None
        self.bed_target = 0.
        self.bed_since = None
        self.soaking = self.cancelled = False
        # Which print was cleaned, and which had its one retry
        self.cleaned = self.retried = None
        self.printer.register_event_handler('klippy:ready',
                                            self._handle_ready)
        for name in ('HI_BED_SOAK', 'HI_Z_GUARD_CHECK', 'HI_Z_GUARD_RESET'):
            func = getattr(self, 'cmd_' + name)
            self.gcode.register_command(name, func, desc=func.__doc__)

    def _handle_ready(self):
        self.bed = self.printer.lookup_object('heater_bed').heater
        self.reactor.register_timer(self._bed_timer, self.reactor.NOW)
        # Klipper holds a cancel back until the running command ends. Look at
        # the request first, so a cancel doesn't wait for the whole soak.
        endpoints = self.printer.lookup_object('webhooks')._endpoints
        cancel = endpoints['pause_resume/cancel']

        def handle_cancel(web_request):
            self.cancelled = self.soaking
            cancel(web_request)
        endpoints['pause_resume/cancel'] = handle_cancel

    def _bed_timer(self, eventtime):
        temp, target = self.bed.get_temp(eventtime)
        if (target != self.bed_target or not target
                or temp < target - 3. * SOAK_TOLERANCE):
            self.bed_since = None
        self.bed_target = target
        if target and self.bed_since is None \
                and temp >= target - SOAK_TOLERANCE:
            self.bed_since = eventtime
        return eventtime + 1.

    def _bed_held(self):
        if self.bed_since is None:
            return 0.
        return self.reactor.monotonic() - self.bed_since

    def _print_id(self):
        # None when not printing from a file
        if not self.sdcard.is_active():
            return None
        return self.print_stats.print_start_time

    # ---- bed soak
    def cmd_HI_BED_SOAK(self, gcmd):
        "In a print: wait until the bed has held its temperature"
        self.cleaned = self._print_id()
        if self.cleaned is None:
            return
        start = self.reactor.monotonic()
        next_report = start
        self.cancelled = False
        self.soaking = True
        try:
            while not self.printer.is_shutdown():
                now = self.reactor.monotonic()
                temp, target = self.bed.get_temp(now)
                left = self.soak_time - self._bed_held()
                if target < SOAK_MIN_TARGET or left <= 0.:
                    return
                if now - start > self.soak_max_wait:
                    gcmd.respond_info("Bed soak: waited long enough, going"
                                      " on at %.0f of %.0f C"
                                      % (temp, target))
                    return
                if self.cancelled:
                    self.sdcard.do_cancel()
                    raise gcmd.error("Cancelled during the bed soak")
                if now >= next_report:
                    next_report = now + REPORT_INTERVAL
                    gcmd.respond_info("Bed soak: %.0f of %.0f C, %s" % (
                        temp, target, "%d s left" % (left,)
                        if self.bed_since is not None else "still heating"))
                self.reactor.pause(now + 1.)
        finally:
            self.soaking = False

    # ---- height check
    def _read_heights(self):
        try:
            with open(self.heights_file) as f:
                return [float(h) for h in json.load(f)['heights']]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _write_heights(self):
        try:
            tmp = self.heights_file + '.tmp'
            with open(tmp, 'w') as f:
                json.dump({'heights': self.heights}, f)
            os.replace(tmp, self.heights_file)
        except OSError as e:
            logging.warning("hi_z_guard: could not save heights: %s", e)

    def _normal(self):
        if len(self.heights) < MIN_HEIGHTS:
            return None
        return sorted(self.heights)[len(self.heights) // 2]

    def _keep(self, height):
        self.heights = (self.heights + [round(height, 4)])[-KEEP_HEIGHTS:]
        self._write_heights()

    def cmd_HI_Z_GUARD_CHECK(self, gcmd):
        "In a print, after Z homing: check the height, clean again if it's off"
        print_id = self._print_id()
        # Before the nozzle clean, or with a bed that is still settling, the
        # height says nothing
        if (print_id is None or self.cleaned != print_id
                or self._bed_held() < self.soak_time * SOAKED_PART):
            return
        height = self.z_align.bed_to_top()
        normal = self._normal()
        if normal is None:
            self._keep(height)
            gcmd.respond_info("Z-guard: learning this printer's height"
                              " (%d of %d)" % (len(self.heights),
                                               MIN_HEIGHTS))
            return
        diff = height - normal
        if abs(diff) <= self.tolerance:
            self._keep(height)
            gcmd.respond_info("Z-guard: height OK (%+.3f mm)" % (diff,))
            return
        text = "first layer would be %.3f mm too %s" % (
            abs(diff), "high" if diff < 0. else "low")
        if self.retried == print_id:
            gcmd.respond_info("Z-guard: still off, %s. Printing on: watch the"
                              " first layer. After a nozzle or bed change,"
                              " run HI_Z_GUARD_RESET." % (text,))
            return
        self.retried = print_id
        gcmd.respond_info("Z-guard: %s. Cleaning the nozzle and homing Z once"
                          " more." % (text,))
        self.gcode.run_script_from_command("NOZ_CLEAR\n_HI_PROBE_BED")
        self.cmd_HI_Z_GUARD_CHECK(gcmd)

    def cmd_HI_Z_GUARD_RESET(self, gcmd):
        "Learn the normal height again, after a nozzle or bed change"
        self.heights = []
        self._write_heights()
        gcmd.respond_info("Z-guard: the next %d prints set the normal height"
                          % (MIN_HEIGHTS,))

    def get_status(self, eventtime):
        return {'soaking': self.soaking, 'normal_height': self._normal()}


def load_config(config):
    return HiZGuard(config)
