# The fake Hi's scenarios (names fixed in INTERFACES.md).
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.

SCENARIOS = {
    'normal': "everything works",
    'motor_no_wake': "the X/Y motors ignore the wake-up and never answer",
    'motor_no_answer': "the X/Y motors wake and answer their address"
                       " check, then stop answering",
    'x_fault': "the X motor latches the key789 fault (tracking error) after"
               " 10 mm of X travel (outside stall mode 1), and stops"
               " following its steps",
    'endstop_never': "no X/Y home switch or top Z switch ever triggers",
    'z_switch_dead': "the top switch of the second Z motor (z1, PB14)"
                     " never triggers; the other works",
    'endstop_already': "every X/Y home switch and top Z switch is"
                       " triggered from the start",
    'probe_early': "the nozzle probe triggers 1.5 mm above the bed",
    'probe_never': "the nozzle probe never triggers",
    'probe_uneven': "each probe touch lands up to 0.4 mm off, at random",
    'board_lost': "bed_mcu stops talking 1 s after the test file starts",
    'heater_cold': "the nozzle heater gets power but doesn't heat",
}


class Scenario:
    def __init__(self, name):
        if name not in SCENARIOS:
            raise ValueError("unknown scenario %r, use one of: %s"
                             % (name, ", ".join(SCENARIOS)))
        self.name = name
        self.expect_failure = name != 'normal'
        # x_fault: X travel (mm) before the fault latches
        self.fault_after_mm = 10.
        # probe_early: trigger height above the bed (mm)
        self.probe_early_mm = 1.5
        # probe_uneven: largest error per touch (mm)
        self.probe_uneven_mm = 0.4
        # board_lost: which board, and seconds after the test file starts
        self.lost_board = 'bed_mcu'
        self.lost_after = 1.
        # heater_cold: which heater
        self.cold_heater = 'extruder'
