import glob, re, os, numpy as np
T = 2325180e-6  # ns
R = {}
for f in glob.glob('runs/ts*_l*_j*/sim.log'):
    ts, l, j = map(int, re.search(r'ts(\d+)_l(\d+)_j(\d+)', f).groups())
    P, W, Z = {}, {}, {}
    for line in open(f):
        m = re.match(r'([PWZ]) (\d+) (\d+)', line)
        if m: {'P': P, 'W': W, 'Z': Z}[m.group(1)][int(m.group(2))] = int(m.group(3))
    if len(P) < 28 or len(W) < 28: print('incomplete', f); continue
    L = np.array([(P[k] - W[k]) * 1e-6 - k * T for k in range(28)])
    R[(ts, l, j)] = (Z[0] % 28, L)
off = np.mean([L.mean() for (z, L) in R.values()])
for l in range(4):
    print('=== load (tile phases) %d' % l)
    for ts in (28, 0):
        rows = sorted((R[(ts, l, j)][0], j, R[(ts, l, j)][1]) for j in range(28) if (ts, l, j) in R)
        means = np.array([L.mean() - off for z, j, L in rows]); zs = [z for z, j, L in rows]
        print(' TIME_SYNC %2d: mean over pulse tick phases, per position (j: release or start step) -> z = trigger t_clk residue' % ts)
        print('   z of each j:', ' '.join('%d' % R[(ts, l, j)][0] for j in range(28) if (ts, l, j) in R))
        print('   distinct means [ns]: ', sorted(set(np.round(means, 3))), ' p-p %.3f' % (means.max() - means.min()), ' average %.3f' % means.mean())
        pp = [L.max() - L.min() for z, j, L in rows]
        print('   per-run tick-phase p-p [ns]: min %.2f max %.2f' % (min(pp), max(pp)))
    # same function of z in both modes?
    d = []
    for j in range(28):
        for i in range(28):
            a, b = R.get((28, l, j)), R.get((0, l, i))
            if a and b and a[0] == b[0]: d.append(np.abs(a[1] - b[1]).max())
    print(' max |L_TS28 - L_TS0| at equal z: %.4f ns over %d pairs' % (max(d) if d else float('nan'), len(d)))
np.save('R.npy', {k: (v[0], v[1] - off) for k, v in R.items()}, allow_pickle=True)
