# Frames for the Creality Hi's CFS box (Creality's 4-spool box) on the
# shared RS-485 line. No Klipper code here.
#
#   f7 | address | length | first byte | function | data... | crc8
#
# The same frame as the X/Y motors (hi_motor_proto.crc8 is the right
# checksum). The length counts everything after it. A request's first byte
# is ff, except for the address functions a0..a3 and 0b (00). In a reply it
# is a status: 00 fine, 30 an event, others an error. (Hi log:
# hi_data/log_excerpts/cfs_change.txt, 143 frames, box firmware 1.2.2)
#
# Where the Hi log has nothing (finding the box and giving it its address,
# tags, % left), this follows gitstonelabs/creality-cfs-klipper (16309d8),
# which read the Hi's own open auto_addr_wrapper.py and captured a Hi. It is
# marked "Hi code" below.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import re
import struct

from .hi_motor_proto import crc8

HEAD = 0xf7
BOX = 0x01                     # Hi log: the box's address
BOX_BROADCAST = 0xfe           # Hi code: to all material boxes
EVERYONE = 0xff                # Hi code: 0b goes to every device
REQUEST = 0xff                 # Hi log: first byte of a request
ADDRESSING = 0x00              # Hi log/code: first byte of a0..a3, 0b
ST_OK, ST_EVENT = 0x00, 0x30   # Hi log
SLOT_BITS = (0x01, 0x02, 0x04, 0x08)    # Hi log: A, B, C, D
LETTERS = 'ABCD'
# Events in an 0a reply with status 30, one byte per slot (Hi log)
EVENTS = {1: 'put in', 2: 'taken out', 3: 'tag read'}
# Never sent: they drive the box's motors directly, reset it, or belong to
# its bootloader (work package section 2). Checked below, and the list of
# allowed requests has none of them anyway.
NEVER_FUNCS = frozenset([0x06, 0x07, 0x25, 0x56, 0xf0])
NEVER_ADDR = 0xeb

# How long each reply may take, seconds. Hi log: most replies within
# 0.4 s; 10 <slot> 00 00 took 4.4 s; 11 <slot> 00 0.8 s; 11 <slot> 01 is
# answered only when the unload is done, 10.7 s. Hi code: 14 can take 1 s.
TIMEOUTS = {'short': 2., 'load_arm': 15., 'unload_start': 5.,
            'unload_finish': 30., 'find': 1.}

# Data of every allowed request, by function (work package section 5).
_SLOT = [bytes([b]) for b in SLOT_BITS]
_ANY_SLOTS = [bytes([b]) for b in range(1, 16)]
_ALLOWED = {
    0x0a: [b''],                                  # state
    0x0e: [b'\x01'],                              # measuring wheel
    0x08: [b'\x00', b'\x01'],                     # slots with filament, hub
    0x05: [b''],                                  # buffer
    0x02: _ANY_SLOTS,                             # tags
    0x03: _ANY_SLOTS,                             # % left
    0x04: [b'\x00\x01'] + [s + b'\x00' for s in _SLOT],   # active slot
    0x0d: [b'\x0f\x00', b'\x0f\x01'],             # around a print
    0x0f: [b'\x00', b'\x01'],                     # around a print
    0x11: [s + h for s in _SLOT for h in (b'\x00', b'\x01')],   # unload
    0x10: [s + st for s in _SLOT for st in (                    # load
        b'\x00\x00', b'\x04\x00', b'\x05\x00', b'\x06\x00', b'\x07\x03')],
    0x14: [b''],                                  # version
}


def _allowed(addr, first, func, data):
    if addr == NEVER_ADDR or func in NEVER_FUNCS:
        return False
    data = bytes(data)
    if func == 0x0b:
        return addr == EVERYONE and first == ADDRESSING and data == b'\x01'
    if func == 0xa1:
        return (addr == BOX_BROADCAST and first == ADDRESSING
                and data == b'\xfe\xfe')
    if func == 0xa0:
        return (addr == BOX_BROADCAST and first == ADDRESSING
                and len(data) == 13 and data[0] == BOX)
    if func in (0xa2, 0xa3):
        return addr == BOX and first == ADDRESSING and data == b''
    return (addr == BOX and first == REQUEST
            and data in _ALLOWED.get(func, ()))


def build(func, data=b'', addr=BOX, first=REQUEST):
    """A request frame, only from the allowed list."""
    if not _allowed(addr, first, func, data):
        raise ValueError("box request %02x %02x %02x %s is not allowed"
                         % (addr, first, func, bytes(data).hex()))
    body = bytes([len(data) + 3, first, func]) + bytes(data)
    return bytes([HEAD, addr]) + body + bytes([crc8(body)])


def find_reply(buf, func, addrs=(BOX,)):
    """The reply to func in buf, from one of addrs. Returns ((status,
    data), rest) or (None, rest). Noise, bad checksums and other frames are
    skipped."""
    while True:
        start = buf.find(bytes([HEAD]))
        if start < 0:
            return None, b''
        buf = buf[start:]
        if len(buf) < 3:
            return None, buf
        total = buf[2] + 3
        if not 6 <= total <= 64:
            buf = buf[1:]
            continue
        if len(buf) < total:
            # A stray f7 can claim more bytes than will come
            reply, rest = find_reply(buf[1:], func, addrs)
            return reply, (rest if reply is not None else buf)
        frame = buf[:total]
        if crc8(frame[2:-1]) != frame[-1]:
            buf = buf[1:]
            continue
        buf = buf[total:]
        if frame[1] in addrs and frame[4] == func:
            return (frame[3], bytes(frame[5:-1])), buf


def slot_bit(letter):
    return SLOT_BITS[LETTERS.index(letter)]


def letters(bits):
    return [c for b, c in zip(SLOT_BITS, LETTERS) if bits & b]


def decode_state(data):
    """0a reply, status 00 (Hi log): temperature C, humidity %, a byte
    that is 01 just after slot A was unloaded (slot bits, meaning not
    known), and the mode: 02 a slot is active, 00 idle."""
    if len(data) != 4:
        raise ValueError("box state of %d bytes" % (len(data),))
    return {'temperature': data[0], 'humidity': data[1], 'flags': data[2],
            'mode': data[3]}


def decode_events(data):
    """0a reply, status 30 (Hi log): one byte per slot."""
    if len(data) != 4:
        raise ValueError("box event of %d bytes" % (len(data),))
    return {LETTERS[i]: EVENTS.get(b, 'event %d' % (b,))
            for i, b in enumerate(data) if b}


def decode_wheel(data):
    """0e 01 reply, and 10 <slot> 05 00: a big-endian float in mm, going
    down as filament goes in (Hi log)."""
    if len(data) != 4:
        raise ValueError("wheel reading of %d bytes" % (len(data),))
    return struct.unpack('>f', data)[0]


def decode_tags(data):
    """02 reply (Hi code): 'A:unknown;B:none;...'. none: empty, unknown: a
    spool without a tag, else the tag's label as the box gives it."""
    text = data.rstrip(b'\x00').decode('ascii', 'replace')
    out = {}
    for part in text.split(';'):
        if ':' in part:
            letter, label = part.split(':', 1)
            if letter.strip() in LETTERS:
                out[letter.strip()] = label.strip()
    return out


def decode_remain(data):
    """03 reply (Hi code): one byte per slot, % left, ff for a slot not
    asked about."""
    return {LETTERS[i]: b for i, b in enumerate(data[:4]) if b != 0xff}


def decode_version(data):
    """14 reply: version and serial number. Only the version is kept: the
    serial number must not reach logs or files."""
    m = re.search(rb'(\d+)\.(\d+)\.(\d+)', data)
    return m.group(0).decode() if m else None


# Flush, from two real changes (Hi log): (flush volume + nozzle volume 183)
# / 2.4 mm. 163 gave 144.17 mm in two parts [70, 74.17], 60 gave 101.25 mm
# in [70, 60]. First part 70 (box.cfg box_first_clean_length), the later
# ones between 60 and 80 (box_need_clean_length, box_need_clean_length_max).
NOZZLE_VOLUME = 183.
FLUSH_RATIO = 2.4
FIRST_PART, PART_MIN, PART_MAX = 70., 60., 80.
FLUSH_OTHER_COLOUR, FLUSH_SAME_COLOUR = 163., 60.


def flush_length(volume):
    return (volume + NOZZLE_VOLUME) / FLUSH_RATIO


def flush_parts(length):
    parts = [FIRST_PART]
    rest = length - FIRST_PART
    if rest > 1e-6:
        count = int(-(-rest // PART_MAX))
        parts += [max(rest / count, PART_MIN)] * count
    return parts
