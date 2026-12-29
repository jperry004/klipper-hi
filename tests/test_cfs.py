# The CFS box driver (hi_cfs, hi_cfs_proto, config/cfs.cfg): fast checks
# of the frames, then the real Klipper with the Hi config and cfs.cfg on the
# live fake Hi, with the pretend box from fake_hi/fakehi/cfs.py.
# Slow: set FAKE_HI_SKIP_LIVE=1 to run only the fast checks.
# Run from the repo root: python3 -m unittest discover tests
import os
import pathlib
import re
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import cfs_log  # noqa: E402
import test_hi_config as hi_config  # noqa: E402
from extras import hi_cfs_proto as proto  # noqa: E402
from fakehi.config import Config, copy_for_fake  # noqa: E402
from fakehi.hi import FakeHi  # noqa: E402
from fakehi.klipper_api import Klippy, KlipperError  # noqa: E402
from fakehi.scenarios import Scenario  # noqa: E402

ROOT = hi_config.ROOT
# The pretend box answers this much faster than a real one
SCALE = .2
# Stock saved this on one Hi (work package)
CUT_X = 279.6


class ProtoTest(unittest.TestCase):
    def test_stock_requests_can_be_built(self):
        # Every request stock sent in the log, from the allowed list
        for part in cfs_log.parts():
            for f in cfs_log.requests(part):
                self.assertEqual(proto.build(f[4], f[5:-1]), f, f.hex(' '))

    def test_forbidden_requests_cant_be_built(self):
        for func in (0x06, 0x07, 0x25, 0x56, 0xf0):
            for data in (b'', b'\x01', b'\x01\x00'):
                with self.assertRaises(ValueError):
                    proto.build(func, data)
        with self.assertRaises(ValueError):
            proto.build(0x0a, addr=0xeb)
        with self.assertRaises(ValueError):
            proto.build(0x11, b'\x03\x00')      # two slots at once
        with self.assertRaises(ValueError):
            proto.build(0x10, b'\x01\x08\x00')  # a stage nobody uses
        allowed = 0
        for func in range(256):
            for data in [b''] + [bytes([b]) for b in range(256)]:
                try:
                    proto.build(func, data)
                    allowed += 1
                except ValueError:
                    pass
        # 0a, 05, 14, 0e 01, 08 00/01, 02 and 03 with 15 slot sets, 0f 00/01
        self.assertEqual(allowed, 3 + 1 + 2 + 30 + 2)

    def test_replies_from_the_log(self):
        for t, kind, f in cfs_log.frames(1):
            if kind == 'BOX':
                reply, rest = proto.find_reply(b'\x00\xf7' + f, f[4])
                self.assertEqual(reply, (f[3], f[5:-1]))
        state = bytes.fromhex("f7 01 07 00 0a 25 20 00 02 03")
        (status, data), rest = proto.find_reply(state, 0x0a)
        self.assertEqual(proto.decode_state(data),
                         {'temperature': 37, 'humidity': 32, 'flags': 0,
                          'mode': 2})
        wheel = bytes.fromhex("f7 01 07 00 0e c8 2f 0a ac 90")
        (status, data), rest = proto.find_reply(wheel, 0x0e)
        # Hi log: measuring_wheel = -179242
        self.assertEqual(int(proto.decode_wheel(data)), -179242)
        event = bytes.fromhex("f7 01 07 30 0a 00 02 00 00 bd")
        (status, data), rest = proto.find_reply(event, 0x0a)
        self.assertEqual(status, proto.ST_EVENT)
        self.assertEqual(proto.decode_events(data), {'B': 'taken out'})
        bad = state[:-1] + b'\x00'
        self.assertIsNone(proto.find_reply(bad, 0x0a)[0])

    def test_flush_as_stock(self):
        # Hi log: 163 gave 144.17 in [70, 74.17], 60 gave 101.25 in [70, 60]
        self.assertAlmostEqual(proto.flush_length(163), 144.1667, places=3)
        self.assertAlmostEqual(proto.flush_length(60), 101.25)
        parts = proto.flush_parts(proto.flush_length(163))
        self.assertEqual([round(p, 2) for p in parts], [70, 74.17])
        self.assertEqual(proto.flush_parts(101.25), [70, 60])
        self.assertEqual(proto.flush_parts(60), [70])
        self.assertEqual(proto.flush_parts(250), [70, 60, 60, 60])

    def test_version_only(self):
        self.assertEqual(proto.decode_version(b'xx1.2.2 SN12345678'),
                         '1.2.2')

    def test_tags(self):
        self.assertEqual(proto.decode_tags(b'A:unknown;B:none;C:PLA;\x00'),
                         {'A': 'unknown', 'B': 'none', 'C': 'PLA'})
        self.assertEqual(proto.decode_remain(bytes([40, 0xff, 0, 0xff])),
                         {'A': 40, 'C': 0})


def make_config(folder, cut_x=CUT_X):
    """The Hi config with cfs.cfg included, as the installer makes it."""
    path = hi_config.make_config(folder)
    text = pathlib.Path(path).read_text()
    text = text.replace("#[include cfs.cfg]", "[include cfs.cfg]")
    # A folder for the buzzer, as test_hi_extras has
    os.makedirs(folder + "/pwm/pwm6")
    text = text.replace("[hi_beeper]\n",
                        "[hi_beeper]\npwm_chip: %s/pwm\n" % (folder,))
    pathlib.Path(path).write_text(text)
    cfs = (ROOT / "config" / "cfs.cfg").read_text()
    cfs = cfs.replace("variable_cut_x: 0", "variable_cut_x: %g" % (cut_x,))
    cfs = cfs.replace("[hi_cfs]\n", "[hi_cfs]\ndata_file: %s/hi_cfs.json\n"
                      % (folder,))
    pathlib.Path(folder, "cfs.cfg").write_text(cfs)
    return path


class FileCheckTest(unittest.TestCase):
    def test_config_and_tools_in_file_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            gcode = os.path.join(folder, "test.gcode")
            pathlib.Path(gcode).write_text(
                hi_config.PRINT.replace("T0\n", "T0\nT1 LENGTH=120\n")
                + "T2\nEND_PRINT\n")
            report = hi_config.check(make_config(folder), gcode)
            self.assertTrue(report['passed'], report)

    def test_without_a_box_tools_do_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            gcode = os.path.join(folder, "test.gcode")
            pathlib.Path(gcode).write_text(
                hi_config.PRINT + "T1\nT3\nEND_PRINT\n")
            report = hi_config.check(hi_config.make_config(folder), gcode)
            self.assertTrue(report['passed'], report)


class CfsPrinter(hi_config.Printer):
    """Klipper with cfs.cfg on the live fake, with a pretend box."""
    def __init__(self, spools='ABCD', head=False, box=True, cut_x=CUT_X,
                 setup=None):
        hi_config.Printer.__init__(self)
        self.spools = spools
        self.head = head
        self.has_box = box
        self.cut_x = cut_x
        self.setup = setup

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "config")
        work = os.path.join(self.tmp.name, "work")
        os.mkdir(self.folder)
        os.mkdir(work)
        path = make_config(self.folder, self.cut_x)
        self.hi = FakeHi(Config(path), Scenario('normal'),
                         hi_config.BOARD_LISTS, box_time_scale=SCALE)
        self.machine = self.hi.machine
        self.box = self.hi.box
        self.machine.head_filament = False
        self.box.head_sensor = False
        for letter in self.spools:
            self.box.put_spool(letter, event=False)
        if self.head:
            self.box.load_head(self.head)
        if not self.has_box:
            self.box.powered = False
        if self.setup:
            self.setup(self)
        copy = copy_for_fake(path, work, self.hi.ports(), self.hi.bus.port)
        self.hi.start()
        self.klippy = Klippy(copy, work)
        self.klippy.connect(60.)
        state, message = self.klippy.wait_ready(60.)
        assert state == 'ready', message
        self.machine.gcode_started = time.monotonic()
        return self

    def log(self):
        return pathlib.Path(self.tmp.name, "work", "klippy.log").read_text()

    def requests(self, since=0):
        """Box requests since an index, without the state polls."""
        out = []
        for t, hexframe in self.box.requests[since:]:
            f = bytes.fromhex(hexframe)
            if f[4] != 0x0a:
                out.append(f)
        return out


def squeeze(frames):
    """The order of requests, with repeated pushes and wheel reads as one."""
    out = []
    for f in frames:
        key = f.hex(' ')
        if f[4] == 0x0a:
            continue
        if out and out[-1] == key and (f[4] == 0x0e or (
                f[4] == 0x10 and f[6] == 0x05)):
            continue
        out.append(key)
    return out


# A print as the owner's files have it: T right after START_PRINT, again
# before the first layer
START = """
M140 S30
M104 S180
G28
PRINT_PREPARED
START_PRINT EXTRUDER_TEMP=220 BED_TEMP=30
%s
G90
M83
G1 Z0.4 F600
%s
G1 X120 Y120 F6000
"""
SQUARE = ("G1 X160 Y120 E2 F3000\nG1 X160 Y160 E2\nG1 X120 Y160 E2\n"
          "G1 X120 Y120 E2\n")


@unittest.skipIf(hi_config.SKIP, "FAKE_HI_SKIP_LIVE=1")
class CfsTest(unittest.TestCase):
    def until(self, check, seconds, p):
        end = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), end, p.klippy.output[-20:])
            time.sleep(.2)

    def short_tube(self):
        # fake: 50 mm of tube, so a spool's end reaches the head sooner
        from fakehi import cfs
        old = cfs.TUBE_MM
        cfs.TUBE_MM = 50.
        self.addCleanup(setattr, cfs, 'TUBE_MM', old)

    def resume(self, p):
        p.gcode("RESUME")
        # The file starts again on the next turn of Klipper's loop, so
        # print_stats can still say paused for a moment
        self.until(lambda: p.query('print_stats')['state'] != 'paused',
                   10., p)

    def said(self, p):
        # what the printer said, for a failing test
        out = [line for line in p.klippy.output[-25:]
               if not line.startswith('B:')]
        words = ('hi_cfs', 'SD card', 'runout', 'rror', 'aused')
        log = [line for line in p.log().splitlines()
               if any(w in line for w in words)]
        return "\n".join(out + ['-- klippy.log --'] + log[-30:])

    def clean(self, p):
        self.assertEqual(p.hi.traffic.broken_rules, [])

    def status(self, p):
        return p.query('hi_cfs')

    def test_finds_the_box_and_reports_it(self):
        with CfsPrinter(spools='AC') as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            s = self.status(p)
            self.assertEqual(s['version'], '1.2.2')
            self.assertEqual([k for k, v in s['slots'].items()
                              if v['present']], ['A', 'C'])
            self.assertEqual(s['temperature'], 37)
            box = p.query('box')
            self.assertEqual(box['state'], 'connect')
            self.assertEqual(box['T1']['state'], 'connect')
            self.assertEqual(box['T2']['state'], 'None')
            self.assertEqual(box['T1']['temperature'], '37')
            self.assertEqual(box['T1']['dry_and_humidity'], '32')
            self.assertEqual(box['map']['T1A'], 'T1A')
            self.assertEqual(box['T1']['sn'], '')
            p.gcode("HI_CFS_STATUS")
            self.assertTrue(any("CFS box, firmware 1.2.2" in line
                                for line in p.klippy.output))
            # No serial number in the log
            self.assertNotIn('FAKE-0000', p.log())
            # The motors are still watched
            self.assertTrue(p.query('hi_motor')['x']['ok']
                            or not p.query('hi_motor')['awake'])
            self.clean(p)

    def test_no_box_is_one_line_and_nothing_else(self):
        with CfsPrinter(box=False) as p:
            time.sleep(6.)
            self.assertFalse(self.status(p)['connected'])
            self.assertEqual(p.log().count("no CFS box found"), 1)
            self.assertEqual(p.query('box')['state'], 'disconnect')
            p.gcode("G28")
            self.clean(p)

    def test_box_without_address_and_in_bootloader(self):
        def forget(p):
            p.box.power_cycle(bootloader=True)
        with CfsPrinter(setup=forget) as p:
            self.until(lambda: self.status(p)['connected'], 30., p)
            self.assertEqual(p.box.addr, 1)
            self.assertIn("the box has its address again", p.log())
            self.clean(p)

    def test_events_and_a_box_that_goes_away(self):
        with CfsPrinter(spools='AB') as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.box.put_spool('C', label='PLA')
            self.until(lambda: self.status(p)['slots']['C']['present'],
                       15., p)
            self.assertEqual(self.status(p)['slots']['C']['material'], 'PLA')
            p.box.take_spool('A')
            self.until(lambda: not self.status(p)['slots']['A']['present'],
                       15., p)
            p.box.silent = True
            self.until(lambda: not self.status(p)['connected'], 30., p)
            self.until(lambda: any("CFS box stopped answering" in line
                                   for line in p.klippy.output), 10., p)
            p.box.silent = False
            p.gcode("HI_CFS_CONNECT")
            self.assertTrue(self.status(p)['connected'])
            self.clean(p)

    def test_load_by_hand_as_stock(self):
        with CfsPrinter() as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.gcode("G28")
            first = len(p.box.requests)
            p.gcode("HI_CFS_LOAD SLOT=A")
            s = self.status(p)
            self.assertEqual((s['loaded'], s['in_head'], s['place']),
                             ('A', True, 'head'))
            # Part 2 of the log: the same requests in the same order
            stock = squeeze(cfs_log.requests(2))
            ours = squeeze(p.requests(first))
            self.assertEqual(ours, stock)
            # 101.25 mm flush for a first load (Hi log: flush_volume 60)
            self.assertGreater(p.machine.pos['e'], 101.)
            self.assertTrue(p.machine.head_filament)
            self.assertEqual(p.query('box')['T1']['filament'], 'A')
            self.clean(p)

    def test_change_a_to_b_by_hand_as_stock(self):
        with CfsPrinter(head='A') as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            self.assertEqual(self.status(p)['loaded'], 'A')
            p.gcode("G28")
            first = len(p.box.requests)
            cuts = p.machine.cuts
            p.gcode("HI_CFS_LOAD SLOT=B")
            self.assertEqual(p.machine.cuts, cuts + 1)
            ours = squeeze(p.requests(first))
            # Part 1 of the log, from the first box request after the cut
            # (12.2 s) on
            stock = squeeze(cfs_log.requests(1, 12.))
            self.assertEqual(ours, stock)
            self.assertEqual(self.status(p)['loaded'], 'B')
            self.clean(p)

    def test_unload_by_hand_and_quit_material(self):
        with CfsPrinter(head='C') as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.gcode("G28")
            first = len(p.box.requests)
            p.gcode("QUIT_MATERIAL")
            s = self.status(p)
            self.assertEqual((s['loaded'], s['place']), (None, 'box'))
            self.assertFalse(p.machine.head_filament)
            ours = squeeze(p.requests(first))
            # Hi log, part 3: after an unload by hand
            self.assertEqual(ours[-2:], ['f7 01 05 ff 0d 0f 01 69',
                                         'f7 01 04 ff 0f 00 b0'])
            self.clean(p)

    def test_cut_refuses_without_a_position_or_cold(self):
        with CfsPrinter(head='A', cut_x=0) as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.gcode("G28")
            with self.assertRaisesRegex(KlipperError, "cutter position"):
                p.gcode("HI_CFS_UNLOAD")
            with self.assertRaisesRegex(KlipperError, "cutter position"):
                p.gcode("HI_CFS_LOAD SLOT=B")
            # Refused before heating
            self.assertEqual(p.query('extruder')['target'], 0.)
            self.assertEqual(self.status(p)['place'], 'head')
            p.gcode("SET_GCODE_VARIABLE MACRO=_HI_CFS_CUT VARIABLE=cut_x"
                    " VALUE=279.6")
            with self.assertRaisesRegex(KlipperError, "isn't hot"):
                p.gcode("_HI_CFS_CUT")
            self.assertEqual(p.machine.cuts, 0)
            self.clean(p)

    def test_jam_on_the_way_in_stops_with_the_place(self):
        with CfsPrinter() as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.box.jam_in = True
            p.gcode("G28")
            with self.assertRaisesRegex(KlipperError,
                                        "did not reach the head.*tube|hub"):
                p.gcode("HI_CFS_LOAD SLOT=D")
            self.assertEqual(self.status(p)['place'], 'hub')
            self.assertEqual(p.query('extruder')['target'], 0.)
            self.clean(p)

    def test_wont_let_go_stops_with_the_place(self):
        with CfsPrinter(head='A') as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.box.stuck_out = True
            p.gcode("G28")
            with self.assertRaisesRegex(KlipperError, "out of the head"):
                p.gcode("HI_CFS_UNLOAD")
            s = self.status(p)
            self.assertEqual((s['place'], s['loaded']), ('head', 'A'))
            self.clean(p)

    def test_three_colour_print(self):
        """A small three-colour file from start to finish."""
        with CfsPrinter() as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            body = (SQUARE + "T1\n" + SQUARE + "T2 LENGTH=80\n" + SQUARE
                    + "T0\n" + SQUARE)
            p.start(START % ("T0", "T0") + body + "END_PRINT\n")
            stats = p.wait('complete', 'error', 'paused')
            self.assertEqual(stats['state'], 'complete', stats)
            reqs = [f.hex(' ') for f in p.requests()]
            # Loads: A, B, C, A again. Unloads: A, B, C
            loads = [f.split()[5] for f in reqs
                     if re.match(r'f7 01 06 ff 10 0\d 00 00', f)]
            self.assertEqual(loads, ['01', '02', '04', '01'])
            unloads = [f.split()[5] for f in reqs
                       if re.match(r'f7 01 05 ff 11 0\d 01', f)]
            self.assertEqual(unloads, ['01', '02', '04'])
            self.assertEqual(p.machine.cuts, 3)
            # Hi log: 0d 0f 00 and 0f 01 before the file, 0f 00 at its end
            self.assertIn('f7 01 05 ff 0d 0f 00 6e', reqs)
            self.assertEqual(reqs[-1], 'f7 01 04 ff 0f 00 b0')
            self.assertEqual(self.status(p)['loaded'], 'A')
            # Printed where it should, and the fan back on
            self.assertEqual(p.query('fan')['speed'], 0.)
            self.clean(p)

    def test_spool_runs_empty_and_refills(self):
        """A one-colour file whose spool runs empty halfway."""
        def short_a(p):
            p.box.put_spool('A', event=False, mm=150.)
        self.short_tube()
        with CfsPrinter(spools='BC', setup=short_a) as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            for letter in 'ABC':
                p.gcode("HI_CFS_SLOT SLOT=%s MATERIAL=PETG COLOR=0FF0000"
                        % (letter,))
            p.gcode("HI_CFS_SLOT SLOT=B COLOR=00000FF")
            body = SQUARE * 30
            p.start(START % ("T0", "T0") + body + "END_PRINT\n")
            stats = p.wait('complete', 'error', 'paused')
            self.assertEqual(stats['state'], 'complete', stats)
            # A ran out, so C (same material and colour) took over, not B
            self.assertEqual(self.status(p)['loaded'], 'C')
            self.until(lambda: any("going on from slot C" in line
                                   for line in p.klippy.output), 30., p)
            self.clean(p)

    def test_spool_runs_empty_without_a_match_pauses(self):
        def short_a(p):
            p.box.put_spool('A', event=False, mm=150.)
        self.short_tube()
        with CfsPrinter(spools='B', setup=short_a) as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.start(START % ("T0", "T0") + SQUARE * 30 + "END_PRINT\n")
            stats = p.wait('complete', 'error', 'paused')
            self.assertEqual(stats['state'], 'paused', stats)
            self.until(lambda: any("ran out and no other slot" in line
                                   for line in p.klippy.output), 30., p)
            # Load another one by hand, then go on
            p.gcode("HI_CFS_LOAD SLOT=B")
            self.resume(p)
            stats = p.wait('complete', 'error', 'paused')
            self.assertEqual(stats['state'], 'complete', self.said(p))
            self.clean(p)

    def test_failed_change_pauses_and_resume_tries_again(self):
        with CfsPrinter() as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.start(START % ("T0", "T0") + SQUARE + "T1\n" + SQUARE
                    + "END_PRINT\n")
            self.until(lambda: self.status(p)['loaded'] == 'A', 120., p)
            p.box.jam_in = True
            stats = p.wait('paused', 'complete', 'error')
            self.assertEqual(stats['state'], 'paused', stats)
            s = self.status(p)
            self.assertEqual((s['pending'], s['place']), ('B', 'hub'))
            p.box.jam_in = False
            self.resume(p)
            stats = p.wait('complete', 'error', 'paused')
            self.assertEqual(stats['state'], 'complete', self.said(p))
            self.assertEqual(self.status(p)['loaded'], 'B')
            self.clean(p)

    def test_pause_during_a_change_finishes_it_first(self):
        with CfsPrinter(head='A') as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.start(START % ("T0", "T1") + SQUARE * 3 + "END_PRINT\n")
            self.until(lambda: self.status(p)['changing'], 120., p)
            p.klippy.request('pause_resume/pause', {}, timeout=200.)
            stats = p.wait('paused')
            s = self.status(p)
            self.assertEqual((s['loaded'], s['changing']), ('B', False))
            self.resume(p)
            stats = p.wait('complete', 'error')
            self.assertEqual(stats['state'], 'complete', stats)
            self.clean(p)

    def test_empty_head_and_no_tool_pauses(self):
        with CfsPrinter() as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.start(START % ("", "") + SQUARE * 20 + "END_PRINT\n")
            stats = p.wait('paused', 'complete', 'error')
            self.assertEqual(stats['state'], 'paused', stats)
            self.until(lambda: any("chose no CFS slot" in line
                                   for line in p.klippy.output), 30., p)
            self.clean(p)


def k1_envelope(body):
    """HelixScreen's script for a Hi (wrap_with_envelope_k1 in
    helixscreen-hi src/printer/ams_backend_cfs.cpp)."""
    return ("SAVE_GCODE_STATE NAME=helix_cfs_load\nBOX_SAVE_FAN\n"
            "BOX_ERROR_CLEAR\nBOX_CHECK_MATERIAL\n" + body
            + "\nBOX_RESTORE_FAN\nBOX_MOVE_TO_SAFE_POS\n"
            "RESTORE_GCODE_STATE NAME=helix_cfs_load")


@unittest.skipIf(hi_config.SKIP, "FAKE_HI_SKIP_LIVE=1")
class HelixScreenTest(unittest.TestCase):
    """The stock commands HelixScreen's CFS page sends on a Hi."""
    until = CfsTest.until
    status = CfsTest.status

    def test_load_swap_unload_and_slot_edit(self):
        with CfsPrinter() as p:
            self.until(lambda: self.status(p)['connected'], 20., p)
            p.gcode("G28")
            p.gcode(k1_envelope(
                "BOX_GO_TO_EXTRUDE_POS\nBOX_EXTRUDE_MATERIAL TNN=T1A\n"
                "BOX_EXTRUDER_EXTRUDE TNN=T1A\nBOX_MATERIAL_FLUSH"))
            self.assertEqual(self.status(p)['loaded'], 'A')
            self.assertEqual(p.query('box')['T1']['filament'], 'A')
            p.gcode(k1_envelope(
                "BOX_CUT_MATERIAL\nBOX_RETRUDE_MATERIAL\n"
                "BOX_GO_TO_EXTRUDE_POS\nBOX_NOZZLE_CLEAN\n"
                "BOX_EXTRUDE_MATERIAL TNN=T1C\nBOX_EXTRUDER_EXTRUDE TNN=T1C\n"
                "BOX_MATERIAL_FLUSH"))
            self.assertEqual(self.status(p)['loaded'], 'C')
            self.assertEqual(p.machine.cuts, 1)
            p.gcode(k1_envelope("BOX_CUT_MATERIAL\nBOX_RETRUDE_MATERIAL"))
            self.assertEqual(self.status(p)['loaded'], None)
            self.assertEqual(p.machine.cuts, 2)
            p.gcode("BOX_MODIFY_TN_DATA ADDR=1 NUM=B PART=material_type"
                    " DATA=101001\nBOX_MODIFY_TN_DATA ADDR=1 NUM=B"
                    " PART=color_value DATA=0FF5500\n"
                    "BOX_UPDATE_SAME_MATERIAL_LIST\n"
                    "BOX_ENABLE_AUTO_REFILL ENABLE=0\nBOX_MODIFY_TN T1A=T1B")
            box = p.query('box')
            self.assertEqual(box['T1']['material_type'][1], '101001')
            self.assertEqual(box['T1']['color_value'][1], '0FF5500')
            self.assertEqual(box['auto_refill'], 0)
            self.assertEqual(box['map']['T1A'], 'T1B')
            self.assertEqual(p.hi.traffic.broken_rules, [])
