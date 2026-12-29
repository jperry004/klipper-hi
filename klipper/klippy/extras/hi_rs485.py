# The Creality Hi's RS-485 line, shared by everything on it
#
# /dev/ttyS5 carries the X and Y motors (0x81, 0x82) and the CFS box (0x01)
# (Hi file: printer.cfg and box.cfg both use /dev/ttyS5 at 230400). Only one
# program may open the port, and only one request may be on the line at a
# time: a box reply can take 11 s (Hi log, cfs_change.txt), and nothing may
# talk meanwhile. So this module owns the port and one lock, and knows
# nothing about motors or boxes. hi_motor creates it (from its own serial
# and baud options); others look it up as printer object 'hi_rs485'.
#
# Waiting is done with reactor.pause, so heaters, the web side and Pause go
# on while a reply is awaited.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import logging
import termios

import serial

# termios.error is not an OSError
LINE_ERRORS = (OSError, ValueError, termios.error)
# How often to look for a reply that hasn't come yet
READ_STEP = .005
# Bytes on the line between frames, after a request without reply
SEND_SETTLE = .050


class Line:
    def __init__(self, printer, port, baud):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.port = port
        self.baud = baud
        self.serial = None
        self.lock = self.reactor.mutex()
        # Called once, as soon as the line is free again
        self._when_free = []
        self.held_since = None
        self.longest_hold = 0.
        printer.register_event_handler('klippy:disconnect', self.close)

    # The lock. "with line:" holds it for several requests in a row
    def __enter__(self):
        self.lock.__enter__()
        self.held_since = self.reactor.monotonic()
        return self

    def __exit__(self, *args):
        held = self.reactor.monotonic() - (self.held_since or 0.)
        self.longest_hold = max(self.longest_hold, held)
        self.held_since = None
        self.lock.__exit__(*args)
        waiting, self._when_free = self._when_free, []
        for callback in waiting:
            self.reactor.register_callback(callback)

    def test(self):
        """True while someone holds the line."""
        return self.lock.test()

    def when_free(self, callback):
        """Run callback(eventtime) once the line is free again. Something
        that found the line busy uses this, so a check it skipped is not
        lost while a long box reply holds the line."""
        if not self.test():
            self.reactor.register_callback(callback)
        elif callback not in self._when_free:
            self._when_free.append(callback)

    def close(self):
        if self.serial is not None:
            self.serial.close()
            self.serial = None

    def _error(self, e):
        return self.printer.command_error(
            "Motor line %s failed: %s" % (self.port, e))

    def _write(self, frame):
        try:
            if self.serial is None:
                self.serial = serial.Serial(self.port, self.baud, timeout=0,
                                            exclusive=True)
            self.serial.reset_input_buffer()
            self.serial.write(frame)
        except LINE_ERRORS as e:
            raise self._error(e)

    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)

    def send(self, frame):
        """Send a frame that gets no reply."""
        with self:
            self._write(frame)
            self._pause(SEND_SETTLE)

    def query(self, frame, find, timeout, attempts=1):
        """Send frame and wait up to timeout for a reply. find(buf) returns
        (reply, rest) with reply None until a whole reply is in buf.
        Returns the reply, or None when none came."""
        with self:
            for attempt in range(attempts):
                self._write(frame)
                deadline = self.reactor.monotonic() + timeout
                buf = b''
                while self.reactor.monotonic() < deadline:
                    self._pause(READ_STEP)
                    try:
                        buf += self.serial.read(256)
                    except LINE_ERRORS as e:
                        raise self._error(e)
                    reply, buf = find(buf)
                    if reply is not None:
                        return reply
                if attempts > 1:
                    logging.info("hi_rs485: no reply to %s (try %d of %d)",
                                 frame.hex(), attempt + 1, attempts)
        return None

