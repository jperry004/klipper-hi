# MCU command wrappers for the Creality Hi nozzle pressure probe.
#
# This file is part of klipper-hi and is distributed under the terms of the
# GNU GPLv3 license.
#
# Adapted from K2-OpenKlipper's klippy/extras/prtouch_open/mcu_protocol.py
# (commit 97d9eca):
#   Copyright (C) 2026 Grant Harkness <grantharkness0013@gmail.com>
# Distributed under the GNU GPLv3 license.
#
# Command and response strings are the ones listed in that file (extracted
# from Creality's prtouch_v3.o). The Hi's own nozzle_mcu firmware command
# list is still unverified; these are the K2 stand-in protocol the SPEC
# allows until the real list arrives.

CMD_CONFIG_PRES = (
    "config_prtouch_pres oid=%c idx=%c swp_pin=%u clk_pin=%u sdo_pin=%u"
)
CMD_START_PRES = (
    "start_prtouch_pres oid=%c cfg_regs=%c acq_tick=%u "
    "ned_tftr=%c ned_hftr=%c ned_lftr=%u "
    "min_hold=%i max_hold=%i add_hold=%i lmt_dead=%u"
)
CMD_STOP_PRES = "stop_prtouch_pres oid=%c sta_swap=%c"
CMD_READ_PRES = "read_prtouch_pres oid=%c is_src=%c ch=%c idx=%c len=%c"

CMD_CONFIG_STEP = (
    "config_prtouch_step oid=%c oid_xstp=%u oid_ystp=%u oid_zstp=%u swp_pin=%u"
)
CMD_START_STEP = "start_prtouch_step oid=%c aqc_tick=%u"
CMD_STOP_STEP = "stop_prtouch_step oid=%c"
CMD_READ_STEP = "read_prtouch_step oid=%c idx=%c len=%c"
CMD_CONT_STEP = "cont_prtouch_step oid=%c"

RESP_ACK = "ack_prtouch oid=%c err=%c expar0=%u expar1=%u"
RESP_PRES = (
    "resault_prtouch_pres oid=%c tri_chxs=%c buf_len=%c "
    "ch=%c idx=%c len=%c ticks=%.*s datas=%.*s"
)
RESP_STEP = (
    "resault_prtouch_step oid=%c buf_len=%c idx=%c len=%c "
    "ticks=%.*s datas=%.*s"
)
RESP_STEP_CNT = "resault_prtouch_step_cnt oid=%c cnt_x=%i cnt_y=%i cnt_z=%i"


class _CommandSet:
    def __init__(self, mcu_obj):
        self.mcu = mcu_obj

    def _wrap(self, command_format, response_format, oid):
        return self.mcu.lookup_query_command(
            command_format, response_format, oid=oid)


class PresCommands(_CommandSet):
    def __init__(self, mcu_obj, oid):
        super().__init__(mcu_obj)
        self.oid = oid
        self.config = self._wrap(CMD_CONFIG_PRES, RESP_ACK, oid)
        self.start = self._wrap(CMD_START_PRES, RESP_ACK, oid)
        self.stop = self._wrap(CMD_STOP_PRES, RESP_ACK, oid)
        self.read = self._wrap(CMD_READ_PRES, RESP_PRES, oid)

    def config_channel(self, oid, idx, swp_pin, clk_pin, sdo_pin):
        return self.config.send([oid, idx, swp_pin, clk_pin, sdo_pin])

    def start_sampling(self, oid, cfg_regs, acq_tick,
                       ned_tftr, ned_hftr, ned_lftr,
                       min_hold, max_hold, add_hold, lmt_dead):
        return self.start.send([
            oid, cfg_regs, acq_tick,
            ned_tftr, ned_hftr, ned_lftr,
            min_hold, max_hold, add_hold, lmt_dead,
        ])

    def stop_sampling(self, oid, sta_swap=0):
        return self.stop.send([oid, sta_swap])

    def read_buffer(self, oid, is_src, ch, idx, length):
        return self.read.send([oid, is_src, ch, idx, length])


class StepCommands(_CommandSet):
    def __init__(self, mcu_obj, oid):
        super().__init__(mcu_obj)
        self.oid = oid
        self.config = self._wrap(CMD_CONFIG_STEP, RESP_ACK, oid)
        self.start = self._wrap(CMD_START_STEP, RESP_ACK, oid)
        self.stop = self._wrap(CMD_STOP_STEP, RESP_ACK, oid)
        self.read = self._wrap(CMD_READ_STEP, RESP_STEP, oid)
        self.cont = self._wrap(CMD_CONT_STEP, RESP_ACK, oid)

    def config_capture(self, oid, oid_xstp, oid_ystp, oid_zstp, swp_pin):
        return self.config.send([oid, oid_xstp, oid_ystp, oid_zstp, swp_pin])

    def start_capture(self, oid, acq_tick):
        return self.start.send([oid, acq_tick])

    def stop_capture(self, oid):
        return self.stop.send([oid])

    def read_buffer(self, oid, idx, length):
        return self.read.send([oid, idx, length])

    def continue_capture(self, oid):
        return self.cont.send([oid])
