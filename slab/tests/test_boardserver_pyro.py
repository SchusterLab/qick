"""Off-board tests of the board server's Pyro front (qick.boardserver.pyrofront) against the fake board.

A real Pyro4 name server (qick.pyro.start_nameserver, in its own process), the board server with the fake backend, and
clients that only use the stock library: qick.pyro.make_proxy and prog.acquire(soc). Skipped without Pyro4.

Run:  .venv/bin/python -m pytest slab/tests/test_boardserver_pyro.py
"""
import ast
import gc
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time

import numpy as np
import pytest

pytest.importorskip('Pyro4')
pytest.importorskip('psutil')       # qick.pyro needs it
import Pyro4                                                                    # noqa: E402

from qick.pyro import make_proxy                                                # noqa: E402
from qick.qick_asm import QickConfig                                            # noqa: E402
from qick.boardserver import pyrofront                                          # noqa: E402
from qick.boardserver.backend import FakeSoc, fake_image_files                  # noqa: E402
from qick.boardserver.client import BoardError                                  # noqa: E402
from qick.boardserver import riscq as RQ                                        # noqa: E402
from test_boardserver import Board, REPO, _fake_pair, _run_image, make_prog, wait_for      # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class NameServer:
    def __init__(self, port=None):
        self.port = port or free_port()
        self.proc = None
        self.start()

    def start(self, wait=True):
        self.proc = subprocess.Popen(
            [sys.executable, '-c', 'import sys; from qick.pyro import start_nameserver; '
             'start_nameserver("127.0.0.1", int(sys.argv[1]))', str(self.port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if wait:
            def up():
                try:
                    socket.create_connection(('127.0.0.1', self.port), timeout=1).close()
                    return True
                except OSError:
                    return False
            wait_for(up, 20)

    def stop(self):
        if self.proc is not None:
            self.proc.kill()
            self.proc.wait()
            self.proc = None


@pytest.fixture(scope='module')
def ns():
    n = NameServer()
    yield n
    n.stop()


_count = [0]


@pytest.fixture
def make(tmp_path, monkeypatch, ns):
    """make(...) -> a Board (test_boardserver) with the front on, registered under a name of its own."""
    monkeypatch.setattr(pyrofront, 'NS_CHECK_S', 0.2)
    made = []

    def build(wait=True, ns_port=None, inject=None, load='fake-a', **cfg):
        _count[0] += 1
        c = {'pyro_name': 'Fake%d' % _count[0], 'pyro_ns_host': '127.0.0.1', 'pyro_ns_port': ns_port or ns.port,
             'pyro_host': '127.0.0.1', 'pyro_idle_s': 30.0}
        c.update(cfg)
        b = Board(tmp_path / ('b%d' % len(made)), cfg=c, load=load, inject=inject)
        made.append(b)
        b.srv.start_pyro()
        b.front = b.srv.pyro
        b.name = c['pyro_name']
        b.proxy = lambda: make_proxy('127.0.0.1', b.front.ns_port, b.name, remote_traceback=False)
        if wait:
            registered(b)
        return b
    yield build
    gc.collect()
    for b in made:
        b.close()


def registered(b):
    """Wait until the name server points at the object the front serves now."""
    def ok():
        try:
            with Pyro4.Proxy('PYRO:Pyro.NameServer@127.0.0.1:%d' % b.front.ns_port) as n:
                return str(n.lookup(b.name)) == b.front.uri
        except Pyro4.errors.PyroError:
            return False
    wait_for(ok)


def session(b):
    return b.srv.jobs.foreign


def free(b):
    wait_for(lambda: session(b) is None)


# --- the same results as before ---------------------------------------------------

@pytest.mark.parametrize('image', ['fake-a', 'fake-b', 'fake-w'])
def test_acquire_through_pyro_equals_board_server(make, image):
    b = make(load=image)
    soc, soccfg = b.proxy()
    prog = make_prog(soccfg, reps=60, loop=8, two_reads=True)
    got = prog.acquire(soc, rounds=3, progress=False)
    raw = prog.get_raw()
    soc._pyroRelease()
    free(b)
    c = b.client()
    p2 = make_prog(c.get_config(), reps=60, loop=8, two_reads=True)
    want = c.submit(p2, rounds=3).result(p2)
    assert len(got) == len(want) == 1
    assert got[0].shape == want[0].shape == (2, 8, 2)
    assert np.any(got[0] != 0) and np.array_equal(got[0], want[0])
    assert raw[0].shape == (60, 8, 2, 2)


def test_acquire_decimated_and_run_rounds(make):
    b = make()
    soc, soccfg = b.proxy()
    kw = dict(reps=2, loop=3, two_reads=True)
    got = make_prog(soccfg, **kw).acquire_decimated(soc, rounds=3, progress=False)
    make_prog(soccfg, reps=5, loop=2).run_rounds(soc, rounds=2, progress=False)
    soc._pyroRelease()
    free(b)
    c = b.client()
    p = make_prog(c.get_config(), **kw)
    want = c.submit(p, rounds=3, mode='dec').result(p)
    assert np.any(got[0] != 0) and np.array_equal(got[0], want[0])


def test_client_in_its_own_process(make):
    """An old script: only qick, qick.pyro and Pyro4, and it runs beside nothing else of ours."""
    b = make()
    script = '''
import sys, json
sys.path.insert(0, %r)
from qick.pyro import make_proxy
from test_boardserver import make_prog
for m in [m for m in sys.modules if m.startswith("qick.boardserver")]:
    del sys.modules[m]
soc, soccfg = make_proxy("127.0.0.1", %d, %r, remote_traceback=False)
r = make_prog(soccfg, reps=50, loop=4).acquire(soc, rounds=2, progress=False)
print("RESULT", json.dumps(r[0].tolist()))
''' % (os.path.join(REPO, 'slab', 'tests'), b.front.ns_port, b.name)
    out = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.split('RESULT', 1)[1])
    free(b)                                 # the process ended: the board is free at once, not after 30 s
    c = b.client()
    p = make_prog(c.get_config(), reps=50, loop=4)
    assert np.array_equal(np.array(got), c.submit(p, rounds=2).result(p)[0])


def test_member_objects(make):
    b = make()
    soc, _ = b.proxy()
    assert session(b) is None               # nothing so far touched the board
    tproc = soc.tproc
    assert isinstance(tproc, Pyro4.Proxy) and session(b) is None
    assert tproc.get_axi_regs()['queue_flags'] == 9
    assert session(b) is not None
    soc.start_src('external')
    assert tproc.get_start_src() == 'external'
    assert soc.streamer.readout_running() is False
    # results that are iterators are finished under the lock
    assert soc.get_cfg()['board'] == 'ZCU216'


def test_alternating_clients(make):
    """An old client and a board server client taking turns; each sees its own data every time."""
    b = make()
    c = b.client()
    ref = None
    for _ in range(4):
        soc, soccfg = b.proxy()
        r = make_prog(soccfg, reps=30, loop=4).acquire(soc, rounds=2, progress=False)[0]
        soc._pyroRelease()
        free(b)
        p = make_prog(c.get_config(), reps=30, loop=4)
        q = c.submit(p, rounds=2).result(p)[0]
        assert np.array_equal(r, q)
        ref = r if ref is None else ref
        assert np.array_equal(r, ref)


# --- keeping the two apart -----------------------------------------------------------

def test_board_server_refused_during_session(make):
    b = make(load='fake-rf')
    soc, soccfg = b.proxy()
    c = b.client()
    p = make_prog(c.get_config(), reps=5, loop=2)
    assert c.status()['pyro']['session'] is None
    soc.set_nyquist(0, 1)
    for call in (lambda: c.submit(p), lambda: c.load_image('fake-b'), lambda: c.load_image('fake-b', force=True),
                 lambda: c.rf_set([{'ro': 0, 'adc_att': 20}]), lambda: c.rf_get(), lambda: c.rf_clear_flags()):
        with pytest.raises(BoardError) as e:
            call()
        assert e.value.code == 'board_in_use'
        assert 'in use through Pyro by 127.0.0.1:' in str(e.value)
        assert e.value.header['pyro']['last_call'] == 'set_nyquist'
    st = c.get_state()
    assert st['image_loaded'] and 'in use through Pyro' in st['not_read'] and 'status' not in st['tproc']
    s = c.status()['pyro']
    assert s['name'] == b.name and s['name_state'] == 'registered' and s['session']['by'].startswith('127.0.0.1:')
    assert c.get_config()['board'] == 'ZCU216' and c.list_images()      # what needs no board still works
    soc._pyroRelease()
    free(b)
    assert c.submit(p).wait(10)['outcome'] == 'complete'
    assert 'status' in c.get_state()['tproc']


def test_pyro_refused_during_job_and_load(make, monkeypatch):
    b = make()
    soc, soccfg = b.proxy()
    c = b.client(label='engine')
    p = make_prog(c.get_config(), reps=100, loop=4)
    job = c.submit(p, rounds=1, ref='run7', fake={'shot_rate': 200})        # 2 s
    wait_for(lambda: b.srv.jobs.running is not None)
    n = len(b.backend.soc.calls)
    with pytest.raises(RuntimeError, match=r"board busy: job %s \(engine, ref 'run7'\).*running" % job.id):
        make_prog(soccfg, reps=5, loop=2).acquire(soc, progress=False)
    with pytest.raises(RuntimeError, match='board busy'):
        soc.tproc.stop()
    assert soc.get_cfg()['board'] == 'ZCU216' and soc.us2cycles(1.0) > 0
    assert soc.freq2reg(100, gen_ch=0) == QickConfig(soc.get_cfg()).freq2reg(100, gen_ch=0)
    assert b.backend.soc.calls[n:] == []            # nothing reached the board
    assert job.wait(20)['outcome'] == 'complete'
    assert np.array_equal(job.result(p)[0], c.submit(p).result(p)[0])

    # and during an image load
    real, entered, go = b.backend._factory, threading.Event(), threading.Event()

    def slow(bitfile, download):
        entered.set()
        go.wait(10)
        return real(bitfile, download)
    monkeypatch.setattr(b.backend, '_factory', slow)
    t = threading.Thread(target=lambda: c.load_image('fake-b'))
    t.start()
    assert entered.wait(10)
    with pytest.raises(RuntimeError, match='image load.*in progress'):
        soc.start_src('internal')
    assert soc.get_cfg()['board'] == 'ZCU216'
    go.set()
    t.join(20)
    with pytest.raises(RuntimeError, match="replaced; now image 'fake-b' is loaded"):
        soc.start_src('internal')


def test_never_both_under_load(make):
    """Hammer the board from both sides; a job and a Pyro session never overlap and no data is wrong."""
    b = make()
    jobs, overlap = b.srv.jobs, []
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            with jobs.lock:
                if jobs.foreign is not None and (jobs.running is not None or jobs.loading or jobs.queue):
                    overlap.append(1)
            time.sleep(0.0005)
    counts = {'pyro': 0, 'pyro_busy': 0, 'job': 0, 'job_busy': 0}
    bad = []

    def pyro_side():
        ref = None
        while not stop.is_set():
            soc, soccfg = b.proxy()
            try:
                r = make_prog(soccfg, reps=20, loop=4).acquire(soc, progress=False)[0]
                ref = r if ref is None else ref
                if not np.array_equal(r, ref):
                    bad.append('pyro')
                counts['pyro'] += 1
            except RuntimeError as e:
                if 'board busy' not in str(e):
                    bad.append(str(e))
                counts['pyro_busy'] += 1
            soc._pyroRelease()
            time.sleep(0.01)

    def job_side():
        c = b.client()
        p = make_prog(c.get_config(), reps=20, loop=4)
        ref = None
        while not stop.is_set():
            try:
                r = c.submit(p).result(p)[0]
                ref = r if ref is None else ref
                if not np.array_equal(r, ref):
                    bad.append('job')
                counts['job'] += 1
            except BoardError as e:
                if e.code != 'board_in_use':
                    bad.append(str(e))
                counts['job_busy'] += 1
            time.sleep(0.01)
    ts = [threading.Thread(target=f) for f in (watch, pyro_side, job_side)]
    for t in ts:
        t.start()
    time.sleep(6)
    stop.set()
    for t in ts:
        t.join(20)
    assert not overlap and not bad
    assert min(counts['pyro'], counts['job']) > 3 and counts['pyro_busy'] + counts['job_busy'] > 0, counts


# --- when a session ends --------------------------------------------------------------

def test_idle_time_ends_session(make):
    b = make(pyro_idle_s=0.6)
    soc, _ = b.proxy()
    soc.set_nyquist(0, 1)
    t0 = time.monotonic()
    free(b)
    assert 0.5 < time.monotonic() - t0 < 3
    soc.set_nyquist(0, 1)                   # the connection is still good: a new session
    assert session(b) is not None
    for _ in range(8):
        time.sleep(0.2)
        soc.get_cfg()                       # static calls do not keep it
        if session(b) is None:
            break
    assert session(b) is None


def test_session_kept_while_readout_runs(make):
    b = make(pyro_idle_s=0.4, inject={'shot_rate': 100})
    soc, soccfg = b.proxy()
    prog = make_prog(soccfg, reps=100, loop=2)          # 200 shots, 2 s
    prog.config_all(soc)
    soc.clear_tproc_counter(1)
    prog.config_bufs(soc)
    soc.prepare_round()
    soc.start_readout(200, counter_addr=1, ch_list=[0], reads_per_shot=[1])
    c = b.client()
    t0 = time.monotonic()
    while time.monotonic() - t0 < 1.5:
        assert session(b) is not None
        with pytest.raises(BoardError) as e:
            c.load_image('fake-b')
        assert 'its readout is running' in str(e.value)
        time.sleep(0.1)
    free(b)                                              # readout finished, then idle
    assert time.monotonic() - t0 > 1.9
    got = 0
    while got < 200:
        got += sum(n for n, _ in soc.poll_data())        # the data is still there
    assert got == 200


def test_disconnect_does_not_end_a_running_readout(make):
    b = make(inject={'shot_rate': 100})
    soc, soccfg = b.proxy()
    make_prog(soccfg, reps=5, loop=2).config_all(soc)
    soc.start_readout(100, counter_addr=1, ch_list=[0], reads_per_shot=[1])         # 1 s
    soc._pyroRelease()
    t0 = time.monotonic()
    while b.front._readout_running():
        assert session(b) is not None
        time.sleep(0.02)
    assert time.monotonic() - t0 > 0.7
    free(b)                             # finished and nobody connected: free without the 30 s idle time
    assert time.monotonic() - t0 < 5


def test_client_gone_with_readout_running(make):
    """A client killed in the middle of acquire(), waiting for data that will not come: the board is freed."""
    b = make(pyro_idle_s=1.0, inject={'shot_rate': 1})
    script = '''
import sys
sys.path.insert(0, %r)
from qick.pyro import make_proxy
from test_boardserver import make_prog
soc, soccfg = make_proxy("127.0.0.1", %d, %r, remote_traceback=False)
make_prog(soccfg, reps=1000, loop=4).acquire(soc, progress=False)
''' % (os.path.join(REPO, 'slab', 'tests'), b.front.ns_port, b.name)
    p = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(lambda: session(b) is not None and session(b).call == 'poll_data', 30)
        time.sleep(1.5)
        assert session(b) is not None and b.front._readout_running()
    finally:
        p.send_signal(signal.SIGKILL)
        p.wait()
    free(b)
    assert not b.front._readout_running()
    c = b.client()
    q = make_prog(c.get_config(), reps=5, loop=2)
    assert c.submit(q, fake={'shot_rate': 1e5}).wait(10)['outcome'] == 'complete'


def test_interrupted_client_can_start_again(make):
    """Ctrl-C in acquire() leaves a readout running and a poll_data waiting on the board; the next acquire() from the
    same client ends both, as QickSoc.start_readout does (which would deadlock inside the hardware lock)."""
    b = make()
    soc, soccfg = b.proxy()
    make_prog(soccfg, reps=5, loop=2).config_all(soc)
    soc.start_readout(1000, counter_addr=1, ch_list=[0], reads_per_shot=[1])
    soc.stop_tproc()                    # the shots never come
    left = []
    t = threading.Thread(target=lambda: left.append(soc.poll_data()), daemon=True)
    t.start()
    wait_for(lambda: session(b).call == 'poll_data')
    assert b.front._readout_running()
    soc2, _ = b.proxy()
    p2 = make_prog(soccfg, reps=40, loop=4)
    assert p2.acquire(soc2, progress=False)[0].shape == (1, 4, 2)
    t.join(5)
    assert not t.is_alive() and sum(n for n, _ in left[0]) < 1000


def test_program_of_somebody_else_is_not_started(make):
    b = make(pyro_idle_s=0.4)
    soc, soccfg = b.proxy()
    prog = make_prog(soccfg, reps=5, loop=2)
    prog.config_all(soc)
    soc.start_tproc()
    free(b)
    soc.start_tproc()                   # nobody else used the board: fine
    free(b)
    c = b.client()
    q = make_prog(c.get_config(), reps=5, loop=2)
    assert c.submit(q).wait(10)['outcome'] == 'complete'
    for call in (soc.start_tproc, soc.tproc.start, lambda: soc.start_readout(10, ch_list=[0])):
        with pytest.raises(RuntimeError, match='no longer yours: a board server client'):
            call()
    assert prog.acquire(soc, progress=False)[0].shape == (1, 2, 2)      # loads it again


class Relay:
    """TCP relay whose connections come from another loopback address: a client on another machine."""
    def __init__(self, port, source):
        self.ls = socket.create_server(('127.0.0.1', 0))
        self.port = self.ls.getsockname()[1]
        self.target, self.source = port, source
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                a, _ = self.ls.accept()
            except OSError:
                return
            z = socket.create_connection(('127.0.0.1', self.target), source_address=(self.source, 0))
            for x, y in ((a, z), (z, a)):
                threading.Thread(target=self._pipe, args=(x, y), daemon=True).start()

    @staticmethod
    def _pipe(x, y):
        try:
            while True:
                d = x.recv(65536)
                if not d:
                    break
                y.sendall(d)
        except OSError:
            pass
        for s in (x, y):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


@pytest.mark.parametrize('share', [False, True])
def test_second_pyro_client(make, share):
    b = make(pyro_share=share)
    uri = Pyro4.URI(b.front.uri)
    relay = Relay(uri.port, '127.0.0.3')
    other = Pyro4.Proxy('PYRO:%s@127.0.0.1:%d' % (uri.object, relay.port))
    soc, _ = b.proxy()
    soc.set_nyquist(0, 1)
    assert other.get_cfg()['board'] == 'ZCU216'
    if share:
        other.set_nyquist(0, 1)
        assert session(b).addrs == {'127.0.0.1', '127.0.0.3'}
        soc._pyroRelease()
        time.sleep(0.3)
        assert session(b) is not None           # the other one is still connected
        other._pyroRelease()
        free(b)
    else:
        with pytest.raises(RuntimeError, match='in use through Pyro by 127.0.0.1:'):
            other.set_nyquist(0, 1)
        soc._pyroRelease()
        free(b)
        other.set_nyquist(0, 1)
        assert session(b).peer.startswith('127.0.0.3:')
    relay.ls.close()


# --- images ----------------------------------------------------------------------------

def test_new_image_new_object(make):
    b = make()
    soc, soccfg = b.proxy()
    tproc, streamer = soc.tproc, soc.streamer
    tproc.get_status()
    streamer.data_available()
    before = Pyro4.Proxy(b.front.uri)           # looked up before the load, connects after it
    old = b.backend.soc
    proxies = (soc, tproc, streamer)
    with pytest.raises(BoardError) as e:        # still connected: the board is theirs
        b.client().load_image('fake-b')
    assert e.value.code == 'board_in_use'
    b.front.idle_s = 0.1
    free(b)
    b.front.idle_s = 30.0
    b.client().load_image('fake-b')
    n = len(old.calls)
    t0 = time.monotonic()
    for call in (soc.get_cfg, soc.start_tproc, tproc.stop, tproc.get_status, streamer.stop_readout):
        with pytest.raises(RuntimeError, match="replaced; now image 'fake-b' is loaded.*make_proxy"):
            call()
    with pytest.raises(RuntimeError, match='replaced'):
        soc.tproc
    with pytest.raises(Pyro4.errors.CommunicationError, match="rejected: .*replaced; now image 'fake-b'"):
        before.get_cfg()
    for p in proxies:                           # reconnecting does not help either
        p._pyroRelease()
    with pytest.raises(Pyro4.errors.CommunicationError, match='replaced'):
        soc.start_tproc()
    assert time.monotonic() - t0 < 3 and len(old.calls) == n
    assert session(b) is None
    registered(b)
    soc, soccfg = b.proxy()
    assert soccfg['readouts'][0]['avg_maxlen'] == 1024
    assert make_prog(soccfg, reps=50, loop=4).acquire(soc, progress=False)[0].shape == (1, 4, 2)
    assert b.backend.soc.calls.count('load_bin_program') == 1


def add_image(b, name, **cfg):
    bit, hwh = fake_image_files('fake-a')
    doc = json.loads(hwh.decode())
    doc['fake_soccfg'].update(cfg)
    if 'tprocs' in cfg and cfg['tprocs'] is None:
        for k in ('tprocs', 'gens', 'readouts'):
            doc['fake_soccfg'].pop(k)
    b.images.add_bytes(name, bit + name.encode(), json.dumps(doc).encode(), added_by='test')


def test_images_without_a_stock_soc(make, monkeypatch):
    b = make()
    add_image(b, 'q2-image', tprocs=None, qick2={'name': 'x', 'uid': 1})
    add_image(b, 'no-tproc', tprocs=None)
    c = b.client()
    for name, why in (('q2-image', "image 'q2-image' is loaded: a QICK II image"),
                      ('no-tproc', "image 'no-tproc' is loaded: it has no tProc")):
        c.load_image(name)
        registered(b)
        with pytest.raises(Pyro4.errors.CommunicationError, match=why):
            b.proxy()
        assert 'tproc' in c.get_state() and b.client().welcome['capabilities']['tproc_revision'] is None
    # a load that fails
    def broken(bitfile, download):
        raise RuntimeError('no such clock')
    with monkeypatch.context() as m:
        m.setattr(b.backend, '_factory', broken)
        with pytest.raises(BoardError):
            c.load_image('fake-b')
    registered(b)
    with pytest.raises(Pyro4.errors.CommunicationError, match="loading 'fake-b' failed: RuntimeError: no such clock"):
        b.proxy()
    c.load_image('fake-a')
    registered(b)
    assert b.proxy()[1]['board'] == 'ZCU216'


# --- the requests of the serving round: run, call, restart, other image kinds, RISC-Q ---

QICK2_ENTRIES = {
    'measure': {'cmd': ['{python}', '-c', 'import os, sys; open(os.path.join(sys.argv[1], "r.json"), "w").write("[1]")',
                        '{out}'], 'timeout_s': 30, 'outputs': ['*.json']},
    'wait': {'cmd': ['{python}', '-c', 'import time; time.sleep(60)'], 'timeout_s': 60}}


def add_qick2(b, name='q2'):
    bit, hwh = _fake_pair(tag=name)
    b.images.add_bytes(name, bit, hwh, added_by='test', kind='qick2', entries=QICK2_ENTRIES)


def test_stock_image_then_qick2_and_back(make, tmp_path):
    """A day on a shared board: old scripts on the stock image, a QICK II image with its own programs, the stock image."""
    b = make(run_dir=str(tmp_path / 'runs'))
    add_qick2(b)
    c = b.client(label='engine')
    for _ in range(2):
        registered(b)
        soc, soccfg = b.proxy()
        assert make_prog(soccfg, reps=20, loop=4).acquire(soc, progress=False)[0].shape == (1, 4, 2)
        with pytest.raises(BoardError) as e:
            c.load_image('q2', force=True)
        assert e.value.code == 'board_in_use'
        soc._pyroRelease()
        free(b)
        assert c.load_image('q2')['kind'] == 'qick2'
        assert b.backend.soc is None and b.backend.overlay is not None
        registered(b)
        # the front refuses, with the reason; the board server serves the image
        with pytest.raises(Pyro4.errors.CommunicationError, match="image 'q2' is loaded: a QICK II image"):
            b.proxy()
        with pytest.raises(Pyro4.errors.CommunicationError, match="replaced; now image 'q2' is loaded"):
            soc.start_src('internal')
        assert c.get_state()['fabric_only'] is True and c.status()['pyro']['session'] is None
        r = c.run('measure')
        assert r['returncode'] == 0 and json.loads(r['files']['r.json']) == [1]
        assert c.status()['pyro']['name_state'] == 'registered'
        assert c.load_image('fake-a')['kind'] == 'tproc'
    registered(b)
    soc, soccfg = b.proxy()
    assert make_prog(soccfg, reps=20, loop=4).acquire(soc, progress=False)[0].shape == (1, 4, 2)


def test_pyro_told_what_has_the_board(make, monkeypatch, tmp_path):
    b = make(run_dir=str(tmp_path / 'runs'))
    _run_image(b)
    c, other = b.client(label='engine'), b.client(label='other')
    c.load_image('runimg')
    registered(b)
    soc, soccfg = b.proxy()
    th = threading.Thread(target=lambda: c.run('sleep'))
    th.start()
    wait_for(lambda: b.srv.active_run is not None and b.srv.active_run['pid'] is not None)
    rid = b.srv.active_run['run']
    with pytest.raises(RuntimeError, match=r'board busy: .*run %s \(entry sleep of image runimg\) by engine' % rid) as e:
        soc.start_src('internal')
    assert 'image load' not in str(e.value)
    assert soc.get_cfg()['board'] == 'ZCU216'
    other.request('cancel', job=rid)
    th.join(20)
    wait_for(lambda: not b.srv.jobs.loading)

    entered, go = threading.Event(), threading.Event()
    real = FakeSoc.start_src

    def slow(self, src):
        entered.set()
        go.wait(10)
        return real(self, src)
    with monkeypatch.context() as m:
        m.setattr(FakeSoc, 'start_src', slow)
        th = threading.Thread(target=lambda: c.call('start_src', 'internal'))
        th.start()
        assert entered.wait(10)
        with pytest.raises(RuntimeError, match=r'board busy: .*call soc\.start_src by engine'):
            soc.stop_tproc()
        go.set()
        th.join(10)
    wait_for(lambda: not b.srv.jobs.loading)
    assert make_prog(soccfg, reps=5, loop=2).acquire(soc, progress=False)[0].shape == (1, 2, 2)


def test_run_call_and_restart_refused_during_session(make, tmp_path):
    b = make(run_dir=str(tmp_path / 'runs'))
    b.srv.can_restart = True
    _run_image(b)
    c = b.client()
    c.load_image('runimg')
    registered(b)
    soc, soccfg = b.proxy()
    prog = make_prog(soccfg, reps=5, loop=2)
    prog.acquire(soc, progress=False)
    assert session(b) is not None
    n = len(b.backend.soc.calls)
    for what in (lambda: c.run('hello'), lambda: c.call('stop_tproc'), lambda: c.call('get_tproc_counter', 1),
                 lambda: c.call('poll_data'), lambda: c.call('get_accumulated', 0, 0, 2),
                 lambda: c.restart_server(force=True)):
        with pytest.raises(BoardError) as e:
            what()
        assert e.value.code == 'board_in_use' and e.value.header['pyro']['last_call']
    assert b.backend.soc.calls[n:] == [] and not b.srv.restart_requested.is_set()
    assert c.call('get_cfg')['board'] == 'ZCU216'
    assert c.status()['calls'] == {'read': 1, 'change': 0, 'refused': 4, 'failed': 0}
    soc._pyroRelease()
    free(b)
    # a run or a changing call may leave another program in the tProc
    c.call('stop_tproc')
    with pytest.raises(RuntimeError, match='no longer yours: a board server client'):
        soc.start_tproc()
    soc._pyroRelease()
    free(b)
    assert c.run('hello')['returncode'] == 0


def test_readout_through_call_with_the_front_on(make):
    """`call` start_readout and poll_data, with the readout thread taking the hardware lock: neither may wait for the
    other, also when a readout still running (200 s) is replaced."""
    b = make(inject={'shot_rate': 5})
    c = b.client()
    p = make_prog(c.get_config(), reps=5, loop=2)
    p.config_all(b.backend.soc, load_mem=True)
    c.call('start_readout', 1000, counter_addr=1, ch_list=[0], reads_per_shot=[1])
    done = []
    th = threading.Thread(target=lambda: done.append(
        (c.call('start_readout', 10, counter_addr=1, ch_list=[0], reads_per_shot=[1]),
         c.call('poll_data'))), daemon=True)
    th.start()
    th.join(15)
    assert len(done) == 1 and sum(n for n, _ in done[0][1]) == 10


def test_riscq_mode_refuses_pyro_clients(make, monkeypatch):
    from test_riscq_switch import FakeChild
    b = make()
    b.srv.riscq_cfg = RQ.riscq_config({'bits': '/nonexistent'}, 'x')
    b.srv._child_factory = FakeChild
    soc, _ = b.proxy()
    b.srv.jobs.begin_exclusive(False)
    try:
        b.srv._switch_to_riscq('bundle1', 'test')
    finally:
        b.srv.jobs.end_exclusive()
    registered(b)
    with pytest.raises(Pyro4.errors.CommunicationError, match='no QICK image is loaded .board handed to RISC-Q bundle bundle1'):
        b.proxy()
    with pytest.raises(RuntimeError, match='has been replaced'):
        soc.stop_tproc()


def test_pyro_name_not_also_registered_by_the_server(make):
    with pytest.raises(ValueError, match='is also a name'):
        make(pyro_name='board1', name='board1', ns={'host': '127.0.0.1', 'qick_uri': 'PYRO:x@h:1'})


def test_no_image_at_start(make):
    b = make(load=None)
    with pytest.raises(Pyro4.errors.CommunicationError, match='no image is loaded: load one'):
        b.proxy()


def test_rfbox_methods_and_errors(make):
    b = make(load='fake-rf')
    soc, _ = b.proxy()
    assert soc.rfbox_get()['adc_ports']
    r = soc.rfbox_set([{'ro': 0, 'adc_att': 21}])
    assert r['ok'], r
    with pytest.raises(ValueError):
        soc.rfbox_filter_resolve('no such filter')
    soc._pyroRelease()
    free(b)
    assert b.client().rf_get()['adc_att']['20'] == 21


def test_exception_in_readout_reaches_client(make):
    b = make(inject={'exception_at_shot': 10})
    soc, soccfg = b.proxy()
    with pytest.raises(RuntimeError, match='exception in readout loop'):
        make_prog(soccfg, reps=5000, loop=4).acquire(soc, progress=False)


# --- the name server ----------------------------------------------------------------------

def test_name_server_down_at_start_and_restarted(make):
    port = free_port()
    b = make(wait=False, ns_port=port)
    c = b.client()
    p = make_prog(c.get_config(), reps=5, loop=2)
    assert c.submit(p).wait(10)['outcome'] == 'complete'
    wait_for(lambda: 'not reachable' in c.status()['pyro']['name_state'])
    n = NameServer(port)
    try:
        registered(b)
        soc, soccfg = b.proxy()
        assert make_prog(soccfg, reps=5, loop=2).acquire(soc, progress=False)[0].shape == (1, 2, 2)
        n.stop()
        wait_for(lambda: 'not reachable' in c.status()['pyro']['name_state'])
        assert soc.get_cfg()['board'] == 'ZCU216'       # clients that have the object do not need it
        n.start()                                       # empty: it kept nothing
        registered(b)
        b.proxy()
        # somebody else takes the name later: no fight
        with Pyro4.Proxy('PYRO:Pyro.NameServer@127.0.0.1:%d' % port) as x:
            x.register(b.name, 'PYRO:other@127.0.0.1:1')
            wait_for(lambda: 'taken over' in b.front.ns_state)
            time.sleep(0.5)
            assert str(x.lookup(b.name)) == 'PYRO:other@127.0.0.1:1'
    finally:
        n.stop()


def test_leftover_name_replaced_and_removed_at_stop(make, ns):
    with Pyro4.Proxy('PYRO:Pyro.NameServer@127.0.0.1:%d' % ns.port) as x:
        x.register('Leftover', 'PYRO:old@127.0.0.1:1')
        b = make(pyro_name='Leftover')
        assert str(x.lookup('Leftover')) == b.front.uri
        b.srv.stop()
        with pytest.raises(Pyro4.errors.NamingError):
            x.lookup('Leftover')


# --- configuration --------------------------------------------------------------------------

def test_settings_checked(make):
    for bad in ({'pyro_host': '0.0.0.0'}, {'pyro_idle_s': 0}, {'pyro_iface': 'eth0'}):
        with pytest.raises(ValueError):
            make(wait=False, **bad)


def test_listens_on_one_address(make):
    b = make(pyro_host=None, pyro_iface='lo')
    assert b.front.daemon.sock.getsockname()[0] == '127.0.0.1'
    with pytest.raises(OSError):
        socket.create_connection(('127.0.0.2', b.front.daemon.sock.getsockname()[1]), timeout=1)


def test_interface_not_there_yet(make):
    b = make(wait=False, pyro_host=None, pyro_iface='no-such-interface')
    assert b.client().get_config()['board'] == 'ZCU216'
    assert b.client().status()['pyro']['listening'] is None
    b.srv.cfg['pyro_iface'] = 'lo'
    registered(b)
    b.proxy()


def test_fake_soc_has_every_quicksoc_method():
    """Pyro shows the class's methods, so the fake must have the real ones (read from the source: qick.py needs pynq)."""
    tree = ast.parse(open(os.path.join(REPO, 'qick_lib', 'qick', 'qick.py')).read())
    cls = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'QickSoc'][0]
    names = [f.name for f in cls.body if isinstance(f, ast.FunctionDef) and not f.name.startswith('_')]
    assert len(names) > 40
    assert [n for n in names if not hasattr(FakeSoc, n)] == []


def _cli(tmp_path, *args):
    return [sys.executable, '-m', 'qick.boardserver', '--fake', '--insecure-fake', '--host', '127.0.0.1', '--port', '0',
            '--image-dir', str(tmp_path / 'img'), '--lock-file', str(tmp_path / 'lock')] + list(args)


def test_command_line(tmp_path, ns):
    p = subprocess.Popen(_cli(tmp_path, '--pyro-name', 'FromCli', '--pyro-ns-host', '127.0.0.1', '--pyro-ns-port',
                              str(ns.port), '--pyro-host', '127.0.0.1'), stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    try:
        assert 'ready' in p.stdout.readline()

        def up():
            try:
                return make_proxy('127.0.0.1', ns.port, 'FromCli', remote_traceback=False)
            except Pyro4.errors.PyroError:
                return None
        wait_for(up, 20)
        soc, soccfg = up()
        assert make_prog(soccfg, reps=5, loop=2).acquire(soc, progress=False)[0].shape == (1, 2, 2)
    finally:
        p.send_signal(signal.SIGTERM)
        assert p.wait(30) == 0


def test_pyro4_only_imported_when_on(tmp_path):
    """Off: the server never imports Pyro4. On without Pyro4 installed: it refuses to start, with the reason."""
    block = ('import sys; sys.modules["Pyro4"] = None; '
             'from qick.boardserver.__main__ import main; main(sys.argv[1:])')
    base = _cli(tmp_path)[3:]
    p = subprocess.Popen([sys.executable, '-c', block] + base, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True)
    try:
        assert 'ready' in p.stdout.readline()
    finally:
        p.send_signal(signal.SIGTERM)
        assert p.wait(30) == 0
    r = subprocess.run([sys.executable, '-c', block] + base + ['--pyro-name', 'N'], capture_output=True, text=True,
                       timeout=30)
    assert r.returncode != 0 and 'needs Pyro4' in r.stderr
