#!/usr/bin/env python3
"""q2seqlog: a q2seq description with conditional pulses, run by a conductor program that writes down which bit each decision used
(sw/s3_seqlog.c). Says for every decision whether it is the bit the readout recorded for the window asked about, and if not, which
window's it could be.

    q2seqlog.py --image DIR --out DIR --cfg FILE|JSON [--shots N] [--times N] [--dry-run]

--shots: at most this many shots per run (the log takes 4 bytes per decision of the conductor's RAM). --times: runs of every chunk.
Results in log_<k>_<chunk>_<run>.npz: I, Q, bit, tag, A per window; window, need, word per decision."""
import os
import sys

import numpy as np

import q2_harness as Q
import q2_shots as S1
import q2seq as QS

TOP = 2048                                                                      # parameter block and stack


class Logged(QS.Machine):
    def __init__(self, board, args, res):
        self.board, self.args, self.res = board, args, res
        self.words = S1.program(board, args, res, 's3_seqlog')
        self.set, self.runner, self.ro = {}, None, None

    def look(self, plan, k):
        b, q2 = self.board, self.board.q2
        size = b.desc['conductor']['memory_kb'] * 1024
        for i, ch in enumerate(plan.chunks):
            at = 4096 + 4 * len(ch.events)
            nd = len(ch.expected(1)[3])
            room = (size - TOP - at) // 4 - 2
            passes = min(self.args.shots // len(ch.rows) or 1, QS_RESULTS() // ch.nwin, room // max(nd, 1), plan.reps)
            if not nd or passes < 1:
                raise Q.Abort('chunk %d: %d decisions, room for %d words' % (i, nd, room))
            for r in range(self.args.times):
                self.one(plan, ch, passes, at, nd * passes, 'log_%d_%d_%d' % (k, i, r))

    def one(self, plan, ch, passes, at, nd, name):
        tags, t, count, cond, secs = ch.expected(passes)
        if self.board.fake:
            print('%s: %d decisions; the program itself runs only on a board' % (name, nd))
            return
        q2 = self.board.q2
        self.load(ch, passes)
        S1.clear_all(q2, self.ro)
        for tone, tb, stream, opens in self.runner.tables:
            q2.load_tables(tone, tb, stream=stream, opens=opens)
        q2.cond_load(self.words, verify=True)
        q2.cond_write(4096, ch.events)                                           # after the program: a load ends where the program ends
        q2.cond_params(ch.params(passes) + [at, nd])
        q2.cond_run()
        import time
        rr, t0 = [], time.time()
        while True:
            c = q2.cond_status()
            rr += q2.ro_results(self.ro)
            if c['done']:
                break
            if time.time() - t0 > 2 * secs + 5:
                q2.cond_stop()
                raise Q.Abort('%s: the program did not end' % name)
            time.sleep(0.002)
        time.sleep(0.02 + max(r['period'] for r in ch.rows) / (plan.c.g * 1e6))
        rr += q2.ro_results(self.ro)
        played = {tone: q2.player(tone).snapshot() for tone, _, _, _ in self.runner.tables}
        log = np.array(q2.cond_read(at, nd + 2), dtype=np.uint32)
        faults = S1.ro_faults(q2, self.ro) + [x for x, v in q2.flags().items() if v]
        rec = {x: np.array([r[x] for r in rr]) for x in ('I', 'Q', 'bit', 'tag', 'A')}
        win, need = np.array([x[0] for x in cond]), np.array([x[3] for x in cond])
        np.savez(os.path.join(self.args.out, name + '.npz'), window=win, need=need, word=log, op=np.array(tags) >> 15, t=t,
                 pulses=np.array([x[2] for x in cond]), thr=np.array([w['thr'] for r in ch.rows for w in r['wins']]), **rec)
        for line in report(rec['bit'], win, need, log, np.array(tags) >> 15):
            print('  ' + line)
        want = dict(count)
        on = log[:nd] >> 16 & 1
        for (w, tone, n, _), o in zip(cond, on):
            want[tone] += n * int(o)
        for tone, s in played.items():
            bad = [x for x in S1.PLAYER_BAD if s.get(x)]
            print('  tone %s: %d pulses played, %d by the log%s' % (S1.name_of(self.board.desc, tone), s['pulses'], want[tone], ', FLAGS %s' % bad if bad else ''))
        self.res.check('%s: every window in its place, no flag' % name, not faults and [int(x) for x in rec['tag']] == list(tags), faults or len(rr), len(tags))


def report(bit, win, need, log, op3):
    """What the log says, in lines. bit: recorded, per window; win, need: per decision; op3: windows whose bit goes to the conductor."""
    nd = len(win)
    w, out = log[:nd], []
    used = (w & 1).astype(int)
    right = used == bit[win]
    out.append('%d decisions: %d with the recorded bit of their window, %d not; recorded 1: %d, used 1: %d; results collected %s of %s' % (
        nd, right.sum(), (~right).sum(), bit[win].sum(), used.sum(), log[nd] & 0xffffff, log[nd + 1] & 0xffffff))
    if ((w >> 16 & 1) != (used == need)).any():
        out.append('the log contradicts itself: started and needed bit differ')
    words, n = np.unique(w & 0xffff, return_counts=True)
    out.append('result words: ' + ', '.join('0x%04x %d' % x for x in zip(words[:12].tolist(), n[:12].tolist())))
    out.append('result there before the decision came up: %d; more results collected than used: %s' % (
        (w >> 17 & 1).sum(), dict(zip(*[x.tolist() for x in np.unique(w >> 18 & 255, return_counts=True)]))))
    if (~right).any():
        idx = np.nonzero(op3)[0]                                                 # windows in the order the conductor gets them
        pos = np.searchsorted(idx, win)
        for lag in range(-4, 5):
            p = pos + lag
            ok = (p >= 0) & (p < len(idx))
            out.append('  as the window %+d: %d of %d agree' % (lag, (used[ok] == bit[idx[p[ok]]]).sum(), ok.sum()))
        i = np.nonzero(~right)[0]
        out.append('  first wrong decisions: %s, last %d; used 1 recorded 0: %d, used 0 recorded 1: %d' % (
            i[:10].tolist(), i[-1], (used[i] == 1).sum(), (used[i] == 0).sum()))
    return out


def QS_RESULTS():
    from qick.qick2 import seq
    return seq.RESULTS


def add_args(p):
    QS.add_args(p)
    p.add_argument('--shots', type=int, default=1500)
    p.add_argument('--times', type=int, default=3)


def body(board, args, res):
    from qick.qick2 import seq
    m = Logged(board, args, res)
    for k, cfg in enumerate(QS.read_cfg(args.cfg if args.cfg_z is None else 'z:' + args.cfg_z)):
        plan = seq.Plan(board.desc, cfg, board.q2.player_cfg)
        m.settings(plan)
        for t, e in plan.envelopes.items():
            board.q2.load_envelope(t, np.round(e.real).astype(int), np.round(e.imag).astype(int))
        if plan.c.weights and not board.fake:
            board.q2.ro_weights(plan.c.adc['index'], plan.c.weights['re'], plan.c.weights['im'])
        m.look(plan, k)


if __name__ == '__main__':
    sys.exit(Q.main('q2seqlog', __doc__, add_args, body))
