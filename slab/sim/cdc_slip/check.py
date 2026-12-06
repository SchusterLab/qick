"""Verdicts for the B29 bench (run_fix.sh): python3 check.py WORKDIR/out.txt [--ro]

For each crossing ("old" = axis_cdcsync_v1, "new" = axis_cdcsync_det) and each of the 28 clock phases:
  block 1  40 writes at the same slot of the 28-tick common period: one latency, or two (the slip)
  block 2  56 writes over all slots: one latency per slot
  block 3  writes on adjacent ticks to two ports: both arrive, in order, and the first word leaves within
           the latency range of single words (a pair must not delay its first word)
  block 4  four writes while the outputs are not ready: all arrive, in order
  late     new only: a word left after its release clock (D too small for the FIFO latency)
A crossing passes if no phase shows two latencies at one slot, nothing is lost or reordered and
(new) nothing is late. Exit status 0 if "new" passes. Latencies are printed in read clocks.
"""
import sys
from collections import defaultdict

ro = "--ro" in sys.argv
TR = 3255252.0 if ro else 1669360.0      # fs
rows = defaultdict(dict); late = {}
for line in open(sys.argv[1]):
    p = line.split()
    if p[0] == "L":
        late[int(p[1])] = p[3] == "1"
        continue
    _, m, ch, ph, dat, k, tw, tr = p
    rows[(m, int(ph))][(int(ch), int(dat))] = (int(k), float(tw), float(tr))
phases = sorted(set(ph for _, ph in rows))
ok = {}
for m in ("old", "new"):
    alt = bad_slot = lost = n_late = pair_bad = 0; lo, hi = 1e9, -1e9
    for ph in phases:
        r = rows[(m, ph)]
        lat = lambda key: (r[key][2] - r[key][1]) / TR
        b1 = set(round(lat((0, i)), 3) for i in range(40) if (0, i) in r)
        alt += len(b1) > 1
        per = defaultdict(set)
        for i in range(40, 96):
            if (0, i) in r:
                per[r[(0, i)][0] % 28].add(round(lat((0, i)), 3))
        bad_slot += any(len(v) > 1 for v in per.values())
        for v in list(b1) + [x for s in per.values() for x in s]:
            lo, hi = min(lo, v), max(hi, v)
        miss = [i for i in range(120) if (0, i) not in r] + [i for i in range(96, 116) if (1, i) not in r]
        pair_order = all(r[(1, i)][2] > r[(0, i)][2] for i in range(96, 116) if (0, i) in r and (1, i) in r)
        t4 = [r[(0, i)][2] for i in range(116, 120) if (0, i) in r]
        lost += bool(miss) or not pair_order or t4 != sorted(t4)
        singles = [lat((0, i)) for i in range(40, 96) if (0, i) in r]
        firsts = [lat((0, i)) for i in range(96, 116) if (0, i) in r]
        pair_bad += bool(singles and firsts) and (max(firsts) > max(singles) + 0.01 or min(firsts) < min(singles) - 0.01)
        n_late += m == "new" and late.get(ph, False)
    ok[m] = not (alt or bad_slot or lost or n_late or pair_bad)
    print("%s: %d/%d phases alternate (block 1), %d with two latencies at one slot, %d lose or reorder words, %d delay the first word of a pair%s; "
          "latency %.2f..%.2f read clocks -> %s" % (m, alt, len(phases), bad_slot, lost, pair_bad,
          ", %d late" % n_late if m == "new" else "", lo, hi, "PASS" if ok[m] else "FAIL"))
sys.exit(0 if ok["new"] else 1)
