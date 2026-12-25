#!/usr/bin/env python3
# Live fake Hi: run the real new Klipper (klipper/) against pretend Hi
# boards, X/Y motors and machine, send a short test file, and report.
#
#   python3 fake_hi/run.py --scenario normal --config config/printer.cfg \
#       --gcode test.gcode --report out.json
#
# Exit 0 on a pass, 1 on a fail. Report format and scenario names are fixed
# in INTERFACES.md. See fake_hi/README.md.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakehi import DICTS_DIR  # noqa: E402
from fakehi.live import run  # noqa: E402
from fakehi.scenarios import SCENARIOS  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scenario', default='normal', choices=sorted(SCENARIOS))
    ap.add_argument('--config', required=True)
    ap.add_argument('--gcode', required=True)
    ap.add_argument('--report', required=True)
    ap.add_argument('--dicts', default=DICTS_DIR,
                    help="folder of board command lists (<board>.json);"
                    " default: the stand-in lists in fake_hi/dicts")
    ap.add_argument('--traffic', help="also save all board and motor"
                    " traffic here (JSON lines)")
    ap.add_argument('--timeout', type=float, default=300.)
    ap.add_argument('--allow-cutter', action='store_true',
                    help="moves into the filament cutter zone are on purpose")
    ap.add_argument('--keep', action='store_true',
                    help="keep the work folder (config copy, klippy.log)")
    args = ap.parse_args()
    report, _ = run(args.scenario, args.config, args.gcode, args.dicts,
                    args.timeout, allow_cutter=args.allow_cutter,
                    keep=args.keep, traffic_path=args.traffic,
                    log=lambda m: print(m, file=sys.stderr))
    with open(args.report, 'w') as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
