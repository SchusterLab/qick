"""The worked examples of slab/tests/test_qick2_player.py as replay cases for the RTL.

    python examples.py OUT.json

Tables and inputs are built as in the tests; the expected log, flags and first fault come
from the emulator (qick.qick2.player_emu, itself replayed record for record against the
Lean model). The active-reset example's readout is reactive (it answers the player); its
inputs are recorded during the emulator run and replayed as fixed inputs, which gives the
same log (checked here).
"""
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))
from qick.qick2.player_emu import (  # noqa: E402
    Cfg, Tables, Player, Slot, Stop, Fixed, Lookup, Loop, Inp, Cmd, Entry, Block)

# QICK2_PIPE=13: every example with the model's pipe one cycle longer (the RTL's PIPE = 13
# option); the default is the model's 12
if os.environ.get("QICK2_PIPE"):
    _Cfg, _PIPE = Cfg, int(os.environ["QICK2_PIPE"])

    def Cfg(**kw):  # noqa: F811
        kw.setdefault("pipe", _PIPE)
        return _Cfg(**kw)


def _src(v):
    return {"slot": v.i} if isinstance(v, Slot) else {"imm": v}


def _next(n):
    if isinstance(n, Stop):
        return {"stop": True}
    if isinstance(n, Fixed):
        return {"fixed": n.b}
    if isinstance(n, Lookup):
        return {"bits": list(n.bits), "tgt": list(n.tgt)}
    return {"loop": [n.lvl, n.count, n.body, n.exit]}


def _rec(r):
    return ["pulse", dict(vars(r[1]))] if r[0] == "pulse" else list(r)


C = Cfg().cnotice   # a start command at cycle 0 starts its block at C


def to_case(name, tb, inputs, ncyc):
    """inputs: dict cycle -> Inp."""
    c = tb.cfg
    res = Player(tb).run(ncyc, inputs)
    steps = [[tb.get_step(i, j) for j in range(c.nLevels)] for i in range(c.nSlots)]
    ins = []
    for t in sorted(inputs):
        i = inputs[t]
        if i.cmds or i.bus:
            ins.append([t, [[m.kind, m.a] if m.kind == "start" else [m.kind, m.a, m.b, m.c] if m.kind == "slotAt" else [m.kind, m.a, m.b] for m in i.cmds],
                        [[b, bool(v)] for b, v in i.bus]])
    return {
        "name": name, "cfg": cfg_dict(c),
        "pulses": [{"freq": _src(p.freq), "phase": _src(p.phase), "gain": _src(p.gain), "env": p.env,
                    "dur": _src(p.dur), "frame": p.frame, "inc": _src(p.inc), "when": p.when,
                    "toff": p.toff, "frate": _src(p.frate), "grate": _src(p.grate),
                    "rampEnd": p.rampEnd} for p in tb.pulses],
        "sched": [{"pulse": e.pulse, "dt": e.dt, "sub": e.sub} for e in tb.sched],
        "blocks": [{"start": b.start, "n": b.n, "len": b.len, "reps": b.reps, "lvl": b.lvl,
                    "next": _next(b.next)} for b in tb.blocks],
        "steps": steps,
        "nP": tb._depth(tb.nP, tb.pulses), "nS": tb._depth(tb.nS, tb.sched),
        "nB": tb._depth(tb.nB, tb.blocks),
        "ncycles": ncyc, "inputs": ins,
        "expect": {"log": [_rec(r) for r in res.log], "flags": vars(res.flags),
                   "first": None if res.first is None else vars(res.first)},
    }


def cfg_dict(c):
    return dict(spc=c.spc, pw=c.pw, nFrames=c.nFrames, nSlots=c.nSlots, overlapOK=c.overlapOK,
                rf=c.rf, gw=c.gw, sw=c.sw, nLevels=c.nLevels, kE=c.kE, pipe=c.pipe, fifo=c.fifo,
                dq=c.dq, dlead=c.dlead, lw=c.lw, lmin=c.lmin, cnotice=c.cnotice)


def rb():
    """2000 random gates (X90, Y90, X180, Y180 x virtual Z as a 'before' frame increment),
    one per clock, 5 shots back to back: 10000 starts on 10000 consecutive cycles."""
    cfg = Cfg()
    rng = random.Random(7)
    tb = Tables(cfg)
    f, q = 0x12345678, cfg.mask // 4
    gates = {}
    for name, ph in (("X90", 0), ("Y90", q), ("X180", 0), ("Y180", q)):
        for z in range(4):
            gates[(name, z)] = tb.pulse(freq=f, phase=ph, gain=8000, dur=16, frame=0, inc=z * q,
                                        when="before")
    seq, zsum = [], 0
    for _ in range(1999):
        g = (rng.choice(["X90", "Y90", "X180", "Y180"]), rng.randrange(4))
        seq.append(g)
        zsum += g[1]
    seq.append(("X90", (-zsum) % 4))
    b = tb.block([(gates[g], k) for k, g in enumerate(seq)], length=2000, reps=5)
    return to_case("ex_rb_10000", tb, {0: Inp(cmds=[Cmd.start(b)])}, C + 10002)


def active_reset(start_state, late_result=False, lat=None, name=None):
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
        lat = 45 if late_result else 30
    meas_starts, seen, rec = [], 0, {}
    for t in range(500):
        inp = Inp(cmds=[Cmd.start(MEAS)] if t == 0 else [])
        if p.mode is not None and p.mode.b == MEAS and p.mode.base not in meas_starts:
            meas_starts.append(p.mode.base)
        for s0 in meas_starts:
            if t == s0 + lat:
                inp.bus.append((0, state == 1))
        p.step(inp)
        if inp.cmds or inp.bus:
            rec[t] = inp
        for e in [r[1] for r in p.log[seen:] if r[0] == "pulse"]:
            if e.pulse == pi:
                state ^= 1
        seen = len(p.log)
    name = name or f"ex_reset_{start_state}" + ("_late" if late_result else "")
    case = to_case(name, tb, rec, 500)
    assert case["expect"]["log"] == [_rec(r) for r in p.log]       # fixed inputs: same run
    return case


def sweep():
    cfg = Cfg()
    tb = Tables(cfg)
    nd, nf, d0, dd = 7, 5, 5, 3
    f0, df = 10_000_000, 250_000
    x2a = tb.pulse(freq=Slot(1), gain=9000, dur=16)
    x2b = tb.pulse(freq=Slot(1), gain=9000, dur=16, toff=0)
    length = 1 + d0 + (nd - 1) * dd + 1 + 4
    b = tb.block([(x2a, 0), (x2b, 1)], length=length, reps=nd, lvl=0)
    tb.blocks[b].next = Loop(lvl=1, count=nf, body=b, exit=None)
    tb.step(0, 0, dd)
    tb.step(1, 1, df)
    inputs = {0: Inp(cmds=[Cmd.slot(0, d0), Cmd.slot(1, f0), Cmd.start(b)])}
    return to_case("ex_sweep", tb, inputs, C + nd * nf * length + 7)


def sweep_late():
    tb = Tables(Cfg())
    x = tb.pulse(freq=1, dur=16, toff=0)
    b = tb.block([(x, 0)], length=4, reps=4, lvl=0)
    tb.step(0, 0, 2)
    return to_case("ex_sweep_late", tb, {0: Inp(cmds=[Cmd.start(b)])}, C + 40)


def chirp_exact():
    cfg = Cfg(rf=0, spc=16, pw=32)
    tb = Tables(cfg)
    f0, r, dur = 0x01000000, 0x00001234, 1000
    ch = tb.pulse(freq=f0, frate=r, dur=dur, phase=0, rampEnd="toFrame")
    flat = tb.pulse(freq=(f0 + r * dur) % cfg.mask, dur=16)     # at the final frequency
    nclk, sub = divmod(dur, cfg.spc)
    b = tb.block([(ch, 0), (flat, nclk, sub)], length=nclk + 1)
    return to_case("ex_chirp_rf0", tb, {0: Inp(cmds=[Cmd.start(b)])}, C + nclk + 4)


def chirp_frac():
    cfg = Cfg()
    tb = Tables(cfg)
    R = 1 << cfg.rf
    f0, r, dur, g0, gr = 123456789, 98765, 4096, 1000, -(3 * (1 << 16)) // 7
    ch = tb.pulse(freq=f0, frate=r, grate=gr % (1 << (cfg.gw + cfg.rf)), gain=g0, dur=dur)
    b = tb.block([(ch, 0)], length=dur // cfg.spc + 1)
    assert R
    return to_case("ex_chirp_rf16", tb, {0: Inp(cmds=[Cmd.start(b)])}, C + dur // cfg.spc + 6)


def late_when_due():
    tb = Tables(Cfg())
    x = tb.pulse(dur=16)
    tb.sched = [Entry(x, 500)]
    tb.blocks = [Block(0, 1, 2)]
    a = to_case("ex_order_due", tb, {0: Inp(cmds=[Cmd.start(0)])}, 30)
    tb2 = Tables(Cfg())
    y = tb2.pulse(dur=16)
    b = tb2.block([(y, i) for i in range(6)], length=6, next=Fixed(0))
    c = to_case("ex_queued_due", tb2, {0: Inp(cmds=[Cmd.start(b)]), 4: Inp(cmds=[Cmd.start(b)])}, 40)
    return [a, c]


def late_by_256():
    """The only fault: an entry started exactly 256 cycles after its time (the previous
    entry's time-offset slot pushed it back), inside the block: a late compare on few
    bits of time misses it (the tProc late-flag pilot's lesson)."""
    tb = Tables(Cfg())
    a = tb.pulse(freq=5, dur=16, toff=0)
    b = tb.pulse(freq=7, dur=16)
    tb.sched = [Entry(a, 0), Entry(b, 45)]
    tb.blocks = [Block(0, 2, 400)]
    return to_case("ex_late_256", tb, {0: Inp(cmds=[Cmd.slot(0, 300), Cmd.start(0)])}, C + 420)


def short_lookup():
    """A lookup block shorter than dlead - kE: decided when it is entered, late; its end
    waits for the target's read (dlead - kE cycles), late."""
    tb = Tables(Cfg())
    x = tb.pulse(freq=3, dur=16)
    tb.sched = [Entry(x, 0)]                          # raw tables: the builder would refuse
    tb.blocks = [Block(0, 0, 2, next=Lookup((1,), (1, 1))), Block(0, 1, 2)]
    return to_case("ex_short_lookup", tb, {0: Inp(cmds=[Cmd.start(0)]), 8: Inp(bus=[(1, True)])}, 50)


def stream_wait():
    """Fourteen entries emitted back to back well ahead of their times, which spread over
    52 cycles: they wait in the FIFO and start in order, each on its own pulse."""
    tb = Tables(Cfg())
    ps = [tb.pulse(freq=10 + i, dur=16) for i in range(14)]
    dts = [0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 50, 51, 52]
    tb.block([(p, d) for p, d in zip(ps, dts)], length=60)
    return to_case("ex_stream_wait", tb, {0: Inp(cmds=[Cmd.start(0)])}, C + 64)


def short_fixed():
    """Raw tables (the builder refuses this): a fixed link out of a 2-cycle block is taken
    lmin (6) cycles after the block was entered, late; its successor's record misses its
    start (a gap) and starts late."""
    tb = Tables(Cfg())
    x = tb.pulse(freq=9, dur=16)
    tb.sched = [Entry(x, 0)]
    tb.blocks = [Block(0, 1, 2, next=Fixed(1)), Block(0, 1, 4)]
    return to_case("ex_short_fixed", tb, {0: Inp(cmds=[Cmd.start(0)])}, 40)


def pair_rule():
    """Rule 18 (one boundary or start per two cycles). Raw tables: a 1-cycle block
    repeated three times: its iterations are entered every second cycle (late), their
    records still on time while the lead lasts; a start command due one cycle after a
    chain's end starts a cycle late, one due at the end's own cycle on time; a 2-cycle
    block repeated 25 times, a pulse every cycle, on time."""
    out = []
    tb = Tables(Cfg())
    x = tb.pulse(freq=4, dur=16)
    tb.sched = [Entry(x, 0)]
    tb.blocks = [Block(0, 1, 1, reps=3)]
    out.append(to_case("ex_pair_rep1", tb, {0: Inp(cmds=[Cmd.start(0)])}, 40))
    tb2 = Tables(Cfg())
    y = tb2.pulse(freq=5, dur=16)
    b = tb2.block([(y, 0)], length=6)
    for t2 in (6, 7):
        out.append(to_case(f"ex_pair_after_stop_{t2 - 6}", tb2,
                           {0: Inp(cmds=[Cmd.start(b)]), t2: Inp(cmds=[Cmd.start(b)])}, C + 20))
    tb3 = Tables(Cfg())
    zs = [tb3.pulse(freq=20 + i, dur=16) for i in range(2)]
    tb3.block([(zs[0], 0), (zs[1], 1)], length=2, reps=25)
    out.append(to_case("ex_pair_dense2", tb3, {0: Inp(cmds=[Cmd.start(0)])}, C + 56))
    return out


def notice():
    """Start commands with a time (startAt) arriving 0, 12, 23 cycles ahead: late at their
    arrival (a short record) and their block entered cnotice - kE (8) cycles after it;
    24 and 30 ahead: on time."""
    out = []
    tb = Tables(Cfg())
    x = tb.pulse(freq=6, dur=16)
    b = tb.block([(x, 0), (x, 1)], length=4)
    for a, n in ((10, 0), (11, 12), (10, 23), (11, 24), (10, 30)):
        out.append(to_case(f"ex_notice_{n}_{a % 2}", tb, {a: Inp(cmds=[Cmd.start_at(b, a + n)])}, 50))
    return out


def cmd_clears_counters():
    """A chain that stops inside a counted loop leaves its counter at 1; a later start
    command clears it, so the second run takes the loop body again (count 2)."""
    tb = Tables(Cfg())
    x = tb.pulse(freq=3, dur=16)
    y = tb.pulse(freq=9, dur=16)
    b = tb.block([(x, 0)], length=8)
    c = tb.block([(y, 0)], length=8, next=Stop())
    tb.blocks[b].next = Loop(lvl=0, count=2, body=c, exit=None)
    return to_case("ex_cmd_clears_counters", tb,
                   {0: Inp(cmds=[Cmd.start(b)]), 60: Inp(cmds=[Cmd.start(b)])}, C + 100)


def chirp_start_freq():
    """toFrameStart at rf = 16 with a sub-clock start: the next pulse at f0 continues."""
    cfg = Cfg()
    tb = Tables(cfg)
    f0, r, dur = 987654321, 123457, 333
    ch = tb.pulse(freq=f0, frate=r, dur=dur, phase=77, rampEnd="toFrameStart")
    flat = tb.pulse(freq=f0, dur=16, phase=77)
    nclk, sub = divmod(5 + dur, cfg.spc)
    b = tb.block([(ch, 0, 5), (flat, nclk, sub)], length=nclk + 1)
    return to_case("ex_chirp_start", tb, {3: Inp(cmds=[Cmd.start(b)])}, C + nclk + 22)


def slot_at():
    """Timed slot writes (rule 20) on a 4-iteration block whose pulse gain is slot 0, for
    iteration 2 (T = C + 80): sent in time (kE, kE + 1 and kE + 2 ahead, and long before), one cycle late,
    and over a held write; plus a late one on slot 1 in the same cycle as an untimed
    write of slot 1."""
    out = []
    cfg = Cfg()
    T = C + 80
    for name, cmds in (("ex_slot_at_kE", {T - cfg.kE: [Cmd.slot_at(0, 7, T)]}),
                       ("ex_slot_at_kE1", {T - cfg.kE - 1: [Cmd.slot_at(0, 7, T)]}),   # held one cycle
                       ("ex_slot_at_kE2", {T - cfg.kE - 2: [Cmd.slot_at(0, 7, T)]}),
                       ("ex_slot_at_early", {2: [Cmd.slot_at(0, 7, T)]}),
                       ("ex_slot_at_late1", {T - cfg.kE + 1: [Cmd.slot_at(0, 7, T)]}),
                       ("ex_slot_at_held", {2: [Cmd.slot_at(0, 7, T)], 3: [Cmd.slot_at(0, 9, T + 40)]}),
                       ("ex_slot_at_mixed", {30: [Cmd.slot(1, 5), Cmd.slot_at(1, 6, 31)],
                                             T - cfg.kE: [Cmd.slot(0, 3), Cmd.slot_at(0, 4, T)]})):
        tb = Tables(cfg)
        x = tb.pulse(freq=1, gain=Slot(0), phase=Slot(1), dur=16)
        b = tb.block([(x, 0)], length=40, reps=4)
        inputs = {0: Inp(cmds=[Cmd.start(b)])}
        for t, cm in cmds.items():
            inputs.setdefault(t, Inp()).cmds.extend(cm)
        out.append(to_case(name, tb, inputs, C + 4 * 40 + 20))
    return out


def queued_due_now():
    """A start command that arrives with exactly kE of notice (short, so late) while a
    block is still running: it cannot start at its time, and the model records it as
    queued in its arrival cycle. Also with kE - 1, kE + 1, kE + 2 and kE + 3 of notice (the
    last two: due one and two cycles after the arrival's first queue cycle)."""
    out = []
    cfg = Cfg()
    for d in (cfg.kE - 1, cfg.kE, cfg.kE + 1, cfg.kE + 2, cfg.kE + 3):
        tb = Tables(cfg)
        x = tb.pulse(freq=1, gain=100, dur=16)
        b = tb.block([(x, 0)], length=40, reps=4)
        a = C + 50
        inputs = {0: Inp(cmds=[Cmd.start(b)]), a: Inp(cmds=[Cmd.start_at(b, a + d)])}
        out.append(to_case(f"ex_queued_notice{d}", tb, inputs, C + 4 * 40 + 120))
    return out


def same_time():
    """Two start commands for one time T (blocks b1, b2, sent in that order; one per cycle).
    The queue is in arrival order: the first is started at T - kE if the player is idle,
    and every one due now (T = t + kE) and not started is a queued record (a late fault),
    first in arrival order. b2 then starts when b1's block ends: late (cmd record).
    - idle: b1 starts at T - kE, b2 queued then;
    - busy: a block still runs at T - kE; b1 (normal notice) and b2 (arriving at T - kE
      with kE of notice: short) both queued, b1's first;
    - wrap: a block still runs; b1 and b2 both sent with normal notice, b1 into the last
      queue slot and b2 into slot 0 (seven commands before them): two queued commands
      due in one cycle, the first not in the lowest slot;
    - full: a block still runs; eight commands for T (b1, then b2 seven times) fill the
      queue, all due in one cycle."""
    out = []
    cfg = Cfg()
    kE = cfg.kE

    def tables():
        tb = Tables(cfg)
        x = tb.pulse(freq=1, gain=100, dur=8)
        y = tb.pulse(freq=2, gain=200, dur=8)
        z = tb.pulse(freq=3, gain=300, dur=8)
        long = tb.block([(x, 0)], length=40, reps=4)
        b1 = tb.block([(y, 0)], length=10)
        b2 = tb.block([(z, 0)], length=10)
        short = tb.block([(x, 0)], length=10)
        return tb, long, b1, b2, short

    tb, long, b1, b2, _ = tables()
    T = 100
    inputs = {T - C - 6: Inp(cmds=[Cmd.start_at(b1, T)]), T - C - 3: Inp(cmds=[Cmd.start_at(b2, T)])}
    out.append(to_case("ex_same_time_idle", tb, inputs, T + 60))
    tb, long, b1, b2, _ = tables()
    T = C + 100
    inputs = {0: Inp(cmds=[Cmd.start(long)]), T - C - 6: Inp(cmds=[Cmd.start_at(b1, T)]),
              T - kE: Inp(cmds=[Cmd.start_at(b2, T)])}
    out.append(to_case("ex_same_time_busy", tb, inputs, C + 4 * 40 + 80))
    tb, long, b1, b2, short = tables()
    inputs = {20 * k: Inp(cmds=[Cmd.start(short)]) for k in range(6)}
    a = 20 * 6
    T = a + C + 100
    inputs[a] = Inp(cmds=[Cmd.start(long)])
    inputs[T - C - 6] = Inp(cmds=[Cmd.start_at(b1, T)])
    inputs[T - C - 3] = Inp(cmds=[Cmd.start_at(b2, T)])
    out.append(to_case("ex_same_time_wrap", tb, inputs, a + C + 4 * 40 + 80))
    tb, long, b1, b2, _ = tables()
    T = C + 100
    inputs = {0: Inp(cmds=[Cmd.start(long)])}
    for k in range(8):
        inputs[T - C - 20 + k] = Inp(cmds=[Cmd.start_at(b1 if k == 0 else b2, T)])
    out.append(to_case("ex_same_time_full", tb, inputs, C + 4 * 40 + 160))
    return out


def full_drop():
    """same_time's full case, and a ninth start command (for another block) while the eight
    fill the queue: the RTL drops it (fl_cmd_lost) and nothing else may change. The model
    has no queue limit, so the ninth is given to the RTL only (rtlOnly; the case expects
    CMD_LOST). It is at the port d cycles after T - kE - 4, d = 0..8: one of these puts it
    in the input register in the cycle the eight are due now, where the head register
    (hdB_r) must keep the head's block for the queued record (the room copy cq_roomH_r)."""
    out = []
    cfg = Cfg()
    kE = cfg.kE
    for d in range(9):
        tb = Tables(cfg)
        x = tb.pulse(freq=1, gain=100, dur=8)
        y = tb.pulse(freq=2, gain=200, dur=8)
        z = tb.pulse(freq=3, gain=300, dur=8)
        long = tb.block([(x, 0)], length=40, reps=4)
        b1 = tb.block([(y, 0)], length=10)
        b2 = tb.block([(z, 0)], length=10)
        b9 = tb.block([(x, 0)], length=10)
        T = C + 100
        inputs = {0: Inp(cmds=[Cmd.start(long)])}
        for k in range(8):
            inputs[T - C - 20 + k] = Inp(cmds=[Cmd.start_at(b1 if k == 0 else b2, T)])
        case = to_case(f"ex_full_drop_{d}", tb, inputs, C + 4 * 40 + 160)
        p = T - kE - 4 + d
        case["rtlOnly"] = [[p, b9, p + C + 4]]
        case["expectLost"] = True
        out.append(case)
    return out


def head_at_pop():
    """A command for a missing block is popped at T - kE, and in that cycle another arrives
    with d cycles of notice (short): the queue head after the pop is the new arrival, and
    the horizon (the head's time while idle) must see it in the next cycle (gap records).
    d = 2, 5, 8, 12."""
    out = []
    cfg = Cfg()
    for d in (2, 5, 8, 12):
        tb = Tables(cfg)
        x = tb.pulse(freq=1, gain=100, dur=8)
        b = tb.block([(x, 0)], length=10)
        T = 100
        p = T - cfg.kE
        inputs = {T - C - 4: Inp(cmds=[Cmd.start_at(5, T)]), p: Inp(cmds=[Cmd.start_at(b, p + d)])}
        out.append(to_case(f"ex_head_at_pop_{d}", tb, inputs, T + 60))
    return out


def miss_target():
    """A lookup in block 2 whose index (bit 0 set) has no target: the first fault is the
    underrun of block 2. The RTL's fault word takes the running block (cb), not the
    successor index read from the missing table row (block 1 here: the next
    lookup's table follows L's)."""
    tb = Tables(Cfg())
    x = tb.pulse(freq=1, gain=100, dur=8)
    tb.block([(x, 0)], length=10)
    tb.block([(x, 0)], length=10)
    L = tb.block([(x, 0)], length=20, next=Lookup((0,), (0,)))
    tb.block([(x, 0)], length=10, next=Lookup((0,), (1, 1)))    # never run: its rows follow L's
    return to_case("ex_miss_target", tb, {0: Inp(cmds=[Cmd.start(L)]), 12: Inp(bus=[(0, True)])}, C + 60)


def all_cases():
    # the result at the decision cycle (MEAS block start + 36) counts; one cycle later it
    # is stale; one written 15 cycles before the start (after the entry) counts
    edge = [active_reset(1, lat=36, name="ex_reset_edge36"), active_reset(1, lat=37, name="ex_reset_edge37"),
            active_reset(1, lat=-15, name="ex_reset_early15")]
    out = edge + [short_lookup(), rb(), active_reset(0), active_reset(1), active_reset(1, late_result=True), sweep(),
           sweep_late(), cmd_clears_counters(), chirp_exact(), chirp_frac(), chirp_start_freq(), late_by_256(), stream_wait(), short_fixed()] + \
        slot_at() + queued_due_now() + late_when_due() + pair_rule() + notice() + same_time() + full_drop() + head_at_pop() + [miss_target()]
    for c in out:
        c["cfg"] = cfg_dict(Cfg(**c["cfg"]))
    return out


if __name__ == "__main__":
    cases = all_cases()
    json.dump(cases, open(sys.argv[1], "w"))
    for c in cases:
        n = sum(1 for r in c["expect"]["log"] if r[0] == "pulse")
        print(f"{c['name']}: {c['ncycles']} cycles, {n} starts, flags {c['expect']['flags']}")
