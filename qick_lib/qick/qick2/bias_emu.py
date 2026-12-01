"""Reference model of the QICK II bias player (pure Python, no hardware).

The rules are in ``slab/notes/qick2-bias-realtime.md`` (section 7, "as built"); the RTL is
``firmware/ip/qick2_bias_player_v1/src/qick2_bias_player.sv``. The xsim testbench in
``slab/sim/bias_player/`` replays each case through both and compares every DAC update
(DAC, clock, code), the sticky flags, the first fault and the readable registers;
``slab/tests/test_qick2_bias.py`` replays the stored RTL results against this model.

The model is clock-exact where the rules depend on order (when a command is visible to an
update, when ownership changes, when a readback lands) and abstract elsewhere: a DAC update
is one atomic computation at its compute clock, and a frame is one record.

Time is counted in player clocks (the tProc timing clock): ``t`` is the absolute time input,
which the testbench drives with the clock count, so the time of clock c is c. The player's
grid starts at clock ``g0`` (the first clock after reset).

Visibility: an input in clock a is seen by anything that reads state in clock a+1 or later.
The update of slot s, bus b reads state in clock ``s - lead + b*cpd`` (its E0).

Small example (take the bus, declare the present codes, ramp DAC 0 by 1000 codes)::

    from qick.qick2.bias_emu import Cfg, Entry, Program, Player, A, SA
    cfg = Cfg()
    codes = [0x80000] * 8
    ev = [(20, 'u', A.OWNER, 1)] + [(900 + d, 's', SA.LOAD + d, codes[d]) for d in range(8)]
    prog = Program(length=10**6, lists={0: [Entry(dt=0, target=0x80000 + 1000, ramp=True, rate=100 << 24)]})
    ev += prog.writes(at=9000) + [(9100, 'cmd', 1, 12000)]
    p = Player(cfg, g0=10, dac_codes=codes).run(ev, until=200000)
    assert [code for _, _, code, _ in p.updates] == [0x80000 + 100 * k for k in range(1, 11)]
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = ["Cfg", "Entry", "Program", "Player", "Fault", "A", "SA", "KIND", "M_HOLD", "M_SET",
           "M_RAMP", "VW", "FB", "lx_frame"]

FB = 24                     # fractional bits of value, rate and slew
VW = 44                     # 20 integer + 24 fraction
VMASK = (1 << VW) - 1
TMASK = (1 << 48) - 1
M_HOLD, M_SET, M_RAMP = 0, 1, 2
KIND = {1: "late", 2: "clip", 3: "slew", 4: "bus", 5: "refused", 6: "readback"}
CH_CMD = 15


class A:
    """User port word addresses."""
    OWNER, CMD, T0_LO, T0_HI, TRIG_DELAY, TRIG_EN, LEN, N0, N1 = 0x000, 0x001, 0x002, 0x003, 0x004, 0x005, 0x006, 0x007, 0x008
    ADOPT, VERIFY, DSET, RB_PHASE = 0x009, 0x00A, 0x00B, 0x00C
    LIST = 0x010            # + dac: first | count << 8
    SLOTS = 0x020           # + dac*8 + slot*4 + (0 base, 1 step level 0, 2 step level 1)
    SCHED = 0x400           # + entry*4 + word
    # read
    STATUS, F_LATE, F_CLIP, F_SLEW, F_RB, F_G, FIRST, FIRST_T_LO, FIRST_T_HI = 0x080, 0x081, 0x082, 0x083, 0x084, 0x085, 0x086, 0x087, 0x088
    GRID_T_LO, GRID_T_HI, CYCLE, SLOT = 0x089, 0x08A, 0x08B, 0x08C
    CODE, RB, VMIN, VMAX, SLEW_LO, MODE = 0x090, 0x0A0, 0x0B0, 0x0C0, 0x0D0, 0x0E0


class SA:
    """Supervisor port addresses (+ dac)."""
    MIN, MAX, SLEW_LO, SLEW_HI, LOAD = 0x00, 0x10, 0x20, 0x30, 0x40


@dataclass(frozen=True)
class Cfg:
    n_dac: int = 8
    n_bus: int = 1
    clk_div: int = 16
    slot_t: int = 36
    rb_en: bool = True
    rb_div: int = 2
    lead: int = 24
    cpd: int = 6
    # pin timing of the RTL (registered outputs), used to place frames in time
    pin_lag: int = 2

    @property
    def dpb(self): return self.n_dac // self.n_bus
    @property
    def slot_clk(self): return self.slot_t * self.clk_div
    @property
    def trb(self): return self.clk_div * self.rb_div
    @property
    def rb_clk(self): return 2 * self.slot_t * self.trb if self.rb_en else 0
    @property
    def nsl(self): return self.dpb + (1 if self.rb_en else 0)
    @property
    def cycle(self): return self.dpb * self.slot_clk + self.rb_clk
    @property
    def upd_offset(self):
        """Clocks from a slot's start to the DAC's update (32nd SCLK falling edge)."""
        return self.pin_lag + 34 * self.clk_div + self.clk_div // 2


@dataclass
class Entry:
    """One schedule entry. ``target`` is a code, or ``slot`` names a parameter slot.
    ``ramp`` with a nonzero ``rate`` (codes per update x 2^24) ramps; otherwise a set."""
    dt: int
    target: int = 0
    slot: Optional[int] = None
    ramp: bool = False
    rate: int = 0

    def words(self) -> List[int]:
        w1 = (self.target & 0xFFFFF) | ((1 if self.slot is not None else 0) << 20) \
            | (((self.slot or 0) & 1) << 21) | ((1 if self.ramp else 0) << 24)
        return [self.dt & 0xFFFFFFFF, w1, self.rate & 0xFFFFFFFF, (self.rate >> 32) & 0xFFF]

    @staticmethod
    def from_words(w: Sequence[int]) -> "Entry":
        src = (w[1] >> 20) & 1
        return Entry(dt=w[0], target=w[1] & 0xFFFFF, slot=((w[1] >> 21) & 1) if src else None,
                     ramp=bool((w[1] >> 24) & 1), rate=w[2] | ((w[3] & 0xFFF) << 32))


@dataclass
class Program:
    """Per-DAC entry lists, one body of ``length`` clocks repeated n0 x n1 times.
    ``slots[(dac, slot)] = (base, step_level0, step_level1)`` (signed codes)."""
    length: int
    lists: Dict[int, List[Entry]] = field(default_factory=dict)
    n0: int = 1
    n1: int = 1
    slots: Dict[Tuple[int, int], Tuple[int, int, int]] = field(default_factory=dict)
    n_dac: int = 8

    def writes(self, at: int) -> List[tuple]:
        """User-port writes (one per clock from ``at``) that load the program."""
        w = [(A.LEN, self.length), (A.N0, self.n0), (A.N1, self.n1)]
        addr = 0
        for d in range(self.n_dac):
            ents = self.lists.get(d, [])
            w.append((A.LIST + d, addr | (len(ents) << 8)))
            for e in ents:
                for k, x in enumerate(e.words()):
                    w.append((A.SCHED + 4 * addr + k, x))
                addr += 1
        for (d, s), vals in self.slots.items():
            for k, v in enumerate(vals):
                w.append((A.SLOTS + 8 * d + 4 * s + k, v & 0xFFFFFFFF))
        return [(at + i, 'u', a, v) for i, (a, v) in enumerate(w)]


@dataclass(frozen=True)
class Fault:
    clock: int          # clock in which it was detected
    prio: int           # 0 engine, 1 command, 2 bus, 3 readback
    kind: int
    chan: int
    time: int

    @property
    def name(self): return KIND[self.kind]


def lx_frame(a: int, sel: int, word: int, half: int, nbits: int = 32):
    """Pin schedule of the mock Linux writer (as the stock AXI SPI with manual slave select):
    (sync_fall, [sclk rise clocks], sync_rise, 32nd falling clock or None)."""
    rises = [a + half * (1 + 2 * i) for i in range(nbits)]
    end = a + half * (2 * nbits + 1)
    last_fall = a + half * (2 + 2 * 31) if nbits >= 32 else None
    return a, rises, end, last_fall


def _s(v: int, w: int) -> int:
    v &= (1 << w) - 1
    return v - (1 << w) if v >> (w - 1) else v


class _Dac:
    def __init__(self):
        self.valid = False
        self.value = 0
        self.target = 0
        self.rate = 0
        self.mode = M_HOLD
        self.last = 0
        self.ptr = 0
        self.base = 0
        self.c0 = 0
        self.c1 = 0
        self.a0 = [0, 0]
        self.a1 = [0, 0]
        self.done = True
        self.init_req = False
        self.hold_req = False
        self.load_req: Optional[int] = None
        self.dset_req: Optional[int] = None
        self.rb_code = 0
        # supervisor
        self.vmin = 0
        self.vmax = 0xFFFFF
        self.slew = VMASK
        # program
        self.first = 0
        self.count = 0
        self.sb = [0, 0]
        self.st0 = [0, 0]
        self.st1 = [0, 0]


class Player:
    """Run the bias player's rules over a list of input events.

    Events are tuples ``(clock, kind, *args)``:
    ``('u', addr, data)`` user write; ``('s', addr, data)`` supervisor write;
    ``('cmd', op, time)`` timed command (1 start, 2 stop); ``('trig',)`` one-clock trigger
    pulse; ``('stop',)`` one-clock stop pulse; ``('lx', sel, word, half, nbits)`` a Linux
    transfer starting at that clock.

    ``dac_codes``: what the eight DACs hold at the start (the testbench presets its models).
    """

    def __init__(self, cfg: Cfg = Cfg(), g0: int = 10, dac_codes: Optional[Sequence[int]] = None,
                 dac_cfg1: Optional[Sequence[int]] = None):
        self.cfg = cfg
        self.g0 = g0
        # CONFIG1 of each DAC, for when a Linux frame updates the output (LDACMODE, bit 14)
        self.dac_cfg1 = list(dac_cfg1) if dac_cfg1 is not None else [0x000E00] * cfg.n_dac
        self.d = [_Dac() for _ in range(cfg.n_dac)]
        self.dac_code = list(dac_codes) if dac_codes is not None else [0] * cfg.n_dac
        self.owner = False
        self.want = False
        self.running = False
        self.T0 = 0
        self.t0_reg = 0
        self.trig_delay = 0
        self.trig_en = False
        self.length = 0
        self.n0 = 1
        self.n1 = 1
        self.rb_phase = 20
        self.rb_req = 0
        self.rb_adopt = 0
        self.rb_act = False
        self.mem: Dict[int, List[int]] = {}
        self.faults: List[Fault] = []
        self.clear_at: List[int] = []
        self.grid_t = 0
        self.frame_req: Dict[int, Tuple[int, int, int]] = {}   # slot start -> (bus, dac, code) per bus key
        self.updates: List[Tuple[int, int, int, str]] = []    # (dac, clock, code, source)
        self.lx_busy: List[Tuple[int, int]] = []              # (sync fall, sync rise)
        self.lx_touch: List[Tuple[int, int]] = []             # (clock of a pin edge, sel)
        self._q: list = []
        self._seq = 0

    # ------------------------------------------------------------------ scheduling
    def _at(self, clock: int, phase: int, prio: float, fn):
        self._seq += 1
        heapq.heappush(self._q, (clock, phase, prio, self._seq, fn))

    def _write(self, clock: int, prio: float, fn):
        """A state change visible from ``clock``. prio orders writes landing in one clock
        as the RTL's statement order does (later statements win)."""
        self._at(clock, 0, prio, fn)

    def _fault(self, clock, prio, kind, chan, time):
        self.faults.append(Fault(clock, prio, kind, chan, time & TMASK))

    def _lx_idle(self, c: int) -> bool:
        return not any(a <= c - 2 < e for a, e in self.lx_busy)

    # ------------------------------------------------------------------ run
    def run(self, events: Sequence[tuple], until: int) -> "Player":
        cfg = self.cfg
        for ev in events:
            c = ev[0]
            self._at(c, 1, 5, lambda c=c, ev=ev: self._input(c, ev))
            if ev[1] == 'lx':
                a, rises, end, _ = lx_frame(c, *ev[2:])
                self.lx_busy.append((a, end))
                self.lx_touch.append((a + 2, ev[2]))
                self.lx_touch.extend((r + 2, ev[2]) for r in rises)
        for c, sel in self.lx_touch:
            self._at(c, 1, 4, lambda c=c, sel=sel: self._touch(c, sel))
        n = 0
        while self.g0 + n * cfg.cycle <= until + cfg.cycle:
            base = self.g0 + n * cfg.cycle
            for k in range(cfg.nsl):
                s = base + k * cfg.slot_clk
                if k < cfg.dpb:
                    for b in range(cfg.n_bus):
                        cc = s - cfg.lead + b * cfg.cpd
                        if cc - b * cfg.cpd - 1 >= self.g0:
                            self._at(cc, 1, 1, lambda cc=cc, s=s, b=b, k=k: self._compute(cc, s, b, k))
                self._at(s, 1, 0, lambda s=s, k=k: self._boundary(s, k))
            n += 1
        while self._q and self._q[0][0] <= until:
            _, _, _, _, fn = heapq.heappop(self._q)
            fn()
        return self

    # ------------------------------------------------------------------ grid
    def _boundary(self, s: int, k: int):
        cfg = self.cfg
        sw = (self.want != self.owner) and self._lx_idle(s)
        if k < cfg.dpb:
            for b in range(cfg.n_bus):
                key = (s, b)
                if key in self.frame_req:
                    dac, code = self.frame_req.pop(key)
                    if self.owner and not sw:
                        self.updates.append((dac, s + cfg.upd_offset, code, 'player'))
                        self.dac_code[dac] = code
        if k == 0:
            self.grid_t = s
        if cfg.rb_en and k == cfg.dpb and self.owner and not sw and self.rb_req and not self.rb_act:
            j = (self.rb_req & -self.rb_req).bit_length() - 1
            adopt = bool(self.rb_adopt >> j & 1)
            self.rb_act = True
            X = s + 2 + 70 * cfg.trb + self.rb_phase
            self._write(s + 1, 6, lambda j=j: self._rb_clear(j))
            self._write(X, -1, lambda: setattr(self, 'rb_act', False))
            self._at(X, 1, 3, lambda X=X, j=j, adopt=adopt: self._rb_done(X, j, adopt))
        if sw:
            want = self.want
            self._write(s + 1, 5, lambda want=want: self._switch(want))

    def _rb_clear(self, j):
        self.rb_req &= ~(1 << j)
        self.rb_adopt &= ~(1 << j)

    def _switch(self, want):
        self.owner = want
        if not want:
            for st in self.d:
                st.valid = False
                st.load_req = None
                st.dset_req = None
            self.rb_req = 0
            self.rb_adopt = 0

    def _rb_done(self, X, j, adopt):
        code = self.dac_code[j]
        st = self.d[j]

        def w():
            st.rb_code = code
            if adopt:
                st.load_req = code
        self._write(X + 1, 6, w)
        if not adopt and st.valid and code != st.last:
            self._fault(X, 3, 6, j, X)

    def _touch(self, c, sel):
        if self.owner:
            self._fault(c, 2, 4, sel & 7, c)

    def _compute(self, cc: int, s: int, b: int, k: int):
        cfg = self.cfg
        dac = b * cfg.dpb + k
        st = self.d[dac]
        S = s
        # consume requests (cleared at the end of this clock; a newer write survives)
        init, hold, load, dset = st.init_req, st.hold_req, st.load_req, st.dset_req

        def clr():
            st.init_req = False
            st.hold_req = False
            st.load_req = None
            st.dset_req = None
        self._write(cc + 1, 0, clr)

        ptr, base, c0, c1 = st.ptr, st.base, st.c0, st.c1
        a0, a1 = list(st.a0), list(st.a1)
        done = st.done
        if init:
            ptr, base, c0, c1, a0, a1 = 0, self.T0, 0, 0, [0, 0], [0, 0]
            done = st.count == 0
        valid = st.valid or load is not None
        value, last, rate, target, mode = st.value, st.last, st.rate, st.target, st.mode
        if load is not None:
            value, last, mode, target = load << FB, load, M_HOLD, load
        elif hold:
            mode = M_HOLD
        elif dset is not None:
            mode, target = M_SET, dset
        running = self.running
        L = self.length
        n0 = self.n0 or 1
        n1 = self.n1 or 1
        cnt, first = st.count, st.first
        vmin, vmax, slew = st.vmin, st.vmax, st.slew

        due = False
        if valid and running and not done and ptr < cnt:
            e = Entry.from_words(self.mem.get((first + ptr) & 0xFF, [0, 0, 0, 0]))
            te = (base + e.dt) & TMASK
            if ptr + 1 < cnt:
                nbase, nexists, naddr = base, True, first + ptr + 1
            else:
                nbase = (base + L) & TMASK
                nexists = not (c0 + 1 >= n0 and c1 + 1 >= n1)
                naddr = first
            if te <= S:
                due = True
                if e.slot is not None:
                    target = _s(st.sb[e.slot] + a0[e.slot] + a1[e.slot], 33)
                else:
                    target = e.target
                if e.ramp and e.rate != 0:
                    mode, rate = M_RAMP, e.rate
                else:
                    mode = M_SET
                if ptr + 1 < cnt:
                    ptr += 1
                else:
                    ptr, base = 0, nbase
                    if c0 + 1 < n0:
                        c0 += 1
                        a0 = [_s(a0[i] + st.st0[i], 32) for i in range(2)]
                    else:
                        c0, a0 = 0, [0, 0]
                        if c1 + 1 < n1:
                            c1 += 1
                            a1 = [_s(a1[i] + st.st1[i], 32) for i in range(2)]
                        else:
                            done = True
                if te + cfg.cycle <= S:
                    self._fault(cc + 2, 0, 1, dac, S)
                if nexists:
                    n = Entry.from_words(self.mem.get(naddr & 0xFF, [0, 0, 0, 0]))
                    if nbase + n.dt <= S:
                        self._fault(cc + 3, 0, 1, dac, S)
        tc = vmin if target < vmin else vmax if target > vmax else target
        if mode != M_HOLD and (target < vmin or target > vmax):
            self._fault(cc + 4, 0, 2, dac, S)
        tv = tc << FB
        if mode == M_SET:
            pv = tv
        elif mode == M_RAMP:
            if value < tv:
                pv = min(value + rate, tv)
            elif value > tv:
                pv = tv if rate >= value - tv else value - rate
            else:
                pv = tv
        else:
            pv = value
        if pv > value and pv - value > slew:
            pv = value + slew
            self._fault(cc + 5, 0, 3, dac, S)
        elif pv < value and value - pv > slew:
            pv = value - slew
            self._fault(cc + 5, 0, 3, dac, S)
        owner = self.owner
        code = pv >> FB

        def wb():
            if valid:
                st.value, st.target, st.rate = pv, target, rate
                st.mode = M_HOLD if (mode != M_HOLD and pv == tv) else mode
                st.last = code
                st.valid = True
            else:
                st.mode = M_HOLD
            st.ptr, st.base, st.c0, st.c1, st.a0, st.a1, st.done = ptr, base, c0, c1, a0, a1, done
        self._write(cc + 6, 0, wb)
        if valid and code != last and owner:
            self.frame_req[(s, b)] = (dac, code)
        # end of program: running clears one clock after every DAC is done
        self._at(cc + 6, 1, 2, lambda c=cc + 6: self._end_check(c))

    def _alldone(self):
        return all((st.done and not st.init_req) or st.count == 0 for st in self.d)

    def _end_check(self, c):
        if self.running and self._alldone():
            self._write(c + 1, 2, lambda: setattr(self, 'running', False))

    # ------------------------------------------------------------------ inputs
    def _input(self, a: int, ev: tuple):
        kind = ev[1]
        cfg = self.cfg
        W = lambda prio, fn: self._write(a + 1, prio, fn)
        if kind == 'u':
            addr, data = ev[2], ev[3]
            self._user(a, addr, data, W)
        elif kind == 's':
            addr, data = ev[2], ev[3]
            d = addr & 0xF
            grp = addr >> 4
            if grp == 4:
                if not self.running and self.owner:
                    W(1.7, lambda: setattr(self.d[d], 'load_req', data & 0xFFFFF))
                else:
                    self._fault(a, 1, 5, d, a)
            elif d < cfg.n_dac:
                st = self.d[d]
                if grp == 0:
                    W(1.6, lambda: setattr(st, 'vmin', data & 0xFFFFF))
                elif grp == 1:
                    W(1.6, lambda: setattr(st, 'vmax', data & 0xFFFFF))
                elif grp == 2:
                    W(1.6, lambda: setattr(st, 'slew', (st.slew & ~0xFFFFFFFF) | data))
                elif grp == 3:
                    W(1.6, lambda: setattr(st, 'slew', (st.slew & 0xFFFFFFFF) | ((data & 0xFFF) << 32)))
        elif kind == 'cmd':
            op, t = ev[2], ev[3]
            if op == 1:
                self._start(a, t, W)
            elif op == 2:
                self._stop(W)
        elif kind == 'trig':
            if self.trig_en:
                self._start(a, a + self.trig_delay, W)
        elif kind == 'stop':
            self._stop(W)
        elif kind == 'poke':                     # testbench: the DAC's register changes by itself
            self.dac_code[ev[2]] = ev[3]
        elif kind == 'lx':
            sel, word, half, nbits = ev[2:]
            _, _, end, last_fall = lx_frame(a, sel, word, half, nbits)
            if nbits == 32 and last_fall is not None:
                def lxw(sel=sel, word=word, lf=last_fall, end=end):
                    if self.owner:
                        return
                    if (word >> 24) == 0x01:
                        code = (word >> 4) & 0xFFFFF
                        # LDACMODE = 1 with LDAC grounded: the DAC model updates at SYNC rising
                        when = end if self.dac_cfg1[sel] >> 14 & 1 else lf
                        self.updates.append((sel, when, code, 'linux'))
                        self.dac_code[sel] = code
                    elif (word >> 24) == 0x02:
                        self.dac_cfg1[sel] = word & 0x8CFFD0
                self._at(last_fall, 1, 9, lxw)

    def _user(self, a, addr, data, W):
        cfg = self.cfg
        if addr == A.OWNER:
            W(1, lambda: setattr(self, 'want', bool(data & 1)))
            if not data & 1:
                self._stop(W)
        elif addr == A.CMD:
            if data & 1:
                self._start(a, self.t0_reg, W)
            if data & 2:
                self._stop(W)
            if data & 4:
                self.clear_at.append(a)
        elif addr == A.T0_LO:
            W(1, lambda: setattr(self, 't0_reg', (self.t0_reg & ~0xFFFFFFFF) | data))
        elif addr == A.T0_HI:
            W(1, lambda: setattr(self, 't0_reg', (self.t0_reg & 0xFFFFFFFF) | ((data & 0xFFFF) << 32)))
        elif addr == A.TRIG_DELAY:
            W(1, lambda: setattr(self, 'trig_delay', data))
        elif addr == A.TRIG_EN:
            W(1, lambda: setattr(self, 'trig_en', bool(data & 1)))
        elif addr == A.LEN:
            W(1, lambda: setattr(self, 'length', data))
        elif addr == A.N0:
            W(1, lambda: setattr(self, 'n0', data & 0xFFFF))
        elif addr == A.N1:
            W(1, lambda: setattr(self, 'n1', data & 0xFFFF))
        elif addr == A.ADOPT:
            m = data & ((1 << cfg.n_dac) - 1)
            W(1, lambda: (setattr(self, 'rb_req', self.rb_req | m), setattr(self, 'rb_adopt', self.rb_adopt | m)))
        elif addr == A.VERIFY:
            m = data & ((1 << cfg.n_dac) - 1)
            W(1, lambda: setattr(self, 'rb_req', self.rb_req | m))
        elif addr == A.RB_PHASE:
            W(1, lambda: setattr(self, 'rb_phase', data & 0x1F))
        elif addr == A.DSET:
            d = (data >> 24) & 0xF
            if not self.running and self.owner and self.d[d].valid:
                st = self.d[d]
                W(1.5, lambda: (setattr(st, 'dset_req', data & 0xFFFFF), setattr(st, 'hold_req', False)))
            else:
                self._fault(a, 1, 5, d, a)
        elif A.LIST <= addr < A.LIST + cfg.n_dac:
            st = self.d[addr - A.LIST]
            W(1, lambda: (setattr(st, 'first', data & 0xFF), setattr(st, 'count', (data >> 8) & 0xFF)))
        elif A.SLOTS <= addr < A.SLOTS + 8 * cfg.n_dac:
            off = addr - A.SLOTS
            st, s, k = self.d[off >> 3], (off >> 2) & 1, off & 3
            v = _s(data, 32)
            arr = {0: st.sb, 1: st.st0, 2: st.st1}.get(k)
            if arr is not None:
                W(1, lambda: arr.__setitem__(s, v))
        elif A.SCHED <= addr < A.SCHED + 0x400:
            e, w = (addr - A.SCHED) >> 2, addr & 3

            def mw(e=e, w=w):
                self.mem.setdefault(e, [0, 0, 0, 0])[w] = data
            W(1, mw)

    def _start(self, a, T0, W):
        cfg = self.cfg
        ok = (not self.running and self.owner and self.want
              and all(st.valid or st.count == 0 for st in self.d))
        if ok:
            def w():
                self.running = True
                self.T0 = T0 & TMASK
                for st in self.d:
                    st.init_req = True
            W(3, w)
            if T0 <= a + cfg.lead:
                self._fault(a, 1, 1, CH_CMD, a)
            # all-empty program ends at once
            self._at(a + 1, 1, 2, lambda c=a + 1: self._end_check(c))
        else:
            self._fault(a, 1, 5, CH_CMD, a)

    def _stop(self, W):
        def w():
            self.running = False
            for st in self.d:
                st.hold_req = True
        W(4, w)

    # ------------------------------------------------------------------ results
    def flags(self) -> dict:
        """Sticky flags and the first fault as the registers show them at the end."""
        cut = max(self.clear_at) if self.clear_at else -1
        fs = sorted((f for f in self.faults if f.clock >= cut), key=lambda f: (f.clock, f.prio))
        out = {'late': 0, 'late_cmd': 0, 'clip': 0, 'slew': 0, 'rb': 0, 'bus': 0, 'refused': 0,
               'first': None}
        for f in fs:
            if f.kind == 1:
                if f.chan == CH_CMD:
                    out['late_cmd'] = 1
                else:
                    out['late'] |= 1 << f.chan
            elif f.kind == 2:
                out['clip'] |= 1 << f.chan
            elif f.kind == 3:
                out['slew'] |= 1 << f.chan
            elif f.kind == 6:
                out['rb'] |= 1 << f.chan
            elif f.kind == 4:
                out['bus'] = 1
            elif f.kind == 5:
                out['refused'] = 1
        if fs:
            out['first'] = (fs[0].kind, fs[0].chan, fs[0].time)
        return out

    def registers(self) -> Dict[int, int]:
        """Expected values of the readable user registers at the end of the run."""
        cfg = self.cfg
        f = self.flags()
        valid = sum(1 << i for i, st in enumerate(self.d) if st.valid)
        loadp = sum(1 << i for i, st in enumerate(self.d) if st.load_req is not None)
        r = {
            A.STATUS: (int(self.running) | int(self.owner) << 1 | int(self.want) << 2
                       | int(bool(self.rb_req) or self.rb_act) << 3 | valid << 8 | loadp << 16),
            A.F_LATE: f['late'] | f['late_cmd'] << 15,
            A.F_CLIP: f['clip'], A.F_SLEW: f['slew'], A.F_RB: f['rb'],
            A.F_G: f['bus'] | f['refused'] << 1,
            A.FIRST: 0, A.FIRST_T_LO: 0, A.FIRST_T_HI: 0,
            A.GRID_T_LO: self.grid_t & 0xFFFFFFFF, A.CYCLE: cfg.cycle, A.SLOT: cfg.slot_clk,
        }
        if f['first']:
            k, ch, t = f['first']
            r[A.FIRST] = 1 << 31 | ch << 4 | k
            r[A.FIRST_T_LO] = t & 0xFFFFFFFF
            r[A.FIRST_T_HI] = t >> 32
        for i, st in enumerate(self.d):
            r[A.CODE + i] = st.last
            r[A.RB + i] = st.rb_code
            r[A.VMIN + i] = st.vmin
            r[A.VMAX + i] = st.vmax
            r[A.SLEW_LO + i] = st.slew & 0xFFFFFFFF
            r[A.MODE + i] = st.mode
        return r

    def player_updates(self):
        return [(d, c, code) for d, c, code, src in self.updates if src == 'player']
