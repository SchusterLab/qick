#!/usr/bin/env python3
"""Q2T14 measurement-based feedback on a qubit: single-shot readout, active reset, conditional pi, feedback latency.

The conductor runs s3_shots.hex (firmware/qick2/sw/s3_shots.c; host side qick.qick2.rows.Shots): tones
by name (--drive-tone / --read-tone, defaults 'drive' and 'readout'), every time from the parameter
block, several readout rounds per shot, any number of shots (runs of at most the readout FIFO's
results, repeated). Each shot: a prep pulse (the Gaussian of --sigma-ns at the row's amplitude: 0,
--pi-amp / 2 or --pi-amp), then readout rounds TPRE + j RSPACE after the shot's start; after round j
the conductor waits for the window's bit and, when round j is a feedback round and the bit has the
round's polarity, plays the pi pulse TFB after that round's readout start. The PS reads every
window's I, Q, bit and tag (row, round) from the readout's FIFO.

latency    the emulator of the image (qick.qick2.top_emu, same program and parameter block) finds the
           smallest TFB whose conditional pulse is not late: feedback latency = that TFB - the window's
           end (readout end of integration to conditional pulse start). On a board, --latency-scan
           also measures it: short runs at TFB = window end + 0, 8, 16, ... G cycles with every bit 1
           (threshold out of reach below), the smallest TFB whose drive player shows no late flag.
           The TFB used is the larger of the latency (+ 4 G) and the readout pulse's end + --ringdown-ns.
histogram  rows g (no prep) and e (pi): --shots-hist each. A first run gives the angle of e - g; the
           template's phase then turns it onto +I (checked: within 10 deg, else the other sign), a second
           run is fitted with two Gaussians (q2_fit.gauss2_hist: centres, widths, threshold where they are
           equal, separation / sigma, assignment errors, excited fraction of g). Required: separation >= 2
           sigma. The threshold goes into template 0: from then on the bit is the state.
reset      rows g and e, a final measurement after 0 (no feedback, same timing), 1, 2 and 3 reset rounds
           (measure, pi if the bit is 1). Checks: one reset round brings the e row's final P(e) below half
           of what it is without reset and its residual (corrected for the assignment errors) <= --reset-max;
           more rounds do not make it worse (within 3 standard errors); the conductor pushed one drive start
           per bit 1 of a feedback round (board), the drive player was never late (board: the feedback met
           TFB), and the emulator, fed the measured bits, pushes the same words and puts the conditional
           pulses where the bits say.
condpi     rows g, pi/2, e; one round measures, the pi pulse plays only if the bit is 0 (measured g), a
           final round measures: every row ends in e (corrected P(e) >= --cond-min), the pi/2 row's first
           round is ~0.5 (info), and P(final e | first g) and P(final e | first e) are both high.

Shot period --period-us (relaxation after the prep). Limits and cards as q2t01; rows <= 32, rounds <= 15.
Dry run: a planted single-shot readout (q2_qubit's transmon: thermal 2 %, T1 during the readout, blobs
4.5 sigma apart, the template's phase and threshold applied) and the conditional logic of s3_shots.c.
"""
import sys
import time

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_qubit as QQ


def add_args(p):
    QQ.add_common(p, reps=1)
    for a in p._actions:
        if a.dest in ('reps', 'presum', 'shift'):
            a.help = '(not used)'
    p.add_argument('--parts', nargs='+', default=['latency', 'histogram', 'reset', 'condpi'],
                   choices=['latency', 'histogram', 'reset', 'condpi'],
                   help='latency and histogram always run first when reset or condpi is asked')
    p.add_argument('--shots-hist', type=int, default=2000, help='histogram: shots per state')
    p.add_argument('--shots', type=int, default=1000, help='reset, condpi: shots per row and configuration')
    p.add_argument('--max-rounds', type=int, default=3, help='reset: up to this many reset rounds')
    p.add_argument('--ringdown-ns', type=float, default=500.0,
                   help='conditional pulse at least this long after the readout pulse ends')
    p.add_argument('--tfb-ns', type=float, default=None, help='conditional pulse after the readout start (default: '
                   'the larger of window end + measured latency and readout end + --ringdown-ns)')
    p.add_argument('--latency-scan', action='store_true', help='board: measure the latency from the late flag too')
    p.add_argument('--scan-step-g', type=int, default=8, help='latency scan step, G cycles')
    p.add_argument('--reset-max', type=float, default=0.15, help='reset: corrected residual P(e) at most this')
    p.add_argument('--cond-min', type=float, default=0.8, help='condpi: corrected final P(e) at least this')


def even(x):
    return 2 * ((int(x) + 1) // 2)


class FakeShots:
    """Dry run: what s3_shots.c and a qubit would put in the readout FIFO (planted transmon)."""

    def __init__(self, board, args, st, sh, g):
        self.board, self.args, self.st, self.sh, self.g = board, args, st, sh, g
        self.fq = QQ.fake_qubit(board, args, st)
        self.rng = np.random.default_rng(7)
        zg, ze = QQ.fake_readout_point(self.fq, args.freq_r, args.amp_r, [0.0, 1.0])
        scale = 50.0 * sh.nsamp
        self.zg, self.ze = zg * scale, ze * scale
        self.sigma = abs(self.ze - self.zg) / 4.5

    def run(self):
        """Simulate the parameter block's shots; push the windows; returns the list of outcomes."""
        P, sh = self.sh.p, self.sh
        nshots, nrounds, fbmask, fbpol, tfb, nrows = P[0], P[13], P[14], P[15], P[16], P[17]
        tpre, rspace, woff = P[11], P[12], P[2]
        gains = P[24:24 + nrows]
        T1 = self.fq['T1'] * 1000.0
        wl = sh.nsamp / 4.0 / self.g                      # window, ns
        wo = woff / self.g
        rot = np.exp(-2j * np.pi * sh.phase / 2 ** 32)
        thr = sh.thr if sh.thr < (1 << 47) - 1 else None
        pi = self.fq['pi_amp'] * 32767
        out = []
        decay = lambda tau: self.rng.random() < 1 - np.exp(-tau / T1)   # noqa: E731
        for k in range(nshots):
            p = k % nrows
            th = np.pi * gains[p] / pi
            pth = self.fq['thermal']
            p1 = pth * np.cos(th / 2) ** 2 + (1 - pth) * np.sin(th / 2) ** 2
            s = int(self.rng.random() < p1)
            if s and decay(tpre / self.g):
                s = 0
            for j in range(nrounds):
                c = self.zg
                if s:
                    if decay(wo):
                        s, c = 0, self.zg
                    else:
                        u = self.rng.random()
                        t_dec = -T1 * np.log(max(1e-300, u))    # time to decay after the window opens
                        if t_dec < wl:
                            c = self.zg + (self.ze - self.zg) * (t_dec / wl)
                            s = 0
                        else:
                            c = self.ze
                z = (c + self.sigma * (self.rng.normal() + 1j * self.rng.normal())) * rot
                bit = int(thr is not None and z.real >= thr)
                out.append((z.real, z.imag, bit, 0x8000 | (p << 8) | (j << 4)))
                t_next = rspace / self.g
                if (fbmask >> j) & 1 and bit == ((fbpol >> j) & 1):
                    if s and decay(tfb / self.g - wo - wl):
                        s = 0
                    s = 1 - s if self.rng.random() > 0.005 else s
                    t_next -= tfb / self.g
                if s and j < nrounds - 1 and decay(max(t_next, 0.0)):
                    s = 0
        q = list(out)
        self.board.window.ro_model = lambda k_, tag: q.pop(0)[:3]
        ro = self.st.ro['index']
        for o in out:
            self.board.q2.ro_window(ro, 0, 1000, 0, o[3])
        return out


def run_shots(board, args, res, st, sh, words, name, gains, nshots, nrounds=1, fbmask=0, fbpol=0, check=True,
              fake=None, emulate=True):
    """nshots of a configuration, in runs that fit the FIFO; returns dict I, Q, bit, row, round (arrays,
    shot-major), and checks every run as q2t04 does."""
    q2 = board.q2
    ro = st.ro['index']
    per = max(1, (sh.results_max - 8) // nrounds)
    per -= per % len(gains)                                   # every run starts at row 0
    per = max(per, len(gains))
    I, Qv, B, R, J = [], [], [], [], []
    left = nshots
    nrun = 0
    late = []
    t_begin = time.time()
    while left > 0:
        n = min(per, left)
        try:
            sh.configure(n, gains, st.period(1), st.woff, st.tpre, st.rspace, nrounds, fbmask, fbpol, st.tfb,
                         st.rgain, prep=st.b_prep, fb=st.b_pi)
        except ValueError as e:
            raise Q.Abort('%s: %s' % (name, e))
        q2.clear_flags()
        cs = sh.run(words)
        if board.fake:
            fake.run()
            cs['mark'], cs['nmark'] = 100000, 2      # a first MARK after the emulator's lead
        rr = q2.ro_results(ro)
        ros = q2.ro_status(ro)
        fl = q2.flags()
        bits = [r['bit'] for r in rr]
        plan = sh.plan(bits, 0)
        tags = [r['tag'] for r in rr]
        if not board.fake:                       # the late flag also when not checking (the latency scan reads it)
            snap = q2.player(st.t_drv['index']).snapshot()
            late.append(bool(snap.get('late')))
        if check:
            ok_n = len(rr) == n * nrounds
            res.check('%s run %d: a result per round (%d shots x %d rounds)' % (name, nrun, n, nrounds), ok_n, len(rr),
                      n * nrounds)
            res.check('%s run %d: results in order (row, round tags)' % (name, nrun),
                      ok_n and tags == [pl['tag'] for pl in plan], 'tags' if ok_n else len(rr), 'as planned')
            res.check('%s run %d: no late, overlapping or dropped window, nothing lost' % (name, nrun),
                      not (ros['late'] or ros['overlap'] or ros['dropped'] or ros['lost']), ros, 'none')
            res.check('%s run %d: conductor DONE' % (name, nrun), cs['done'] or board.fake, cs['done'], True)
            res.check('%s run %d: system flags clear' % (name, nrun), not any(fl.values()), fl, 'all False')
            n_fb = sum(1 for pl in plan if pl['t_feedback'] is not None)
            n_prep = sum(1 for pl in plan if pl['t_prep'] is not None)
            want = 1 + n * 1 + n_prep + 2 * n * nrounds + n_fb
            if not board.fake:
                res.check('%s run %d: conductor pushes (one drive start per bit that asks for one)' % (name, nrun),
                          cs['npush'] == want, cs['npush'], want)
                bad = [k for k in ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late') if snap.get(k)]
                res.check('%s run %d: drive player never late (feedback met TFB), no overlap or lost command'
                          % (name, nrun), not bad, bad, 'none')
            if emulate and nrun == 0 and args.emulate != 'off':
                m = min(n, 3 * len(gains))
                short = even(st.tpre + nrounds * st.rspace + 800)
                sv = list(sh.p)
                sh.p[1] = short
                plan_m = sh.plan(bits, cs['mark'] if cs['nmark'] else 100000)[:m * nrounds]
                sh.p = sv
                t_emu = time.time()
                pr = sh.emulate(words, cs['mark'] if cs['nmark'] else 100000, bits, nshots=m, period=short, max_instr=20_000)
                print('  time: %s emulator: %.1f s, %s instructions' % (name, time.time() - t_emu, getattr(pr, 'ninstr', '?')))
                off = board.desc['timing']['player_time_offset']
                want_t = sorted([pl['t_prep'] + off for pl in plan_m if pl['t_prep'] is not None]
                                + [pl['t_feedback'] + off for pl in plan_m if pl['t_feedback'] is not None])
                got_t = sorted(e.t + pr.tones[st.t_drv['name']].t0 for e in pr.tones[st.t_drv['name']].pulses) \
                    if st.t_drv['name'] in pr.tones else []
                n_fb_m = sum(1 for pl in plan_m if pl['t_feedback'] is not None)
                n_prep_m = sum(1 for pl in plan_m if pl['t_prep'] is not None)
                res.check('%s: emulator (first %d shots, measured bits) pushes as planned' % (name, m),
                          len(pr.pushes) == 1 + m + n_prep_m + 2 * m * nrounds + n_fb_m, len(pr.pushes),
                          1 + m + n_prep_m + 2 * m * nrounds + n_fb_m)
                res.check('%s: emulator puts the prep and conditional pulses where the bits say' % name,
                          got_t == want_t, len(got_t), len(want_t))
                if not board.fake and (got_t != want_t or len(pr.pushes) != 1 + m + n_prep_m + 2 * m * nrounds + n_fb_m):
                    try:
                        k = name.replace(' ', '_')               # the emulator's inputs, to replay the mismatch off the board
                        res.arrays['emu_%s_params' % k] = np.array(sh.p, np.int64)
                        res.arrays['emu_%s_bits' % k] = np.array(bits, np.int64)
                        res.arrays['emu_%s_scalars' % k] = np.array([int(cs['mark']), int(cs['nmark']), m, short, int(sh.thr),
                                                                      int(sh.phase), int(sh.pinc), int(sh.nsamp)], object).astype(str)
                        res.arrays['emu_%s_pushes' % k] = np.array(['%d %d %x' % (t, tg, w) for t, tg, w in pr.pushes])
                        res.arrays['emu_%s_words' % k] = np.array([int(x) & 0xFFFFFFFF for x in words], np.uint32)
                        res.arrays['emu_%s_ninstr' % k] = np.array([getattr(pr, 'ninstr', -1)], np.int64)
                        print('  emulator mismatch kept for replay: mark %s nmark %s thr %s, pushes %s' %
                              (cs['mark'], cs['nmark'], sh.thr, pr.pushes[:8]))
                    except Exception as e:   # noqa: BLE001  (a replay dump never fails the test)
                        print('  emulator mismatch: replay inputs not kept: %r' % e)
                res.check('%s: emulator: no player flag' % name, not any(any(v.values()) for v in pr.flags.values()),
                          pr.flags, 'none')
        for r_, pl in zip(rr, plan):
            I.append(r_['I'])
            Qv.append(r_['Q'])
            B.append(r_['bit'])
            R.append((r_['tag'] >> 8) & 0x3F)
            J.append((r_['tag'] >> 4) & 0xF)
        left -= n
        nrun += 1
    secs = time.time() - t_begin
    res.measure('%s: runs, seconds' % name, [nrun, round(secs, 2)])
    print('  time: %s: %d runs, %.1f s' % (name, nrun, secs))
    return dict(I=np.array(I, float), Q=np.array(Qv, float), bit=np.array(B, int), row=np.array(R, int),
                round=np.array(J, int), late=late)


def emu_latency(board, st, sh, words, res):
    """Smallest TFB (G, after the readout start) whose conditional pulse the emulator does not flag late."""
    wend = st.woff + sh.nsamp // 4
    saved = (st.tfb, st.rspace)
    lo, hi = wend, wend + 1200

    def late(tfb):
        st.tfb, st.rspace = tfb, even(tfb + st.pi_g + 16)
        sh.configure(2, [0], even(st.tpre + st.rspace + 1200), st.woff, st.tpre, st.rspace, 1, 1, 1, tfb, st.rgain,
                     prep=st.b_prep, fb=st.b_pi)
        pr = sh.emulate(words, 100000, [1, 1, 1, 1])
        return pr.flags.get(st.t_drv['name'], {}).get('late', False)
    if late(hi):
        st.tfb, st.rspace = saved
        raise Q.Abort('the emulator flags the conditional pulse late even %d G after the window' % (hi - wend))
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if late(mid):
            lo = mid
        else:
            hi = mid
    st.tfb, st.rspace = saved
    return hi, hi - wend


def p_e(d, row, rnd):
    m = (d['row'] == row) & (d['round'] == rnd)
    b = d['bit'][m]
    n = max(len(b), 1)
    p = float(np.mean(b)) if len(b) else np.nan
    return p, float(np.sqrt(max(p * (1 - p), 1.0 / n) / n))


def body(board, args, res):
    from qick.qick2.rows import Shots, len_g
    from qick.qick2.player_emu import Slot
    st = QQ.Setup(board, args, res, need_avg=False)
    words = QQ.program(board, args, res, 's3_shots')
    q2 = board.q2
    sh = Shots(q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    e, _ = st.ref_pulse()
    a = sh.envelope('gauss', e)
    st.pi_g = len_g(len(e))
    st.b_prep = sh.block('prep', [dict(t=0, freq=st.fw_q, gain=Slot(0), env=a, dur=len(e))])
    st.b_pi = sh.block('pi', [dict(t=0, freq=st.fw_q, gain=board.gain_word(st.pi_amp), env=a, dur=len(e))])
    sh.load(st.f_r_gen, st.nr)
    nsamp = int(round(args.window_ns * st.fs_adc / 1000.0))
    nsamp -= nsamp % 8
    sh.template(st.pinc, nsamp)
    st.tpre = even(st.pi_g + st.gap)
    read_g = len_g(st.nr)
    wend = st.woff + nsamp // 4
    st.tfb = even(max(wend + 200, read_g + args.ringdown_ns * st.g))
    st.rspace = even(st.tfb + st.pi_g + st.gap)
    res.measure('readout window (G cycles after the readout start): start, end', [st.woff, wend])
    # ---- latency
    tfb_min, lat = emu_latency(board, st, sh, words, res)
    res.measure('feedback latency, emulator: window end to the earliest conditional pulse', [lat, round(lat / st.g, 1)],
                'G, ns')
    res.measure('feedback: earliest TFB after the readout start (emulator)', tfb_min, 'G')
    if args.latency_scan and not board.fake:
        found = None
        thr_save = sh.thr
        sh.template(st.pinc, nsamp, 0, -(1 << 47))          # every bit 1
        def late_at(tfb):
            sh.q2.load_tables(st.t_drv['index'], sh.dtb)     # clears the player's sticky flags
            st.tfb, st.rspace = tfb, even(tfb + st.pi_g + 16)
            d = run_shots(board, args, res, st, sh, words, 'latency scan tfb %d' % tfb, [0], 20, 1, 1, 1, check=False,
                          emulate=False)
            print('  latency scan: TFB %d G (%d G after the window end): %s' % (tfb, tfb - wend,
                  'late' if any(d['late']) else ('not late' if d['late'] else 'no flag read')))
            return any(d['late']) or not d['late']
        step = max(2, even(args.scan_step_g))
        lo, hi = wend, wend + even(1200)                    # bisection on a monotonic flag: late below, on time above
        if late_at(lo):
            if not late_at(hi):
                while hi - lo > step:
                    mid = even((lo + hi) // 2)
                    if mid in (lo, hi):
                        break
                    if late_at(mid):
                        lo = mid
                    else:
                        hi = mid
                found = hi
        else:
            found = lo
        sh.template(st.pinc, nsamp, 0, thr_save)
        sh.q2.load_tables(st.t_drv['index'], sh.dtb)
        if found is not None:
            res.measure('feedback latency, board (smallest TFB without a late flag, step %d G)' % args.scan_step_g,
                        [found - wend, round((found - wend) / st.g, 1)], 'G, ns')
            res.within('feedback latency: board against the emulator', found - wend, lat, args.scan_step_g + 4, 'G',
                       required=False)
        else:
            res.check('feedback latency scan: a TFB without a late flag', False, None, 'found')
    if args.tfb_ns is not None:
        st.tfb = int(round(args.tfb_ns * st.g))
    else:
        st.tfb = even(max(tfb_min + 4, read_g + args.ringdown_ns * st.g))
    st.rspace = even(st.tfb + st.pi_g + st.gap)
    res.check('TFB at or after the earliest the conductor makes (emulator)', st.tfb >= tfb_min, st.tfb, '>= %d' % tfb_min)
    res.measure('TFB used (after the readout start), RSPACE, TPRE', [st.tfb, st.rspace, st.tpre], 'G')
    res.measure('conditional pulse after the end of integration (TFB used)', round((st.tfb - wend) / st.g, 1), 'ns')
    if not set(args.parts) & {'histogram', 'reset', 'condpi'}:
        return
    fake = FakeShots(board, args, st, sh, st.g) if board.fake else None
    g_pi, g_half = board.gain_word(st.pi_amp), board.gain_word(st.pi_amp / 2)
    # ---- histogram: angle, then rotated
    d0 = run_shots(board, args, res, st, sh, words, 'hist0', [0, g_pi], 2 * max(50, args.shots_hist // 4), fake=fake,
                   emulate=False)
    z0 = d0['I'] + 1j * d0['Q']
    dz = np.mean(z0[d0['row'] == 1]) - np.mean(z0[d0['row'] == 0])
    alpha = float(np.degrees(np.angle(dz)))
    res.measure('histogram: angle of e - g at template phase 0', round(alpha, 2), 'deg')
    for sign in (1, -1):
        sh.template(st.pinc, nsamp, QQ.turns(sign * alpha))
        d = run_shots(board, args, res, st, sh, words, 'hist', [0, g_pi], 2 * args.shots_hist, fake=fake)
        z = d['I'] + 1j * d['Q']
        dz = np.mean(z[d['row'] == 1]) - np.mean(z[d['row'] == 0])
        ang = float(np.degrees(np.angle(dz)))
        if abs(ang) <= 10:
            break
        res.note('histogram: template phase %+.1f deg left e - g at %.1f deg: trying the other sign' % (sign * alpha, ang))
    res.check('histogram: the template phase turns e - g onto +I (within 10 deg)', abs(ang) <= 10, round(ang, 2), 0)
    res.measure('histogram: template phase', round(sign * alpha, 3), 'deg')
    xg, xe = d['I'][d['row'] == 0], d['I'][d['row'] == 1]
    for k, v in (('hist_I', d['I']), ('hist_Q', d['Q']), ('hist_row', d['row'])):
        res.store(k, v)
    hf = F.gauss2_hist(xg, xe)
    res.measure('histogram: fit', F.jsonable(hf))
    print('  FIT ' + hf['summary'])
    res.check('histogram: states separated by >= 2 sigma', hf['significant'], hf['summary'], 'significant')
    if not hf['ok']:
        return
    hp = hf['params']
    thr = int(round(hp['threshold'][0]))
    eg, ee = hp['err_g'][0], hp['err_e'][0]
    res.measure('histogram: threshold (template 0)', thr)
    res.measure('histogram: assignment fidelity, P(e|g), P(g|e)', [round(hp['fidelity'][0], 4), round(eg, 4),
                                                                   round(ee, 4)])
    sh.template(st.pinc, nsamp, QQ.turns(sign * alpha), thr)
    corr = lambda p: (p - eg) / max(1 - eg - ee, 1e-6)   # noqa: E731

    def draw_hist(ax):
        bins = np.linspace(min(xg.min(), xe.min()), max(xg.max(), xe.max()), 80)
        ax.hist(xg, bins, alpha=0.5, label='prepared g')
        ax.hist(xe, bins, alpha=0.5, label='prepared e')
        ax.axvline(thr, c='k', ls=':')
        ax.set_xlabel('I (rotated)')
        ax.set_title(hf['summary'], fontsize=7)
        ax.legend(fontsize=7)
    res.plot(draw_hist)
    summary = {}
    if 'reset' in args.parts:
        resid = {}
        for k in range(0, args.max_rounds + 1):
            nr_ = max(2, k + 1)
            fbm = (1 << k) - 1
            dd = run_shots(board, args, res, st, sh, words, 'reset%d' % k, [0, g_pi], 2 * args.shots, nr_, fbm, fbm,
                           fake=fake)
            res.store('reset%d_bit' % k, dd['bit'])
            res.store('reset%d_row' % k, dd['row'])
            res.store('reset%d_round' % k, dd['round'])
            pg, sg = p_e(dd, 0, nr_ - 1)
            pe_, se = p_e(dd, 1, nr_ - 1)
            p0, _ = p_e(dd, 1, 0)
            resid[k] = (pe_, se)
            summary[k] = dict(final_Pe_prep_g=round(pg, 4), final_Pe_prep_e=round(pe_, 4),
                              corrected_prep_e=round(corr(pe_), 4), first_round_Pe_prep_e=round(p0, 4))
            print('  reset rounds %d: final P(e) prep g %.4f, prep e %.4f (corrected %.4f)' % (k, pg, pe_, corr(pe_)))
        res.measure('reset: final P(e) per number of reset rounds', summary)
        if 1 in resid:
            res.check('reset: one round brings the e row below half its no-reset P(e)', resid[1][0] < 0.5 * resid[0][0],
                      round(resid[1][0], 4), '< %.4f' % (0.5 * resid[0][0]))
            res.check('reset: residual excitation after one round (corrected)', corr(resid[1][0]) <= args.reset_max,
                      round(corr(resid[1][0]), 4), '<= %.2f' % args.reset_max)
        for k in range(2, args.max_rounds + 1):
            res.check('reset: %d rounds no worse than %d (3 sigma)' % (k, k - 1),
                      resid[k][0] <= resid[k - 1][0] + 3 * np.hypot(resid[k][1], resid[k - 1][1]),
                      round(resid[k][0], 4), '<= %.4f' % (resid[k - 1][0] + 3 * np.hypot(resid[k][1], resid[k - 1][1])))
        res.measure('reset: fidelity (1 - corrected residual) per rounds', {k: round(1 - corr(v[0]), 4)
                                                                             for k, v in resid.items() if k})

        def draw_reset(ax):
            ks = sorted(resid)
            ax.errorbar(ks, [resid[k][0] for k in ks], [resid[k][1] for k in ks], fmt='o-', label='prepared e')
            ax.errorbar(ks, [summary[k]['final_Pe_prep_g'] for k in ks], fmt='s-', label='prepared g')
            ax.set_xlabel('reset rounds')
            ax.set_ylabel('final P(e) (raw)')
            ax.set_title('active reset, TFB %d G (%.0f ns after the end of integration)'
                         % (st.tfb, (st.tfb - wend) / st.g), fontsize=8)
            ax.legend(fontsize=7)
        res.plot(draw_reset)
    if 'condpi' in args.parts:
        dd = run_shots(board, args, res, st, sh, words, 'condpi', [0, g_half, g_pi], 3 * args.shots, 2, 1, 0, fake=fake)
        res.store('condpi_bit', dd['bit'])
        res.store('condpi_row', dd['row'])
        res.store('condpi_round', dd['round'])
        cs = {}
        for row, lab in ((0, 'g'), (1, 'pi/2'), (2, 'e')):
            p0, _ = p_e(dd, row, 0)
            p1, s1 = p_e(dd, row, 1)
            cs[lab] = dict(first=round(p0, 4), final=round(p1, 4), final_corrected=round(corr(p1), 4))
            res.check('condpi: row %s ends in e (corrected final P(e))' % lab, corr(p1) >= args.cond_min,
                      round(corr(p1), 4), '>= %.2f' % args.cond_min)
        m = dd['row'] == 1
        b0 = dd['bit'][m & (dd['round'] == 0)]
        b1 = dd['bit'][m & (dd['round'] == 1)]
        cond = dict(final_e_given_first_g=round(float(np.mean(b1[b0 == 0])), 4) if np.any(b0 == 0) else None,
                    final_e_given_first_e=round(float(np.mean(b1[b0 == 1])), 4) if np.any(b0 == 1) else None)
        res.measure('condpi: per row (first round, final, final corrected)', cs)
        res.measure('condpi: pi/2 row, final P(e) given the first bit', cond)
        res.within('condpi: pi/2 row first round P(e) (info)', cs['pi/2']['first'], 0.5, 0.15, required=False)


if __name__ == '__main__':
    sys.exit(Q.main('q2t14_reset', __doc__, add_args, body))
