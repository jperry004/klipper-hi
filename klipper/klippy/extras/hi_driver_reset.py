# Pause the print when the extruder's driver resets itself
#
# A short dip in power resets the extruder's TMC2208, and Klipper's error
# check then stops the whole printer (the owner, 2026-12-27). Here a reset and
# nothing else, while a file prints, writes the driver's registers again,
# starts its checks again and pauses the print. Everything else stops the
# printer as before: a real driver error, a second reset within 10 minutes,
# a reset while not printing. Only for the extruder: a Z driver that resets
# has lost its height, so it is not allowed here.
#
# _check() is TMCErrorCheck._do_periodic_check from Klipper's tmc.py
# (v0.14.0), Copyright (C) 2018-2020 Kevin O'Connor <kevin@koconnor.net>,
# with the reset case added.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

# The owner: a second reset within 10 minutes stops the printer
RESET_WINDOW = 600.


class HiDriverReset:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.driver = config.get('driver', 'tmc2208 extruder')
        if 'extruder' not in self.driver:
            raise config.error("hi_driver_reset: only the extruder's driver")
        self.last_reset = None
        self.test = False
        self.resets = 0
        self.printer.register_event_handler('klippy:connect', self._connect)
        self.gcode.register_command(
            'HI_DRIVER_RESET_TEST', self.cmd_HI_DRIVER_RESET_TEST,
            desc=self.cmd_HI_DRIVER_RESET_TEST.__doc__)

    def _connect(self):
        tmc = self.printer.lookup_object(self.driver)
        self.helper = tmc.get_status.__self__
        self.echeck = self.helper.echeck_helper
        fields = self.echeck.fields.all_fields
        # Klipper's register and field names for the TMC2208
        self.reset_bit = fields['GSTAT']['reset']
        self.gstat_errors = fields['GSTAT']['drv_err'] | fields['GSTAT']['uv_cp']
        # Klipper's timer is made from this name at each start_checks()
        self.echeck._do_periodic_check = self._check

    # Klipper's check, with the reset case
    def _check(self, eventtime):
        echeck = self.echeck
        try:
            if self.test:
                self.test = False
                echeck.gstat_reg_info[0] = self.reset_bit
                raise self.printer.command_error(
                    "TMC '%s' reports error: GSTAT: reset=1 (only a test)"
                    % (echeck.stepper_name,))
            echeck._query_register(echeck.drv_status_reg_info)
            if echeck.gstat_reg_info is not None:
                echeck._query_register(echeck.gstat_reg_info)
            if echeck.adc_temp_reg is not None:
                echeck._query_temperature()
        except self.printer.command_error as e:
            text = str(e)
            why = self._why_stop(text)
            if why is None:
                self.reactor.register_callback(
                    lambda et: self._recover(text))
            else:
                self.printer.invoke_shutdown(text + why)
            return self.reactor.NEVER
        return eventtime + 1.

    def _only_a_reset(self, text):
        gstat = self.echeck.gstat_reg_info[0]
        drv_status, err_mask = self.echeck.drv_status_reg_info[0:4:3]
        return ('GSTAT' in text and gstat & self.reset_bit
                and not gstat & self.gstat_errors
                and not drv_status & err_mask)

    def _printing(self):
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        return sdcard is not None and sdcard.is_active()

    def _why_stop(self, text):
        """None if it may pause, else the reason it stops."""
        if not self._only_a_reset(text):
            return ""
        if not self._printing():
            return " (not printing, so not paused)"
        now = self.reactor.monotonic()
        if self.last_reset is not None and now - self.last_reset < RESET_WINDOW:
            return " (the second driver reset within 10 minutes)"
        return None

    def _recover(self, text):
        self.last_reset = self.reactor.monotonic()
        self.resets += 1
        logging.warning("hi_driver_reset: %s. Writing its registers again"
                        " and pausing", text)
        try:
            with self.helper.enable_mutex:
                self.helper._init_registers()
                self.echeck.start_checks()
                # As tmc.py does after a reset
                self.helper.mcu_phase_offset = None
        except self.printer.command_error as e:
            self.printer.invoke_shutdown("%s (could not set it up again: %s)"
                                         % (text, e))
            return
        try:
            self.printer.lookup_object('pause_resume').send_pause_command()
            self.gcode.run_script("_HI_DRIVER_RESET_PAUSE")
        except self.printer.command_error as e:
            self.printer.invoke_shutdown("%s (could not pause: %s)"
                                         % (text, e))

    def get_status(self, eventtime):
        return {'resets': self.resets}

    def cmd_HI_DRIVER_RESET_TEST(self, gcmd):
        "Act once as if the extruder's driver reset itself, to test the pause"
        self.test = True
        gcmd.respond_info("The next driver check acts as a reset")


def load_config(config):
    return HiDriverReset(config)
