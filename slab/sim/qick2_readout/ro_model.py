"""QICK II readout, one tone: bit-exact model of the recommended candidate (A/B).

The RTL (`firmware/ip/qick2_readout_v1/src/qick2_ro_tone.sv`) follows these rules clock for
clock; `check_rtl.py` compares every output against `run()` below.

Build parameters (`Cfg`):
  L     lanes per clock at the input (8: real ADC samples at 2457.6 MS/s on a 307.2 MHz
        clock, candidate A; 1 or 2: complex samples from the converter's DDC, candidate B)
  CPLX  0: real samples, 1: complex (I, Q) samples
  W     1: integration weights built (complex, one per clock); 0: boxcar only
  NW    weight memory address bits (2^NW clocks of weights)
  QD    window-record queue depth
  DLO   decision lead: the control decides for the input word of time T at clock T - DLO
        (a pipeline constant of the RTL: DLO = 16)

Sample index: the input word on the port while t_now = T holds samples n = L*T + k,
k = 0..L-1 (lane k). Absolute-time phase, no accumulator, no reset:

    theta(n) = (pinc * n + phase) mod 2^32
    (c, s)   = carrier(theta)     the generator's quarter-wave table + Taylor term,
                                  18-bit, amplitude 2^17 - 2 (numerics.cand_rtl_carrier)
    real:    p(n) = x(n) * (c - j s)
    complex: p(n) = (xi + j xq) * (c - j s) = (xi c + xq s) + j (xq c - xi s)

Per clock T of a window (lanes outside the window are zero):

    y(T)  = floor((sum_k p(L T + k) + 2^(RS-1)) / 2^RS)        RS = 11, both components
    z(T)  = y(T)                                                boxcar (wen = 0)
          = floor((y(T) * (wr + j wi) + 2^14) / 2^15)           weights (wen = 1), each part
                                                                (wr, wi) = Wmem[waddr + m],
                                                                m = clock index in the window
    I + jQ = sum over the window's clocks of z(T)                48-bit two's complement
    bit    = (I >= thr)

So for a tone A cos(2 pi f n / fs + phi) at the window's own frequency, I + jQ is about
64 * (A/2) * N * exp(j(phi - phase')) for N samples (2^17/2^11 = 64), with no image
term left after a whole number of cycles. Today's readout reports the conjugate.

Window records (one per clock at most): S (clock of the first input word), sub (first
lane), nm1 (length - 1, in samples), pinc, phase, wen, waddr, thr, tag, trace.
The window covers samples L*A + sub .. L*A + sub + nm1, A = its actual first clock.

Control rules, per clock c (t_now = c), deciding for T = c + DLO:
  1. If the current window has clocks left (rem > 0): T belongs to it; rem -= 1.
     Else, if the queue's head has S <= T: the head starts at A = T, rem = q =
     (sub + nm1) >> log2 L. If S < T it is a fault: *overlap* if S <= the previous
     window's last clock, otherwise *late*. A late or overlapping window still runs, at
     A, with its full length and absolute-time phase.
     Else: idle.
  2. A record arriving in clock c joins the queue (usable from clock c + 1). If the queue
     already holds QD records after step 1, the record is *dropped* (fault).
  Faults are sticky per kind; the first fault's kind, clock c and tag are latched
  (step 1's fault before step 2's within one clock).
Outputs at fixed latencies after the clock E of the window's last input word (Cfg.lat):
  result record (tag, seq, A, I, Q, bit, late, overlap) at E + lat('res');
  result-bus bit (bit, tag) at E + lat('rb');
  trace sample y(T) of a window with trace = 1 at T + lat('tr').
"""
import os
import sys
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'qick2_generator'))
import numerics as gnum  # noqa: E402  (the generator's carrier, reused unchanged)

RS = 11          # lane-sum rounding shift
WS = 15          # weight scale: 2^15 = 1.0
AW = 48          # accumulator width
LW = 24          # length field width (nm1 = length - 1, samples)
LO_AMP = gnum.RTL_A   # 2^17 - 2

# Pipeline constants of the RTL (clock of an input word at the port -> output clock);
# check_rtl.py measures them on the RTL and compares.
DLO = 16           # decision lead: the control decides for word T at clock T - DLO


@dataclass
class Cfg:
    L: int = 8
    CPLX: int = 0
    W: int = 1
    NW: int = 10
    QD: int = 4

    @property
    def lg(self):
        return int(self.L).bit_length() - 1

    @property
    def nlv(self):
        """adder-tree levels after the products: log2(L * (CPLX + 1))"""
        return (self.L * (self.CPLX + 1)).bit_length() - 1

    def lat(self, key):
        """'tr': y(T) at T + 4 + nlv; 'res', 'rb': accumulators after the last word,
        5 more with weights (two cascaded DSPs), 1 more without."""
        ly = 4 + self.nlv
        if key == 'tr':
            return ly
        if key in ('res', 'rb'):
            return ly + (5 if self.W else 1)
        if key == 'dlo':
            return DLO
        raise KeyError(key)


def wrap(v, bits):
    v = int(v) & ((1 << bits) - 1)
    return v - (1 << bits) if v >> (bits - 1) else v


def carrier(theta):
    """cos, sin (18-bit, amplitude 2^17 - 2) of 32-bit phases, exactly as the RTL."""
    return gnum.cand_rtl_carrier(np.asarray(theta, dtype=np.int64) & 0xFFFFFFFF)


def lane_sums(x, T0, pinc, phase, cfg, mask=None):
    """y(T) for consecutive clocks T0, T0+1, ... of input words x.
    x: real: int array (nclk, L); complex: (nclk, L, 2) [..., 0] = I, [..., 1] = Q.
    mask: bool (nclk, L), lanes inside the window. Returns yI, yQ (int64 arrays)."""
    x = np.asarray(x, dtype=np.int64)
    nclk = x.shape[0]
    L = cfg.L
    n = (L * (T0 + np.arange(nclk, dtype=np.int64)))[:, None] + np.arange(L, dtype=np.int64)[None, :]
    theta = (pinc * (n & 0xFFFFFFFF) + phase) & 0xFFFFFFFF
    c, s = carrier(theta)
    if cfg.CPLX:
        xi, xq = x[..., 0], x[..., 1]
        pI = xi * c + xq * s
        pQ = xq * c - xi * s
    else:
        pI = x * c
        pQ = -(x * s)
    if mask is not None:
        pI = np.where(mask, pI, 0)
        pQ = np.where(mask, pQ, 0)
    h = 1 << (RS - 1)
    return (pI.sum(axis=1) + h) >> RS, (pQ.sum(axis=1) + h) >> RS


def weight_apply(yI, yQ, wr, wi):
    h = 1 << (WS - 1)
    zI = (yI * wr - yQ * wi + h) >> WS
    zQ = (yI * wi + yQ * wr + h) >> WS
    return zI, zQ


def window_mask(nclk, sub, nm1, L):
    """Lanes of each clock of a window starting at lane sub with nm1 + 1 samples."""
    k = np.arange(nclk * L).reshape(nclk, L)
    return (k >= sub) & (k <= sub + nm1)


def integrate(xw, A, rec, wmem, cfg):
    """One window: xw = the input words of clocks A..E. Returns (I, Q, ys)."""
    L = cfg.L
    q = (rec['sub'] + rec['nm1']) >> cfg.lg
    assert xw.shape[0] == q + 1
    mask = window_mask(q + 1, rec['sub'], rec['nm1'], L)
    yI, yQ = lane_sums(xw, A, rec['pinc'], rec['phase'], cfg, mask)
    if cfg.W and rec.get('wen', 0):
        idx = (rec['waddr'] + np.arange(q + 1)) & ((1 << cfg.NW) - 1)
        wr = np.array([wrap(wmem[i] & 0xFFFF, 16) for i in idx], dtype=np.int64)
        wi = np.array([wrap(wmem[i] >> 16, 16) for i in idx], dtype=np.int64)
        zI, zQ = weight_apply(yI, yQ, wr, wi)
    else:
        zI, zQ = yI, yQ
    I = wrap(int(zI.sum()), AW)
    Q = wrap(int(zQ.sum()), AW)
    return I, Q, (yI, yQ)


def control(arrivals, t0, ncyc, cfg):
    """Window starts from timed records. arrivals: {clock c: record dict}, clocks
    t0 .. t0 + ncyc - 1 (absolute, t_now units, like the records' S).
    Returns (starts, faults): starts = list of (A, rec, late, ovl, seq); faults = list of
    (kind, c, tag) in order, kind 1 late, 2 overlap, 3 dropped."""
    dlo = DLO
    queue, starts, faults = [], [], []
    rem, e_prev, seq = 0, None, 0
    for c in range(t0, t0 + ncyc):
        T = c + dlo
        if rem > 0:
            rem -= 1
        elif queue and queue[0]['S'] <= T:
            r = queue.pop(0)
            late = ovl = 0
            if r['S'] < T:
                if e_prev is not None and r['S'] <= e_prev:
                    ovl = 1
                    faults.append((2, c, r['tag']))
                else:
                    late = 1
                    faults.append((1, c, r['tag']))
            q = (r['sub'] + r['nm1']) >> cfg.lg
            starts.append((T, r, late, ovl, seq))
            seq += 1
            rem = q
            e_prev = T + q
        if c in arrivals:
            if len(queue) >= cfg.QD:
                faults.append((3, c, arrivals[c]['tag']))
            else:
                queue.append(arrivals[c])
    return starts, faults


def run(x, t0, arrivals, wmem, cfg, ncyc):
    """The whole tone unit. x: input words for clocks t0, t0+1, ... ; arrivals keyed by
    t_now clock; decisions for clocks t0 .. t0 + ncyc - 1. All times absolute.
    Returns dict with 'res' (list of (clock, fields)), 'rb', 'tr', 'faults', 'flags', 'ff'."""
    starts, faults = control(arrivals, t0, ncyc, cfg)
    res, rb, tr = [], [], []
    for (A, r, late, ovl, seq) in starts:
        q = (r['sub'] + r['nm1']) >> cfg.lg
        xw = x[A - t0:A - t0 + q + 1]
        if xw.shape[0] < q + 1:
            continue                    # window runs past the simulated input
        I, Q, (yI, yQ) = integrate(xw, A, r, wmem, cfg)
        E = A + q
        bit = int(I >= wrap(r['thr'], AW))
        res.append((E + cfg.lat('res'), dict(tag=r['tag'], seq=seq, A=A, I=I, Q=Q, bit=bit,
                                             late=late, ovl=ovl)))
        rb.append((E + cfg.lat('rb'), dict(bit=bit, tag=r['tag'])))
        if r.get('trace', 0):
            for m in range(q + 1):
                tr.append((A + m + cfg.lat('tr'), dict(I=int(yI[m]), Q=int(yQ[m]), tag=r['tag'],
                                                       first=int(m == 0), last=int(m == q))))
    flags = {k: int(any(f[0] == k for f in faults)) for k in (1, 2, 3)}
    ff = None
    if faults:
        k, c, tag = faults[0]
        ff = dict(kind=k, time=c, tag=tag)
    return dict(res=res, rb=rb, tr=tr, faults=faults, flags=flags, ff=ff,
                starts=[(A, r['tag']) for A, r, *_ in starts])


# ------------------------------------------------------------------ references
def ideal(x, T0, rec, wmem, cfg):
    """Float reference: sum over the window of x(n) exp(-j theta(n)) * w, scaled by the
    model's gain 2^17/2^11 (so the result is directly comparable with I + jQ).
    theta(n) exact (float of the 32-bit phase), no table, no rounding."""
    L = cfg.L
    q = (rec['sub'] + rec['nm1']) >> cfg.lg
    x = np.asarray(x[:q + 1], dtype=np.float64)
    mask = window_mask(q + 1, rec['sub'], rec['nm1'], L)
    n = (L * (T0 + np.arange(q + 1, dtype=np.int64)))[:, None] + np.arange(L, dtype=np.int64)[None, :]
    th = ((rec['pinc'] * (n & 0xFFFFFFFF) + rec['phase']) & 0xFFFFFFFF) * (2 * np.pi / 2**32)
    lo = np.exp(-1j * th)
    if cfg.CPLX:
        xs = x[..., 0] + 1j * x[..., 1]
    else:
        xs = x
    y = (np.where(mask, xs * lo, 0)).sum(axis=1) * (LO_AMP / 2**RS)
    if cfg.W and rec.get('wen', 0):
        idx = (rec['waddr'] + np.arange(q + 1)) & ((1 << cfg.NW) - 1)
        w = np.array([wrap(wmem[i] & 0xFFFF, 16) + 1j * wrap(wmem[i] >> 16, 16) for i in idx]) / 2**WS
        y = y * w
    return y.sum()
