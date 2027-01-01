"""Reference model of sequence streaming into a QICK II player (slab/notes/qick2-one-image.md).
No RTL exists. The player, its tables, loops, lookups, slots and frames are unchanged; a block of
the block table may be a *stream block*, whose length and entries come from memory.

Stream (little endian, 8-byte aligned): segments, each an 8-byte header followed by records,
padded to 8 bytes. A segment is one iteration of a stream block.
  header  n:16 (pulses)  len:24 (G cycles)  fmt:2  step:8  magic:14
  GRID8   1 B: pulse index, one every ``step`` cycles; 255 = no pulse
  SHORT32 4 B: pulse:8  delta:8 (cycles since the previous start)  phase:16 (added)
  FULL64  8 B: pulse:8  dt:16  sub:4  ovr:2  0:2  value:32
          ovr 1: phase += value; 2: gain = value >> 16, phase += (value & 0xffff) << 16;
          3: frame increment = value
A block may also ``open`` a descriptor (a stream in memory): the ring is flushed once the emitter
has finished earlier stream entries, and filling starts from the new address.

Per channel: a ring of ``ring`` bytes filled in bursts from a shared memory (:class:`Mem`), an
unpacker (one 8-byte word read and one record written per cycle), a header FIFO and a record FIFO.
A record or header that comes too late is an underrun (sticky, first fault kept); no pulse is
dropped or shifted without a flag.
"""
from collections import deque
from dataclasses import dataclass, replace
from typing import Dict, List, Sequence

import numpy as np

from .player_emu import Entry, Fixed, Lookup, Loop, Player, Tables, _Tok

GRID8, SHORT32, FULL64 = 0, 1, 2
SIZE = {GRID8: 1, SHORT32: 4, FULL64: 8}
MAGIC = 0x2A5C
REST = 255
G_HZ = 537.6e6


# ---------------------------------------------------------------------------------- encoding

def segment(fmt: int, length: int, recs, step: int = 0) -> bytes:
    """One segment. GRID8: recs = pulse indices (REST = none), length = step * slots.
    SHORT32: (pulse, start, phase32). FULL64: (pulse, start, sub, ovr, value)."""
    if not 6 <= length < 1 << 24:
        raise ValueError("segment length")
    if fmt == GRID8:
        r = np.asarray(recs, dtype=np.uint8)
        if not 1 <= step < 256 or length != step * len(r) or length > 1 << 16:
            raise ValueError("grid segment: length = step * slots, at most 65536 cycles")
        n, body = int((r != REST).sum()), r.tobytes()
    elif fmt == SHORT32:
        w, last = [], 0
        for i, (p, t, ph) in enumerate(recs):
            d = t - last
            if not (0 if i == 0 else 1) <= d < 256:
                raise ValueError("delta out of range")
            w.append(p | d << 8 | (((ph + 0x8000) >> 16) & 0xFFFF) << 16)
            last = t
        n, body = len(w), np.array(w, dtype="<u4").tobytes()
    else:
        w = []
        for p, t, sub, ovr, v in recs:
            if not (0 <= t < 1 << 16 and 0 <= p < 256 and 0 <= sub < 16 and 0 <= ovr < 4):
                raise ValueError("field out of range")
            w.append(p | t << 8 | sub << 24 | ovr << 28 | (v & 0xFFFFFFFF) << 32)
        n, body = len(w), np.array(w, dtype="<u8").tobytes()
    if n >= 1 << 16:
        raise ValueError("too many records in a segment")
    h = n | length << 16 | fmt << 40 | step << 42 | MAGIC << 50
    return np.array([h], dtype="<u8").tobytes() + body + bytes(-len(body) % 8)


def check_segments(data: bytes) -> int:
    """The number of segments; ValueError if a header is wrong or the last segment is cut off (the player
    would wait for the missing records without a flag)."""
    p = k = 0
    while p < len(data):
        h = int.from_bytes(data[p:p + 8], "little")
        n, ln, f, st = h & 0xFFFF, h >> 16 & 0xFFFFFF, h >> 40 & 3, h >> 42 & 255
        if len(data) - p < 8 or h >> 50 != MAGIC or f == 3 or (f == GRID8 and (not st or ln % st)):
            raise ValueError("segment %d, byte %d: not a header" % (k, p))
        b = ln // st if f == GRID8 else (4 if f == SHORT32 else 8) * n
        p, k = p + 8 + b + -b % 8, k + 1
    if p != len(data):
        raise ValueError("segment %d is cut off" % (k - 1))
    return k


def decode(data: bytes) -> List[tuple]:
    """Items in stream order: (bytes needed, 'H', n, len) or (bytes needed, 'R', pulse, dt, sub,
    ovr, value) or (bytes needed, 'N') for an empty grid slot."""
    out, pos = [], 0
    while pos < len(data):
        h = int.from_bytes(data[pos:pos + 8], "little")
        if h >> 50 != MAGIC:
            raise ValueError("no segment header at byte %d" % pos)
        n, length, fmt, step = h & 0xFFFF, h >> 16 & 0xFFFFFF, h >> 40 & 3, h >> 42 & 0xFF
        pos += 8
        out.append((pos, "H", n, length))
        slots, t = (length // step if fmt == GRID8 else n), 0
        for i in range(slots):
            w = int.from_bytes(data[pos:pos + SIZE[fmt]], "little")
            pos += SIZE[fmt]
            if fmt == GRID8:
                out.append((pos, "N") if w == REST else (pos, "R", w, i * step, 0, 0, 0))
            elif fmt == SHORT32:
                t += w >> 8 & 0xFF
                out.append((pos, "R", w & 0xFF, t, 0, 1, (w >> 16) << 16))
            else:
                out.append((pos, "R", w & 0xFF, w >> 8 & 0xFFFF, w >> 24 & 15, w >> 28 & 3, w >> 32))
        pos += -pos % 8
    return out


# ---------------------------------------------------------------------------------- memory

@dataclass(frozen=True)
class MemCfg:
    """One shared memory. Times in ns. ``row`` is the loss per burst that sets the efficiency.
    PL: set to what was measured on a ZCU216 (slab/notes/qick2-ddr-bench.md): 6.9 GB/s of 1 KB reads
    without writes, 6.55 GB/s with 2 us of writes every 50 us, 1.0-1.2 us latency under load."""
    name: str = "PL"
    peak: float = 10.66e9            # bytes per second
    burst: int = 1024
    row: float = 43.5
    trefi: float = 7800.0
    trfc: float = 400.0              # 350 ns plus closing the rows
    lat: float = 1000.0              # request to data under load (70-100 ns without load)
    jitter: float = 200.0            # mean of an exponential added to it
    hog_every: float = 50000.0       # another master takes the memory: mean interval,
    hog: float = 2400.0              # and for how long (20 KB of writes cost this much read time)
    outstanding: int = 4             # bursts requested and not delivered, per channel


PL = MemCfg()
PS = MemCfg(name="PS", peak=19.2e9, row=23.0, lat=1500.0, jitter=500.0, hog_every=100000.0, hog=5000.0)


class Mem:
    """Bursts served one at a time, in the order the arbiter gives them; times in G cycles."""

    def __init__(self, cfg: MemCfg = PL, seed: int = 0):
        self.c, self.rng = cfg, np.random.default_rng(seed)
        k = G_HZ * 1e-9
        self.k, self.free, self.busy_bytes = k, 0.0, 0
        self.xfer = (cfg.burst / cfg.peak * 1e9 + cfg.row) * k
        self.ref, self.rfc = cfg.trefi * k, cfg.trfc * k
        self.next_ref = self.rng.uniform(0, self.ref)
        self.next_hog = self.rng.exponential(cfg.hog_every * k) if cfg.hog else float("inf")

    def serve(self, t: float) -> float:
        """Serve one burst requested at or before t; returns its delivery time."""
        s = max(t, self.free)
        while True:                                               # a stall starts when the bus is free
            if self.next_ref <= s + self.xfer:
                self.free = max(self.free, self.next_ref) + self.rfc
                self.next_ref += self.ref
            elif self.next_hog <= s + self.xfer:
                self.free = max(self.free, self.next_hog) + self.c.hog * self.k
                self.next_hog = self.free + self.rng.exponential(self.c.hog_every * self.k)
            else:
                break
            s = max(s, self.free)
        self.free = s + self.xfer
        self.busy_bytes += self.c.burst
        return self.free + (self.c.lat + self.rng.exponential(self.c.jitter)) * self.k


class Reader:
    """A channel's ring, burst requests and unpacker."""

    def __init__(self, streams: Sequence[bytes], ring: int = 16384, recs: int = 16):
        self.items = [decode(s) for s in streams]
        self.size = [len(s) for s in streams]
        self.ring, self.nrec = ring, recs
        self.gen, self.k = 0, None
        self.recs, self.hdrs, self.flight = deque(), deque(), deque()
        self.last = 0.0
        self.low, self.primed = ring, False

    def open(self, k: int):
        self.gen += 1
        self.k, self.req, self.got, self.words, self.i = k, 0, 0, 0, 0
        self.primed = False
        self.recs.clear()
        self.hdrs.clear()

    def wants(self, c: MemCfg) -> bool:
        return (self.k is not None and self.req < self.size[self.k] and len(self.flight) < c.outstanding
                and self.req + c.burst - 8 * self.words <= self.ring)

    def request(self, mem: Mem, t: float):
        self.last = max(self.last, mem.serve(t))                  # in order per channel
        self.req += mem.c.burst
        self.flight.append((self.last, self.gen, mem.c.burst))

    def step(self, t: int):
        while self.flight and self.flight[0][0] <= t:
            _, g, n = self.flight.popleft()
            if g == self.gen:
                self.got = min(self.got + n, self.size[self.k])
        if self.k is None:
            return
        it = self.items[self.k]
        if self.i >= len(it):
            return
        self.primed = self.primed or self.got - 8 * self.words > self.ring - 2048
        if self.primed and self.got < self.size[self.k]:
            self.low = min(self.low, self.got - 8 * self.words)
        used = it[self.i - 1][0] if self.i else 0
        if 8 * (self.words + 1) <= self.got and 8 * self.words - used <= 8:
            self.words += 1
        have = 8 * self.words
        while self.i < len(it) and it[self.i][1] == "H" and it[self.i][0] <= have and len(self.hdrs) < 4:
            self.hdrs.append(it[self.i][2:])
            self.i += 1
        if self.i < len(it) and it[self.i][0] <= have and it[self.i][1] != "H" and len(self.recs) < self.nrec:
            if it[self.i][1] == "R":
                self.recs.append(it[self.i][2:])
            self.i += 1


# ---------------------------------------------------------------------------------- the player

class TraceReader(Reader):
    """A reader whose headers and records become visible at given cycles (taken from an RTL run), to
    compare the RTL with the model cycle for cycle when data is late. ``hdr``, ``rec``: {(opens so far,
    headers or records consumed so far): cycle}; what was never seen has no entry."""

    def __init__(self, streams, hdr, rec):
        super().__init__(streams)
        self.t = (hdr, rec)
        self.used, self.shown, self.nopen, self.left = [0, 0], [False, False], 0, [[], []]

    def open(self, k):
        self.k, self.nopen = k, self.nopen + 1
        for i, q in enumerate((self.hdrs, self.recs)):    # taken in the cycle before
            self.used[i] += self.shown[i] and not q
        self.shown = [False, False]
        self.recs.clear()
        self.hdrs.clear()
        self.left = [[x[2:] for x in reversed(self.items[k]) if x[1] == w] for w in "HR"]

    def step(self, t):
        for i, q in enumerate((self.hdrs, self.recs)):    # only the next one matters: shown from its cycle on
            if self.shown[i] and not q:
                self.used[i] += 1
                self.shown[i] = False
            if not q and self.left[i] and self.t[i].get((self.nopen, self.used[i]), 1 << 60) <= t:
                q.append(self.left[i].pop())
                self.shown[i] = True


class MemReader(Reader):
    """A reader that looks its stream up when it opens it: ``entry(k)`` -> the stream's bytes at that moment
    (the table may change during a run). Its data are there at once: no underrun from a slow memory."""

    def __init__(self, entry):
        super().__init__([])
        self.entry = entry

    def open(self, k):
        data = self.entry(k)
        self.items, self.size = {k: decode(data)}, {k: len(data)}
        super().open(k)
        self.req = self.got = len(data)


class StreamPlayer(Player):
    """``player_emu.Player`` with stream blocks. ``stream``: indices of the stream blocks (their
    table length is ignored, reps = number of segments); ``opens``: block -> descriptor."""

    @property
    def can_jump(self):                  # the reader works every cycle: no cycle is passed over when there are streams
        return not self.stream

    def __init__(self, tables: Tables, streams: Sequence[bytes], stream=(), opens: Dict[int, int] = None,
                 ring: int = 16384, reader=None):
        self.reader = reader                                      # () -> Reader; default: one over ``streams``
        self.stream, self.opens = set(stream), dict(opens or {})
        self.streams, self.ringsize = streams, ring
        super().__init__(tables)

    def reset(self):
        super().reset()
        self.rd = self.reader() if self.reader else Reader(self.streams, self.ringsize)
        self.to_open, self.dry, self.nread, self.waited, self.by_cmd = None, False, 0, False, False
        self.dries: List[tuple] = []

    # headers replace the length and count of a stream block, one per iteration
    def _hand_over(self, b, blk, base):
        if b in self.opens:
            self.to_open = self.opens[b]
        if b in self.stream:
            n, length = self.rd.hdrs.popleft()
            blk = replace(blk, start=self.nread, n=n, len=length)
            self.nread += n
            self.mode.blk = blk
        super()._hand_over(b, blk, base)

    def _phase_b(self):
        # a start command must name a table block: a stream block is reported as missing
        self.by_cmd = True
        rs = super()._phase_b()
        self.by_cmd = False
        return rs

    def _enter(self, b, base):
        if self.by_cmd and b in self.stream:
            self.mode = None
            return [("miss", "block", b, self.t, b)]
        return super()._enter(b, base)

    def _peek(self, r):
        if r.it + 1 < r.blk.reps:
            return r.b
        nx = r.blk.next
        if isinstance(nx, Fixed):
            return nx.b
        if isinstance(nx, Lookup):
            return nx.tgt[self.dec[0]] if self.dec is not None and self.dec[0] < len(nx.tgt) else None
        if isinstance(nx, Loop):
            return nx.body if self.cnt.get(nx.lvl % self.cfg.nLevels, 0) + 1 < nx.count else nx.exit
        return None

    def _phase_a(self):
        r = self.mode
        if (r is not None and r.base + r.blk.len <= self.t + self.cfg.kE and self._ready(r)
                and self._peek(r) in self.stream and (not self.rd.hdrs or self.to_open is not None)):
            if self.dry:
                return []
            self.dry = True
            self.dries.append(("miss", "entry", self.nread, self.t, self._peek(r)))      # a header, not a record
            return [self.dries[-1]]
        self.dry = False
        return super()._phase_a()

    def _phase_c(self):
        d = self.desc[0] if self.desc else None
        if d is None or d.b not in self.stream:
            return super()._phase_c()
        c = self.cfg
        if not (d.avail <= self.t and len(self.fifo) < c.fifo):
            return []
        if not self.rd.recs:
            self.waited = True
            return []
        p, dt, sub, ovr, val = self.rd.recs.popleft()
        waited, self.waited = self.waited, False
        a = d.start + d.k
        d.k += 1
        if d.k >= d.n:
            self.desc.pop(0)
            self.fins.append(self.t)
        tk = _Tok(self.t + c.pipe, 0, d.b, a, None, d.snap)
        self.fifo.append(tk)
        pu = self.tb.get_pulse(p)
        if pu is None:
            return [("miss", "pulse", p, self.t, d.b)]
        if ovr == 1 or ovr == 2:
            ph = d.snap[pu.phase.i] if hasattr(pu.phase, "i") else pu.phase
            pu = (replace(pu, phase=(ph + val) % c.mask) if ovr == 1 else
                  replace(pu, phase=(ph + ((val & 0xFFFF) << 16)) % c.mask, gain=val >> 16))
        elif ovr == 3:
            pu = replace(pu, inc=val)
        S = d.base + dt + (0 if pu.toff is None else d.snap[pu.toff % c.nSlots])
        tk.S, tk.ep = S, (Entry(p, dt, sub), pu)
        out = []
        if waited and S < self.t + c.pipe:                        # it had to wait and is now late
            out.append(("miss", "entry", a, self.t, d.b))
        if (self.lastS is not None and S <= self.lastS) or d.dend <= S:
            out.append(("order", d.b, a, S, self.t))
        self.lastS = S
        return out

    def step(self, inp=None):
        if self.to_open is not None and not any(d.b in self.stream for d in self.desc):
            self.rd.open(self.to_open)
            self.to_open = None
        self.rd.step(self.t)
        return super().step(inp)


class OpenOrder:
    """``StreamPlayer.opens`` when the stream table changes during the run: the k-th open, by any of ``blocks``,
    takes entry k of the player's stream list."""

    def __init__(self, blocks):
        self.blocks, self.n = set(blocks), 0

    def __contains__(self, b):
        return b in self.blocks

    def __getitem__(self, b):
        self.n += 1
        return self.n - 1


def lockstep(players: List[StreamPlayer], mem: Mem, until: int, inputs=None, hook=None):
    """Run players and the shared memory together. ``inputs``: cycle -> {player index: Inp};
    ``hook(t, i, records, inputs)`` may add later inputs (readout stand-ins)."""
    inputs = inputs if inputs is not None else {}
    rr, n = 0, len(players)
    for t in range(until):
        if mem.free <= t + 1:
            for j in range(n):                                    # round robin, one burst at a time
                p = players[(rr + j) % n]
                if p.rd.wants(mem.c):
                    p.rd.request(mem, t)
                    rr = (rr + j + 1) % n
                    break
        now = inputs.pop(t, {})
        for i, p in enumerate(players):
            rec = p.step(now.get(i))
            if hook is not None and rec:
                hook(t, i, rec, inputs)


def fluid(nch: int, bytes_per_cycle: float, mem: Mem, cycles: int, ring: int = 16384):
    """Fast check of one operating point: every channel drains its full ring at a constant rate
    from cycle 0, all together. Returns (first underrun cycle or None, lowest ring level in
    bytes, bytes per second delivered)."""
    B, r = mem.c.burst, bytes_per_cycle
    i, last = [0] * nch, [0.0] * nch                              # bursts asked after the prefill
    fl = [deque() for _ in range(nch)]
    low, first, now, ptr = float(ring), None, 0.0, 0
    while now < cycles:
        best, nxt = None, float("inf")
        for j in range(nch):
            c = (ptr + j) % nch
            while fl[c] and fl[c][0] <= now:
                fl[c].popleft()
            el = (i[c] + 1) * B / r                               # room for a burst
            if len(fl[c]) >= mem.c.outstanding:
                el = max(el, fl[c][0])
            if el <= now:
                best = c
                break
            nxt = min(nxt, el)
        if best is None:
            now = nxt
            continue
        c = best
        ptr = (c + 1) % nch
        last[c] = max(last[c], mem.serve(now))
        fl[c].append(last[c])
        need = (ring + i[c] * B) / r                              # when its first byte is played
        low = min(low, (need - last[c]) * r)
        if last[c] > need and first is None:
            first = int(need)
        i[c] += 1
        now = max(now, mem.free)
    return first, low, sum(i) * B / (max(now, 1) / G_HZ)
