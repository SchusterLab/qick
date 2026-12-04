"""Bit-exact model of q2_avg (firmware/qick2/hdl/q2_avg.sv): the on-chip averager that sums
the QICK II readout's trace output into a table addressed by (row p, bin b).

The rules, which the RTL follows exactly (slab/notes/qick2-avgcap.md, section 12):

Inputs, one R clock at a time: the readout's trace (tv, tf, tl, tag, ti, tq; ti and tq are
27-bit signed) and its decision event ev (2 bits: 0 on time, 1 late, 2 overlap), which the
readout emits EVD clocks before the window's first trace sample. The model takes ev as
already aligned to tf (the bench gives it EVD clocks early).

Configuration (taken when the block is enabled): NB bins per row, NR rows, M trace samples
per bin (1..16), SH right shift (0..15). Valid when NB, NR >= 1, NR <= 2^RB, NB * NR <= 2^AW.

At a first sample (tf):
  - a window still open (no tl seen) is aborted: if it had written some but not all bins,
    a header-only op closes it (seq + 1, bad); ABORT flag; the new window counts as off;
  - classify: tag[15] = 1 -> ignored (nign); not enabled, clearing or bad configuration ->
    off (noff); ev != 0 -> late (nlate); p = tag[14:0] >= NR -> row (nrow); else accepted
    (nacc).
In an accepted window, every sample adds to the bin's pre-sum; every M samples a bin is
complete: bins 0..NB-1 each give one op, more bins set LEN and are dropped. At tl, a
partial bin or fewer than NB bins sets LEN; fewer than NB bins with at least one written
closes the row with a header-only op (seq + 1, bad, no count).
An op on bin b of row p (address p * NB + b):
  vI = sat18(floor((psI + 2^(SH-1)) / 2^SH)) (no rounding term when SH = 0), same for Q;
    SAT_IN when clamped;
  entry I += vI, Q += vQ (AI-bit signed, saturating; 40 in the build), P += vI^2 + vQ^2
    (AP-bit unsigned, saturating; 64); SAT_ACC and the first saturating (row, bin) when any clamps;
  header of row p: seq += (b == 0) + (b == NB - 1) (mod 2^32), count += (b == NB - 1)
    (saturating at 2^32 - 1), ovf |= saturated, bad |= bad.
So seq is odd exactly while a window is writing the row; a host read of the row between
two equal even seq values is a consistent snapshot (the RTL commits each header one clock
after its data).
"""

M32 = (1 << 32) - 1


def sat(v, lo, hi):
    if v < lo:
        return lo, True
    if v > hi:
        return hi, True
    return v, False


def round_shift(x, sh):
    return (x + (1 << (sh - 1) if sh else 0)) >> sh


class AvgModel:
    def __init__(self, AW, RB, AI=40, AP=64):
        self.AW, self.RB, self.AI, self.AP = AW, RB, AI, AP
        self.clear()
        self.enabled = False
        self.cfg = None

    def clear(self):
        self.I = [0] * (1 << self.AW)
        self.Q = [0] * (1 << self.AW)
        self.P = [0] * (1 << self.AW)
        self.cnt = [0] * (1 << self.RB)
        self.seq = [0] * (1 << self.RB)
        self.ovf = [0] * (1 << self.RB)
        self.bad = [0] * (1 << self.RB)
        self.clear_counters()
        self.in_win = False
        self.acc = False
        self.snap = {}            # (row, even seq) -> (count, ovf, bad, [(I,Q,P)...]) when NB known

    def clear_counters(self):
        self.nacc = self.nlate = self.nrow = self.noff = self.nign = 0
        self.f_satin = self.f_satacc = self.f_len = self.f_abort = 0
        self.fs_valid, self.fs_row, self.fs_bin = 0, 0, 0

    def enable(self, nb, nr, m, sh):
        self.cfg = (nb, nr, m, sh)
        self.enabled = True

    def disable(self):
        self.enabled = False

    def cfg_ok(self):
        if self.cfg is None:
            return False
        nb, nr, m, sh = self.cfg
        return nb >= 1 and nr >= 1 and nr <= (1 << self.RB) and nb * nr <= (1 << self.AW) and 1 <= m <= 16

    # ---------------------------------------------------------------- ops
    def _hdr(self, row, inc_seq, inc_cnt, ovf, bad):
        self.seq[row] = (self.seq[row] + inc_seq) & M32
        self.cnt[row] = min(self.cnt[row] + inc_cnt, M32)
        self.ovf[row] |= ovf
        self.bad[row] |= bad
        if self.seq[row] % 2 == 0:
            nb = self.cfg[0]
            base = row * nb
            self.snap[(row, self.seq[row])] = (
                self.cnt[row], self.ovf[row], self.bad[row],
                [(self.I[a], self.Q[a], self.P[a]) for a in range(base, base + nb)])

    def _op(self, row, b, psI, psQ):
        nb, nr, m, sh = self.cfg
        vI, s1 = sat(round_shift(psI, sh), -(1 << 17), (1 << 17) - 1)
        vQ, s2 = sat(round_shift(psQ, sh), -(1 << 17), (1 << 17) - 1)
        if s1 or s2:
            self.f_satin = 1
        a = row * nb + b
        m = 1 << (self.AI - 1)
        self.I[a], s3 = sat(self.I[a] + vI, -m, m - 1)
        self.Q[a], s4 = sat(self.Q[a] + vQ, -m, m - 1)
        self.P[a], s5 = sat(self.P[a] + vI * vI + vQ * vQ, 0, (1 << self.AP) - 1)
        so = s3 or s4 or s5
        if so:
            self.f_satacc = 1
            if not self.fs_valid:
                self.fs_valid, self.fs_row, self.fs_bin = 1, row, b
        self._hdr(row, int(b == 0) + int(b == nb - 1), int(b == nb - 1), int(so), 0)

    # ---------------------------------------------------------------- one clock
    def step(self, tv, tf, tl, tag, ti, tq, ev, clearing=False):
        if not tv:
            return
        if tf:
            if self.in_win:
                self.f_abort = 1
                if self.acc and self.b > 0 and self.b < self.cfg[0]:
                    self._hdr(self.row, 1, 0, 0, 1)
            aborted = self.in_win
            self.in_win = True
            self.acc = False
            if aborted:
                self.noff += 1            # the window after a broken one is not used
            elif tag & 0x8000:
                self.nign += 1
            elif not self.enabled or clearing or not self.cfg_ok():
                self.noff += 1
            elif ev != 0:
                self.nlate += 1
            elif (tag & 0x7FFF) >= self.cfg[1]:
                self.nrow += 1
            else:
                self.nacc += 1
                self.acc = True
                self.row = tag & 0x7FFF
                self.b = self.s = self.psI = self.psQ = 0
        elif not self.in_win:
            self.f_abort = 1          # a sample outside any window (readout reset mid-window)
            return
        if self.acc:
            nb, nr, m, sh = self.cfg
            self.psI += ti
            self.psQ += tq
            self.s += 1
            if self.s == m:
                if self.b < nb:
                    self._op(self.row, self.b, self.psI, self.psQ)
                    self.b += 1
                else:
                    self.f_len = 1
                self.s = self.psI = self.psQ = 0
        if tl:
            if self.acc:
                nb = self.cfg[0]
                if self.s != 0 or self.b < nb:
                    self.f_len = 1
                if 0 < self.b < nb:
                    self._hdr(self.row, 1, 0, 0, 1)
            self.in_win = False
            self.acc = False

    # ---------------------------------------------------------------- read-back words
    def entry_words(self, a):
        return words_entry(self.I[a], self.Q[a], self.P[a])

    def header_words(self, r):
        return [self.cnt[r], self.seq[r], self.ovf[r] | (self.bad[r] << 1), 0, 0, 0]

    def status_words(self):
        fl = self.f_satin | (self.f_satacc << 1) | (self.f_len << 2) | (self.f_abort << 3) | (self.fs_valid << 4)
        return [self.nacc, self.nlate, self.nrow, self.noff, self.nign, fl]

    def fs_words(self):
        return [self.fs_row, self.fs_bin, 0, 0, 0, 0]


def words_entry(I, Q, P):
    """I and Q sign-extended to 64 bits, P zero-extended: six 32-bit words."""
    return [I & M32, (I >> 32) & M32, Q & M32, (Q >> 32) & M32, P & M32, (P >> 32) & M32]
