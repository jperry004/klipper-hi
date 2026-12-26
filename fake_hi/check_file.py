#!/usr/bin/env python3
# Fast file check: run a whole gcode file through Klipper's batch mode,
# much faster than a print, and report bad config, macro errors, moves
# outside X -19..285, Y -7..273, Z 310, and moves into the filament cutter
# near X 280.
#
#   python3 fake_hi/check_file.py --config config/printer.cfg \
#       --gcode big_file.gcode --report out.json
#
# Exit 0 on a pass, 1 on a fail. Report format is fixed in INTERFACES.md.
# It can't test homing, probing or faults: nothing answers back (SPEC 4A).
# Position is where the toolhead ended; temperatures are the last targets.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakehi import DICTS_DIR  # noqa: E402
from fakehi.filecheck import check  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config', required=True)
    ap.add_argument('--gcode', required=True)
    ap.add_argument('--report', required=True)
    ap.add_argument('--dicts', default=DICTS_DIR,
                    help="folder of board command lists (<board>.json);"
                    " default: the stand-in lists in fake_hi/dicts")
    ap.add_argument('--allow-cutter', action='store_true',
                    help="moves into the filament cutter zone are on purpose")
    ap.add_argument('--timeout', type=float, default=600.)
    args = ap.parse_args()
    report = check(args.config, args.gcode, args.dicts, args.allow_cutter,
                   args.timeout, log=lambda m: print(m, file=sys.stderr))
    with open(args.report, 'w') as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
