# Test helper: a tiny pretend Klipper host that talks to one fake board over
# its pseudo-terminal, block by block. Only for tests/test_fake_hi*.py.
# (Not a test itself.)
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import os
import select
import time

import msgproto  # klippy is on the path once fakehi is imported


class FakeHost:
    def __init__(self, board):
        self.board = board
        self.parser = board.parser
        self.seq = 0
        os.set_blocking(board.slave, False)
        self.inbuf = b''

    def send(self, *msgs):
        cmd = []
        for m in msgs:
            cmd += self.parser.create_command(m)
        out = [msgproto.MESSAGE_MIN + len(cmd),
               (self.seq & msgproto.MESSAGE_SEQ_MASK) | msgproto.MESSAGE_DEST]
        out += cmd
        out += msgproto.crc16_ccitt(out)
        out.append(msgproto.MESSAGE_SYNC)
        self.seq += 1
        os.write(self.board.slave, bytes(out))
        time.sleep(0.01)
        self.board.read_input()
        return self.read()

    def read(self, quiet=0.05, limit=0.5):
        # A pty passes data on a moment later, so wait until it goes quiet
        end = time.monotonic() + limit
        last = time.monotonic()
        while time.monotonic() < end and time.monotonic() - last < quiet:
            r, _, _ = select.select([self.board.slave], [], [], 0.005)
            if r:
                try:
                    self.inbuf += os.read(self.board.slave, 65536)
                    last = time.monotonic()
                except (BlockingIOError, OSError):
                    pass
        msgs = []
        while True:
            n = self.parser.check_packet(self.inbuf)
            if n <= 0:
                break
            block = self.inbuf[:n]
            self.inbuf = self.inbuf[n:]
            pos = msgproto.MESSAGE_HEADER_SIZE
            end = n - msgproto.MESSAGE_TRAILER_SIZE
            while pos < end:
                msgid, _ = self.parser.msgid_parser.parse(block, pos)
                mid = self.parser.messages_by_id[msgid]
                params, pos = mid.parse(block, pos)
                params['#name'] = mid.name
                msgs.append(params)
        return msgs
