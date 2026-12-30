"""Off-board tests of the board server's riscq personality (qick.boardserver.riscq, lab change).

Fakes: the QickSoc layer (FakeBackend, as in test_boardserver.py), the RISC-Q child
(FakeChild, or a stand-in `riscq.board.server` script run as a real subprocess), and
the name server (FakeRegistry, or a fake Pyro4 module). Nothing here says anything
about RISC-Q on a board.

Run:  PYTHONPATH=qick_lib .venv/bin/python -m pytest slab/tests/test_riscq_switch.py
"""
import os
import signal
import socket
import sys
import textwrap
import time
import types

import pytest

from qick.boardserver import riscq as RQ
from qick.boardserver.backend import FakeBackend, fake_image_files, FAKE_VARIANTS
from qick.boardserver.client import BoardClient, BoardError
from qick.boardserver.images import ImageStore
from qick.boardserver.server import BoardServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
TOKEN = b'riscq-test-token'


# --- fakes ---------------------------------------------------------------------

class FakeRegistry(RQ.NameRegistry):
    """Records every call; the name server itself is out of reach (no start/stop/restart exists)."""
    configured = True

    def __init__(self):
        self.calls = []
        self.entries = {}
        self.fail = False

    def register(self, name, uri, metadata=None):
        self.calls.append(('register', name, uri))
        if self.fail:
            raise ConnectionError('name server unreachable')
        self.entries[name] = uri

    def remove(self, name):
        self.calls.append(('remove', name))
        if self.fail:
            raise ConnectionError('name server unreachable')
        return 1 if self.entries.pop(name, None) else 0

    def describe(self):
        return {'fake': True}


class FakeChild:
    made = []
    fail_start = None        # exception to raise from start()

    def __init__(self, cfg, bundle):
        self.cfg, self.bundle = cfg, bundle
        self.started = self.stopped = False
        self.alive_flag = False
        self.returncode = None
        self.output = ['fake riscq output']
        self.pid = 4242 + len(FakeChild.made)
        FakeChild.made.append(self)

    def start(self):
        self.started = True
        if FakeChild.fail_start is not None:
            raise FakeChild.fail_start
        self.alive_flag = True

    def health(self):
        return {'ok': self.alive_flag, 'alive': self.alive_flag, 'returncode': self.returncode,
                'port_open': self.alive_flag}

    def crash(self, code=-11):
        self.alive_flag, self.returncode = False, code

    def stop(self):
        self.stopped = True
        was = self.alive_flag
        self.alive_flag = False
        return {'stopped': 'terminated' if was else 'had exited', 'returncode': self.returncode}

    def describe(self):
        return {'pid': self.pid, 'bundle': self.bundle}


@pytest.fixture(autouse=True)
def _reset_fakes():
    FakeChild.made = []
    FakeChild.fail_start = None
    yield


def make_bundle(bits, name='pt14'):
    d = os.path.join(bits, name)
    os.makedirs(d, exist_ok=True)
    for f in ('top.xsa', 'params.json'):
        with open(os.path.join(d, f), 'w') as fh:
            fh.write('{}')
    return name


class Board:
    def __init__(self, tmp_path, load='fake-rf', riscq=True, registry=None, child_factory=FakeChild, cfg=None):
        d = str(tmp_path)
        self.bits = os.path.join(d, 'riscq-bits')
        make_bundle(self.bits, 'pt14')
        make_bundle(self.bits, 'pt2')
        self.images = ImageStore(os.path.join(d, 'images'))
        for v in FAKE_VARIANTS:
            self.images.add_bytes(v, *fake_image_files(v), added_by='test')
        self.backend = FakeBackend()
        self.registry = registry if registry is not None else FakeRegistry()
        c = {'host': '127.0.0.1', 'port': 0, 'lock_file': os.path.join(d, 'board.lock'), 'auth_fail_delay_s': 0.0,
             'name': 'bf1', 'ns': {'qick_uri': 'PYRO:qick@10.0.0.5:9090', 'advertise_host': '10.0.0.5'}}
        if riscq:
            c['riscq'] = {'bits': self.bits, 'health_period_s': 0.05}
        c.update(cfg or {})
        self.srv = BoardServer(self.backend, self.images, c, tokens=[('run', TOKEN)], registry=self.registry,
                               child_factory=child_factory)
        self.srv.start()
        if load:
            self.srv.load_at_start(load)
        self.clients = []

    def client(self, label='test'):
        c = BoardClient('127.0.0.1', self.srv.address[1], token=TOKEN, label=label)
        self.clients.append(c)
        return c

    def close(self):
        for c in self.clients:
            try:
                c.abort()
            except Exception:
                pass
        self.srv.stop()


@pytest.fixture
def board(tmp_path):
    b = Board(tmp_path)
    yield b
    b.close()


def _amp_on(c):
    assert c.rf_set([{'ro': 0, 'adc_att': 20}, {'ro': 0, 'amp': True, 'att': 10}], settle_s=0)['ok']


def _wait(pred, timeout=5.0):
    t = time.monotonic() + timeout
    while time.monotonic() < t:
        if pred():
            return True
        time.sleep(0.02)
    return False


# --- the switch -----------------------------------------------------------------

def test_default_unchanged_without_riscq(tmp_path):
    b = Board(tmp_path, riscq=False, registry=RQ.NameRegistry())
    try:
        c = b.client()
        assert c.get_state()['capabilities']['personalities'] == ['qick']
        with pytest.raises(BoardError) as e:
            c.load_image(kind='riscq', bundle='pt14')
        assert e.value.code == 'unsupported'
        p = c.personality()
        assert p['kind'] == 'qick' and p['image'] == 'fake-rf' and p['name_server'] is None
    finally:
        b.close()


def test_switch_and_back(board):
    c = board.client('eng')
    reg, hw = board.registry, board.backend.rf_hardware
    assert reg.entries == {'bf1': 'PYRO:qick@10.0.0.5:9090'}
    p0 = c.personality()
    assert (p0['kind'], p0['state'], p0['image']) == ('qick', 'running', 'fake-rf')
    _amp_on(c)
    assert hw.amp[4] is True

    rec = c.load_image(kind='riscq', bundle='pt14')
    assert rec['release']['rf_before']['ok']                      # RF safe-before ran and read back
    assert hw.amp[4] is False
    assert board.backend.soc is None                              # QickSoc dropped
    child = FakeChild.made[-1]
    assert child.started and child.bundle == 'pt14' and child.cfg['bits'] == board.bits
    p = rec['personality']
    assert (p['kind'], p['state'], p['bundle']) == ('riscq', 'running', 'pt14') and p['since'] >= p0['since']
    assert p['uri'] == 'PYRO:riscq.board@10.0.0.5:9091'
    assert reg.entries == {'riscq.bf1': 'PYRO:riscq.board@10.0.0.5:9091'}   # QICK entry gone, RISC-Q entry in
    assert c.current_image()['state'] == 'released'
    assert c.ensure_personality('riscq', bundle='pt14') is None    # no change: no switch

    rec = c.load_image('fake-rf')
    assert child.stopped
    assert rec['riscq_stopped']['stopped'] == 'terminated'
    assert rec['reset']['rf']['after']['ok']                      # RF safe-after on the way back
    assert rec['personality']['kind'] == 'qick' and rec['personality']['image'] == 'fake-rf'
    assert reg.entries == {'bf1': 'PYRO:qick@10.0.0.5:9090'}
    assert c.ensure_personality('qick', image='fake-rf') is None
    d = c.submit(_prog(c)).wait(10)
    assert d['outcome'] == 'complete'


def _prog(c):
    from qick.asm_v2 import AveragerProgramV2

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=0, nqz=1)
            self.declare_readout(ch=0, length=0.5)
            self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)
            self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

        def _body(self, cfg):
            self.send_readoutconfig(ch=0, name='ro', t=0)
            self.pulse(ch=0, name='p', t=0)
            self.trigger(ros=[0], t=0.2)
    return P(c.get_config(), reps=5, final_delay=1.0, cfg={})


def test_qick_requests_refused_in_riscq_mode(board):
    c = board.client('eng')
    soccfg = c.get_config()
    c.load_image(kind='riscq', bundle='pt14')
    for call in (lambda: c.request('get_config'), lambda: c.rf_get(),
                 lambda: c.rf_set([{'ro': 0, 'amp': True}], settle_s=0),
                 lambda: c.request('submit', run={'mode': 'acc'})):
        with pytest.raises(BoardError) as e:
            call()
        assert e.value.code == 'riscq_mode'
        assert 'RISC-Q' in str(e.value) and 'kind="qick"' in str(e.value)
    # read-only requests still work and say where the board is
    st = c.get_state()
    assert st['personality']['kind'] == 'riscq' and st['image_loaded'] is False
    assert c.status()['personality']['bundle'] == 'pt14'
    del soccfg


def test_switch_between_bundles(board):
    c = board.client()
    c.load_image(kind='riscq', bundle='pt14')
    first = FakeChild.made[-1]
    p1 = c.personality()
    time.sleep(0.01)
    c.ensure_personality('riscq', bundle='pt2')
    assert first.stopped and FakeChild.made[-1].bundle == 'pt2'
    p2 = c.personality()
    assert p2['bundle'] == 'pt2' and p2['since'] > p1['since']


def test_bad_bundle_changes_nothing(board):
    c = board.client()
    for bad in ('nope', '../images', None):
        with pytest.raises(BoardError) as e:
            c.load_image(kind='riscq', bundle=bad)
        assert e.value.code == 'bad_bundle'
    assert board.backend.soc is not None and c.personality()['kind'] == 'qick' and FakeChild.made == []


def test_rf_safe_failure_refuses_switch(board):
    c = board.client()
    _amp_on(c)
    hw = board.backend.rf_hardware
    hw.stuck.add(('adc', 2))
    with pytest.raises(BoardError) as e:
        c.load_image(kind='riscq', bundle='pt14')
    assert e.value.code == 'rf_safe_failed'
    assert FakeChild.made == [] and board.backend.soc is not None
    p = c.personality()
    assert (p['kind'], p['state'], p['image']) == ('qick', 'running', 'fake-rf')
    assert board.registry.entries == {'bf1': 'PYRO:qick@10.0.0.5:9090'}
    hw.stuck.clear()
    assert c.load_image(kind='riscq', bundle='pt14')['personality']['state'] == 'running'


def test_child_start_failure_is_recoverable(board):
    c = board.client()
    FakeChild.fail_start = RQ.RiscqError('exited with code 1 before it was ready', ['Traceback', 'CMA too small'])
    with pytest.raises(BoardError) as e:
        c.load_image(kind='riscq', bundle='pt14')
    assert e.value.code == 'riscq_start_failed' and 'CMA too small' in e.value.header['output']
    assert FakeChild.made[-1].stopped
    p = c.personality()
    assert (p['kind'], p['state'], p['bundle']) == ('riscq', 'failed', 'pt14') and 'exited' in p['error']
    assert board.registry.entries == {}                           # neither name registered
    with pytest.raises(BoardError) as e:
        c.rf_get()
    assert e.value.code == 'riscq_mode'                           # still refused: FPGA state unknown
    FakeChild.fail_start = None
    rec = c.load_image('fake-rf')                                  # documented recovery
    assert rec['personality']['state'] == 'running' and rec['reset']['rf']['after']['ok']
    assert board.registry.entries == {'bf1': 'PYRO:qick@10.0.0.5:9090'}


def test_qick_load_failure_on_the_way_back(board, monkeypatch):
    c = board.client()
    c.load_image(kind='riscq', bundle='pt14')
    real = board.backend._factory

    def broken(bit, download):
        raise RuntimeError('overlay download failed')
    monkeypatch.setattr(board.backend, '_factory', broken)
    with pytest.raises(BoardError) as e:
        c.load_image('fake-rf')
    assert e.value.code == 'image_load_failed'
    p = c.personality()
    assert (p['kind'], p['state']) == ('qick', 'failed') and FakeChild.made[-1].stopped
    monkeypatch.setattr(board.backend, '_factory', real)
    assert c.load_image('fake-rf')['personality']['state'] == 'running'


def test_child_crash_detected(board):
    c = board.client()
    c.load_image(kind='riscq', bundle='pt14')
    FakeChild.made[-1].crash(-9)
    assert _wait(lambda: c.personality()['state'] == 'failed')
    p = c.personality()
    assert p['kind'] == 'riscq' and 'code -9' in p['error']
    assert 'riscq.bf1' not in board.registry.entries
    assert len(FakeChild.made) == 1                                # never restarted on its own
    assert c.load_image('fake-rf')['personality']['state'] == 'running'


def test_name_server_failure_not_fatal_and_never_restarted(tmp_path):
    reg = FakeRegistry()
    b = Board(tmp_path, registry=reg)
    try:
        c = b.client()
        reg.fail = True
        assert c.load_image(kind='riscq', bundle='pt14')['personality']['state'] == 'running'
        log = c.personality()['ns_log']
        assert log and not log[-1]['ok'] and 'unreachable' in log[-1]['error']
        reg.fail = False
        c.load_image('fake-a')
    finally:
        b.close()
    assert {call[0] for call in reg.calls} <= {'register', 'remove'}


def test_server_stop_stops_child(tmp_path):
    b = Board(tmp_path)
    c = b.client()
    c.load_image(kind='riscq', bundle='pt14')
    child = FakeChild.made[-1]
    b.close()
    assert child.stopped and b.registry.entries == {}


def test_pyro_registry_only_registers_and_removes(monkeypatch):
    calls = []

    class NS:
        def register(self, name, uri, metadata=None):
            calls.append(('register', name, uri, sorted(metadata)))

        def remove(self, name):
            calls.append(('remove', name))
            return 1

        def _pyroRelease(self):
            calls.append(('release',))

    def no(*a, **k):
        raise AssertionError('the name server must never be started')
    fake = types.ModuleType('Pyro4')
    fake.locateNS = lambda host, port: calls.append(('locate', host, port)) or NS()
    fake.naming = types.SimpleNamespace(startNSloop=no, startNS=no)
    monkeypatch.setitem(sys.modules, 'Pyro4', fake)
    reg, cfg = RQ.make_registry({'host': 'ns.example', 'port': 8888})
    reg.register('riscq.bf1', 'PYRO:riscq.board@10.0.0.5:9091', {'riscq.board'})
    reg.remove('riscq.bf1')
    assert calls == [('locate', 'ns.example', 8888), ('register', 'riscq.bf1', 'PYRO:riscq.board@10.0.0.5:9091',
                                                      ['riscq.board']), ('release',),
                     ('locate', 'ns.example', 8888), ('remove', 'riscq.bf1'), ('release',)]


def test_no_name_server_lifecycle_calls_in_source():
    for path in ('qick_lib/qick/boardserver/riscq.py', 'qick_lib/qick/boardserver/server.py'):
        src = open(os.path.join(REPO, path)).read()
        for bad in ('startNS', 'start_ns', 'startNSloop', 'start_nameserver', 'ns.shutdown', 'Pyro4.naming',
                    'Pyro5.nameserver'):
            assert bad not in src, '%s mentions %s' % (path, bad)


# --- the real child supervisor against a stand-in RISC-Q server --------------------

STANDIN = textwrap.dedent('''
    """Stand-in for riscq.board.server: same arguments, same ready line, a TCP port."""
    import argparse, os, signal, socket, sys, time
    ap = argparse.ArgumentParser()
    ap.add_argument("--bits"); ap.add_argument("--bundle"); ap.add_argument("--host")
    ap.add_argument("--port", type=int); ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--mode", default="ok")
    a = ap.parse_args()
    d = os.path.join(a.bits, a.bundle)
    if not os.path.exists(os.path.join(d, "top.xsa")):
        sys.exit("bundle missing")
    if a.mode == "die":
        print("loading overlay"); sys.exit(3)
    if a.mode == "ignore_term":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if a.mode == "silent":
        time.sleep(60)
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((a.host, a.port)); s.listen(4)
    print("riscq board server @ PYRO:riscq.board@%s:%d   (bundle: %s)" % (a.host, a.port, a.bundle), flush=True)
    while True:
        c, _ = s.accept(); c.close()
''')


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def standin(tmp_path):
    pkg = tmp_path / 'pkg' / 'riscq' / 'board'
    pkg.mkdir(parents=True)
    (tmp_path / 'pkg' / 'riscq' / '__init__.py').write_text('')
    (pkg / '__init__.py').write_text('')
    (pkg / 'server.py').write_text(STANDIN)
    bits = str(tmp_path / 'bits')
    make_bundle(bits, 'pt14')

    def cfg(mode='ok', **kw):
        c = RQ.riscq_config({'bits': bits, 'path': str(tmp_path / 'pkg'), 'host': '127.0.0.1', 'port': _free_port(),
                             'extra_args': ['--mode', mode], 'ready_timeout_s': 10, 'stop_timeout_s': 1}, 'bf1')
        c.update(kw)
        return c
    return cfg


def test_real_child_start_health_stop(standin):
    cfg = standin()
    assert cfg['name'] == 'riscq.bf1' and cfg['python'] == sys.executable
    ch = RQ.RiscqChild(cfg, 'pt14')
    ch.start()
    try:
        assert ch.health() == {'ok': True, 'alive': True, 'returncode': None, 'port_open': True}
        assert any(RQ.READY_MARK in line for line in ch.output)
    finally:
        rec = ch.stop()
    assert rec['stopped'] == 'terminated' and not ch.alive()
    assert ch.health()['ok'] is False


def test_real_child_dies_early(standin):
    ch = RQ.RiscqChild(standin('die'), 'pt14')
    with pytest.raises(RQ.RiscqError) as e:
        ch.start()
    assert 'code 3' in str(e.value) and 'loading overlay' in e.value.output


def test_real_child_never_ready_is_stopped(standin):
    ch = RQ.RiscqChild(standin('silent', ready_timeout_s=0.5), 'pt14')
    with pytest.raises(RQ.RiscqError) as e:
        ch.start()
    assert 'not ready' in str(e.value) and not ch.alive()


def test_real_child_killed_when_it_ignores_sigterm(standin):
    ch = RQ.RiscqChild(standin('ignore_term'), 'pt14')
    ch.start()
    rec = ch.stop()
    assert rec['stopped'].startswith('killed') and rec['returncode'] == -signal.SIGKILL


def test_real_child_crash_seen_by_server(standin, tmp_path):
    cfg = standin()
    b = Board(tmp_path / 'srv', child_factory=lambda c, bundle: RQ.RiscqChild(cfg, bundle))
    try:
        c = b.client()
        c.load_image(kind='riscq', bundle='pt14')
        os.kill(b.srv.child.pid, signal.SIGKILL)
        assert _wait(lambda: c.personality()['state'] == 'failed')
        assert c.load_image('fake-a')['personality']['kind'] == 'qick'
    finally:
        b.close()


def test_advertise_host_order():
    from qick.boardserver import riscq as RQ
    assert RQ.advertise_host({'advertise_host': '10.0.0.5'}, '127.0.0.1') == ('10.0.0.5', True)
    # the client is on loopback here: routing to it gives 127.x, so no usable address; hostname, not cached
    host, fixed = RQ.advertise_host({}, '127.0.0.1')
    assert fixed is False and host == __import__('socket').gethostname()
    host, fixed = RQ.advertise_host({}, None)
    assert fixed is False
