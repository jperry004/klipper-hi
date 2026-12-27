# Frames for the Creality Hi's closed-loop X/Y motors (RS-485).
#
#   f7 | addr | len | status | func | payload... | crc8
#
# len counts every byte after itself. crc8 (poly 0x07) covers len..payload.
# Requests use status 0x00. A reply echoes func.
#
# Adapted from K2-OpenKlipper's k2_motor_proto.py (commit 97d9eca)
#   https://github.com/grant0013/K2-OpenKlipper
#   Copyright (C) 2026  Hark Tech
# which has portions adapted from Jacob10383's K2 Plus custom firmware
#   https://github.com/Jacob10383/k2-plus-custom-firmware
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import struct

HEAD = 0xf7
BROADCAST = 0xff

# The only requests this code may send, as (func, first argument).
# Source: K2 code, and all six are in a stock Hi's log. Function 07 writes the motor's permanent memory and must
# never be added here.
WAKE = (0x0e, 0x01)             # broadcast, no reply
READ_ADDR = (0x0e, 0x02)        # reply payload: own address
READ_STATUS = (0x0c, 0x0b)      # reply payload: errors u32, warnings u32
CLEAR_FAULTS = (0x0c, 0x05)     # no reply
STALL_HOMING = (0x11, 0x01)     # reply payload: 01
STALL_PRINTING = (0x11, 0x02)   # reply payload: 02
# Motor settings in working memory (function 06), gone at the next power-off.
# Hi log: stock reads each one (06 02 <id>), writes it if it differs
# (06 01 <id> <value>, echoed) and ends with 06 03 (answer 01).
SETTING_READ = (0x06, 0x02)
SETTING_WRITE = (0x06, 0x01)
SETTING_END = (0x06, 0x03)
ALLOWED = frozenset([WAKE, READ_ADDR, READ_STATUS, CLEAR_FAULTS,
                     STALL_HOMING, STALL_PRINTING, SETTING_END])

# The settings stock prints with, in stock's order, as (id, raw value):
# 2 bytes = integer, 4 = float32, little endian. Source: Hi log, the 19
# writes stock makes at its first start after every power-on (all 21 logged
# starts, 5 printers; hi_data/log_excerpts/motors_after_power_on.txt).
# Meanings: K2 docs. Nothing else may be written: never 09, 0a, 19 (factory
# calibration) or 5e (speed loop FAL, knocked K2 motors off the bus).
SETTINGS = {
    0x81: [
        (0x46, bytes.fromhex('0000c842')),  # position loop kp 100
        (0x56, bytes.fromhex('7b14ae3d')),  # speed loop kp 0.085
        (0x57, bytes.fromhex('00004842')),  # speed loop ki 50
        (0x66, bytes.fromhex('00000040')),  # current loop kp 2
        (0x6f, bytes.fromhex('9a99993f')),  # current loop FAL a 1.2
        (0x74, bytes.fromhex('00002041')),  # observer b0k 10
        (0xad, bytes.fromhex('0100')),      # protection on
        (0xbb, bytes.fromhex('9a99993e')),  # fault position error 0.3 rad
    ],
    0x82: [
        (0x29, bytes.fromhex('14ae473f')),  # resistance R 0.78
        (0x2a, bytes.fromhex('3480b73a')),  # inductance L 0.0014
        (0x2b, bytes.fromhex('a516ca3d')),  # Ke 0.098676
        (0x46, bytes.fromhex('0000c842')),  # position loop kp 100
        (0x56, bytes.fromhex('b81e853d')),  # speed loop kp 0.065
        (0x57, bytes.fromhex('00004842')),  # speed loop ki 50
        (0x66, bytes.fromhex('00000040')),  # current loop kp 2
        (0x6f, bytes.fromhex('9a99993f')),  # current loop FAL a 1.2
        (0x74, bytes.fromhex('00002041')),  # observer b0k 10
        (0xad, bytes.fromhex('0100')),      # protection on
        (0xbb, bytes.fromhex('9a99993e')),  # fault position error 0.3 rad
    ],
}
NEVER_WRITE = frozenset([0x09, 0x0a, 0x19, 0x5e])

STATUS_STALL = 0x01             # K2 code

# Bit names. Source: K2 code. Bit 8 was also seen in a Hi log (key789).
ERRORS = {
    0: "encoder jump",
    1: "encoder read error",
    2: "peak overcurrent",
    3: "continuous overcurrent",
    4: "hardware overcurrent",
    5: "over speed",
    6: "position out of range",
    7: "position command jump",
    8: "position tracking error",
    9: "motor check: abnormal value",
    10: "motor check: unstable",
    11: "motor check: phase not connected",
    12: "motor check: phase resistance mismatch",
    13: "motor check: other error",
}
WARNINGS = {
    0: "communication error",
    1: "motor power supply too low",
    2: "motor controller too hot",
}


def crc8(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xff if crc & 0x80 else crc << 1
    return crc


def setting_read(pid):
    return SETTING_READ + (pid,)


def setting_write(addr, pid):
    """The write of setting pid with stock's value, from the table only."""
    return SETTING_WRITE + (pid,) + tuple(dict(SETTINGS[addr])[pid])


def _allowed(addr, request):
    if request in ALLOWED:
        return True
    table = dict(SETTINGS.get(addr, ()))
    if len(request) < 3 or request[2] in NEVER_WRITE:
        return False
    if request[:2] == SETTING_READ:
        return len(request) == 3 and request[2] in table
    if request[:2] == SETTING_WRITE:
        return (request[2] in table
                and bytes(request[3:]) == table[request[2]])
    return False


def build_request(addr, request):
    if not _allowed(addr, request):
        raise ValueError("motor request %r is not allowed" % (request,))
    body = bytes((len(request) + 2, 0x00) + request)
    return bytes((HEAD, addr)) + body + bytes((crc8(body),))


def find_reply(buf, addr, func):
    """Find the reply from addr to func in buf. Returns (reply, rest): reply
    is (status, payload) or None, rest is what to keep for the next read.
    Noise, bad checksums and frames from others are skipped."""
    while True:
        start = buf.find(HEAD)
        if start < 0:
            return None, b''
        buf = buf[start:]
        if len(buf) < 3:
            return None, buf
        total = buf[2] + 3
        # Longest reply we ask for is 14 bytes
        if not 6 <= total <= 14:
            buf = buf[1:]
            continue
        if len(buf) < total:
            # A stray f7 can claim more bytes than will ever come, so look
            # for a whole reply further in before waiting for the rest
            reply, rest = find_reply(buf[1:], addr, func)
            return reply, (rest if reply is not None else buf)
        frame = buf[:total]
        if crc8(frame[2:-1]) != frame[-1]:
            buf = buf[1:]
            continue
        buf = buf[total:]
        if frame[1] == addr and frame[4] == func:
            return (frame[3], frame[5:-1]), buf


def setting_value(raw):
    """A setting's raw bytes as a number: 2 bytes integer, 4 float32."""
    if len(raw) == 2:
        return int.from_bytes(raw, 'little')
    if len(raw) == 4:
        return struct.unpack('<f', raw)[0]
    raise ValueError("setting value of %d bytes" % (len(raw),))


def setting_matches(raw, wanted):
    """Floats with 0.01%% slack: Y's 0x56 can read 0.064999."""
    try:
        have, want = setting_value(raw), setting_value(wanted)
    except ValueError:
        return False
    if len(raw) != len(wanted):
        return False
    if len(raw) == 2:
        return have == want
    return abs(have - want) <= abs(want) * 1e-4


def _bit_names(mask, names):
    return [names.get(bit, "unknown error (bit %d)" % (bit,))
            for bit in range(32) if mask & (1 << bit)]


def decode_status(status, payload):
    errors = int.from_bytes(payload[:4], 'little')
    warnings = int.from_bytes(payload[4:8], 'little')
    return {'ok': not errors,
            'stall': bool(status & STATUS_STALL),
            'errors': _bit_names(errors, ERRORS),
            'warnings': _bit_names(warnings, WARNINGS)}
