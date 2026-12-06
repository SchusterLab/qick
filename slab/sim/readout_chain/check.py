"""Check a readout_chain run: accumulated (avg) against the decimated (buf) samples of the same window.

usage: check.py WORK_DIR LEN NSHOT
Pass if, for every frequency and shot, accumulated / LEN equals the mean of the decimated samples to
within 1 LSB in I and in Q separately (the tolerance also covers a one-sample difference in window length), the
decimated samples are flat (no sample more than 2 LSB from their mean), the level is not zero, and the
crossing delivered exactly one configuration beat per word written.
"""
import collections
import sys

import numpy as np

d, LEN, NSHOT = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])


def s32(x): return x - (1 << 32) if x >= (1 << 31) else x
def s16(x): return x - (1 << 16) if x >= (1 << 15) else x


avg = collections.defaultdict(list)
buf = collections.defaultdict(list)
for line in open(d + '/out.txt'):
    t = line.split()
    if len(t) != 4:
        continue
    f, v = float(t[1]), int(t[3], 16)
    if t[0] == 'AVG':
        avg[f].append(complex(s32(v & 0xffffffff), s32(v >> 32)))
    else:
        buf[f].append(complex(s16(v & 0xffff), s16(v >> 16)))
beats = sum(1 for l in open(d + '/sim.log') if l.startswith('CFGBEAT'))
ok = len(avg) > 0 and beats == len(avg) * NSHOT
print("%d frequencies, %d config beats (expected %d)" % (len(avg), beats, len(avg) * NSHOT))
print("%12s %4s %18s %18s %8s %8s" % ("f MHz", "shot", "acc/LEN", "mean(buf)", "dI", "dQ"))
for f in sorted(avg):
    b = np.array(buf[f])
    if len(avg[f]) != NSHOT or len(b) != NSHOT * LEN:
        print("%12.4f: %d accumulated words, %d decimated samples" % (f, len(avg[f]), len(b)))
        ok = False
        continue
    for s, a in enumerate(avg[f]):
        w = b[s * LEN:(s + 1) * LEN]
        m = w.mean()
        r = a / LEN
        dI, dQ = r.real - m.real, r.imag - m.imag
        flat = np.max(np.abs(w - m)) <= 2
        good = abs(dI) <= 1 and abs(dQ) <= 1 and flat and abs(m) > 10
        ok &= good
        print("%12.4f %4d %18s %18s %8.3f %8.3f %s" % (f, s, "%.2f%+.2fj" % (r.real, r.imag), "%.2f%+.2fj" % (m.real, m.imag),
                                                      dI, dQ, "" if good else "FAIL"))
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
