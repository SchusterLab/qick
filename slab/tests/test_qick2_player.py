"""QICK II tone-player emulator (qick.qick2.player_emu): replay against the Lean model,
and worked examples.

* Replay: ``data/qick2_player_traces.json.gz`` holds runs exported from the Lean model
  (``slab/verify/qick2-player``: ``lake exe player export 300 20261129 FILE``, then gzip) with the
  model's full record (every pulse start with all its fields, every block boundary,
  command start, lookup, underrun, out-of-order entry and FIFO gap), its flags and its
  first fault. The emulator must reproduce each record exactly.
* The player runs kE = 16 cycles ahead of time; a start command takes effect cnotice = 24
  cycles after it is sent (``C`` below).
* Examples: a long randomized-benchmarking-like sequence with a pulse on every clock;
  active reset by result lookup with no conductor; a nested delay-by-frequency sweep
  stepped by loop counters with no commands between steps; a chirp checked against the
  closed form.

Run:  .venv/bin/python -m pytest slab/tests/test_qick2_player.py
"""
import gzip
import json
import os
import random
import sys
from fractions import Fraction

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
# this checkout's library first (the shared venv may point at another worktree)
sys.path.insert(0, os.path.join(HERE, '..', '..', 'qick_lib'))

from qick.qick2.player_emu import (  # noqa: E402
    Cfg, Tables, Player, Slot, Stop, Fixed, Lookup, Loop, Inp, Cmd, Ev, Entry, Block, tri,
    tables_from_json, inputs_from_json, cfg_from_json, played, owner, Bounds, static_check)

TRACES = os.path.join(HERE, 'data', 'qick2_player_traces.json.gz')
C = Cfg().cnotice           # a start command at cycle 0 starts its block at C


# --- replay against the Lean model ------------------------------------------------------

def _rec_from_json(r):
    if r[0] == 'pulse':
        return ('pulse', Ev(**r[1]))
    return tuple(r)


def _load_traces():
    with gzip.open(TRACES, 'rt') as f:
        return json.load(f)


def test_replay_lean_traces():
    cases = _load_traces()
    assert len(cases) >= 300
    npulses = nfault = 0
    for case in cases:
        tb = tables_from_json(case)
        res = Player(tb).run(case['ncycles'], inputs_from_json(case))
        exp = case['expect']
        want = [_rec_from_json(r) for r in exp['log']]
        assert res.log == want, case['name']
        assert vars(res.flags) == exp['flags'], case['name']
        first = None if res.first is None else vars(res.first)
        assert first == exp['first'], case['name']
        npulses += len(res.pulses)
        nfault += res.flags.any()
    # the export mixes clean and faulty runs, and plays many pulses
    assert 50 < nfault < len(cases) - 50 and npulses > 3000


# --- passing over waits changes nothing --------------------------------------------------

def _waits_case(rng, ledger):
    """Random tables and commands with long waits in them: some clean, many with a fault."""
    cfg = Cfg(ledger=ledger, nFrames=3)
    tb = Tables(cfg)
    n = [tb.pulse(freq=rng.getrandbits(32), phase=rng.getrandbits(32), gain=rng.randrange(30000), dur=16 * rng.choice([1, 3, 40]), frame=rng.randrange(3),
                  inc=rng.getrandbits(32), when=rng.choice(['none', 'before', 'after', 'set']), toff=rng.choice([None, None, None, 1])) for _ in range(6)]
    nb = 5
    for b in range(nb):
        L, k = rng.choice([30, 100, 700, 3000]), rng.choice([0, 1, 2, 5, 45])
        dts = sorted(rng.sample(range(L), min(k, L)))
        nxt = rng.choice([Stop(), Stop(), Fixed(rng.randrange(nb)), Lookup((0,), (rng.randrange(nb), None)), Loop(rng.randrange(3), rng.randrange(1, 4), rng.randrange(nb), None)])
        tb.block([(rng.choice(n), d) for d in dts], length=L, reps=rng.choice([1, 1, 2, 4]), lvl=rng.choice([None, 0, 1]), next=nxt)
    tb.step(1, 0, rng.choice([0, 2, 50]))
    if ledger and rng.random() < 0.3:
        tb.frame_load([1, 2, 3], [0, rng.randrange(9), 0])
    inputs, t = {}, rng.randrange(5)
    for _ in range(rng.randrange(1, 8)):
        c = rng.choice(['start', 'at', 'at', 'slot', 'slot_at', 'frame', 'bus'])
        i = inputs.setdefault(t, Inp(cmds=[], bus=[]))
        late = rng.choice([-5, 0, 3, 40, 900, 5000])
        if c == 'start':
            i.cmds.append(Cmd.start(rng.randrange(nb)))
        elif c == 'at':
            i.cmds.append(Cmd.start_at(rng.randrange(nb), t + cfg.cnotice + late))
        elif c == 'slot':
            i.cmds.append(Cmd.slot(1, rng.randrange(60)))
        elif c == 'slot_at':
            i.cmds.append(Cmd.slot_at(1, rng.randrange(60), t + cfg.kE + late))
        elif c == 'frame':
            i.cmds.append(Cmd('frame', rng.randrange(3), rng.getrandbits(32)))
        else:
            i.bus.append((0, rng.random() < 0.5))
        t += rng.choice([1, 20, 64, 65, 66, 200, 2500])
    return tb, inputs, t + 6000


@pytest.mark.parametrize("part", range(4))
def test_passing_over_waits_changes_nothing(part):
    rng, skipped, faults, pulses = random.Random(100 + part), 0, 0, 0
    for _ in range(60):
        tb, inputs, n = _waits_case(rng, rng.random() < 0.5)
        a, b = Player(tb), Player(tb)
        steps = []
        step = b.step
        b.step = lambda inp=None: (steps.append(0), step(inp))[1]
        x, y = a.run(n, inputs, jump=False), b.run(n, inputs)
        assert x.log == y.log and vars(x.flags) == vars(y.flags) and x.first == y.first and a.t == b.t == n
        assert (a.frames, a.base, a.busy, a.hz) == (b.frames, b.base, b.busy, b.hz)
        skipped, faults, pulses = skipped + n - len(steps), faults + x.flags.any(), pulses + len(x.pulses)
    assert skipped > 100000 and 5 < faults < 58 and pulses > 200


# --- a long RB-like sequence, a pulse every clock ---------------------------------------

def test_rb_pulse_every_clock():
    cfg = Cfg()
    rng = random.Random(7)
    tb = Tables(cfg)
    f = 0x12345678
    q = cfg.mask // 4                      # 90 degrees
    # gates of 16 samples (one clock): X90, Y90, X180, Y180, and virtual Z(k*90)
    # applied to the next gate's frame ('before'): frames carry the Z history
    gates = {}
    for name, ph in (('X90', 0), ('Y90', q), ('X180', 0), ('Y180', q)):
        for z in range(4):
            gates[(name, z)] = tb.pulse(freq=f, phase=ph, gain=8000, dur=16, frame=0,
                                        inc=z * q, when='before')
    seq_len = 2000
    seq, zsum = [], 0
    for _ in range(seq_len - 1):
        g = (rng.choice(['X90', 'Y90', 'X180', 'Y180']), rng.randrange(4))
        seq.append(g)
        zsum += g[1]
    # last gate undoes the accumulated virtual Z, so every shot starts at frame 0
    seq.append(('X90', (-zsum) % 4))
    shots = 5
    b = tb.block([(gates[g], k) for k, g in enumerate(seq)], length=seq_len, reps=shots)
    ncyc = seq_len * shots
    res = Player(tb).run(C + ncyc + 3, {0: Inp(cmds=[Cmd.start(b)])})
    assert not res.flags.any() and res.first is None
    evs = res.pulses
    assert [e.t for e in evs] == list(range(C, C + ncyc))   # one start on every clock
    frame = 0
    for i, e in enumerate(evs):
        g = seq[i % seq_len]
        frame = (frame + g[1] * q) % cfg.mask
        assert e.frame == frame
        assert e.tAbs == e.t * cfg.spc
        assert e.phase == (f * e.tAbs + frame + (q if g[0][0] == 'Y' else 0)) % cfg.mask
        if i % seq_len == 0:
            assert frame == g[1] * q % cfg.mask       # frame back at 0 before each shot


# --- active reset by result lookup, no conductor ----------------------------------------

def _active_reset(late_result=False, start_state=1, max_rounds=5, lat=None):
    """Drive tone: MEAS waits for the result; bit 0 = 1 -> PI then MEAS again,
    0 -> EXPT. The readout is the test's environment: it writes the qubit state on bit 0
    at a fixed latency into each MEAS iteration (its scheduled start + lat). A result is
    valid if written in [start - kE, end - dlead] = [start - 16, start + 36]."""
    cfg = Cfg()
    tb = Tables(cfg)
    pi = tb.pulse(freq=777, gain=30000, dur=64)
    x90 = tb.pulse(freq=777, gain=15000, dur=32)
    MEAS, PI, EXPT = 0, 1, 2
    tb.block([], length=60, next=Lookup((0,), (EXPT, PI)))
    tb.block([(pi, 0)], length=6, next=Fixed(MEAS))
    tb.block([(x90, 0)], length=4, next=Stop())
    p = Player(tb)
    p.reset()
    state = start_state
    if lat is None:
        lat = 45 if late_result else 30      # readout latency into the MEAS window
    meas_starts, seen = [], 0
    for t in range(500):
        inp = Inp(cmds=[Cmd.start(MEAS)] if t == 0 else [])
        # the environment: qubit flips on each pi pulse; readout reports it
        if p.mode is not None and p.mode.b == MEAS and p.mode.base not in meas_starts:
            meas_starts.append(p.mode.base)
        for s0 in meas_starts:
            if t == s0 + lat:
                inp.bus.append((0, state == 1))
        p.step(inp)
        for e in [r[1] for r in p.log[seen:] if r[0] == 'pulse']:
            if e.pulse == pi:
                state ^= 1
        seen = len(p.log)
    return p, state


def test_active_reset_lookup():
    for s0 in (0, 1):
        p, state = _active_reset(start_state=s0)
        assert not p.flags.any(), s0
        evs = [r[1] for r in p.log if r[0] == 'pulse']
        assert [e.pulse for e in evs] == [0] * s0 + [1]     # pi only if excited, then x90
        assert state == 0
        # the pulses sit at fixed offsets from the scheduled branch times
        if s0 == 1:
            assert evs[0].t == C + 60 and evs[1].t == C + 60 + 6 + 60
        else:
            assert evs[0].t == C + 60
        # each lookup is decided dlead (24) cycles before the branch time, from valid bits
        decides = [r for r in p.log if r[0] == 'decide']
        assert decides and all(r[4] and r[3] + 24 == r[2] for r in decides)


def test_active_reset_result_too_late_is_flagged():
    # the result arrives 45 cycles into a 60-cycle window: stale at the decision (36)
    p, _ = _active_reset(late_result=True)
    assert p.flags.stale and p.first.kind == 'stale' and p.first.t == C + 36


def test_active_reset_decision_lead_edge():
    # a result written in the decision cycle (start + 36) counts; one cycle later it does
    # not; one written 15 cycles before the start (after the iteration was entered) counts
    for lat, stale in ((36, False), (37, True), (-15, False)):
        p, _ = _active_reset(start_state=1, lat=lat)
        assert p.flags.stale == stale and p.flags.late is False, lat


# --- nested delay-by-frequency sweep, stepped in the player -----------------------------

def test_nested_sweep_no_commands():
    """Ramsey-like: pi/2, wait (swept by slot 0 on level 0), pi/2; frequency swept by
    slot 1 on level 1. One block: its repeats step the delay; its Loop steps the
    frequency. One start command, nothing after."""
    cfg = Cfg()
    tb = Tables(cfg)
    nd, nf = 7, 5
    d0, dd = 5, 3                            # delay in cycles: d0 + k*dd
    f0, df = 10_000_000, 250_000
    x2a = tb.pulse(freq=Slot(1), gain=9000, dur=16)
    x2b = tb.pulse(freq=Slot(1), gain=9000, dur=16, toff=0)
    length = 1 + d0 + (nd - 1) * dd + 1 + 4  # longest delay + both pulses + gap
    b = tb.block([(x2a, 0), (x2b, 1)], length=length, reps=nd, lvl=0)
    tb.blocks[b].next = Loop(lvl=1, count=nf, body=b, exit=None)
    tb.step(0, 0, dd)      # slot 0 (time offset) steps by dd per repeat
    tb.step(1, 1, df)      # slot 1 (frequency) steps by df per outer loop
    inputs = {0: Inp(cmds=[Cmd.slot(0, d0), Cmd.slot(1, f0), Cmd.start(b)])}
    p = Player(tb)
    res = p.run(C + nd * nf * length + 5, inputs)
    assert not res.flags.any()
    evs = res.pulses
    assert len(evs) == 2 * nd * nf
    for i in range(nf):
        for k in range(nd):
            a, bb = evs[2 * (i * nd + k)], evs[2 * (i * nd + k) + 1]
            base = C + (i * nd + k) * length
            assert a.t == base and bb.t == base + 1 + d0 + k * dd
            assert a.freq == bb.freq == f0 + i * df
    # after the sweep the loop counters are back at zero
    assert all(v == 0 for v in p.cnt.values()) and p.mode is None


def test_sweep_offset_past_block_is_late():
    """A swept time offset that pushes an entry past the block's end is flagged."""
    cfg = Cfg()
    tb = Tables(cfg)
    x = tb.pulse(freq=1, dur=16, toff=0)
    b = tb.block([(x, 0)], length=4, reps=4, lvl=0)
    tb.step(0, 0, 2)                         # offsets 0, 2, 4 (= length: late), 6
    res = Player(tb).run(40, {0: Inp(cmds=[Cmd.start(b)])})
    assert res.flags.late and res.first.kind == 'late'


# --- chirp against the closed form ------------------------------------------------------

def test_chirp_closed_form_exact():
    """rf = 0: every sample's phase is phi0 + f0 n + r n(n-1)/2 mod 2^pw exactly, which is
    the running sum of the per-sample frequencies (phase(n+1) - phase(n) = freq(n))."""
    cfg = Cfg(rf=0, spc=16, pw=32)
    tb = Tables(cfg)
    f0, r, dur = 0x01000000, 0x00001234, 1000
    ch = tb.pulse(freq=f0, frate=r, dur=dur, phase=0, rampEnd='toFrame')
    f1 = (f0 + r * dur) % cfg.mask            # the chirp's final frequency, freq(dur)
    flat = tb.pulse(freq=f1, dur=16)
    nclk, sub = divmod(dur, cfg.spc)          # the flat pulse starts on a sub-clock offset
    b = tb.block([(ch, 0), (flat, nclk, sub)], length=nclk + 1)
    res = Player(tb).run(C + nclk + 8, {3: Inp(cmds=[Cmd.start(b)])})
    assert not res.flags.any()
    e, e2 = res.pulses
    M = cfg.mask
    ph = e.phase
    for n in range(dur):
        assert e.phase_at(cfg, n) == ph
        assert e.phase_at(cfg, n) == (e.phase + f0 * n + r * n * (n - 1) // 2) % M
        assert e.freq_at(cfg, n) == (f0 + r * n) % M
        ph = (ph + e.freq_at(cfg, n)) % M
    # start phase on the absolute-time rule, ramp defined from the pulse's start
    assert e.phase == f0 * e.tAbs % M
    # continuous end: the frame moved so that a pulse at the FINAL frequency f1 that
    # starts where the chirp ends continues its phase (here exactly at sample dur)
    assert e.freq_at(cfg, dur) == f1
    assert e.q == (r * tri(dur) - (f1 - f0) * (e.tAbs + dur)) % M and e2.frame == e.q
    assert e2.tAbs == e.tAbs + dur
    assert e2.phase == e.phase_at(cfg, dur)


def test_chirp_to_frame_final_frequency_rf16():
    """rf = 16, a down-chirp, a sub-clock start: the pulse after a toFrame chirp, at the
    chirp's final frequency freq(dur), starts with the phase the chirp would have at
    sample dur, wherever the chirp started."""
    cfg = Cfg()          # rf = 16
    f0, r, dur = 987654321, (-123457) % cfg.emask, 333
    for start_sub in (0, 5):
        tb = Tables(cfg)
        ch = tb.pulse(freq=f0, frate=r, dur=dur, phase=77, rampEnd='toFrame')
        f1 = ((f0 << cfg.rf) + r * dur) % cfg.emask >> cfg.rf
        flat = tb.pulse(freq=f1, dur=16, phase=77)
        nclk, sub = divmod(start_sub + dur, cfg.spc)
        b = tb.block([(ch, 0, start_sub), (flat, nclk, sub)], length=nclk + 1)
        res = Player(tb).run(C + nclk + 8, {3: Inp(cmds=[Cmd.start(b)])})
        assert not res.flags.any()
        e, e2 = res.pulses
        assert e.freq_at(cfg, dur) == f1
        assert e2.tAbs == e.tAbs + dur
        assert e2.phase == e.phase_at(cfg, dur)


def test_chirp_to_frame_start_frequency():
    """toFrameStart: the pulse after the chirp, at the chirp's STARTING frequency f0,
    starts with the phase the chirp would have at sample dur."""
    cfg = Cfg()          # rf = 16
    f0, r, dur = 987654321, 123457, 333
    for start_sub in (0, 5):
        tb = Tables(cfg)
        ch = tb.pulse(freq=f0, frate=r, dur=dur, phase=77, rampEnd='toFrameStart')
        flat = tb.pulse(freq=f0, dur=16, phase=77)
        nclk, sub = divmod(start_sub + dur, cfg.spc)
        b = tb.block([(ch, 0, start_sub), (flat, nclk, sub)], length=nclk + 1)
        res = Player(tb).run(C + nclk + 8, {3: Inp(cmds=[Cmd.start(b)])})
        assert not res.flags.any()
        e, e2 = res.pulses
        assert e2.tAbs == e.tAbs + dur
        assert e2.phase == e.phase_at(cfg, dur)


# --- timed slot writes (rule 20) --------------------------------------------------------

def _slot_sweep(cmds_at):
    """Block b (length 40, 4 repetitions) plays one pulse whose gain is slot 0."""
    cfg = Cfg()
    tb = Tables(cfg)
    x = tb.pulse(freq=1, gain=Slot(0), dur=16)
    b = tb.block([(x, 0)], length=40, reps=4)
    inputs = {0: Inp(cmds=[Cmd.start(b)])}
    for t, cm in cmds_at.items():
        inputs.setdefault(t, Inp()).cmds.append(cm)
    return cfg, Player(tb).run(C + 4 * 40 + 4, inputs)


def test_slot_at_in_time_applies_to_its_iteration():
    """A timed write for iteration 2's start (C + 80), sent kE cycles ahead: iteration 2
    and later see it, iteration 1 does not; no flag."""
    cfg = Cfg()
    T = C + 80
    _, res = _slot_sweep({T - cfg.kE: Cmd.slot_at(0, 7, T)})
    assert not res.flags.any()
    assert [e.gain for e in res.pulses] == [0, 0, 7, 7]
    # sent long before, still held to T - kE (iteration 1 does not see it)
    _, res = _slot_sweep({2: Cmd.slot_at(0, 7, T)})
    assert not res.flags.any() and [e.gain for e in res.pulses] == [0, 0, 7, 7]


def test_slot_at_late_is_flagged_and_applies_to_the_next_pass():
    """One cycle late (inside the last kE cycles before T): the slotLate record and the late
    flag; the write applies at arrival, so iteration 2 misses it and iteration 3 has it."""
    cfg = Cfg()
    T = C + 80
    _, res = _slot_sweep({T - cfg.kE + 1: Cmd.slot_at(0, 7, T)})
    assert res.flags.late and res.first.kind == 'late' and res.first.t == T - cfg.kE + 1
    assert ('slotLate', 0, T - cfg.kE + 1) in res.log
    assert [e.gain for e in res.pulses] == [0, 0, 0, 7]


def test_slot_at_over_a_held_write_is_flagged():
    """A second timed write of the slot while the first is held: flagged; it replaces it."""
    cfg = Cfg()
    _, res = _slot_sweep({2: Cmd.slot_at(0, 7, C + 80), 3: Cmd.slot_at(0, 9, C + 120)})
    assert res.flags.late and ('slotLate', 0, 3) in res.log
    assert [e.gain for e in res.pulses] == [0, 0, 0, 9]


def test_chirp_fractional_rate_and_gain_ramp():
    """rf = 16: the phase follows the continuous form phi0 + f0 n + (r/2) n(n-1) to within
    one phase LSB (it is that form rounded down), and gain ramps linearly from g0."""
    cfg = Cfg()          # rf = 16
    tb = Tables(cfg)
    R = 1 << cfg.rf
    f0, r, dur = 123456789, 98765, 4096          # r in 2^-16 frequency LSB per sample
    g0, gr = 1000, -(3 * R) // 7                  # gain falls by 3/7 LSB per sample
    ch = tb.pulse(freq=f0, frate=r, grate=gr % (1 << (cfg.gw + cfg.rf)), gain=g0, dur=dur)
    b = tb.block([(ch, 0)], length=dur // cfg.spc + 1)
    res = Player(tb).run(C + dur // cfg.spc + 3, {0: Inp(cmds=[Cmd.start(b)])})
    (e,) = res.pulses
    M = cfg.mask
    for n in range(0, dur, 37):
        exact = Fraction(e.phase) + f0 * n + Fraction(r, R) * n * (n - 1) / 2
        got = e.phase_at(cfg, n)
        assert (got - int(exact)) % M == 0          # floor of the exact value
        assert e.gain_at(cfg, n) == (g0 * R + gr * n) // R
    assert e.grate == gr


def test_builder_rejects_bad_blocks():
    tb = Tables(Cfg())
    x = tb.pulse()
    with pytest.raises(ValueError):
        tb.block([(x, 1), (x, 1)], length=3)
    with pytest.raises(ValueError):
        tb.block([(x, 3)], length=3)


def test_late_is_flagged_when_due_not_when_resolved():
    """An entry far past its block's end is flagged when the expander emits it, ahead of
    time (the block, started at 24, is entered at 8 and its entries emitted from 10), and
    a start command behind an endless chain at its due cycle (its time - kE): neither
    waits to be resolved before it is seen."""
    tb = Tables(Cfg())
    x = tb.pulse(dur=16)
    tb.sched = [Entry(x, 500)]                       # raw tables: the builder would refuse
    tb.blocks = [Block(0, 1, 2)]                      # entry at dt 500 in a 2-cycle block
    res = Player(tb).run(30, {0: Inp(cmds=[Cmd.start(0)])})
    assert res.flags.late and res.first.t == 10 and not res.pulses
    assert ('order', 0, 0, 524, 10) in res.log
    tb2 = Tables(Cfg())
    y = tb2.pulse(dur=16)
    b = tb2.block([(y, i) for i in range(6)], length=6, next=Fixed(0))  # plays forever
    res = Player(tb2).run(40, {0: Inp(cmds=[Cmd.start(b)]), 4: Inp(cmds=[Cmd.start(b)])})
    assert res.first.kind == 'late' and res.first.t == 4 + C - 16
    assert [e.t for e in res.pulses] == list(range(C, 40))


def test_minimum_block_length():
    """The builder refuses a fixed or loop link out of a block shorter than lmin (6), a
    lookup out of one shorter than dlead - kE (8), and any block shorter than 2; in raw
    tables a fixed link out of a 2-cycle block is taken lmin cycles after the block was
    entered (14, due at 10), late, and its successor's first record misses its start:
    the dispatcher flags the gap at 26 and starts it at 28."""
    tb = Tables(Cfg())
    x = tb.pulse(dur=16)
    with pytest.raises(ValueError):
        tb.block([(x, 0)], length=2, next=Fixed(0))
    with pytest.raises(ValueError):
        tb.block([(x, 0)], length=7, next=Lookup((0,), (None, None)))
    with pytest.raises(ValueError):
        tb.block([(x, 0)], length=1, next=Stop())
    tb.block([(x, 0)], length=2, next=Stop())                  # a stop needs no successor
    tb.block([(x, 0)], length=8, next=Lookup((0,), (None, None)))
    tb.sched = [Entry(x, 0)]
    tb.blocks = [Block(0, 1, 2, next=Fixed(1)), Block(0, 1, 4)]
    res = Player(tb).run(40, {0: Inp(cmds=[Cmd.start(0)])})
    assert res.first.kind == 'late' and res.first.t == 14
    assert ('gap', 1, 26, 26) in res.log
    assert [(e.t, e.sched) for e in res.pulses] == [(24, 24), (28, 26)]


def test_one_boundary_per_two_cycles():
    """A boundary or a command start in the cycle after another waits one cycle (rule
    18): the second iteration of a 1-cycle block is entered at 10, not 9 (late), though
    its record is still in time; a start command due one cycle after a chain's stop is
    late; in the stop's own cycle it is on time."""
    tb = Tables(Cfg())
    x = tb.pulse(dur=16)
    tb.sched = [Entry(x, 0)]
    tb.blocks = [Block(0, 1, 1, reps=2)]
    res = Player(tb).run(40, {0: Inp(cmds=[Cmd.start(0)])})
    assert res.first.kind == 'late' and res.first.t == 10 and [e.t for e in res.pulses] == [24, 25]
    tb2 = Tables(Cfg())
    y = tb2.pulse(dur=16)
    b = tb2.block([(y, 0)], length=4)
    for t2, late in ((4, False), (5, True)):
        res = Player(tb2).run(50, {0: Inp(cmds=[Cmd.start(b)]), t2: Inp(cmds=[Cmd.start(b)])})
        assert res.flags.late == late and [e.t for e in res.pulses] == [24, t2 + C], t2


def test_command_notice():
    """A start command with an explicit time arriving less than cnotice (24) cycles ahead
    is late at its arrival (a 'short' record) and never starts early: its block word is
    read in 8 cycles, so its first record cannot start before 24; with 24 or more it
    starts on time."""
    tb = Tables(Cfg())
    x = tb.pulse(dur=16)
    b = tb.block([(x, 0)], length=4)
    for notice in (0, 12, 23, 24, 30):
        res = Player(tb).run(60, {2: Inp(cmds=[Cmd.start_at(b, 2 + notice)])})
        short = notice < 24
        assert res.flags.late == short, notice
        assert [e.t for e in res.pulses] == [max(2 + notice, 24)], notice
        if short:
            assert res.first.t == 2 and res.log[0][0] == "short", notice


def test_slot_write_notice():
    """A slot write is seen by the iterations entered after it: those that start kE (16)
    or more cycles later. The block starts at 24 (entered at 8)."""
    for tw, seen in ((8, True), (9, False)):
        tb = Tables(Cfg())
        x = tb.pulse(dur=16, gain=Slot(0))
        b = tb.block([(x, 0)], length=4)
        res = Player(tb).run(40, {0: Inp(cmds=[Cmd.start(b)]), tw: Inp(cmds=[Cmd.slot(0, 77)])})
        assert [e.gain for e in res.pulses] == [77 if seen else 0], tw


# --- driver (qick2_player_axi) ------------------------------------------------------------

def test_driver_pulse_list_and_commands():
    """compile_pulses builds emulator tables; command words decode to the emulator's
    commands (times shifted to model time); a timed slot write sent kE ahead is in time,
    one cycle later it is flagged; today's wave words (conf bit 15 clear) are not
    player commands."""
    from qick.qick2 import player_drv as drv
    cfg = drv.default_cfg()
    tb, b = drv.compile_pulses([dict(t=0, freq=5, gain=Slot(0), env=0, dur=16),
                                dict(t=2, freq=7, gain=100, env=1, dur=32)], cfg, reps=3, length=8)
    assert tb.blocks[b].len == 8 and tb.blocks[b].reps == 3 and len(tb.pulses) == 2
    assert all(p.rampEnd == "coherent" for p in tb.pulses)
    tb2, _ = drv.compile_pulses([dict(t=0, freq=5, gain=1, dur=64, frate=9, rampEnd="toFrame")], cfg)
    assert tb2.pulses[0].frate == 9 and tb2.pulses[0].rampEnd == "toFrame"
    ops = drv.load_ops(tb)
    commits = [o for o in ops if o[0] == "w" and o[1] == drv.COMMIT]
    # 2 pulses, 2 entries, 1 block, 0 targets, 4 x 3 steps, depths
    assert len(commits) == 2 + 2 + 1 + 12 + 1
    w = drv.cmd_slot_at(0, 9000, 1000)
    assert drv.decode(w, cfg) == ([Cmd.slot_at(0, 9000, 1000)], [])
    assert drv.decode(drv.cmd_bits(0b101, 0b100), cfg) == ([], [(0, False), (2, True)])
    assert drv.decode(drv.cmd_start_at(3, 1 << 40), cfg) == ([Cmd.start_at(3, 1 << 40)], [])
    assert drv.decode(0x1234 << 120, cfg) == ([], [])          # a v6 wave word: passed through
    assert drv.tproc_wave_regs(w)["conf"] >> 15 == 1
    base, t0 = 30, 20
    start = base + 1 + cfg.cnotice
    for late, want in ((False, [20000, 20000, 9000]), (True, [20000, 20000, 20000])):
        T3 = start + 16
        sched = [(base, drv.cmd_slot(0, 20000)), (base + 1, drv.cmd_start(b)),
                 (T3 - cfg.kE + (1 if late else 0), drv.cmd_slot_at(0, 9000, T3))]
        res = Player(tb).run(120, drv.cmd_inputs(sched, cfg, t0))
        assert [e.gain for e in res.pulses if e.addr == 0] == want
        assert res.flags.late == late and any(r[0] == "slotLate" for r in res.log) == late


def test_lab_head_phase_after_chirp():
    """The lab head's rule: after a chirp, "the phase should be what the phase would have
    been if the starting frequency had been running the whole time, i.e. sin(w0 (t - t0))".
    Pulse at w0, chirp w0 -> w1, later pulse at w0: with the default ramp end (coherent) the
    later pulse's samples equal those of an uninterrupted w0 tone from the same reference,
    sample for sample (candidate B's bit model, numerics.cand_rtl_output; flat envelope).
    The two frame-moving ramp ends do not give it. The chirp starts at the coherent w0
    phase and leads it by floor(frate tri(n) / R). (Through the player RTL and the
    generator core: slab/sim/qick2_player/chirp_check.py.)"""
    np = pytest.importorskip("numpy")
    sys.path.insert(0, os.path.join(HERE, '..', 'sim', 'qick2_generator'))
    import numerics
    from qick.qick2.player_emu import Pulse
    assert Pulse().rampEnd == "coherent"                     # the default
    cfg = Cfg()
    w0, frate, cdur = 0x0A3D70A4, 0x0014_0000_1235, 165
    M = cfg.mask

    def samples(e, n0, n1):
        ph = [(e.phase + e.freq * n + ((e.frate * (n * (n - 1) // 2)) % cfg.emask >> cfg.rf)) % M
              for n in range(n0, n1)]
        return list(numerics.cand_rtl_output(np.array(ph), 30000, 0, e.gain))

    def run(prog):
        tb = Tables(cfg)
        ents = [(tb.pulse(freq=w0, gain=20000, dur=d, **kw), at) for at, d, kw in prog]
        tb.block(ents, length=30)
        return Player(tb).run(80, {0: Inp(cmds=[Cmd.start(0)])}).pulses

    ref = run([(0, 30 * 16, {})])[0]
    for re, want in (("coherent", True), ("toFrame", False), ("toFrameStart", False)):
        p0, ch, p2 = run([(0, 64, {}), (6, cdur, dict(frate=frate, rampEnd=re)), (20, 64, {})])
        k = p2.tAbs - ref.tAbs
        assert (samples(p2, 0, 64) == samples(ref, k, k + 64)) == want, re
        assert ch.phase == (w0 * ch.tAbs + p0.frame + p0.ph0) % M          # chirp starts coherent
        k = ch.tAbs - ref.tAbs
        lead = [((ch.phase + ch.freq * n + ((frate * (n * (n - 1) // 2)) % cfg.emask >> cfg.rf))
                 - (ref.phase + w0 * (k + n))) % M for n in range(cdur)]
        assert lead == [(frate * (n * (n - 1) // 2)) % cfg.emask >> cfg.rf for n in range(cdur)]


def test_driver_tproc_time_commands():
    """startAt / slotAt with a tProc time: the word's flag, and the conversion
    ceil(num T / den) that the wrapper's qick2_tconv computes (xsim: tb_tconv.sv)."""
    from qick.qick2 import player_drv as drv
    num, den = drv.ZCU216_RATIO
    rng = random.Random(5)
    for T in [0, 1, 27, 28, 29, 120, 131, (1 << 48) - 1] + [rng.randrange(1 << 48) for _ in range(200)]:
        f = drv.tproc_to_player(T, num, den)
        assert f == -(-Fraction(num * T, den) // 1)
        assert f - 1 < Fraction(num * T, den) <= f
    cfg = drv.default_cfg()
    w = drv.cmd_start_at(5, 120, tproc=True)
    assert (w >> 152) & 0xFFF == 5 | drv.TPROC_FLAG
    (c,), _ = drv.decode(w, cfg, (num, den))
    assert (c.kind, c.a, c.b) == ("startAt", 5, drv.tproc_to_player(120, num, den))
    (c,), _ = drv.decode(drv.cmd_slot_at(2, 9000, 131, tproc=True), cfg, (num, den))
    assert (c.kind, c.a, c.b, c.c) == ("slotAt", 2, 9000, drv.tproc_to_player(131, num, den))
    (c,), _ = drv.decode(drv.cmd_start_at(5, 120), cfg, (num, den))     # player time: unchanged
    assert c.b == 120


# --- the overlap rule (the lab head, 2026-11-30: an overlap is an error) -------------------

def test_overlap_rule_against_lean_traces():
    """The Lean export carries, per run, the samples each pulse plays (newer wins) and the
    static check's verdict (slot values unbounded); the emulator agrees on every run. With
    overlapOK off the flag is set exactly when some pulse was cut, and the sample-by-sample
    owner gives each pulse exactly its played samples."""
    cases = _load_traces()
    acc = cut = 0
    for case in cases:
        tb = tables_from_json(case)
        res = Player(tb).run(case['ncycles'], inputs_from_json(case))
        exp = case['expect']
        ps = res.pulses
        assert res.played() == exp['played'], case['name']
        assert (static_check(tb) == []) == exp['staticOK'], case['name']
        acc += exp['staticOK']
        full = res.played() == [e.dur for e in ps]
        cut += not full
        if not tb.cfg.overlapOK:
            assert res.flags.overlap == (not full), case['name']
        if ps and len(ps) < 40:
            hi = max(e.tAbs + e.dur for e in ps)
            cnt = {}
            for n in range(hi):
                o = owner(ps, n)
                if o:
                    cnt[o[0].tAbs] = cnt.get(o[0].tAbs, 0) + 1
            assert [cnt.get(e.tAbs, 0) for e in ps] == res.played(), case['name']
    assert 50 < acc < len(cases) - 50 and cut > 20


def _ovl_tables(**kw):
    cfg = Cfg(**kw)
    return cfg, Tables(cfg)


def test_overlap_zero_gap_is_legal():
    # 20 samples, then the next pulse at sample 20 (cycle 1, sub 4): no gap, no overlap
    cfg, tb = _ovl_tables()
    a = tb.pulse(freq=1, gain=100, dur=20)
    b = tb.pulse(freq=2, gain=100, dur=12)
    b0 = tb.block([(a, 0, 0), (b, 1, 4)], length=2, reps=4)
    assert static_check(tb) == []
    res = Player(tb).run(80, {0: Inp(cmds=[Cmd.start(b0)])})
    assert not res.flags.any() and len(res.pulses) == 8
    assert res.played() == [e.dur for e in res.pulses]
    # one sample earlier is an overlap, seen by the check and flagged at run time
    tb.sched[1] = Entry(b, 1, 3)
    assert static_check(tb) and 'entry 0' in static_check(tb)[0]
    res = Player(tb).run(80, {0: Inp(cmds=[Cmd.start(b0)])})
    assert res.flags.overlap and res.first.kind == 'overlap' and res.first.t == C + 1
    assert res.played()[0] == 19


def test_overlap_newer_wins_and_cut_pulse_is_not_resumed():
    """A (160 samples) is cut at B's first sample; B plays in full; C, still inside A's
    intended extent, plays in full too, and A does not come back between B and C."""
    cfg, tb = _ovl_tables()
    a = tb.pulse(freq=1, gain=100, dur=160)
    b = tb.pulse(freq=2, gain=100, dur=16)
    c = tb.pulse(freq=3, gain=100, dur=16)
    b0 = tb.block([(a, 0), (b, 2), (c, 6)], length=12)
    # the check compares consecutive entries: A with B (B with C is fine)
    assert len(static_check(tb)) == 1 and 'entry 0' in static_check(tb)[0]
    res = Player(tb).run(80, {0: Inp(cmds=[Cmd.start(b0)])})
    pa, pb, pc = res.pulses
    assert res.flags.overlap and res.first.kind == 'overlap' and res.first.t == pb.t
    # the flag compares with the scheduled end of every earlier pulse: C is counted too
    assert [f.t for f in res.faults() if f.kind == 'overlap'] == [pb.t, pc.t]
    assert res.played() == [32, 16, 16]
    t0 = pa.tAbs
    assert owner(res.pulses, t0 + 31)[0] is pa and owner(res.pulses, t0 + 32) == (pb, 0)
    assert owner(res.pulses, t0 + 60) is None     # idle: A is not resumed
    assert owner(res.pulses, t0 + 100) == (pc, 4)


def _branch_tables(spill):
    """Block 0 ends in a lookup on bit 0: target 1 starts with a pulse at once, target 2
    starts its pulse 2 cycles in. Block 0's pulse runs `spill` samples past its end."""
    cfg, tb = _ovl_tables()
    L = 10                                        # >= dlead - kE = 8
    long = tb.pulse(freq=1, gain=100, dur=L * 16 + spill)
    x = tb.pulse(freq=2, gain=100, dur=16)
    b1 = 1; b2 = 2
    tb.block([(long, 0)], length=L, next=Lookup((0,), (b2, b1)))
    tb.block([(x, 0)], length=L)
    tb.block([(x, 2)], length=L)
    return cfg, tb


def test_overlap_only_through_feedback():
    """The overlap happens only if the result is 1. The static check sees it on the tables;
    at run time it is flagged on that outcome only, deterministically (newer wins)."""
    cfg, tb = _branch_tables(spill=8)
    probs = static_check(tb)
    assert len(probs) == 1 and 'into block 1' in probs[0]
    for bit in (0, 1):
        # block 0 is entered at C - kE = 8 and decided at C + 10 - dlead = 10
        ins = {t: Inp(cmds=[Cmd.start(0)] if t == 0 else [], bus=[(0, bit == 1)] if t >= 8 else [])
               for t in range(0, 12)}
        res = Player(tb).run(90, ins)
        assert res.flags.late is False and res.flags.stale is False, bit
        assert res.flags.overlap == (bit == 1), bit
        assert res.played() == ([168 - 8, 16] if bit else [168, 16]), bit
        # same inputs, same output (P6)
        assert Player(tb).run(90, ins).log == res.log
    # with a spill of at most 32 samples (target 2 starts 2 cycles in) target 2 is safe
    cfg, tb = _branch_tables(spill=0)
    assert static_check(tb) == []


def test_overlap_spill_through_empty_block_and_at_a_stop():
    cfg, tb = _ovl_tables()
    long = tb.pulse(freq=1, gain=100, dur=4 * 16 + 40)
    x = tb.pulse(freq=2, gain=100, dur=16)
    tb.block([(long, 0)], length=6, next=Fixed(1))   # 104 samples in 96: spill 8
    tb.block([], length=6, next=Fixed(2))            # empty, 96 samples: room for it
    tb.block([(x, 0)], length=2)
    assert static_check(tb) == []
    res = Player(tb).run(80, {0: Inp(cmds=[Cmd.start(0)])})
    assert not res.flags.any() and res.played() == [104, 16]
    # an empty block shorter than the spill is not enough
    tb.blocks[1].len = 0
    assert 'into block 1' in static_check(tb)[0]
    # the same spill at a stop: a start command may begin the next chain at once
    cfg, tb = _ovl_tables()
    long = tb.pulse(freq=1, gain=100, dur=6 * 16 + 1)
    tb.block([(long, 0)], length=6)
    assert 'may stop' in static_check(tb)[0]


def test_overlap_flat_top_and_ramp_segments():
    """A flat-top is one pulse (rise + hold + fall in its duration). A chain of gain-ramp
    segments is a chain of pulses, abutting by construction: zero gaps, accepted; a segment
    one sample early is an overlap like any other."""
    cfg, tb = _ovl_tables()
    ft = tb.pulse(freq=1, gain=100, env=3, dur=16 * 9 + 5)          # one record
    up = tb.pulse(freq=1, gain=0, grate=1 << 12, dur=24)
    hold = tb.pulse(freq=1, gain=6, dur=40)
    down = tb.pulse(freq=1, gain=6, grate=-(1 << 12), dur=24)
    tb.block([(ft, 0)], length=10, next=Fixed(1))
    tb.block([(up, 0, 0), (hold, 1, 8), (down, 4, 0)], length=6)    # 0-24, 24-64, 64-88
    assert static_check(tb) == []
    res = Player(tb).run(80, {0: Inp(cmds=[Cmd.start(0)])})
    assert not res.flags.any() and res.played() == [149, 24, 40, 24]
    tb.sched[2] = Entry(hold, 1, 7)
    assert static_check(tb)
    res = Player(tb).run(80, {0: Inp(cmds=[Cmd.start(0)])})
    assert res.flags.overlap and res.played()[1] == 23


def test_overlap_slot_duration_needs_bounds():
    """A duration from a slot: unbounded, the check must reject; with the sweep's bounds it
    accepts, and a run inside them is clean. A value outside the bounds breaks the check's
    assumption: then the run-time flag catches it."""
    cfg, tb = _ovl_tables()
    a = tb.pulse(freq=1, gain=100, dur=Slot(1))
    b = tb.pulse(freq=2, gain=100, dur=16)
    tb.block([(a, 0), (b, 3)], length=4, reps=2)
    assert static_check(tb)
    assert static_check(tb, Bounds(hi={1: 48})) == []
    for v, ovl in ((48, False), (49, True)):
        res = Player(tb).run(80, {0: Inp(cmds=[Cmd.slot(1, v), Cmd.start(0)])})
        assert res.flags.overlap == ovl, v


def test_compile_pulses_refuses_overlap():
    from qick.qick2 import player_drv as drv
    cfg = drv.default_cfg()
    drv.compile_pulses([dict(t=0, freq=5, gain=1, dur=32), dict(t=2, freq=7, gain=1, dur=16)], cfg)
    with pytest.raises(ValueError, match="overlap"):
        drv.compile_pulses([dict(t=0, freq=5, gain=1, dur=33), dict(t=2, freq=7, gain=1, dur=16)], cfg)
    with pytest.raises(ValueError, match="overlap"):
        drv.compile_pulses([dict(t=0, freq=5, gain=1, dur=Slot(0)), dict(t=2, freq=7, gain=1, dur=16)], cfg)
    drv.compile_pulses([dict(t=0, freq=5, gain=1, dur=Slot(0)), dict(t=2, freq=7, gain=1, dur=16)],
                       cfg, bounds=Bounds(hi={0: 32}))
