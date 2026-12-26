# Fake Hi: pretend Creality Hi boards, motors and machine for testing
# klipper-hi without a printer. See fake_hi/README.md.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import os
import sys

FAKE_HI_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(FAKE_HI_DIR)
KLIPPY_DIR = os.path.join(REPO_DIR, 'klipper', 'klippy')
DICTS_DIR = os.path.join(FAKE_HI_DIR, 'dicts')
# HARDWARE.md: the Hi's real board command lists, read from a Hi
BOARD_LISTS_DIR = os.path.join(REPO_DIR, 'board_lists')


def dict_path(dicts_dir, name):
    """The command list for one board. With the default folder, a real list
    from board_lists/ wins over the stand-in (rpi has no real list)."""
    if dicts_dir == DICTS_DIR:
        real = os.path.join(BOARD_LISTS_DIR, name + '.json')
        if os.path.exists(real):
            return real
    return os.path.join(dicts_dir, name + '.json')

if KLIPPY_DIR not in sys.path:
    # For msgproto (message encoding) and extras.thermistor (temperature to
    # ADC). The fake uses Klipper's wire format, never a hi_* driver.
    sys.path.append(KLIPPY_DIR)
