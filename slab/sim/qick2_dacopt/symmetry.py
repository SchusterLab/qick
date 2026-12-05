#!/usr/bin/env python3
"""Sign symmetry of the QICK II DAC datapath, from the bit models (no board, no simulator).

    python symmetry.py            (prints the tables quoted in slab/notes/qick2-dac-floor.md)

For every stage that rounds, saturates or drops bits between a tone's parameters and the
RF-DAC: the DC offset it adds (mean of output - exact value, in the stage's output LSB, over
zero-mean inputs), how often it breaks odd symmetry f(-v) = -f(v), and the output for a zero
input. Then a CW tone at small gain through the generator and the DAC word: the fundamental
against the exact value, which is what a "floor at small gain" would be if it were digital.
Models: generator slab/sim/qick2_generator/numerics.py (cand_rtl_*; bit-exact against the RTL by
check_rtl.py), multi-tone blocks slab/sim/qick2_mtone, qick2_mtbl (bit-exact by their benches),
q2_sum and the output options qick.qick2.dacopt (bit-exact by check.py here).
The RF-DAC's use of the 16-bit word is not documented beyond "14 bits" (PG269): the table shows
both readings, the two low bits dropped (floor) and rounded.
"""
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "qick2_generator"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))
import numerics as NU  # noqa: E402
from qick.qick2 import dacopt as DO  # noqa: E402

rng = np.random.default_rng(5)
TWO32 = 1 << 32


def rhu(v, k):
    """round half up by k bits, as every rounding stage of the datapath: (v + 2^(k-1)) >> k"""
    return (v + (1 << (k - 1))) >> k


def stage(name, f, k, lo, hi, n=2_000_000):
    """f: integer function of v, exact value v / 2^k; v uniform in [lo, hi] and small values."""
    v = rng.integers(lo, hi + 1, n, dtype=np.int64)
    v = np.concatenate([v, np.arange(-(4 << k), (4 << k) + 1, dtype=np.int64)])
    y = f(v)
    ex = v / float(1 << k)
    dc = float(np.mean(y - ex))
    asym = np.mean(f(-v) != -y)
    mx = int(np.max(np.abs(f(-v) + y)))
    z = int(f(np.zeros(1, dtype=np.int64))[0])
    return name, dc, asym, mx, z


def stages():
    out = []
    out.append(stage("generator product x = rhu(c I - s Q, 17)", lambda v: rhu(v, 17), 17, -(1 << 34), (1 << 34) - 1))
    out.append(stage("generator gain y = rhu(x g, 15)", lambda v: rhu(v, 15), 15, -(1 << 32), (1 << 32) - 1))
    out.append(stage("generator gain, small products |x g| < 2^17", lambda v: rhu(v, 15), 15, -(1 << 17), 1 << 17))
    out.append(stage("full-rate block tone gain rhu(tg wg, 15)", lambda v: rhu(v, 15), 15, -(1 << 30), 1 << 30))
    out.append(stage("band-limited block S = rhu(sum g c, 15)", lambda v: rhu(v, 15), 15, -(1 << 33), 1 << 33))
    out.append(stage("band-limited block x = rhu(e S, 15)", lambda v: rhu(v, 15), 15, -(1 << 30), 1 << 30))
    out.append(stage("half-band stage rhu(acc, 17)", lambda v: rhu(v, 17), 17, -(1 << 33), 1 << 33))
    out.append(stage("channel sum, saturated (q2_sum), sums within +-33000", lambda v: np.clip(v, -32768, 32767), 0, -33000, 33000))
    out.append(stage("DAC word, two low bits dropped (floor)", lambda v: (v >> 2) << 2, 0, -32768, 32767))
    out.append(stage("DAC word, round14 option (ties to even)",
                     lambda v: np.array([DO.round14(int(x) + 2)[0] for x in v]), 0, -32768, 32767, n=200_000))
    return out


def carrier_symmetry():
    th = rng.integers(0, TWO32, 1_000_000, dtype=np.int64)
    c, s = NU.cand_rtl_carrier(th)
    c2, s2 = NU.cand_rtl_carrier((th + (1 << 31)) % TWO32)
    c3, s3 = NU.cand_rtl_carrier((-th) % TWO32)
    return dict(half_turn=float(np.mean((c2 != -c) | (s2 != -s))), mirror=float(np.mean((c3 != c) | (s3 != -s))),
                cmax=int(np.max(np.abs(c))), cmin=int(np.min(c)))


def cw(g, word, ph0, n=4096, I=32767, dac="none"):
    """generator CW, full envelope: fundamental (complex, projected on the exact tone) and DC"""
    t = np.arange(n, dtype=np.int64)
    th = (word * t + ph0) % TWO32
    y = NU.cand_rtl_output(th, np.full(n, I), np.zeros(n, dtype=np.int64), g).astype(np.int64)
    if dac == "floor":
        y = (y >> 2) << 2
    elif dac == "round14":
        y = np.array([DO.round14(int(v) + 2)[0] for v in y])
    c, _ = NU.cand_rtl_carrier(th)
    yx = c * I / float(1 << 17) * g / 32768.0               # exact (with the RTL's own carrier)
    e = np.exp(-2j * np.pi * th / TWO32)
    a = 2 * np.mean(y * e)
    ax = 2 * np.mean(yx * e)
    return a, ax, float(np.mean(y)), float(np.mean(yx))


def small_gain_table():
    rows = []
    fs4, fs8 = 1 << 30, 1 << 29
    inc = (TWO32 * 1237) // 4096          # 1237 cycles in 4096 samples: every phase different
    for dac in ("none", "floor", "round14"):
        for fname, w in (("fs/4", fs4), ("fs/8", fs8), ("incommensurate", inc)):
            for g in (1, 2, 3, 4, 6, 8, 16, 40, 64):
                vals = []
                for ph in (0, 1 << 29, 1 << 30, 3 << 29, 12345678):
                    a, ax, dcy, dcx = cw(g, w, ph, dac=dac)
                    vals.append(((a - ax) / (ax / abs(ax)), dcy - dcx, abs(ax)))
                err = np.mean([v[0] for v in vals])
                rows.append((dac, fname, g, vals[0][2], err.real, err.imag, np.mean([v[1] for v in vals])))
    return rows


def main():
    print("Rounding, saturation and the DAC word: DC offset (output LSB, zero-mean input), fraction of")
    print("inputs with f(-v) != -f(v), largest |f(-v) + f(v)|, output for 0")
    print(f"  {'stage':52s} {'DC':>9s} {'asym':>10s} {'max':>4s} {'f(0)':>5s}")
    for name, dc, asym, mx, z in stages():
        print(f"  {name:52s} {dc:+9.5f} {asym:10.2e} {mx:4d} {z:5d}")
    cs = carrier_symmetry()
    print(f"\nGenerator carrier table: c, s at theta + pi equal -c, -s in all but {cs['half_turn']:.2e} of 1e6 phases;"
          f" at -theta (c, -s) in all but {cs['mirror']:.2e}; range {cs['cmin']}..{cs['cmax']}")
    for g in (0,):
        th = rng.integers(0, TWO32, 100000, dtype=np.int64)
        y0 = NU.cand_rtl_output(th, rng.integers(-32768, 32768, 100000), rng.integers(-32768, 32768, 100000), 0)
        y1 = NU.cand_rtl_output(th, np.zeros(100000, dtype=np.int64), np.zeros(100000, dtype=np.int64), 1000)
        print(f"Gain 0 (random envelope, phase): output all zero: {not np.any(y0)}; envelope 0 at gain 1000: all zero: {not np.any(y1)}")
    print("\nCW through the generator at small gain (full envelope), fundamental minus exact, in 16-bit codes")
    print("(in phase with the tone: + = larger), mean over 5 phases; DC in codes; DAC word: as generated,")
    print("two low bits dropped (floor, what a 14-bit converter taking the top bits would see), round14")
    print(f"  {'DAC word':8s} {'frequency':15s} {'gain':>4s} {'|exact|':>8s} {'d(in phase)':>11s} {'d(quad)':>8s} {'DC':>7s}")
    for dac, fname, g, ax, er, ei, dc in small_gain_table():
        print(f"  {dac:8s} {fname:15s} {g:4d} {ax:8.3f} {er:+11.3f} {ei:+8.3f} {dc:+7.3f}")
    print("\nFor scale: the floor reported on the stock firmware, 0.0023 of full scale, is "
          f"{0.0023 * 32768:.0f} codes of this word.")


if __name__ == "__main__":
    main()
