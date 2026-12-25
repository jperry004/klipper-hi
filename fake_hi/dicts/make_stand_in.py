#!/usr/bin/env python3
# Make the STAND-IN board command lists (Klipper data dictionaries) for the
# fake Hi. They are NOT the Hi's real command lists. Replace them with the
# real ones (SPEC section 5) as soon as the owner has read them off the boards.
#
# Inputs are klipper.dict files from Klipper's own build at d7cea5bb (same
# version as klipper/), built with these .config lines:
#   f103:  CONFIG_MACH_STM32=y CONFIG_MACH_STM32F103=y CONFIG_STM32_SERIAL_USART1=y
#   f072:  CONFIG_MACH_STM32=y CONFIG_MACH_STM32F072=y CONFIG_STM32_SERIAL_USART1=y
#   linux: CONFIG_MACH_LINUX=y
# (all with CONFIG_LOW_LEVEL_OPTIONS=y, everything else default)
#
#   python3 make_stand_in.py F103_DICT F072_DICT LINUX_DICT OUT_DIR
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import os
import sys

# K2 probe commands, verbatim from K2-OpenKlipper 97d9eca
# klippy/extras/prtouch_open/mcu_protocol.py (taken from Creality's
# prtouch_v3.o). K2 code: unproven on the Hi.
K2_PRES_COMMANDS = [
    "config_prtouch_pres oid=%c idx=%c swp_pin=%u clk_pin=%u sdo_pin=%u",
    "start_prtouch_pres oid=%c cfg_regs=%c acq_tick=%u ned_tftr=%c"
    " ned_hftr=%c ned_lftr=%u min_hold=%i max_hold=%i add_hold=%i"
    " lmt_dead=%u",
    "stop_prtouch_pres oid=%c sta_swap=%c",
    "read_prtouch_pres oid=%c is_src=%c ch=%c idx=%c len=%c",
    "config_prtouch_apax oid=%c oid_estp=%c",
    "start_prtouch_apax oid=%c cfg_regs=%c acq_tick=%u",
    "stop_prtouch_apax oid=%c",
]
K2_PRES_RESPONSES = [
    "ack_prtouch oid=%c err=%c expar0=%u expar1=%u",
    "resault_prtouch_pres oid=%c tri_chxs=%c buf_len=%c ch=%c idx=%c len=%c"
    " ticks=%.*s datas=%.*s",
    "resault_prtouch_apax oid=%c ch=%c len=%c ticks=%.*s datas=%.*s"
    " espds=%.*s",
]
K2_STEP_COMMANDS = [
    "config_prtouch_step oid=%c oid_xstp=%u oid_ystp=%u oid_zstp=%u"
    " swp_pin=%u",
    "start_prtouch_step oid=%c aqc_tick=%u",
    "stop_prtouch_step oid=%c",
    "read_prtouch_step oid=%c idx=%c len=%c",
    "cont_prtouch_step oid=%c",
]
K2_STEP_RESPONSES = [
    "ack_prtouch oid=%c err=%c expar0=%u expar1=%u",
    "resault_prtouch_step oid=%c buf_len=%c idx=%c len=%c ticks=%.*s"
    " datas=%.*s",
    "resault_prtouch_step_cnt oid=%c cnt_x=%i cnt_y=%i cnt_z=%i",
]

# Each board's own constants and free move slots, from the Hi's klippy.log
# (Hi log: hi_data/log_excerpts/start.txt, Hi 2, 2026-12-25, "MCU '...'
# config:" and "Configured MCU '...' (N moves)" lines). The command list
# itself stays a stand-in. The real boards have 117 (mcu), 113 (nozzle_mcu),
# 94 (bed_mcu) and 104 (rpi) commands.
HI_CONSTANTS = {
    'mcu': ({'ADC_MAX': 4095, 'CLOCK_FREQ': 120000000, 'MCU': 'gd32f303xe',
             'RECEIVE_WINDOW': 192, 'RESERVE_PINS_serial': 'PA2,PA3',
             'SERIAL_BAUD': 230400, 'STATS_SUMSQ_BASE': 256,
             'STEPPER_BOTH_EDGE': 1}, 3381),
    'nozzle_mcu': ({'ADC_MAX': 4095, 'CLOCK_FREQ': 120000000,
                    'MCU': 'gd32f303xb', 'RECEIVE_WINDOW': 192,
                    'RESERVE_PINS_serial': 'PA2,PA3', 'SERIAL_BAUD': 230400,
                    'STATS_SUMSQ_BASE': 256, 'STEPPER_BOTH_EDGE': 1}, 1383),
    'bed_mcu': ({'ADC_MAX': 4095, 'CLOCK_FREQ': 72000000, 'MCU': 'gd32e230x8',
                 'RECEIVE_WINDOW': 192, 'RESERVE_PINS_serial': 'PA9,PA10',
                 'SERIAL_BAUD': 230400, 'STATS_SUMSQ_BASE': 256,
                 'STEPPER_BOTH_EDGE': 1}, 1582),
    'rpi': ({'ADC_MAX': 4095, 'CLOCK_FREQ': 50000000, 'MCU': 'linux',
             'PCA9685_MAX': 4096, 'PWM_MAX': 32768, 'STATS_SUMSQ_BASE': 256},
            4086),
}

# Creality's pin read, used by the K2 motor wake (K2 code:
# K2-OpenKlipper 97d9eca klippy/extras/k2_motor_bus.py). Unproven on the Hi.
K2_GPIO_COMMANDS = ["query_gpio_status oid=%c gpio_pin=%c"]
K2_GPIO_RESPONSES = ["gpio_status oid=%c status=%c"]

# name: (build, chip in HARDWARE.md, extra commands, extra responses)
BOARDS = {
    'mcu': ('f103', 'gd32f303xe', K2_STEP_COMMANDS + K2_GPIO_COMMANDS,
            K2_STEP_RESPONSES + K2_GPIO_RESPONSES),
    'nozzle_mcu': ('f103', 'gd32f303xb', K2_PRES_COMMANDS, K2_PRES_RESPONSES),
    'bed_mcu': ('f072', 'gd32e230x8', [], []),
    'rpi': ('linux', 'Allwinner T113 host', [], []),
}
def add_messages(d, commands, responses):
    used = set(d['commands'].values()) | set(d['responses'].values())
    next_id = max(used) + 1
    for fmt in commands:
        if fmt not in d['commands']:
            d['commands'][fmt] = next_id
            next_id += 1
    for fmt in responses:
        if fmt not in d['responses']:
            d['responses'][fmt] = next_id
            next_id += 1


def main():
    f103, f072, linux, out_dir = sys.argv[1:5]
    builds = {'f103': f103, 'f072': f072, 'linux': linux}
    for name, (build, chip, cmds, resps) in BOARDS.items():
        with open(builds[build]) as f:
            d = json.load(f)
        add_messages(d, cmds, resps)
        build_mcu = d['config'].get('MCU')
        constants, moves = HI_CONSTANTS[name]
        d['config'] = dict(constants)
        d['fake_hi_move_count'] = moves
        d['fake_hi_stand_in'] = (
            "STAND-IN, not the Hi's real command list. Commands from Klipper"
            " d7cea5bb's build for %s, standing in for the Hi's %s%s."
            " Constants and move count from the Hi's klippy.log. A pass on"
            " this list is logic only (SPEC section 4/7)."
            % (build_mcu, chip,
               ", plus K2 commands (%s)" % (", ".join(
                   sorted({c.split()[0] for c in cmds})),) if cmds else ""))
        path = os.path.join(out_dir, name + '.json')
        with open(path, 'w') as f:
            json.dump(d, f, indent=1, sort_keys=True)
        print("wrote", path)


if __name__ == '__main__':
    main()
