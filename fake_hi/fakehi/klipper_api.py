# Runs klippy (the real new Klipper in klipper/) and talks to it over its
# API socket.
#
# This file is part of klipper-hi and may be distributed under the GNU GPLv3.
import json
import os
import socket
import subprocess
import sys
import threading
import time

from . import KLIPPY_DIR


class KlipperError(Exception):
    pass


class Klippy:
    def __init__(self, config_path, workdir, klippy_cmd=None):
        """klippy_cmd: how to start klippy.py, default this Python and
        klipper/klippy/klippy.py (the Hi computer check runs it in an
        emulated ARM system instead)."""
        self.sock_path = os.path.join(workdir, 'klippy.sock')
        self.log_path = os.path.join(workdir, 'klippy.log')
        if klippy_cmd is None:
            klippy_cmd = [sys.executable,
                          os.path.join(KLIPPY_DIR, 'klippy.py')]
        cmd = list(klippy_cmd) + [config_path, '-a', self.sock_path,
                                  '-l', self.log_path]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.STDOUT)
        self.sock = None
        self.lock = threading.Lock()
        self.next_id = 1
        self.pending = {}
        self.output = []
        self.reader = None

    def connect(self, timeout=30.):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise KlipperError("klippy exited with code %s"
                                   % (self.proc.returncode,))
            if os.path.exists(self.sock_path):
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.connect(self.sock_path)
                    self.sock = s
                    break
                except OSError:
                    pass
            time.sleep(0.1)
        if self.sock is None:
            raise KlipperError("klippy API socket did not appear")
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.request('gcode/subscribe_output',
                     {'response_template': {'key': 'output'}})

    def _read(self):
        buf = b''
        while True:
            try:
                data = self.sock.recv(65536)
            except OSError:
                data = b''
            if not data:
                with self.lock:
                    for ev in self.pending.values():
                        ev['resp'] = {'error': {'message': 'klippy gone'}}
                        ev['event'].set()
                return
            buf += data
            while b'\x03' in buf:
                raw, buf = buf.split(b'\x03', 1)
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if msg.get('key') == 'output':
                    self.output.append(msg['params']['response'])
                    continue
                with self.lock:
                    ev = self.pending.pop(msg.get('id'), None)
                if ev is not None:
                    ev['resp'] = msg
                    ev['event'].set()

    def request(self, method, params=None, timeout=60.):
        with self.lock:
            rid = self.next_id
            self.next_id += 1
            ev = {'event': threading.Event(), 'resp': None}
            self.pending[rid] = ev
        msg = {'id': rid, 'method': method, 'params': params or {}}
        self.sock.sendall(json.dumps(msg).encode() + b'\x03')
        if not ev['event'].wait(timeout):
            with self.lock:
                self.pending.pop(rid, None)
            raise KlipperError("no answer to %s within %.0f s"
                               % (method, timeout))
        resp = ev['resp']
        if 'error' in resp:
            raise KlipperError(resp['error'].get('message', str(resp)))
        return resp.get('result', {})

    def info(self):
        return self.request('info', timeout=10.)

    def wait_ready(self, timeout=60.):
        """Return (state, message) once klippy is ready, or has failed."""
        end = time.monotonic() + timeout
        state, message = 'startup', ''
        while time.monotonic() < end:
            try:
                res = self.info()
            except KlipperError:
                time.sleep(0.2)
                continue
            state, message = res.get('state'), res.get('state_message', '')
            if state in ('ready', 'error', 'shutdown'):
                return state, message
            time.sleep(0.2)
        return state, "klippy not ready after %.0f s: %s" % (timeout, message)

    def gcode(self, script, timeout=120.):
        return self.request('gcode/script', {'script': script},
                            timeout=timeout)

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10.)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
