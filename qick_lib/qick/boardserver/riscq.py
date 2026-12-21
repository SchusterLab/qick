"""Second personality of the board server: RISC-Q (lab change, opt-in).

With riscq mode enabled (`--riscq-bits DIR`), load_image(kind='riscq', bundle=NAME)
hands the FPGA to RISC-Q's own Pyro5 board server (`python -m riscq.board.server`,
from github.com/Wu-Quantum-Application-System-Group/RISC-Q, software/), run as a
supervised child of this process, and load_image(kind='qick', image=...) takes it
back. The switch sequence lives in server.py (BoardServer._switch_to_riscq and
_switch_to_qick); this module has the two pieces it drives:

    RiscqChild     starts, health-checks and stops the RISC-Q server process
    NameRegistry   optional Pyro name-server entries; only register/remove are
                   ever called. This module never starts, stops or restarts a
                   name server.

RISC-Q's server programs the FPGA itself when started with --bundle (it constructs
PynqDriver(top.xsa, params.json, download=True) before its daemon listens), so
starting the child is the programming step. NOTHING HERE HAS RUN ON A BOARD; see
slab/notes/riscq-switch.md for what is untested.

Board side: stdlib only (Pyro4/Pyro5 imported lazily, only when a name server is
configured). Python 3.8 syntax.
"""
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque

log = logging.getLogger('qick.boardserver')

RISCQ_DEFAULTS = {
    'bits': None,              # RISC-Q bundle store (riscq-board-server --bits); None: riscq mode off
    'python': None,            # interpreter for the child; None: the server's own (sys.executable)
    'path': None,              # prepended to the child's PYTHONPATH (a RISC-Q software/ checkout), optional
    'module': 'riscq.board.server',
    'host': '0.0.0.0',         # what the child listens on
    'port': 9091,              # RISC-Q's default
    'name': None,              # name-server name of the child; None: 'riscq.' + the server name
    'ready_timeout_s': 300.0,  # bundle load (overlay download, clocks, MTS) happens before the ready line
    'stop_timeout_s': 10.0,    # SIGTERM, then SIGKILL after this
    'health_period_s': 2.0,    # supervisor poll period
    'extra_args': [],
}

NS_DEFAULTS = {
    'host': None,              # name server host; None: no name-server entries at all
    'port': 8888,              # qick.pyro's default name-server port
    'pyro': 4,                 # 4: a qick.pyro (Pyro4) name server; 5: a Pyro5 one
    'qick_uri': None,          # what to register under the server name in QICK mode; None: nothing
    'advertise_host': None,    # address put in the child's URI; None: the interface facing the name server
}

READY_MARK = 'riscq board server @'
_BUNDLE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')


class RiscqError(Exception):
    def __init__(self, message, output=None):
        super().__init__(message)
        self.output = output or []


def riscq_config(cfg, server_name):
    """Normalised riscq settings (RISCQ_DEFAULTS filled in), or None when riscq mode is off."""
    c = dict(RISCQ_DEFAULTS)
    c.update(cfg or {})
    if not c['bits']:
        return None
    c['bits'] = os.path.abspath(os.path.expanduser(c['bits']))
    c['python'] = c['python'] or sys.executable
    if not c['name']:
        c['name'] = 'riscq.%s' % (server_name or 'board')
    return c


def check_bundle(bits_dir, bundle):
    """Path of a RISC-Q bundle after checking it has what RISC-Q's load() needs
    (top.xsa, params.json). Raises ValueError (nothing has been touched yet)."""
    if not isinstance(bundle, str) or not _BUNDLE_RE.match(bundle) or '..' in bundle:
        raise ValueError('bundle must be a plain directory name in the RISC-Q bundle store, got %r' % (bundle,))
    d = os.path.join(bits_dir, bundle)
    missing = [f for f in ('top.xsa', 'params.json') if not os.path.isfile(os.path.join(d, f))]
    if missing:
        have = sorted(os.listdir(d)) if os.path.isdir(d) else '<no bundle directory>'
        raise ValueError('RISC-Q bundle %r: missing %s in %s (have: %s)' % (bundle, missing, d, have))
    return d


def list_bundles(bits_dir):
    if not bits_dir or not os.path.isdir(bits_dir):
        return []
    out = []
    for n in sorted(os.listdir(bits_dir)):
        try:
            check_bundle(bits_dir, n)
            out.append(n)
        except ValueError:
            pass
    return out


# --- the child process ---------------------------------------------------------

class RiscqChild:
    """One run of RISC-Q's board server as a child process.

    start() launches it with --bundle (which programs the FPGA), waits for its
    ready line and a TCP connect to its port, and raises RiscqError (child
    stopped) when either does not come. health() is the cheap periodic check
    (process alive, port accepting). stop() terminates, waits, kills on timeout.
    popen is injectable for tests."""

    def __init__(self, cfg, bundle, popen=subprocess.Popen):
        self.cfg = cfg
        self.bundle = bundle
        self._popen = popen
        self.proc = None
        self.output = deque(maxlen=200)      # last lines of the child's stdout+stderr
        self._ready = threading.Event()
        self._reader = None
        self.started_at = None

    def argv(self):
        c = self.cfg
        return ([c['python'], '-u', '-m', c['module'], '--bits', c['bits'], '--bundle', self.bundle,
                 '--host', c['host'], '--port', str(c['port'])] + [str(a) for a in c.get('extra_args') or []])

    def env(self):
        env = dict(os.environ)
        if self.cfg.get('path'):
            env['PYTHONPATH'] = os.pathsep.join([self.cfg['path']] + ([env['PYTHONPATH']]
                                                                      if env.get('PYTHONPATH') else []))
        return env

    @property
    def pid(self):
        return None if self.proc is None else self.proc.pid

    def start(self):
        self.started_at = time.time()
        log.info('riscq: starting %s', ' '.join(self.argv()))
        # own session: a Ctrl-C at the server's terminal does not reach the child; stop() does
        self.proc = self._popen(self.argv(), env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True, universal_newlines=True,
                                bufsize=1)
        self._reader = threading.Thread(target=self._read, name='riscq-out', daemon=True)
        self._reader.start()
        deadline = time.monotonic() + float(self.cfg['ready_timeout_s'])
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                self._reader.join(1.0)
                out = list(self.output)
                raise RiscqError('RISC-Q server exited with code %s before it was ready; last output: %s'
                                 % (self.proc.returncode, ' | '.join(out[-8:]) or '<none>'), out)
            if self._ready.is_set() and self._port_open():
                return
            time.sleep(0.05)
        out = list(self.output)
        self.stop()
        raise RiscqError('RISC-Q server not ready within %.0f s (ready line seen: %s); stopped it; last output: %s'
                         % (self.cfg['ready_timeout_s'], self._ready.is_set(), ' | '.join(out[-8:]) or '<none>'), out)

    def _read(self):
        try:
            for line in self.proc.stdout:
                line = line.rstrip('\n')
                self.output.append(line)
                log.info('riscq[%s]: %s', self.pid, line)
                if READY_MARK in line:
                    self._ready.set()
        except Exception as e:      # pipe closed under us at stop
            log.debug('riscq: output reader ended: %s', e)

    def _port_open(self, timeout=1.0):
        host = self.cfg['host']
        host = '127.0.0.1' if host in ('0.0.0.0', '', None) else host
        try:
            with socket.create_connection((host, int(self.cfg['port'])), timeout=timeout):
                return True
        except OSError:
            return False

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def health(self):
        """{'ok', 'alive', 'returncode', 'port_open'}"""
        alive = self.alive()
        port = alive and self._port_open()
        return {'ok': bool(alive and port), 'alive': alive,
                'returncode': None if self.proc is None else self.proc.returncode, 'port_open': bool(port)}

    def stop(self):
        """Terminate, wait, kill on timeout. Returns how it ended."""
        p = self.proc
        if p is None:
            return {'stopped': 'never started'}
        if p.poll() is not None:
            return {'stopped': 'had exited', 'returncode': p.returncode}
        how = 'terminated'
        try:
            p.send_signal(signal.SIGTERM)
            p.wait(timeout=float(self.cfg['stop_timeout_s']))
        except subprocess.TimeoutExpired:
            how = 'killed after %.0f s' % self.cfg['stop_timeout_s']
            log.warning('riscq: child %s ignored SIGTERM for %.0f s; killing it', p.pid, self.cfg['stop_timeout_s'])
            p.kill()
            p.wait(timeout=10)
        if self._reader is not None:
            self._reader.join(2.0)
        log.info('riscq: child %s %s (code %s)', p.pid, how, p.returncode)
        return {'stopped': how, 'returncode': p.returncode}

    def describe(self):
        return {'pid': self.pid, 'argv': self.argv(), 'started_at': self.started_at, 'port': self.cfg['port'],
                'object_id': 'riscq.board', 'last_output': list(self.output)[-5:]}


# --- name server ----------------------------------------------------------------

class NameRegistry:
    """No name server: every call does nothing. The interface the server uses."""
    configured = False

    def register(self, name, uri, metadata=None):
        return None

    def remove(self, name):
        return None

    def describe(self):
        return None


class PyroNameRegistry(NameRegistry):
    """Entries in an existing Pyro name server (Pyro4 as qick.pyro starts it, or Pyro5).
    Only locate + register/remove: never starts, stops or restarts the name server.
    Every call re-locates it, so a name server restarted by someone else is found again."""
    configured = True

    def __init__(self, host, port=8888, pyro=4):
        if int(pyro) not in (4, 5):
            raise ValueError('ns pyro must be 4 or 5')
        self.host, self.port, self.pyro = host, int(port), int(pyro)

    def _ns(self):
        if self.pyro == 4:
            import Pyro4
            return Pyro4.locateNS(host=self.host, port=self.port)
        import Pyro5.api
        return Pyro5.api.locate_ns(host=self.host, port=self.port)

    def register(self, name, uri, metadata=None):
        ns = self._ns()
        try:
            ns.register(name, uri, metadata=set(metadata or ()))
        finally:
            _close(ns)

    def remove(self, name):
        ns = self._ns()
        try:
            return ns.remove(name)
        finally:
            _close(ns)

    def describe(self):
        return {'host': self.host, 'port': self.port, 'pyro': self.pyro}


def _close(proxy):
    rel = getattr(proxy, '_pyroRelease', None)
    if rel is not None:
        try:
            rel()
        except Exception:
            pass


def make_registry(ns_cfg):
    c = dict(NS_DEFAULTS)
    c.update(ns_cfg or {})
    if not c['host']:
        return NameRegistry(), c
    return PyroNameRegistry(c['host'], c['port'], c['pyro']), c


def _route_addr(host, port):
    """Local address of the interface that routes to host (no packet is sent), or None."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, int(port)))
        addr = s.getsockname()[0]
        return None if addr.startswith('127.') or addr == '0.0.0.0' else addr
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def advertise_host(ns_cfg, client_ip=None):
    """(address other machines reach the child at, fixed). In order: the configured one; the
    local address of the interface that routes to the name server; that of the interface that
    routes to the last authenticated client (not cached: fixed False); the hostname (BFG1,
    2026-12-20: 'pynq', which the lab PC could not resolve)."""
    if ns_cfg.get('advertise_host'):
        return ns_cfg['advertise_host'], True
    if ns_cfg.get('host'):
        addr = _route_addr(ns_cfg['host'], ns_cfg.get('port') or 8888)
        if addr:
            return addr, True
    if client_ip:
        addr = _route_addr(client_ip, 9)
        if addr:
            return addr, False
    return socket.gethostname(), False
