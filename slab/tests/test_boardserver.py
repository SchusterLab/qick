"""Off-board tests of the board server (qick.boardserver) against the fake board.

The fake replaces only the QickSoc/pynq layer (backend.FakeSoc); the server, job
queue, drain and the real backend's run sequence are the code under test. Nothing
here says anything about behaviour on hardware.

Run:  .venv/bin/python -m pytest slab/tests/test_boardserver.py
"""
import ast
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time

import numpy as np
import pytest

import qick
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2
from qick.boardserver import protocol as P
from qick.boardserver.backend import (FakeBackend, FakeSoc, QickSocBackend, fake_acc_values, fake_dec_values,
                                      fake_image_files, FAKE_VARIANTS)
from qick.boardserver.client import BoardClient, BoardError, IncompleteResult
from qick.boardserver.images import ImageStore
from qick.boardserver.server import BoardServer, acquire_lock_file, board_lock_holder
from qick.streamer import DataStreamer, iter_accumulated

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
TOKEN = b'test-token-5f3a9c'
READ_TOKEN = b'read-only-token-77'


class Prog(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=0.5)
        self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)
        if cfg.get('loop'):
            self.add_loop('x', cfg['loop'])

    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name='ro', t=0)
        self.pulse(ch=0, name='p', t=0)
        self.trigger(ros=[0], t=0.2)
        if cfg.get('two_reads'):
            self.trigger(ros=[0], t=1.0)


def make_prog(soccfg, reps=100, loop=4, two_reads=False):
    return Prog(soccfg, reps=reps, final_delay=1.0, cfg={'loop': loop, 'two_reads': two_reads})


# --- fixtures ---------------------------------------------------------------

class Board:
    def __init__(self, tmp_path, cfg=None, load='fake-a', inject=None, avtt=None):
        self.dir = str(tmp_path)
        self.images = ImageStore(os.path.join(self.dir, 'images'))
        for v in FAKE_VARIANTS:
            self.images.add_bytes(v, *fake_image_files(v), added_by='test')
        self.backend = FakeBackend(inject=inject, avtt=avtt)
        c = {'host': '127.0.0.1', 'port': 0, 'lock_file': os.path.join(self.dir, 'board.lock'),
             'auth_fail_delay_s': 0.0}
        c.update(cfg or {})
        self.srv = BoardServer(self.backend, self.images, c, tokens=[('run', TOKEN), ('read', READ_TOKEN)])
        self.srv.start()
        if load:
            self.srv.load_at_start(load)
        self.port = self.srv.address[1]
        self.clients = []

    def client(self, label='test', token=TOKEN, **kw):
        c = BoardClient('127.0.0.1', self.port, token=token, label=label, **kw)
        self.clients.append(c)
        return c

    def raw(self):
        s = P.connect('127.0.0.1', self.port)
        return s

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


@pytest.fixture
def board_factory(tmp_path):
    made = []

    def make(**kw):
        b = Board(tmp_path / ('b%d' % len(made)), **kw)
        made.append(b)
        return b
    yield make
    for b in made:
        b.close()


def expected_round(rnd, n_points, ch=0):
    return fake_acc_values(ch, rnd, np.arange(n_points))


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    raise AssertionError('condition not met within %s s' % timeout)


# --- framing ------------------------------------------------------------------

def test_frame_roundtrip():
    a, b = socket.socketpair()
    P.prepare_socket(a)
    P.prepare_socket(b)
    arrs = [('x', np.arange(10, dtype=np.int32).reshape(5, 2)),
            ('y', np.linspace(0, 1, 7)),
            ('big_endian', np.arange(4, dtype='>i8')),
            ('empty', np.zeros((0, 2), dtype=np.int16))]
    descs, parts = P.pack_arrays(arrs)
    P.send_frame(a, {'type': 'test', 'id': 3, 'arrays': descs, 'text': 'héllo'}, parts)
    h, body = P.recv_frame(b)
    assert h['type'] == 'test' and h['text'] == 'héllo'
    got = P.unpack_arrays(h['arrays'], body)
    for name, arr in arrs:
        assert np.array_equal(got[name], arr)
        assert got[name].dtype.byteorder in ('<', '=', '|')
    assert all(d['dtype'][0] in '<|' for d in h['arrays'])
    # a prefix is two little-endian uint32
    raw = b''.join(bytes(x) for x in P.encode_frame({'type': 'z'}, b'abc'))
    assert struct.unpack('<II', raw[:8]) == (len(b'{"type":"z"}'), 3)
    a.close()
    b.close()


def test_tree_roundtrip_and_hash(board):
    c = board.client()
    prog = make_prog(c.get_config())
    tree, arrays, h = BoardClient.pack_program(prog)
    json.dumps(tree)  # JSON-safe
    back = P.unpack_tree(tree, dict(arrays))
    tree2, arrays2 = P.pack_tree(back)
    assert P.tree_hash(tree2, arrays2) == h


def test_size_caps():
    with pytest.raises(P.ProtocolError) as e:
        P.encode_frame({'type': 'x', 'pad': 'a' * (P.MAX_HEADER + 1)})
    assert e.value.code == 'frame_too_large'
    with pytest.raises(P.ProtocolError):
        P.encode_frame({'type': 'x'}, [b'\0' * (P.MAX_BODY + 1)])
    for hlen, blen in ((P.MAX_HEADER + 1, 0), (10, P.MAX_BODY + 1)):
        a, b = socket.socketpair()
        P.prepare_socket(b)
        a.sendall(struct.pack('<II', hlen, blen))
        with pytest.raises(P.ProtocolError) as e:
            P.recv_frame(b)
        assert e.value.code == 'frame_too_large'
        a.close()
        b.close()


def test_server_refuses_oversize_frame(board):
    s = board.raw()
    s.sendall(struct.pack('<II', P.MAX_HEADER + 1, 0))
    h, _ = P.recv_frame(s, idle_timeout=5)
    assert h['type'] == 'error' and h['code'] == 'frame_too_large'
    with pytest.raises((EOFError, ConnectionError)):
        P.recv_frame(s, idle_timeout=5)
    s.close()


# --- authentication -----------------------------------------------------------

class Tap:
    """TCP relay that records every byte in both directions."""
    def __init__(self, port):
        self.target = port
        self.ls = socket.socket()
        self.ls.bind(('127.0.0.1', 0))
        self.ls.listen(1)
        self.port = self.ls.getsockname()[1]
        self.data = bytearray()
        threading.Thread(target=self._run, daemon=True).start()

    def _pipe(self, a, b):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                self.data += d
                b.sendall(d)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _run(self):
        c, _ = self.ls.accept()
        s = socket.create_connection(('127.0.0.1', self.target))
        threading.Thread(target=self._pipe, args=(c, s), daemon=True).start()
        threading.Thread(target=self._pipe, args=(s, c), daemon=True).start()


def test_auth_success_token_never_on_wire(board):
    tap = Tap(board.port)
    c = BoardClient('127.0.0.1', tap.port, token=TOKEN, label='tapped')
    assert c.welcome['type'] == 'welcome' and c.welcome['role'] == 'run'
    assert c.welcome['protocol'] == P.PROTOCOL_VERSION
    job = c.submit(make_prog(c.get_config(), reps=10, loop=2))
    assert job.wait(10)['outcome'] == 'complete'
    c.close()
    time.sleep(0.1)
    assert len(tap.data) > 1000
    assert TOKEN not in bytes(tap.data)
    assert TOKEN.hex().encode() not in bytes(tap.data)


def test_auth_failure_and_roles(board):
    with pytest.raises(BoardError) as e:
        board.client(token=b'wrong')
    assert e.value.code == 'auth_failed'
    # a read token cannot authenticate for the run role
    with pytest.raises(BoardError) as e:
        board.client(token=READ_TOKEN)
    assert e.value.code == 'auth_failed'
    r = board.client(token=READ_TOKEN, role='read')
    assert r.welcome['role'] == 'read'
    r.get_config()
    with pytest.raises(BoardError) as e:
        r.submit(make_prog(r.get_config(), reps=2, loop=0))
    assert e.value.code == 'forbidden'
    with pytest.raises(BoardError) as e:
        r.load_image('fake-b')
    assert e.value.code == 'forbidden'


def test_no_request_before_auth(board):
    s = board.raw()
    P.send_frame(s, {'type': 'get_config', 'id': 1})
    h, _ = P.recv_frame(s, idle_timeout=5)
    assert h['code'] == 'not_authenticated'
    with pytest.raises((EOFError, ConnectionError)):
        P.recv_frame(s, idle_timeout=5)
    s.close()
    # hello, then a request instead of auth
    s = board.raw()
    P.send_frame(s, {'type': 'hello', 'id': 1, 'protocol': 1, 'label': 'x', 'role': 'run'})
    h, _ = P.recv_frame(s, idle_timeout=5)
    assert h['type'] == 'challenge'
    P.send_frame(s, {'type': 'submit', 'id': 2})
    h, _ = P.recv_frame(s, idle_timeout=5)
    assert h['code'] == 'not_authenticated'
    s.close()


def test_unsupported_protocol(board):
    s = board.raw()
    P.send_frame(s, {'type': 'hello', 'id': 1, 'protocol': 99, 'label': 'x'})
    h, _ = P.recv_frame(s, idle_timeout=5)
    assert h['code'] == 'unsupported_protocol' and h['supported'] == [1]
    s.close()


def test_insecure_only_with_fake(tmp_path):
    st = ImageStore(str(tmp_path / 'i'))
    with pytest.raises(ValueError):
        BoardServer(QickSocBackend(), st, {'insecure_fake': True, 'lock_file': None})
    with pytest.raises(ValueError):
        BoardServer(FakeBackend(), st, {'lock_file': None}, tokens=None)


def test_unknown_type_answered(board):
    c = board.client()
    with pytest.raises(BoardError) as e:
        c.request('frobnicate')
    assert e.value.code == 'unknown_type'
    # the connection is still usable
    assert c.get_config()['board'] == 'ZCU216'


# --- jobs ---------------------------------------------------------------------

def test_submit_chunks_done(board):
    c = board.client()
    soccfg = c.get_config()
    prog = make_prog(soccfg, reps=50, loop=8, two_reads=True)   # 400 shots x 2 reads
    job = c.submit(prog, rounds=3, stride=37, ref='my-run-1')
    done = job.wait(20)
    assert done['outcome'] == 'complete', done
    assert done['ref'] == 'my-run-1' and done['outputs_idle'] is True
    lay = job.layout
    assert lay['loop_dims'] == [50, 8] and lay['readouts'][0]['reads_per_shot'] == 2
    seqs = sorted(job.chunks)
    assert seqs == list(range(len(seqs))) and not job.gaps
    rounds = job.raw_rounds()
    for r, rr in enumerate(rounds):
        assert rr['missing'] == []
        assert np.array_equal(rr['acc'][0].reshape(-1, 2), expected_round(r, 800))
    # result() equals the library's own processing of the same raw data
    res = job.result(prog)
    ref = make_prog(soccfg, reps=50, loop=8, two_reads=True)
    ref.acquire_params = {'type': 'accumulated', 'threshold': None, 'angle': None, 'remove_offset': True}
    ref.rounds_buf = [ref._process_accumulated([expected_round(r, 800).reshape(50, 8, 2, 2).astype(np.int64)])
                      for r in range(3)]
    expect = ref._summarize_accumulated(ref.rounds_buf)
    assert res[0].shape == (2, 8, 2)
    assert np.allclose(res[0], expect[0])
    # the same with a program rebuilt from the submitted dictionary
    assert np.allclose(job.result()[0], expect[0])
    # threshold path
    shots = job.result(prog, threshold=0.0, angle=0.3)
    assert shots[0].shape == (2, 8, 2)
    # what the backend did, in order (prepare_round order of the lab fork)
    calls = board.backend.soc.calls
    assert calls.index('clear_tproc_counter') < calls.index('reload_mem') < calls.index('start_tproc')
    assert 'reset_gens' in calls


def test_decimated(board):
    c = board.client()
    prog = make_prog(c.get_config(), reps=1, loop=3)
    job = c.submit(prog, rounds=2, mode='dec')
    assert job.wait(10)['outcome'] == 'complete'
    rr = job.raw_rounds()
    n = prog.ro_chs[0]['length'] * 3
    assert np.array_equal(rr[1]['dec'][0], fake_dec_values(0, 1, n))
    res = job.result(prog)
    ref = make_prog(c.get_config(), reps=1, loop=3)
    ref.acquire_params = {'type': 'decimated', 'remove_offset': True}
    ref.rounds_buf = [ref._process_decimated([fake_dec_values(0, r, n)]) for r in range(2)]
    assert np.allclose(res[0], ref._summarize_decimated(ref.rounds_buf)[0])


def test_program_cache(board):
    c = board.client()
    prog = make_prog(c.get_config(), reps=5, loop=2)
    h = c.put_prog(prog)
    assert h == BoardClient.pack_program(prog)[2]
    assert c.submit(prog).wait(10)['outcome'] == 'complete'
    with pytest.raises(BoardError) as e:
        c.request('submit', kind='qick_prog', prog_ref='0' * 64, run={})
    assert e.value.code == 'unknown_program'
    # another client's image load clears the cache; the client falls back to sending it inline
    d = board.client('other')
    d.load_image('fake-a')
    assert c.submit(prog).wait(10)['outcome'] == 'complete'


def test_bad_program_refused(board):
    c = board.client()
    with pytest.raises(BoardError) as e:
        c.request('submit', kind='qick_prog', prog={'envelopes': []}, arrays=[], run={})
    assert e.value.code == 'program_format' and e.value.header['field']
    with pytest.raises(BoardError) as e:
        c.submit(make_prog(c.get_config(), reps=2, loop=0), rounds=0)
    assert e.value.code == 'bad_request' and e.value.header['field'] == 'run.rounds'
    with pytest.raises(BoardError) as e:
        c.request('submit', kind='qick_prog', prog_ref='x', run={'reduce': 'sum'})
    assert e.value.code == 'unsupported'


def test_reconnect_and_fetch_resumes_without_gap(board):
    c = board.client('first')
    prog = make_prog(c.get_config(), reps=300, loop=10)     # 3000 shots
    job = c.submit(prog, rounds=1, stride=100, fake={'shot_rate': 6000})
    wait_for(lambda: len(job.chunks) >= 3)
    c.abort()                       # the client vanishes; the job keeps running
    got_before = set(job.chunks)
    wait_for(lambda: board.srv.jobs.get(job.id).state == 'done')
    c2 = board.client('second')
    j2 = c2.fetch(job)              # continue the same Job object from its next_seq
    assert j2 is job
    assert j2.wait(10)['outcome'] == 'complete'
    assert set(job.chunks) == set(range(job.done['totals']['chunks']))
    assert not job.gaps and got_before < set(job.chunks)
    rr = job.raw_rounds()[0]
    assert rr['missing'] == []
    assert np.array_equal(rr['acc'][0].reshape(-1, 2), expected_round(0, 3000))
    # acked chunks are freed: fetching from 0 again is refused
    with pytest.raises(BoardError) as e:
        c2.fetch(job.id, from_seq=0)
    assert e.value.code == 'seq_freed'


def test_absent_client_bound_stop(board_factory):
    b = board_factory(cfg={'max_queue_bytes': 8000})
    c = b.client(auto_ack=False)
    prog = make_prog(c.get_config(), reps=500, loop=10)     # 5000 shots, >= 800 B per chunk
    job = c.submit(prog, stride=100, limits={'max_queue_bytes': 8000, 'policy': 'stop'},
                   fake={'shot_rate': 20000})
    c.abort()                        # nobody reads or acks
    sj = b.srv.jobs.get(job.id)
    wait_for(lambda: sj.state == 'done')
    assert sj.outcome == 'incomplete' and sj.reason == 'queue_bound'
    assert sj.overruns == []         # the drain was never stalled by the network
    c2 = b.client('back')
    j = c2.fetch(job.id, from_seq=0)
    done = j.wait(10)
    bs = done['totals']['bound_stop']
    assert bs['bound'] == 8000 and bs['seq'] >= 5
    # exactly the chunks before the stop are there, they cover shots [0, stop shot), within the bound
    assert sorted(j.chunks) == list(range(bs['seq']))
    nbytes = sum(a.nbytes for h, arrs in j.chunks.values() for a in arrs.values())
    assert nbytes == bs['queued_bytes'] <= 8000
    stopped = [e for e in j.events if e['kind'] == 'stopped'][0]
    assert stopped['reason'] == 'queue_bound' and stopped['from_shot'] == bs['shot']
    rr = j.raw_rounds()[0]
    assert rr['missing'] == [[bs['shot'], 5000]]
    assert np.array_equal(rr['acc'][0].reshape(-1, 2)[:bs['shot']], expected_round(0, bs['shot']))
    with pytest.raises(IncompleteResult):
        j.result()


def test_slow_client_drop_oldest_reported_exactly(board_factory):
    b = board_factory(cfg={'max_queue_bytes': 8000})
    c = b.client()
    prog = make_prog(c.get_config(), reps=400, loop=10)     # 4000 shots -> ~40 chunks of >= 800 B

    def on_chunk(h, arrays):
        time.sleep(0.05)             # the client takes 50 ms per chunk: 2 s in all
    job = c.submit(prog, stride=100, limits={'max_queue_bytes': 8000, 'policy': 'drop_oldest'},
                   fake={'shot_rate': 40000}, on_chunk=on_chunk)
    sj = b.srv.jobs.get(job.id)
    wait_for(lambda: sj.state == 'done', 5)
    t_drained = time.monotonic()
    assert job.done is None          # the board finished long before the client did
    assert sj.overruns == []
    done = job.wait(20)
    assert time.monotonic() - t_drained > 0.3
    assert done['outcome'] == 'incomplete' and done['reason'] == 'dropped'
    total = done['totals']['chunks']
    assert total >= 20
    dropped = [d for e in job.events if e['kind'] == 'dropped' for d in e['chunks']]
    dropped_seqs = {d['seq'] for d in dropped}
    ranges = done['totals']['dropped']
    assert dropped_seqs == {s for a, e in ranges for s in range(a, e)}
    received = set(job.chunks)
    assert received | dropped_seqs == set(range(total))
    shots = {}
    for d in dropped:
        # a dropped chunk was received only if the board had already sent it
        assert (d['seq'] in received) == d['sent']
        shots[d['seq']] = d['shots']
    for seq, (h, _) in job.chunks.items():
        shots[seq] = h['shots']
    # in seq order the chunks tile the round: nothing lost without a report
    edges = [shots[k] for k in range(total)]
    assert edges[0][0] == 0 and edges[-1][1] == 4000
    assert all(edges[k][1] == edges[k + 1][0] for k in range(total - 1))
    for seq, (h, arrays) in job.chunks.items():
        a, e = h['shots']
        assert np.array_equal(arrays['acc:0'], fake_acc_values(0, 0, np.arange(a, e)))


def test_firmware_overrun_reported(board_factory):
    b = board_factory(load='fake-b')      # ring of 1024 points
    c = b.client()
    prog = make_prog(c.get_config(), reps=1000, loop=10)    # 10000 shots
    # 100k shots/s and 20 ms per read: 2000 shots arrive during each read
    job = c.submit(prog, stride=200, fake={'shot_rate': 1e5, 'read_delay_s': 0.02})
    done = job.wait(20)
    assert done['outcome'] == 'incomplete' and done['reason'] == 'overrun'
    ov = job.events_of('overrun')
    assert ov and done['totals']['overruns'] == [{'round': 0, 'shots': e['shots']} for e in ov]
    covered = np.zeros(10000, dtype=int)
    for e in ov:
        a, z = e['shots']
        assert a < z
        covered[a:z] += 1
    for seq, (h, arrays) in job.chunks.items():
        a, z = h['shots']
        covered[a:z] += 1
        # nothing overwritten is ever delivered as data
        assert np.array_equal(arrays['acc:0'], fake_acc_values(0, 0, np.arange(a, z)))
    assert (covered == 1).all()       # every shot is either delivered or reported lost, once
    # what the client sees as missing is exactly the reported overruns (merged where adjacent)
    lost = np.zeros(10000, dtype=bool)
    for e in ov:
        lost[e['shots'][0]:e['shots'][1]] = True
    missing = np.zeros(10000, dtype=bool)
    for a, z in job.raw_rounds()[0]['missing']:
        missing[a:z] = True
    assert (lost == missing).all()


def test_queue_flag_error_surfaced(board):
    c = board.client()
    job = c.submit(make_prog(c.get_config(), reps=20, loop=2), rounds=3,
                   fake={'queue_error': {'round': 1, 'queues': ['data']}})
    done = job.wait(10)
    assert done['outcome'] == 'failed'
    err = done['error']
    assert err['code'] == 'tproc_queue_overflow' and err['queues'] == ['data']
    assert 'data' in err['message'] and 'queue' in err['message']
    assert 'TprocQueueError' in err['traceback']
    ev = job.events_of('error')[0]
    assert ev['code'] == 'tproc_queue_overflow' and ev['traceback']
    # round 0 was delivered before the failure
    assert {h['round'] for h, _ in job.chunks.values()} == {0, 1}
    assert done['outputs_idle']


def test_exception_mid_run_surfaced(board):
    c = board.client()
    job = c.submit(make_prog(c.get_config(), reps=300, loop=10), stride=100,
                   fake={'exception_at_shot': 1500, 'shot_rate': 20000})
    done = job.wait(10)
    assert done['outcome'] == 'failed' and done['error']['code'] == 'job_exception'
    assert 'injected exception at shot 1500' in done['error']['traceback']
    assert 'Traceback' in done['error']['traceback']
    st = c.status()
    assert st['last_error']['job'] == job.id


def test_cancel_and_time_limit(board):
    c = board.client()
    prog = make_prog(c.get_config(), reps=1000, loop=10)
    job = c.submit(prog, stride=100, fake={'shot_rate': 2000})
    wait_for(lambda: len(job.chunks) >= 1)
    assert c.cancel(job) == 'running'
    done = job.wait(10)
    assert done['outcome'] == 'cancelled' and done['reason'] == 'client' and done['outputs_idle']
    job = c.submit(prog, stride=100, time_limit_s=0.2, fake={'shot_rate': 2000})
    done = job.wait(10)
    assert done['outcome'] == 'timed_out'
    # cancelling a queued job
    board.srv.jobs.hold(True)
    q = c.submit(prog)
    assert c.cancel(q) == 'queued'
    assert q.wait(5)['outcome'] == 'cancelled'
    board.srv.jobs.hold(False)


def test_back_to_back(board):
    c = board.client()
    p1 = make_prog(c.get_config(), reps=200, loop=10)
    j1 = c.submit(p1, stride=200, fake={'shot_rate': 20000})
    j2 = c.submit(p1, stride=200)
    assert j2.accepted['position'] == 1
    d1, d2 = j1.wait(10), j2.wait(10)
    assert d1['outcome'] == d2['outcome'] == 'complete'
    assert d2['times']['started'] >= d1['times']['finished']
    assert d2['times']['started'] - d1['times']['finished'] < 0.5


def test_subscriber_does_not_slow_owner(board):
    c = board.client('owner')
    w = board.client('watcher', auto_ack=False)
    prog = make_prog(c.get_config(), reps=300, loop=10)
    job = c.submit(prog, stride=100, fake={'shot_rate': 10000})   # 3000 shots, ~0.3 s
    sub = w.subscribe(job.id, newest_only=False)
    sub.on_chunk = lambda h, a: time.sleep(0.1)                  # a slow watcher
    t0 = time.monotonic()
    assert job.wait(10)['outcome'] == 'complete'
    t_owner = time.monotonic() - t0
    assert t_owner < 1.5
    assert sub.done is None                                       # still busy
    assert sub.wait(20)['outcome'] == 'complete'
    assert sub.done['subscriber'] is True
    seqs = [h['seq'] for h, _ in (sub.chunks[k] for k in sorted(sub.chunks))]
    assert seqs == sorted(seqs)
    assert len(job.chunks) == job.done['totals']['chunks'] and not job.gaps
    with pytest.raises(BoardError) as e:
        w.request('ack', job=job.id, seq=0)
    # ack has no reply; a refused ack does
    assert e.value.code == 'not_owner'


def test_subscribe_newest_only(board):
    c = board.client('owner', auto_ack=False)        # keeps every chunk retained
    prog = make_prog(c.get_config(), reps=100, loop=10)
    job = c.submit(prog, stride=100)
    job.wait(10)
    n = job.done['totals']['chunks']
    w = board.client('watcher')
    newest = w.subscribe(job.id, newest_only=True, from_now=False)
    newest.wait(5)
    assert sorted(newest.chunks) == [n - 1]
    w2 = board.client('watcher2')
    every = w2.subscribe(job.id, newest_only=False, from_now=False)
    every.wait(5)
    assert sorted(every.chunks) == list(range(n))


def test_status_and_state(board):
    c = board.client('status-test')
    st = c.status()
    assert any(cl['label'] == 'status-test' for cl in st['clients'])
    assert st['image']['name'] == 'fake-a'
    s = c.get_state()
    assert s['tproc']['queue_flags'] == {'supported': True, 'lost': []}
    assert 'status' in s['tproc'] and 'axi_regs' in s['tproc'] and 'debug' in s['tproc']


# --- images -------------------------------------------------------------------

def _write_fake_image(tmp_path, name, mutate=None):
    bit, hwh = fake_image_files('fake-a')
    doc = json.loads(hwh)
    if mutate:
        mutate(doc)
    bp = str(tmp_path / (name + '.bit'))
    hp = str(tmp_path / (name + '.hwh'))
    with open(bp, 'wb') as f:
        f.write(bit + name.encode())
    with open(hp, 'w') as f:
        json.dump(doc, f)
    return bp, hp


def test_image_put_list_load(board, tmp_path):
    c = board.client('loader')

    def mutate(doc):
        doc['fake_soccfg']['fw_timestamp'] = 'uploaded'
        doc['fake_soccfg']['readouts'][0]['avg_maxlen'] = 4096
    bp, hp = _write_fake_image(tmp_path, 'up1', mutate)
    meta = c.put_image('up1', bp, hp, chunk_bytes=1000)      # several chunks
    assert meta['name'] == 'up1' and len(meta['hash']) == 64
    names = [m['name'] for m in c.list_images()['images']]
    assert names == ['fake-a', 'fake-b', 'fake-rf', 'fake-w', 'fake-w27', 'up1']
    rec = c.load_image(meta['hash'][:12])
    assert rec['name'] == 'up1' and rec['hash'] == meta['hash']
    assert rec['bit_sha256'] == meta['bit_sha256'] and rec['hwh_sha256'] == meta['hwh_sha256']
    assert rec['requested_by'] == 'loader' and rec['duration_s'] > 0 and rec['t'] > 0
    assert rec['reset'] == {'pl_reconfigured': True, 'clocks_reprogrammed': False, 'converters_restarted': True,
                            'tproc_memories_cleared': True, 'envelopes_cleared': True,
                            'program_cache_cleared': True, 'rf': None}
    assert rec['cancelled_jobs'] == []
    assert rec['soccfg']['readouts'][0]['avg_maxlen'] == 4096
    assert c.get_config()['fw_timestamp'] == 'uploaded'
    # A1: the image loaded before, and a unique load id also in current_image and the welcome
    assert rec['previous']['name'] == 'fake-a' and rec['previous']['hash'] == board.images.resolve('fake-a')['hash']
    assert rec['previous']['load_id'] and rec['load_id'] and rec['load_id'] != rec['previous']['load_id']
    cur = c.current_image()
    assert cur['hash'] == meta['hash'] and cur['requested_by'] == 'loader'
    assert cur['load_id'] == rec['load_id'] and cur['previous'] == rec['previous']
    assert board.client('w').welcome['firmware']['image']['load_id'] == rec['load_id']
    # the soccfg is cached beside the image
    assert [m for m in c.list_images()['images'] if m['name'] == 'up1'][0]['has_soccfg']
    rec_b = c.load_image('fake-b')
    assert rec_b['reset']['clocks_reprogrammed'] is True
    # same name, same content: idempotent; different content: refused
    assert c.put_image('up1', bp, hp)['hash'] == meta['hash']
    bp2, hp2 = _write_fake_image(tmp_path, 'up1x')
    with pytest.raises(BoardError) as e:
        c.put_image('up1', bp2, hp2)
    assert e.value.code == 'name_exists'
    with pytest.raises(BoardError) as e:
        c.load_image('nope')
    assert e.value.code == 'unknown_image'


def test_image_hash_mismatch(board, tmp_path):
    c = board.client()
    bp, hp = _write_fake_image(tmp_path, 'bad')
    with pytest.raises(BoardError) as e:
        c.put_image('bad', bp, hp, bit_sha256='0' * 64)
    assert e.value.code == 'hash_mismatch' and e.value.header['files'] == ['bit']
    assert 'bad' not in [m['name'] for m in c.list_images()['images']]
    assert os.listdir(board.images.upload_root) == []


def test_upload_discarded_when_client_vanishes(board, tmp_path):
    c = board.client()
    bp, hp = _write_fake_image(tmp_path, 'half')
    r = c.request('put_image', phase='begin', name='half', bit_sha256='a' * 64, hwh_sha256='b' * 64,
                  bit_size=10, hwh_size=10)
    assert board.images.uploads
    # vanish in the middle of a frame
    c._sock.sendall(struct.pack('<II', 50, 10) + b'{"type":')
    c.abort()
    wait_for(lambda: not board.images.uploads)
    assert os.listdir(board.images.upload_root) == []
    # the server is fine
    assert board.client('next').get_config()


def test_load_refused_while_job_queued_or_running(board):
    c = board.client('runner')
    other = board.client('operator')
    prog = make_prog(c.get_config(), reps=1000, loop=10)
    running = c.submit(prog, stride=500, fake={'shot_rate': 5000}, ref='long')
    wait_for(lambda: board.srv.jobs.get(running.id).state == 'running')
    for force in (False, True):
        with pytest.raises(BoardError) as e:
            other.load_image('fake-b', force=force)
        assert e.value.code == 'job_running' and e.value.header['job'] == running.id
    c.cancel(running)
    running.wait(10)
    board.srv.jobs.hold(True)
    q1 = c.submit(prog, ref='queued-1')
    q2 = c.submit(prog, ref='queued-2')
    with pytest.raises(BoardError) as e:
        other.load_image('fake-b')
    assert e.value.code == 'jobs_queued'
    assert [(x['job'], x['submitter'], x['ref']) for x in e.value.header['jobs']] == \
        [(q1.id, 'runner', 'queued-1'), (q2.id, 'runner', 'queued-2')]
    rec = other.load_image('fake-b', force=True)
    assert [(x['job'], x['submitter'], x['ref']) for x in rec['cancelled_jobs']] == \
        [(q1.id, 'runner', 'queued-1'), (q2.id, 'runner', 'queued-2')]
    for q in (q1, q2):
        d = q.wait(5)
        assert d['outcome'] == 'cancelled' and d['reason'] == 'image_load'
    board.srv.jobs.hold(False)


def test_job_image_guard_off(board):
    c = board.client()
    hb = board.images.resolve('fake-b')['hash']
    ha = board.images.resolve('fake-a')['hash']
    prog = make_prog(c.get_config(), reps=5, loop=2)
    assert c.submit(prog, image='fake-a').wait(10)['outcome'] == 'complete'
    with pytest.raises(BoardError) as e:
        c.submit(prog, image=hb)
    assert e.value.code == 'image_mismatch'
    assert e.value.header['wanted'] == hb and e.value.header['loaded'] == ha
    assert e.value.header['wanted_name'] == 'fake-b' and e.value.header['loaded_name'] == 'fake-a'
    assert c.current_image()['name'] == 'fake-a'


def test_job_image_guard_on(board_factory):
    b = board_factory(cfg={'allow_job_image_load': True})
    c = b.client('auto')
    prog = make_prog(c.get_config(), reps=100, loop=10)     # 1000 shots
    job = c.submit(prog, image='fake-b', stride=100)
    assert job.accepted['image_load_first'] == b.images.resolve('fake-b')['hash']
    done = job.wait(10)
    assert done['outcome'] == 'complete'
    ev = job.events_of('image_loaded')[0]
    assert ev['image']['name'] == 'fake-b' and ev['image']['requested_by'] == 'auto'
    assert ev['image']['reason'] == 'job %s' % job.id
    assert c.current_image()['name'] == 'fake-b'
    assert c.get_config(refresh=True)['readouts'][0]['avg_maxlen'] == 1024
    assert np.array_equal(job.raw_rounds()[0]['acc'][0].reshape(-1, 2), expected_round(0, 1000))


# --- board ownership ----------------------------------------------------------

def test_lock_file(tmp_path):
    path = str(tmp_path / 'lock')
    assert board_lock_holder(path) is None
    f = acquire_lock_file(path, {'pid': 123})
    with pytest.raises(RuntimeError, match='owned by another process'):
        acquire_lock_file(path, {'pid': 456})
    assert '123' in board_lock_holder(path)
    f.close()
    assert board_lock_holder(path) is None


def test_second_server_refused(board):
    with pytest.raises(RuntimeError, match='owned'):
        BoardServer(FakeBackend(), board.images, {'port': 0, 'lock_file': board.srv.cfg['lock_file']},
                    tokens=[('run', TOKEN)]).start()


# --- the drain on its own -----------------------------------------------------

def _soc(ring=None, **inject):
    with open(os.path.join(REPO, 'qick_lib', 'qick', 'boardserver', 'fake_soccfg.json')) as f:
        cfg = json.load(f)
    if ring:
        cfg['readouts'][0]['avg_maxlen'] = ring
    return FakeSoc(cfg, **inject)


def test_iter_accumulated_detects_overwrite_during_read():
    soc = _soc(ring=1000, shot_rate=1e5, read_delay_s=0.01)
    soc.fake_round_info(0, 20000, [0], [1])
    soc.clear_tproc_counter(1)
    items = list(iter_accumulated(soc, 20000, 1, [0], [1], stride=300))
    kinds = {i[0] for i in items}
    assert 'overrun' in kinds
    whens = {i[3]['when'] for i in items if i[0] == 'overrun'}
    assert whens <= {'before_read', 'during_read'}
    seen = np.zeros(20000, dtype=int)
    for it in items:
        if it[0] == 'data':
            _, a, z, bufs, _ = it
            assert np.array_equal(bufs[0], fake_acc_values(0, 0, np.arange(a, z)))
            seen[a:z] += 1
        elif it[0] == 'overrun':
            seen[it[1]:it[2]] += 1
    assert (seen == 1).all()


def test_datastreamer_still_works_and_fails_on_overrun():
    soc = _soc(shot_rate=1e5)
    soc.fake_round_info(0, 3000, [0], [1])
    soc.clear_tproc_counter(1)
    ds = DataStreamer(soc)
    ds.job_queue.put((3000, 1, [0], [1], None))
    got = []
    n = 0
    while n < 3000:
        k, (d, s) = ds.data_queue.get(timeout=5)
        got.append(d[0])
        n += k
    assert np.array_equal(np.concatenate(got), fake_acc_values(0, 0, np.arange(3000)))
    ds.done_flag.wait(5)
    soc2 = _soc(ring=1000, shot_rate=1e5, read_delay_s=0.02)
    soc2.fake_round_info(0, 20000, [0], [1])
    soc2.clear_tproc_counter(1)
    ds2 = DataStreamer(soc2)
    ds2.job_queue.put((20000, 1, [0], [1], 100))
    err = ds2.error_queue.get(timeout=10)
    assert 'Overflowed the averages buffer' in str(err)


# --- tProc register dumps as data --------------------------------------------

def test_tproc_getters(monkeypatch):
    import types
    overlay = types.ModuleType('pynq.overlay')

    class _MMIO:
        def __init__(self):
            self.array = np.zeros(16, dtype=np.uint32)

    class DefaultIP:
        def __init__(self, description):
            self.mmio = _MMIO()
    overlay.DefaultIP = DefaultIP
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = lambda *a, **k: None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer)):
        monkeypatch.setitem(sys.modules, name, mod)
    for name in ('qick.ip', 'qick.drivers.tproc'):
        monkeypatch.delitem(sys.modules, name, raising=False)
    from qick.drivers.tproc import Axis_QICK_Proc
    params = {'PMEM_AW': 12, 'DMEM_AW': 14, 'WMEM_AW': 10, 'REG_AW': 4, 'IN_PORT_QTY': 1, 'OUT_TRIG_QTY': 20,
              'OUT_DPORT_QTY': 1, 'OUT_DPORT_DW': 8, 'OUT_WPORT_QTY': 16, 'LFSR': 1, 'DIVIDER': 1, 'ARITH': 1,
              'TIME_READ': 1, 'QCOM': 0, 'CUSTOM_PERIPH': 1, 'IO_CTRL': 1, 'EXT_FLAG': 0, 'QNET': 0,
              'FIFO_DEPTH': 9, 'CALL_DEPTH': 255, 'DEBUG': 0, 'FIFO_GUARD': 8}
    tp = Axis_QICK_Proc({'type': 'QICK:QICK:qick_processor:2.0', 'fullpath': 'qick_processor_0',
                         'parameters': {k: str(v) for k, v in params.items()}})
    tp.mmio.array[14] = 0b101 | (0b100 << 4)     # core C_RUN, time T_RUN
    tp.mmio.array[9] = 0x209
    st = tp.get_status()
    assert st['core_state'] == 'C_RUN' and st['time_state'] == 'T_RUN' and st['raw'] == tp.mmio.array[14]
    regs = tp.get_axi_regs()
    assert regs['queue_flags'] == 0x209 and set(regs) == set(tp.REGISTERS)
    dbg = tp.get_debug()
    assert set(dbg) >= {'div', 'arith', 'fifo', 'memory', 'time', 'port'}
    assert tp.get_queue_overflows() == ['data']
    json.dumps([st, regs, dbg])
    for name in ('qick.ip', 'qick.drivers.tproc'):
        sys.modules.pop(name, None)


# --- board-side Python version ------------------------------------------------

BOARD_SIDE = ['qick_lib/qick/boardserver/protocol.py', 'qick_lib/qick/boardserver/server.py',
              'qick_lib/qick/boardserver/jobs.py', 'qick_lib/qick/boardserver/images.py',
              'qick_lib/qick/boardserver/backend.py', 'qick_lib/qick/boardserver/__main__.py',
              'qick_lib/qick/boardserver/__init__.py', 'qick_lib/qick/boardserver/client.py',
              'qick_lib/qick/boardserver/rf.py', 'qick_lib/qick/boardserver/riscq.py', 'qick_lib/qick/rfbox.py', 'qick_lib/qick/rfbox_fake.py',
              'qick_lib/qick/boardserver/pyrofront.py', 'qick_lib/qick/streamer.py', 'qick_lib/qick/drivers/tproc.py', 'qick_lib/qick/helpers.py']


@pytest.mark.parametrize('path', BOARD_SIDE)
def test_python38_syntax(path):
    src = open(os.path.join(REPO, path)).read()
    ast.parse(src, filename=path, feature_version=(3, 8))
    # newer-than-3.8 library calls and annotation forms that ast cannot catch
    for bad in ('.removeprefix(', '.removesuffix(', 'functools.cache(', '@cache\n', 'file_digest(',
                'zoneinfo', 'math.lcm(', '.bit_count(', 'tomllib'):
        assert bad not in src, '%s uses %s (needs Python > 3.8)' % (path, bad)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.arg)) and getattr(node, 'annotation', None) is not None:
            ann = ast.dump(node.annotation)
            assert 'BitOr' not in ann, '%s: X | Y annotation' % path
        if isinstance(node, ast.Match if hasattr(ast, 'Match') else ()):
            raise AssertionError('match statement in %s' % path)


@pytest.mark.skipif(sys.version_info < (3, 10), reason='sys.stdlib_module_names is new in 3.10')
def test_board_side_imports_only_stdlib_and_numpy():
    allowed_third_party = {'numpy'}
    for path in BOARD_SIDE:
        if 'client.py' in path:
            continue
        tree = ast.parse(open(os.path.join(REPO, path)).read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split('.')[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module.split('.')[0]]
            else:
                continue
            for n in names:
                # rfbox_fake falls back to a plain `import rfbox` when copied next to rfbox.py
                if n in allowed_third_party or n in sys.stdlib_module_names or n in ('qick', 'rfbox'):
                    continue
                # pynq (tproc.py through qick.ip) and xrfdc (rf.py, the ADC flags) come with the
                # board's PYNQ image; QickSoc itself needs both
                # Pyro4 and psutil: only the Pyro front, which is only imported when it is on
                if path.endswith('pyrofront.py') and n in ('Pyro4', 'psutil'):
                    continue
                # riscq.py imports Pyro4/Pyro5 lazily, only when a name server is configured
                if path.endswith('boardserver/riscq.py') and n in ('Pyro4', 'Pyro5'):
                    continue
                assert n in ('pynq', 'xrfdc'), '%s imports %s' % (path, n)


# --- command line -------------------------------------------------------------

def _run_cli(args, timeout=20):
    return subprocess.run([sys.executable, '-m', 'qick.boardserver'] + args, capture_output=True, text=True,
                          timeout=timeout)


def test_cli_refuses_without_token(tmp_path):
    r = _run_cli(['--image-dir', str(tmp_path / 'i'), '--port', '0', '--lock-file', str(tmp_path / 'l')])
    assert r.returncode != 0 and 'no --token-file' in r.stderr
    r = _run_cli(['--insecure-fake', '--image-dir', str(tmp_path / 'i'), '--port', '0'])
    assert r.returncode != 0 and 'only allowed together with --fake' in r.stderr


def test_cli_fake_server(tmp_path):
    tf = str(tmp_path / 'token')
    r = _run_cli(['new-token', tf])
    assert r.returncode == 0
    assert oct(os.stat(tf).st_mode & 0o777) == '0o600'
    proc = subprocess.Popen([sys.executable, '-m', 'qick.boardserver', '--fake', '--token-file', tf,
                             '--image-dir', str(tmp_path / 'img'), '--port', '0', '--host', '127.0.0.1',
                             '--lock-file', str(tmp_path / 'lock')],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        assert 'ready on port' in line, proc.stderr.read()
        port = int(line.split()[-1])
        c = BoardClient('127.0.0.1', port, token_file=tf, label='cli-test')
        assert c.welcome['fake'] is True
        imgs = c.list_images()
        assert [m['name'] for m in imgs['images']] == ['fake-a', 'fake-b', 'fake-rf', 'fake-w', 'fake-w27']
        assert c.current_image()['name'] == 'fake-a'
        job = c.submit(make_prog(c.get_config(), reps=10, loop=2))
        assert job.wait(10)['outcome'] == 'complete'
        c.close()
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    assert open(tf).read().split()[1] not in err      # the token is never logged


def test_cli_import_image(tmp_path):
    bit, hwh = fake_image_files('fake-a')
    (tmp_path / 'run.bit').write_bytes(bit)
    (tmp_path / 'run.hwh').write_bytes(hwh)
    r = _run_cli(['import-image', '--image-dir', str(tmp_path / 'img'), '--name', 'rollback',
                  '--bit', str(tmp_path / 'run.bit')])
    assert r.returncode == 0, r.stderr
    meta = json.loads(r.stdout)
    assert meta['name'] == 'rollback'
    assert ImageStore(str(tmp_path / 'img')).resolve('rollback')['hash'] == meta['hash']


# --- round 2: idle_after, image changes, decimated shapes -------------------

def test_idle_after(board):
    c = board.client()
    calls = board.backend.soc.calls
    prog = make_prog(c.get_config(), reps=20, loop=2)
    n0 = calls.count('reset_gens')
    done = c.submit(prog, idle_after=False).wait(10)
    assert done['outcome'] == 'complete' and done['outputs_idle'] is False
    assert done['idle']['skipped'] and 'idle_after' in done['outputs_idle_reason']
    assert calls.count('reset_gens') == n0
    assert c.get_state()['last_idle']['skipped']
    # still made idle on error, cancel and time limit
    done = c.submit(prog, rounds=2, idle_after=False, fake={'queue_error': {'round': 0, 'queues': ['data']}}).wait(10)
    assert done['outcome'] == 'failed' and done['outputs_idle'] is True
    assert done['outputs_idle_reason'] == 'error (tproc_queue_overflow)'
    long = make_prog(c.get_config(), reps=1000, loop=10)
    done = c.submit(long, idle_after=False, time_limit_s=0.1, fake={'shot_rate': 2000}).wait(10)
    assert done['outcome'] == 'timed_out' and done['outputs_idle'] is True
    j = c.submit(long, stride=100, idle_after=False, fake={'shot_rate': 2000})
    wait_for(lambda: len(j.chunks) >= 1)
    c.cancel(j)
    assert j.wait(10)['outputs_idle'] is True
    done = c.submit(prog).wait(10)
    assert done['outputs_idle'] is True and done['outputs_idle_reason'] == 'normal end of the job'
    with pytest.raises(BoardError) as e:
        c.request('submit', kind='qick_prog', prog_ref=c.put_prog(prog), run={'idle_after': 'no'})
    assert e.value.code == 'bad_request' and e.value.header['field'] == 'run.idle_after'


def test_queued_job_without_image_not_run_on_another(board_factory):
    b = board_factory(cfg={'allow_job_image_load': True})
    c = b.client('eng')
    prog = make_prog(c.get_config(), reps=10, loop=2)
    b.srv.jobs.hold(True)
    first = c.submit(prog, ref='first')                    # no image: runs on fake-a
    switch = c.submit(prog, image='fake-b', ref='switch')  # loads fake-b
    stale = c.submit(prog, ref='stale')                    # no image, built for fake-a
    pinned = c.submit(prog, image='fake-b', ref='pinned')
    b.srv.jobs.hold(False)
    assert first.wait(10)['outcome'] == 'complete'
    assert switch.wait(10)['outcome'] == 'complete'
    ev = switch.events_of('image_loaded')[0]['image']
    assert ev['cancelled_jobs'] == [{'job': stale.id, 'submitter': 'eng', 'ref': 'stale'}]
    assert ev['previous']['name'] == 'fake-a'
    d = stale.wait(10)
    assert d['outcome'] == 'cancelled' and d['reason'] == 'image_changed'
    assert pinned.wait(10)['outcome'] == 'complete'


class _LibSoc(FakeSoc):
    """FakeSoc driven by the library's own acquire_decimated (which does not call
    fake_round_info): rounds counted at prepare_round."""
    def __init__(self, cfg, total, reads):
        super().__init__(cfg)
        self._lib = (total, reads)
        self._n = -1

    def prepare_round(self):
        self._n += 1
        self.fake_round_info(self._n, self._lib[0], [0], [self._lib[1]])


@pytest.mark.parametrize('reps,loop,two_reads,shape', [
    (1, 0, False, 'L2'),          # single shot, single read: (length, 2)
    (1, 3, False, 'NL2'),         # multi-rep: (n_reps*n_reads, length, 2)
    (1, 0, True, 'NL2'),          # multi-read, one rep: (n_reps*n_reads, length, 2)
    (2, 3, True, 'NRL2'),         # multi-rep and multi-read: (n_reps, n_reads, length, 2)
])
def test_decimated_matches_library_acquire_decimated(board, reps, loop, two_reads, shape):
    c = board.client()
    cfg = c.get_config()
    prog = make_prog(cfg, reps=reps, loop=loop, two_reads=two_reads)
    res = c.submit(prog, rounds=3, mode='dec').result(prog)
    ref_prog = make_prog(cfg, reps=reps, loop=loop, two_reads=two_reads)
    total = int(np.prod(ref_prog.loop_dims))
    nreads = 2 if two_reads else 1
    soc = _LibSoc(cfg.get_cfg(), total, nreads)
    ref = ref_prog.acquire_decimated(soc, rounds=3, progress=False)
    assert soc._n == 2                                     # three rounds, averaged
    assert len(res) == len(ref) == 1
    assert res[0].shape == ref[0].shape and res[0].dtype == ref[0].dtype
    assert np.array_equal(res[0], ref[0])
    L = prog.ro_chs[0]['length']
    want = {'L2': (L, 2), 'NL2': (total * nreads, L, 2), 'NRL2': (total, nreads, L, 2)}[shape]
    assert res[0].shape == want


# --- D: weights over the wire -------------------------------------------------

class WProg(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.declare_readout(ch=0, length=0.5, weights=cfg['weights'])
        self.add_readoutconfig(ch=0, name='ro', freq=100, gen_ch=0)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)
        self.add_loop('x', 2)

    def _body(self, cfg):
        self.send_readoutconfig(ch=0, name='ro', t=0)
        self.pulse(ch=0, name='p', t=0)
        self.trigger(ros=[0], t=0.2)


def _weight_model():
    import importlib.util
    path = os.path.join(REPO, 'slab', 'sim', 'weighted_buffer', 'model.py')
    spec = importlib.util.spec_from_file_location('wb_model', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_weights_round_trip(board):
    c = board.client()
    c.load_image('fake-w')
    cfg = c.get_config(refresh=True)
    assert cfg['readouts'][0]['has_weights'] and cfg['readouts'][0]['wgt_maxlen'] == 8192
    assert cfg['tprocs'][0]['revision'] == 29
    L = WProg(cfg, reps=1, final_delay=1.0, cfg={'weights': None}).ro_chs[0]['length']
    rng = np.random.default_rng(7)
    w = rng.integers(-30000, 30000, size=(L, 2)).astype(np.int16)
    prog = WProg(cfg, reps=1, final_delay=1.0, cfg={'weights': w})
    tree, arrays, h = BoardClient.pack_program(prog)
    assert any(a.dtype == np.int16 and a.shape == (L, 2) and np.array_equal(a, w) for _, a in arrays)
    job = c.submit(prog, mode='dec')
    assert job.wait(10)['outcome'] == 'complete'
    got = board.backend.soc.weights[0]
    assert got.dtype == np.int16 and np.array_equal(got, w)
    # the fake applies the firmware formula of slab/sim/weighted_buffer/model.py
    model = _weight_model()
    x = fake_dec_values(0, 0, 2 * L)
    want = model.weighted(x, w[np.arange(2 * L) % L]).astype(np.int32)
    assert np.array_equal(job.raw_rounds()[0]['dec'][0], want)
    # the library refuses weights on a readout without a weighted buffer (fake-a)
    with pytest.raises(RuntimeError):
        WProg(QickConfig(json.loads(fake_image_files('fake-a')[1])['fake_soccfg']), reps=1, final_delay=1.0, cfg={'weights': w})


# --- C: RF cards ----------------------------------------------------------------

def rf_board(board_factory, **cfg):
    return board_factory(cfg=cfg, load='fake-rf')


def test_rf_get_state_and_load_record(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    rf = c.rf_get()
    assert rf['cards']['adc'][2]['kind'] == 'rf_in' and rf['cards']['adc'][3]['kind'] == 'dc_in'
    assert rf['ros']['0']['kind'] == 'rf_in' and rf['ros']['1']['kind'] == 'dc_in'
    assert rf['gens']['0']['kind'] == 'rf_out'
    assert rf['adc_att'] == {'20': 27.0, '21': 27.0, '22': 27.0, '23': 27.0}          # read from the converter
    assert rf['adc_ports']['4']['amp_on'] is False and rf['adc_ports']['6']['amp_on'] is False
    assert rf['adc_ports']['4']['att'] == {'value': 31.75, 'by': 'amplifier off'}
    assert not any(f['over_range'] or f['over_voltage'] for f in rf['flags'].values())
    assert c.get_state()['rf']['adc_att'] == rf['adc_att']
    reset = c.current_image()['reset']['rf']
    assert reset['procedure'] == 'on' and reset['after']['ok'] and reset['after']['source'] == 'built-in default'
    assert reset['found_after_load']['adc_att']['20'] == 0.0              # the converter's state after a load
    assert c.welcome['capabilities']['rf'] is True
    # no RF on a plain image
    c.load_image('fake-a')
    with pytest.raises(BoardError) as e:
        c.rf_get()
    assert e.value.code == 'no_rf_board'


def test_rf_set_safe_order_and_readback(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    hw = b.backend.rf_hardware
    n_ev = len(hw.events)
    # given in an unsafe order; RF-ADC attenuator raised from 0 (as after a load without the procedure)
    hw.dsa['20'] = 0.0
    rec = c.rf_set([{'ro': 0, 'amp': True, 'att': 10},
                    {'gen': 0, 'att': [6, 8]},
                    {'ro': 0, 'filter': {'ftype': 'bandpass', 'fc': 6.0, 'bw': 1.0}},
                    {'gen': 0, 'filter': {'ftype': 'lowpass', 'fc': 8.0}},
                    {'ro': 0, 'adc_att': 20},
                    {'bias': 3, 'volts': 0.5}], settle_s=0.01)
    ops = [(e['phase'], e['op']) for e in rec['order']]
    assert ops == [('reduce', 'adc_att'), ('filters', 'filter'), ('filters', 'filter'), ('increase', 'dac_att'),
                   ('increase', 'adc_rf_on'), ('bias', 'bias')]
    assert rec['order'][1]['target'] == ['adc', 4]                         # readout filter before generator filter
    assert rec['order'][0]['result'] == {'set': 20.0, 'read': 20.0}
    assert rec['order'][4]['result']['amp_on'] is True
    assert rec['ok'] and rec['by'] == 'eng'
    assert not rec['flags_idle']['20']['over_range']
    assert len(hw.events) == n_ev                                          # never over range on the way
    rf = c.rf_get()
    assert rf['adc_att']['20'] == 20.0 and rf['adc_ports']['4']['amp_on'] is True
    assert rf['adc_ports']['4']['att'] == {'value': 10.0, 'by': 'rf_set'}
    assert rf['dac_ports']['0']['att'] == {'value': [6.0, 8.0], 'by': 'rf_set'}
    assert rf['adc_ports']['4']['filter'] != {'WR0_SW': 0xC0, 'WR0_FILTER': 0}
    assert rf['bias']['3'] == pytest.approx(0.5, abs=2e-5)       # DAC11001 LSB 19 uV
    # lowering the RF-ADC attenuator with the amplifier on comes after everything else
    rec = c.rf_set([{'ro': 0, 'adc_att': 15}, {'gen': 0, 'att': [10, 10]}, {'ro': 0, 'amp': True, 'att': 12}],
                   settle_s=0)
    assert [(e['phase'], e['op']) for e in rec['order']] == [('reduce', 'dac_att'), ('reduce', 'adc_rf_on'),
                                                            ('increase', 'adc_att')]
    # DC In readout: gain, read back
    rec = c.rf_set([{'ro': 1, 'amp': True, 'gain': 10}], settle_s=0)
    assert rec['order'][0]['result']['gain'] == 10.0 and rec['order'][0]['result']['amp_on'] is True


def test_rf_set_flags_at_idle(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    with pytest.raises(BoardError) as e:
        c.rf_set([{'ro': 0, 'adc_att': 5}, {'ro': 0, 'amp': True, 'att': 10}], settle_s=0.01)
    assert e.value.code == 'adc_flags'
    rec = e.value.header['record']
    assert rec['flags_idle']['20']['over_range'] and not rec['flags_idle']['20']['over_voltage']
    assert rec['actions'] == [] and c.rf_get()['adc_ports']['4']['amp_on'] is True     # left on, reported
    # a job on an ADC in interrupt state is refused by prepare_round, as RFQickSoc216V1 does
    d = c.submit(make_prog(c.get_config(), reps=5, loop=2)).wait(10)
    assert d['outcome'] == 'failed' and d['error']['code'] == 'adc_interrupt'
    # over-voltage: the amplifier is switched off again
    with pytest.raises(BoardError) as e:
        c.rf_set([{'ro': 0, 'adc_att': 0}, {'ro': 0, 'amp': True, 'att': 0}], settle_s=0)
    rec = e.value.header['record']
    assert rec['flags_idle']['20']['over_voltage']
    assert rec['actions'][0]['op'] == 'adc_off' and rec['actions'][0]['amp_on'] is False
    assert c.rf_get()['adc_ports']['4']['amp_on'] is False


def test_rf_set_refusals(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    hw = b.backend.rf_hardware
    before = list(hw.calls)
    bad = [([{'ro': 0, 'att': 10, 'gain': 3}], 'bad_request'),       # RF In att and DC In gain together
           ([{'ro': 0, 'amp': True, 'att': 10.1}], 'bad_request'),     # not a 0.25 dB step
           ([{'ro': 0, 'adc_att': 28}], 'bad_request'),
           ([{'gen': 0, 'att': 5}], 'bad_request'),
           ([{'ro': 7, 'adc_att': 10}], 'bad_request'),
           ([{'ro': 1, 'amp': True, 'att': 10}], 'no_rf_board'),       # readout 1 is on a DC In card
           ([{'ro': 0, 'adc_att': 20}, {'ro': 0, 'amp': True, 'gain': 3}], 'no_rf_board'),
           ([{'bias': 9, 'volts': 1}], 'bad_request'),
           ([], 'bad_request')]
    for settings, code in bad:
        with pytest.raises(BoardError) as e:
            c.rf_set(settings)
        assert e.value.code == code, settings
    assert hw.calls == before                                         # nothing applied
    r = b.client('viewer', token=READ_TOKEN, role='read')
    assert r.rf_get()['adc_att']
    with pytest.raises(BoardError) as e:
        r.rf_set([{'ro': 0, 'adc_att': 20}])
    assert e.value.code == 'forbidden'
    # another client's running job
    long = make_prog(c.get_config(), reps=1000, loop=10)
    j = c.submit(long, stride=100, fake={'shot_rate': 2000})
    wait_for(lambda: b.srv.jobs.get(j.id).state == 'running')
    other = b.client('other')
    with pytest.raises(BoardError) as e:
        other.rf_set([{'ro': 0, 'adc_att': 20}])
    assert e.value.code == 'job_running' and e.value.header['job'] == j.id
    assert c.rf_set([{'ro': 0, 'adc_att': 26}], settle_s=0)['ok']      # the job's own client may
    c.cancel(j)
    j.wait(10)
    c.load_image('fake-a')
    with pytest.raises(BoardError) as e:
        c.rf_set([{'ro': 0, 'adc_att': 20}])
    assert e.value.code == 'no_rf_board'


def _amp_on(c):
    rec = c.rf_set([{'ro': 0, 'adc_att': 20}, {'ro': 0, 'amp': True, 'att': 10}], settle_s=0)
    assert rec['ok']


def test_rf_load_bad_case_without_procedure(board_factory):
    b = rf_board(board_factory, rf_safe_on_load=False)
    c = b.client('eng')
    assert c.current_image()['reset']['rf']['procedure'] == 'off'
    _amp_on(c)
    hw = b.backend.rf_hardware
    n_ev = len(hw.events)
    rec = c.load_image('fake-rf')
    rf = rec['reset']['rf']
    assert rf['before'] == {'skipped': True, 'why': 'RF procedure off (--no-rf-safe-on-load)'} and rf['after'] is None
    found = rf['found_after_load']
    assert found['adc_att']['20'] == 0.0 and found['adc_ports']['4']['amp_on'] is True
    assert found['flags']['20']['over_range']
    assert any(ev['why'].startswith('PL load') for ev in hw.events[n_ev:])
    d = c.submit(make_prog(c.get_config(), reps=5, loop=2)).wait(10)
    assert d['outcome'] == 'failed' and d['error']['code'] == 'adc_interrupt'


def test_rf_load_with_procedure(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    _amp_on(c)
    hw = b.backend.rf_hardware
    n_ev = len(hw.events)
    rec = c.load_image('fake-rf')
    rf = rec['reset']['rf']
    assert rf['procedure'] == 'on'
    assert {(e['port'], e['amp_on']) for e in rf['before']['done']} == {(4, False), (5, False), (6, False), (7, False)}
    found = rf['found_after_load']
    assert found['adc_att']['20'] == 0.0 and found['adc_ports']['4']['amp_on'] is False
    assert not found['flags']['20']['over_range']
    after = rf['after']
    assert after['ok'] and after['adc_att'] == {'20': 27.0, '21': 27.0, '22': 27.0, '23': 27.0}
    assert all(e['amp_on'] is False for e in after['amplifiers_off'])
    assert not any(f['over_range'] for f in after['flags_idle'].values())
    assert rf['state']['adc_att']['20'] == 27.0
    assert hw.events[n_ev:] == []                                      # never overdriven
    assert c.submit(make_prog(c.get_config(), reps=5, loop=2)).wait(10)['outcome'] == 'complete'
    # leaving the RF image: the before-half still runs
    _amp_on(c)
    rf = c.load_image('fake-a')['reset']['rf']
    assert rf['before']['ok'] and rf['after'] is None and rf['found_after_load'] is None
    assert hw.amp[4] is False


def test_rf_safe_failed_refuses_load(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    _amp_on(c)
    hw = b.backend.rf_hardware
    loads = hw.pl_loads
    hw.stuck.add(('adc', 2))                  # the RF In card's GPIO expander does not respond
    with pytest.raises(BoardError) as e:
        c.load_image('fake-b')
    assert e.value.code == 'rf_safe_failed'
    assert [d for d in e.value.header['record']['done'] if d['port'] == 4][0]['amp_on'] is True
    assert hw.pl_loads == loads and c.current_image()['name'] == 'fake-rf'   # nothing loaded
    rec = c.load_image('fake-b', skip_rf_safe=True)
    assert rec['reset']['rf']['before'] == {'skipped': True, 'why': 'skip_rf_safe in the request'}
    assert c.current_image()['name'] == 'fake-b'


def test_rf_safe_state_file(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    with pytest.raises(BoardError) as e:
        c.put_rf_safe('fake-rf', [{'ro': 0, 'adc_att': 99}])
    assert e.value.code == 'bad_request'
    c.put_rf_safe('fake-rf', [{'ro': 0, 'adc_att': 20}, {'ro': 0, 'filter': {'ftype': 'bandpass', 'fc': 6.0, 'bw': 1.0}},
                              {'gen': 0, 'att': [10, 12]}], settle_s=0.01)
    assert [m for m in c.list_images()['images'] if m['name'] == 'fake-rf'][0]['has_rf_safe']
    after = c.load_image('fake-rf')['reset']['rf']['after']
    assert after['ok'] and after['source'] == 'safe-state file' and after['settle_s'] == 0.01
    assert after['adc_att'] == {'20': 20.0, '21': 27.0, '22': 27.0, '23': 27.0}
    rf = c.rf_get()
    assert rf['adc_ports']['4']['amp_on'] is False                     # not turned on by the file
    assert rf['dac_ports']['0']['att'] == {'value': [10.0, 12.0], 'by': 'rf_set'}
    # a file that turns the amplifier on: after its attenuator, then flags
    c.put_rf_safe('fake-rf', [{'ro': 0, 'adc_att': 20}, {'ro': 0, 'amp': True, 'att': 15}])
    after = c.load_image('fake-rf')['reset']['rf']['after']
    assert after['ok'] and [o['op'] for o in after['order']][-1] == 'adc_rf_on'
    assert c.rf_get()['adc_ports']['4']['amp_on'] is True
    c.put_rf_safe('fake-rf', None)
    assert c.load_image('fake-rf')['reset']['rf']['after']['source'] == 'built-in default'


def test_real_backend_picks_rf_class(tmp_path):
    bit, hwh = fake_image_files('fake-rf')
    p = tmp_path / 'x.hwh'
    p.write_bytes(hwh)
    assert QickSocBackend.hwh_has_rf_board(str(p))
    p.write_bytes(fake_image_files('fake-a')[1])
    assert not QickSocBackend.hwh_has_rf_board(str(p))


# --- round 3 ------------------------------------------------------------------

@pytest.mark.parametrize('image,revision,nwgt', [('fake-w', 29, 8192), ('fake-w27', 27, 1024)])
def test_weighted_accumulated_is_sum_of_window(board, image, revision, nwgt):
    c = board.client()
    rec = c.load_image(image)
    assert rec['capabilities']['weights'] == [0] and rec['capabilities']['tproc_revision'] == revision
    cfg = c.get_config(refresh=True)
    assert cfg['readouts'][0]['wgt_maxlen'] == nwgt
    assert cfg['tprocs'][0]['queue_flags'] is (revision == 29)
    L = WProg(cfg, reps=1, final_delay=1.0, cfg={'weights': None}).ro_chs[0]['length']
    w = np.random.default_rng(3).integers(-30000, 30000, size=(L, 2)).astype(np.int16)
    prog = WProg(cfg, reps=3, final_delay=1.0, cfg={'weights': w})      # 6 windows per round
    job = c.submit(prog, rounds=2, mode='dec')
    assert job.wait(10)['outcome'] == 'complete'
    model = _weight_model()
    for r in job.raw_rounds():
        dec = r['dec'][0].reshape(-1, L, 2).astype(np.int64)
        acc = r['acc'][0].reshape(-1, 2)
        assert np.array_equal(acc, model.wrap32(dec.sum(axis=1)))       # exactly the window's sum
    # the same in accumulated mode
    job = c.submit(prog, rounds=1)
    assert job.wait(10)['outcome'] == 'complete'
    acc = job.raw_rounds()[0]['acc'][0].reshape(-1, 2)
    x = fake_dec_values(0, 0, 6 * L)
    want = np.array([model.accumulate(x[k * L:(k + 1) * L], w) for k in range(6)])
    assert np.array_equal(acc, want)


def test_ro_map_port_follows_the_name():
    # the port follows the ADC's name, as RFQickSoc216V1 links readouts to cards (rfboard.py
    # _rfb_config, from readout['adc']); the converter index is kept for the xrfdc calls.
    # (Round 3 had the index win; on a ZCU216 they are equal, see slab/notes/rfbox-driver.md.)
    from qick.boardserver import rf as RF
    cfg = json.loads(fake_image_files('fake-rf')[1])['fake_soccfg']
    cfg['rf']['adcs']['20']['index'] = [2, 1]
    m = RF.RfFrontEnd(RF.MapOnly(cfg), cfg).ro_map()
    assert (m[0]['tile'], m[0]['block'], m[0]['port'], m[0]['index']) == (2, 0, 4, [2, 1])


def test_capabilities_follow_the_image(board):
    c = board.client()
    assert c.welcome['capabilities']['rf'] is False
    rec = c.load_image('fake-rf')
    assert rec['capabilities']['rf'] is True
    assert c.request('get_config')['capabilities']['rf'] is True
    assert c.get_state()['capabilities']['rf'] is True
    assert c.load_image('fake-a')['capabilities']['rf'] is False


def test_fake_rf_is_consistent(board_factory):
    b = rf_board(board_factory)
    rf = b.client().rf_get()
    ports = [p for card in rf['cards']['adc'] if card for p in card['ports']]
    assert sorted(rf['adc_att']) == sorted('%d%d' % (p // 4 + 1, p % 4) for p in ports)
    assert rf['gens']['1']['kind'] == 'dc_out'


def test_rf_flags_structured_and_clear(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    assert {f['block'] for f in c.rf_get()['flags_list']} == {'20', '21', '22', '23'}
    with pytest.raises(BoardError) as e:
        c.rf_set([{'ro': 0, 'adc_att': 5}, {'ro': 0, 'amp': True, 'att': 10}], settle_s=0)
    h = e.value.header
    assert e.value.code == 'adc_flags'
    assert [(f['block'], f['over_range'], f['over_voltage']) for f in h['flagged']] == [('20', True, False)]
    assert h['flagged'][0]['word_hex'] == '0x%08x' % h['flagged'][0]['word']
    assert not any(f['over_range'] for f in h['flags_latched_before'])  # this change caused it
    # flags-only clear: the condition persists, so it is back after the clear
    r = c.rf_clear_flags(settle_s=0.01)
    assert [f['over_range'] for f in r['flags_before'] if f['block'] == '20'] == [True]
    assert [f['over_range'] for f in r['flags_after'] if f['block'] == '20'] == [True]
    # switching the amplifier off: "already over range" before, clean after the change
    rec = c.rf_set([{'ro': 0, 'amp': False}], settle_s=0.01)
    assert [f['over_range'] for f in rec['flags_latched_before'] if f['block'] == '20'] == [True]
    assert rec['flagged'] == [] and not any(f['over_range'] for f in rec['flags_after_change'])
    r = c.rf_clear_flags()
    assert not any(f['over_range'] for f in r['flags_before'] + r['flags_after'])
    ro = b.client('viewer', token=READ_TOKEN, role='read')
    with pytest.raises(BoardError) as e:
        ro.rf_clear_flags()
    assert e.value.code == 'forbidden'


def test_rf_filter_decoded(board_factory):
    from qick.boardserver import rf as RF
    b = rf_board(board_factory)
    c = b.client('eng')
    c.rf_set([{'ro': 0, 'filter': {'ftype': 'bandpass', 'fc': 6.0, 'bw': 1.0}},
              {'gen': 0, 'filter': {'ftype': 'lowpass', 'fc': 8.0}}], settle_s=0)
    fs = c.rf_get()['adc_ports']['4']['filter_setting']
    assert fs['source'] == 'decoded from the registers' and fs['ftype'] == 'bandpass'
    res = RF.filter_resolve({'ftype': 'bandpass', 'fc': 6.0, 'bw': 1.0})      # rfbox's rule, not the library's nearest
    assert fs['hpf'] == res['explicit']['hpf'] and fs['lpf'] == res['explicit']['lpf']
    assert abs(fs['fc'] - 6.0) < 0.3 and abs(fs['bw'] - 1.0) < 0.3
    assert fs['last_request'] == {'ftype': 'bandpass', 'fc': 6.0, 'bw': 1.0}
    g = c.rf_get()['dac_ports']['0']['filter_setting']
    assert g['ftype'] == 'lowpass' and g['hpf'] == -1 and abs(g['fc'] - 8.0) < 0.3
    # registers that do not decode: the request as written
    b.backend.rf_hardware.filters[('adc', 4)] = {'WR0_SW': 0x3F, 'WR0_FILTER': 0xFF}
    fs = c.rf_get()['adc_ports']['4']['filter_setting']
    assert fs['source'] == 'as written' and fs['request']['fc'] == 6.0
    # step table round trip
    for s in (0, 15, 16, 40, 63):
        assert RF.filter_step('LPF', RF.filter_step_freq('LPF', s)) == s


def test_rf_limits(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    limits = {'bias': {'3': [-1.0, 1.0]}, 'adc_att_min': {'20': 10}, 'ro_att_min': {'0': 3},
              'gen_att_min': {'0': 6}, 'dc_gain_max': {'1': 12}}
    with pytest.raises(BoardError) as e:            # the safe state must respect its own limits
        c.put_rf_safe('fake-rf', [{'ro': 0, 'adc_att': 5}], limits=limits)
    assert e.value.code == 'rf_limit'
    with pytest.raises(BoardError) as e:
        c.put_rf_safe('fake-rf', [], limits={'bias': {'9': [0, 1]}})
    assert e.value.code == 'bad_request'
    c.put_rf_safe('fake-rf', [], limits=limits)
    c.load_image('fake-rf')
    assert c.welcome['capabilities'] and c.get_state()['capabilities']['rf_limits'] is True
    other = b.client('someone-else')
    for cl in (c, other):
        for settings, output in [([{'bias': 3, 'volts': 2.0}], 'bias 3'), ([{'bias': 4, 'volts': 0.5}], 'bias 4'),
                                 ([{'ro': 0, 'adc_att': 5}], 'adc 20'), ([{'adc': '20', 'adc_att': 9}], 'adc 20'),
                                 ([{'ro': 0, 'amp': True, 'att': 2}], 'ro 0'),
                                 ([{'gen': 0, 'att': [6, 5.75]}], 'gen 0'),
                                 ([{'ro': 1, 'amp': True, 'gain': 13}], 'ro 1')]:
            with pytest.raises(BoardError) as e:
                cl.rf_set(settings)
            assert e.value.code == 'rf_limit' and e.value.header['output'] == output, settings
            assert e.value.header['limit'] and 'value' in e.value.header
    assert c.rf_set([{'bias': 3, 'volts': 0.75}, {'bias': 4, 'volts': 0.0}, {'ro': 0, 'adc_att': 10},
                     {'gen': 0, 'att': [6, 6]}], settle_s=0)['ok']


def test_rf_load_holds_bias(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    c.rf_set([{'bias': 3, 'volts': 0.5}], settle_s=0)
    assert c.rf_get()['bias']['3'] == pytest.approx(0.5, abs=2e-5)
    rf = c.load_image('fake-rf')['reset']['rf']
    assert rf['constructor']['forced']['bias_volts'].startswith('held')
    assert rf['found_after_load']['bias']['3'] == pytest.approx(0.5, abs=2e-5)
    assert rf['found_after_load']['bias']['2'] == 0.0


def test_rf_dc_out(board_factory):
    b = rf_board(board_factory)
    c = b.client('eng')
    assert c.rf_get()['dac_ports']['4']['powered'] is True
    rec = c.rf_set([{'gen': 1, 'dc': False}], settle_s=0)
    assert rec['order'][0]['op'] == 'dac_dc' and rec['order'][0]['result'] == {'powered': False}
    assert c.rf_get()['dac_ports']['4']['powered'] is False
    assert c.rf_set([{'gen': 1, 'dc': True}], settle_s=0)['order'][0]['phase'] == 'increase'
    with pytest.raises(BoardError) as e:
        c.rf_set([{'gen': 0, 'dc': True}])
    assert e.value.code == 'no_rf_board'
    with pytest.raises(BoardError) as e:
        c.rf_set([{'gen': 1, 'att': [10, 10]}])
    assert e.value.code == 'no_rf_board'


# --- 2026-12-20: DAC_AVTT check, image kinds, bundles and run entries, call proxy ---

import hashlib
import io
import tarfile

from qick.boardserver import images as IM

VOP_PARAM = '<PARAMETER NAME="C_DAC_VOP_Mode" VALUE="1"/>'


def _fake_pair(variant='fake-a', tag='', hwh_extra=None):
    bit, hwh = fake_image_files(variant)
    if hwh_extra:
        hwh += b'\n' + hwh_extra.encode()        # raw .hwh text after the fake's JSON document
    return bit + tag.encode(), hwh


def _tar(members):
    """members: list of (TarInfo attributes, bytes or None)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for kw, data in members:
            kw = dict(kw)
            ti = tarfile.TarInfo(kw.pop('name'))
            for k, v in kw.items():
                setattr(ti, k, v)
            if data is not None:
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            else:
                tf.addfile(ti)
    return buf.getvalue()


def _files_tar(files):
    return _tar([({'name': n, 'mode': 0o755 if n.endswith('.sh') else 0o644}, d) for n, d in files.items()])


def _write(tmp_path, name, data):
    p = str(tmp_path / name)
    with open(p, 'wb') as f:
        f.write(data)
    return p


def test_avtt_needed_rule(tmp_path):
    for text, v in (('', 2.5), (VOP_PARAM, 3.0), ('NAME="C_DAC_VOP_Mode" VALUE="0"', 2.5),
                    ('NAME="C_DAC_Output_Current" VALUE="1"', 3.0), ('NAME="C_DAC_Output_Current" VALUE="0"', 2.5)):
        p = _write(tmp_path, 'x.hwh', ('<MODULE>%s</MODULE>' % text).encode())
        assert IM.avtt_needed(p) == v, text


def test_avtt_check_on_load(board_factory):
    b = board_factory(avtt=2.5)
    b.images.add_bytes('vop', *_fake_pair(tag='vop', hwh_extra=VOP_PARAM), added_by='test')
    c = b.client('loader')
    assert c.current_image()['avtt_before'] == 2.5 and c.current_image()['avtt_needed'] == 2.5
    with pytest.raises(BoardError) as e:
        c.load_image('vop')
    h = e.value.header
    assert h['code'] == 'avtt_change' and h['avtt_now'] == 2.5 and h['avtt_needed'] == 3.0
    assert h['image_name'] == 'vop' and h['fabric_only'] is False and h['load_id']
    assert c.current_image()['name'] == 'fake-a' and b.backend.fake_avtt == 2.5      # nothing loaded
    hist = c.status()['load_history']
    assert hist[-1]['state'] == 'refused' and hist[-1]['error']['code'] == 'avtt_change'
    assert (hist[-1]['avtt_before'], hist[-1]['avtt_needed'], hist[-1]['avtt_after']) == (2.5, 3.0, None)
    rec = c.load_image('vop', allow_avtt=True)
    assert (rec['avtt_before'], rec['avtt_needed'], rec['avtt_after']) == (2.5, 3.0, 3.0)
    assert rec['allow_avtt'] is True and c.status()['load_history'][-1]['avtt_after'] == 3.0
    # back to a 20 mA image: lowering the rail needs allow_avtt as well
    with pytest.raises(BoardError) as e:
        c.load_image('fake-a')
    assert e.value.code == 'avtt_change'
    assert c.load_image('fake-a', allow_avtt=True)['avtt_after'] == 2.5


def test_avtt_pinned_and_unreadable(board_factory):
    b = board_factory(avtt=2.5, cfg={'dac_avtt_V': 2.5})
    b.images.add_bytes('vop', *_fake_pair(tag='vop', hwh_extra=VOP_PARAM), added_by='test')
    c = b.client()
    assert c.welcome['capabilities']['dac_avtt_V'] == 2.5
    with pytest.raises(BoardError) as e:
        c.load_image('vop', allow_avtt=True)
    assert e.value.code == 'avtt_pinned' and e.value.header['dac_avtt_V'] == 2.5
    assert c.current_image()['name'] == 'fake-a'
    assert c.status()['load_history'][-1]['error']['code'] == 'avtt_pinned'
    # the pin holds even when the rail cannot be read
    b.backend.fake_avtt = None
    with pytest.raises(BoardError) as e:
        c.load_image('vop', allow_avtt=True)
    assert e.value.code == 'avtt_pinned' and e.value.header['avtt_now'] is None
    # without a pin and an unreadable rail, nothing to compare against: loads
    b2 = board_factory()
    b2.images.add_bytes('vop', *_fake_pair(tag='vop', hwh_extra=VOP_PARAM), added_by='test')
    rec = b2.client().load_image('vop')
    assert rec['avtt_before'] is None and rec['avtt_needed'] == 3.0 and rec['avtt_after'] is None
    with pytest.raises(ValueError):
        BoardServer(FakeBackend(), None, {'dac_avtt_V': 'x', 'insecure_fake': True})


def test_image_hash_with_and_without_bundle(board):
    bit, hwh = _fake_pair(tag='h')
    m = board.images.add_bytes('nob', bit, hwh, added_by='t')
    bs, hs = hashlib.sha256(bit).hexdigest(), hashlib.sha256(hwh).hexdigest()
    assert m['hash'] == hashlib.sha256((bs + hs).encode()).hexdigest() and m['kind'] == 'tproc'
    assert m['bundle_sha256'] is None and m['entries'] == {} and m['has_bundle'] is False
    tb = _files_tar({'a.txt': b'hello'})
    m2 = board.images.add_bytes('withb', bit, hwh, added_by='t', bundle=tb)
    us = hashlib.sha256(tb).hexdigest()
    assert m2['hash'] == hashlib.sha256((bs + hs + us).encode()).hexdigest()
    assert m2['bundle_sha256'] == us and m2['bundle_size'] == len(tb) and m2['has_bundle']
    d = board.images.bundle_dir(m2)
    assert open(os.path.join(d, 'a.txt')).read() == 'hello'
    # stored images of earlier versions (no kind in meta.json) read as tproc
    path = os.path.join(board.images.root, 'fake-a', 'meta.json')
    meta = json.load(open(path))
    meta.pop('kind', None)
    meta.pop('entries', None)
    json.dump(meta, open(path, 'w'))
    assert board.images.resolve('fake-a')['kind'] == 'tproc'
    # same files, other entries: refused unless replace
    with pytest.raises(P.RequestError) as e:
        board.images.add_bytes('nob', bit, hwh, added_by='t', entries={'x': {'cmd': ['true']}})
    assert e.value.code == 'name_exists'
    m3 = board.images.add_bytes('nob', bit, hwh, added_by='t', entries={'x': {'cmd': ['true']}}, replace=True)
    assert m3['hash'] == m['hash'] and list(m3['entries']) == ['x']


@pytest.mark.parametrize('member,why', [
    ({'name': '/etc/evil'}, 'absolute'),
    ({'name': '../evil'}, '".."'),
    ({'name': 'a/../../evil'}, '".."'),
    ({'name': 'link', 'type': tarfile.SYMTYPE, 'linkname': '/etc/passwd'}, 'symbolic link'),
    ({'name': 'hard', 'type': tarfile.LNKTYPE, 'linkname': 'a.txt'}, 'hard link'),
    ({'name': 'dev', 'type': tarfile.CHRTYPE, 'devmajor': 1, 'devminor': 3}, 'device'),
    ({'name': 'fifo', 'type': tarfile.FIFOTYPE}, 'FIFO'),
])
def test_bundle_unsafe_members_refused(board, tmp_path, member, why):
    data = b'x' if member.get('type', tarfile.REGTYPE) == tarfile.REGTYPE else None
    tb = _tar([({'name': 'a.txt'}, b'ok'), (member, data)])
    bit, hwh = _fake_pair(tag='u')
    bp, hp, up = _write(tmp_path, 'u.bit', bit), _write(tmp_path, 'u.hwh', hwh), _write(tmp_path, 'u.tgz', tb)
    c = board.client()
    with pytest.raises(BoardError) as e:
        c.put_image('unsafe', bp, hp, bundle_path=up)
    assert e.value.code == 'bad_image_bundle' and why in e.value.header['message']
    assert e.value.header['member'] == member['name']
    assert 'unsafe' not in [m['name'] for m in c.list_images()['images']]
    assert os.listdir(board.images.upload_root) == []
    assert not os.path.exists(os.path.join(str(tmp_path), 'evil'))


def test_bundle_upload_checks(board, tmp_path):
    c = board.client()
    bit, hwh = _fake_pair(tag='b')
    bp, hp = _write(tmp_path, 'b.bit', bit), _write(tmp_path, 'b.hwh', hwh)
    up = _write(tmp_path, 'b.tgz', _files_tar({'d/x.q2.json': b'{"tones": []}', 'run.sh': b'#!/bin/sh\n'}))
    with pytest.raises(BoardError) as e:
        c.put_image('bb', bp, hp, bundle_path=up, bundle_sha256='0' * 64)
    assert e.value.code == 'hash_mismatch' and e.value.header['files'] == ['bundle']
    with pytest.raises(BoardError) as e:
        c.put_image('bb', bp, hp, kind='fpga')
    assert e.value.code == 'bad_request' and e.value.header['field'] == 'kind'
    up2 = _write(tmp_path, 'junk.tgz', b'not a tar file at all')
    with pytest.raises(BoardError) as e:
        c.put_image('bb', bp, hp, bundle_path=up2)
    assert e.value.code == 'bad_image_bundle'
    meta = c.put_image('bb', bp, hp, bundle_path=up, kind='qick2', chunk_bytes=50)
    assert meta['kind'] == 'qick2' and meta['has_bundle']
    d = board.images.bundle_dir(board.images.resolve('bb'))
    assert os.stat(os.path.join(d, 'run.sh')).st_mode & 0o777 == 0o755
    assert os.stat(os.path.join(d, 'd', 'x.q2.json')).st_mode & 0o777 == 0o644
    listed = [m for m in c.list_images()['images'] if m['name'] == 'bb'][0]
    assert listed['kind'] == 'qick2' and listed['bundle_sha256'] == meta['bundle_sha256']
    # a bundle file in an upload that announced none is refused
    r = c.request('put_image', phase='begin', name='nb', bit_sha256='a' * 64, hwh_sha256='b' * 64,
                  bit_size=10, hwh_size=10)
    with pytest.raises(BoardError) as e:
        c.request('put_image', body=b'x', phase='data', upload=r['upload'], file='bundle', offset=0)
    assert e.value.code == 'bad_request' and e.value.header['field'] == 'file'


@pytest.mark.parametrize('entries,field', [
    ([], 'entries'),
    ({'bad name': {'cmd': ['x']}}, 'entries.bad name'),
    ({'e': {'cmd': []}}, 'entries.e.cmd'),
    ({'e': {'cmd': 'python x.py'}}, 'entries.e.cmd'),
    ({'e': {'cmd': ['x', 3]}}, 'entries.e.cmd'),
    ({'e': {'cmd': ['x'], 'timeout_s': 0}}, 'entries.e.timeout_s'),
    ({'e': {'cmd': ['x'], 'timeout_s': 86401}}, 'entries.e.timeout_s'),
    ({'e': {'cmd': ['x'], 'timeout_s': True}}, 'entries.e.timeout_s'),
    ({'e': {'cmd': ['x'], 'outputs': ['../x']}}, 'entries.e.outputs'),
    ({'e': {'cmd': ['x'], 'outputs': ['/abs/*.json']}}, 'entries.e.outputs'),
    ({'e': {'cmd': ['x'], 'outputs': 'x.json'}}, 'entries.e.outputs'),
    ({'e': {'cmd': ['x'], 'timeout': 5}}, 'entries.e'),
])
def test_entries_validated(entries, field):
    with pytest.raises(P.RequestError) as e:
        IM.check_entries(entries)
    assert e.value.code == 'bad_request' and e.value.fields['field'] == field
    ok = IM.check_entries({'e.1': {'cmd': ['{python}', 'x.py'], 'timeout_s': 1.5, 'outputs': ['**/*.json']}})
    assert ok == {'e.1': {'cmd': ['{python}', 'x.py'], 'timeout_s': 1.5, 'outputs': ['**/*.json']}}
    assert IM.check_entries({'d': {'cmd': ['x']}})['d'] == {'cmd': ['x'], 'timeout_s': 3600, 'outputs': []}


def test_fabric_only_image_kind(board, tmp_path):
    c = board.client('k')
    desc = {'tones': [{'index': 0}], 'name': 'q2 test'}
    bit, hwh = _fake_pair(tag='q2')
    bp, hp = _write(tmp_path, 'q.bit', bit), _write(tmp_path, 'q.hwh', hwh)
    up = _write(tmp_path, 'q.tgz', _files_tar({'cfg/top.q2.json': json.dumps(desc).encode()}))
    c.put_image('q2', bp, hp, kind='qick2', bundle_path=up)
    c.put_image('plain', bp, hp, kind='other')
    rec = c.load_image('q2')
    assert rec['kind'] == 'qick2' and rec['soccfg'] == desc and rec['reset']['fabric_only'] is True
    assert rec['reset']['clocks_reprogrammed'] is False
    assert len(board.backend.overlays) == 1 and board.backend.overlays[0].bitfile.endswith('image.bit')
    assert board.backend.soc is None
    assert c.request('get_config')['soccfg'] == desc
    assert c.current_image()['kind'] == 'qick2' and c.list_images()['current_image']['kind'] == 'qick2'
    assert board.client('w').welcome['firmware']['image']['kind'] == 'qick2'
    assert c.request('get_config')['capabilities']['image_kind'] == 'qick2'
    st = c.get_state()
    assert st['image_loaded'] is True and st['fabric_only'] is True
    soccfg_a = QickConfig(board.images.cached_soccfg('fake-a'))
    prog = make_prog(soccfg_a, reps=5, loop=2)
    with pytest.raises(BoardError) as e:
        c.submit(prog)
    assert e.value.code == 'wrong_image_kind' and e.value.header['kind'] == 'qick2'
    with pytest.raises(BoardError) as e:
        c.request('put_prog', prog={}, arrays=[])
    assert e.value.code == 'wrong_image_kind'
    rec = c.load_image('plain')
    assert rec['kind'] == 'other' and rec['soccfg'] == {} and c.request('get_config')['soccfg'] == {}
    # and back to a tProc image: a QickSoc again, jobs run
    rec = c.load_image('fake-a')
    assert rec['kind'] == 'tproc' and board.backend.overlay is None
    assert c.submit(make_prog(c.get_config(refresh=True), reps=5, loop=2)).wait(10)['outcome'] == 'complete'


def test_avtt_keep_loads_and_leaves_the_rail(board_factory, caplog):
    b = board_factory(avtt=2.5, cfg={'dac_avtt_V': 2.5, 'dac_avtt_keep': True})
    b.images.add_bytes('vop', *_fake_pair(tag='vop', hwh_extra=VOP_PARAM), added_by='test')
    c = b.client()
    rec = c.load_image('vop')
    assert (rec['avtt_before'], rec['avtt_needed'], rec['avtt_after']) == (2.5, 3.0, 2.5)
    assert 'the rail stays at' in caplog.text and 'after the load, the image needs' not in caplog.text
    assert c.load_image('fake-a')['avtt_after'] == 2.5
    for rail in (3.0, None):             # not at the pin, or unknown: not loaded
        b.backend.fake_avtt = rail
        with pytest.raises(BoardError) as e:
            c.load_image('vop', allow_avtt=True)
        assert e.value.code == 'avtt_pinned' and c.current_image()['name'] == 'fake-a'
    with pytest.raises(ValueError):
        BoardServer(FakeBackend(), None, {'dac_avtt_keep': True, 'insecure_fake': True})


def test_fabric_only_load_never_changes_avtt(board_factory):
    b = board_factory(avtt=2.5)
    b.images.add_bytes('q2v', *_fake_pair(tag='q2v', hwh_extra=VOP_PARAM), added_by='t', kind='qick2')
    c = b.client()
    with pytest.raises(BoardError) as e:
        c.load_image('q2v', allow_avtt=True)
    assert e.value.code == 'avtt_change' and e.value.header['fabric_only'] is True
    b.images.add_bytes('q2', *_fake_pair(tag='q2'), added_by='t', kind='qick2')
    rec = c.load_image('q2')
    assert (rec['avtt_before'], rec['avtt_needed'], rec['avtt_after']) == (2.5, 2.5, 2.5)


RUN_SCRIPT = b'''
import json, os, sys
out = sys.argv[sys.argv.index('--out') + 1]
args = sys.argv[sys.argv.index('--out') + 2:]
os.makedirs(os.path.join(out, 'data'), exist_ok=True)
json.dump({'args': args, 'image': os.environ['QICK_SERVE_IMAGE'], 'cwd': os.getcwd(),
           'loaded': {k: v for k, v in os.environ.items() if k.startswith(('QICK_SERVE_LOAD'))}},
          open(os.path.join(out, 'result.json'), 'w'))
open(os.path.join(out, 'data', 'big.bin'), 'wb').write(bytes(range(256)) * (5 * 4096 + 7))
open(os.path.join(out, 'not-listed.txt'), 'w').write('x')
os.symlink('/etc/hostname', os.path.join(out, 'link.json'))
print('hello from the entry', args)
print('to stderr', file=sys.stderr)
'''

RUN_ENTRIES = {
    'hello': {'cmd': ['{python}', 'script.py', '--out', '{out}'], 'timeout_s': 60,
              'outputs': ['*.json', 'data/*.bin']},
    'sleep': {'cmd': ['{python}', '-c', 'import time, sys; print("start", flush=True); time.sleep(60)'],
              'timeout_s': 30},
    'fail': {'cmd': ['{python}', '-c', 'import sys; sys.exit(3)'], 'timeout_s': 30},
    'missing': {'cmd': ['/nonexistent/program'], 'timeout_s': 30},
}


def _run_image(b, name='runimg'):
    bit, hwh = _fake_pair(tag=name)
    b.images.add_bytes(name, bit, hwh, added_by='t', bundle=_files_tar({'script.py': RUN_SCRIPT}),
                       entries=RUN_ENTRIES)
    return b.images.resolve(name)


def test_run_entry(board_factory, tmp_path):
    b = board_factory(cfg={'run_dir': str(tmp_path / 'runs')})
    meta = _run_image(b)
    c = b.client('runner')
    with pytest.raises(BoardError) as e:
        c.run('hello', image='runimg')
    h = e.value.header
    assert h['code'] == 'image_mismatch' and h['wanted_name'] == 'runimg' and h['wanted'] == meta['hash']
    assert h['loaded_name'] == 'fake-a' and h['loaded'] == b.images.resolve('fake-a')['hash']
    c.load_image('runimg')
    with pytest.raises(BoardError) as e:
        c.run('nope')
    assert e.value.code == 'unknown_entry' and e.value.header['entries'] == sorted(RUN_ENTRIES)
    for bad in ([True], [None], [[1]]):
        with pytest.raises(BoardError) as e:
            c.run('hello', args=bad)
        assert e.value.code == 'bad_request' and e.value.header['field'] == 'args'
    with pytest.raises(BoardError) as e:
        c.request('run', entry='hello', args='x')
    assert e.value.header['field'] == 'args'
    with pytest.raises(BoardError) as e:
        c.run('hello', timeout_s=61)
    assert e.value.header['field'] == 'timeout_s'
    with pytest.raises(BoardError) as e:
        b.client('ro', token=READ_TOKEN, role='read').run('hello')
    assert e.value.code == 'forbidden'
    r = c.run('hello', args=['x y', 3, 1.5], out_dir=str(tmp_path / 'got'))
    assert r['returncode'] == 0 and not r['timed_out'] and not r['cancelled'] and r['error'] is None
    assert 'hello from the entry' in r['stdout'] and 'to stderr' in r['stderr']
    res = json.load(open(r['files']['result.json']))
    bdir = b.images.bundle_dir(meta)
    loaded = res.pop('loaded')
    assert res == {'args': ['x y', '3', '1.5'], 'image': 'runimg', 'cwd': bdir}
    # the server vouches for the bitstream it loaded: store paths, sha256, load id (the test can attach)
    bit, hwh = b.images.paths(meta)
    ci = c.request('current_image')
    assert loaded == {'QICK_SERVE_LOADED_BIT': bit, 'QICK_SERVE_LOADED_HWH': hwh,
                      'QICK_SERVE_LOADED_BIT_SHA256': meta['bit_sha256'],
                      'QICK_SERVE_LOADED_HWH_SHA256': meta['hwh_sha256'], 'QICK_SERVE_LOAD_ID': b.srv.current_image['load_id']}
    assert r['started']['cmd'][:2] == [sys.executable, 'script.py'] and r['started']['cwd'] == bdir
    names = sorted(o['name'] for o in r['outputs'])
    assert names == ['data/big.bin', 'result.json']        # not-listed.txt and the symlink are not sent
    big = open(r['files']['data/big.bin'], 'rb').read()
    assert big == bytes(range(256)) * (5 * 4096 + 7) and r['chunks'] >= 3     # > 4 MiB: several frames
    for o in r['outputs']:
        assert o['sha256'] == hashlib.sha256(open(r['files'][o['name']], 'rb').read()).hexdigest()
    # in memory, without out_dir; failing commands report their return code
    r2 = c.run('hello')
    assert json.loads(r2['files']['result.json'])['args'] == []
    assert c.run('fail')['returncode'] == 3
    r3 = c.run('missing')
    assert r3['returncode'] is None and 'could not start' in r3['error']
    st = c.status()
    assert st['run'] is None and [x['entry'] for x in st['recent_runs']][-2:] == ['fail', 'missing']


def test_run_loaded_env_only_for_own_load(board_factory, tmp_path, monkeypatch):
    """QICK_SERVE_LOADED_* is never inherited from the server's environment, and is given only when this
    server loaded the run's image itself (not for an image it merely assumes is on the FPGA)."""
    monkeypatch.setenv('QICK_SERVE_LOADED_BIT', '/stale.bit')
    monkeypatch.setenv('QICK_SERVE_LOAD_ID', 'stale')
    b = board_factory(cfg={'run_dir': str(tmp_path / 'runs')})
    meta = _run_image(b)
    c = b.client('runner')
    c.load_image('runimg')
    first = json.loads(c.run('hello')['files']['result.json'])['loaded']
    assert first['QICK_SERVE_LOADED_BIT'] == b.images.paths(meta)[0] and first['QICK_SERVE_LOAD_ID'] != 'stale'
    c.load_image('runimg')          # a new load: a new load id
    second = json.loads(c.run('hello')['files']['result.json'])['loaded']
    assert second['QICK_SERVE_LOAD_ID'] != first['QICK_SERVE_LOAD_ID']
    # the record says something else is loaded (cannot happen through the API; guards the check itself)
    b.srv.current_image = dict(b.srv.current_image, state='unknown')
    assert b.srv._loaded_env(meta) == {}
    b.srv.current_image = dict(b.srv.current_image, state='loaded', hash='0' * 64)
    assert b.srv._loaded_env(meta) == {}


def test_run_timeout_cancel_and_exclusion(board_factory, tmp_path):
    b = board_factory(cfg={'run_dir': str(tmp_path / 'runs')})
    _run_image(b)
    c = b.client('runner')
    other = b.client('other')
    c.load_image('runimg')
    t0 = time.monotonic()
    r = c.run('sleep', timeout_s=1)
    assert r['timed_out'] is True and r['returncode'] < 0 and 'start' in r['stdout']
    assert time.monotonic() - t0 < 10
    # while a run is going: loads, other runs and changing calls refused
    done = {}
    th = threading.Thread(target=lambda: done.update(c.run('sleep', timeout_s=20)))
    th.start()
    wait_for(lambda: b.srv.active_run is not None and b.srv.active_run['pid'] is not None)
    rid = b.srv.active_run['run']
    with pytest.raises(BoardError) as e:
        other.load_image('fake-a')
    assert e.value.code == 'board_loading' and e.value.header['busy']['run'] == rid
    with pytest.raises(BoardError) as e:
        other.run('fail')
    assert e.value.code == 'board_loading'
    with pytest.raises(BoardError) as e:
        c.call('stop_tproc')
    assert e.value.code == 'board_loading'
    assert other.status()['run']['run'] == rid and other.status()['busy']['what'] == 'run'
    assert other.request('cancel', job=rid)['was'] == 'running'
    th.join(15)
    assert done['cancelled'] is True and done['returncode'] < 0
    assert b.srv.active_run is None and b.srv.jobs.exclusive is None


KEEP_SCRIPT = '''
import json, os, socket, sys, time
n = 0
def one(cmd):
    global n
    n += 1
    out, a = cmd[cmd.index('--out') + 1], cmd[cmd.index('--out') + 2:]
    print('run', n, os.environ['QICK_SERVE_RUN'], a, flush=True)
    print('err', n, file=sys.stderr, flush=True)
    json.dump({'pid': os.getpid(), 'n': n, 'run': os.environ['QICK_SERVE_RUN']}, open(os.path.join(out, 'r.json'), 'w'))
    if 'hang' in a:
        time.sleep(60)
    if 'die' in a:
        os._exit(7)
    return 3 if 'fail' in a else 0
rc = one(sys.argv)
if 'QICK_SERVE_KEEP' not in os.environ:
    sys.exit(rc)
s = socket.socket(fileno=int(os.environ['QICK_SERVE_KEEP'])).makefile('rw')
while True:
    s.write(json.dumps({'returncode': rc}) + chr(10)); s.flush()
    line = s.readline()
    if not line:
        break
    q = json.loads(line)
    os.environ.update(q['env'])
    for f, k in ((1, 'stdout'), (2, 'stderr')):
        h = os.open(q[k], os.O_WRONLY | os.O_APPEND); os.dup2(h, f); os.close(h)
    rc = one(q['cmd'])
'''


def test_run_with_a_process_that_stays(board_factory, tmp_path):
    """keep_s: the same process does the next run of the entry, each with its own files; it ends before a load, after a timeout, when it dies
    and after its idle time."""
    b = board_factory(cfg={'run_dir': str(tmp_path / 'runs')})
    bit, hwh = _fake_pair(tag='keep')
    e = {'cmd': ['{python}', 'k.py', '--out', '{out}'], 'timeout_s': 60, 'outputs': ['*.json']}
    b.images.add_bytes('keepimg', bit, hwh, added_by='t', bundle=_files_tar({'k.py': KEEP_SCRIPT.encode()}),
                       entries={'k': dict(e, keep_s=60), 'short': dict(e, keep_s=1), 'plain': e})
    with pytest.raises(Exception, match='keep_s'):
        b.images.add_bytes('bad', bit, hwh, added_by='t', bundle=_files_tar({'k.py': KEEP_SCRIPT.encode()}), entries={'k': dict(e, keep_s=0)})
    c = b.client('runner')
    c.load_image('keepimg')

    def go(entry='k', args=(), **kw):
        r = c.run(entry, args=list(args), **kw)
        return r, json.loads(r['files']['r.json'])
    alive = lambda p: os.path.exists('/proc/%d' % p)                             # noqa: E731
    r, a = go(args=['x'])
    assert r['returncode'] == 0 and r['process'] == 'new' and r['stdout'].startswith('run 1 ') and b.srv.active_run is None
    r2, a2 = go(args=['fail', 5])
    assert a2['pid'] == a['pid'] and a2['n'] == 2 and a2['run'] == r2['run'] != a['run']
    assert r2['returncode'] == 3 and r2['process'] == 'kept' and "['fail', '5']" in r2['stdout'] and 'run 1' not in r2['stdout'] and r2['stderr'].strip() == 'err 2'
    r3, a3 = go('plain')
    assert r3['process'] == 'new' and a3['n'] == 1 and not alive(a3['pid'])
    assert go()[1]['pid'] == a['pid']                                            # another entry's run in between changes nothing
    r4 = c.run('k', args=['die'])                                                # the process ends in a run: its own return code
    assert r4['returncode'] == 7 and not alive(a['pid'])
    a5 = go()[1]
    assert a5['n'] == 1 and a5['pid'] != a['pid']
    r6 = c.run('k', args=['hang'], timeout_s=1)
    assert r6['timed_out'] and r6['process'] == 'kept' and not alive(a5['pid'])
    a7 = go()[1]
    c.load_image('keepimg')                                                      # the same image again is another load
    assert not alive(a7['pid'])
    a8 = go('short')[1]
    assert alive(a8['pid'])
    wait_for(lambda: not alive(a8['pid']), timeout=5)
    a9 = go()[1]
    b.srv.stop()
    assert not alive(a9['pid'])


def test_run_and_jobs_never_overlap(board_factory, tmp_path):
    b = board_factory(cfg={'run_dir': str(tmp_path / 'runs')})
    bit, hwh = _fake_pair(tag='both')
    b.images.add_bytes('both', bit, hwh, added_by='t',
                       entries={'nap': {'cmd': ['{python}', '-c', 'import time; time.sleep(1.0)'], 'timeout_s': 30}})
    c = b.client('runner')
    other = b.client('other')
    c.load_image('both')
    prog = make_prog(c.get_config(refresh=True), reps=1000, loop=10)
    # a job running: refused, also for the job owner (a run never overlaps a job)
    job = other.submit(prog, stride=500, fake={'shot_rate': 5000}, image='both')
    wait_for(lambda: b.srv.jobs.get(job.id).state == 'running')
    for who in (c, other):
        with pytest.raises(BoardError) as e:
            who.run('nap')
        assert e.value.code == 'job_running' and e.value.header['job'] == job.id
    other.cancel(job)
    job.wait(10)
    # another client's queued job: refused; the caller's own queued job does not block, and runs after
    b.srv.jobs.hold(True)
    small = make_prog(c.get_config(), reps=5, loop=2)
    q = other.submit(small, image='both', ref='q')
    with pytest.raises(BoardError) as e:
        c.run('nap')
    assert e.value.code == 'jobs_queued' and e.value.header['jobs'][0]['job'] == q.id
    other.cancel(q)
    own = c.submit(small, image='both', ref='own')
    done = {}
    th = threading.Thread(target=lambda: done.update(c.run('nap')))
    th.start()
    wait_for(lambda: b.srv.active_run is not None)
    b.srv.jobs.hold(False)
    th.join(15)
    d = own.wait(10)
    assert d['outcome'] == 'complete' and done['returncode'] == 0
    run_end = done['started']['t'] + done['duration_s']
    assert d['times']['started'] >= run_end - 0.05


def test_cli_import_image_kind_bundle_entries(tmp_path):
    bit, hwh = fake_image_files('fake-a')
    (tmp_path / 'q.bit').write_bytes(bit)
    (tmp_path / 'q.hwh').write_bytes(hwh)
    (tmp_path / 'b.tgz').write_bytes(_files_tar({'t.q2.json': b'{"x": 1}'}))
    (tmp_path / 'e.json').write_text(json.dumps({'test': {'cmd': ['{python}', 't.py'], 'outputs': ['*.json']}}))
    r = _run_cli(['import-image', '--image-dir', str(tmp_path / 'img'), '--name', 'q2', '--bit',
                  str(tmp_path / 'q.bit'), '--kind', 'qick2', '--bundle', str(tmp_path / 'b.tgz'),
                  '--entries', str(tmp_path / 'e.json')])
    assert r.returncode == 0, r.stderr
    meta = json.loads(r.stdout)
    assert meta['kind'] == 'qick2' and meta['bundle_sha256'] and meta['entries']['test']['timeout_s'] == 3600
    store = ImageStore(str(tmp_path / 'img'))
    assert store.description(store.resolve('q2')) == {'x': 1}
    (tmp_path / 'bad.json').write_text(json.dumps({'test': {'cmd': []}}))
    r = _run_cli(['import-image', '--image-dir', str(tmp_path / 'img'), '--name', 'q3', '--bit',
                  str(tmp_path / 'q.bit'), '--entries', str(tmp_path / 'bad.json')])
    assert r.returncode != 0 and 'bad_request' in r.stderr


# --- call ---------------------------------------------------------------------

LABDEV_CALLS = {
    'read': ['get_cfg', 'get_tproc_counter', 'poll_data', 'get_accumulated', 'get_decimated', 'rfb_get_bias',
             'rfbox_get', 'rfbox_check', 'rfbox_identity', 'rfbox_layout'],
    'change': ['load_bin_program', 'reload_mem', 'start_src', 'start_tproc', 'stop_tproc', 'clear_tproc_counter',
               'configure_readout', 'config_mux_readout', 'config_mux_gen', 'set_nyquist', 'set_mixer_freq',
               'load_envelope', 'load_weights', 'config_avg', 'config_buf', 'enable_buf', 'start_readout',
               'prepare_round', 'cleanup_round', 'rfb_set_gen_rf', 'rfb_set_gen_filter', 'rfb_set_ro_rf',
               'rfb_set_ro_filter', 'rfb_set_bias', 'rfbox_apply', 'rfbox_set', 'rfbox_apply_safe',
               'rfbox_clear_flags', 'rfbox_limits'],
}


def test_call_allow_list_shipped():
    from qick.boardserver.server import load_allow_list, ALLOW_FILE
    allow = load_allow_list()
    assert set(allow) == {'soc'}
    for access, names in LABDEV_CALLS.items():
        assert set(names) == allow['soc'][access], access
    assert os.path.dirname(ALLOW_FILE).endswith(os.path.join('qick', 'boardserver'))
    setup = open(os.path.join(REPO, 'setup.py')).read()
    assert "'boardserver/*.json'" in setup


def test_pack_value_roundtrip():
    v = {'a': [1, 2.5, None, True, 'x'], 'arr': np.arange(6, dtype=np.int16).reshape(3, 2), 'b': b'\x00\x01raw',
         't': (np.int64(3), np.float32(0.5), np.bool_(True)), 3: 'int key'}
    tree, named = P.pack_value(v)
    json.dumps(tree)
    descs, parts = P.pack_arrays(named)
    body = b''.join(bytes(p) for p in parts)
    back = P.unpack_value(tree, P.unpack_arrays(descs, body))
    assert back['a'] == [1, 2.5, None, True, 'x'] and back['b'] == b'\x00\x01raw' and back['3'] == 'int key'
    assert np.array_equal(back['arr'], v['arr']) and back['arr'].dtype == np.int16
    assert back['t'] == [3, 0.5, True]
    for bad in (object(), {1j: 2}, np.array(['s'])):
        with pytest.raises(TypeError):
            P.pack_value(bad)


def test_call_proxy(board):
    c = board.client('script')
    assert c.welcome['capabilities']['call'] is True
    assert c.call('get_cfg') == c.request('get_config')['soccfg']
    acc = c.call('get_accumulated', 0, address=0, length=10)
    assert isinstance(acc, np.ndarray) and acc.shape == (10, 2) and acc.dtype == np.int32
    env = (np.arange(32, dtype=np.int16) * 3).reshape(16, 2)
    seen = {}
    board.backend.soc.load_envelope = lambda ch, data, addr=0: seen.update(ch=ch, data=data, addr=addr)
    assert c.call('load_envelope', 0, env, addr=4) is None
    assert seen['ch'] == 0 and seen['addr'] == 4 and np.array_equal(seen['data'], env)
    board.backend.soc.get_tproc_counter = lambda addr: b'raw bytes'
    assert c.call('get_tproc_counter', 1) == b'raw bytes'
    with pytest.raises(BoardError) as e:
        c.call('reset_gens')
    assert e.value.code == 'not_allowed' and e.value.header['method'] == 'reset_gens'
    with pytest.raises(BoardError) as e:
        c.call('get_cfg', _target='soc.tproc')
    assert e.value.code == 'not_allowed'
    for bad_target in ('rf', 'soc._x', 'soc..x'):
        with pytest.raises(BoardError) as e:
            c.request('call', target=bad_target, method='get_cfg')
        assert e.value.code == 'bad_request' and e.value.header['field'] == 'target'
    with pytest.raises(BoardError) as e:
        c.request('call', method='__class__')
    assert e.value.code == 'bad_request'

    class Opaque:
        pass
    board.backend.soc.get_decimated = lambda *a, **k: Opaque()
    with pytest.raises(BoardError) as e:
        c.call('get_decimated', 0)
    assert e.value.code == 'unsupported_value' and 'Opaque' in e.value.header['value_type']

    def boom(*a, **k):
        raise ValueError('no such readout')
    board.backend.soc.poll_data = boom
    with pytest.raises(BoardError) as e:
        c.call('poll_data')
    assert e.value.code == 'call_failed' and e.value.header['exc_type'] == 'ValueError'
    with pytest.raises(BoardError) as e:
        board.client('ro', token=READ_TOKEN, role='read').call('get_cfg')
    assert e.value.code == 'forbidden'
    st = c.status()['calls']
    assert st['read'] >= 3 and st['change'] == 1 and st['refused'] >= 2 and st['failed'] == 1


def test_call_change_refused_while_busy(board):
    c = board.client('runner')
    other = board.client('script')
    prog = make_prog(c.get_config(), reps=1000, loop=10)
    job = c.submit(prog, stride=500, fake={'shot_rate': 5000}, ref='long')
    wait_for(lambda: board.srv.jobs.get(job.id).state == 'running')
    for who in (other, c):
        with pytest.raises(BoardError) as e:
            who.call('stop_tproc')
        assert e.value.code == 'job_running' and e.value.header['job'] == job.id
    assert isinstance(other.call('get_tproc_counter', 1), int)          # reads go through
    c.cancel(job)
    job.wait(10)
    board.srv.jobs.hold(True)
    q = c.submit(make_prog(c.get_config(), reps=5, loop=2), ref='queued')
    with pytest.raises(BoardError) as e:
        other.call('start_src', 'internal')
    assert e.value.code == 'jobs_queued'
    c.call('start_src', 'internal')              # the queued job is the caller's own
    c.cancel(q)
    board.srv.jobs.hold(False)
    other.call('start_src', 'internal')
    assert board.srv.jobs.exclusive is None


def test_call_on_fabric_image_custom_allow(board_factory, tmp_path):
    from qick.boardserver.server import load_allow_list
    allow = tmp_path / 'allow.json'
    allow.write_text(json.dumps({'soc': {'read': ['fake_missing_thing', 'describe'], 'change': ['download']}}))
    b = board_factory(cfg={'call_allow_file': str(allow)})
    b.images.add_bytes('q2', *_fake_pair(tag='q2'), added_by='t', kind='qick2')
    c = b.client()
    c.load_image('q2')
    assert c.call('describe') is None and b.backend.overlays[-1].calls == ['describe']
    c.call('download')
    with pytest.raises(BoardError) as e:
        c.call('fake_missing_thing')
    assert e.value.code == 'call_failed' and e.value.header['exc_type'] == 'AttributeError'
    with pytest.raises(BoardError) as e:
        c.call('get_cfg')
    assert e.value.code == 'not_allowed'
    allow.write_text(json.dumps({'soc': {'read': ['x'], 'change': ['x']}}))
    with pytest.raises(ValueError):
        load_allow_list(str(allow))


# --- first hardware contact (BF1, 2026-12-20) --------------------------------

def test_idle_before_next_job_after_idle_after_false(board):
    # the previous job's tone must not play during the next job
    c = board.client()
    calls = board.backend.soc.calls
    prog = make_prog(c.get_config(), reps=20, loop=2)
    done = c.submit(prog, idle_after=False).wait(10)
    assert done['idle']['skipped']
    n0 = calls.count('reset_gens')
    done = c.submit(prog).wait(10)
    assert done['outcome'] == 'complete' and done['outputs_idle'] is True
    assert calls.count('reset_gens') == n0 + 2      # once before the program, once at the end
    # an ordinary job after an idle one does not reset first
    n1 = calls.count('reset_gens')
    c.submit(prog).wait(10)
    assert calls.count('reset_gens') == n1 + 1


def test_header_numpy_scalars():
    import numpy as np
    from qick.boardserver import protocol
    h = protocol.encode_header({'first': np.uint32(7), 'x': np.float32(0.5), 'b': np.bool_(True),
                                'a': np.arange(2)})
    assert json.loads(h) == {'first': 7, 'x': 0.5, 'b': True, 'a': [0, 1]}


def test_event_loop_in_worker_thread():
    import asyncio, threading
    from qick.boardserver.backend import _ensure_event_loop
    out = []

    def work():
        _ensure_event_loop()
        out.append(asyncio.get_event_loop() is not None)
    t = threading.Thread(target=work)
    t.start()
    t.join()
    assert out == [True]


def _copy_pair(src_bit, src_hwh, d):
    import shutil
    os.makedirs(d, exist_ok=True)
    b, h = os.path.join(d, 'stock.bit'), os.path.join(d, 'stock.hwh')
    shutil.copy(src_bit, b)
    shutil.copy(src_hwh, h)
    return b, h


def test_attach_uses_pynq_recorded_path(board_factory, tmp_path):
    # PYNQ 2.7 accepts download=False only under the path it downloaded from (BFG1, 2026-12-20)
    b = board_factory(load=None)
    meta = b.images.resolve('fake-a')
    bit, hwh = b.images.paths(meta)
    pl_bit, _ = _copy_pair(bit, hwh, str(tmp_path / 'jupyter'))
    used = []
    orig = b.backend._factory
    b.backend._factory = lambda path, download: used.append((path, download)) or orig(path, download)
    b.backend.fake_pl_bitfile = pl_bit
    cur = b.srv.attach_at_start('fake-a')
    assert used == [(pl_bit, False)]
    assert cur['pl'] == {'pl_bitfile': pl_bit, 'matches_image': True}
    assert cur['state'] == 'unknown'


def test_attach_refuses_other_loaded_bitstream(board_factory, tmp_path):
    b = board_factory(load=None)
    bit, hwh = b.images.paths(b.images.resolve('fake-a'))
    pl_bit, pl_hwh = _copy_pair(bit, hwh, str(tmp_path / 'other'))
    with open(pl_bit, 'ab') as f:
        f.write(b'different')
    b.backend.fake_pl_bitfile = pl_bit
    with pytest.raises(RuntimeError, match='start with --load'):
        b.srv.attach_at_start('fake-a')


def test_attach_without_pynq_record(board_factory):
    b = board_factory(load=None)
    cur = b.srv.attach_at_start('fake-a')
    assert cur['pl'] == {'pl_bitfile': None, 'matches_image': None}


# --- playing until stopped (no readouts), stop_on_disconnect --------------------

class PlayProg(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=0, nqz=1)
        self.add_pulse(ch=0, name='p', style='const', freq=100, phase=0, gain=0.5, length=0.1)

    def _body(self, cfg):
        self.pulse(ch=0, name='p', t=0)


def play_prog(soccfg, reps=2**23 - 1):
    return PlayProg(soccfg, reps=reps, final_delay=1.0, cfg={})


def running(board, job):
    return wait_for(lambda: board.srv.jobs.get(job.id).state == 'running'
                    and board.srv.jobs.get(job.id).times['loaded'] is not None)


def test_play_without_readouts_until_cancelled(board):
    c = board.client()
    job = c.submit(play_prog(c.get_config()), fake={'shot_rate': 1000})
    running(board, job)
    n = len(board.backend.soc.calls)
    assert c.cancel(job) == 'running'
    done = job.wait(10)
    assert (done['outcome'], done['reason']) == ('cancelled', 'client')
    assert done['outputs_idle'] and done['idle']['tproc_stopped'] and done['idle']['gens_reset']
    calls = board.backend.soc.calls[n:]
    assert calls.index('stop_tproc') < calls.index('reset_gens')
    # to its own end, and by a time limit
    done = c.submit(play_prog(c.get_config(), reps=50), fake={'shot_rate': 1000}).wait(10)
    assert done['outcome'] == 'complete' and done['outputs_idle']
    done = c.submit(play_prog(c.get_config()), time_limit_s=0.2, fake={'shot_rate': 1000}).wait(10)
    assert done['outcome'] == 'timed_out' and done['outputs_idle']


@pytest.mark.parametrize('stop', [True, False])
def test_stop_on_disconnect(board, stop):
    a, b = board.client('a'), board.client('b')
    assert b.get_state()['capabilities']['stop_on_disconnect'] is True
    job = a.submit(play_prog(a.get_config()), fake={'shot_rate': 1000}, stop_on_disconnect=stop)
    running(board, job)
    a.abort()
    j = board.srv.jobs.get(job.id)
    if stop:
        wait_for(lambda: j.state == 'done')
        assert (j.outcome, j.reason) == ('cancelled', 'disconnect')
        assert j.done_header['outputs_idle']
    else:
        wait_for(lambda: j.owner_conn is None)
        time.sleep(0.3)
        assert j.state == 'running'
        b.cancel(job.id)
        wait_for(lambda: j.state == 'done')
    assert b.submit(make_prog(b.get_config())).wait(10)['outcome'] == 'complete'   # the board is free again


def test_stop_on_disconnect_queued_and_taken_over(board):
    a, b = board.client('a'), board.client('b')
    board.srv.jobs.hold(True)
    q = a.submit(play_prog(a.get_config()), stop_on_disconnect=True)
    kept = a.submit(play_prog(a.get_config()), fake={'shot_rate': 1000}, stop_on_disconnect=True)
    b.fetch(kept.id)                     # b owns it now: a's disconnect does not stop it
    a.abort()
    jq, jk = board.srv.jobs.get(q.id), board.srv.jobs.get(kept.id)
    wait_for(lambda: jq.state == 'done')
    assert (jq.outcome, jq.reason) == ('cancelled', 'disconnect')
    board.srv.jobs.hold(False)
    running(board, kept)
    assert jk.state == 'running'
    b.abort()
    wait_for(lambda: jk.state == 'done')
    assert jk.reason == 'disconnect'


# --- repeated loads must not use up file handles ------------------------------

class HandleSoc(FakeSoc):
    """Like QickSoc: holds open device files (PYNQ keeps one per mapped memory window); a reference cycle, as the
    drivers have; and, from FakeSoc, a real DataStreamer whose thread refers back to the soc."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.windows = [open(os.devnull, 'rb') for _ in range(25)]
        self.driver = {'soc': self}


@pytest.mark.skipif(not os.path.isdir('/proc/self/fd'), reason='needs /proc')
@pytest.mark.parametrize('how', ['load', 'attach', 'release'])
def test_repeated_loads_keep_no_handles(tmp_path, how):
    bit, hwh = tmp_path / 'a.bit', tmp_path / 'a.hwh'
    b, h = fake_image_files('fake-w')
    bit.write_bytes(b)
    hwh.write_bytes(h)
    be = QickSocBackend(soc_factory=lambda bitfile, download: HandleSoc(json.loads(h)['fake_soccfg']), pl_bitfile=lambda: None)
    count = lambda: (len(os.listdir('/proc/self/fd')), threading.active_count())      # noqa: E731
    be.load_image(str(bit), str(hwh))
    first = count()
    for _ in range(6):
        if how == 'attach':
            be.attach(str(bit), str(hwh))
        else:
            if how == 'release':
                be.release()
            be.load_image(str(bit), str(hwh))
    handles, threads = count()
    assert handles == first[0] and threads <= first[1]      # fewer: a thread left by an earlier test ended meanwhile


def test_streamer_close_and_restart():
    s = DataStreamer(None)
    assert s.close() and not s.readout_worker.is_alive()
    s.start_worker()
    assert s.readout_worker.is_alive() and s.close()


# --- restart request ----------------------------------------------------------

def test_restart_only_from_the_command_line_and_the_run_role(board):
    with pytest.raises(BoardError) as e:
        board.client().restart_server()
    assert e.value.code == 'unsupported'
    with pytest.raises(BoardError) as e:
        board.client(token=READ_TOKEN, role='read').restart_server()
    assert e.value.code == 'forbidden'
    assert set(board.client().status()['open_files'] or {'open', 'limit'}) == {'open', 'limit'}


def test_restart_refused_while_running(board):
    board.srv.can_restart = True
    c = board.client()
    job = c.submit(make_prog(c.get_config(), reps=1000, loop=10), fake={'shot_rate': 2000})
    wait_for(lambda: board.srv.jobs.running is not None)
    with pytest.raises(BoardError) as e:
        c.restart_server(force=True)
    assert e.value.code == 'job_running' and not board.srv.restart_requested.is_set()
    c.cancel(job)
    job.wait(10)


def test_cli_restart(tmp_path):
    """The program starts again under the same process number, takes the port and the lock again, and works."""
    tf = str(tmp_path / 'token')
    assert _run_cli(['new-token', tf]).returncode == 0
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, '-m', 'qick.boardserver', '--fake', '--token-file', tf,
                             '--image-dir', str(tmp_path / 'img'), '--port', str(port), '--host', '127.0.0.1',
                             '--lock-file', str(tmp_path / 'lock')],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert 'ready on port' in proc.stdout.readline()
        files = []
        for _ in range(2):
            c = BoardClient('127.0.0.1', port, token_file=tf, label='restart-test')
            files.append(c.status()['open_files']['open'])
            c.load_image('fake-b')
            assert c.restart_server(reason='test')['image']['name'] == 'fake-b'
            assert 'ready on port %d' % port in proc.stdout.readline()      # the second start
        c = BoardClient('127.0.0.1', port, token_file=tf, label='restart-test')
        assert c.current_image()['name'] == 'fake-a'                        # as its command line says
        assert c.submit(make_prog(c.get_config(), reps=10, loop=2)).wait(10)['outcome'] == 'complete'
        assert abs(c.status()['open_files']['open'] - files[0]) <= 1 and proc.poll() is None
        c.close()
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    assert proc.returncode == 0 and 'Traceback' not in err, err


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='needs prlimit')
def test_cli_restart_without_file_handles(tmp_path):
    """A server with no file handle left still lets a client in, twice, and restarts when asked."""
    import resource
    tf = str(tmp_path / 'token')
    assert _run_cli(['new-token', tf]).returncode == 0
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, '-m', 'qick.boardserver', '--fake', '--token-file', tf,
                             '--image-dir', str(tmp_path / 'img'), '--port', str(port), '--host', '127.0.0.1',
                             '--lock-file', str(tmp_path / 'lock')],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert 'ready on port' in proc.stdout.readline()
        old = resource.prlimit(proc.pid, resource.RLIMIT_NOFILE)
        used = [int(f) for f in os.listdir('/proc/%d/fd' % proc.pid)]
        assert sorted(used) == list(range(len(used)))                   # no gap: the limit below leaves none free
        resource.prlimit(proc.pid, resource.RLIMIT_NOFILE, (len(used), old[1]))
        for _ in range(2):
            c = BoardClient('127.0.0.1', port, token_file=tf, label='last')
            with pytest.raises(BoardError) as e:
                c.load_image('fake-b')
            assert 'Too many open files' in str(e.value)
            last = c
            if _ == 0:
                c.close()
        assert last.restart_server(reason='no handles')['cancelled_jobs'] == []
        resource.prlimit(proc.pid, resource.RLIMIT_NOFILE, old)
        assert 'ready on port %d' % port in proc.stdout.readline()
        c = BoardClient('127.0.0.1', port, token_file=tf, label='after')
        c.load_image('fake-b')
        assert c.current_image()['name'] == 'fake-b'
        c.close()
    finally:
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    assert 'using the spare one' in err


# --- the environment a board needs --------------------------------------------

def test_missing_board_environment():
    from qick.boardserver.__main__ import missing_board_environment as missing
    assert missing({'XILINX_XRT': '/usr', 'BOARD': 'ZCU216'}) is None
    text = missing({'BOARD': 'ZCU216'})
    assert 'XILINX_XRT' in text and 'No Devices Found' in text and '/etc/environment' in text and 'BOARD (' not in text
    assert 'BOARD (' in missing({'XILINX_XRT': ''}) and 'XILINX_XRT (' in missing({'XILINX_XRT': ''})


@pytest.mark.parametrize('fake', [True, False])
def test_start_says_that_xilinx_xrt_is_missing(tmp_path, fake):
    """Without --fake (and with no image to load, so nothing touches hardware) the start says it; the fake board does not."""
    subprocess.run([sys.executable, '-m', 'qick.boardserver', 'new-token', str(tmp_path / 'tok')], check=True,
                   stdout=subprocess.DEVNULL)
    env = {k: v for k, v in os.environ.items() if k not in ('XILINX_XRT', 'BOARD')}
    p = subprocess.Popen([sys.executable, '-m', 'qick.boardserver', '--host', '127.0.0.1', '--port', '0', '--token-file',
                          str(tmp_path / 'tok'), '--image-dir', str(tmp_path / 'img'), '--lock-file', str(tmp_path / 'lock')]
                         + (['--fake'] if fake else []), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        assert 'ready' in p.stdout.readline()
    finally:
        p.terminate()
        err = p.communicate(timeout=30)[1]
    assert ('NOT SET in the environment: XILINX_XRT' in err) is not fake


@pytest.mark.skipif(not os.path.exists('/bin/bash'), reason='needs bash')
def test_start_script_sources_the_environment(tmp_path):
    """slab/board/qick-boardserver.sh with its two places moved to a test directory."""
    text = open(os.path.join(REPO, 'slab', 'board', 'qick-boardserver.sh')).read()
    prof = tmp_path / 'profile.d'
    prof.mkdir()
    (tmp_path / 'environment').write_text('XILINX_XRT=/usr\nPATH="%s"\n' % os.environ['PATH'])
    (prof / 'a.sh').write_text('false\nexport BOARD=ZCU216 SEEN_ARGS="$#"\n')
    py = tmp_path / 'py'
    py.write_text('#!/bin/bash\necho "$XILINX_XRT|$BOARD|$SEEN_ARGS|$*|$#"\n')
    py.chmod(0o755)
    sh = tmp_path / 's.sh'
    sh.write_text(text.replace('/etc/environment', str(tmp_path / 'environment')).replace('/etc/profile.d', str(prof)))
    out = subprocess.run(['/bin/bash', str(sh), '--port', '1', '--soc-kwargs', '{"a": 1}'], capture_output=True, text=True,
                         env={'QICK_PYTHON': str(py), 'PATH': '/usr/bin:/bin'})
    assert out.stdout.strip() == '/usr|ZCU216|0|-m qick.boardserver --port 1 --soc-kwargs {"a": 1}|6', out.stderr


@pytest.mark.parametrize('name,want', [('fake-b', 'image fake-b loaded'), (5, 'must be the name of an image')])
def test_start_image_of_the_config_file_wins(tmp_path, name, want):
    import subprocess
    import sys
    import time
    cfg, out = tmp_path / 'c.json', tmp_path / 'log'
    cfg.write_text(json.dumps({'image_dir': str(tmp_path / 'img'), 'lock_file': str(tmp_path / 'lock'), 'port': 0,
                               'host': '127.0.0.1', 'start_image': name}))
    with open(out, 'w') as f:
        p = subprocess.Popen([sys.executable, '-u', '-m', 'qick.boardserver', '--fake', '--insecure-fake', '--config',
                              str(cfg), '--load', 'fake-a'], stdout=f, stderr=subprocess.STDOUT)
    try:
        end = time.time() + 30
        while time.time() < end and want not in out.read_text() and p.poll() is None:
            time.sleep(0.1)
        p.poll()
        assert want in out.read_text() and 'image fake-a loaded' not in out.read_text()
    finally:
        p.kill()
        p.wait()


# --- room for the bitstream (boardmem) ----------------------------------------

class FakeKernel:
    """answers: what successive trial allocations return."""
    def __init__(self, answers):
        self.answers, self.rooms, self.sizes = list(answers), 0, []

    def memory(self):
        from qick.boardserver.boardmem import LoadMemory

        def allocate(n):
            self.sizes.append(n)
            return self.answers.pop(0)

        def make_room():
            self.rooms += 1
        return LoadMemory(allocate=allocate, make_room=make_room,
                          read=lambda: {'cma_total': 128 << 20, 'cma_free': 30 << 20, 'largest_free': None})


@pytest.mark.parametrize('image', ['fake-b', 'fake-rf'])
def test_load_refused_without_contiguous_memory(tmp_path, image):
    b = Board(tmp_path)
    try:
        c = b.client()
        soc, before = b.backend.soc, c.status()['image']
        k = FakeKernel([False, False])
        b.backend.memory = k.memory()
        with pytest.raises(BoardError) as e:
            c.load_image(image)
        assert e.value.code == 'low_memory'
        assert k.rooms == 1
        assert b.backend.soc is soc and c.status()['image'] == before       # the old image still runs
        last = c.status()['load_history'][-1]
        assert last['state'] == 'refused' and last['error']['code'] == 'low_memory'
        assert last['memory']['needed'] == k.sizes[0] > 0
        b.backend.memory = FakeKernel([False, True]).memory()               # room after dropping caches
        rec = c.load_image(image)
        assert rec['name'] == image and rec['memory']['made_room'] is True
    finally:
        b.close()


def test_load_tries_again_when_the_kernel_refuses(tmp_path):
    """The check passed, the FPGA manager still got no memory: make room, once more; a second refusal is the error."""
    b = Board(tmp_path)
    try:
        c = b.client()
        k = FakeKernel([True, True])
        b.backend.memory = k.memory()
        real, fails = b.backend._factory, [1]

        def factory(bit, download):
            if fails and fails.pop():
                raise OSError(12, 'Cannot allocate memory')
            return real(bit, download)
        b.backend._factory = factory
        rec = c.load_image('fake-b')
        assert rec['name'] == 'fake-b' and k.rooms == 1 and 'Cannot allocate' in rec['memory']['first_try']
        fails[:] = [1, 1]
        with pytest.raises(BoardError) as e:
            c.load_image('fake-a')
        assert e.value.code == 'image_load_failed'
    finally:
        b.close()


def test_memory_check_that_breaks_does_not_stop_a_load():
    from qick.boardserver.boardmem import LoadMemory

    def broken(n):
        raise AttributeError('another PYNQ')
    rec = LoadMemory(allocate=broken, make_room=lambda: None, read=dict).check(100)
    assert rec['ok'] is None and 'another PYNQ' in rec['check_failed']


def test_status_tells_the_boards_memory(tmp_path):
    b = Board(tmp_path)
    try:
        assert b.client().status()['board']['uptime_s'] > 0
    finally:
        b.close()


def test_old_buffers_go_after_the_new_image_is_in(tmp_path, monkeypatch):
    """The old firmware may still write into its buffers, so they are kept until other firmware is in the fabric."""
    from qick.boardserver import backend as BE
    b = Board(tmp_path)
    try:
        c, seen = b.client(), []
        monkeypatch.setattr(BE.dma, 'live', lambda: ['buffer of the old image'])
        real = b.backend._factory

        def factory(bit, download):
            seen.append(list(b.backend._old_buffers))
            return real(bit, download)
        b.backend._factory = factory
        c.load_image('fake-b')
        assert seen == [['buffer of the old image']] and b.backend._old_buffers == []
    finally:
        b.close()
