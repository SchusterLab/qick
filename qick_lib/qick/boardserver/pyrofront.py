"""Pyro4 compatibility front: the board server's loaded soc, also served to old Pyro clients.

Old experiment code finds a QickSoc under a name in a Pyro4 name server and drives it call by call
(`prog.acquire(soc)`). With --pyro-name the board server registers such an object: every call to it is forwarded
to the soc the backend holds, through a gate that keeps Pyro clients and the board server's jobs and image loads
apart. slab/notes/board-server-protocol.md ("Pyro compatibility front") has the rules and the reasons.

What is registered is not the soc but a stand-in with the same public methods and properties (_Front), one for the
soc and one per member object (soc.autoproxy: the streamer and the tProc). The stand-ins hold no reference to the
soc; after an image load they are retired and only raise, and new ones are registered.

This module needs Pyro4 and is imported only when the front is on. As with the stock server (qick.pyro) the wire
format is pickle: whoever can reach the port can run code in this process. The board server's token does not
protect it.

Errors for the client are plain RuntimeErrors (or Pyro's CommunicationError when a connection is refused): an old
client may not have this package, and could not unpickle anything else.
"""
import collections.abc
import logging
import secrets
import socket
import threading
import time

try:
    import Pyro4
    import Pyro4.constants
    import Pyro4.core
    import Pyro4.errors
    import Pyro4.socketutil
    import Pyro4.util
except ImportError as e:
    raise ImportError('the Pyro front (pyro_name) needs Pyro4, which cannot be imported: %s' % e)

from ..qick_asm import QickConfig
from .protocol import RequestError

log = logging.getLogger('qick.boardserver.pyro')

NS_CHECK_S = 10.0           # how often the name server entry is checked (and put back)
NS_TIMEOUT_S = 5.0

# Methods that only read the configuration dictionary: always answered, without taking the board
STATIC = tuple(n for n in dir(QickConfig)
               if n == '__getitem__' or (not n.startswith('_') and callable(getattr(QickConfig, n))))
# Methods that start the tProc: refused when the program in it is not the one this client loaded
STARTS = {None: ('start_tproc', 'start_readout'), 'tproc': ('start', 'core_start', 'run')}


class _Front(object):
    """Base of the registered stand-ins. Every attribute starts with an underscore: Pyro exposes the others."""

    def __init__(self, owner, member=None, name=None, view=None):
        self._qf_owner = owner
        self._qf_member = member            # None for the soc, else its index in soc.autoproxy
        self._qf_name = name                # 'streamer', 'tproc', ...: what the soc calls that member
        self._qf_view = view                # QickConfig over the soc's configuration (soc only)
        self._qf_retired = False


class _Refuser(object):
    """Registered under the name when there is no soc a stock client could use. Connections to it are refused
    with the reason (_Interface); this only answers clients that do not ask for metadata."""

    def __init__(self, owner):
        self._qf_owner = owner
        self._qf_retired = False

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        raise RuntimeError(self._qf_owner._refusal_text(self))


def _forward(name, mode, member_name=None):
    def method(self, *args, **kwargs):
        return self._qf_owner._call(self, name, args, kwargs, mode, member_name)
    method.__name__ = name
    return method


def _forward_property(name, mode, writable, member_name=None):
    def fget(self):
        return self._qf_owner._call(self, '__getattr__', (name,), {}, mode, member_name)

    def fset(self, value):
        self._qf_owner._call(self, '__setattr__', (name, value), {}, 'hw', member_name)
    return property(fget, fset if writable else None)


_CLASSES = {}       # every load makes a new soc class with the same members: keep one front class for them all


def _front_class(obj, member_name=None, member_names=(), extra=()):
    """A _Front subclass with exactly the members Pyro would expose of obj, plus the methods named in extra."""
    cls = type(obj)
    exposed = Pyro4.util.get_exposed_members(obj, only_exposed=False, use_cache=False)
    methods = {}
    for name in list(exposed['methods']) + list(extra):
        if member_name == 'streamer':
            mode = 'free'                   # queues and flags only; its loop takes the hardware lock itself
        elif member_name is None and name in STATIC and getattr(cls, name, None) is getattr(QickConfig, name):
            mode = 'static'
        elif member_name is None and name == 'poll_data':
            mode = 'free'                   # waits on a queue, possibly for minutes
        else:
            mode = 'hw'
        methods[name] = (mode, name in exposed['oneway'])
    attrs = {}
    for name in exposed['attrs']:
        attrs[name] = ('member' if name in member_names else 'hw', getattr(getattr(cls, name), 'fset', None) is not None)
    key = (cls.__name__, member_name, tuple(sorted(methods.items())), tuple(sorted(attrs.items())))
    if key not in _CLASSES:
        ns = {'__doc__': cls.__doc__}
        for name, (mode, oneway) in methods.items():
            ns[name] = _forward(name, mode, member_name)
            if oneway:
                ns[name]._pyroOneway = True
        for name, (mode, writable) in attrs.items():
            ns[name] = _forward_property(name, mode, writable, member_name)
        _CLASSES[key] = type('Front_' + cls.__name__, (_Front,), ns)
    return _CLASSES[key]


class _Interface(Pyro4.core.DaemonObject):
    """The daemon's own object: says why, when a client connects to something that is no longer (or not) usable."""

    def get_metadata(self, objectId, as_lists=False):
        why = self.daemon._qf_owner._why_unusable(objectId)
        if why:
            raise RuntimeError(why)
        return super(_Interface, self).get_metadata(objectId, as_lists)


class _Daemon(Pyro4.core.Daemon):
    def __init__(self, owner, host, port):
        self._qf_owner = owner
        super(_Daemon, self).__init__(host=host, port=port, interface=_Interface)

    def validateHandshake(self, conn, data):
        self._qf_owner._connected(conn)
        return super(_Daemon, self).validateHandshake(conn, data)

    def clientDisconnect(self, conn):
        self._qf_owner._disconnected(conn)


class Session(object):
    """One client's use of the board, from its first hardware call. Guarded by JobManager.lock."""

    def __init__(self, front, addr, peer, now):
        self.front = front
        self.addrs = {addr}
        self.peer = peer
        self.since = now
        self.last = now             # start or end of the latest call
        self.readout_seen = now     # last time a readout was seen running for a connected client
        self.inflight = 0
        self.call = None
        self.gone = False           # the client went away and its readout is being stopped

    def info(self):
        now = time.monotonic()
        return {'by': self.peer, 'addresses': sorted(self.addrs), 'since_s': now - self.since,
                'last_call': self.call, 'last_call_s': now - self.last, 'calls_in_progress': self.inflight,
                'readout_running': self.front._readout_running(), 'released_after_idle_s': self.front.idle_s}

    def text(self):
        i = self.info()
        return ('busy: in use through Pyro by %s (for %.0f s; last call %s %.0f s ago%s); it is given back when that '
                'client disconnects or %g s after its last call'
                % (i['by'], i['since_s'], i['last_call'], i['last_call_s'],
                   '; its readout is running' if i['readout_running'] else '', self.front.idle_s))

    def refusal(self):
        return RequestError('board_in_use', self.text(), pyro=self.info())


class PyroFront(object):
    """server: the BoardServer. Uses its cfg (pyro_*), backend, jobs (the lock and set_foreign) and rf_lock.

    Lock order: rf_lock, jobs.lock; hw_lock is never taken while holding jobs.lock.
    """

    def __init__(self, server):
        cfg = server.cfg
        self.server = server
        self.backend = server.backend
        self.jobs = server.jobs
        self.name = cfg['pyro_name']
        self.ns_host = cfg['pyro_ns_host']
        self.ns_port = int(cfg['pyro_ns_port'])
        self.idle_s = float(cfg['pyro_idle_s'])
        self.share = bool(cfg['pyro_share'])
        if not isinstance(self.name, str) or not self.name:
            raise ValueError('pyro_name must be a name')
        if self.idle_s <= 0:
            raise ValueError('pyro_idle_s must be positive')
        if cfg['pyro_host'] and cfg['pyro_iface']:
            raise ValueError('give pyro_host or pyro_iface, not both')
        if cfg['pyro_host'] in ('0.0.0.0', '::'):
            raise ValueError('pyro_host is also the address given to clients: name one address, not %s'
                             % cfg['pyro_host'])
        # as qick.pyro.start_server
        Pyro4.config.REQUIRE_EXPOSE = False
        Pyro4.config.SERIALIZER = 'pickle'
        Pyro4.config.SERIALIZERS_ACCEPTED = set(['pickle'])
        Pyro4.config.PICKLE_PROTOCOL_VERSION = 4
        self.daemon = None
        self.uri = None                         # what the name should point at now
        self.ns_state = 'not registered yet'
        self._ns_owned = False                  # our entry was in the name server at the last check
        self._run_id = secrets.token_hex(4)
        self._gen = 0
        self._fronts = {}                       # object id -> _Front or _Refuser, retired ones included
        self._current = None                    # the _Front of the soc (or the _Refuser)
        self._members = []                      # the _Fronts of soc.autoproxy
        self._reg_lock = threading.Lock()       # registering a new soc
        self._readout_lock = threading.Lock()   # one start_readout at a time
        self._conns = {}                        # connection -> address, guarded by jobs.lock
        self._prog = (0, None)                  # (jobs.runs_started, address) at the last program load
        self._stop = threading.Event()
        self._ns_wake = threading.Event()
        self._threads = []

    # --- lifecycle ---

    def start(self):
        log.warning('Pyro front on: name %r in the name server at %s:%d. Anyone who can reach its port can run any '
                    'code in this process, without a token (as with the stock Pyro server)',
                    self.name, self.ns_host, self.ns_port)
        self._open_daemon()
        for name, fn in (('ns', self._ns_loop), ('idle', self._idle_loop)):
            t = threading.Thread(target=fn, name='bs-pyro-' + name, daemon=True)
            self._threads.append(t)
            t.start()

    def stop(self):
        self._stop.set()
        self._ns_wake.set()
        for t in self._threads:
            t.join(NS_TIMEOUT_S + 1)
        if self.daemon is not None:
            if self._ns_owned:
                try:
                    with self._nameserver() as ns:
                        if str(ns.lookup(self.name)) == self.uri:
                            ns.remove(self.name)
                except Exception as e:
                    log.info('name %r not removed from the name server: %s', self.name, e)
            self.daemon.shutdown()

    def _listen_address(self):
        """The rule of qick.pyro.start_server: the address that faces the name server; if that is loopback, the one of
        the network interface (default eth0, or one whose name starts with it). An interface that was asked for
        explicitly is always used."""
        cfg = self.server.cfg
        if cfg['pyro_host']:
            return cfg['pyro_host']
        iface = cfg['pyro_iface']
        if not iface:
            host = Pyro4.socketutil.getInterfaceAddress(self.ns_host)
            if not host.startswith('127.'):
                return host
        import psutil
        found = None
        for name, addrs in psutil.net_if_addrs().items():
            v4 = [a.address for a in addrs if a.family == socket.AF_INET]
            if v4 and name == (iface or 'eth0'):
                return v4[0]
            if len(v4) == 1 and name.startswith(iface or 'eth0'):
                found = v4[0]
        if found:
            return found
        if iface:
            raise RuntimeError('network interface %r has no IPv4 address' % iface)
        log.warning('the name server is on this machine and there is no eth0: the Pyro front listens on %s only '
                    '(use --pyro-host or --pyro-iface)', host)
        return host

    def _open_daemon(self):
        """Open the listening socket; False (and tried again later) if the network is not ready."""
        try:
            daemon = _Daemon(self, self._listen_address(), int(self.server.cfg['pyro_port']))
        except Exception as e:
            log.error('the Pyro front cannot listen yet: %s: %s', type(e).__name__, e)
            self.ns_state = 'cannot listen: %s' % e
            return False
        self.daemon = daemon
        self.image_changed()
        t = threading.Thread(target=daemon.requestLoop, name='bs-pyro-daemon', daemon=True)
        t.start()
        log.info('Pyro front listening on %s', daemon.locationStr)
        return True

    # --- name server ---

    def _nameserver(self):
        ns = Pyro4.Proxy('PYRO:%s@%s:%d' % (Pyro4.constants.NAMESERVER_NAME, self.ns_host, self.ns_port))
        ns._pyroTimeout = NS_TIMEOUT_S
        return ns

    def _is_ours(self, uri):
        return uri.object in self._fronts and uri.location == self.daemon.locationStr

    def _ns_check(self):
        """Make the name point at the current object. An entry of someone else is replaced when the front starts
        (left behind by an earlier server), but not afterwards: two servers must not fight over a name."""
        uri = self.uri
        with self._nameserver() as ns:
            try:
                have = Pyro4.URI(ns.lookup(self.name))
            except Pyro4.errors.NamingError:
                have = None
            if have is not None and str(have) == uri:
                state = 'registered'
            elif have is not None and self._ns_owned and not self._is_ours(have):
                state = 'the name was taken over by %s; not taken back' % have
            else:
                ns.register(self.name, uri)
                self._ns_owned = True
                state = 'registered'
                log.info('Pyro name %r registered as %s', self.name, uri)
        return state

    def _ns_loop(self):
        while not self._stop.is_set():
            self._ns_wake.clear()
            if self.daemon is not None or self._open_daemon():
                try:
                    state = self._ns_check()
                except Exception as e:
                    state = 'name server not reachable: %s: %s' % (type(e).__name__, e)
                if state != self.ns_state:
                    (log.info if state == 'registered' else log.error)('Pyro name %r at %s:%d: %s', self.name,
                                                                       self.ns_host, self.ns_port, state)
                self.ns_state = state
            self._ns_wake.wait(NS_CHECK_S)

    # --- the served objects ---

    def _image_text(self):
        ci = self.server.current_image
        if ci is None:
            return 'no image is loaded'
        if ci['state'] == 'released':
            return 'no QICK image is loaded (%s)' % ci.get('detail')
        if ci['state'] == 'failed':
            return 'no image is loaded (loading %r failed: %s)' % (ci['name'], ci.get('error'))
        name = ci.get('name') or (ci.get('assumed') or {}).get('name')
        return 'image %r is loaded' % name

    def _unsuitable(self, soc):
        """Why a stock QICK client cannot use this soc, or None."""
        ci = self.server.current_image or {}
        qick2 = ('%s: a QICK II image, which has its own class (qick.qick2) and cannot be used as a QickSoc through '
                 'Pyro' % self._image_text())
        if soc is None and ci.get('state') == 'loaded':
            if ci.get('kind') == 'qick2':
                return qick2
            return '%s: it has no QickSoc (an image of kind %r)' % (self._image_text(), ci.get('kind'))
        if soc is None:
            return '%s: load one with a board server client' % self._image_text()
        cfg = soc.get_cfg()
        if cfg.get('qick2') is not None or hasattr(type(soc), 'q2') or 'q2' in getattr(soc, '__dict__', {}):
            return qick2
        if not cfg.get('tprocs'):
            return '%s: it has no tProc and cannot be used as a QickSoc through Pyro' % self._image_text()
        return None

    def image_changed(self):
        """The backend holds another soc (or none): retire what is registered, register the new one."""
        if self.daemon is None:
            return
        with self._reg_lock:
            for f in [self._current] + self._members:
                if f is not None:
                    f._qf_retired = True
            self._gen += 1
            prefix = 'qick-%s-%d' % (self._run_id, self._gen)
            soc = self.backend.soc
            self._prog = (self.jobs.runs_started, None)
            if self._unsuitable(soc):
                self._members = []
                self._current = _Refuser(self)
            else:
                members = list(soc.autoproxy)
                names = ['streamer' if m is getattr(soc, 'streamer', None) else
                         'tproc' if m is getattr(soc, 'tproc', None) else 'member%d' % i for i, m in enumerate(members)]
                # the streamer's own thread reads the board while other calls come in: same lock, same poll sleep
                # as the board server's drain
                for m, n in zip(members, names):
                    if n == 'streamer':
                        m.lock = self.backend.hw_lock
                        m.poll_interval = self.backend.poll_interval
                view = QickConfig.__new__(QickConfig)
                view._cfg = soc.get_cfg()
                # with RF cards: the methods a soc served through rfbox.soc_class has (rfbox_get, rfbox_set, ...)
                extra = self._rfbox_methods() if self.backend.rf is not None else ()
                self._members = [_front_class(m, n)(self, i, n) for i, (m, n) in enumerate(zip(members, names))]
                self._current = _front_class(soc, member_names=names, extra=extra)(self, view=view)
                for f in self._members:
                    self._register(f, '%s-%s' % (prefix, f._qf_name))
            self.uri = self._register(self._current, prefix)
        self._ns_wake.set()

    def _register(self, front, oid):
        self._fronts[oid] = front
        return str(self.daemon.register(front, oid))

    @staticmethod
    def _rfbox_methods():
        from ..rfbox import RfBoxSocMixin
        return tuple(n for n in vars(RfBoxSocMixin) if not n.startswith('_'))

    def _refusal_text(self, front):
        if front._qf_retired:
            return ('this Pyro object belongs to an image load that has been replaced; now %s. Get the object and its '
                    'configuration again (make_proxy)' % self._image_text())
        return self._unsuitable(self.backend.soc) or 'the image is changing; try again'

    def _why_unusable(self, oid):
        f = self._fronts.get(oid)
        if f is None:
            if str(oid).startswith('qick-'):
                return 'this Pyro object belongs to an earlier run of the board server; get it again (make_proxy)'
            return None
        if f._qf_retired or isinstance(f, _Refuser):
            return self._refusal_text(f)
        return None

    # --- calls ---

    def _call(self, front, name, args, kwargs, mode, member_name):
        """Every remote call. mode: 'static' and 'member' never touch the board; 'hw' runs under the hardware lock;
        'free' is part of the session but must not hold that lock (it waits for the streamer, which needs it)."""
        if front._qf_retired:
            raise RuntimeError(self._refusal_text(front))
        if mode == 'static':
            return getattr(front._qf_view, name)(*args, **kwargs)
        if mode == 'member':
            for m in self._members:
                if m._qf_name == args[0]:
                    return m
            raise RuntimeError(self._refusal_text(front))
        s, addr = self._enter(name if member_name is None else member_name + '.' + name)
        try:
            # holding the board: no load can start now, so the front stays current
            if front._qf_retired:
                raise RuntimeError(self._refusal_text(front))
            soc = self.backend.soc
            obj = soc if front._qf_member is None else soc.autoproxy[front._qf_member]
            if name in STARTS.get(member_name, ()):
                self._check_program(addr)
            if name == '__getattr__':
                fn = lambda a: getattr(obj, a)      # noqa: E731
            elif name == '__setattr__':
                fn = lambda a, v: setattr(obj, a, v)      # noqa: E731
            elif hasattr(type(obj), name):
                fn = getattr(obj, name)
            else:
                from ..rfbox import RfBoxSocMixin
                fn = getattr(RfBoxSocMixin, name).__get__(obj)
            if mode == 'free':
                return fn(*args, **kwargs)
            if member_name is None and name == 'start_readout':
                with self._readout_lock:
                    # QickSoc.start_readout would wait, inside the hardware lock, for a readout loop that needs it
                    self.stop_readout(soc)
                    with self.backend.hw_lock:
                        return fn(*args, **kwargs)
            with self.backend.hw_lock:
                r = fn(*args, **kwargs)
                if isinstance(r, collections.abc.Iterator):
                    r = iter(list(r))       # Pyro would run it later, outside this call
            if name == 'load_bin_program':
                self._prog = (self.jobs.runs_started, addr)
            if r is soc:
                return self._current
            for m, f in zip(soc.autoproxy, self._members):
                if r is m:
                    return f
            return r
        finally:
            self._leave(s)

    def _check_program(self, addr):
        runs, by = self._prog
        if runs != self.jobs.runs_started or (by not in (None, addr) and not self.share):
            raise RuntimeError('the program in the tProc is no longer yours: %s used the board after this client had made '
                               'no call for %g s or had disconnected. Load the program again (acquire() does)'
                               % ('a board server client' if runs != self.jobs.runs_started else 'another Pyro client',
                                  self.idle_s))

    def stop_readout(self, soc):
        """What QickSoc.start_readout does about a readout still running, holding the lock only for the hardware."""
        st = getattr(soc, 'streamer', None)
        if st is None or not st.readout_running() or not st.readout_worker.is_alive():
            return
        with self.backend.hw_lock:
            soc.stop_tproc()
        st.stop_readout()
        if not st.done_flag.wait(30):
            raise RuntimeError('the previous readout does not stop')
        self._release_poll(st)

    @staticmethod
    def _release_poll(streamer):
        # an empty packet ends a poll_data that is waiting; give it time to be read (as start_readout does)
        streamer.data_queue.put((0, None))
        time.sleep(0.1)

    def _readout_running(self):
        soc = self.backend.soc
        st = getattr(soc, 'streamer', None) if soc is not None else None
        return bool(st is not None and st.readout_running() and st.readout_worker.is_alive())

    # --- the session ---

    def _enter(self, call):
        """Take or continue the session of the calling client; RuntimeError if the board is not free."""
        ctx = Pyro4.current_context
        sa = ctx.client_sock_addr
        addr, peer = (str(sa[0]), '%s:%s' % (sa[0], sa[1])) if sa else ('unknown', 'unknown')
        now = time.monotonic()
        with self.jobs.lock:
            s = self.jobs.foreign
            if s is None:
                # rf_lock: an rf_set (or a load about to begin) of a board server client
                if not self.server.rf_lock.acquire(blocking=False):
                    raise RuntimeError('board busy: an RF change or image load of the board server is in progress')
                try:
                    s = Session(self, addr, peer, now)
                    self.jobs.set_foreign(s)
                except RequestError as e:
                    raise RuntimeError('board busy: %s' % e)
                finally:
                    self.server.rf_lock.release()
                log.info('Pyro client %s has the board (first call %s)', peer, call)
            elif s.gone:
                raise RuntimeError('board busy: the readout of a Pyro client that went away is being stopped; try again')
            elif addr not in s.addrs:
                if not self.share:
                    raise RuntimeError('board ' + s.text())
                s.addrs.add(addr)
            s.inflight += 1
            s.last = now
            s.call = call
        return s, addr

    def _leave(self, s):
        with self.jobs.lock:
            s.inflight -= 1
            s.last = time.monotonic()

    def _connected(self, conn):
        try:
            addr = str(conn.sock.getpeername()[0])
            # notice a client machine that vanished within minutes, not hours
            conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for opt, v in (('TCP_KEEPIDLE', 30), ('TCP_KEEPINTVL', 10), ('TCP_KEEPCNT', 6)):
                if hasattr(socket, opt):
                    conn.sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt), v)
        except OSError:
            return
        with self.jobs.lock:
            self._conns[conn] = addr

    def _disconnected(self, conn):
        with self.jobs.lock:
            self._conns.pop(conn, None)
        self._check_session()

    def _has_connection(self, s):
        """Whether a client of the session is still connected. A client that left while its call is being served has
        not been noticed by Pyro (nobody reads its socket): look at the socket."""
        for conn, addr in list(self._conns.items()):
            if addr not in s.addrs and 'unknown' not in s.addrs:
                continue
            try:
                if conn.sock.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b'':
                    continue
            except (BlockingIOError, InterruptedError):
                pass
            except OSError:
                continue
            return True
        return False

    def _check_session(self):
        """End the session if its client is done with the board (see the note for the rules)."""
        with self.jobs.lock:
            s = self.jobs.foreign
            if s is None or s.gone:
                return
            now = time.monotonic()
            running = self._readout_running()
            connected = self._has_connection(s)
            if running and connected:
                s.readout_seen = now
            idle = now - max(s.last, s.readout_seen) > self.idle_s
            if not running and not s.inflight and (idle or not connected):
                self.jobs.clear_foreign()
                log.info('Pyro client %s gave the board back (%s)', s.peer,
                         'no call for %g s' % self.idle_s if connected else 'disconnected')
                return
            if connected or not idle:
                return
            s.gone = True
        # the client is gone for idle_s with a readout running, or a poll_data waiting for data: nobody can collect it
        log.warning('Pyro client %s is gone: stopping the readout it left running', s.peer)
        try:
            soc = self.backend.soc
            self.stop_readout(soc)
            if s.inflight and getattr(soc, 'streamer', None) is not None:
                self._release_poll(soc.streamer)
        except Exception:
            log.exception('could not stop the readout of a Pyro client that is gone')
        finally:
            with self.jobs.lock:
                s.gone = False
                s.last = time.monotonic()

    def _idle_loop(self):
        while not self._stop.wait(min(1.0, self.idle_s / 4)):
            try:
                self._check_session()
            except Exception:
                log.exception('Pyro session check failed')

    # --- for the board server's clients ---

    def status(self):
        with self.jobs.lock:
            s = self.jobs.foreign
            return {'name': self.name, 'name_server': '%s:%d' % (self.ns_host, self.ns_port), 'name_state': self.ns_state,
                    'listening': self.daemon.locationStr if self.daemon is not None else None,
                    'session': None if s is None else s.info()}

    def get_state(self):
        """backend.get_state(), or during a session what can be said without reading a register (such a read changes
        the tProc's debug selector, which a running readout uses)."""
        if self.jobs.foreign is None:
            with self.backend.hw_lock:      # a session's first call waits for this read
                if self.jobs.foreign is None:
                    return self.backend.get_state()
        cfg = self.backend.soccfg or {}
        tp = (cfg.get('tprocs') or [{}])[0]
        s = self.jobs.foreign
        return {'image_loaded': bool(cfg), 'board': cfg.get('board'), 'fw_timestamp': cfg.get('fw_timestamp'),
                'tproc': {'type': tp.get('type'), 'revision': tp.get('revision')}, 'clocks_locked': None, 'rf': None,
                'not_read': 'registers are not read while the board is ' + (s.text() if s is not None else 'in use')}
