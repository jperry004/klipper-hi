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

if KLIPPY_DIR not in sys.path:
    # For msgproto (message encoding) and extras.thermistor (temperature to
    # ADC). The fake uses Klipper's wire format, never a hi_* driver.
    sys.path.append(KLIPPY_DIR)
