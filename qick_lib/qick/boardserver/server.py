"""The board server: TCP, authentication, request handling, delivery.

Threads, not asyncio. The hardware calls (MMIO, DMA waits, QickSoc construction)
are blocking and the drain has to run in its own thread whatever the network side
does; with threads each piece is a plain blocking loop that is easy to read on a
3.8 board, and there are only a handful of clients. Per connection there is a
reader thread (parses requests, enqueues replies) and a sender thread (the only
writer on that socket: replies first, then the chunks and events of the jobs the
connection owns or watches, read from the job stores). A client that vanishes,
even mid-frame, ends its two threads; its jobs keep running and keep their chunks.

The server process is the only holder of the QickSoc (inside the backend), and
takes an exclusive lock file so a second server can see the board is owned.
"""
import errno
import functools
import glob
import hashlib
import hmac
import json
import logging
import os
import platform
import re
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import OrderedDict, deque

from .. import get_version
from . import protocol as P
from .protocol import RequestError, ProtocolError
from .jobs import JobManager
from .backend import ProgramError, LimitError
from . import rf as RF
from . import riscq as RQ
from . import images as IM
from . import boardmem

log = logging.getLogger('qick.boardserver')

# refused while the board is handed to RISC-Q (riscq mode, any state of it)
QICK_ONLY_TYPES = {'get_config', 'put_prog', 'submit', 'rf_get', 'rf_set', 'rf_clear_flags', 'call'}

READ_TYPES = {'get_config', 'get_state', 'status', 'subscribe', 'unsubscribe', 'list_images', 'current_image', 'bye',
              'rf_get'}

_HERE = os.path.dirname(os.path.abspath(__file__))
ALLOW_FILE = os.path.join(_HERE, 'call_allow.json')
_IDENT_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,99}$')
RUN_TAIL_BYTES = 20000
RUN_CHUNK_BYTES = 4 << 20
# what a run's process is told about the bitstream on the FPGA (Server._loaded_env); never inherited
LOADED_ENV_KEYS = ('QICK_SERVE_LOADED_BIT', 'QICK_SERVE_LOADED_HWH', 'QICK_SERVE_LOADED_BIT_SHA256',
                   'QICK_SERVE_LOADED_HWH_SHA256', 'QICK_SERVE_LOAD_ID')


def load_allow_list(path=None):
    """The `call` allow-list: {target: {"read": [methods], "change": [methods]}} (keys
    starting with "_" are comments). Raises ValueError for a malformed file."""
    with open(path or ALLOW_FILE) as f:
        doc = json.load(f)
    out = {}
    for target, spec in doc.items():
        if target.startswith('_'):
            continue
        if target != 'soc' and not (target.startswith('soc.') and
                                    all(_IDENT_RE.match(p) for p in target.split('.')[1:])):
            raise ValueError('allow-list target %r: must be "soc" or "soc.<attr>"' % target)
        read, change = set(spec.get('read', [])), set(spec.get('change', []))
        both = read & change
        if both:
            raise ValueError('allow-list target %r: %s both read and change' % (target, sorted(both)))
        out[target] = {'read': read, 'change': change}
    return out


def open_files():
    """{'open', 'limit'} of this process; None where it cannot be read (also when no handle is left to look with)."""
    try:
        import resource
        return {'open': len(os.listdir('/proc/self/fd')), 'limit': resource.getrlimit(resource.RLIMIT_NOFILE)[0]}
    except (OSError, ImportError, ValueError):
        return None


def board_health():
    """Uptime of the board and the memory its kernel has, in kB; fields that cannot be read are left out."""
    out = {}
    try:
        with open('/proc/uptime') as f:
            out['uptime_s'] = float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        pass
    m = boardmem.read()
    for name, key in (('cma_total_kb', 'cma_total'), ('cma_free_kb', 'cma_free'), ('available_kb', 'mem_available'),
                      ('largest_free_kb', 'largest_free')):
        if m.get(key) is not None:
            out[name] = m[key] // 1024
    return out


def server_code_hash():
    h = hashlib.sha256()
    for fn in sorted(os.listdir(_HERE)):
        if fn.endswith('.py'):
            with open(os.path.join(_HERE, fn), 'rb') as f:
                h.update(fn.encode() + b'\0' + f.read())
    return h.hexdigest()


# --- lock file ---------------------------------------------------------------

def acquire_lock_file(path, info):
    """Take an exclusive flock on `path` and write `info` (JSON) into it.

    Returns the open file, which must stay open for the life of the process; the
    kernel drops the lock when the process dies, so a stale file is harmless.
    Raises RuntimeError naming the holder if another process has it.
    """
    import fcntl
    f = open(path, 'a+')
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        if e.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
            raise
        f.seek(0)
        holder = f.read().strip()
        f.close()
        raise RuntimeError('the board is owned by another process (lock file %s held; it says: %s)' % (path, holder))
    f.seek(0)
    f.truncate()
    f.write(json.dumps(info))
    f.flush()
    return f


def board_lock_holder(path):
    """For other programs (e.g. a Pyro server): None if the board lock is free,
    else the holder's info. Does not keep the lock."""
    import fcntl
    if not os.path.exists(path):
        return None
    with open(path, 'a+') as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.seek(0)
            return f.read().strip() or 'unknown holder'
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    return None


# --- configuration -----------------------------------------------------------

DEFAULTS = {
    'host': '0.0.0.0',
    'port': 8788,
    'token_file': None,
    'insecure_fake': False,
    'image_dir': None,
    'lock_file': '/tmp/qick-boardserver.lock',
    'max_queue_bytes': 256 << 20,
    'max_retention_s': 24 * 3600,
    'allow_job_image_load': False,
    'auth_fail_delay_s': 1.0,
    'auth_timeout_s': 30.0,
    'frame_timeout_s': 60.0,
    'send_stall_timeout_s': 600.0,
    'program_cache_size': 64,
    'max_connections': 32,
    # RF cards (images whose soc has QICK box daughter cards): readout amplifiers off
    # before a load, safe state after it (rf.py). Off only by a deliberate setting.
    'rf_safe_on_load': True,
    'rf_settle_s': 0.2,
    # DAC_AVTT: pin the rail (volts, e.g. 2.5 where the external chain is calibrated at
    # 2.5 V); an image that needs another value is never loaded. None: no pin.
    'dac_avtt_V': None,
    'dac_avtt_keep': False,    # with dac_avtt_V: load a tproc image that asks for a higher rail, and leave the rail
    # run entries: where the per-run output directories go (None: <tmp>/qick-boardserver-runs),
    # how many finished run directories to keep, and the cap on output bytes sent per run
    'run_dir': None,
    'run_keep': 20,
    'run_max_output_bytes': 1 << 30,
    # call: the allow-list file (None: call_allow.json shipped in the package)
    'call_allow_file': None,
    # second personality (riscq.py, lab change): off unless riscq.bits is set
    'name': None,              # this board's name (name-server entry, default RISC-Q name riscq.<name>)
    'riscq': None,             # riscq.RISCQ_DEFAULTS
    'ns': None,                # riscq.NS_DEFAULTS; no host: no name-server entries
    # the Pyro compatibility front (pyrofront.py): off unless pyro_name is set
    'pyro_name': None,
    'pyro_ns_host': 'localhost',
    'pyro_ns_port': 8888,
    'pyro_host': None,          # address to listen on; default: chosen as qick.pyro.start_server does
    'pyro_iface': None,         # network interface to listen on instead
    'pyro_port': 0,             # 0: any free port, as the stock server
    'pyro_idle_s': 60.0,        # a Pyro client that made no call for this long gives the board up
    'pyro_share': False,        # True: Pyro clients at different addresses may use the board together (as stock)
}


class Connection:
    def __init__(self, server, sock, peer, cid):
        self.server = server
        self.sock = sock
        self.peer = peer
        self.id = cid
        self.label = None
        self.role = None
        self.nonce = None
        self.authed = False
        self.connected_at = server.clock()
        self.closed = threading.Event()
        self.wake = threading.Event()
        self.outq = deque()
        self.outlock = threading.Lock()
        self.attachments = OrderedDict()   # job id -> dict(job, cursor, owner, newest_only)
        self.reader = threading.Thread(target=self._read_loop, name='bs-read-%s' % cid, daemon=True)
        self.sender = threading.Thread(target=self._send_loop, name='bs-send-%s' % cid, daemon=True)

    def start(self):
        self.server.jobs.add_listener(self.wake.set)
        self.reader.start()
        self.sender.start()

    # --- output ---
    def enqueue(self, header, body=b''):
        with self.outlock:
            self.outq.append((header, body))
        self.wake.set()

    def reply(self, req, typ, body=b'', **fields):
        h = {'type': typ, 'reply_to': req.get('id')}
        h.update(fields)
        self.enqueue(h, body)

    def error(self, req, code, message, **fields):
        h = {'type': 'error', 'reply_to': req.get('id') if req else None, 'code': code, 'message': message,
             'request_type': req.get('type') if req else None}
        h.update(fields)
        self.enqueue(h)

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.wake.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.server._connection_closed(self)

    def close_after_flush(self):
        self.enqueue({'type': '_close'})

    def _send(self, header, body=b''):
        P.send_frame(self.sock, header, body, stall_timeout=self.server.cfg['send_stall_timeout_s'],
                     should_stop=self.closed.is_set)

    def _send_loop(self):
        jobs = self.server.jobs
        try:
            while not self.closed.is_set():
                self.wake.wait(0.5)
                self.wake.clear()
                progressed = True
                while progressed and not self.closed.is_set():
                    progressed = False
                    while True:
                        with self.outlock:
                            item = self.outq.popleft() if self.outq else None
                        if item is None:
                            break
                        if item[0].get('type') == '_close':
                            self.close()
                            return
                        self._send(*item)
                        progressed = True
                    for jid, att in list(self.attachments.items()):
                        for _ in range(16):
                            nxt = jobs.next_item(att['job'], att['cursor'], att['newest_only'])
                            if nxt is None:
                                break
                            kind, obj = nxt
                            if kind == 'chunk':
                                self._send(obj.header(att['job']), obj.parts)
                            elif kind == 'event':
                                self._send({k: v for k, v in obj.items() if k != 'pos'})
                            else:
                                if att['owner']:
                                    att['job'].times['sent'] = self.server.clock()
                                self._send(dict(obj, subscriber=not att['owner']))
                                self.attachments.pop(jid, None)
                                break
                            progressed = True
                        with self.outlock:
                            if self.outq:
                                break
        except (ConnectionError, OSError) as e:
            log.info('connection %s (%s): send ended: %s', self.id, self.label, e)
        except Exception:
            log.exception('connection %s: sender failed', self.id)
        finally:
            self.close()

    # --- input ---
    def _read_loop(self):
        cfg = self.server.cfg
        try:
            while not self.closed.is_set():
                try:
                    header, body = P.recv_frame(self.sock,
                                                idle_timeout=None if self.authed else cfg['auth_timeout_s'],
                                                frame_timeout=cfg['frame_timeout_s'],
                                                should_stop=self.closed.is_set)
                except ProtocolError as e:
                    self.error(None, e.code, str(e))
                    self.close_after_flush()
                    return
                except socket.timeout:
                    log.info('connection %s: no authentication within %.0f s', self.id, cfg['auth_timeout_s'])
                    return
                self._handle(header, body)
        except EOFError:
            log.info('connection %s (%s): closed by peer', self.id, self.label)
        except (ConnectionError, OSError) as e:
            log.info('connection %s (%s): read ended: %s', self.id, self.label, e)
        except Exception:
            log.exception('connection %s: reader failed', self.id)
        finally:
            if not self.closed.is_set():
                # let the sender flush a final error if one is queued, then close
                time.sleep(0.05)
                self.close()

    def _handle(self, header, body):
        typ = header['type']
        if not self.authed and typ not in ('hello', 'auth'):
            self.error(header, 'not_authenticated', 'authenticate first (hello, auth)')
            self.close_after_flush()
            return
        fn = getattr(self.server, 'h_' + typ, None)
        if fn is None:
            self.error(header, 'unknown_type', 'unknown message type %r' % (typ,))
            return
        if self.authed and self.role != 'run' and typ not in READ_TYPES:
            self.error(header, 'forbidden', 'role %r may not %s' % (self.role, typ))
            return
        try:
            self.server._check_personality(typ)
            fn(self, header, body)
        except RequestError as e:
            self.error(header, e.code, str(e), **e.fields)
        except Exception as e:
            log.exception('connection %s: %s failed', self.id, typ)
            self.error(header, 'internal', '%s: %s' % (type(e).__name__, e), traceback=traceback.format_exc())


class Kept:
    """A process of an entry with ``keep_s``: after a run it does not end but waits for the next one, so that a run does not pay for starting
    Python, loading the libraries and attaching to the board. It is only used for the same entry, image and load, and ends after keep_s
    seconds without work, before a load, and when a run times out or is cancelled.

    The process gets QICK_SERVE_KEEP = the number of an open socket. It does the run of its command line as any entry, but then writes a line
    {"returncode": n} there instead of ending, and reads the next line: {"cmd": the full command, "env": {QICK_SERVE_*}, "stdout": path,
    "stderr": path}. It must send its output to those files and leave the board as a finished run would. A program that knows nothing of
    this just ends, as before."""

    def __init__(self, key, cmd, cwd, env, fo, fe):
        self.key, self.until, self.buf = key, 0.0, b''
        self.sock, theirs = socket.socketpair()
        try:
            self.proc = subprocess.Popen(cmd, cwd=cwd, env=dict(env, QICK_SERVE_KEEP=str(theirs.fileno())), stdin=subprocess.DEVNULL, stdout=fo,
                                         stderr=fe, start_new_session=True, pass_fds=[theirs.fileno()])
        except OSError:
            self.sock.close()
            raise
        finally:
            theirs.close()

    def ask(self, cmd, env, out, err):
        """Give it the next run; False when it is gone."""
        try:
            self.sock.sendall(json.dumps({'cmd': cmd, 'env': env, 'stdout': out, 'stderr': err}).encode() + b'\n')
            return True
        except OSError:
            return False

    def wait(self, secs):
        """The return code of the run it does, or None (not yet, or it is gone: then its own return code counts)."""
        if b'\n' not in self.buf:
            if not select.select([self.sock], [], [], secs)[0]:
                return None
            try:
                d = self.sock.recv(65536)
            except OSError:
                d = b''
            if not d:
                time.sleep(0.01)
                return None
            self.buf += d
        if b'\n' not in self.buf:
            return None
        line, self.buf = self.buf.split(b'\n', 1)
        return int(json.loads(line.decode())['returncode'])

    def close(self):
        try:
            self.sock.close()                           # it reads the end and exits
        except OSError:
            pass
        try:
            self.proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
        BoardServer._killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait()


class BoardServer:
    def __init__(self, backend, images, cfg=None, tokens=None, registry=None, child_factory=None):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(cfg or {})
        if tokens is None and not self.cfg['insecure_fake']:
            raise ValueError('no tokens: give a token file (insecure mode is only for the fake backend)')
        if self.cfg['insecure_fake'] and not getattr(backend, 'is_fake', False):
            raise ValueError('insecure_fake is only allowed with the fake backend')
        self.tokens = tokens or []
        self.backend = backend
        self.images = images
        self.t0 = time.monotonic()
        self.wall0 = time.time()
        self.code_hash = server_code_hash()
        self.version = get_version()       # read once: a sign-in must work with no file handle left
        if not hasattr(backend, 'generation'):
            backend.generation = 0
        backend.image_hash = None
        self.current_image = None
        self.load_history = deque(maxlen=50)
        self._nload = 0
        self.rf_lock = threading.Lock()     # rf_set and image loads exclude each other
        self.loading_info = None
        self.prog_cache = OrderedDict()
        self.prog_lock = threading.Lock()
        self.conns = {}
        self.conn_lock = threading.Lock()
        self._ncid = 0
        self.jobs = JobManager(backend, self.clock, max_queue_bytes=self.cfg['max_queue_bytes'],
                               prepare_image=self._prepare_job_image, log=log)
        self.pyro = None
        if self.cfg['pyro_name']:
            ns = self.cfg['ns'] or {}
            taken = [(self.cfg['name'], ns.get('qick_uri')), ((self.cfg['riscq'] or {}).get('name'), ns.get('host'))]
            if any(on and n == self.cfg['pyro_name'] for n, on in taken):
                raise ValueError('pyro_name %r is also a name this server registers through "ns": use another'
                                 % self.cfg['pyro_name'])
            from .pyrofront import PyroFront    # needs Pyro4, only then
            self.pyro = PyroFront(self)
        self.listener = None
        self._spare = None                  # a file handle kept for the last connection (_accept_loop)
        self.lockf = None
        self._accept_thread = None
        self._stopping = threading.Event()
        self.can_restart = False            # set by __main__, which watches restart_requested
        self.restart_requested = threading.Event()
        # personality: QICK (the default, and the only one unless riscq mode is on) or RISC-Q
        self.riscq_cfg = RQ.riscq_config(self.cfg['riscq'], self.cfg['name'])
        reg, self.ns_cfg = RQ.make_registry(self.cfg['ns'])
        self.registry = registry if registry is not None else reg
        self._child_factory = child_factory or RQ.RiscqChild
        self.child = None
        self._pers_lock = threading.Lock()
        self._pers = {'kind': 'qick', 'state': 'running', 'image': None, 'bundle': None, 'since': time.time(),
                      'since_monotonic': 0.0, 'requested_by': 'server start', 'error': None}
        self._ns_log = deque(maxlen=20)
        self._health = None
        pin = self.cfg['dac_avtt_V']
        if pin is not None and (isinstance(pin, bool) or not isinstance(pin, (int, float)) or not 0 < pin < 5):
            raise ValueError('dac_avtt_V must be a voltage (e.g. 2.5) or null')
        if not isinstance(self.cfg['dac_avtt_keep'], bool) or (self.cfg['dac_avtt_keep'] and pin is None):
            raise ValueError('dac_avtt_keep must be true or false, and needs dac_avtt_V')
        if self.cfg['dac_avtt_keep']:
            self.backend.keep_avtt()
        self.allow = load_allow_list(self.cfg['call_allow_file'])
        self.call_counts = {'read': 0, 'change': 0, 'refused': 0, 'failed': 0}
        self.active_run = None     # the run in progress (one at a time; it holds the board exclusively)
        self._nrun = 0
        self.run_history = deque(maxlen=20)
        self.kept = None           # a process of an entry with keep_s, waiting for the next run (class Kept)
        self.kept_lock = threading.RLock()

    def clock(self):
        return time.monotonic() - self.t0

    # --- lifecycle ---

    def start(self):
        lf = self.cfg['lock_file']
        if lf:
            self.lockf = acquire_lock_file(lf, {'pid': os.getpid(), 'port': self.cfg['port'],
                                                'program': 'qick.boardserver', 'started': time.time()})
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.cfg['host'], self.cfg['port']))
        s.listen(16)
        s.settimeout(0.5)
        self.listener = s
        self._keep_spare()
        self._accept_thread = threading.Thread(target=self._accept_loop, name='bs-accept', daemon=True)
        self._accept_thread.start()
        log.info('board server listening on %s:%d (protocol %d, fake=%s)', self.cfg['host'], self.address[1],
                 P.PROTOCOL_VERSION, getattr(self.backend, 'is_fake', False))
        if self.riscq_cfg is not None:
            log.info('riscq mode on: bundles in %s, child %s -m %s on port %d, name %s', self.riscq_cfg['bits'],
                     self.riscq_cfg['python'], self.riscq_cfg['module'], self.riscq_cfg['port'],
                     self.riscq_cfg['name'])
        self._ns_register_qick()

    def start_pyro(self):
        """Start the Pyro front, if configured. Called after the start image was loaded."""
        if self.pyro is not None:
            self.pyro.start()

    @property
    def address(self):
        return self.listener.getsockname()

    def stop(self):
        self._stopping.set()
        if self.pyro is not None:
            self.pyro.stop()
        run = self.active_run
        if run is not None:
            run['cancel'].set()
        self.drop_kept()
        self.jobs.shutdown()
        if self.child is not None:
            self._stop_child()
        self._ns_remove_qick()
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass
        with self.conn_lock:
            conns = list(self.conns.values())
        for c in conns:
            c.close()
        if self._spare is not None:
            self._spare.close()
            self._spare = None
        if self.lockf is not None:
            self.lockf.close()
            self.lockf = None

    def _keep_spare(self):
        try:
            self._spare = open(os.devnull, 'rb')
        except OSError:
            self._spare = None

    def _accept_loop(self):
        while not self._stopping.is_set():
            try:
                sock, peer = self.listener.accept()
            except socket.timeout:
                continue
            except OSError as e:
                if self._stopping.is_set() or e.errno not in (errno.EMFILE, errno.ENFILE):
                    return
                # out of file handles: give up the spare one, so that a client can still get in and ask for a restart
                if self._spare is None:
                    self._stopping.wait(0.2)
                else:
                    log.error('out of file handles (%s): using the spare one for the next connection; restart this server', e)
                    self._spare.close()
                    self._spare = None
                continue
            if self._spare is None:
                self._keep_spare()
            P.prepare_socket(sock)
            with self.conn_lock:
                if len(self.conns) >= self.cfg['max_connections']:
                    try:
                        P.send_frame(sock, {'type': 'error', 'code': 'limit_exceeded', 'limit': 'max_connections',
                                            'message': 'too many connections'}, stall_timeout=2)
                    except Exception:
                        pass
                    sock.close()
                    continue
                self._ncid += 1
                c = Connection(self, sock, peer, 'c%d' % self._ncid)
                self.conns[c.id] = c
            c.start()

    def _connection_closed(self, conn):
        self.jobs.remove_listener(conn.wake.set)
        with self.conn_lock:
            self.conns.pop(conn.id, None)
        with self.jobs.lock:
            for att in conn.attachments.values():
                job = att['job']
                if att['owner'] and job.owner_conn is conn:
                    job.owner_conn = None
                    if job.run.get('stop_on_disconnect') and job.state in ('queued', 'running'):
                        self.jobs.cancel(job.id, reason='disconnect')
                        log.info('job %s cancelled: its owner %s disconnected (run.stop_on_disconnect)',
                                 job.id, conn.label)
            conn.attachments.clear()
        dropped = self.images.abort_owner(conn.id) if self.images is not None else []
        if dropped:
            log.info('connection %s closed: discarded %d unfinished upload(s)', conn.id, len(dropped))

    # --- helpers ---

    def _image_summary(self):
        ci = self.current_image
        if ci is None:
            return None
        return {k: ci.get(k) for k in ('state', 'name', 'hash', 'bit_sha256', 'hwh_sha256', 'detail', 'load_id',
                                       'kind')}

    def _need_image(self):
        if self.backend.soccfg is None:
            raise RequestError('no_image', 'no firmware image is loaded (load_image first)')

    def _loaded_kind(self):
        """Kind of the image loaded now (None: none, or not known to be loaded)."""
        ci = self.current_image or {}
        if ci.get('state') != 'loaded':
            return None
        return ci.get('kind') or IM.DEFAULT_KIND

    def _need_tproc(self, what):
        kind = self._loaded_kind()
        if kind is not None and kind != 'tproc':
            name = (self.current_image or {}).get('name')
            raise RequestError('wrong_image_kind', '%s needs a tProc image, but the loaded image %s is of kind %r'
                               % (what, name, kind), image=name, kind=kind, needed='tproc')

    def _cache_prog(self, h, progdict):
        with self.prog_lock:
            self.prog_cache[h] = progdict
            self.prog_cache.move_to_end(h)
            while len(self.prog_cache) > self.cfg['program_cache_size']:
                self.prog_cache.popitem(last=False)

    def _receive_prog(self, header, body):
        tree = header.get('prog')
        if not isinstance(tree, dict):
            raise RequestError('bad_request', '"prog" must be the dump_prog dictionary', field='prog')
        descs = header.get('arrays', [])
        arrays = P.unpack_arrays(descs, body)
        h = P.tree_hash(tree, [(d['name'], arrays[d['name']]) for d in descs])
        progdict = P.unpack_tree(tree, arrays)
        return h, progdict

    def _make_prog(self, progdict):
        try:
            return self.backend.make_program(progdict)
        except ProgramError as e:
            raise RequestError('program_format', str(e), field=e.field)

    # --- handshake ---

    def h_hello(self, conn, req, body):
        if conn.authed:
            raise RequestError('bad_request', 'already authenticated')
        proto = req.get('protocol')
        if proto not in P.SUPPORTED_PROTOCOLS:
            conn.error(req, 'unsupported_protocol', 'protocol %r not supported' % (proto,),
                       supported=P.SUPPORTED_PROTOCOLS)
            conn.close_after_flush()
            return
        role = req.get('role', 'run')
        if role not in ('run', 'read'):
            raise RequestError('bad_request', 'role must be "run" or "read"', field='role')
        label = req.get('label')
        if not isinstance(label, str) or not label or len(label) > 200:
            raise RequestError('bad_request', 'label (who is connecting: engine, setup, person or agent) is required',
                               field='label')
        conn.label, conn.role = label, role
        conn.client_version = req.get('client_version')
        conn.nonce = P.new_nonce()
        conn.reply(req, 'challenge', nonce=conn.nonce, protocol=P.PROTOCOL_VERSION)

    def h_auth(self, conn, req, body):
        if conn.nonce is None or conn.authed:
            raise RequestError('bad_request', 'send hello first')
        mac = req.get('hmac')
        ok = False
        if self.cfg['insecure_fake']:
            ok = True
        elif isinstance(mac, str):
            for role, token in self.tokens:
                if conn.role == 'run' and role != 'run':
                    continue
                expect = P.auth_mac(token, conn.nonce, conn.role, conn.label)
                if hmac.compare_digest(expect, mac):
                    ok = True
        conn.nonce = None
        if not ok:
            log.warning('connection %s (%s, %s): authentication failed', conn.id, conn.label, conn.peer[0])
            time.sleep(self.cfg['auth_fail_delay_s'])
            conn.error(req, 'auth_failed', 'authentication failed')
            conn.close_after_flush()
            return
        conn.authed = True
        log.info('connection %s: %s authenticated as %s', conn.id, conn.label, conn.role)
        self._last_peer = conn.peer[0] if conn.peer else None
        cfg = self.backend.soccfg
        conn.reply(req, 'welcome',
                   protocol=P.PROTOCOL_VERSION, qick_version=self.version, server_code_hash=self.code_hash,
                   session=conn.id, role=conn.role, insecure=bool(self.cfg['insecure_fake']),
                   fake=bool(getattr(self.backend, 'is_fake', False)),
                   firmware={'image': self._image_summary(),
                             'fw_timestamp': cfg.get('fw_timestamp') if cfg else None,
                             'hwh_sha256': (self.current_image or {}).get('hwh_sha256')},
                   board=cfg.get('board') if cfg else None,
                   python=platform.python_version(),
                   capabilities=self._capabilities(), personality=self._personality(),
                   limits={'max_header': P.MAX_HEADER, 'max_body': P.MAX_BODY,
                           'max_queue_bytes': self.cfg['max_queue_bytes'],
                           'max_retention_s': self.cfg['max_retention_s']},
                   wall_time=time.time(), monotonic=self.clock())

    def _capabilities(self):
        """What the server and the loaded image offer now (changes with every load:
        sent in welcome, config, state and image_loaded)."""
        cfg = self.backend.soccfg
        tp = ((cfg or {}).get('tprocs') or [{}])[0]
        ros = (cfg or {}).get('readouts', [])
        return {'job_kinds': ['qick_prog'], 'modes': ['acc', 'dec'], 'reduce': False,
                'image_store': self.images is not None,
                'allow_job_image_load': bool(self.cfg['allow_job_image_load']),
                'time_sync_period': tp.get('time_sync_period', 0),
                'queue_flags': bool(tp.get('queue_flags', False)),
                'tproc_revision': tp.get('revision'),
                'weights': [i for i, r in enumerate(ros) if r.get('has_weights')],
                'rf': getattr(self.backend, 'rf', None) is not None,
                'rf_safe_on_load': bool(self.cfg['rf_safe_on_load']),
                'rf_limits': bool(self._rf_limits()),
                'idle_after': True,
                'stop_on_disconnect': True,
                'personalities': ['qick'] + (['riscq'] if self.riscq_cfg is not None else []),
                'image_kinds': list(IM.KINDS),
                'image_kind': self._loaded_kind(),
                'bundles': True,
                'run': True,
                'run_live': True,          # run {live: true}: stdout as it is written, in run_stdout frames
                'call': True,
                'avtt_check': True,
                'dac_avtt_V': self.cfg['dac_avtt_V'],
                'dac_avtt_keep': self.cfg['dac_avtt_keep']}

    def _rf_limits(self):
        """The limits table of the loaded image's safe-state file, or None."""
        ci = self.current_image or {}
        if self.images is None or ci.get('state') != 'loaded':
            return None
        doc = self.images.rf_safe(ci['name']) or {}
        try:
            return RF.check_limits_table(doc.get('limits'))
        except RequestError as e:
            log.error('rf_safe.json of %s: limits ignored: %s', ci['name'], e)
            return None

    def h_bye(self, conn, req, body):
        conn.reply(req, 'bye')
        conn.close_after_flush()

    # --- configuration and state ---

    def h_get_config(self, conn, req, body):
        kind = self._loaded_kind()
        if kind is not None and kind != 'tproc':
            # fabric-only image: its description (QICK II: the bundle's *.q2.json), else {}
            conn.reply(req, 'config', soccfg=(self.current_image or {}).get('soccfg') or {},
                       image=self._image_summary(), capabilities=self._capabilities())
            return
        self._need_image()
        conn.reply(req, 'config', soccfg=self.backend.soccfg, image=self._image_summary(),
                   capabilities=self._capabilities())

    def h_get_state(self, conn, req, body):
        fabric = getattr(self.backend, 'overlay', None) is not None
        if self.backend.soccfg is None and not fabric:
            st = {'image_loaded': False}
        elif self.pyro is not None:
            st = self.pyro.get_state()      # reads no register while a Pyro client uses the board
        else:
            st = self.backend.get_state()
        st.update({'image': self._image_summary(), 'loading': self.loading_info,
                   'outputs_idle_at': self.jobs.outputs_idle_at, 'last_idle': self.jobs.last_idle,
                   'monotonic': self.clock(), 'personality': self._personality()})
        st['capabilities'] = self._capabilities()
        conn.reply(req, 'state', state=st)

    def h_status(self, conn, req, body):
        jid = req.get('job')
        if jid is not None:
            job = self.jobs.get(jid)
            conn.reply(req, 'status', job=job.detail())
            return
        with self.conn_lock:
            clients = [{'session': c.id, 'label': c.label, 'role': c.role, 'connected_at': c.connected_at}
                       for c in self.conns.values() if c.authed]
        running, queued = self.jobs.busy()
        with self.jobs.lock:
            recent = [j.summary() for j in list(self.jobs.jobs.values())[-20:]]
        conn.reply(req, 'status', clients=clients,
                   running=running.summary() if running else None,
                   queue=[j.summary() for j in queued],
                   recent=recent,
                   uptime_s=self.clock(),
                   memory={'queued_bytes': self.jobs.total_queued_bytes(), 'bound': self.cfg['max_queue_bytes']},
                   last_error=self.jobs.last_error, outputs_idle_at=self.jobs.outputs_idle_at,
                   image=self._image_summary(), loading=self.loading_info, personality=self._personality(),
                   load_history=list(self.load_history)[-20:], run=self._run_summary(self.active_run),
                   recent_runs=list(self.run_history), busy=self.jobs.exclusive, calls=dict(self.call_counts),
                   open_files=open_files(), board=board_health(),
                   **({} if self.pyro is None else {'pyro': self.pyro.status()}))

    # --- programs and jobs ---

    def h_put_prog(self, conn, req, body):
        self._need_tproc('put_prog')
        self._need_image()
        h, progdict = self._receive_prog(req, body)
        self._make_prog(progdict)
        self._cache_prog(h, progdict)
        conn.reply(req, 'prog_stored', hash=h)

    def _norm_run(self, run):
        if run is None:
            run = {}
        if not isinstance(run, dict):
            raise RequestError('bad_request', '"run" must be an object', field='run')
        out = {}
        rounds = run.get('rounds', 1)
        if not isinstance(rounds, int) or rounds < 1:
            raise RequestError('bad_request', 'run.rounds must be a positive integer', field='run.rounds')
        out['rounds'] = rounds
        mode = run.get('mode', 'acc')
        if mode not in ('acc', 'dec'):
            raise RequestError('bad_request', 'run.mode must be "acc" (accumulated) or "dec" (decimated)',
                               field='run.mode')
        out['mode'] = mode
        ss = run.get('start_src', 'internal')
        if ss not in ('internal', 'external'):
            raise RequestError('bad_request', 'run.start_src must be internal or external', field='run.start_src')
        out['start_src'] = ss
        stride = run.get('stride')
        if stride is not None and (not isinstance(stride, int) or stride < 1):
            raise RequestError('bad_request', 'run.stride must be a positive integer (shots per chunk)',
                               field='run.stride')
        out['stride'] = stride
        tl = run.get('time_limit_s')
        if tl is not None and (not isinstance(tl, (int, float)) or tl <= 0):
            raise RequestError('bad_request', 'run.time_limit_s must be positive', field='run.time_limit_s')
        out['time_limit_s'] = tl
        red = run.get('reduce')
        if red not in (None, 'none'):
            raise RequestError('unsupported', 'run.reduce is reserved; version 1 returns every shot',
                               field='run.reduce')
        out['reduce'] = None
        out['image'] = run.get('image')
        ia = run.get('idle_after', True)
        if not isinstance(ia, bool):
            raise RequestError('bad_request', 'run.idle_after must be true or false', field='run.idle_after')
        out['idle_after'] = ia
        sd = run.get('stop_on_disconnect', False)
        if not isinstance(sd, bool):
            raise RequestError('bad_request', 'run.stop_on_disconnect must be true or false',
                               field='run.stop_on_disconnect')
        out['stop_on_disconnect'] = sd
        if 'fake' in run:
            if not getattr(self.backend, 'is_fake', False):
                raise RequestError('bad_request', 'run.fake is only accepted by the fake backend', field='run.fake')
            if not isinstance(run['fake'], dict):
                raise RequestError('bad_request', 'run.fake must be an object', field='run.fake')
            out['fake'] = run['fake']
        return out

    def _norm_limits(self, limits):
        limits = limits or {}
        out = {}
        mq = limits.get('max_queue_bytes', self.cfg['max_queue_bytes'])
        if not isinstance(mq, int) or mq <= 0:
            raise RequestError('bad_request', 'limits.max_queue_bytes must be a positive integer',
                               field='limits.max_queue_bytes')
        if mq > self.cfg['max_queue_bytes']:
            raise RequestError('limit_exceeded', 'limits.max_queue_bytes above the server bound %d'
                               % self.cfg['max_queue_bytes'], limit='max_queue_bytes')
        out['max_queue_bytes'] = mq
        pol = limits.get('policy', 'stop')
        if pol not in ('stop', 'drop_oldest'):
            raise RequestError('bad_request', 'limits.policy must be stop or drop_oldest', field='limits.policy')
        out['policy'] = pol
        ret = limits.get('retention_s', 3600)
        if not isinstance(ret, (int, float)) or ret <= 0 or ret > self.cfg['max_retention_s']:
            raise RequestError('bad_request', 'limits.retention_s must be in (0, %d]' % self.cfg['max_retention_s'],
                               field='limits.retention_s')
        out['retention_s'] = ret
        return out

    def _resolve_job_image(self, want):
        """None if the job can run on the loaded image; else the image meta to load first."""
        if not want:
            return None
        if self.images is None:
            raise RequestError('unknown_image', 'this server has no image store', image=want)
        meta = self.images.resolve(want)
        loaded = self.backend.image_hash
        if meta['hash'] == loaded:
            return None
        if not self.cfg['allow_job_image_load']:
            loaded_name = (self.current_image or {}).get('name') if loaded else None
            raise RequestError('image_mismatch', 'job wants image %s (%s) but %s (%s) is loaded, and this server does '
                               'not load images for jobs (allow_job_image_load is off)'
                               % (meta['name'], meta['hash'][:12], loaded_name, (loaded or 'none')[:12]),
                               wanted=meta['hash'], wanted_name=meta['name'], loaded=loaded, loaded_name=loaded_name)
        return meta

    def h_submit(self, conn, req, body):
        self.jobs.check_foreign()       # (and again, atomically, in jobs.submit)
        kind = req.get('kind', 'qick_prog')
        if kind != 'qick_prog':
            raise RequestError('unsupported', 'job kind %r not supported (version 1: qick_prog)' % (kind,),
                               field='kind')
        run = self._norm_run(req.get('run'))
        limits = self._norm_limits(req.get('limits'))
        to_load = self._resolve_job_image(run['image'])
        if to_load is None:
            self._need_tproc('submit (a tProc program job)')
            self._need_image()
        elif to_load.get('kind', IM.DEFAULT_KIND) != 'tproc':
            raise RequestError('wrong_image_kind', 'job names image %s of kind %r; tProc jobs need a tproc image'
                               % (to_load['name'], to_load.get('kind')), image=to_load['name'],
                               kind=to_load.get('kind'), needed='tproc')
        if req.get('prog_ref') is not None:
            with self.prog_lock:
                progdict = self.prog_cache.get(req['prog_ref'])
            if progdict is None:
                raise RequestError('unknown_program', 'program %s is not in the cache; send it inline'
                                   % (req['prog_ref'],), prog_ref=req['prog_ref'])
            h = req['prog_ref']
        else:
            h, progdict = self._receive_prog(req, body)
        prog, layout = None, None
        if to_load is None:
            prog = self._make_prog(progdict)
            try:
                layout = self.backend.layout(prog, run)
            except LimitError as e:
                raise RequestError('limit_exceeded', str(e), limit=e.limit)
            self._cache_prog(h, progdict)
        job, position = self.jobs.submit(kind, conn.label, req.get('ref'), h, progdict, prog,
                                         self.backend.generation, run, limits, layout)
        log.info('job %s submitted by %s (ref %r, prog %s, %d round(s), mode %s)', job.id, conn.label,
                 job.ref, h[:12], run['rounds'], run['mode'])
        conn.reply(req, 'accepted', job=job.id, ref=job.ref, position=position, run=run, limits=limits,
                   layout=layout, prog_hash=h, image_load_first=to_load['hash'] if to_load else None)
        with self.jobs.lock:
            cursor = {'seq': 0, 'eseq': 0, 'done_sent': False}
            job.owner_conn = conn
            if job.run.get('stop_on_disconnect'):
                P.detect_dead_peer(conn.sock)
            job.owner_cursor = cursor
            conn.attachments[job.id] = {'job': job, 'cursor': cursor, 'owner': True, 'newest_only': False}
        conn.wake.set()

    def h_subscribe(self, conn, req, body):
        job = self.jobs.get(req.get('job'))
        conn.reply(req, 'subscribed', job=job.id, state=job.state, next_seq=job.next_seq)
        with self.jobs.lock:
            start = job.next_seq if req.get('from_now', True) else 0
            conn.attachments[job.id] = {'job': job, 'cursor': {'seq': start, 'eseq': 0, 'done_sent': False},
                                        'owner': False, 'newest_only': bool(req.get('newest_only', True))}
        conn.wake.set()

    def h_unsubscribe(self, conn, req, body):
        jid = req.get('job')
        att = conn.attachments.get(jid)
        if att is not None and not att['owner']:
            conn.attachments.pop(jid, None)
        conn.reply(req, 'unsubscribed', job=jid)

    def h_fetch(self, conn, req, body):
        job = self.jobs.get(req.get('job'))
        from_seq = req.get('from_seq', 0)
        from_event = req.get('from_event', 0)
        if not isinstance(from_seq, int) or from_seq < 0 or not isinstance(from_event, int) or from_event < 0:
            raise RequestError('bad_request', 'from_seq and from_event must be non-negative integers',
                               field='from_seq')
        with self.jobs.lock:
            first = next(iter(job.chunks)) if job.chunks else job.next_seq
            if from_seq < first and from_seq < job.next_seq:
                missing_ok = all(job.dropped and any(a <= s < b for a, b in job.dropped)
                                 for s in range(from_seq, first))
                if not missing_ok:
                    raise RequestError('seq_freed', 'chunks from seq %d were freed (acked or expired); first '
                                       'retained is %d' % (from_seq, first), first_retained=first)
            old = job.owner_conn
            if old is not None and old is not conn:
                old.attachments.pop(job.id, None)
            job.owner_conn = conn
            if job.run.get('stop_on_disconnect'):
                P.detect_dead_peer(conn.sock)
            conn.reply(req, 'fetching', job=job.id, state=job.state, next_seq=job.next_seq, first_retained=first,
                       events=len(job.events))
            cursor = {'seq': from_seq, 'eseq': from_event, 'done_sent': False}
            job.owner_cursor = cursor
            conn.attachments[job.id] = {'job': job, 'cursor': cursor, 'owner': True, 'newest_only': False}
        conn.wake.set()

    def h_ack(self, conn, req, body):
        job = self.jobs.get(req.get('job'))
        if job.owner_conn is not conn:
            raise RequestError('not_owner', 'only the owning connection may ack job %s' % job.id)
        seq = req.get('seq')
        if not isinstance(seq, int):
            raise RequestError('bad_request', 'seq must be an integer', field='seq')
        self.jobs.ack(job, seq)
        # no reply: acks are frequent

    def h_cancel(self, conn, req, body):
        jid = req.get('job')
        r = self.active_run
        if r is not None and jid == r['run']:
            r['cancel'].set()
            log.info('run %s cancelled by %s', jid, conn.label)
            conn.reply(req, 'cancelling', job=jid, was='running')
            return
        was = self.jobs.cancel(jid)
        log.info('job %s cancelled by %s (was %s)', jid, conn.label, was)
        conn.reply(req, 'cancelling', job=jid, was=was)

    def h_restart(self, conn, req, body):
        """Start the server program again (python -m qick.boardserver does it once this reply is out). Refused like a load
        while anything runs; the server takes no more work until it is back."""
        if not self.can_restart:
            raise RequestError('unsupported', 'this server was not started by python -m qick.boardserver: it cannot restart itself')
        if not self.rf_lock.acquire(blocking=False):
            raise RequestError('board_loading', 'an RF change or image load is in progress')
        try:
            info = {'what': 'restart', 'by': conn.label, 'text': 'the board server is restarting (asked for by %s)' % conn.label}
            cancelled = self.jobs.begin_exclusive(bool(req.get('force')), info=info)    # stays: no new work before the restart
        finally:
            self.rf_lock.release()
        log.warning('restart asked for by %s (%s)', conn.label, req.get('reason') or 'no reason given')
        conn.reply(req, 'restarting', cancelled_jobs=cancelled, open_files=open_files(), image=self._image_summary())
        self.drop_kept()
        self.restart_requested.set()

    # --- RF cards ---

    def _need_rf(self):
        if getattr(self.backend, 'rf', None) is None:
            img = self._image_summary()
            raise RequestError('no_rf_board', 'the loaded image (%s) has no QICK box RF cards'
                               % ((img or {}).get('name') or 'none'))

    def h_rf_get(self, conn, req, body):
        self._need_image()
        self._need_rf()
        self.jobs.check_foreign()
        conn.reply(req, 'rf', rf=self.backend.rf_get(), image=self._image_summary())

    def h_rf_set(self, conn, req, body):
        self._need_image()
        self._need_rf()
        items = RF.check_items(req.get('settings'))
        settle = RF.check_settle(req.get('settle_s', self.cfg['rf_settle_s']))
        limits = self._rf_limits()
        try:
            RF.check_limits(items, limits, self.backend.rf)
        except RequestError as e:
            log.warning('rf_set by %s refused: %s', conn.label, e)
            raise
        if not self.rf_lock.acquire(blocking=False):
            raise RequestError('board_loading', 'an image load or another RF change is in progress')
        try:
            self._rf_check_jobs(conn)
            log.info('rf_set by %s: %s', conn.label, json.dumps(items, sort_keys=True))
            rec = self.backend.rf_set(items, settle)
        finally:
            self.rf_lock.release()
        log.info('rf_set by %s: order %s; ok %s; problems %s; actions %s', conn.label,
                 [e['what'] for e in rec['order']], rec.get('ok'), rec.get('problems'), rec.get('actions'))
        rec['by'] = conn.label
        if not rec.get('ok'):
            if 'flags_idle' in rec:
                raise RequestError('adc_flags', 'rf_set by %s: %s' % (conn.label, '; '.join(rec.get('problems') or [])),
                                   record=rec, flags=rec['flags_after_change'], flagged=rec['flagged'],
                                   flags_latched_before=rec['flags_latched_before'])
            raise RequestError('rf_failed', 'rf_set by %s: %s' % (conn.label, '; '.join(rec.get('problems') or
                                                                                      ['failed'])), record=rec)
        conn.reply(req, 'rf_applied', **rec)

    def _rf_check_jobs(self, conn):
        with self.jobs.lock:
            self.jobs.check_exclusive()
            self.jobs.check_foreign()
            j = self.jobs.running
            if j is not None and j.owner_label != conn.label:
                raise RequestError('job_running', 'job %s (%s, ref %r) of another client is running'
                                   % (j.id, j.owner_label, j.ref), job=j.id, submitter=j.owner_label, ref=j.ref)

    def h_rf_clear_flags(self, conn, req, body):
        self._need_image()
        self._need_rf()
        settle = RF.check_settle(req.get('settle_s', 0.0))
        if not self.rf_lock.acquire(blocking=False):
            raise RequestError('board_loading', 'an image load or an RF change is in progress')
        try:
            self._rf_check_jobs(conn)
            rec = self.backend.rf_clear_flags(settle)
        finally:
            self.rf_lock.release()
        log.info('rf_clear_flags by %s: before %s, after %s', conn.label,
                 [f['block'] for f in rec['flags_before'] if f.get('over_range') or f.get('over_voltage')],
                 [f['block'] for f in rec['flags_after'] if f.get('over_range') or f.get('over_voltage')])
        conn.reply(req, 'rf_flags_cleared', by=conn.label, **rec)

    def h_put_rf_safe(self, conn, req, body):
        """Store (or with settings null, remove) the RF safe state of a store image."""
        self._need_store()
        meta = self.images.resolve(req.get('image'))
        if req.get('settings') is None and req.get('limits') is None:
            self.images.set_rf_safe(meta['name'], None)
            log.info('rf safe state of %s removed by %s', meta['name'], conn.label)
            conn.reply(req, 'rf_safe_stored', image=meta['name'], settings=None, limits=None)
            return
        items = RF.check_items(req.get('settings') or [], allow_empty=True)
        limits = RF.check_limits_table(req.get('limits'))
        if limits:
            # the safe state itself must respect the limits (no board needed for that check
            # except the readout -> ADC block map, which uses the image's cached soccfg)
            cfg = self.images.cached_soccfg(meta['name'])
            if cfg is not None:
                RF.check_limits(items, limits, RF.RfFrontEnd(RF.MapOnly(cfg), cfg))
        doc = {'settings': items, 'limits': limits, 'stored_by': conn.label, 'wall_time': time.time()}
        if req.get('settle_s') is not None:
            doc['settle_s'] = RF.check_settle(req.get('settle_s'))
        self.images.set_rf_safe(meta['name'], doc)
        log.info('rf safe state of %s stored by %s: %s; limits %s', meta['name'], conn.label,
                 json.dumps(items, sort_keys=True), json.dumps(limits, sort_keys=True))
        conn.reply(req, 'rf_safe_stored', image=meta['name'], settings=items, limits=limits,
                   settle_s=doc.get('settle_s'))

    # --- images ---

    def _need_store(self):
        if self.images is None:
            raise RequestError('unsupported', 'this server has no image store (--image-dir)')

    def h_list_images(self, conn, req, body):
        self._need_store()
        conn.reply(req, 'images', images=self.images.list(),
                   current=self.backend.image_hash, current_image=self._image_summary())

    def h_current_image(self, conn, req, body):
        rec = self.current_image
        if rec is None:
            rec = {'state': 'none', 'detail': 'no image loaded since server start'}
        conn.reply(req, 'current_image', image=rec)

    def h_put_image(self, conn, req, body):
        self._need_store()
        phase = req.get('phase')
        if phase == 'begin':
            up = self.images.begin_upload(req.get('name'), req.get('bit_sha256'), req.get('hwh_sha256'),
                                          req.get('bit_size'), req.get('hwh_size'), added_by=conn.label,
                                          owner=conn.id, replace=bool(req.get('replace')), note=req.get('note'),
                                          kind=req.get('kind'), entries=req.get('entries'),
                                          bundle_sha256=req.get('bundle_sha256'), bundle_size=req.get('bundle_size'))
            conn.reply(req, 'upload', upload=up, max_chunk=P.MAX_BODY)
        elif phase == 'data':
            n = self.images.write_upload(req.get('upload'), conn.id, req.get('file'), req.get('offset'), body)
            conn.reply(req, 'upload', upload=req.get('upload'), file=req.get('file'), written=n)
        elif phase == 'commit':
            meta = self.images.commit_upload(req.get('upload'), conn.id)
            log.info('image %s (%s, kind %s%s) stored by %s', meta['name'], meta['hash'][:12], meta['kind'],
                     ', with bundle' if meta.get('bundle_sha256') else '', conn.label)
            conn.reply(req, 'image_stored', image=meta)
        elif phase == 'abort':
            self.images.abort_upload(req.get('upload'), conn.id)
            conn.reply(req, 'upload', upload=req.get('upload'), aborted=True)
        else:
            raise RequestError('bad_request', 'phase must be begin, data, commit or abort', field='phase')

    def h_load_image(self, conn, req, body):
        kind = req.get('kind', 'qick')
        if kind not in ('qick', 'riscq'):
            raise RequestError('bad_request', 'kind must be "qick" or "riscq"', field='kind')
        if kind == 'riscq':
            if self.riscq_cfg is None:
                raise RequestError('unsupported', 'riscq mode is off on this server (start it with --riscq-bits)',
                                   field='kind')
            bundle = req.get('bundle')
            try:
                RQ.check_bundle(self.riscq_cfg['bits'], bundle)
            except ValueError as e:
                raise RequestError('bad_bundle', str(e), field='bundle', bundles=RQ.list_bundles(self.riscq_cfg['bits']))
            meta = None
        else:
            self._need_store()
            meta = self.images.resolve(req.get('image'))
        force = bool(req.get('force'))
        skip_rf = req.get('skip_rf_safe', False)
        if not isinstance(skip_rf, bool):
            raise RequestError('bad_request', 'skip_rf_safe must be true or false', field='skip_rf_safe')
        allow_avtt = req.get('allow_avtt', False)
        if not isinstance(allow_avtt, bool):
            raise RequestError('bad_request', 'allow_avtt must be true or false', field='allow_avtt')
        if not self.rf_lock.acquire(blocking=False):
            raise RequestError('board_loading', 'an RF change or image load is in progress')
        try:
            cancelled = self.jobs.begin_exclusive(force)
            try:
                for c in cancelled:
                    log.info('load_image by %s: cancelled queued job %s (%s, ref %r)', conn.label, c['job'],
                             c['submitter'], c['ref'])
                if skip_rf:
                    log.warning('load_image by %s: skip_rf_safe given: readout amplifiers are NOT switched off '
                                'before the load', conn.label)
                if kind == 'riscq':
                    rec = self._switch_to_riscq(bundle, conn.label, skip_rf_safe=skip_rf)
                elif self._pers['kind'] == 'riscq':
                    rec = self._switch_to_qick(meta, conn.label, skip_rf_safe=skip_rf, allow_avtt=allow_avtt)
                else:
                    rec = self._do_load(meta, conn.label, 'load_image', skip_rf_safe=skip_rf, allow_avtt=allow_avtt)
            finally:
                self.jobs.end_exclusive()
        finally:
            self.rf_lock.release()
        rec = dict(rec)
        rec['cancelled_jobs'] = cancelled
        rec['capabilities'] = self._capabilities()
        rec['personality'] = self._personality()
        conn.reply(req, 'image_loaded', **rec)

    def _rf_policy(self, meta, skip_rf_safe=False):
        safe = self.images.rf_safe(meta['name']) if self.images is not None else None
        items, settle, problem = None, self.cfg['rf_settle_s'], None
        if safe is not None:
            try:
                items = RF.check_items(safe.get('settings') or [], allow_empty=True)
                if safe.get('settle_s') is not None:
                    settle = RF.check_settle(safe.get('settle_s'))
            except RequestError as e:
                items, problem = None, 'rf_safe.json of %s ignored (built-in safe state used): %s' % (meta['name'], e)
                log.error(problem)
        return {'enabled': bool(self.cfg['rf_safe_on_load']), 'skip_before': bool(skip_rf_safe),
                'safe_items': items, 'settle_s': settle}, problem

    def _read_avtt(self):
        fn = getattr(self.backend, 'read_avtt', None)
        if fn is None:
            return None
        try:
            v = fn()
            return None if v is None else round(float(v), 3)
        except Exception as e:
            log.warning('DAC_AVTT could not be read: %s: %s', type(e).__name__, e)
            return None

    def _check_avtt(self, meta, label, reason, allow_avtt):
        """The DAC_AVTT check before a load. Returns {'avtt_before', 'avtt_needed'}, or raises
        avtt_pinned / avtt_change (recorded in load_history; nothing is touched)."""
        kind = meta.get('kind', IM.DEFAULT_KIND)
        fabric = kind != 'tproc'
        bit, hwh = self.images.paths(meta)
        try:
            needed = IM.avtt_needed(hwh)
        except OSError as e:
            log.error('DAC_AVTT need of %s unknown: %s', meta['name'], e)
            needed = None
        now = self._read_avtt()
        pin = self.cfg['dac_avtt_V']
        code = msg = None
        keep = self.cfg['dac_avtt_keep'] and not fabric and needed is not None and needed > pin + 0.1
        if keep and (now is None or abs(now - pin) > 0.1):
            code = 'avtt_pinned'
            msg = ('image %s asks for DAC_AVTT %.1f V and dac_avtt_keep would load it at %.2f V, but the rail %s; not loaded'
                   % (meta['name'], needed, pin, 'cannot be read' if now is None else 'is %.3f V' % now))
        elif keep:
            log.warning('image %s asks for DAC_AVTT %.1f V; dac_avtt_keep: the rail stays at %.3f V', meta['name'], needed, now)
        elif needed is not None and pin is not None and abs(needed - pin) > 0.1:
            code = 'avtt_pinned'
            msg = ('image %s needs DAC_AVTT %.1f V, but this server pins the rail at %.2f V (dac_avtt_V); not loaded'
                   % (meta['name'], needed, pin))
        elif needed is not None and now is not None and abs(now - needed) > 0.1:
            if fabric:
                code = 'avtt_change'
                msg = ('image %s (kind %s) needs DAC_AVTT %.1f V, the rail is %.3f V, and a fabric-only load does not '
                       'change the rail (load a tproc image that needs %.1f V first); not loaded'
                       % (meta['name'], kind, needed, now, needed))
            elif not allow_avtt:
                code = 'avtt_change'
                msg = ('image %s needs DAC_AVTT %.1f V, the rail is %.3f V: loading it would change the rail '
                       '(pass allow_avtt to load it anyway); not loaded' % (meta['name'], needed, now))
        if code is None:
            return {'avtt_before': now, 'avtt_needed': needed}
        self._nload += 1
        load_id = 'L%d-%s' % (self._nload, secrets.token_hex(4))
        self.load_history.append({'state': 'refused', 'name': meta['name'], 'hash': meta['hash'], 'kind': kind,
                                  'requested_by': label, 'reason': reason, 't': self.clock(),
                                  'wall_time': time.time(), 'load_id': load_id, 'allow_avtt': bool(allow_avtt),
                                  'avtt_before': now, 'avtt_needed': needed, 'avtt_after': None,
                                  'dac_avtt_V': pin, 'error': {'code': code, 'message': msg}})
        log.warning('load %s refused (%s) for %s: %s', load_id, code, label, msg)
        raise RequestError(code, msg, image=meta['hash'], image_name=meta['name'], kind=kind, load_id=load_id,
                           avtt_now=now, avtt_needed=needed, dac_avtt_V=pin, fabric_only=fabric)

    def _do_load(self, meta, label, reason, skip_rf_safe=False, allow_avtt=False, avtt=None):
        """Load an image; the caller holds the board exclusively (no job running).
        avtt: the result of a _check_avtt the caller already made."""
        if avtt is None:
            avtt = self._check_avtt(meta, label, reason, allow_avtt)
        kind = meta.get('kind', IM.DEFAULT_KIND)
        bit, hwh = self.images.paths(meta)
        t_req = self.clock()
        self._nload += 1
        load_id = 'L%d-%s' % (self._nload, secrets.token_hex(4))
        prev = self.current_image
        previous = None if prev is None else {k: prev.get(k) for k in ('state', 'name', 'hash', 'bit_sha256',
                                                                      'hwh_sha256', 'load_id', 'assumed')}
        self.loading_info = {'image': meta['name'], 'hash': meta['hash'], 'requested_by': label, 'since': t_req,
                             'load_id': load_id}
        self.drop_kept()                    # it is attached to the image that goes now
        log.info('load %s: loading image %s (%s, kind %s) for %s (%s); DAC_AVTT %s V, image needs %s V', load_id,
                 meta['name'], meta['hash'][:12], kind, label, reason, avtt['avtt_before'], avtt['avtt_needed'])
        policy, safe_problem = self._rf_policy(meta, skip_rf_safe)
        try:
            try:
                if kind == 'tproc':
                    res = self.backend.load_image(bit, hwh, rf_policy=policy)
                else:
                    try:
                        desc = self.images.description(meta)
                    except Exception as e:
                        desc = None
                        log.error('load %s: description of %s unreadable (soccfg will be {}): %s', load_id,
                                  meta['name'], e)
                    res = self.backend.load_fabric(bit, hwh, rf_policy=policy, description=desc)
            except RF.RfSafeFailed as e:
                # nothing was loaded: the previous image is still there
                log.error('load %s refused: %s', load_id, e)
                raise RequestError('rf_safe_failed', 'load %s of %s refused, nothing loaded: %s (pass skip_rf_safe to '
                                   'load anyway)' % (load_id, meta['name'], e), record=e.record, load_id=load_id,
                                   image=meta['hash'])
            except boardmem.NoContiguousMemory as e:
                # nothing was touched: the previous image still runs
                log.error('load %s refused: %s', load_id, e)
                self.load_history.append({'state': 'refused', 'name': meta['name'], 'hash': meta['hash'], 'kind': kind,
                                          'requested_by': label, 'reason': reason, 't': t_req, 'wall_time': time.time(),
                                          'load_id': load_id, 'memory': e.record, 'previous': previous,
                                          'error': {'code': 'low_memory', 'message': str(e)}})
                raise RequestError('low_memory', 'load %s of %s refused, the previous image still runs: %s'
                                   % (load_id, meta['name'], e), memory=e.record, load_id=load_id, image=meta['hash'],
                                   previous=previous)
            except Exception as e:
                tb = traceback.format_exc()
                self.backend.image_hash = None
                self.backend.generation += 1
                with self.prog_lock:
                    self.prog_cache.clear()
                self.current_image = {'state': 'failed', 'name': meta['name'], 'hash': meta['hash'], 'kind': kind,
                                      'requested_by': label, 't': t_req, 'error': '%s: %s' % (type(e).__name__, e),
                                      'load_id': load_id, 'previous': previous,
                                      'avtt_before': avtt['avtt_before'], 'avtt_needed': avtt['avtt_needed'],
                                      'avtt_after': self._read_avtt()}
                self.load_history.append(self.current_image)
                self._set_pers('qick', 'failed', image=meta['name'], by=label,
                               error='loading %s failed: %s: %s' % (meta['name'], type(e).__name__, e))
                if self.pyro is not None:
                    self.pyro.image_changed()
                log.error('load %s: loading image %s failed: %s', load_id, meta['name'], e)
                raise RequestError('image_load_failed', 'loading %s failed: %s: %s' % (meta['name'], type(e).__name__, e),
                                   traceback=tb, image=meta['hash'], load_id=load_id, previous=previous)
        finally:
            self.loading_info = None
        self.backend.generation += 1
        self.backend.image_hash = meta['hash']
        with self.prog_lock:
            self.prog_cache.clear()
        if kind == 'tproc':
            self.images.save_soccfg(meta['name'], res['soccfg'])
        reset = res['reset']
        if reset.get('rf') is not None and safe_problem:
            reset['rf']['safe_file_problem'] = safe_problem
        avtt_after = self._read_avtt()
        rec = {'state': 'loaded', 'name': meta['name'], 'hash': meta['hash'], 'bit_sha256': meta['bit_sha256'],
               'hwh_sha256': meta['hwh_sha256'], 'kind': kind, 'bundle_sha256': meta.get('bundle_sha256'),
               'entries': meta.get('entries') or {},
               'soccfg': res['soccfg'], 'duration_s': res['duration_s'],
               'memory': dict(res.get('memory') or {}, after=boardmem.read()),
               'requested_by': label, 'reason': reason, 't': t_req, 'wall_time': time.time(), 'reset': reset,
               'load_id': load_id, 'previous': previous, 'allow_avtt': bool(allow_avtt),
               'avtt_before': avtt['avtt_before'], 'avtt_needed': avtt['avtt_needed'], 'avtt_after': avtt_after}
        self.current_image = rec
        self.load_history.append({k: v for k, v in rec.items() if k != 'soccfg'})
        self._set_pers('qick', 'running', image=meta['name'], by=label)
        if self.pyro is not None:
            self.pyro.image_changed()
        rfr = reset.get('rf')
        log.info('load %s: image %s loaded in %.2f s for %s (previous %s; clocks reprogrammed: %s; RF: %s; '
                 'DAC_AVTT after %s V)',
                 load_id, meta['name'], res['duration_s'], label, (previous or {}).get('name'),
                 reset.get('clocks_reprogrammed'),
                 'none' if rfr is None else 'procedure %s, safe state ok %s'
                 % (rfr.get('procedure'), (rfr.get('after') or {}).get('ok')), avtt_after)
        if rfr is not None and rfr.get('after') is not None and not rfr['after'].get('ok'):
            log.error('load %s: RF safe state not confirmed: %s', load_id,
                      rfr['after'].get('problems') or rfr['after'].get('error'))
        if avtt['avtt_needed'] is not None and avtt_after is not None and abs(avtt_after - avtt['avtt_needed']) > 0.1 and not (
                self.cfg['dac_avtt_keep'] and kind == 'tproc' and abs(avtt_after - self.cfg['dac_avtt_V']) <= 0.1):
            log.error('load %s: DAC_AVTT is %.3f V after the load, the image needs %.1f V', load_id, avtt_after,
                      avtt['avtt_needed'])
        return rec

    def _prepare_job_image(self, job):
        """Runner hook: make sure the image a job names is loaded (or refuse)."""
        want = job.run.get('image')
        if not want:
            if self.backend.soccfg is None:
                raise RequestError('no_image', 'no firmware image is loaded')
            return None
        meta = self._resolve_job_image(want)
        if meta is None:
            return None
        rec = self._do_load(meta, job.owner_label, 'job %s' % job.id)
        # queued jobs that do not name an image were built for the previous one
        rec = dict(rec)
        rec['cancelled_jobs'] = self.jobs.cancel_unpinned(self.backend.generation)
        for c in rec['cancelled_jobs']:
            log.info('load %s for job %s: cancelled queued job %s (%s, ref %r): it names no image',
                     rec['load_id'], job.id, c['job'], c['submitter'], c['ref'])
        return rec

    # --- run: an image's named commands (entries) ---

    def _run_root(self):
        d = self.cfg['run_dir'] or os.path.join(tempfile.gettempdir(), 'qick-boardserver-runs')
        os.makedirs(d, exist_ok=True)
        return d

    def _prune_runs(self, root):
        try:
            dirs = [os.path.join(root, d) for d in os.listdir(root) if re.match(r'^r\d+-[0-9a-f]+$', d)]
            dirs = [d for d in dirs if os.path.isdir(d)]
            dirs.sort(key=os.path.getmtime)
            keep = max(1, int(self.cfg['run_keep']))
            active = (self.active_run or {}).get('dir')
            for d in dirs[:-keep]:
                if d != active:
                    shutil.rmtree(d, ignore_errors=True)
        except OSError as e:
            log.warning('pruning run directories in %s: %s', root, e)

    @staticmethod
    def _run_summary(r):
        if r is None:
            return None
        return {k: r.get(k) for k in ('run', 'entry', 'image', 'hash', 'by', 'started', 'timeout_s', 'pid', 'args')}

    def h_run(self, conn, req, body):
        self._need_store()
        entry = req.get('entry')
        if not isinstance(entry, str) or not entry:
            raise RequestError('bad_request', 'entry (the name of one of the image\'s entries) is required',
                               field='entry')
        args = req.get('args', [])
        if (not isinstance(args, list) or len(args) > 1000 or
                any(isinstance(a, bool) or not isinstance(a, (str, int, float)) for a in args)):
            raise RequestError('bad_request', 'args must be a list of strings and numbers', field='args')
        loaded = self.backend.image_hash
        loaded_name = (self.current_image or {}).get('name') if loaded else None
        want = req.get('image')
        if want is not None:
            meta = self.images.resolve(want)
            if meta['hash'] != loaded:
                raise RequestError('image_mismatch', 'run wants image %s (%s) but %s (%s) is loaded; load it first'
                                   % (meta['name'], meta['hash'][:12], loaded_name, (loaded or 'none')[:12]),
                                   wanted=meta['hash'], wanted_name=meta['name'], loaded=loaded,
                                   loaded_name=loaded_name)
        else:
            if not loaded:
                raise RequestError('no_image', 'no store image is loaded (load_image first)')
            meta = self.images.resolve(loaded)
        entries = meta.get('entries') or {}
        if entry not in entries:
            raise RequestError('unknown_entry', 'image %s has no entry %r (it has: %s)'
                               % (meta['name'], entry, ', '.join(sorted(entries)) or 'none'),
                               entry=entry, entries=sorted(entries), image=meta['name'])
        ent = entries[entry]
        timeout = ent['timeout_s']
        t = req.get('timeout_s')
        if t is not None:
            if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 < t <= timeout:
                raise RequestError('bad_request', 'timeout_s must be a number in (0, %s] (the entry\'s timeout)'
                                   % timeout, field='timeout_s')
            timeout = t
        cwd = self.images.bundle_dir(meta) or self.images.image_dir(meta)
        root = self._run_root()
        info = {'what': 'run', 'entry': entry, 'image': meta['name'], 'by': conn.label, 'since': self.clock()}
        if not self.rf_lock.acquire(blocking=False):
            raise RequestError('board_loading', 'an image load or an RF change is in progress')
        try:
            self._nrun += 1
            rid = 'r%d' % self._nrun
            info['run'] = rid
            info['text'] = 'run %s (entry %s of image %s) by %s' % (rid, entry, meta['name'], conn.label)
            self.jobs.begin_exclusive(False, info=info, ignore_label=conn.label)
        finally:
            self.rf_lock.release()
        try:
            if self.backend.image_hash != meta['hash']:
                raise RequestError('image_mismatch', 'the image changed before the run could start',
                                   wanted=meta['hash'], wanted_name=meta['name'], loaded=self.backend.image_hash,
                                   loaded_name=(self.current_image or {}).get('name'))
            rdir = os.path.join(root, '%s-%s' % (rid, secrets.token_hex(4)))
            out = os.path.join(rdir, 'out')
            os.makedirs(out)
            subst = (('{image}', cwd), ('{out}', out), ('{python}', sys.executable))
            cmd = []
            for tok in ent['cmd']:
                for k, v in subst:
                    tok = tok.replace(k, v)
                cmd.append(tok)
            cmd += [a if isinstance(a, str) else repr(a) for a in args]
            r = {'run': rid, 'entry': entry, 'image': meta['name'], 'hash': meta['hash'], 'by': conn.label,
                 'started': self.clock(), 'timeout_s': timeout, 'cmd': cmd, 'cwd': cwd, 'out': out, 'dir': rdir,
                 'cancel': threading.Event(), 'pid': None, 'outputs': list(ent['outputs']), 'req_id': req.get('id'),
                 'args': list(args), 'loaded_env': self._loaded_env(meta), 'keep_s': ent.get('keep_s'), 'live': bool(req.get('live')), 'live_at': 0,
                 'load': (self.current_image or {}).get('load_id')}
            self.active_run = r
        except Exception:
            self.jobs.end_exclusive()
            raise
        log.info('run %s: entry %s of image %s for %s: %s (timeout %s s, cwd %s)', rid, entry, meta['name'],
                 conn.label, cmd, timeout, cwd)
        conn.reply(req, 'run_started', run=rid, entry=entry, image=meta['name'], hash=meta['hash'], cmd=cmd,
                   cwd=cwd, out_dir=out, timeout_s=timeout, t=r['started'])
        threading.Thread(target=self._run_worker, args=(conn, r), name='bs-run-%s' % rid, daemon=True).start()

    def _loaded_env(self, meta):
        """What a run's process is told about the bitstream on the FPGA (QICK_SERVE_LOADED_*), or {} when
        this server cannot vouch for it. Only when this server itself loaded image meta (state 'loaded',
        same hash; not an image assumed at --attach): its store paths, the sha256 of its .bit and .hwh, and
        the load id. PYNQ 2.7 keeps the record of a download in the downloading process only (each process
        has its own PL server), so a test cannot see the load and would download again, restarting every
        converter tile; with these it can attach after comparing the sha256 with its own build."""
        ci = self.current_image or {}
        if ci.get('state') != 'loaded' or ci.get('hash') != meta['hash'] or self.backend.image_hash != meta['hash']:
            return {}
        if not ci.get('bit_sha256') or not ci.get('hwh_sha256') or not ci.get('load_id'):
            return {}
        bit, hwh = self.images.paths(meta)
        return {'QICK_SERVE_LOADED_BIT': bit, 'QICK_SERVE_LOADED_HWH': hwh,
                'QICK_SERVE_LOADED_BIT_SHA256': ci['bit_sha256'], 'QICK_SERVE_LOADED_HWH_SHA256': ci['hwh_sha256'],
                'QICK_SERVE_LOAD_ID': ci['load_id']}

    @staticmethod
    def _killpg(pgid, sig):
        try:
            os.killpg(pgid, sig)
        except OSError:
            pass

    def _stop_group(self, proc):
        """SIGTERM to the run's process group, SIGKILL 5 s later if it has not ended."""
        self._killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            self._killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        return proc.returncode

    @staticmethod
    def _tail(path):
        try:
            size = os.path.getsize(path)
            with open(path, 'rb') as f:
                if size > RUN_TAIL_BYTES:
                    f.seek(size - RUN_TAIL_BYTES)
                return f.read().decode('utf-8', errors='replace'), size
        except OSError:
            return '', 0

    @staticmethod
    def _wait_outq(conn, depth=8):
        """Flow control for run output: wait while the connection has many frames unsent."""
        while not conn.closed.is_set():
            with conn.outlock:
                n = len(conn.outq)
            if n < depth:
                return True
            time.sleep(0.01)
        return False

    def drop_kept(self, only=None):
        """End the waiting process, if there is one (only: if it is this one and has waited its time)."""
        with self.kept_lock:
            k = self.kept
            if k is None or (only is not None and (k is not only or time.monotonic() < k.until - 0.05)):
                return
            self.kept = None
        k.close()
        log.info('the waiting process of entry %s of image %s ended', *k.key[:2])

    def _take_kept(self, key):
        """The waiting process for this entry, image and load, taken out of its place; one for something else ends."""
        with self.kept_lock:
            k = self.kept
            if k is not None and k.key == key and k.proc.poll() is None:
                self.kept = None
                return k
        self.drop_kept()
        return None

    def _keep(self, k, secs):
        with self.kept_lock:
            if self._stopping.is_set():
                k.close()
                return
            k.until = time.monotonic() + secs
            self.kept = k
        t = threading.Timer(secs, self.drop_kept, args=(k,))
        t.daemon = True
        t.start()

    @staticmethod
    def _send_live(conn, r):
        """What the command has written to stdout since the last look, as run_stdout frames {run, offset, nbytes}. A view: while the
        connection is behind nothing is sent (the next look sends it), and a failure never touches the run."""
        if not r['live'] or conn.closed.is_set():
            return
        try:
            with conn.outlock:
                if len(conn.outq) >= 4:
                    return
            with open(os.path.join(r['dir'], 'stdout.txt'), 'rb') as f:
                f.seek(r['live_at'])
                data = f.read(RUN_CHUNK_BYTES)
            if data:
                conn.enqueue({'type': 'run_stdout', 'run': r['run'], 'request_id': r['req_id'], 'offset': r['live_at'], 'nbytes': len(data)}, data)
                r['live_at'] += len(data)
        except OSError as e:
            log.warning('run %s: live stdout stopped: %s', r['run'], e)
            r['live'] = False

    def _run_worker(self, conn, r):
        t0 = time.monotonic()
        rc, timed_out, cancelled, error, kept, again = None, False, False, None, None, False
        fo = fe = None
        try:
            fo = open(os.path.join(r['dir'], 'stdout.txt'), 'wb')
            fe = open(os.path.join(r['dir'], 'stderr.txt'), 'wb')
            env = {k: v for k, v in os.environ.items() if k not in LOADED_ENV_KEYS}
            env.update({'QICK_SERVE_IMAGE': r['image'], 'QICK_SERVE_RUN': r['run'], 'QICK_SERVE_OUT': r['out']})
            env.update(r.get('loaded_env') or {})
            key = (r['entry'], r['image'], r['hash'], r['load'], r['cwd'])
            try:
                if r['keep_s'] and r['load']:
                    kept = self._take_kept(key)
                    again = kept is not None and kept.ask(r['cmd'], {k: v for k, v in env.items() if k.startswith('QICK_SERVE_')}, fo.name, fe.name)
                    if not again:
                        if kept is not None:
                            kept.close()
                        kept = Kept(key, r['cmd'], r['cwd'], env, fo, fe)
                    proc = kept.proc
                else:
                    proc = subprocess.Popen(r['cmd'], cwd=r['cwd'], env=env, stdin=subprocess.DEVNULL, stdout=fo,
                                            stderr=fe, start_new_session=True)
            except OSError as e:
                proc = None
                error = 'could not start %r: %s: %s' % (r['cmd'][0], type(e).__name__, e)
                log.error('run %s: %s', r['run'], error)
            if proc is not None:
                r['pid'] = proc.pid
                deadline = t0 + r['timeout_s']
                while True:
                    self._send_live(conn, r)
                    try:
                        if kept is not None:
                            rc = kept.wait(0.1)
                            if rc is not None:
                                break
                            if proc.poll() is None:
                                raise subprocess.TimeoutExpired(r['cmd'], 0.1)
                        rc = proc.wait(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    if r['cancel'].is_set():
                        cancelled = True
                    elif time.monotonic() >= deadline:
                        timed_out = True
                    else:
                        continue
                    log.warning('run %s: %s: stopping its process group', r['run'],
                                'cancelled' if cancelled else 'timed out after %s s' % r['timeout_s'])
                    rc = self._stop_group(proc)
                    break
                if kept is not None and proc.poll() is None:       # it waits for the next run of this entry
                    self._keep(kept, r['keep_s'])
                else:
                    # the run ends with its command: whatever it left behind in its group goes too
                    self._killpg(proc.pid, signal.SIGKILL)
                    if kept is not None:
                        kept.close()
        except Exception as e:
            error = 'run failed: %s: %s' % (type(e).__name__, e)
            log.exception('run %s failed', r['run'])
        finally:
            for f in (fo, fe):
                if f is not None:
                    f.close()
            self.active_run = None
            self.jobs.end_exclusive()
        duration = time.monotonic() - t0
        # outputs: regular files inside the output directory that match the entry's patterns
        real_out = os.path.realpath(r['out'])
        found, seen = [], set()
        for pat in r['outputs']:
            for path in sorted(glob.glob(os.path.join(glob.escape(r['out']), pat), recursive=True)):
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                if not os.path.realpath(path).startswith(real_out + os.sep):
                    continue
                name = os.path.relpath(path, r['out']).replace(os.sep, '/')
                if name not in seen:
                    seen.add(name)
                    found.append((name, path))
        listed, total, seq = [], 0, 0
        cap = int(self.cfg['run_max_output_bytes'])
        for name, path in found:
            size = os.path.getsize(path)
            if total + size > cap:
                listed.append({'name': name, 'size': size, 'sha256': None,
                               'skipped': 'over run_max_output_bytes (%d)' % cap})
                continue
            total += size
            h = hashlib.sha256()
            off = 0
            with open(path, 'rb') as f:
                while True:
                    data = f.read(RUN_CHUNK_BYTES)
                    if not data and off > 0:
                        break
                    h.update(data)
                    if self._wait_outq(conn):
                        conn.enqueue({'type': 'run_output', 'run': r['run'], 'request_id': r['req_id'], 'seq': seq,
                                      'name': name, 'offset': off, 'nbytes': len(data), 'size': size}, data)
                    seq += 1
                    off += len(data)
                    if not data:
                        break
            listed.append({'name': name, 'size': off, 'sha256': h.hexdigest()})
        out_tail, out_n = self._tail(os.path.join(r['dir'], 'stdout.txt'))
        err_tail, err_n = self._tail(os.path.join(r['dir'], 'stderr.txt'))
        done = {'type': 'run_done', 'run': r['run'], 'request_id': r['req_id'], 'entry': r['entry'],
                'image': r['image'], 'hash': r['hash'], 'by': r['by'], 'returncode': rc, 'timed_out': timed_out,
                'cancelled': cancelled, 'duration_s': duration, 'stdout': out_tail, 'stderr': err_tail,
                'process': 'kept' if again else 'new', 'stdout_bytes': out_n, 'stderr_bytes': err_n, 'outputs': listed, 'chunks': seq, 'error': error}
        log.info('run %s: ended for %s: returncode %s%s%s in %.1f s; %d output file(s)', r['run'], r['by'], rc,
                 ', timed out' if timed_out else '', ', cancelled' if cancelled else '', duration, len(listed))
        hist = {k: v for k, v in done.items() if k not in ('type', 'stdout', 'stderr', 'request_id')}
        hist['t'] = r['started']
        self.run_history.append(hist)
        if conn.closed.is_set():
            log.info('run %s: client gone; outputs stay in %s', r['run'], r['out'])
        else:
            conn.enqueue(done)
        self._prune_runs(os.path.dirname(r['dir']))

    # --- call: allow-listed methods on the board object (for old Pyro-style scripts) ---

    def _check_read(self, target, method, access):
        """A 'read' call takes no hold of the board, but most read registers or take data: not during a Pyro session."""
        if access == 'read' and (target, method) != ('soc', 'get_cfg'):
            try:
                self.jobs.check_foreign()
            except RequestError:
                self.call_counts['refused'] += 1
                raise

    def _invoke(self, obj, target, method, args, kwargs, access):
        try:
            o = obj
            for part in target.split('.')[1:]:
                o = getattr(o, part)
            fn = getattr(o, method, None)
            if fn is None and target == 'soc' and method.startswith('rfbox_'):
                # the rfbox driver's methods, as a served soc class (RfBoxSocMixin) has them
                from .. import rfbox
                base = getattr(rfbox.RfBoxSocMixin, method, None)
                if base is not None:
                    fn = functools.partial(base, o)
            if fn is None or not callable(fn):
                raise AttributeError('%s has no method %s' % (type(o).__name__, method))
            if target == 'soc' and method == 'poll_data':
                # waits on a queue, possibly for ever: the readout thread that fills it may need the lock
                self._check_read(target, method, access)
                return fn(*args, **kwargs)
            if target == 'soc' and method == 'start_readout' and self.pyro is not None:
                self.pyro.stop_readout(o)       # it would wait, inside the lock, for a loop that needs the lock
            lock = getattr(self.backend, 'hw_lock', None) or threading.RLock()
            with lock:
                self._check_read(target, method, access)
                return fn(*args, **kwargs)
        except RequestError:
            raise
        except Exception as e:
            self.call_counts['failed'] += 1
            raise RequestError('call_failed', '%s.%s raised %s: %s' % (target, method, type(e).__name__, e),
                               exc_type=type(e).__name__, traceback=traceback.format_exc(), target=target,
                               method=method)

    def h_call(self, conn, req, body):
        target = req.get('target', 'soc')
        method = req.get('method')
        if not isinstance(target, str) or not (target == 'soc' or (
                target.startswith('soc.') and all(_IDENT_RE.match(p) for p in target.split('.')[1:]))):
            raise RequestError('bad_request', 'target must be "soc" or "soc.<attr>"', field='target')
        if not isinstance(method, str) or not _IDENT_RE.match(method):
            raise RequestError('bad_request', 'method must be a method name', field='method')
        spec = self.allow.get(target)
        access = None
        if spec is not None:
            access = 'read' if method in spec['read'] else 'change' if method in spec['change'] else None
        if access is None:
            self.call_counts['refused'] += 1
            raise RequestError('not_allowed', '%s.%s is not on the allow-list' % (target, method), target=target,
                               method=method)
        args = req.get('args', [])
        kwargs = req.get('kwargs', {})
        if args is None:
            args = []
        if kwargs is None:
            kwargs = {}
        if not isinstance(args, list):
            raise RequestError('bad_request', 'args must be a list', field='args')
        if not isinstance(kwargs, dict):
            raise RequestError('bad_request', 'kwargs must be an object', field='kwargs')
        arrays = P.unpack_arrays(req.get('arrays', []), body)
        args = P.unpack_value(args, arrays)
        kwargs = P.unpack_value(kwargs, arrays)
        obj = getattr(self.backend, 'proxy_object', self.backend.soc)
        if obj is None:
            raise RequestError('no_image', 'no firmware image is loaded (load_image first)')
        if access == 'change':
            info = {'what': 'call', 'method': '%s.%s' % (target, method), 'by': conn.label, 'since': self.clock(),
                    'text': 'call %s.%s by %s' % (target, method, conn.label)}
            if not self.rf_lock.acquire(blocking=False):
                self.call_counts['refused'] += 1
                raise RequestError('board_loading', 'an image load or an RF change is in progress')
            try:
                try:
                    self.jobs.begin_exclusive(False, info=info, ignore_label=conn.label)
                except RequestError:
                    self.call_counts['refused'] += 1
                    raise
            finally:
                self.rf_lock.release()
            try:
                value = self._invoke(obj, target, method, args, kwargs, access)
            finally:
                self.jobs.end_exclusive()
            log.debug('call %s.%s by %s (change)', target, method, conn.label)
        else:
            value = self._invoke(obj, target, method, args, kwargs, access)
        self.call_counts[access] += 1
        try:
            tree, named = P.pack_value(value)
            descs, parts = P.pack_arrays(named)
        except (TypeError, ValueError) as e:
            raise RequestError('unsupported_value', '%s.%s returned a value that is not plain data: %s'
                               % (target, method, e), value_type=str(e), field='value', target=target, method=method)
        if len(json.dumps(tree)) > P.MAX_HEADER - (64 << 10):
            raise RequestError('limit_exceeded', 'result of %s.%s does not fit in a header (%d bytes); return a '
                               'numpy array for bulk data' % (target, method, P.MAX_HEADER), limit='max_header')
        if sum(d['nbytes'] for d in descs) > P.MAX_BODY:
            raise RequestError('limit_exceeded', 'result of %s.%s is larger than the body cap %d'
                               % (target, method, P.MAX_BODY), limit='max_body')
        conn.reply(req, 'result', parts, value=tree, arrays=descs, target=target, method=method, access=access)

    # --- personality: QICK or RISC-Q (riscq.py; opt-in, lab change) ---

    def _check_personality(self, typ):
        if typ in QICK_ONLY_TYPES and self._pers['kind'] == 'riscq':
            p = self._pers
            raise RequestError('riscq_mode', 'the board is handed to RISC-Q (bundle %r, state %s, since %s): QICK '
                               'request %r refused. Use RISC-Q\'s Pyro5 server (%s), or load_image(kind="qick", '
                               'image=...) to take the board back' % (p['bundle'], p['state'], time.strftime(
                                   '%Y-%m-%d %H:%M:%S', time.localtime(p['since'])), typ, self._riscq_uri()),
                               personality=self._personality())

    def _set_pers(self, kind, state, image=None, bundle=None, by=None, error=None):
        with self._pers_lock:
            p = self._pers
            changed = (p['kind'], p['image'], p['bundle'], p['state']) != (kind, image, bundle, state)
            p.update({'kind': kind, 'state': state, 'image': image, 'bundle': bundle, 'error': error})
            if by is not None:
                p['requested_by'] = by
            if changed:
                p['since'] = time.time()
                p['since_monotonic'] = self.clock()

    def _riscq_uri(self):
        if self.riscq_cfg is None:
            return None
        if getattr(self, '_adv_host', None) is None:
            host, fixed = RQ.advertise_host(self.ns_cfg, getattr(self, '_last_peer', None))
            if not fixed:
                return 'PYRO:riscq.board@%s:%d' % (host, self.riscq_cfg['port'])
            self._adv_host = host
        return 'PYRO:riscq.board@%s:%d' % (self._adv_host, self.riscq_cfg['port'])

    def _personality(self):
        """kind qick|riscq; state running|switching|failed; image (qick) or bundle (riscq);
        since: wall time of the last change of any of those. Clients compare kind+image/bundle
        and switch only on a difference."""
        with self._pers_lock:
            p = dict(self._pers)
        if p['kind'] == 'qick':
            ci = self.current_image or {}
            p['image_hash'] = ci.get('hash') if ci.get('state') == 'loaded' else None
        else:
            child = self.child
            p['child'] = None if child is None else dict(child.describe(), health=self._health)
            p['uri'] = self._riscq_uri()
        if self.riscq_cfg is not None:
            p['riscq_name'] = self.riscq_cfg['name']
        p['name_server'] = self.registry.describe()
        p['ns_log'] = list(self._ns_log)
        return p

    def _ns(self, what, name, fn, *args):
        """Name-server call: logged, never fatal (the entries are for discovery only)."""
        if not self.registry.configured:
            return None
        try:
            fn(name, *args)
            rec = {'t': time.time(), 'op': what, 'name': name, 'ok': True}
        except Exception as e:
            rec = {'t': time.time(), 'op': what, 'name': name, 'ok': False, 'error': '%s: %s' % (type(e).__name__, e)}
            log.error('name server: %s %s failed: %s', what, name, rec['error'])
        self._ns_log.append(rec)
        return rec

    def _ns_register_qick(self):
        uri, name = self.ns_cfg.get('qick_uri'), self.cfg['name']
        if uri and name:
            return self._ns('register', name, self.registry.register, uri, {'qick.boardserver'})

    def _ns_remove_qick(self):
        if self.ns_cfg.get('qick_uri') and self.cfg['name']:
            return self._ns('remove', self.cfg['name'], self.registry.remove)

    def _ns_register_riscq(self, bundle):
        return self._ns('register', self.riscq_cfg['name'], self.registry.register, self._riscq_uri(),
                        {'riscq.board', 'riscq.bundle:%s' % bundle})

    def _ns_remove_riscq(self):
        return self._ns('remove', self.riscq_cfg['name'], self.registry.remove)

    def _stop_child(self):
        child, self.child = self.child, None
        if child is None:
            return None
        rec = child.stop()
        self._ns_remove_riscq()
        return rec

    def _switch_to_riscq(self, bundle, label, skip_rf_safe=False):
        """QICK (or another RISC-Q bundle) -> RISC-Q. The caller holds the board exclusively.
        Order: RF safe-before + idle + drop the QickSoc (refusal here changes nothing) ->
        remove the QICK name-server entry -> start RISC-Q's server with --bundle (it programs
        the FPGA) and wait for it -> register the RISC-Q entry -> supervise it.
        A failure after the QickSoc is dropped leaves kind riscq, state failed: QICK
        requests stay refused until load_image(kind='qick', image=...) reprograms the board."""
        t_req = self.clock()
        prev = self._personality()
        rec = {'kind': 'riscq', 'bundle': bundle, 'requested_by': label, 't': t_req,
               'previous': {k: prev.get(k) for k in ('kind', 'state', 'image', 'bundle', 'since')}}
        if self.child is not None:
            rec['previous_child'] = self._stop_child()
        if self.backend.soc is not None:
            policy = {'enabled': bool(self.cfg['rf_safe_on_load']), 'skip_before': bool(skip_rf_safe)}
            self.loading_info = {'riscq_bundle': bundle, 'requested_by': label, 'since': t_req, 'step': 'release'}
            try:
                rec['release'] = self.backend.release(policy)
            except RF.RfSafeFailed as e:
                log.error('switch to riscq %s refused: %s', bundle, e)
                raise RequestError('rf_safe_failed', 'switch to RISC-Q bundle %s refused, QICK image kept: %s (pass '
                                   'skip_rf_safe to switch anyway)' % (bundle, e), record=e.record)
            finally:
                self.loading_info = None
        # from here on the QickSoc is gone
        self.backend.image_hash = None
        self.backend.generation += 1
        with self.prog_lock:
            self.prog_cache.clear()
        prev_img = self.current_image
        self.current_image = {'state': 'released', 'detail': 'board handed to RISC-Q bundle %s' % bundle,
                              'requested_by': label, 't': t_req,
                              'previous': None if prev_img is None else {k: prev_img.get(k) for k in (
                                  'state', 'name', 'hash', 'load_id')}}
        if self.pyro is not None:
            self.pyro.image_changed()
        self._set_pers('riscq', 'switching', bundle=bundle, by=label)
        self._ns_remove_qick()
        child = self._child_factory(self.riscq_cfg, bundle)
        self.loading_info = {'riscq_bundle': bundle, 'requested_by': label, 'since': t_req, 'step': 'riscq start'}
        t0 = time.monotonic()
        try:
            child.start()
        except Exception as e:
            out = list(getattr(e, 'output', None) or [])
            try:
                child.stop()
            except Exception:
                log.exception('riscq: stopping the failed child')
            msg = 'starting RISC-Q bundle %s failed: %s: %s' % (bundle, type(e).__name__, e)
            self._set_pers('riscq', 'failed', bundle=bundle, by=label, error=msg)
            log.error('%s; QICK requests stay refused until load_image(kind="qick")', msg)
            raise RequestError('riscq_start_failed', msg + ' (board state unknown: load_image(kind="qick", '
                               'image=...) to recover)', output=out[-40:], personality=self._personality())
        finally:
            self.loading_info = None
        self.child = child
        self._health = child.health()
        rec['duration_s'] = time.monotonic() - t0
        rec['child'] = child.describe()
        self._ns_register_riscq(bundle)
        self._set_pers('riscq', 'running', bundle=bundle, by=label)
        threading.Thread(target=self._supervise, args=(child,), name='riscq-supervisor', daemon=True).start()
        log.info('switched to RISC-Q bundle %s for %s in %.1f s (child pid %s, %s)', bundle, label,
                 rec['duration_s'], child.pid, self._riscq_uri())
        return rec

    def _supervise(self, child):
        """Watch one child: exit -> state failed and its name-server entry removed. Never restarts it
        (a restart would reprogram the FPGA with nobody asking)."""
        period = float(self.riscq_cfg['health_period_s'])
        while not self._stopping.wait(period):
            if self.child is not child:
                return
            h = child.health()
            self._health = dict(h, t=time.time())
            if not h['alive']:
                if self.child is not child:
                    return
                msg = 'RISC-Q server (pid %s, bundle %s) exited with code %s' % (child.pid, child.bundle,
                                                                                  h.get('returncode'))
                log.error('%s; last output: %s', msg, ' | '.join(list(child.output)[-5:]))
                self._set_pers('riscq', 'failed', bundle=child.bundle, error=msg)
                self._ns_remove_riscq()
                return

    def _switch_to_qick(self, meta, label, skip_rf_safe=False, allow_avtt=False):
        """RISC-Q -> QICK: stop the child (SIGTERM, wait, SIGKILL), remove its entry, load the
        QICK image as load_image always does (RF safe state after it), register the QICK entry.
        A failed load leaves kind qick, state failed (as any failed load): load again.
        The DAC_AVTT check comes first: a refusal leaves RISC-Q running."""
        avtt = self._check_avtt(meta, label, 'load_image (back from RISC-Q)', allow_avtt)
        rec_stop = self._stop_child()
        prev = self._personality()
        self._set_pers('qick', 'switching', image=meta['name'], by=label)
        rec = self._do_load(meta, label, 'load_image (back from RISC-Q)', skip_rf_safe=skip_rf_safe, avtt=avtt)
        rec = dict(rec)
        rec['riscq_stopped'] = rec_stop
        rec['previous_personality'] = {k: prev.get(k) for k in ('kind', 'state', 'bundle', 'since', 'error')}
        self._ns_register_qick()
        return rec

    # --- startup helpers (used by __main__) ---

    def load_at_start(self, ref, label='server start', allow_avtt=False):
        meta = self.images.resolve(ref)
        return self._do_load(meta, label, 'server start', allow_avtt=allow_avtt)

    def attach_at_start(self, ref):
        """Use whatever the FPGA runs, assuming it is this store image (not checked)."""
        meta = self.images.resolve(ref)
        bit, hwh = self.images.paths(meta)
        res = self.backend.attach(bit, hwh)
        self.backend.generation += 1
        # deliberately not image_hash = meta['hash']: what is on the FPGA is unknown
        self.backend.image_hash = None
        self.current_image = {'state': 'unknown', 'detail': 'loaded before server start',
                              'assumed': {'name': meta['name'], 'hash': meta['hash']},
                              'soccfg': res['soccfg'], 'reset': res['reset'], 'pl': res.get('pl'),
                              't': self.clock(), 'requested_by': 'server start'}
        return self.current_image
