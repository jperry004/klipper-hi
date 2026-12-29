# The pretend CFS box (fake_hi/fakehi/cfs.py), checked against the real
# Hi log cfs_change.txt. No Klipper here: frames go straight in.
# Run from the repo root: python3 -m unittest discover tests
import pathlib
import struct
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "fake_hi"))
sys.path.insert(0, str(pathlib.Path(__file__).parent))

import cfs_log  # noqa: E402
from fakehi import cfs  # noqa: E402
from fakehi.motors import crc8  # noqa: E402
from fakehi.traffic import Traffic  # noqa: E402

SCALE = .01


class Heater:
    temp = 250.


class Machine:
    def __init__(self):
        self.heaters = {'extruder': Heater()}
        self.pos = {'e': 0.}
        self.head_filament = False


def request(func, data=b'', addr=0x01, first=0xff):
    body = bytes([len(data) + 3, first, func]) + bytes(data)
    return bytes([0xf7, addr]) + body + bytes([crc8(body)])


class FakeBoxTest(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.traffic = Traffic()
        self.out = []
        self.box = cfs.FakeBox(self.machine, self.traffic, self.out.append,
                               SCALE)
        for letter in 'ABCD':
            self.box.put_spool(letter, event=False)

    def ask(self, frame, wait=1.):
        """Send a request, return its reply (or None)."""
        self.out.clear()
        self.box.handle(frame)
        end = time.monotonic() + wait
        while not self.out and time.monotonic() < end:
            self.box.poll(0.)
            time.sleep(.001)
        return self.out[0] if self.out else None

    def assert_clean(self):
        self.assertEqual(self.traffic.broken_rules, [])

    def test_every_log_frame_is_whole(self):
        count = 0
        for part in cfs_log.parts():
            for t, kind, f in cfs_log.frames(part):
                self.assertEqual(f[0], 0xf7)
                self.assertEqual(f[2], len(f) - 3, f.hex())
                self.assertEqual(crc8(f[2:-1]), f[-1], f.hex())
                count += 1
        self.assertEqual(count, 143)

    def replay(self, part, start=None, end=None):
        """Send stock's requests of a part, as stock did: one at a time,
        each after the reply to the one before."""
        log = cfs_log.frames(part)
        answers = []
        for f in cfs_log.requests(part, start, end):
            reply = self.ask(f, wait=20.)
            self.assertIsNotNone(reply, "no reply to %s" % (f.hex(' '),))
            self.assertEqual(crc8(reply[2:-1]), reply[-1])
            answers.append((f, reply))
            # The real reply to the same request, for its shape
            real = [r for t, k, r in log if k == 'BOX' and r[4] == f[4]]
            if f[4] in (0x0a, 0x0e) or (f[4] == 0x10 and f[6] == 0x05):
                # Readings: same function and length
                self.assertTrue(any(len(r) == len(reply) for r in real),
                                (f.hex(' '), reply.hex(' ')))
            else:
                self.assertIn(reply, real, (f.hex(' '), reply.hex(' ')))
        return answers

    def test_part_2_load_into_an_empty_head(self):
        self.replay(2)
        self.assert_clean()
        self.assertTrue(self.machine.head_filament)
        self.assertEqual(self.box.status()['hub'], 0)
        self.assertEqual(self.box.active, 0)

    def test_part_1_change_a_to_b(self):
        self.box.load_head('A')
        self.box.active = 0
        answers = self.replay(1)
        self.assert_clean()
        self.assertTrue(self.machine.head_filament)
        self.assertEqual(self.box.hub, 1)
        # 08 01 named slot A in the hub before the unload
        hub = [r for f, r in answers if f[4:6] == b'\x08\x01']
        self.assertEqual(hub[0][5], 0x01)

    def test_unload_holds_its_reply_and_frees_the_head(self):
        self.box.load_head('A')
        self.ask(request(0x04, b'\x00\x01'))
        self.ask(request(0x11, b'\x01\x00'))
        start = time.monotonic()
        self.box.handle(request(0x11, b'\x01\x01'))
        self.out.clear()
        off = None
        while not self.out:
            self.box.poll(0.)
            if off is None and not self.machine.head_filament:
                off = time.monotonic() - start
            time.sleep(.001)
        took = time.monotonic() - start
        self.assertAlmostEqual(took, 10.7 * SCALE, delta=.03)
        self.assertAlmostEqual(off, .7 * SCALE, delta=.02)
        self.assertIsNone(self.box.hub)
        self.assert_clean()

    def test_the_box_holds_one_reply_at_a_time(self):
        self.box.load_head('A')
        self.box.handle(request(0x04, b'\x00\x01'))
        self.box.handle(request(0x0a))
        self.assertIn("request sent while the box held a reply",
                      self.traffic.broken_rules[0])

    def test_wheel_follows_the_extruder(self):
        self.box.load_head('A')
        before = struct.unpack('>f', self.ask(request(0x0e, b'\x01'))[5:9])[0]
        self.box.poll(0.)
        self.machine.pos['e'] += 70.
        self.box.poll(0.)
        after = struct.unpack('>f', self.ask(request(0x0e, b'\x01'))[5:9])[0]
        # Hi log: 70 mm of flush moved it 69.1, down
        self.assertAlmostEqual(before - after, 70., delta=.1)

    def test_events_once_then_normal(self):
        self.box.take_spool('B')
        reply = self.ask(request(0x0a))
        self.assertEqual(reply[3], 0x30)
        self.assertEqual(reply[5:9], bytes([0, cfs.EV_OUT, 0, 0]))
        self.assertEqual(self.ask(request(0x0a))[3], 0x00)
        self.box.put_spool('C', label='PETG')
        self.assertEqual(self.ask(request(0x0a))[5:9], bytes([0, 0, 1, 0]))
        self.assertEqual(self.ask(request(0x0a))[5:9], bytes([0, 0, 3, 0]))
        self.assertEqual(self.ask(request(0x08, b'\x00'))[5], 0x0d)

    def test_tags_and_remain(self):
        self.box.put_spool('A', label='PLA', remain=40, event=False)
        reply = self.ask(request(0x02, b'\x0f'))
        self.assertEqual(reply[5:-1], b'A:PLA;B:unknown;C:unknown;D:unknown;')
        reply = self.ask(request(0x03, b'\x03'))
        self.assertEqual(reply[5:-1], bytes([40, 100, 0xff, 0xff]))

    def test_silent_late_and_bad_checksum(self):
        self.box.silent = True
        self.assertIsNone(self.ask(request(0x0a), wait=.1))
        self.box.silent = False
        self.box.late = .2
        start = time.monotonic()
        self.assertIsNotNone(self.ask(request(0x0a)))
        self.assertGreater(time.monotonic() - start, .2)
        self.box.late = 0.
        self.box.bad_crc = True
        reply = self.ask(request(0x0a))
        self.assertNotEqual(crc8(reply[2:-1]), reply[-1])

    def load(self, letter, pushes=6):
        bit = bytes([1 << 'ABCD'.index(letter)])
        self.ask(request(0x10, bit + b'\x00\x00'))
        self.ask(request(0x10, bit + b'\x04\x00'))
        for i in range(pushes):
            self.ask(request(0x10, bit + b'\x05\x00'))
            if self.machine.head_filament:
                return True
        return False

    def test_jam_on_the_way_in(self):
        self.box.jam_in = True
        self.assertFalse(self.load('A'))
        self.assertFalse(self.machine.head_filament)

    def test_wont_let_go_on_the_way_out(self):
        self.box.stuck_out = True
        self.box.load_head('A')
        self.ask(request(0x04, b'\x00\x01'))
        self.ask(request(0x11, b'\x01\x00'))
        self.assertIsNotNone(self.ask(request(0x11, b'\x01\x01'), wait=2.))
        self.assertTrue(self.machine.head_filament)

    def test_runs_empty_in_a_print(self):
        self.box.put_spool('A', mm=100., event=False)
        self.box.load_head('A')
        self.box.poll(0.)
        self.machine.pos['e'] += 150.
        self.box.poll(0.)
        # The end left the box; the tube still feeds the head
        self.assertTrue(self.machine.head_filament)
        self.assertEqual(self.ask(request(0x0a))[5:9], bytes([2, 0, 0, 0]))
        self.assertEqual(self.ask(request(0x08, b'\x00'))[5], 0x0e)
        self.machine.pos['e'] += cfs.TUBE_MM
        self.box.poll(0.)
        self.assertFalse(self.machine.head_filament)
        # A new slot loads behind the rest in the head
        self.assertTrue(self.load('B'))
        self.assert_clean()

    def test_power_loss_forgets_the_address(self):
        self.box.power_cycle()
        self.assertIsNone(self.ask(request(0x0a), wait=.1))
        info = self.ask(request(0xa1, b'\xfe\xfe', addr=0xfe, first=0x00))
        uniid = info[7:-1]
        self.assertEqual(len(uniid), 12)
        self.ask(request(0xa0, b'\x01' + uniid, addr=0xfe, first=0x00))
        self.assertIsNotNone(self.ask(request(0xa2, first=0x00)))
        self.assertIsNotNone(self.ask(request(0x0a)))
        self.assert_clean()

    def test_bootloader_needs_0b_first(self):
        self.box.power_cycle(bootloader=True)
        self.assertIsNone(self.ask(request(0xa1, b'\xfe\xfe', addr=0xfe,
                                           first=0x00), wait=.1))
        self.box.handle(request(0x0b, b'\x01', addr=0xff, first=0x00))
        self.assertIsNotNone(self.ask(request(0xa1, b'\xfe\xfe', addr=0xfe,
                                              first=0x00)))

    def test_forbidden_and_unknown_requests_are_broken_rules(self):
        for func in (0x06, 0x07, 0x25, 0x56, 0xf0):
            self.box.handle(request(func, b'\x01'))
        self.box.handle(request(0x0a, addr=0xeb))
        self.box.handle(request(0x09))
        self.box.handle(request(0x0a, first=0x00))
        rules = "\n".join(self.traffic.broken_rules)
        for text in ("box function 06", "box function 07", "box function 25",
                     "box function 56", "box function f0", "address eb",
                     "not on the allowed list", "first byte 00"):
            self.assertIn(text, rules)

    def test_cold_nozzle_is_a_broken_rule(self):
        self.machine.heaters['extruder'].temp = 25.
        self.load('A')
        self.assertIn("box pushed filament into a cold head",
                      self.traffic.broken_rules)


if __name__ == '__main__':
    unittest.main()
