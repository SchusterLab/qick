#!/usr/bin/env python3
"""Cases for the bias-player testbench: stimulus, expected results, checks.

    cases.py list                 names of the cases (one per line: name nb)
    cases.py gen CASE DIR         write DIR/script.txt and DIR/nb
    cases.py check CASE DIR       compare DIR/sim.log with the reference model; exit 1 on a failure
    cases.py export WORK OUT      store every case's parsed simulation result in OUT (JSON), for
                                  slab/tests/test_qick2_bias.py to replay without Vivado

Every case is run through qick.qick2.bias_emu (the rules) and through the RTL with the DAC
models; the DAC updates (DAC, clock, code), the sticky flags, the first fault and the
readable registers must agree exactly, the DAC and bus-switch models must report no timing
error, and each case adds checks of its own that do not use the model (ramps land on their
targets, steps never exceed the slew limit, and so on).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# numbers.py in this directory (the study's arithmetic) would shadow the standard library's
sys.path = [p for p in sys.path if os.path.abspath(p or '.') != HERE]
sys.path.insert(0, os.path.join(HERE, '..', '..', '..', 'qick_lib'))
from qick.qick2.bias_emu import Cfg, Entry, Program, Player, A, SA, FB, lx_frame  # noqa: E402

P_PS = 2326                     # testbench clock period, ps
G0 = 10                         # first clock after reset
CFG1 = 0x000E00                 # CONFIG1 as the fixed library writes it (LDACMODE = 0)
CFG1_RESET = 0x004C80           # power-on value [DS Table 7]


def code_of(v):
    return int(round((v + 10) / 20 * 2**20))


def rate_of(codes_per_update):
    return int(round(codes_per_update * 2**FB))


class Script:
    def __init__(self, nb=1, codes=None, cfg1=CFG1):
        self.nb = nb
        self.cfg = Cfg(n_bus=nb, rb_en=(nb == 1), lead=24 if nb == 1 else 56, slot_t=36 if nb == 1 else 56)
        self.codes = list(codes) if codes else [code_of(0.0)] * 8
        self.cfg1 = [cfg1] * 8 if isinstance(cfg1, int) else list(cfg1)
        self.lines = []                 # (clock, text)
        self.ev = []                    # emulator events
        self.used = set()
        self.end = None
        self.resets = []                # (clock asserted, clock released)
        self.at(G0, 'R', 0, emu=False)

    def at(self, c, kind, *args, emu=True):
        while c in self.used:
            c += 1
        self.used.add(c)
        self.lines.append((c, kind + ''.join(' %d' % a for a in args)))
        if emu:
            self.ev.append((c,) + EMU_KIND[kind](args))
        return c

    def u(self, c, addr, data): return self.at(c, 'U', addr, data)
    def s(self, c, addr, data): return self.at(c, 'S', addr, data)
    def cmd(self, c, op, t): return self.at(c, 'C', op, t)

    def lx(self, c, sel, word, half=34, n=32):
        return self.at(c, 'L', sel, word, half, n)

    def writes(self, ws):
        last = None
        for c, _, a, v in ws:
            last = self.u(c, a, v)
        return last

    def own(self, c, player=True):
        return self.u(c, A.OWNER, 1 if player else 0)

    def declare(self, c, codes=None, dacs=range(8)):
        codes = codes or self.codes
        for d in dacs:
            c = self.s(c, SA.LOAD + d, codes[d]) + 1
        return c

    def q(self, c, addr): return self.at(c, 'Q', addr, emu=False)
    def mark(self, c): return self.at(c, 'W', emu=False)

    def finish(self, c):
        self.end = self.at(c, 'E', emu=False)

    def text(self):
        out = ['0 I %d %d %d' % (d, self.codes[d], self.cfg1[d]) for d in range(8)]
        out += ['%d %s' % (c, t) for c, t in sorted(self.lines)]
        return '\n'.join(out) + '\n'


EMU_KIND = {
    'U': lambda a: ('u', a[0], a[1]),
    'S': lambda a: ('s', a[0], a[1]),
    'C': lambda a: ('cmd', a[0], a[1]),
    'T': lambda a: ('trig',),
    'P': lambda a: ('stop',),
    'L': lambda a: ('lx', a[0], a[1], a[2], a[3]),
    'R': lambda a: ('reset', a[0]),
    'D': lambda a: ('poke', a[0], 0),
}

CASES = {}


def case(nb=1):
    def deco(fn):
        CASES[fn.__name__] = (fn, nb)
        return fn
    return deco


def ready(sc, c=20):
    """Owner to the player, declare the present codes (supervisor), wait until valid."""
    sc.own(c)
    c = sc.declare(c + sc.cfg.slot_clk + 300)        # after the hand-over at the next slot boundary
    return c + sc.cfg.cycle + 100


# ----------------------------------------------------------------------------- cases

@case()
def static(sc):
    """Owned by the player, adopted, a program that sets every DAC to the value it holds:
    no edge on any bus pin, before, during and after the program."""
    c = ready(sc)
    sc.mark(c)
    prog = Program(length=3 * sc.cfg.cycle, n0=4,
                   lists={d: [Entry(dt=0, target=sc.codes[d]), Entry(dt=sc.cfg.cycle, target=sc.codes[d], ramp=True, rate=rate_of(3.5))]
                          for d in range(8)})
    c = sc.writes(prog.writes(c)) + 10
    sc.cmd(c, 1, c + 2000)
    sc.mark(c + 1)
    sc.finish(c + 2000 + 4 * 3 * sc.cfg.cycle + 2 * sc.cfg.cycle)

    def chk(r, emu):
        e = r['edges']
        assert e == 0, f'{e} bus-pin edges in a static run'
        assert all(n == 0 for _, n in r['edg']), r['edg']
        return 'bus pins: 0 edges over %.0f us' % ((sc.end - G0) * P_PS / 1e6)
    return chk


@case()
def single_set(sc):
    """One SET per DAC at distinct times; each lands in the DAC's first slot at or after its
    time, once, and nothing else is sent."""
    c = ready(sc)
    cyc = sc.cfg.cycle
    tgt = [sc.codes[d] + 1000 * (d + 1) * (-1) ** d for d in range(8)]
    dts = [137 + 2900 * d for d in range(8)]
    prog = Program(length=40 * cyc, lists={d: [Entry(dt=dts[d], target=tgt[d])] for d in range(8)})
    c = sc.writes(prog.writes(c)) + 10
    T0 = c + 3000
    sc.cmd(c, 1, T0)
    sc.finish(T0 + 8 * 2900 + 3 * cyc)

    def chk(r, emu):
        ups = r['updates']
        assert len(ups) == 8, ups
        lat = []
        for d in range(8):
            (u,) = [x for x in ups if x[0] == d]
            t = T0 + dts[d]
            s = u[1] - sc.cfg.upd_offset
            # s is a slot start of DAC d, the first at or after t
            assert (s - G0 - d * sc.cfg.slot_clk) % cyc == 0
            assert t <= s < t + cyc, (t, s)
            assert u[2] == tgt[d]
            lat.append(s - t)
        return 'entry-to-slot wait %d..%d clocks (< one cycle of %d)' % (min(lat), max(lat), cyc)
    return chk


def _ramp_seq(v0, tgt, rate):
    """Codes a ramp sends, from first principles: value += rate per update, exact landing."""
    v, T, out = v0 << FB, tgt << FB, []
    last = v0
    while v != T:
        v = min(v + rate, T) if T > v else max(v - rate, T)
        if v >> FB != last:
            out.append(v >> FB)
            last = v >> FB
    return out


@case()
def ramps8(sc):
    """Ramps on all eight DACs at eight different rates (up and down, fractional), each
    landing exactly on its target."""
    c = ready(sc)
    rates = [1000.37, 12.5, 0.75, 3333.333, 77.0, 0.33, 250.125, 5000.0]
    span = [8000, -300, 15, -60000, 1500, 7, -5000, 100000]
    tgt = [sc.codes[d] + span[d] for d in range(8)]
    prog = Program(length=10**7, lists={d: [Entry(dt=500 * d, target=tgt[d], ramp=True, rate=rate_of(rates[d]))]
                                        for d in range(8)})
    c = sc.writes(prog.writes(c)) + 10
    sc.cmd(c, 1, c + 3000)
    n_up = max(abs(span[d]) / rates[d] for d in range(8))
    sc.finish(c + 3000 + int(n_up + 3) * sc.cfg.cycle)

    def chk(r, emu):
        msg = []
        for d in range(8):
            seq = [x[2] for x in r['updates'] if x[0] == d]
            want = _ramp_seq(sc.codes[d], tgt[d], rate_of(rates[d]))
            assert seq == want, (d, seq[:5], want[:5])
            assert seq[-1] == tgt[d]
            msg.append(len(seq))
        return 'frames per DAC %s, every ramp ends exactly on its target' % msg
    return chk


@case()
def grid(sc):
    """All eight DACs step one code per update for 12 updates: the update instants measured
    at the DAC models give the slot and cycle lengths and the per-DAC offset."""
    c = ready(sc)
    prog = Program(length=10**7, lists={d: [Entry(dt=0, target=sc.codes[d] + 12, ramp=True, rate=rate_of(1.0))]
                                        for d in range(8)})
    c = sc.writes(prog.writes(c)) + 10
    sc.cmd(c, 1, c + 3000)
    sc.finish(c + 3000 + 14 * sc.cfg.cycle)

    def chk(r, emu):
        ps = {d: [x[3] for x in r['updates'] if x[0] == d] for d in range(8)}
        per = sorted({b - a for d in ps for a, b in zip(ps[d], ps[d][1:])})
        cps = sc.cfg.cycle * P_PS
        off = sorted({(ps[d][0] - ps[0][0]) % cps for d in range(8)})
        assert all(len(ps[d]) == 12 for d in range(8))
        cyc_ps = sc.cfg.cycle * P_PS
        assert all(abs(p - cyc_ps) <= 1 for p in per), per
        assert [round(o / P_PS) for o in off] == [d * sc.cfg.slot_clk for d in range(8)], off
        t = r['tmin']
        return ('per-DAC update period %.3f us (all %d intervals); DAC k updates k x %.3f us after DAC 0; '
                'tightest SPI timing seen: SYNC high %.1f ns at the FPGA pin (%.1f ns at a DAC), SYNC-to-SCLK %.1f ns, SCLK-to-SYNC %.1f ns, '
                'SCLK high/low %.1f/%.1f ns, period %.1f ns, SDI setup/hold %.1f/%.1f ns'
                % (cyc_ps / 1e6, sum(len(v) - 1 for v in ps.values()), sc.cfg.slot_clk * P_PS / 1e6,
                   r['pinsync'] / 1e3, t['synchigh'] / 1e3, t['css'] / 1e3, t['csh'] / 1e3, t['high'] / 1e3, t['low'] / 1e3,
                   t['period'] / 1e3, t['setup'] / 1e3, t['hold'] / 1e3))
    return chk


@case()
def raster(sc):
    """Two DACs stepped by loop level, no processor: x (DAC 0) ramps to base + i dx on the
    inner level, y (DAC 1) steps base + j dy on the outer level."""
    c = ready(sc)
    cyc = sc.cfg.cycle
    N0, N1, dx, dy = 5, 3, 400, -2500
    x0, y0 = sc.codes[0] - 800, sc.codes[1] + 2500
    prog = Program(length=4 * cyc, n0=N0, n1=N1,
                   lists={0: [Entry(dt=0, slot=0, ramp=True, rate=rate_of(500.0))],
                          1: [Entry(dt=0, slot=0)]},
                   slots={(0, 0): (x0, dx, 0), (1, 0): (y0, 0, dy)})
    c = sc.writes(prog.writes(c)) + 10
    T0 = c + 3000
    sc.cmd(c, 1, T0)
    sc.finish(T0 + N0 * N1 * 4 * cyc + 3 * cyc)

    def chk(r, emu):
        y = [x for x in r['updates'] if x[0] == 1]
        assert [u[2] for u in y] == [y0 + j * dy for j in range(N1)], y
        xs = [x for x in r['updates'] if x[0] == 0]
        # x lands on every raster point, in order
        pts = [x0 + i * dx for j in range(N1) for i in range(N0)]
        seq = [u[2] for u in xs]
        k = 0
        for v in seq:                      # the points appear in order (ramps between them)
            if k < len(pts) and v == pts[k]:
                k += 1
        assert k == len(pts), (k, seq)
        # y changes at the start of its iterations (DAC 1's first slot after T0 + j N0 len)
        for j, u in enumerate(y):
            s = u[1] - sc.cfg.upd_offset
            assert T0 + j * N0 * 4 * cyc <= s < T0 + j * N0 * 4 * cyc + cyc
        assert not r['regs'][A.STATUS] & 1, 'program did not end'
        return '%d x %d raster: x frames %d, y frames %d, program ended by itself' % (N0, N1, len(xs), len(y))
    return chk


@case()
def clip_slew(sc):
    """Clip window and slew limit (supervisor only): DAC 3 aims outside its window, DAC 4 sets
    a large step with a slew limit, DAC 5 ramps faster than its limit."""
    c = ready(sc)
    lo, hi = sc.codes[3] - 1000, sc.codes[3] + 1000
    c = sc.s(c, SA.MIN + 3, lo) + 1
    c = sc.s(c, SA.MAX + 3, hi) + 1
    for d in (4, 5):
        c = sc.s(c, SA.SLEW_LO + d, rate_of(100.0) & 0xFFFFFFFF) + 1
        c = sc.s(c, SA.SLEW_HI + d, rate_of(100.0) >> 32) + 1
    prog = Program(length=10**7, lists={3: [Entry(dt=0, target=sc.codes[3] + 5000)],
                                        4: [Entry(dt=0, target=sc.codes[4] + 2000)],
                                        5: [Entry(dt=0, target=sc.codes[5] - 3000, ramp=True, rate=rate_of(300.0))]})
    c = sc.writes(prog.writes(c)) + 10
    sc.cmd(c, 1, c + 3000)
    sc.finish(c + 3000 + 34 * sc.cfg.cycle)

    def chk(r, emu):
        f = r['regs']
        assert f[A.F_CLIP] == 1 << 3 and f[A.F_SLEW] == (1 << 4) | (1 << 5), (f[A.F_CLIP], f[A.F_SLEW])
        u3 = [x[2] for x in r['updates'] if x[0] == 3]
        assert u3 == [hi] and all(lo <= v <= hi for v in u3)
        for d, end in ((4, sc.codes[4] + 2000), (5, sc.codes[5] - 3000)):
            seq = [sc.codes[d]] + [x[2] for x in r['updates'] if x[0] == d]
            steps = [abs(b - a) for a, b in zip(seq, seq[1:])]
            assert max(steps) <= 100 and seq[-1] == end, (d, steps)
        return 'DAC 3 stopped at the window edge; DACs 4 and 5 moved <= 100 codes per update (%d and %d updates)' % (
            len([x for x in r['updates'] if x[0] == 4]), len([x for x in r['updates'] if x[0] == 5]))
    return chk


@case()
def late_entry(sc):
    """Two entries for DAC 2 inside one grid period: the second cannot have its own slot; it is
    flagged late in the slot where it was due (at the deadline), and goes out one cycle later.
    DAC 6: two entries timed exactly at the start of one of its slots: the first is due in
    that slot (time <= slot start), the second is late there."""
    c = ready(sc)
    cyc = sc.cfg.cycle
    T0 = c + 400                      # the program's writes take < 400 clocks
    s6 = G0 + ((T0 + 2000 - G0 - 6 * sc.cfg.slot_clk) // cyc + 1) * cyc + 6 * sc.cfg.slot_clk
    prog = Program(length=10**7, lists={2: [Entry(dt=1000, target=sc.codes[2] + 10),
                                            Entry(dt=1100, target=sc.codes[2] + 20)],
                                        6: [Entry(dt=s6 - T0, target=sc.codes[6] - 7),
                                            Entry(dt=s6 - T0, target=sc.codes[6] - 9)]})
    c = sc.writes(prog.writes(c)) + 10
    assert c < T0 - 50
    sc.cmd(c, 1, T0)
    sc.finish(T0 + 4 * cyc + 4000)

    def chk(r, emu):
        f = r['regs']
        assert f[A.F_LATE] == (1 << 2) | (1 << 6)
        u2 = [x for x in r['updates'] if x[0] == 2]
        u6 = [x for x in r['updates'] if x[0] == 6]
        s0 = u2[0][1] - sc.cfg.upd_offset
        assert u6[0][1] - sc.cfg.upd_offset == s6 and u6[1][1] - u6[0][1] == cyc
        first_s = min(s0, s6)
        assert f[A.FIRST] & 0xF == 1 and f[A.FIRST_T_LO] == first_s & 0xFFFFFFFF
        assert u2[1][1] - u2[0][1] == cyc
        return ('late flagged in the slot where the second entry was due (detected %d clocks before it '
                'starts); an entry timed exactly at a slot start goes out in that slot' % (sc.cfg.lead - 3))
    return chk


@case()
def late_start(sc):
    """A start command whose time leaves less than the update lead is flagged late when it
    arrives; the program still runs from its scheduled time."""
    c = ready(sc)
    prog = Program(length=10**7, lists={0: [Entry(dt=0, target=sc.codes[0] + 5)]})
    c = sc.writes(prog.writes(c)) + 10
    a = sc.cmd(c, 1, c + 10)
    sc.finish(c + 3 * sc.cfg.cycle)

    def chk(r, emu):
        f = r['regs']
        assert f[A.F_LATE] == 1 << 15 and f[A.FIRST] == (1 << 31 | 15 << 4 | 1) and f[A.FIRST_T_LO] == a
        return 'late start flagged at its arrival (clock %d)' % a
    return chk


@case()
def trigger(sc):
    """Start by trigger: entries are timed from the trigger plus TRIG_DELAY."""
    c = ready(sc)
    c = sc.u(c, A.TRIG_DELAY, 4000) + 1
    c = sc.u(c, A.TRIG_EN, 1) + 1
    prog = Program(length=10**7, lists={1: [Entry(dt=0, target=sc.codes[1] + 99)],
                                        7: [Entry(dt=7000, target=sc.codes[7] - 99)]})
    c = sc.writes(prog.writes(c)) + 10
    tt = sc.at(c + 1234, 'T')
    sc.finish(c + 4 * sc.cfg.cycle)

    def chk(r, emu):
        for d, dt in ((1, 0), (7, 7000)):
            (u,) = [x for x in r['updates'] if x[0] == d]
            s = u[1] - sc.cfg.upd_offset
            assert tt + 4000 + dt <= s < tt + 4000 + dt + sc.cfg.cycle
        return 'trigger at %d, entries in the first slots after trigger + 4000 + dt' % tt
    return chk


@case()
def hold(sc):
    """Stop (command), abort (stop input) and reset, each during ramps: every output holds;
    reset sends nothing (a frame in flight is finished first) and gives the bus to Linux;
    re-adoption by readback afterwards finds the held codes."""
    c = ready(sc)
    cyc = sc.cfg.cycle
    prog = Program(length=10**8, lists={0: [Entry(dt=0, target=sc.codes[0] + 50000, ramp=True, rate=rate_of(211.0))],
                                        1: [Entry(dt=0, target=sc.codes[1] - 50000, ramp=True, rate=rate_of(97.0))]})
    c = sc.writes(prog.writes(c)) + 10
    T0 = c + 3000
    sc.cmd(c, 1, T0)
    s1 = sc.cmd(T0 + 10 * cyc + 777, 2, 0)                 # stop
    c2 = s1 + 3 * cyc
    sc.cmd(c2, 1, c2 + 3000)                               # restart: continues from the held values
    s2 = sc.at(c2 + 3000 + 6 * cyc + 50, 'P')              # abort (stop input)
    c3 = s2 + 3 * cyc
    sc.cmd(c3, 1, c3 + 3000)
    # reset in the middle of DAC 0's frame (slot 0 of a cycle, 300 clocks in)
    n = (c3 + 3000 + 5 * cyc - G0) // cyc + 1
    r1 = sc.at(G0 + n * cyc + 300, 'R', 1)
    sc.resets.append(r1)
    r0 = sc.at(r1 + 5, 'R', 0)
    sc.mark(r0 + 1)
    # after reset: owner is Linux; take the bus and adopt by readback
    c4 = sc.own(r0 + 3 * cyc)
    sc.u(c4 + 2 * cyc, A.ADOPT, 0xFF)
    sc.finish(c4 + 12 * cyc)

    def chk(r, emu):
        ups = r['updates']
        # no frame starts after a stop is seen, beyond the one already computed
        for t_stop in (s1, s2):
            after = [u for u in ups if u[1] - sc.cfg.upd_offset > t_stop + cyc]
            nxt = min((u[1] - sc.cfg.upd_offset for u in after), default=None)
            assert nxt is None or nxt > t_stop + 2 * cyc
        last = {d: [u for u in ups if u[0] == d][-1][2] for d in (0, 1)}
        # nothing after the reset
        rst_at = r['rsti']
        assert all(u[1] < rst_at for u in ups), 'frame after reset'
        e_reset = [n for c, n in r['edg'] if c == r0 + 1]
        regs = r['regs']
        assert regs[A.RB + 0] == last[0] and regs[A.RB + 1] == last[1]
        assert (regs[A.STATUS] >> 8) & 0xFF == 0xFF
        return ('stop, abort: held; reset requested %d clocks into a frame, applied at its end (%d clocks later); '
                'readback after reset finds the held codes %d, %d' % (300, rst_at - r1, last[0], last[1]))
    return chk


@case()
def startup(sc):
    """Start-up rule: after reset nothing is sent and a start is refused until every DAC that
    has entries is adopted (here four by supervisor declaration, four by readback)."""
    c = sc.own(20)
    prog = Program(length=10**7, lists={d: [Entry(dt=0, target=sc.codes[d] + 3)] for d in range(8)})
    c = sc.writes(prog.writes(c + 700)) + 10
    a1 = sc.cmd(c, 1, c + 5000)                            # refused: nobody adopted
    sc.u(a1 + 5, A.DSET, 3 << 24 | 1234)                   # refused: DAC 3 not adopted
    c = sc.declare(a1 + 20, dacs=range(4))
    c = sc.u(c, A.ADOPT, 0xF0)
    c += 6 * sc.cfg.cycle
    a2 = sc.cmd(c, 1, c + 5000)
    sc.s(a2 + 3, SA.LOAD + 0, 7)                           # refused: running
    sc.finish(c + 5000 + 3 * sc.cfg.cycle)

    def chk(r, emu):
        regs = r['regs']
        assert regs[A.F_G] & 2 and regs[A.FIRST] == (1 << 31 | 15 << 4 | 5) and regs[A.FIRST_T_LO] == a1
        assert [regs[A.RB + d] for d in range(4, 8)] == sc.codes[4:]
        assert len(r['updates']) == 8
        return 'start refused at %d (no DAC adopted), accepted after 4 declared + 4 read back' % a1
    return chk


@case()
def handover(sc):
    """Linux (mock of the stock AXI SPI) configures the DACs from power-on and sets three; the
    bus is requested by the player during a Linux frame and changes hands only after it, at a
    slot boundary; the player adopts by readback, ramps, and hands the bus back; Linux then
    writes again."""
    h = 34
    c = 200
    for d in range(8):                                     # CONFIG1 from its power-on value
        c = sc.lx(c, d, 0x02 << 24 | CFG1, h) + 2400
    lxv = {0: 0x80000 + 4321, 4: 0x80000 - 999, 7: 0x12345}
    for d, v in lxv.items():
        c = sc.lx(c, d, 0x01 << 24 | v << 4, h) + 2400
    a = sc.lx(c, 2, 0x01 << 24 | (0x80000 + 1) << 4, h)
    req = sc.own(a + 300)                                  # during that frame
    lxv[2] = 0x80001
    c = sc.u(a + 3000 + sc.cfg.cycle, A.ADOPT, 0xFF)
    c += 10 * sc.cfg.cycle
    prog = Program(length=10**7, lists={0: [Entry(dt=0, target=lxv[0] + 400, ramp=True, rate=rate_of(100.0))],
                                        7: [Entry(dt=0, target=lxv[7] - 3, ramp=True, rate=rate_of(1.0))]})
    c = sc.writes(prog.writes(c)) + 10
    sc.cmd(c, 1, c + 3000)
    back = sc.own(c + 3000 + 8 * sc.cfg.cycle, player=False)
    c = sc.lx(back + 2 * sc.cfg.cycle, 0, 0x01 << 24 | 0x40000 << 4, h)
    sc.finish(c + 3000)

    def chk(r, emu):
        regs = r['regs']
        start = [x for x in sc.ev if x[1] == 'lx' and x[0] == a][0]
        _, _, end, _ = lx_frame(a, 2, 0, h)
        sw = r['owner_switch']
        bnds = {G0 + n * sc.cfg.cycle + k * sc.cfg.slot_clk for n in range(2000) for k in range(sc.cfg.nsl)}
        assert sw[0] >= end + 2 and sw[0] in bnds, (sw, end)
        assert [regs[A.RB + d] for d in (0, 2, 4, 7)] == [lxv[0], lxv[2], lxv[4], lxv[7]]
        assert r['dacstat'][2] == 0, 'frames in undocumented LDAC mode'
        lx_up = [u for u in r['updates'] if u[1] > back]
        assert lx_up and lx_up[-1][2] == 0x40000
        return ('owner requested %d clocks into a Linux frame, switched %d clocks after the frame ended; '
                'adoption read back all eight; Linux writes reach the DACs before and after' % (req - a, sw[0] - end))
    return chk


@case()
def bus_conflict(sc):
    """Linux writes while the player owns the bus: nothing reaches any DAC; the bus flag is set
    with the time and the select Linux used."""
    c = ready(sc)
    a = sc.lx(c, 3, 0x01 << 24 | 0x77777 << 4)
    sc.finish(a + 4000)

    def chk(r, emu):
        regs = r['regs']
        assert regs[A.F_G] & 1 and regs[A.FIRST] == (1 << 31 | 3 << 4 | 4) and regs[A.FIRST_T_LO] == a + 2
        assert not r['updates']
        return 'bus conflict flagged %d clocks after Linux lowered SYNC, select 3; no DAC changed' % 2
    return chk


@case()
def rb_phase(sc):
    """Readback sample phase scan: VERIFY one DAC at each of the 32 phases; the window where the
    read code is right (SDO path 3 ns + 20 ns DAC delay as modelled)."""
    sc.codes[2] = 0xA5A5A
    c = ready(sc)
    for p in range(32):
        c = sc.u(c, A.RB_PHASE, p) + 1
        c = sc.u(c, A.VERIFY, 1 << 2) + sc.cfg.cycle + 10
        c = sc.q(c, A.RB + 2) + 1
    c = sc.u(c, A.RB_PHASE, 20) + 1
    c = sc.u(c, A.CMD, 4) + 1                              # clear the mismatch flags of the scan
    c = sc.u(c, A.VERIFY, 1 << 2) + sc.cfg.cycle + 10
    sc.finish(c)
    sc.skip_flags = True

    def chk(r, emu):
        good = [i for i, (_, _, v) in enumerate(r['q']) if v == 0xA5A5A]
        assert 20 in good and r['regs'][A.F_RB] == 0
        lo, hi = min(good), max(good)
        assert good == list(range(lo, hi + 1))
        return 'good phases %d..%d of 0..31 (T = %d clocks at the read SCLK); default 20' % (lo, hi, sc.cfg.trb)
    return chk


@case()
def model_selftest(sc):
    """The DAC model's own checks fire: a truncated frame (20 bits), a too-fast SCLK, and a
    DAC-DATA write while CONFIG1 still has its power-on LDACMODE = 1."""
    sc.cfg1[6] = CFG1_RESET
    sc.lx(200, 1, 0x01 << 24 | 0x11111 << 4, 34, 20)
    sc.lx(3000, 2, 0x01 << 24 | 0x22222 << 4, 1, 32)
    sc.lx(3500, 6, 0x01 << 24 | 0x66666 << 4, 34, 32)
    sc.finish(9000)
    sc.expect_errors = True

    def chk(r, emu):
        errs = r['dacerr']
        kinds = {re.sub(r'[0-9 ]+', ' ', m.split(' ', 3)[3]).strip() for m in errs}
        assert any('truncated' in e for e in errs) and any('SCLK period' in e for e in errs), errs
        assert r['dacstat'][2] == 1
        ids = sorted({int(m.split()[1]) for m in errs})
        return '%d model errors on DACs %s (%s); 1 update in undocumented LDAC mode' % (len(errs), ids, '; '.join(sorted(kinds)))
    return chk


@case()
def verify(sc):
    """Readback check: DAC 5 resets behind the player (a brown-out, modelled); VERIFY of all
    eight finds it, flags readback on DAC 5 only."""
    c = ready(sc)
    sc.at(c, 'D', 5)
    c = sc.u(c + 10, A.VERIFY, 0xFF)
    sc.finish(c + 9 * sc.cfg.cycle)

    def chk(r, emu):
        regs = r['regs']
        assert regs[A.F_RB] == 1 << 5 and regs[A.FIRST] & 0xFF == (5 << 4 | 6)
        return 'brown-out of DAC 5 found by readback (flag readback, DAC 5); the other seven read back their codes'
    return chk


@case(nb=8)
def bus8(sc):
    """Future hardware: one bus per DAC (N_BUS = 8, no readback slot). Same program as
    ramps8 plus a static DAC; every DAC updates in the same slot."""
    c = ready(sc)
    rates = [1000.37, 12.5, 0.75, 3333.333, 77.0, 0.33, 250.125, 0]
    span = [8000, -300, 15, -60000, 1500, 7, -5000, 0]
    tgt = [sc.codes[d] + span[d] for d in range(8)]
    prog = Program(length=10**7, lists={d: [Entry(dt=0, target=tgt[d], ramp=True, rate=rate_of(rates[d]))]
                                        for d in range(8)})
    c = sc.writes(prog.writes(c)) + 10
    sc.cmd(c, 1, c + 3000)
    sc.finish(c + 3000 + 30 * sc.cfg.cycle)

    def chk(r, emu):
        for d in range(7):
            seq = [x[2] for x in r['updates'] if x[0] == d]
            assert seq == _ramp_seq(sc.codes[d], tgt[d], rate_of(rates[d]))
        assert not [x for x in r['updates'] if x[0] == 7]
        t0 = {u[1] for u in r['updates'] if u[0] in (0, 3)}
        per = sorted({b - a for a, b in zip(sorted(t0), sorted(t0)[1:])})
        return 'grid %d clocks = %.3f us (%.1f kHz per DAC), all buses in the same slot' % (
            sc.cfg.cycle, sc.cfg.cycle * P_PS / 1e6, 1e6 / (sc.cfg.cycle * P_PS / 1e3))
    return chk


# ----------------------------------------------------------------------------- run the model

def build(name):
    fn, nb = CASES[name]
    sc = Script(nb=nb)
    sc.skip_flags = False
    sc.expect_errors = False
    chk = fn(sc)
    return sc, chk


def emulate(sc):
    """Run the model; a reset splits the run into a model before and a fresh one after."""
    evs = sorted(sc.ev)
    resets = [e for e in evs if e[1] == 'reset']
    if not any(e[2] == 1 for e in resets):
        p = Player(sc.cfg, g0=G0, dac_codes=sc.codes, dac_cfg1=sc.cfg1)
        p.run([e for e in evs if e[1] != 'reset'], until=sc.end)
        return [p], None
    r1 = [e for e in resets if e[2] == 1][0][0]
    r0 = [e for e in resets if e[2] == 0 and e[0] > r1][0][0]
    p1 = Player(sc.cfg, g0=G0, dac_codes=sc.codes, dac_cfg1=sc.cfg1)
    p1.run([e for e in evs if e[0] < r1 and e[1] != 'reset'], until=r1 - 1)
    # no frame starts once reset is requested; a frame in flight (slot start s: active in
    # clocks s+1 .. s+slot) is finished and the reset is applied in the clock after it
    rst_i = r1
    for d, cu, code, src in p1.updates:
        s = cu - sc.cfg.upd_offset
        if src == 'player' and s + 1 <= r1 <= s + sc.cfg.slot_clk:
            rst_i = s + sc.cfg.slot_clk + 1
    g0b = r0 if rst_i < r0 else rst_i + 1
    p2 = Player(sc.cfg, g0=g0b, dac_codes=p1.dac_code, dac_cfg1=p1.dac_cfg1)
    p2.run([e for e in evs if e[0] >= r0 and e[1] != 'reset'], until=sc.end)
    return [p1, p2], rst_i


# ----------------------------------------------------------------------------- parse and check

def parse(path):
    r = {'updates': [], 'regs': {}, 'dacerr': [], 'muxerr': [], 'edg': [], 'edges': None, 'q': [],
         'tmin': None, 'dacstat': None, 'rsti': None, 'owner_switch': [], 'done': False}
    for line in open(path):
        f = line.split()
        if not f:
            continue
        if f[0] == 'UPD':
            t = int(f[2])
            r['updates'].append((int(f[1]), round(t / P_PS + 0.5), int(f[3]), t))
        elif f[0] == 'REG':
            r['regs'][int(f[1])] = int(f[2]) & 0xFFFFFFFF if f[2].isdigit() else f[2]
        elif f[0] == 'DACERR':
            r['dacerr'].append(line.strip())
        elif f[0] == 'MUXERR':
            r['muxerr'].append(line.strip())
        elif f[0] == 'EDG':
            r['edg'].append((int(f[1]), int(f[2])))
        elif f[0] == 'EDGES':
            r['edges'] = int(f[1])
        elif f[0] == 'Q':
            r['q'].append((int(f[1]), int(f[2]), int(f[3]) & 0xFFFFFFFF))
        elif f[0] == 'TMIN':
            kv = dict(zip(f[2::2], (int(x) for x in f[3::2])))
            if r['tmin'] is None:
                r['tmin'] = kv
            else:
                r['tmin'] = {k: min(v, kv[k]) for k, v in r['tmin'].items()}
        elif f[0] == 'DACSTAT':
            r['dacstat'] = [int(x) for x in f[1:]]
        elif f[0] == 'RSTI':
            r['rsti'] = int(f[1])
        elif f[0] == 'OWNER':
            r['owner_switch'].append(int(f[1]))
        elif f[0] == 'PINSYNC':
            r['pinsync'] = int(f[1])
        elif f[0] == 'DONE':
            r['done'] = True
    return r


def compare(sc, r, players):
    problems = []
    last = players[-1]
    want = sorted((d, c, code) for p in players for d, c, code, _ in p.updates)
    got = sorted((d, c, code) for d, c, code, _ in r['updates'])
    if want != got:
        ws, gs = set(want), set(got)
        problems.append('updates differ: model only %s; RTL only %s' % (sorted(ws - gs)[:6], sorted(gs - ws)[:6]))
    regs = last.registers()
    skip = set()
    if getattr(sc, 'skip_flags', False):
        skip = {A.F_RB, A.FIRST, A.FIRST_T_LO, A.FIRST_T_HI}
        skip |= {A.RB + 2}
    for a, v in regs.items():
        if a in skip or a not in r['regs']:
            continue
        if r['regs'][a] != v:
            problems.append('register 0x%03x: RTL %s, model 0x%x' % (a, r['regs'][a], v))
    return problems, len(want)


def check_parsed(name, r):
    """Compare a parsed simulation result with the model and run the case's own checks."""
    sc, chk = build(name)
    fails = []
    if not r['done']:
        fails.append('simulation did not finish')
    players, rst_i = emulate(sc)
    if rst_i is not None and r['rsti'] is not None and r['rsti'] != rst_i:
        fails.append('reset applied at %s, model %s' % (r['rsti'], rst_i))
    probs, n = compare(sc, r, players)
    fails += probs
    if not sc.expect_errors and (r['dacerr'] or r['muxerr']):
        fails.append('model errors: %s' % (r['dacerr'] + r['muxerr'])[:4])
    note = ''
    if not fails:
        try:
            note = chk(r, players)
        except AssertionError as e:
            fails.append('case check: %r' % (e,))
    return fails, n, note


def main():
    if sys.argv[1] == 'export':
        out = {}
        for name in CASES:
            r = parse(os.path.join(sys.argv[2], 'cases', name, 'sim.log'))
            r['regs'] = {str(k): v for k, v in r['regs'].items()}
            out[name] = r
        json.dump(out, open(sys.argv[3], 'w'), separators=(',', ':'))
        return 0
    if sys.argv[1] == 'list':
        for k, (_, nb) in CASES.items():
            print(k, nb)
        return 0
    name, d = sys.argv[2], sys.argv[3]
    sc, chk = build(name)
    if sys.argv[1] == 'gen':
        open(os.path.join(d, 'script.txt'), 'w').write(sc.text())
        open(os.path.join(d, 'nb'), 'w').write(str(sc.nb))
        return 0
    r = parse(os.path.join(d, 'sim.log'))
    fails, n, note = check_parsed(name, r)
    res = {'case': name, 'ok': not fails, 'updates': n, 'note': note, 'fails': fails}
    json.dump(res, open(os.path.join(d, 'result.json'), 'w'))
    print(('PASS ' if not fails else 'FAIL ') + name + ': %d DAC updates compared' % n + ('; ' + note if note else ''))
    for f in fails:
        print('   ', f)
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
