# A pretend CFS box (Creality's 4-spool box) on the pretend RS-485 line.
#
# Written from the real Hi log hi_data/log_excerpts/cfs_change.txt and
# section 5 of docs/CFS_WORK_PACKAGE.md, not from any driver, so that one
# misunderstanding can't end up in both. Where a fact comes from:
#   Hi log    cfs_change.txt (one Hi, one box, firmware 1.2.2)
#   Hi file   hi_data/config/box.cfg
#   Hi code   gitstonelabs/creality-cfs-klipper 16309d8, which read the Hi's
#             own open auto_addr_wrapper.py and captures from a Hi. Only
#             where our log has nothing: finding the box, tags, % left
#   fake      made up for the fake, not a fact about the Hi
#
# Frame: f7 <address> <length> <first byte> <function> <data...> <crc8>.
# The length counts everything after it. A request's first byte is ff (00
# for the address functions a0..a3 and 0b), a reply's is a status: 00 fine,
# 30 an event. Slots are bits: A 01, B 02, C 04, D 08. (Hi log)
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import struct
import time

from .motors import HEAD, crc8

BOX_ADDR = 0x01                      # Hi log
BOX_BROADCAST = 0xfe                 # Hi code: broadcast to material boxes
ALL_BROADCAST = 0xff                 # Hi code: 0b goes to every device
SLOT_BITS = (0x01, 0x02, 0x04, 0x08)  # Hi log
ST_OK, ST_EVENT = 0x00, 0x30         # Hi log
# Event codes, one byte per slot (Hi log)
EV_IN, EV_OUT, EV_TAG = 1, 2, 3
# Never to be sent to a box: they drive its motors directly, reset it, or
# belong to its bootloader (work package, section 2)
FORBIDDEN_FUNCS = {0x06: "box function 06", 0x07: "box function 07",
                   0x25: "box function 25", 0x56: "box function 56",
                   0xf0: "box function f0"}
FORBIDDEN_ADDR = 0xeb
# Every request the box may get (work package section 5), as (func, data
# length or None for "any listed")
ALLOWED = {
    0x0a: (0,), 0x0e: (1,), 0x08: (1,), 0x05: (0,), 0x02: (1,), 0x03: (1,),
    0x04: (2,), 0x0d: (2,), 0x0f: (1,), 0x11: (2,), 0x10: (3,), 0x14: (0,),
    0xa0: None, 0xa1: None, 0xa2: (0,), 0xa3: (0,), 0x0b: (1,),
}
# Real delays (Hi log). time_scale shortens them.
DELAY = {
    'reply': .015,                 # most replies
    'unload_start': .75,           # 11 <slot> 00
    'unload_finish': 10.7,         # 11 <slot> 01: answers only when done
    'unload_sensor_off': .7,       # head sensor goes off after 0.7 s
    'load_arm': 4.4,               # 10 <slot> 00 00
    'push': .04,                   # 10 <slot> 05 00
    'settle': .14,                 # 10 <slot> 06 00
    'finalize': .11,               # 10 <slot> 07 03
    'state': .02,                  # 0a
}
# fake: a push moves about 25 mm (the wheel moved 14 to 31 mm per push in
# the log); the head sensor sees the filament at the third push, as in both
# loads in the log
PUSHES_TO_SENSOR = 3
PUSH_MM = 25.
# fake: tube from the box to the head sensor (Hi code says about 400 mm on
# the printer it was measured on)
TUBE_MM = 400.
# fake: version and serial number. Real replies carry a real serial number,
# which must never be in this repo
VERSION_REPLY = b'1.2.2-FAKE-0000-0000\x00\x00'
FAKE_UNIID = bytes(range(0x10, 0x1c))     # fake, 12 bytes (Hi code: 12)
DEV_TYPE_BOX = 0x01                      # Hi code
# fake: box temperature and humidity (Hi log: 37 C, 32 %)
TEMP_C, HUMIDITY = 0x25, 0x20
# fake: below this a nozzle is cold for pushing or cutting filament
COLD_NOZZLE = 170.
# fake: where X presses the cutter. Stock saved cut_pos_x 279.60 on one
# Hi (work package), so the lever is felt a little before that
CUT_SWITCH_X = 278.5
CUT_SWITCH_PIN = ('nozzle_mcu', 'PB1')      # Hi file: box.cfg switch_pin
HEAD_SENSOR_PIN = ('nozzle_mcu', 'PB15')    # Hi file: filament_sensor


def frame(addr, status, func, data=b''):
    body = bytes([len(data) + 3, status, func]) + bytes(data)
    return bytes([HEAD, addr]) + body + bytes([crc8(body)])


class Slot:
    def __init__(self, letter):
        self.letter = letter
        self.present = False
        self.label = 'none'      # Hi code: none / unknown / a tag label
        self.remain = 0          # % left (Hi code, 03)
        self.spool_mm = 0.       # fake: filament left on the spool
        self.events = []


class FakeBox:
    """One box at address 01 (when addressed), on the motors' line."""
    def __init__(self, machine, traffic, send, time_scale=1.):
        self.machine = machine
        self.traffic = traffic
        self.send = send
        self.time_scale = time_scale
        self.powered = True
        self.addr = BOX_ADDR          # None until it is given one
        self.bootloader = False
        self.slots = [Slot(c) for c in 'ABCD']
        self.hub = None               # slot index whose filament is in the hub
        # Where the filament of the hub slot is: 'tube', 'head' (at the
        # sensor, gears not yet), 'gears' (the extruder holds it)
        self.tip = None
        self.active = None            # 04 <slot> 00
        self.mode = 0x00              # Hi log: 02 prints, 00 idle
        self.last_unload_bits = 0
        self.buffer = 0x00            # Hi log: 00 middle
        self.wheel = -179242.7        # Hi log: one real reading, mm
        self.following = False        # 0f 01 .. 0f 00 (Hi log)
        self.preloading = None
        self.held = None              # (due, reply frame, action) or None
        self.load_slot = None
        self.pushes = 0
        self.unloading = None
        self.e_seen = None
        self.tail_mm = None           # spool ran out: filament left behind
        self.requests = []            # (time, request hex) as received
        # Trouble, set by tests
        self.silent = False           # never answers
        self.late = 0.                # extra seconds before every reply
        self.bad_crc = False          # every reply with a wrong checksum
        self.jam_in = False           # loads never reach the head sensor
        self.stuck_out = False        # unload never lets go of the head
        self.head_sensor = machine.head_filament

    # ---- set up by tests
    def put_spool(self, letter, label='unknown', remain=100, mm=100000.,
                  event=True):
        s = self.slots['ABCD'.index(letter)]
        s.present, s.label, s.remain, s.spool_mm = True, label, remain, mm
        if event:
            s.events.append(EV_IN)
            if label not in ('unknown', 'none'):
                s.events.append(EV_TAG)

    def take_spool(self, letter):
        i = 'ABCD'.index(letter)
        s = self.slots[i]
        s.present, s.label, s.remain, s.spool_mm = False, 'none', 0, 0.
        s.events.append(EV_OUT)

    def load_head(self, letter):
        """Start with this slot's filament in the head, as after a load."""
        self.hub = 'ABCD'.index(letter)
        self.tip = 'gears'
        self.set_head(True)

    def power_cycle(self, bootloader=False):
        """Power off and on: the box forgets its address (work package)."""
        self.addr = None
        self.bootloader = bootloader
        self.held = None
        self.following = False
        self.active = None
        self.mode = 0x00

    def scale(self, name):
        return DELAY[name] * self.time_scale + self.late

    # ---- the head
    def set_head(self, present):
        if present != self.head_sensor:
            self.traffic.note("fake: head filament sensor %s"
                              % ('on' if present else 'off',))
        self.head_sensor = present
        self.machine.head_filament = present

    def nozzle_temp(self):
        h = self.machine.heaters.get('extruder')
        return h.temp if h is not None else 0.

    def holding(self):
        """Holding a reply that takes long (over half a second): nothing
        may move then. Stock asks for the state every 4 s in a print while
        the head moves, and that reply is quick (Hi log)."""
        return self.held is not None and self.held[3]

    def busy(self):
        return self.held is not None

    # ---- wire
    def handle(self, raw):
        """A whole frame for the box (crc already checked). Returns True if
        it was the box's."""
        addr, status, func = raw[1], raw[3], raw[4]
        data = raw[5:-1]
        if addr == FORBIDDEN_ADDR:
            self.traffic.broken("frame sent to address eb (box bootloader):"
                                " %s" % (raw.hex(' '),))
            return True
        if not (addr in (BOX_ADDR, BOX_BROADCAST)
                or (addr == ALL_BROADCAST and func == 0x0b)):
            return False
        self.requests.append((time.monotonic(), raw.hex(' ')))
        self.traffic.record('box', 'in', raw.hex(' '), func=func)
        if func in FORBIDDEN_FUNCS:
            self.traffic.broken("%s sent to the box: %s"
                                % (FORBIDDEN_FUNCS[func], raw.hex(' ')))
            return True
        if func not in ALLOWED or (ALLOWED[func] is not None
                                   and len(data) not in ALLOWED[func]):
            self.traffic.broken("box request not on the allowed list: %s"
                                % (raw.hex(' '),))
            return True
        want_first = 0x00 if func in (0xa0, 0xa1, 0xa2, 0xa3, 0x0b) else 0xff
        if status != want_first:
            self.traffic.broken("box request with first byte %02x, not %02x:"
                                " %s" % (status, want_first, raw.hex(' ')))
            return True
        if not self.powered or self.silent:
            return True
        if self.held is not None:
            # The real box holds one reply at a time; stock waits for it
            self.traffic.broken("request sent while the box held a reply: %s"
                                % (raw.hex(' '),))
            return True
        if self.bootloader:
            if func == 0x0b and data == b'\x01':
                self.bootloader = False
                self.traffic.note("fake: box left its bootloader")
            return True
        if func in (0xa0, 0xa1, 0xa2, 0xa3, 0x0b):
            self.addressing(addr, func, data)
            return True
        if addr != BOX_ADDR or self.addr != BOX_ADDR:
            return True     # not addressed: it doesn't answer
        self.request(func, data)
        return True

    def reply_later(self, delay, func, data=b'', status=ST_OK, action=None,
                    addr=BOX_ADDR):
        reply = frame(addr, status, func, data)
        if self.bad_crc:
            reply = reply[:-1] + bytes([reply[-1] ^ 0x5a])
        self.held = (time.monotonic() + delay, reply, action, delay > .5)

    def poll(self, t):
        now = time.monotonic()
        if self.held is not None and now >= self.held[0]:
            due, reply, action, long = self.held
            self.held = None
            if action is not None:
                action()
            self.traffic.record('box', 'out', reply.hex(' '))
            self.send(reply)
        self.follow_extruder()
        if (self.unloading is not None and self.head_sensor
                and not self.stuck_out
                and now >= self.unloading + self.scale('unload_sensor_off')):
            self.set_head(False)

    # ---- filament moved by the extruder
    def follow_extruder(self):
        e = self.machine.pos.get('e', 0.)
        if self.e_seen is None:
            self.e_seen = e
            return
        de, self.e_seen = e - self.e_seen, e
        if not de:
            return
        if self.tail_mm is not None:
            # A spool ran empty: its end goes down the tube
            self.tail_mm -= de
            if self.tail_mm <= 0 and self.hub is None:
                self.tail_mm = None
                self.set_head(False)
        if self.hub is None or self.tip != 'gears':
            return
        # The wheel goes down as filament goes in (Hi log)
        self.wheel -= de
        s = self.slots[self.hub]
        s.spool_mm -= de
        if s.spool_mm <= 0:
            # The end leaves the box: its hub is free, the tube is not
            self.traffic.note("fake: slot %s ran empty" % (s.letter,))
            s.present, s.label, s.remain = False, 'none', 0
            s.events.append(EV_OUT)
            self.hub = None
            self.tail_mm = TUBE_MM

    # ---- functions
    def addressing(self, addr, func, data):
        # Hi code (the Hi's own auto_addr): 0b 01 to all wakes boxes from
        # their loader, a1 to fe finds one (type, mode, id), a0 to fe gives
        # an address to an id, a2/a3 to the address check it
        if func == 0x0b:
            return
        if func == 0xa1 and addr == BOX_BROADCAST and self.addr is None:
            self.reply_later(self.scale('reply'), 0xa1,
                             bytes([DEV_TYPE_BOX, 0x00]) + FAKE_UNIID,
                             addr=BOX_BROADCAST)
        elif (func == 0xa0 and addr == BOX_BROADCAST and len(data) == 13
                and data[1:] == FAKE_UNIID):
            self.addr = data[0]
            self.reply_later(self.scale('reply'), 0xa0,
                             bytes([DEV_TYPE_BOX, 0x00]) + FAKE_UNIID,
                             addr=BOX_BROADCAST)
        elif func in (0xa2, 0xa3) and addr == BOX_ADDR == self.addr:
            self.reply_later(self.scale('reply'), func,
                             bytes([DEV_TYPE_BOX, 0x00]) + FAKE_UNIID)

    def present_bits(self):
        return sum(b for b, s in zip(SLOT_BITS, self.slots) if s.present)

    def request(self, func, data):
        r = self.reply_later
        if func == 0x0a:
            events = [s.events.pop(0) if s.events else 0 for s in self.slots]
            if any(events):
                r(self.scale('state'), 0x0a, bytes(events), status=ST_EVENT)
                return
            third, self.last_unload_bits = self.last_unload_bits, 0
            r(self.scale('state'), 0x0a,
              bytes([TEMP_C, HUMIDITY, third, self.mode]))
        elif func == 0x0e and data == b'\x01':
            r(self.scale('reply'), 0x0e, struct.pack('>f', self.wheel))
        elif func == 0x08 and data == b'\x00':
            r(self.scale('reply'), 0x08, bytes([self.present_bits()]))
        elif func == 0x08 and data == b'\x01':
            r(self.scale('reply'), 0x08,
              bytes([SLOT_BITS[self.hub] if self.hub is not None else 0]))
        elif func == 0x05:
            r(self.scale('reply'), 0x05, bytes([self.buffer]))
        elif func == 0x02:
            text = ''.join('%s:%s;' % (s.letter, s.label)
                           for b, s in zip(SLOT_BITS, self.slots)
                           if data[0] & b)
            r(self.scale('reply'), 0x02, text.encode('ascii'))
        elif func == 0x03:
            r(self.scale('reply'), 0x03, bytes(
                (s.remain if s.present else 0) if data[0] & b else 0xff
                for b, s in zip(SLOT_BITS, self.slots)))
        elif func == 0x04:
            self.set_active(data)
        elif func == 0x0d:
            self.preloading = bytes(data)
            r(self.scale('reply'), 0x0d)
        elif func == 0x0f:
            self.following = data == b'\x01'
            r(self.scale('reply'), 0x0f)
        elif func == 0x11:
            self.unload(data)
        elif func == 0x10:
            self.load(data)
        elif func == 0x14:
            r(self.scale('reply'), 0x14, VERSION_REPLY)
        else:
            self.traffic.broken("box request with data the fake doesn't"
                                " know: %02x %s" % (func, bytes(data).hex()))

    def slot_of(self, bits):
        if bits not in SLOT_BITS:
            self.traffic.broken("box request for slots %02x, not one slot"
                                % (bits,))
            return None
        return SLOT_BITS.index(bits)

    def set_active(self, data):
        # Hi log: 04 00 01 before each unload, 04 <slot> 00 after each load
        if data == b'\x00\x01':
            self.active = None
            self.mode = 0x00
        elif data[1] == 0x00:
            i = self.slot_of(data[0])
            if i is None:
                return
            self.active = i
            self.mode = 0x02
        else:
            self.traffic.broken("box request 04 %s the fake doesn't know"
                                % (bytes(data).hex(),))
            return
        self.reply_later(self.scale('reply'), 0x04)

    def unload(self, data):
        i = self.slot_of(data[0])
        if i is None:
            return
        if self.active is not None:
            self.traffic.broken("unload while a slot is active (no 04 00 01"
                                " first)")
        if data[1] == 0x00:
            self.reply_later(self.scale('unload_start'), 0x11)
            return
        if data[1] != 0x01:
            self.traffic.broken("unload stage %02x" % (data[1],))
            return
        if self.hub is not None and self.hub != i:
            self.traffic.broken("unload of slot %s, but slot %s is in the"
                                " hub" % ('ABCD'[i], 'ABCD'[self.hub]))
        if self.head_sensor and self.nozzle_temp() < COLD_NOZZLE:
            self.traffic.broken("box pulled filament out of a cold nozzle")
        self.unloading = time.monotonic()

        def done():
            self.unloading = None
            self.last_unload_bits = SLOT_BITS[i]
            if self.stuck_out:
                return
            self.set_head(False)
            self.hub = self.tip = None
            self.tail_mm = None
        self.reply_later(self.scale('unload_finish'), 0x11, action=done)

    def load(self, data):
        i = self.slot_of(data[0])
        if i is None:
            return
        stage = bytes(data[1:])
        s = self.slots[i]
        if stage == b'\x00\x00':
            self.load_slot, self.pushes = i, 0
            if self.hub is not None and self.hub != i and self.tip != 'tube':
                self.traffic.broken("load of slot %s while slot %s is still"
                                    " in the head" % ('ABCD'[i],
                                                      'ABCD'[self.hub]))
            self.reply_later(self.scale('load_arm'), 0x10, b'\x00')
        elif stage == b'\x04\x00':
            self.reply_later(self.scale('reply'), 0x10)
        elif stage == b'\x05\x00':
            if self.load_slot != i:
                self.traffic.broken("load push for slot %s without 10 %02x"
                                    " 00 00" % ('ABCD'[i], data[0]))
            if s.present and not self.jam_in:
                self.pushes += 1
                self.wheel -= PUSH_MM
                if self.hub is None or self.tip == 'tube':
                    self.hub, self.tip = i, 'tube'
                if self.pushes >= PUSHES_TO_SENSOR and self.tip == 'tube':
                    if self.nozzle_temp() < COLD_NOZZLE:
                        self.traffic.broken("box pushed filament into a"
                                            " cold head")
                    self.tip = 'head'
                    self.set_head(True)
            self.reply_later(self.scale('push'), 0x10,
                             struct.pack('>f', self.wheel))
        elif stage == b'\x06\x00':
            if not self.head_sensor:
                self.traffic.broken("load stage 06 before the head sensor"
                                    " saw filament")
            self.reply_later(self.scale('settle'), 0x10)
        elif stage == b'\x07\x03':
            if self.tip == 'head':
                self.tip = 'gears'
            self.load_slot = None
            self.reply_later(self.scale('finalize'), 0x10)
        else:
            self.traffic.broken("load stage %s the fake doesn't know"
                                % (stage.hex(),))

    def status(self):
        return {'addr': self.addr, 'hub': self.hub, 'tip': self.tip,
                'active': self.active, 'following': self.following,
                'present': self.present_bits(), 'head': self.head_sensor,
                'wheel': self.wheel}
