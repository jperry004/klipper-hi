# Puts the fake Hi together (boards, motor line, machine) and runs it in a
# background thread.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import os
import select
import threading
import time

from . import DICTS_DIR, dict_path
from .board import FakeBoard
from .cfs import FakeBox
from .machine import Machine
from .motors import MotorBus
from .traffic import Traffic

SLICE = 0.0005  # seconds of machine time per step of the simulation


class FakeHi:
    def __init__(self, cfg, scenario, dicts_dir=DICTS_DIR,
                 allow_cutter=False, box_time_scale=1.):
        self.traffic = Traffic()
        self.machine = Machine(cfg, scenario, self.traffic, allow_cutter)
        self.bus = MotorBus(self.machine, self.traffic, scenario)
        self.machine.bus = self.bus
        # A pretend CFS box, when the config has one
        self.box = None
        if 'hi_cfs' in cfg.sections:
            self.box = FakeBox(self.machine, self.traffic, self.bus.send,
                               box_time_scale)
            self.bus.box = self.box
        self.boards = {}
        self.stand_in = []
        for name in cfg.mcu_names():
            path = dict_path(dicts_dir, name)
            if not os.path.exists(path):
                raise ValueError("no command list for board %r (looked for"
                                 " %s)" % (name, path))
            b = FakeBoard(name, path, self.machine, self.traffic)
            self.boards[name] = b
            if b.stand_in:
                self.stand_in.append(name)
        self.machine.boards = self.boards
        self._stop = threading.Event()
        self._thread = None
        self.error = None

    def ports(self):
        return {name: b.port for name, b in self.boards.items()}

    def start(self):
        self._thread = threading.Thread(target=self._run, name='fake_hi',
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5.)
        for b in list(self.boards.values()) + [self.bus]:
            for fd in (b.master, b.slave):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _run(self):
        try:
            self._loop()
        except Exception as e:  # keep the reason for the report
            import traceback
            self.error = "fake_hi crashed: %s\n%s" % (
                e, traceback.format_exc())
            self.traffic.broken("fake_hi crashed: %s" % (e,))

    def _loop(self):
        parts = list(self.boards.values()) + [self.bus]
        last = time.monotonic()
        while not self._stop.is_set():
            ready, _, _ = select.select(parts, [], [], SLICE)
            for part in ready:
                part.read_input()
            now = time.monotonic()
            t = last
            while t < now:
                t = min(now, t + SLICE)
                for b in self.boards.values():
                    b.advance_steppers(t)
                for b in self.boards.values():
                    b.poll(t)
                self.machine.poll(t)
                self.bus.poll(t)
            last = now
