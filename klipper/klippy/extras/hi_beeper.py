# The Creality Hi's buzzer: a piezo on PWM channel 6 of the printer's own
# computer (owner's Hi tool, tried on real Hi printers). It has no pin on the
# boards. Beeps play in the background, so they never hold up a print.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import os

CHIP = '/sys/class/pwm/pwmchip0'    # Hi
CHANNEL = 6                         # Hi
LOUDEST_HZ = 4200                   # Hi: loudest in the owner's sweep
MAX_QUEUE = 100


class HiBeeper:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.chip = config.get('pwm_chip', CHIP)
        self.channel = config.getint('pwm_channel', CHANNEL, minval=0)
        self.path = '%s/pwm%d' % (self.chip, self.channel)
        self.file_check = (self.printer.get_start_args().get('debugoutput')
                           is not None)
        self.queue = []
        self.playing = self.exported = False
        self.timer = self.reactor.register_timer(self._play)
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('M300', self.cmd_M300,
                               desc=self.cmd_M300.__doc__)
        self.printer.register_event_handler('klippy:disconnect', self._off)

    def _write(self, name, value):
        with open('%s/%s' % (self.path, name), 'w') as f:
            f.write('%d' % (value,))

    def _tone(self, hz):
        period = int(1e9 / hz)
        # The duty can never be longer than the period
        self._write('duty_cycle', 0)
        self._write('period', period)
        self._write('duty_cycle', period // 2)
        self._write('enable', 1)

    def _off(self):
        self.queue = []
        if self.playing:
            self.playing = False
            try:
                self._write('enable', 0)
            except OSError as e:
                logging.warning("hi_beeper: %s", e)

    def _play(self, eventtime):
        try:
            if self.playing:
                self.playing = False
                self._write('enable', 0)
                return eventtime + .1  # a gap, so beeps don't run together
            if not self.queue:
                return self.reactor.NEVER
            if not os.path.isdir(self.path) and not self.exported:
                self.exported = True
                with open(self.chip + '/export', 'w') as f:
                    f.write('%d' % (self.channel,))
                return eventtime + .1
            hz, seconds = self.queue.pop(0)
            if hz:
                self._tone(hz)
                self.playing = True
            return eventtime + seconds
        except OSError as e:
            # A missing buzzer is never a reason to stop
            logging.warning("hi_beeper: %s", e)
            self.queue = []
            return self.reactor.NEVER

    def cmd_M300(self, gcmd):
        "Beep: S=pitch in Hz (0 = silence), P=length in ms"
        # Never refuse: a beep in a file must not stop a print
        hz = gcmd.get_float('S', LOUDEST_HZ)
        seconds = min(max(gcmd.get_float('P', 100.), 1.), 10000.) / 1000.
        if self.file_check or len(self.queue) >= MAX_QUEUE:
            return
        hz = min(max(hz, 100.), 20000.) if hz > 0. else 0.
        idle = not self.queue and not self.playing
        self.queue.append((hz, seconds))
        if idle:
            self.reactor.update_timer(self.timer, self.reactor.NOW)


def load_config(config):
    return HiBeeper(config)
