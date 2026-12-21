"""Conductor cost of tracking random-gate sequences (sw/rb_track.c) in the top_emu RV32 model
(its CPI table: RISC-Q, no predictors), checked against qick.qick2.randseq.

  build:  firmware/qick2/sw/build.sh OUT firmware/qick2/sw/rb_track.c 16
  run:    python rb_track_cost.py OUT.hex [m] [nch]
"""
import math

import numpy as np
import struct
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'qick_lib'))
from qick.qick2 import randseq as R  # noqa: E402
from qick.qick2.top_emu import RV32, Halt, IO_BASE, PARAMS_OFFSET  # noqa: E402

COND_MHZ = 268.8     # conductor on G/2 of 537.6 MHz (g1)


def run(hexfile, m, nch, rsel=4, ram=16 * 1024):
    words = [int(w, 16) for w in open(hexfile).read().split()]
    marks = []

    def io(addr, value, n):
        o = addr - IO_BASE
        if value is None:
            return 0
        if o == 0x18:
            marks.append(value)
        elif o == 0x1C:
            raise Halt("")
        return 0
    cpu = RV32(words, ram, io)
    seeds = [0x1234567 * (ch + 1) & 0xFFFFFFFF for ch in range(nch)]
    for k, v in enumerate([nch, m, rsel, 0] + seeds):
        struct.pack_into('<I', cpu.mem, ram - PARAMS_OFFSET + 4 * k, v & 0xFFFFFFFF)
    try:
        while True:
            cpu.step()
    except Halt:
        pass
    els, nxt = R.clifford_tables()
    ok = True
    for ch, s in enumerate(seeds):
        group = R.gate_group(0, 8000, virtual_z=rsel == 4)
        idx = R.walk(s, m, rsel)
        c, frame = 0, 0
        for k in idx:
            frame = (frame + (k >> 2 if rsel == 4 else 0)) & 3
            c = nxt[c][(frame + k) & 3]
        u, fr = R.sequence_unitary(group, idx, 8000)
        ok &= marks[ch] == (c | ((fr >> 30) << 8))
        ok &= abs(abs(np.trace(els[c].conj().T @ u)) - 2) < 1e-6      # the tracked Clifford is the unitary
    return cpu.cycles, ok


if __name__ == '__main__':
    hexfile = sys.argv[1]
    m = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    nch = int(sys.argv[3]) if len(sys.argv) > 3 else 2
    cyc, ok = run(hexfile, m, nch)
    per = cyc / (m * nch)
    print('m %d nch %d: %d conductor clocks, %.2f per gate (%.1f ns at %.1f MHz); matches the model: %s'
          % (m, nch, cyc, per, per / COND_MHZ * 1e3, COND_MHZ, ok))
    for M, N in ((1e4, 1), (1e5, 1), (1e5, 16)):
        print('  extrapolated: %d gates x %d channels: %.2f ms' % (M, N, per * M * N / COND_MHZ / 1e3))
