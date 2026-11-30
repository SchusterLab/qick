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


CMD_LEAD = 6   # the RTL takes a start command at least 6 cycles before its time


def to_case(name, tb, inputs, ncyc):
    """inputs: dict cycle -> Inp. No start command before cycle CMD_LEAD (the bench
    presents each command at least that far ahead)."""
    c = tb.cfg
    assert all(t >= CMD_LEAD for t, i in inputs.items() if any(m.kind == "start" for m in i.cmds))
    res = Player(tb).run(ncyc, inputs)
    steps = [[tb.get_step(i, j) for j in range(c.nLevels)] for i in range(c.nSlots)]
    ins = []
    for t in sorted(inputs):
        i = inputs[t]
        if i.cmds or i.bus:
            ins.append([t, [[m.kind, m.a] if m.kind == "start" else [m.kind, m.a, m.b] for m in i.cmds],
                        [[b, bool(v)] for b, v in i.bus]])
    return {
        "name": name, "cfg": vars(c) if hasattr(c, "__dict__") else dict(
            spc=c.spc, pw=c.pw, nFrames=c.nFrames, nSlots=c.nSlots, overlapOK=c.overlapOK,
            rf=c.rf, gw=c.gw, sw=c.sw, nLevels=c.nLevels, dlead=c.dlead, tlead=c.tlead, lw=c.lw,
            lmin=c.lmin, cnotice=c.cnotice),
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
                rf=c.rf, gw=c.gw, sw=c.sw, nLevels=c.nLevels, dlead=c.dlead, tlead=c.tlead, lw=c.lw,
                lmin=c.lmin, cnotice=c.cnotice)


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
    return to_case("ex_rb_10000", tb, {6: Inp(cmds=[Cmd.start(b)])}, 10006)


def active_reset(start_state, late_result=False, lat=None, name=None):
    cfg = Cfg()
    tb = Tables(cfg)
    pi = tb.pulse(freq=777, gain=30000, dur=64)
    x90 = tb.pulse(freq=777, gain=15000, dur=32)
    MEAS, PI, EXPT = 0, 1, 2
    tb.block([], length=40, next=Lookup((0,), (EXPT, PI)))
    tb.block([(pi, 0)], length=6, next=Fixed(MEAS))
    tb.block([(x90, 0)], length=4, next=Stop())
    p = Player(tb)
    p.reset()
    state = start_state
    if lat is None:
        lat = 45 if late_result else 30
    meas_starts, seen, rec = [], 0, {}
    for t in range(400):
        inp = Inp(cmds=[Cmd.start(MEAS)] if t == 6 else [])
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
    case = to_case(name, tb, rec, 400)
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
    inputs = {6: Inp(cmds=[Cmd.slot(0, d0), Cmd.slot(1, f0), Cmd.start(b)])}
    return to_case("ex_sweep", tb, inputs, nd * nf * length + 7)


def sweep_late():
    tb = Tables(Cfg())
    x = tb.pulse(freq=1, dur=16, toff=0)
    b = tb.block([(x, 0)], length=4, reps=4, lvl=0)
    tb.step(0, 0, 2)
    return to_case("ex_sweep_late", tb, {6: Inp(cmds=[Cmd.start(b)])}, 43)


def chirp_exact():
    cfg = Cfg(rf=0, spc=16, pw=32)
    tb = Tables(cfg)
    f0, r, dur = 0x01000000, 0x00001234, 1000
    ch = tb.pulse(freq=f0, frate=r, dur=dur, phase=0, rampEnd="toFrame")
    flat = tb.pulse(freq=f0, dur=16)
    nclk, sub = divmod(dur, cfg.spc)
    b = tb.block([(ch, 0), (flat, nclk, sub)], length=nclk + 1)
    return to_case("ex_chirp_rf0", tb, {6: Inp(cmds=[Cmd.start(b)])}, nclk + 4)


def chirp_frac():
    cfg = Cfg()
    tb = Tables(cfg)
    R = 1 << cfg.rf
    f0, r, dur, g0, gr = 123456789, 98765, 4096, 1000, -(3 * (1 << 16)) // 7
    ch = tb.pulse(freq=f0, frate=r, grate=gr % (1 << (cfg.gw + cfg.rf)), gain=g0, dur=dur)
    b = tb.block([(ch, 0)], length=dur // cfg.spc + 1)
    assert R
    return to_case("ex_chirp_rf16", tb, {6: Inp(cmds=[Cmd.start(b)])}, dur // cfg.spc + 6)


def late_when_due():
    tb = Tables(Cfg())
    x = tb.pulse(dur=16)
    tb.sched = [Entry(x, 500)]
    tb.blocks = [Block(0, 1, 2)]
    a = to_case("ex_overrun_due", tb, {6: Inp(cmds=[Cmd.start(0)])}, 13)
    tb2 = Tables(Cfg())
    y = tb2.pulse(dur=16)
    b = tb2.block([(y, i) for i in range(6)], length=6, next=Fixed(0))
    c = to_case("ex_queued_due", tb2, {6: Inp(cmds=[Cmd.start(b)]), 10: Inp(cmds=[Cmd.start(b)])}, 18)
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
    return to_case("ex_late_256", tb, {6: Inp(cmds=[Cmd.slot(0, 300), Cmd.start(0)])}, 423)


def short_lookup():
    """A lookup block shorter than the decision lead: decided at its start, late; the
    target still starts at the block's end."""
    tb = Tables(Cfg())
    x = tb.pulse(freq=3, dur=16)
    tb.block([], length=2, next=Lookup((1,), (1, 1)))
    tb.block([(x, 0)], length=2)
    return to_case("ex_short_lookup", tb, {6: Inp(cmds=[Cmd.start(0)], bus=[(1, True)])}, 12)


def stream_wait():
    """Fourteen entries, the ninth (the first from the schedule stream) waiting 33
    cycles: the stream queue fills behind it and the entries after it come out of the
    queue in order, each on its own pulse (distinct frequencies)."""
    tb = Tables(Cfg())
    ps = [tb.pulse(freq=10 + i, dur=16) for i in range(14)]
    dts = [0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 50, 51, 52]
    tb.block([(p, d) for p, d in zip(ps, dts)], length=60)
    return to_case("ex_stream_wait", tb, {6: Inp(cmds=[Cmd.start(0)])}, 70)


def short_fixed():
    """Raw tables (the builder refuses this): a fixed link out of a 2-cycle block is taken
    lmin (6) cycles after the block was entered, late; the successor still plays."""
    tb = Tables(Cfg())
    x = tb.pulse(freq=9, dur=16)
    tb.sched = [Entry(x, 0)]
    tb.blocks = [Block(0, 1, 2, next=Fixed(1)), Block(0, 1, 4)]
    return to_case("ex_short_fixed", tb, {6: Inp(cmds=[Cmd.start(0)])}, 18)


def pair_rule():
    """Rule 18 (one boundary or start per two cycles). Raw tables: a 1-cycle block
    repeated three times ends its iterations at 8 and 10, not 7 and 8 (late); a start
    command due one cycle after a chain's end starts a cycle late, one due at the end's
    own cycle on time; a 2-cycle block repeated 25 times, a pulse every cycle, on time."""
    out = []
    tb = Tables(Cfg())
    x = tb.pulse(freq=4, dur=16)
    tb.sched = [Entry(x, 0)]
    tb.blocks = [Block(0, 1, 1, reps=3)]
    out.append(to_case("ex_pair_rep1", tb, {6: Inp(cmds=[Cmd.start(0)])}, 16))
    tb2 = Tables(Cfg())
    y = tb2.pulse(freq=5, dur=16)
    b = tb2.block([(y, 0)], length=6)
    for t2 in (12, 13):
        out.append(to_case(f"ex_pair_after_stop_{t2 - 12}", tb2,
                           {6: Inp(cmds=[Cmd.start(b)]), t2: Inp(cmds=[Cmd.start(b)])}, 24))
    tb3 = Tables(Cfg())
    zs = [tb3.pulse(freq=20 + i, dur=16) for i in range(2)]
    tb3.block([(zs[0], 0), (zs[1], 1)], length=2, reps=25)
    out.append(to_case("ex_pair_dense2", tb3, {6: Inp(cmds=[Cmd.start(0)])}, 60))
    return out


def notice():
    """Start commands with a time (startAt) arriving 0, 3, 5 cycles ahead: late at their
    arrival (a short record) and started 6 cycles after it; 6 and 9 ahead: on time. The
    notice of 6 always suffices: the command's block word is read in the pair it arrives
    and is in the head register by the third pair after."""
    out = []
    tb = Tables(Cfg())
    x = tb.pulse(freq=6, dur=16)
    b = tb.block([(x, 0), (x, 1)], length=4)
    for a, n in ((10, 0), (11, 3), (10, 5), (11, 6), (10, 9)):
        out.append(to_case(f"ex_notice_{n}_{a % 2}", tb, {a: Inp(cmds=[Cmd.start_at(b, a + n)])}, 30))
    return out


def all_cases():
    # the result at the decision cycle (MEAS block start + 32) counts; one cycle later it
    # is stale
    edge = [active_reset(1, lat=32, name="ex_reset_edge32"), active_reset(1, lat=33, name="ex_reset_edge33")]
    out = edge + [short_lookup(), rb(), active_reset(0), active_reset(1), active_reset(1, late_result=True), sweep(),
           sweep_late(), chirp_exact(), chirp_frac(), late_by_256(), stream_wait(), short_fixed()] + \
        late_when_due() + pair_rule() + notice()
    for c in out:
        c["cfg"] = cfg_dict(Cfg(**c["cfg"]))
    return out


if __name__ == "__main__":
    cases = all_cases()
    json.dump(cases, open(sys.argv[1], "w"))
    for c in cases:
        n = sum(1 for r in c["expect"]["log"] if r[0] == "pulse")
        print(f"{c['name']}: {c['ncycles']} cycles, {n} starts, flags {c['expect']['flags']}")
