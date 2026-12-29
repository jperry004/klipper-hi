# The CFS box (Creality's 4-spool box) on the Creality Hi
#
# Finds the box on the shared RS-485 line (hi_rs485), follows its slots,
# loads, unloads, changes spools in a print and refills from another slot
# when a spool runs empty. The frames and their order are the ones stock
# Klipper sends on a real Hi (hi_data/log_excerpts/cfs_change.txt), see
# hi_cfs_proto. The moves (cutter, chute, wipe) are macros in
# config/cfs.cfg.
#
# In a print nothing here cancels: a change that goes wrong pauses, with
# the filament's place known, and RESUME tries the same change again.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import logging
import os

from . import hi_cfs_proto as proto

# Hi log: stock asks the box's state every 4 s
POLL_INTERVAL = 4.
# Misses in a row before the box counts as gone
MISSES_LOST = 3
# Hi code: after it gets its address a box can take 9.5 s to answer
ADDRESS_WAKE = 12.
# Load: a push every 2 s until the head's sensor sees filament (Hi log: the
# third push, 6 s). Ours stops after this long, with the filament in the tube
PUSH_INTERVAL = 2.
LOAD_LIMIT = 40.
# Unload: the head's sensor went off 0.7 s into the second half (Hi log).
# Klipper's sensor reports a change 1 s late (debounce_delay)
HEAD_OFF_LIMIT = 5.
# Hi log: before the second half of an unload the extruder pulls 15 mm
# back at 6 mm/s
UNLOAD_PULL, UNLOAD_SPEED = 15., 360.
# K2 code (Hi log has the gaps, 4.2 and 4.5 s, but not the moves): after
# the head's sensor sees filament, 5 mm at 1 mm/s into the gears, then 9 mm
# at 3 mm/s
GRIP_1, GRIP_1_SPEED = 5., 60.
GRIP_2, GRIP_2_SPEED = 9., 180.
# Hi log: flush at 6 mm/s at 250 C. box.cfg: part fan 50 while flushing
FLUSH_SPEED = 360.
FLUSH_FAN = 50
# Hi log: 70 mm of flush moved the wheel 69.1. Less than half: a clog
CLOG_SHARE = .5
# Klipper's head sensor reports a change after debounce_delay (1 s)
SENSOR_SETTLE = 1.5
# No print temperature known: as LOAD_MATERIAL (250, so PETG goes through)
DEFAULT_TEMP = 250.
# Never push or cut below this, whatever the target (trap 6)
MIN_TEMP = 170.
# Z lift for a change in a print, as stock's z_safe_pause 2 (Hi log)
LIFT = 2.
# An empty head after START_PRINT: pause once this much is extruded
# without a slot chosen
NO_TOOL_E = 2.

PLACES = ('head', 'hub', 'box', 'unknown')


class ChangeError(Exception):
    def __init__(self, text, place):
        Exception.__init__(self, text)
        self.place = place


class BoxStatus:
    """printer.box in stock's shape, for HelixScreen and other tools that
    already read it."""
    def __init__(self, cfs):
        self.cfs = cfs

    def get_status(self, eventtime):
        c = self.cfs
        slots = [c.slots[letter] for letter in proto.LETTERS]

        def per_slot(key, none='-1'):
            return [s[key] if s['present'] and s[key] else none
                    for s in slots]
        units = {}
        for n in range(1, 5):
            units['T%d' % (n,)] = {
                'state': 'None', 'filament': 'None', 'temperature': 'None',
                'dry_and_humidity': 'None', 'version': '-1', 'sn': '',
                'uuid': '', 'material_type': ['-1'] * 4,
                'color_value': ['-1'] * 4, 'remain_len': ['-1'] * 4,
                'vender': ['-1'] * 4}
        if c.connected:
            units['T1'].update({
                'state': 'connect',
                'filament': c.loaded if c.loaded and c.head() else 'None',
                'temperature': '%d' % (c.temperature,),
                'dry_and_humidity': '%d' % (c.humidity,),
                'version': c.version or '-1',
                'material_type': per_slot('material'),
                'color_value': per_slot('color'),
                'remain_len': [('%d' % (s['remain'],)
                                if s['present'] and s['remain'] >= 0 else '-1')
                               for s in slots],
                'vender': [('Creality' if s['present'] and s['tagged']
                            else ('none' if s['present'] else '-1'))
                           for s in slots]})
        groups = {}
        for letter in proto.LETTERS:
            s = c.slots[letter]
            if s['present'] and s['material'] and s['color']:
                groups.setdefault((s['material'], s['color']), []).append(
                    'T1' + letter)
        status = {
            'state': 'connect' if c.connected else 'disconnect',
            'enable': int(c.enabled),
            'filament': int(bool(c.loaded and c.head())),
            'auto_refill': int(c.refill),
            'filament_useup': int(c.useup),
            'cut_state': 0,
            'map': {'T1' + a: 'T1' + b for a, b in c.tool_map().items()},
            'same_material': [[m, col, lanes, m] for (m, col), lanes
                              in sorted(groups.items())],
        }
        status.update(units)
        return status


class HiCfs:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        # One line with the X/Y motors: hi_motor opens it (hi_rs485)
        self.motor = self.printer.load_object(config, 'hi_motor')
        self.line = self.printer.lookup_object('hi_rs485')
        self.sensor_name = config.get('filament_sensor', 'filament_sensor')
        self.data_file = config.get('data_file',
                                    '/mnt/UDISK/klipper-hi/hi_cfs.json')
        # Stock has refill on (work package); same material and colour only
        self.refill = config.getboolean('auto_refill', True)
        self.poll_interval = config.getfloat('poll_interval', POLL_INTERVAL,
                                             above=0.)
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.connected = False
        self.enabled = True
        self.version = None
        self.temperature = self.humidity = 0
        self.mode = None
        self.buffer = None
        self.misses = 0
        self.slots = {letter: self._empty_slot() for letter in proto.LETTERS}
        self.hub = None             # slot letter whose filament is in the hub
        self.loaded = None          # slot letter whose filament is in the head
        self.place = 'unknown'
        self.useup = False
        self.last_error = ''
        self.changing = False
        self.pending = None         # change to try again at RESUME
        self.need_tool = None       # E position at START_PRINT, head empty
        self.motor_fault = False
        self.map = {}               # BOX_MODIFY_TN: tool slot -> box slot
        self.saved_fan = None
        self.saved = {}
        self.poll_timer = None
        self.tool_timer = None
        self._load_data()
        self.printer.add_object('box', BoxStatus(self))
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.printer.register_event_handler('hi_motor:fault',
                                            self._motor_fault)
        for name in ('STATUS', 'CONNECT', 'LOAD', 'UNLOAD', 'REFILL',
                     'FLUSH', 'SLOT', 'MAP', 'ENABLE', 'REFRESH', 'EVENT',
                     'CUT_UNLOAD', 'SAVE_FAN', 'RESTORE_FAN'):
            func = getattr(self, 'cmd_HI_CFS_' + name)
            self.gcode.register_command('HI_CFS_' + name, func,
                                        desc=func.__doc__)

    @staticmethod
    def _empty_slot():
        return {'present': False, 'label': 'none', 'tagged': False,
                'material': '', 'color': '', 'remain': -1}

    # Slot data that the box can't tell: what the user set
    def _load_data(self):
        try:
            with open(self.data_file) as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        for letter, values in data.get('slots', {}).items():
            if letter in self.slots:
                for key in ('material', 'color'):
                    self.slots[letter][key] = str(values.get(key, ''))
        self.map = {k: v for k, v in data.get('map', {}).items()
                    if k in proto.LETTERS and v in proto.LETTERS}
        if data.get('loaded') in proto.LETTERS:
            self.loaded = data['loaded']

    def _save_data(self):
        if self.file_check:
            return
        data = {'slots': {k: {'material': v['material'], 'color': v['color']}
                          for k, v in self.slots.items()},
                'map': self.map, 'loaded': self.loaded}
        try:
            folder = os.path.dirname(self.data_file)
            if folder and not os.path.isdir(folder):
                os.makedirs(folder)
            tmp = self.data_file + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(data, f)
            os.rename(tmp, self.data_file)
        except OSError as e:
            logging.warning("hi_cfs: could not save %s: %s",
                            self.data_file, e)

    def tool_map(self):
        return {a: self.map.get(a, a) for a in proto.LETTERS}

    # ---- the line
    def _q(self, func, data=b'', timeout=None, addr=proto.BOX,
           first=proto.REQUEST, reply_addrs=(proto.BOX,)):
        """Ask the box; (status, data) or None. Waits for X/Y to stand
        still first: nothing may move while the box holds the line."""
        frame = proto.build(func, data, addr, first)
        if timeout is None:
            timeout = proto.TIMEOUTS['short']
        if self.changing and timeout > 1.:
            self.printer.lookup_object('toolhead').wait_moves()
        return self.line.query(
            frame, lambda buf: proto.find_reply(buf, func, reply_addrs),
            timeout)

    def _ask(self, func, data=b'', timeout=None, place=None):
        """Ask the box and insist on an answer. Errors carry where the
        filament is."""
        reply = self._q(func, data, timeout)
        what = "%02x %s" % (func, bytes(data).hex())
        if reply is None:
            raise ChangeError("The CFS box does not answer (%s)" % (what,),
                              place or self.place)
        status, payload = reply
        if status not in (proto.ST_OK, proto.ST_EVENT):
            raise ChangeError("The CFS box answered error %02x to %s"
                              % (status, what), place or self.place)
        return payload

    # ---- finding the box
    def _ready(self):
        if not self.file_check:
            self.reactor.register_callback(self._start)

    def _start(self, eventtime):
        # The head's sensor reports its first state up to 1 s late
        # (debounce_delay): wait for it, it tells where the filament is
        self._wait(SENSOR_SETTLE)
        self.connect()

    def connect(self, quiet=False):
        """Look for the box. No box: one line in the log, nothing else."""
        if self.file_check:
            return False
        try:
            found = self._connect()
        except self.printer.command_error as e:
            logging.warning("hi_cfs: %s", e)
            found = False
        if not found:
            if self.connected or not quiet:
                logging.info("hi_cfs: no CFS box found")
            self.connected = False
            return False
        self.connected = True
        self.misses = 0
        when = self.reactor.monotonic() + self.poll_interval
        if self.poll_timer is None:
            self.poll_timer = self.reactor.register_timer(self._poll, when)
        else:
            self.reactor.update_timer(self.poll_timer, when)
        return True

    def _connect(self):
        reply = self._q(0x0a)
        if reply is None:
            # It forgets its address when its power goes off. Hi code (the
            # Hi's own auto_addr): wake it from its loader, find it, give it
            # address 01, check
            self.line.send(proto.build(0x0b, b'\x01', proto.EVERYONE,
                                       proto.ADDRESSING))
            info = self._q(0xa1, b'\xfe\xfe', proto.TIMEOUTS['find'],
                           proto.BOX_BROADCAST, proto.ADDRESSING,
                           (proto.BOX_BROADCAST, proto.BOX))
            if info is None or len(info[1]) != 14:
                return False
            uniid = info[1][2:]
            if self._q(0xa0, bytes([proto.BOX]) + uniid, proto.TIMEOUTS['find'],
                       proto.BOX_BROADCAST, proto.ADDRESSING,
                       (proto.BOX_BROADCAST, proto.BOX)) is None:
                return False
            self._q(0xa2, b'', None, proto.BOX, proto.ADDRESSING)
            self._q(0xa3, b'', None, proto.BOX, proto.ADDRESSING)
            end = self.reactor.monotonic() + ADDRESS_WAKE
            while reply is None and self.reactor.monotonic() < end:
                reply = self._q(0x0a)
            if reply is None:
                return False
            logging.info("hi_cfs: the box has its address again")
        self._take_state(*reply)
        version = self._q(0x14)
        if version is not None:
            self.version = proto.decode_version(version[1])
            logging.info("hi_cfs: CFS box found, firmware %s", self.version)
            if self.version != '1.2.2':
                # Only 1.2.2 was seen on a Hi (work package)
                logging.info("hi_cfs: box firmware %s was not seen on a Hi"
                             " before (1.2.2 was)", self.version)
        self._refresh_slots(0x0f)
        hub = self._q(0x08, b'\x01')
        if hub is not None:
            found = proto.letters(hub[1][0]) if hub[1] else []
            self.hub = found[0] if found else None
        if self.hub is not None and not self.changing:
            # The head's sensor may not have reported yet after a start
            self._wait_head(True, SENSOR_SETTLE * 2)
        self._check_head()
        return True

    def _check_head(self):
        """Work out where the filament is after a start."""
        if self.head():
            if self.hub is not None:
                self.loaded = self.hub
            self.place = 'head'
        else:
            if self.loaded is not None:
                self.loaded = None
                self._save_data()
            self.place = 'hub' if self.hub else 'box'

    def _refresh_slots(self, bits):
        present = self._q(0x08, b'\x00')
        if present is not None and present[1]:
            for letter in proto.LETTERS:
                was = self.slots[letter]['present']
                now = bool(present[1][0] & proto.slot_bit(letter))
                if was and not now:
                    self.slots[letter].update(present=False, label='none',
                                              tagged=False, remain=-1)
                self.slots[letter]['present'] = now
        bits &= sum(proto.slot_bit(c) for c in proto.LETTERS
                    if self.slots[c]['present']) or 0
        if not bits:
            return
        tags = self._q(0x02, bytes([bits]))
        if tags is not None:
            for letter, label in proto.decode_tags(tags[1]).items():
                s = self.slots[letter]
                s['label'] = label
                s['tagged'] = label not in ('unknown', 'none', '')
                if s['tagged']:
                    # The label is all the box gives: keep it as material
                    s['material'] = label
        remain = self._q(0x03, bytes([bits]))
        if remain is not None:
            for letter, value in proto.decode_remain(remain[1]).items():
                self.slots[letter]['remain'] = value

    def _take_state(self, status, data):
        if status == proto.ST_EVENT:
            try:
                events = proto.decode_events(data)
            except ValueError:
                return
            self._events(events)
            return
        try:
            state = proto.decode_state(data)
        except ValueError:
            return
        self.temperature = state['temperature']
        self.humidity = state['humidity']
        self.mode = state['mode']

    def _events(self, events):
        changed = 0
        for letter, what in sorted(events.items()):
            logging.info("hi_cfs: slot %s: %s", letter, what)
            changed |= proto.slot_bit(letter)
            if (what == 'taken out' and letter == self.loaded
                    and self._printing()):
                # The end left the box: the tube still feeds the head
                self.useup = True
                self.gcode.respond_info(
                    "CFS slot %s ran out. The print carries on with the"
                    " filament in the tube." % (letter,))
        # Ask for the normal state again (Hi log), and what changed
        reply = self._q(0x0a)
        if reply is not None and reply[0] == proto.ST_OK:
            self._take_state(*reply)
        self._refresh_slots(changed)

    # ---- watching the box
    def _poll(self, eventtime):
        if (not self.connected or self.changing or self.line.test()
                or self.printer.is_shutdown()):
            return eventtime + self.poll_interval
        try:
            reply = self._q(0x0a, timeout=1.)
            if reply is not None and reply[0] == proto.ST_EVENT:
                self._take_state(*reply)
                reply = self._q(0x0a, timeout=1.)
        except self.printer.command_error as e:
            logging.warning("hi_cfs: %s", e)
            reply = None
        if reply is None:
            self.misses += 1
            if self.misses >= MISSES_LOST:
                self._lost()
                return self.reactor.NEVER
        else:
            self.misses = 0
            self._take_state(*reply)
        return self.reactor.monotonic() + self.poll_interval

    def _lost(self):
        self.connected = False
        text = "The CFS box stopped answering"
        logging.warning("hi_cfs: %s", text)
        if self._printing():
            self.last_error = text
            self._pause_later(text + ". Paused. Check its cable and power,"
                              " then HI_CFS_CONNECT and Resume.")
        else:
            self.gcode.respond_raw("!! %s. HI_CFS_CONNECT looks for it again."
                                   % (text,))

    def _pause_later(self, text):
        """Pause from outside the G-code lock: the file must stop reading
        first (as hi_motor does), then the pause macro runs."""
        def pause(eventtime):
            pause_resume = self.printer.lookup_object('pause_resume')
            pause_resume.send_pause_command()
            try:
                self.gcode.run_script(
                    '_HI_CFS_PAUSE MSG="%s"' % (text.replace('"', "'"),))
            except self.printer.command_error as e:
                logging.warning("hi_cfs: could not pause: %s", e)
        self.reactor.register_callback(pause)

    def _pause_now(self, text):
        """Pause from a command (the file's T, or the runout script). The
        file stops before its next line, as with M600."""
        self._run('_HI_CFS_PAUSE MSG="%s"' % (text.replace('"', "'"),))

    def _watch_tool(self, eventtime):
        """A file that starts with an empty head but chooses no slot would
        print in the air: pause once it has extruded a little."""
        if self.need_tool is None or not self._printing():
            return self.reactor.NEVER
        if self.changing:
            return eventtime + .5
        if self.head():
            self.need_tool = None
            return self.reactor.NEVER
        e = self.printer.lookup_object('toolhead').get_position()[3]
        if e - self.need_tool > NO_TOOL_E:
            self.need_tool = None
            self._pause_later("No filament in the head, and the file chose"
                              " no CFS slot. Load filament, then Resume.")
            return self.reactor.NEVER
        return eventtime + .5

    def _motor_fault(self, axis, errors):
        if self.changing:
            self.motor_fault = True

    # ---- helpers
    def _sensor(self):
        return self.printer.lookup_object(
            'filament_switch_sensor ' + self.sensor_name).runout_helper

    def head(self):
        """Filament at the head's sensor."""
        return bool(self._sensor().filament_present)

    def _printing(self):
        stats = self.printer.lookup_object('print_stats', None)
        if stats is None:
            return False
        state = stats.get_status(self.reactor.monotonic())['state']
        return state == 'printing'

    def _paused(self):
        pause = self.printer.lookup_object('pause_resume', None)
        return pause is not None and pause.is_paused

    def _run(self, script):
        self.gcode.run_script_from_command(script)

    def _wait(self, seconds):
        self.reactor.pause(self.reactor.monotonic() + seconds)

    def _check_abort(self):
        if self.motor_fault:
            raise ChangeError("An X/Y motor faulted during the change",
                              self.place)
        if self.printer.is_shutdown():
            raise ChangeError("Klipper stopped", self.place)

    def _check_connected(self):
        if not self.connected and not self.connect():
            raise ChangeError("No CFS box found", self.place)
        if not self.enabled:
            raise ChangeError("The CFS is turned off for prints"
                              " (HI_CFS_ENABLE ENABLE=1)", self.place)

    def _print_temp(self, temp=None):
        if temp:
            return max(temp, MIN_TEMP)
        extruder = self.printer.lookup_object('extruder')
        target = extruder.get_heater().target_temp
        if self._paused():
            macro = self.printer.lookup_object('gcode_macro PAUSE', None)
            if macro is not None:
                target = max(target, float(macro.variables.get('nozzle', 0)))
        return target if target >= MIN_TEMP else DEFAULT_TEMP

    def _check_cut(self):
        """Before heating: a cut needs this printer's cutter position."""
        macro = self.printer.lookup_object('gcode_macro _HI_CFS_CUT', None)
        try:
            cut_x = float(macro.variables.get('cut_x', 0)) if macro else 0.
        except (TypeError, ValueError):
            cut_x = 0.
        if cut_x <= 0:
            raise ChangeError("The cutter position isn't known (cut_x in"
                              " cfs.cfg), so the filament in the head can't"
                              " be cut", self.place)

    def _heat(self, temp):
        self._run("M104 S%.1f\nTEMPERATURE_WAIT SENSOR=extruder MINIMUM=%.1f"
                  % (temp, temp - 3.))

    def _wait_head(self, want, seconds):
        end = self.reactor.monotonic() + seconds
        while self.head() != want:
            if self.reactor.monotonic() >= end:
                return False
            self._wait(.1)
        return True

    # ---- the steps, in stock's order (Hi log)
    def _unload(self, letter):
        bit = bytes([proto.slot_bit(letter)])
        self.place = 'head'
        self._ask(0x04, b'\x00\x01')
        self._ask(0x08, b'\x00')
        self._ask(0x11, bit + b'\x00', proto.TIMEOUTS['unload_start'])
        self._run("_HI_CFS_CHUTE")
        self._check_abort()
        # At the chute, at print temperature: the extruder pulls first
        self._run("M83\nG1 E-%.1f F%.1f\nM400" % (UNLOAD_PULL, UNLOAD_SPEED))
        hub = self._ask(0x08, b'\x01')
        if hub and hub[0] and proto.letters(hub[0]) != [letter]:
            logging.info("hi_cfs: unload of %s, hub reports %s", letter,
                         hub.hex())
        # The box answers only when it is done (Hi log: 10.7 s)
        self._ask(0x11, bit + b'\x01', proto.TIMEOUTS['unload_finish'])
        if not self._wait_head(False, HEAD_OFF_LIMIT):
            raise ChangeError("The CFS box could not pull slot %s's filament"
                              " out of the head" % (letter,), 'head')
        self.loaded = None
        self.hub = None
        self.place = 'box'
        self._save_data()
        # Hi log: the slots once more after the unload
        self._ask(0x08, b'\x00')

    def _load(self, letter):
        bit = bytes([proto.slot_bit(letter)])
        if not self.slots[letter]['present']:
            self._refresh_slots(proto.slot_bit(letter))
            if not self.slots[letter]['present']:
                raise ChangeError("CFS slot %s has no filament" % (letter,),
                                  self.place)
        self._ask(0x10, bit + b'\x00\x00', proto.TIMEOUTS['load_arm'])
        self.place = 'hub'
        self.hub = letter
        self._ask(0x10, bit + b'\x04\x00')
        end = self.reactor.monotonic() + LOAD_LIMIT
        while not self.head():
            self._check_abort()
            if self.reactor.monotonic() >= end:
                raise ChangeError("Slot %s's filament did not reach the head"
                                  " in %d s" % (letter, LOAD_LIMIT), 'hub')
            self._ask(0x10, bit + b'\x05\x00')
            self._wait_head(True, PUSH_INTERVAL)
        # At once (Hi log): stop feeding, one more push
        self._ask(0x10, bit + b'\x06\x00')
        self._ask(0x10, bit + b'\x05\x00')
        self.place = 'head'
        self._run("M83\nG1 E%.1f F%.1f\nM400" % (GRIP_1, GRIP_1_SPEED))
        self._ask(0x10, bit + b'\x07\x03')
        self._run("M83\nG1 E%.1f F%.1f\nM400" % (GRIP_2, GRIP_2_SPEED))
        buffer = self._ask(0x05)
        self.buffer = buffer[0] if buffer else None
        self._ask(0x04, bit + b'\x00')
        self.loaded = letter
        self.useup = False
        self._save_data()

    def _wheel(self):
        payload = self._q(0x0e, b'\x01')
        if payload is None or len(payload[1]) != 4:
            return None
        return proto.decode_wheel(payload[1])

    def _flush(self, length):
        """At the chute: push the old colour out, with a wipe after each
        part, and look that the box fed as much as the extruder took."""
        self._run("M106 S%d" % (FLUSH_FAN,))
        after = self._wheel()
        for part in proto.flush_parts(length):
            self._check_abort()
            before = after
            self._run("M83\nG1 E%.3f F%.1f\nM400" % (part, FLUSH_SPEED))
            self._run("_HI_WIPE COUNT=1")
            after = self._wheel()
            if before is not None and after is not None:
                fed = before - after
                if fed < part * CLOG_SHARE:
                    raise ChangeError(
                        "The CFS box fed %.1f mm for %.1f mm of flush:"
                        " a clog or a tangle" % (fed, part), 'head')

    def _same_colour(self, old, new):
        if old is None:
            return False
        a, b = self.slots[old], self.slots[new]
        return bool(a['color'] and a['color'] == b['color']
                    and a['material'] == b['material'])

    def _flush_length(self, old, new, length):
        if length:
            return length
        volume = (proto.FLUSH_SAME_COLOUR if old is None
                  or self._same_colour(old, new)
                  else proto.FLUSH_OTHER_COLOUR)
        return proto.flush_length(volume)

    def _unload_hub(self, letter):
        """A slot's filament is in the tube but not in the head (a load
        that stopped): the box pulls it back. Not in the Hi log: the same
        two halves as an unload, without the extruder."""
        bit = bytes([proto.slot_bit(letter)])
        self._ask(0x04, b'\x00\x01')
        self._ask(0x11, bit + b'\x00', proto.TIMEOUTS['unload_start'])
        self._ask(0x11, bit + b'\x01', proto.TIMEOUTS['unload_finish'])
        self.hub = None
        self.place = 'box'

    # ---- a whole change
    def change(self, letter, length=None, temp=None, refill=False,
               flush=True):
        """Bring slot letter's filament into the head. Raises ChangeError
        with the filament's place; the caller pauses or reports."""
        self._check_connected()
        if self.loaded == letter and self.head() and not refill:
            return False
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        old = self.loaded if self.head() else None
        if self.head() and old is None and not refill:
            raise ChangeError(
                "Filament that isn't from the CFS is in the head. Unload it"
                " first (Unload, or QUIT_MATERIAL)", 'head')
        if old is not None and not refill:
            self._check_cut()
        temp = self._print_temp(temp)
        self.changing = True
        self.motor_fault = False
        sensor = self._sensor()
        sensor_was = sensor.sensor_enabled
        # Every change switches the head's sensor: no runout, no cold grab
        # (trap 4). Stock turns it off too.
        sensor.sensor_enabled = False
        self._save_return()
        try:
            self._lift()
            heater = self.printer.lookup_object('extruder').get_heater()
            if heater.get_temp(self.reactor.monotonic())[0] < temp - 5.:
                # Not hot yet (by hand): heat over the chute, not the bed
                self._run("_HI_CFS_CHUTE")
            self._heat(temp)
            self._check_abort()
            if old is not None and not refill:
                self._run("_HI_CFS_CUT")
                self._check_abort()
                self._unload(old)
            elif refill:
                # The old spool ran out: its end is in the head, the box's
                # hub is free. The new filament pushes the rest out
                self._ask(0x04, b'\x00\x01')
                self.loaded = None
            elif self.hub is not None and self.hub != letter:
                self._unload_hub(self.hub)
            self._run("_HI_CFS_CHUTE")
            self._check_abort()
            self._load(letter)
            if flush:
                self._flush(self._flush_length(old, letter, length))
            self._run("_HI_WIPE COUNT=1")
        finally:
            sensor.sensor_enabled = sensor_was
            self.changing = False
        return True

    def _save_return(self):
        toolhead = self.printer.lookup_object('toolhead')
        fan = self.printer.lookup_object('fan', None)
        extruder = self.printer.lookup_object('extruder')
        self.saved = {
            'pos': toolhead.get_position()[:3],
            'fan': (fan.get_status(self.reactor.monotonic())['speed']
                    if fan is not None else 0.),
            'temp': extruder.get_heater().target_temp,
            'homed': self._homed_xyz()}
        self._run("SAVE_GCODE_STATE NAME=_hi_cfs")

    def _homed_xyz(self):
        toolhead = self.printer.lookup_object('toolhead')
        status = toolhead.get_status(self.reactor.monotonic())
        return status['homed_axes'] == 'xyz'

    def _lift(self):
        pos = self.saved['pos']
        if not self.saved['homed']:
            return
        top = self.printer.lookup_object('hi_z_align').top_position - 3.
        self._run("G90\nG1 Z%.3f F600" % (min(pos[2] + LIFT, top),))

    def _go_back(self, temp=True):
        """Fan and temperature as before, then back over the part at the
        lifted height, and down to where the print was."""
        saved = self.saved
        if not saved:
            return
        fan = saved['fan']
        self._run("M106 S%d" % (round(fan * 255.),) if fan > 0 else "M107")
        if temp:
            self._run("M104 S%.1f" % (saved['temp'],))
        if saved['homed'] and not self.motor.lost:
            x, y, z = saved['pos']
            top = self.printer.lookup_object('hi_z_align').top_position - 3.
            self._run("G90\nG1 Z%.3f F600\nG1 X%.3f Y%.3f F12000\n"
                      "G1 Z%.3f F600" % (min(z + LIFT, top), x, y, z))
        self._run("RESTORE_GCODE_STATE NAME=_hi_cfs")
        self.saved = {}

    def _tool_change(self, letter, length=None):
        """T0 to T3: in a print nothing raises. Anything that goes wrong
        pauses, and RESUME tries the same change again."""
        try:
            if self.change(letter, length) is False:
                return
            self._go_back()
            self.pending = None
        except (ChangeError, self.printer.command_error) as e:
            self._failed(letter, length, e)

    def _failed(self, letter, length, e):
        place = getattr(e, 'place', self.place)
        self.place = place
        text = ("CFS change to slot %s stopped: %s. The filament is in the %s."
                % (letter, e, place))
        self.last_error = text
        logging.warning("hi_cfs: %s", text)
        if self.printer.is_shutdown():
            return
        self.pending = (letter, length)
        try:
            self._go_back(temp=False)
        except self.printer.command_error as e2:
            logging.warning("hi_cfs: could not go back: %s", e2)
        self._pause_now(text + " Resume tries the change again.")

    # ---- events from the macros (_HI_CFS_HOOK)
    def cmd_HI_CFS_EVENT(self, gcmd):
        "Called by the macros: EVENT=start|end|resume|tool|runout"
        event = gcmd.get('EVENT')
        if self.file_check:
            return
        if event == 'start':
            self.pending = None
            self.useup = False
            if not self.connected:
                self.connect()
            if self.connected:
                # Hi log: just before a file starts
                self._q(0x0d, b'\x0f\x00')
                self._q(0x0f, b'\x01')
            self.need_tool = None
            if not self.head():
                self.need_tool = self.printer.lookup_object(
                    'toolhead').get_position()[3]
                if self.tool_timer is None:
                    self.tool_timer = self.reactor.register_timer(
                        self._watch_tool)
                self.reactor.update_timer(self.tool_timer,
                                          self.reactor.monotonic() + .5)
        elif event == 'end':
            self.pending = None
            self.need_tool = None
            if self.connected:
                # Hi log: when the file ends or is cancelled
                self._q(0x0f, b'\x00')
        elif event == 'resume':
            if self.pending is not None:
                letter, length = self.pending
                try:
                    self.change(letter, length)
                    self._go_back()
                except (ChangeError, self.printer.command_error) as e:
                    if self.saved:
                        self._go_back(temp=False)
                    self.last_error = "%s. The filament is in the %s." % (
                        e, getattr(e, 'place', self.place))
                    raise gcmd.error("CFS change to slot %s failed again: %s"
                                     % (letter, self.last_error))
                self.pending = None
        elif event == 'tool':
            tool = gcmd.get_int('T', minval=0, maxval=3)
            letter = self.tool_map()[proto.LETTERS[tool]]
            length = gcmd.get_float('LENGTH', None, above=0.)
            if length is None:
                length = self._next_flush()
            self.need_tool = None
            if self._printing() or self._paused():
                self._tool_change(letter, length)
            else:
                self._by_hand(gcmd, letter, length)
        elif event == 'runout':
            self._runout(gcmd)

    def _next_flush(self):
        """The slicer's flush for this change (_HI_CFS_NEXT in cfs.cfg),
        once."""
        macro = self.printer.lookup_object('gcode_macro _HI_CFS_NEXT', None)
        if macro is None:
            return None
        try:
            value = float(macro.variables.get('flush', 0))
        except (TypeError, ValueError):
            value = 0.
        macro.variables = dict(macro.variables, flush=0)
        return value if value > 0 else None

    def _runout(self, gcmd):
        """The head's sensor went off in a print."""
        old = self.loaded
        if old is None or not self.connected or not self.enabled:
            # Not CFS filament: pause as on a Hi without a box
            self._pause_now("Filament runout. Load filament, then Resume.")
            return
        match = self._refill_slot(old)
        if not match:
            self.pending = None
            self._pause_now("CFS slot %s ran out and no other slot has the"
                            " same material and colour. Load one, then"
                            " Resume." % (old,))
            return
        gcmd.respond_info("CFS slot %s ran out: going on from slot %s"
                          % (old, match))
        try:
            self.change(match, refill=True)
            self._go_back()
        except (ChangeError, self.printer.command_error) as e:
            self._failed(match, None, e)

    def _refill_slot(self, old):
        if not self.refill:
            return None
        want = self.slots[old]
        if not want['material'] or not want['color']:
            return None
        for letter in proto.LETTERS:
            s = self.slots[letter]
            if (letter != old and s['present'] and s['material']
                    == want['material'] and s['color'] == want['color']):
                return letter
        return None

    # ---- by hand
    def _by_hand(self, gcmd, letter, length=None, temp=None, flush=True):
        if self._printing():
            raise gcmd.error("Pause the print first.")
        self._home_xy()
        old_target = self.printer.lookup_object(
            'extruder').get_heater().target_temp
        try:
            changed = self.change(letter, length, temp, flush=flush)
        except (ChangeError, self.printer.command_error) as e:
            if self.saved:
                self._go_back(temp=False)
            self._run("M104 S%.1f" % (old_target,))
            self.last_error = "%s. The filament is in the %s." % (
                e, getattr(e, 'place', self.place))
            raise gcmd.error("CFS load of slot %s stopped: %s"
                             % (letter, self.last_error))
        if changed is False:
            gcmd.respond_info("CFS slot %s is already in the head"
                              % (letter,))
            return
        self._go_back()
        gcmd.respond_info("CFS slot %s is loaded" % (letter,))

    def _home_xy(self):
        toolhead = self.printer.lookup_object('toolhead')
        homed = toolhead.get_status(self.reactor.monotonic())['homed_axes']
        if 'x' not in homed or 'y' not in homed:
            self._run("_HI_LIFT_UNHOMED\n_HI_HOME_XY_HERE")

    def unload(self, gcmd, temp=None, cut=True):
        """Give the head's CFS filament back to the box."""
        self._check_connected()
        if self._printing():
            raise gcmd.error("Pause the print first.")
        if not self.head():
            gcmd.respond_info("No filament in the head")
            return
        if self.loaded is None:
            raise gcmd.error("The filament in the head isn't from the CFS:"
                             " use QUIT_MATERIAL")
        if cut:
            try:
                self._check_cut()
            except ChangeError as e:
                raise gcmd.error(str(e))
        self._home_xy()
        old_target = self.printer.lookup_object(
            'extruder').get_heater().target_temp
        temp = self._print_temp(temp)
        sensor = self._sensor()
        sensor_was = sensor.sensor_enabled
        sensor.sensor_enabled = False
        self.changing = True
        self._save_return()
        letter = self.loaded
        try:
            self._run("_HI_CFS_CHUTE")
            self._heat(temp)
            if cut:
                self._run("_HI_CFS_CUT")
            self._unload(letter)
            # Hi log: after an unload by hand
            self._q(0x0d, b'\x0f\x01')
            self._q(0x0f, b'\x00')
        except (ChangeError, self.printer.command_error) as e:
            self.last_error = "%s. The filament is in the %s." % (
                e, getattr(e, 'place', self.place))
            raise gcmd.error("CFS unload of slot %s stopped: %s"
                             % (letter, self.last_error))
        finally:
            sensor.sensor_enabled = sensor_was
            self.changing = False
            if self.saved:
                self._go_back(temp=False)
            self._run("M104 S%.1f" % (old_target,))
        gcmd.respond_info("CFS slot %s is back in the box" % (letter,))

    # ---- commands
    def _get_slot(self, gcmd, name='SLOT'):
        value = gcmd.get(name).strip().upper()
        if value.startswith('T1') and len(value) == 3:
            value = value[2]      # stock's TNN names: T1A .. T1D
        if value not in proto.LETTERS:
            raise gcmd.error("%s must be A, B, C or D" % (name,))
        return value

    def cmd_HI_CFS_STATUS(self, gcmd):
        "Show the CFS box: slots, humidity, buffer, last error"
        if not self.connected:
            gcmd.respond_info("No CFS box found. HI_CFS_CONNECT looks again.")
            return
        lines = ["CFS box, firmware %s: %d C, humidity %d%%"
                 % (self.version or "?", self.temperature, self.humidity)]
        for letter in proto.LETTERS:
            s = self.slots[letter]
            if not s['present']:
                lines.append("%s: empty" % (letter,))
                continue
            lines.append("%s: %s%s%s%s" % (
                letter, s['material'] or "unknown material",
                " colour %s" % (s['color'],) if s['color'] else "",
                ", %d%% left" % (s['remain'],) if s['remain'] >= 0 else "",
                ", in the head" if letter == self.loaded and self.head()
                else ""))
        buffer = {0: "middle", 1: "full", 2: "empty"}.get(self.buffer,
                                                          "not read yet")
        lines.append("Buffer: %s. Refill: %s." % (buffer,
                                                  "on" if self.refill
                                                  else "off"))
        if self.last_error:
            lines.append("Last error: %s" % (self.last_error,))
        gcmd.respond_info("\n".join(lines))

    def cmd_HI_CFS_CONNECT(self, gcmd):
        "Look for the CFS box again, for example after it was plugged in"
        if self.connect():
            gcmd.respond_info("CFS box found")
        else:
            gcmd.respond_info("No CFS box found")

    def cmd_HI_CFS_LOAD(self, gcmd):
        "Load one CFS slot into the head: SLOT=A [TEMP=250] [FLUSH=1]"
        letter = self._get_slot(gcmd)
        self._by_hand(gcmd, letter, gcmd.get_float('LENGTH', None, above=0.),
                      gcmd.get_float('TEMP', None, above=0.),
                      flush=bool(gcmd.get_int('FLUSH', 1)))

    def cmd_HI_CFS_UNLOAD(self, gcmd):
        "Give the head's filament back to the CFS box: [TEMP=250]"
        self.unload(gcmd, gcmd.get_float('TEMP', None, above=0.))

    def cmd_HI_CFS_CUT_UNLOAD(self, gcmd):
        "Only the unload, without cutting (the cut is done): [TEMP=250]"
        self.unload(gcmd, gcmd.get_float('TEMP', None, above=0.), cut=False)

    def cmd_HI_CFS_FLUSH(self, gcmd):
        "Flush at the chute: LENGTH=mm"
        if self._printing():
            raise gcmd.error("Pause the print first.")
        self._home_xy()
        self._run("_HI_CFS_CHUTE")
        self._heat(self._print_temp(gcmd.get_float('TEMP', None, above=0.)))
        try:
            self._flush(gcmd.get_float('LENGTH', proto.flush_length(
                proto.FLUSH_SAME_COLOUR), above=0.))
        except ChangeError as e:
            raise gcmd.error(str(e))

    def cmd_HI_CFS_REFILL(self, gcmd):
        "Go on from another slot when a spool runs empty: ENABLE=1|0"
        self.refill = bool(gcmd.get_int('ENABLE', minval=0, maxval=1))
        gcmd.respond_info("CFS refill %s" % ("on" if self.refill else "off",))

    def cmd_HI_CFS_SLOT(self, gcmd):
        "Set a slot's material and colour: SLOT=A [MATERIAL=PETG] [COLOR=0FF0000]"
        letter = self._get_slot(gcmd)
        s = self.slots[letter]
        for key in ('MATERIAL', 'COLOR'):
            value = gcmd.get(key, None)
            if value is not None:
                value = value.strip()
                s[key.lower()] = '' if value == '-1' else value
        self._save_data()

    def cmd_HI_CFS_MAP(self, gcmd):
        "Use another slot for a tool: TOOL=A SLOT=B"
        tool, letter = self._get_slot(gcmd, 'TOOL'), self._get_slot(gcmd)
        if tool == letter:
            self.map.pop(tool, None)
        else:
            self.map[tool] = letter
        self._save_data()

    def cmd_HI_CFS_ENABLE(self, gcmd):
        "Use the CFS for prints (1) or the spool holder (0): ENABLE=1|0"
        self.enabled = bool(gcmd.get_int('ENABLE', minval=0, maxval=1))

    def cmd_HI_CFS_REFRESH(self, gcmd):
        "Read the slots, tags and amounts left again"
        self._check_connected()
        self._refresh_slots(0x0f)

    def cmd_HI_CFS_SAVE_FAN(self, gcmd):
        "Remember the part fan"
        fan = self.printer.lookup_object('fan', None)
        self.saved_fan = (fan.get_status(self.reactor.monotonic())['speed']
                          if fan is not None else 0.)

    def cmd_HI_CFS_RESTORE_FAN(self, gcmd):
        "Put the part fan back as remembered"
        if self.saved_fan is None:
            return
        fan, self.saved_fan = self.saved_fan, None
        self._run("M106 S%d" % (round(fan * 255.),) if fan > 0 else "M107")

    def get_status(self, eventtime):
        return {'connected': self.connected, 'enabled': self.enabled,
                'version': self.version, 'temperature': self.temperature,
                'humidity': self.humidity, 'mode': self.mode,
                'buffer': self.buffer,
                'slots': {k: dict(v) for k, v in self.slots.items()},
                'hub': self.hub, 'loaded': self.loaded,
                'in_head': bool(self.loaded and self.head()),
                'place': self.place, 'changing': self.changing,
                'refill': self.refill, 'useup': self.useup,
                'pending': self.pending[0] if self.pending else None,
                'last_error': self.last_error}


def load_config(config):
    return HiCfs(config)
