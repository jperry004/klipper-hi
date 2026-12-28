# Fast tests of the fake Hi itself (no Klipper process). Agent 1.
# Run from the repo root: python3 -m unittest discover tests
import json
import os
import pathlib
import select
import sys
import tempfile
import time
import unittest
import zlib

FAKE_HI = pathlib.Path(__file__).parents[1] / "fake_hi"
sys.path.insert(0, str(FAKE_HI))

from fakehi import DICTS_DIR  # noqa: E402
from fakehi.board import FakeBoard  # noqa: E402
from fakehi.config import Config, parse_pin  # noqa: E402
from fakehi.machine import Machine, CUTTER_X, HOME_OVERTRAVEL  # noqa: E402,E501
from fakehi.motors import MotorBus, crc8, frame  # noqa: E402
from fakehi.scenarios import SCENARIOS, Scenario  # noqa: E402
from fakehi.testhost import FakeHost  # noqa: E402
from fakehi.traffic import Traffic, check_traffic_file  # noqa: E402

TEST_CFG = FAKE_HI / "samples" / "test_printer.cfg"
# INTERFACES.md: the scenario names are fixed
INTERFACE_SCENARIOS = [
    'normal', 'motor_no_wake', 'motor_no_answer', 'x_fault',
    'endstop_never', 'endstop_already', 'probe_early', 'probe_never',
    'probe_uneven', 'probe_false', 'board_lost', 'heater_cold', 'z_switch_dead']


def make(scenario='normal'):
    traffic = Traffic()
    machine = Machine(Config(str(TEST_CFG)), Scenario(scenario), traffic)
    bus = MotorBus(machine, traffic, machine.scenario)
    machine.bus = bus
    return machine, bus, traffic


def board(name, machine, traffic):
    b = FakeBoard(name, os.path.join(DICTS_DIR, name + '.json'), machine,
                  traffic)
    machine.boards[name] = b
    return b


class BusClient:
    def __init__(self, bus):
        self.bus = bus
        os.set_blocking(bus.slave, False)

    def send(self, addr, payload):
        body = bytes([len(payload) + 1]) + bytes(payload)
        os.write(self.bus.slave, bytes([0xf7, addr]) + body
                 + bytes([crc8(body)]))
        out = b''
        end = time.monotonic() + 0.1
        while time.monotonic() < end:
            self.bus.read_input()
            r, _, _ = select.select([self.bus.slave], [], [], 0.01)
            if r:
                out += os.read(self.bus.slave, 4096)
                end = time.monotonic() + 0.03
        return out


def wake(machine, client):
    # Hold Y's dir line high, as the Hi does (motor_control.cfg), so the
    # motors take 0x81 and 0x82
    machine.set_level('mcu', 'PB7', 1)
    return client.send(0xff, [0, 0x0e, 1])


class ScenarioNamesTest(unittest.TestCase):
    def test_all_interface_scenarios_exist(self):
        self.assertEqual(sorted(SCENARIOS), sorted(INTERFACE_SCENARIOS))
        with self.assertRaises(ValueError):
            Scenario('no_such_thing')


class StandInDictsTest(unittest.TestCase):
    def test_marked_stand_in_with_hi_baud(self):
        for name in ('mcu', 'nozzle_mcu', 'bed_mcu', 'rpi'):
            with open(os.path.join(DICTS_DIR, name + '.json')) as f:
                d = json.load(f)
            self.assertIn('STAND-IN', d['fake_hi_stand_in'])
            if name != 'rpi':
                self.assertEqual(d['config']['SERIAL_BAUD'], 230400)
        with open(os.path.join(DICTS_DIR, 'nozzle_mcu.json')) as f:
            d = json.load(f)
        self.assertTrue(any(c.startswith('start_prtouch_pres ')
                            for c in d['commands']))


class MotorBusTest(unittest.TestCase):
    def test_wake_status_and_key789_fault(self):
        machine, bus, traffic = make('x_fault')
        c = BusClient(bus)
        self.assertEqual(c.send(0x81, [0, 0x0e, 2]), b'')  # asleep
        self.assertEqual(wake(machine, c), b'')  # wake, no reply
        self.assertEqual(c.send(0x81, [0, 0x0e, 2]),
                         frame(0x81, 0, 0x0e, b'\x81'))
        ok = c.send(0x82, [0, 0x0c, 0x0b])
        self.assertEqual(ok, frame(0x82, 0, 0x0c, bytes(8)))
        # 10 mm of X travel latches the fault
        for _ in range(1100):
            machine.move('x', 0.01, 0.)
        reply = c.send(0x81, [0, 0x0c, 0x0b])
        # Hi log (HARDWARE.md): f7 81 0b 02 0c 00 01 00 ...
        self.assertEqual(reply[:8], bytes.fromhex('f7810b020c000100'))
        self.assertEqual(reply[-1], crc8(reply[2:-1]))
        x_after = machine.pos['x']
        machine.move('x', 5., 0.)
        self.assertEqual(machine.pos['x'], x_after)  # stopped following
        self.assertTrue(machine.read_pin('mcu', 'PA8'))
        c.send(0x81, [0, 0x0c, 0x05])  # clear
        self.assertEqual(c.send(0x81, [0, 0x0c, 0x0b]),
                         frame(0x81, 0, 0x0c, bytes(8)))
        self.assertEqual(traffic.broken_rules, [])

    def test_frames_match_the_hi_log_byte_for_byte(self):
        # Hi log (hi_data/log_excerpts, PR #2): request -> reply
        machine, bus, traffic = make()
        c = BusClient(bus)
        wake(machine, c)
        cases = [
            ('81 00 0e 02', 'f7 81 04 00 0e 81 00'),
            ('82 00 0e 02', 'f7 82 04 00 0e 82 09'),
            ('81 00 0c 0b', 'f7 81 0b 00 0c 00 00 00 00 00 00 00 00 fb'),
            ('81 00 11 01', 'f7 81 04 00 11 01 1d'),
            ('82 00 11 02', 'f7 82 04 00 11 02 14'),
            ('81 00 06 02 0c', 'f7 81 05 00 06 02 00 ba'),
            ('81 00 06 02 0d', 'f7 81 07 00 06 33 33 33 3f ec'),
            # The motors start with the power-on value (motors_after_power_on)
            ('82 00 06 02 56', 'f7 82 07 00 06 29 5c 0f 3d 9e'),
            ('82 00 06 01 56 b8 1e 85 3d', 'f7 82 07 00 06 b8 1e 85 3d ba'),
            ('81 00 06 03', 'f7 81 04 00 06 01 21'),
            ('81 00 0c 05', ''),
            ('81 00 05 01', ''),
        ]
        for req, want in cases:
            raw = bytes.fromhex(req)
            self.assertEqual(c.send(raw[0], raw[1:]).hex(' '), want, req)
        self.assertEqual(traffic.broken_rules, [])
        # the Hi's key789 reply, crc included
        bus.fault('x')
        self.assertEqual(c.send(0x81, [0, 0x0c, 0x0b]).hex(' '),
                         'f7 81 0b 02 0c 00 01 00 00 00 00 00 00 f4')

    def test_address_comes_from_the_pins_at_wake(self):
        machine, bus, traffic = make()
        c = BusClient(bus)
        c.send(0xff, [0, 0x0e, 1])  # pins all low: both take 0x81
        self.assertEqual(c.send(0x81, [0, 0x0e, 2]), b'')  # collide
        self.assertEqual(c.send(0x82, [0, 0x0e, 2]), b'')
        self.assertIn("both motors took address 0x81", traffic.notes[0])
        wake(machine, c)
        self.assertEqual(c.send(0x82, [0, 0x0e, 2]),
                         frame(0x82, 0, 0x0e, b'\x82'))

    def test_gpio_read_back(self):
        machine, bus, traffic = make()
        b = board('mcu', machine, traffic)
        h = FakeHost(b)
        h.send("allocate_oids count=2")
        h.send("config_digital_out oid=0 pin=PB7 value=1 default_value=0"
               " max_duration=0")
        r = h.send("query_gpio_status oid=0 gpio_pin=PB7")
        self.assertEqual(r[0]['status'], 1)
        r = h.send("query_gpio_status oid=0 gpio_pin=PB9")
        self.assertEqual(r[0]['status'], 0)

    def test_buttons_report_a_stall_pin_change(self):
        machine, bus, traffic = make()
        b = board('mcu', machine, traffic)
        h = FakeHost(b)
        h.send("allocate_oids count=1")
        h.send("config_buttons oid=0 button_count=1")
        h.send("buttons_add oid=0 pos=0 pin=PA8 pull_up=0")
        now = b.clock()
        h.send("buttons_query oid=0 clock=%d rest_ticks=%d retransmit_count=5"
               " invert=0" % (now & 0xffffffff, int(b.freq * 0.001)))
        bus.fault('x')  # a faulted motor raises its stall pin (assumption)
        t = time.monotonic()
        for i in range(10):
            b.poll(t + i * 0.001)
        r = [m for m in h.read() if m['#name'] == 'buttons_state']
        self.assertEqual(r[0]['state'], b'\x01')
        h.send("buttons_ack oid=0 count=1")
        self.assertEqual(b.objs[0].reports, [])

    def test_no_wake(self):
        machine, bus, traffic = make('motor_no_wake')
        c = BusClient(bus)
        wake(machine, c)
        self.assertEqual(c.send(0x81, [0, 0x0e, 2]), b'')
        self.assertEqual(c.send(0x82, [0, 0x0c, 0x0b]), b'')

    def test_no_answer_after_stall_request(self):
        machine, bus, traffic = make('motor_no_answer')
        c = BusClient(bus)
        wake(machine, c)
        self.assertNotEqual(c.send(0x81, [0, 0x0e, 2]), b'')
        self.assertEqual(c.send(0x81, [0, 0x11, 1]), b'')
        self.assertEqual(c.send(0x81, [0, 0x0c, 0x0b]), b'')

    def test_stall_mode_1_stalls_against_the_frame(self):
        machine, bus, traffic = make()
        c = BusClient(bus)
        wake(machine, c)
        self.assertEqual(c.send(0x81, [0, 0x11, 1]),
                         frame(0x81, 0, 0x11, b'\x01'))
        self.assertFalse(machine.read_pin('mcu', 'PA8'))
        for _ in range(200):
            machine.move('x', -1., 0.)
        # Hi file travel -19, frame HOME_OVERTRAVEL past the switch
        self.assertEqual(machine.pos['x'], -19. - HOME_OVERTRAVEL)
        self.assertTrue(machine.read_pin('mcu', 'PA8'))  # stalled
        self.assertEqual(traffic.broken_rules, [])
        machine.move('x', 1., 0.)
        self.assertFalse(machine.read_pin('mcu', 'PA8'))

    def test_settings_start_as_after_a_power_on(self):
        machine, bus, traffic = make()
        c = BusClient(bus)
        wake(machine, c)
        # X 0x46 reads 300 after a power-on, stock writes 100 (Hi log)
        self.assertEqual(c.send(0x81, bytes.fromhex('00 06 02 46')).hex(' '),
                         'f7 81 07 00 06 00 00 96 43 09')
        c.send(0x81, bytes.fromhex('00 06 01 46 00 00 c8 42'))
        self.assertEqual(c.send(0x81, bytes.fromhex('00 06 02 46')).hex(' '),
                         'f7 81 07 00 06 00 00 c8 42 d4')
        self.assertEqual(traffic.broken_rules, [])
        # Any other value, or a setting stock doesn't write, breaks a rule
        c.send(0x81, bytes.fromhex('00 06 01 46 00 00 96 43'))
        c.send(0x82, bytes.fromhex('00 06 01 0d 33 33 33 3f'))
        self.assertEqual(len(traffic.broken_rules), 2, traffic.broken_rules)
        self.assertIn("not stock's value", traffic.broken_rules[0])

    def test_forbidden_and_unknown_motor_commands(self):
        machine, bus, traffic = make()
        c = BusClient(bus)
        wake(machine, c)
        self.assertEqual(c.send(0x81, [0, 0x07, 1, 2]), b'')
        c.send(0x82, [0, 0x03])
        c.send(0x81, [0, 0x06, 1, 0x5e, 1, 0])
        self.assertEqual(c.send(0x81, [0, 0x55]), b'')  # never "OK"
        rules = "\n".join(traffic.broken_rules)
        self.assertIn("function 07", rules)
        self.assertIn("function 03", rules)
        self.assertIn("0x5e", rules)
        self.assertIn("doesn't understand", rules)


class BoardTest(unittest.TestCase):
    def test_identify_gives_the_command_list(self):
        machine, bus, traffic = make()
        b = board('mcu', machine, traffic)
        h = FakeHost(b)
        data = b''
        while True:
            r = h.send("identify offset=%d count=40" % (len(data),))
            chunk = [m for m in r if m['#name'] == 'identify_response']
            data += chunk[0]['data']
            if len(chunk[0]['data']) < 40:
                break
        with open(os.path.join(DICTS_DIR, 'mcu.json'), 'rb') as f:
            self.assertEqual(zlib.decompress(data), f.read())

    def test_unknown_command_fails_and_shuts_down(self):
        machine, bus, traffic = make()
        b = board('mcu', machine, traffic)
        h = FakeHost(b)
        h.send("allocate_oids count=4")
        r = h.send("config_spi_without_cs oid=0")
        self.assertTrue(b.is_shutdown)
        self.assertIn('shutdown', [m['#name'] for m in r])
        self.assertIn("doesn't understand: config_spi_without_cs",
                      traffic.broken_rules[0])
        r = h.send("get_config")
        self.assertEqual(r[0]['is_shutdown'], 1)

    def test_reset_is_a_broken_rule_and_locks_up(self):
        machine, bus, traffic = make()
        b = board('mcu', machine, traffic)
        h = FakeHost(b)
        h.send("reset")
        self.assertIn("board reset: reset sent to mcu", traffic.broken_rules)
        self.assertEqual(h.send("get_clock"), [])  # silent, like the Hi
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl') as f:
            traffic.save(f.name)
            found = check_traffic_file(f.name)
        self.assertEqual(len(found), 1)
        self.assertIn("board reset", found[0])

    def test_probe_line_through_both_boards(self):
        for scenario, z_trigger in (('normal', 0.), ('probe_early', 1.5),
                                    ('probe_never', None)):
            machine, bus, traffic = make(scenario)
            main = board('mcu', machine, traffic)
            noz = board('nozzle_mcu', machine, traffic)
            hm, hn = FakeHost(main), FakeHost(noz)
            hm.send("allocate_oids count=2")
            hm.send("config_endstop oid=0 pin=PC7 pull_up=0")
            hn.send("allocate_oids count=2")
            r = hn.send("config_prtouch_pres oid=0 idx=0 swp_pin=PA15"
                        " clk_pin=PB13 sdo_pin=PB14")
            self.assertEqual(r[0]['#name'], 'ack_prtouch')
            r = hn.send("start_prtouch_pres oid=0 cfg_regs=60 acq_tick=100"
                        " ned_tftr=0 ned_hftr=0 ned_lftr=0 min_hold=100"
                        " max_hold=200 add_hold=0 lmt_dead=0")
            self.assertEqual(r[0]['err'], 0)
            machine.pos.update(x=133., y=133.)
            for z in (5., 1.6, 1.4, 0.1, -0.1):
                machine.pos['z'] = machine.pos['z1'] = z
                state = hm.send("endstop_query_state oid=0")[0]
                contact = z_trigger is not None and z <= z_trigger
                # Hi file: !PC7, active low
                self.assertEqual(state['pin_value'], 0 if contact else 1,
                                 (scenario, z))
            # Read-back of pressure data has no Hi data: must fail
            hn.send("read_prtouch_pres oid=0 is_src=0 ch=0 idx=0 len=4")
            self.assertTrue(noz.is_shutdown)

    def test_tmc_uart_round_trip_with_klipper_encoding(self):
        from extras import tmc_uart
        enc = tmc_uart.MCU_TMC_uart_bitbang.__new__(
            tmc_uart.MCU_TMC_uart_bitbang)
        machine, bus, traffic = make()
        write = enc._encode_write(0xf5, 0, 0x10 | 0x80, 0x00011f05)
        self.assertEqual(machine.tmc_transfer('mcu', 'PC10', write, 0), b'')
        reply = machine.tmc_transfer('mcu', 'PC10',
                                     enc._encode_read(0xf5, 0, 0x10), 10)
        self.assertEqual(enc._decode_read(0x10, reply), 0x00011f05)
        reply = machine.tmc_transfer('mcu', 'PC10',
                                     enc._encode_read(0xf5, 0, 0x02), 10)
        self.assertEqual(enc._decode_read(0x02, reply), 1)  # IFCNT


class MachineTest(unittest.TestCase):
    def test_home_switches_and_endstop_scenarios(self):
        m, _, _ = make()
        self.assertEqual(m.read_pin('mcu', 'PC7'), 1)   # !PC7: free
        self.assertEqual(m.read_pin('mcu', 'PB13'), 0)  # ^PB13: free
        m.pos.update(x=-19., y=-7.)                     # Hi file: home
        self.assertEqual(m.read_pin('mcu', 'PC7'), 0)
        self.assertEqual(m.read_pin('nozzle_mcu', 'PB0'), 0)
        self.assertEqual(m.read_pin('mcu', 'PB13'), 1)
        self.assertFalse(m.read_pin('mcu', 'PA8'))  # stall pin: no trouble
        self.assertFalse(m.read_pin('mcu', 'PB14'))
        m.pos['z1'] = 310.
        self.assertTrue(m.read_pin('mcu', 'PB14'))
        # INTERFACES.md: these scenarios act on the home and top switches,
        # not the stall pins
        m, _, _ = make('endstop_already')
        self.assertTrue(m.read_pin('mcu', 'PB15'))
        self.assertEqual(m.read_pin('mcu', 'PC7'), 0)
        self.assertEqual(m.read_pin('mcu', 'PB13'), 1)
        self.assertFalse(m.read_pin('mcu', 'PA6'))
        m, _, _ = make('endstop_never')
        m.pos.update(x=-19., y=-7., z=311.)
        self.assertFalse(m.read_pin('mcu', 'PB15'))
        self.assertEqual(m.read_pin('mcu', 'PC7'), 1)
        self.assertEqual(m.read_pin('mcu', 'PB13'), 0)

    def test_probe_uneven_changes_per_touch(self):
        m, _, _ = make('probe_uneven')
        heights = set()
        for _ in range(5):
            m.probe_arm(True)
            heights.add(round(m.probe_offset, 3))
            self.assertLessEqual(abs(m.probe_offset), 0.4)
        self.assertGreater(len(heights), 3)

    def test_limits_crash_and_cutter(self):
        m, _, t = make()
        m.move('y', -7. - HOME_OVERTRAVEL / 2 - m.pos['y'], 0.)  # coasts
        self.assertEqual(t.broken_rules, [])  # past the switch: fine
        m.move('y', 500., 0.)
        self.assertEqual(m.pos['y'], 273.)
        m.move('x', CUTTER_X + 1 - m.pos['x'], 0.)
        m.move('z', 5., 0.)
        m.pos['y'] = 130.  # over the plate, not the pad behind it
        m.pos['z'] = m.pos['z1'] = 0.
        m.move('z', -2.5, 0.)
        m.move('z1', -2.5, 0.)
        rules = "\n".join(t.broken_rules)
        self.assertIn("Y driven past its end of travel", rules)
        self.assertIn("filament cutter", rules)
        self.assertIn("into the bed", rules)

    def test_heater_cold_and_temperature_reading(self):
        for scenario, hot in (('normal', True), ('heater_cold', False)):
            m, _, _ = make(scenario)
            m.set_output('nozzle_mcu', 'PB8', 1.)
            for i in range(101):
                m.poll(i * 0.1)
            temp = m.temperatures()['nozzle']
            self.assertEqual(temp > 60., hot, (scenario, temp))
            frac = m.read_adc('nozzle_mcu', 'PA0', 0, 4095, 1, 4095.)
            therm = m.heaters['extruder'].thermistor
            self.assertAlmostEqual(therm.calc_temp(frac), temp, 1)


class ConfigTest(unittest.TestCase):
    def test_parse_pin(self):
        self.assertEqual(parse_pin('^!nozzle_mcu:PB13'),
                         ('nozzle_mcu', 'PB13', True, True))
        self.assertEqual(parse_pin('PA8'), ('mcu', 'PA8', False, False))

    def test_includes(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'a.cfg'), 'w') as f:
                f.write("[mcu]\nserial: /dev/ttyS2\n[include b.cfg]\n"
                        "[printer]\nkinematics: cartesian\n")
            with open(os.path.join(d, 'b.cfg'), 'w') as f:
                f.write("[mcu bed_mcu]\nserial: /dev/ttyS4\n")
            cfg = Config(os.path.join(d, 'a.cfg'))
        self.assertEqual(cfg.mcu_names(), ['mcu', 'bed_mcu'])
        self.assertEqual(cfg.get('printer', 'kinematics'), 'cartesian')


class BoardListTest(unittest.TestCase):
    def test_real_board_lists_win_over_stand_ins(self):
        # HARDWARE.md: board_lists/ holds the Hi's real lists; rpi has none
        from fakehi import DICTS_DIR, dict_path
        for name in ('mcu', 'nozzle_mcu', 'bed_mcu'):
            self.assertIn('board_lists', dict_path(DICTS_DIR, name))
        self.assertIn(os.path.join('fake_hi', 'dicts'),
                      dict_path(DICTS_DIR, 'rpi'))
        # an explicit folder is used as given
        self.assertEqual(dict_path('/x', 'mcu'), os.path.join('/x', 'mcu.json'))
        # the Hi log's move count still applies to a real list
        from fakehi.board import hi_log_move_count
        self.assertEqual(hi_log_move_count('mcu'), 3381)


class ZAlignTest(unittest.TestCase):
    """Creality's board-side Z homing, on the Hi's real main board list."""
    def run_up(self, scenario, start_z=300., limit=12000):
        from fakehi import dict_path
        machine, _, traffic = make(scenario)
        b = FakeBoard('mcu', dict_path(DICTS_DIR, 'mcu'), machine, traffic)
        machine.boards['mcu'] = b
        sent = []
        b.send = lambda name, **p: sent.append((name, p))
        b.cmd_allocate_oids({'count': 10})
        machine.pos['z'] = machine.pos['z1'] = start_z
        b.cmd_config_z_align({'oid': 6})
        # Hi file [z_align]: Z step PB4 dir PA5, Z1 step PB6 dir PB5,
        # switches PB15 / PB14, zd_up 0, zes_untrig 0
        for i, (st, d, sw) in enumerate((('PB4', 'PA5', 'PB15'),
                                          ('PB6', 'PB5', 'PB14'))):
            b.cmd_z_align_add({'oid': 6, 'z_indx': i, 'zs_pin': st,
                               'zd_pin': d, 'zd_up': 0, 'zes_pin': sw,
                               'zes_untrig': 0})
        # Hi log: quickSpeed 7500 ticks, risingDist 12000 steps, filter 10
        now = b.clock()
        b.cmd_query_z_align({'oid': 6, 'enable': 1, 'quickSpeed': 7500,
                             'slowSpeed': 30000, 'risingDist': limit,
                             'filterCnt': 10})
        z = b.objs[6]
        for i in range(100):
            now += 7500 * 1000
            z.poll(now)
        return machine, traffic, sent

    def test_both_switches_found(self):
        machine, traffic, sent = self.run_up('normal', start_z=300.)
        self.assertEqual(sent[0], ('z_align_status',
                                   {'oid': 6, 'flag': 0, 'deltaError1': 0}))
        self.assertEqual(sent[-1][1]['flag'], 1)
        self.assertAlmostEqual(machine.pos['z'], 310., delta=.02)  # filterCnt steps past
        self.assertAlmostEqual(machine.pos['z1'], 310., delta=.02)  # filterCnt steps past
        self.assertEqual(traffic.broken_rules, [])

    def test_dead_switches_stop_after_rising_dist(self):
        # Both dead: each motor stops after 12000 steps (15 mm), short of
        # the frame when it starts low enough
        machine, traffic, sent = self.run_up('endstop_never', start_z=200.)
        self.assertEqual(sent[-1][1]['flag'], 2)
        self.assertAlmostEqual(machine.pos['z'], 215., delta=.01)
        self.assertEqual(traffic.broken_rules, [])
        # One dead: the working side stops at its switch, the other at 15 mm
        machine, traffic, sent = self.run_up('z_switch_dead', start_z=300.)
        self.assertEqual(sent[-1][1]['flag'], 2)
        self.assertAlmostEqual(machine.pos['z'], 310., delta=.02)  # filterCnt steps past
        # it would go to 315; the frame stops it at 312 (broken rule)
        self.assertAlmostEqual(machine.pos['z1'], 312., delta=.01)
        self.assertTrue(any('past the top' in r
                            for r in traffic.broken_rules))


class ZAlignWireTest(unittest.TestCase):
    def test_z_align_over_the_wire(self):
        # The commands as the stock Hi sends them (Hi log), encoded with
        # the Hi's real main board list
        from fakehi import dict_path
        machine, _, traffic = make()
        b = FakeBoard('mcu', dict_path(DICTS_DIR, 'mcu'), machine, traffic)
        machine.boards['mcu'] = b
        machine.pos['z'] = machine.pos['z1'] = 305.
        h = FakeHost(b)
        h.send("allocate_oids count=8")
        h.send("config_z_align_up oid=6")
        h.send("config_z_align_up_add oid=6 z_indx=0 zs_pin=PB4 zd_pin=PA5"
               " zd_up=0 zes_pin=PB15 zes_untrig=0")
        h.send("config_z_align_up_add oid=6 z_indx=1 zs_pin=PB6 zd_pin=PB5"
               " zd_up=0 zes_pin=PB14 zes_untrig=0")
        r = h.send("query_z_align_up oid=6 enable=1 quickSpeed=7500"
                   " slowSpeed=30000 risingDist=12000 filterCnt=10")
        self.assertEqual([m['flag'] for m in r], [0])
        t = time.monotonic()
        for i in range(400):
            b.poll(t + i * 0.01)
        r = [m for m in h.read() if m['#name'] == 'z_align_status']
        self.assertEqual(r[-1]['flag'], 1)
        self.assertAlmostEqual(machine.pos['z'], 310., delta=.02)
        self.assertEqual(traffic.broken_rules, [])


if __name__ == '__main__':
    unittest.main()
