#!/usr/bin/env python3
"""Q2T13 frames on a qubit: virtual-Z Ramsey against phase, and a frame-made detuning against a physical one.

The conductor runs s3_rows.hex (as q2t11) with one drive block for every row: X90 - wait - X90 with
the Gaussian of --sigma-ns at --pi-amp / 2, both pulses at the frequency of slot 0, the first
adding slot 1 to frame 0 after it plays (a virtual Z between the pulses), the second with the
pulse phase of slot 2 and its start delayed by slot 3 (the wait). Every shot first sets both frames
to 0 (s3_rows' row flag), so each shot starts from the same frame. Reference rows 'g' and 'e' turn
each row's readout point into a population P.

phase   at a fixed wait (--phase-wait-us), the second pulse's phase advanced by phi = 0 .. 720 deg in
        steps of --phase-step-deg, two ways in the same run: by the frame increment (virtual Z, slot 1)
        and by the pulse phase (slot 2). Each gives a cosine in phi (q2_fit.cos_phase): checked that
        its period, fitted freely, is 360 deg (the frame word's scale), and that the two fringes have
        the same phase (frame and pulse phase add the same way); the common phase phi0 gives the
        qubit's detuning from the drive, phi0 / (360 x the pulse spacing) (info).
detune  Ramsey against the wait (0 .. 3 x --t2-guess-us, --waits rows each), two ways in one run: a
        frame-made detuning (the first pulse adds 360 x --detune x the pulse spacing to the frame, so
        the second pulse is advanced as a drive at f + detune would be) and a physical one (both
        pulses at --freq-q + --detune). The two must give the same fringe frequency (within 3
        standard errors or 1 %, q2_fit.damped_cos over the whole band) and the same T2* (info).
        Default --detune: 5 fringes over the waits.

Rows <= 60 per run, period --period-us (rounded up to 1024 G cycles). Checks per run as q2t06;
limits and cards as q2t01. Dry run: q2_qubit's planted transmon (5 kHz above --freq-q).
"""
import sys

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_qubit as QQ


def add_args(p):
    QQ.add_common(p, reps=500)
    p.add_argument('--parts', nargs='+', default=['phase', 'detune'], choices=['phase', 'detune'])
    p.add_argument('--phase-wait-us', type=float, default=1.0, help='phase part: wait between the pulses')
    p.add_argument('--phase-step-deg', type=float, default=30.0, help='phase part: step (0 .. 720 deg)')
    p.add_argument('--t2-guess-us', type=float, default=40.0, help='detune part: waits to 3 x this')
    p.add_argument('--waits', type=int, default=29, help='detune part: waits (rows per method, at most 29)')
    p.add_argument('--detune', type=float, default=None, help='detune part: MHz (default 5 fringes over the waits)')


def body(board, args, res):
    from qick.qick2.rows import Row, RowSweep, len_g
    from qick.qick2.player_emu import Bounds, Slot
    QQ.need_image(board)
    if args.detune is None:
        args.detune = round(5.0 / (3 * args.t2_guess_us), 6)
        res.note('--detune %.6f MHz (5 fringes over the waits)' % args.detune)
    st = QQ.Setup(board, args, res, drive_freqs=[args.freq_q + args.detune])
    words = QQ.program(board, args, res, 's3_rows')
    if not 2 <= args.waits <= (QQ.MAX_ROWS - 2) // 2:
        raise Q.Abort('--waits %d: 2 .. %d' % (args.waits, (QQ.MAX_ROWS - 2) // 2))
    phis = np.arange(0.0, 720.0 + 1e-9, args.phase_step_deg)
    if 2 * len(phis) + 2 > QQ.MAX_ROWS:
        raise Q.Abort('--phase-step-deg %.1f: %d rows (at most %d)' % (args.phase_step_deg, 2 * len(phis) + 2,
                                                                       QQ.MAX_ROWS))
    waits_us = np.linspace(0.0, 3 * args.t2_guess_us, args.waits)
    w_phase = int(round(args.phase_wait_us * 1000 * st.g))
    w_det = [int(round(w * 1000 * st.g)) for w in waits_us]
    max_wait = max([w_phase] + w_det)
    rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    pi_b = QQ.add_pi_block(rs, st)
    e, _ = st.ref_pulse()
    a = rs.envelope('x90', e)
    L = len_g(len(e))
    g90 = board.gain_word(st.pi_amp / 2)
    # one block per part, each as long as its longest wait (a shot lasts at least its block)
    blks = {}
    for part, mw in (('phase', w_phase), ('detune', max_wait)):
        blks[part] = rs.block('ramsey_' + part, [
            dict(t=0, freq=Slot(0), gain=g90, env=a, dur=len(e), frame=0, inc=Slot(1), when='after'),
            dict(t=L, freq=Slot(0), gain=g90, env=a, dur=len(e), frame=0, phase=Slot(2), toff=3)],
            length=2 * L + mw, bounds=Bounds(lo={3: 0}, hi={3: mw}))
    rs.load(st.f_r_gen, st.nr)
    refs = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
    D = lambda w: 2 * L + w + st.gap   # noqa: E731
    spacing_ns = lambda w: (L + w) / st.g   # noqa: E731
    res.measure('pulse length (G cycles)', L)
    for part in args.parts:
        blk = blks[part]
        if part == 'phase':
            rows = list(refs)
            for ph in phis:
                rows.append(Row(blk, D(w_phase), {0: st.fw_q, 1: QQ.turns(ph), 2: 0, 3: w_phase}, label='frame', x=ph))
                rows.append(Row(blk, D(w_phase), {0: st.fw_q, 1: 0, 2: QQ.turns(ph), 3: w_phase}, label='phase', x=ph))
            out = QQ.run_rows(board, args, res, st, rs, rows, words, 'phase')
            QQ.store_run(res, 'phase', [r.info.get('x', np.nan) for r in rows], out)
            fits = {}
            for k in ('frame', 'phase'):
                y = np.array([out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k])
                fits[k] = F.cos_phase(phis, y, out['sigma_P'], kind='phase via %s' % k)
                res.store('phase_P_%s' % k, y)
                res.measure('phase: fit (%s)' % k, F.jsonable(fits[k]))
                print('  FIT ' + fits[k]['summary'])
                f = fits[k]
                res.check('phase: significant fringe via the %s' % ('frame increment' if k == 'frame' else 'pulse phase'),
                          f['significant'], f['summary'], 'significant')
                per = f['params'].get('period', [np.nan, None])
                if f['significant'] and per[0] is not None:
                    res.within('phase: period via the %s (free fit)' % k, per[0], 360.0,
                               max(3 * (per[1] or 0), 0.02 * 360), 'deg')
            if all(f['significant'] for f in fits.values()):
                (p1, e1), (p2, e2) = fits['frame']['params']['phase'], fits['phase']['params']['phase']
                dphi = (p1 - p2 + 180) % 360 - 180
                res.within('phase: frame increment and pulse phase give the same fringe phase', dphi, 0.0,
                           3 * np.hypot(e1, e2) + 2.0, 'deg')
                det = ((p1 + p2) / 2) / (360 * spacing_ns(w_phase) * 1e-3)
                res.measure('phase: qubit detuning from the drive implied by the fringe phase (info: sign convention)',
                            round(det * 1000, 3), 'kHz')

            def draw(ax, fits=fits, out=out):
                for k, m in (('frame', 'o'), ('phase', 's')):
                    y = [out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k]
                    ax.plot(phis, y, m, ms=4, label='via %s' % k)
                    if fits[k].get('_model') is not None:
                        xx = np.linspace(0, phis[-1], 300)
                        ax.plot(xx, fits[k]['_model'](xx), '-', lw=0.8)
                ax.set_xlabel('virtual Z / second pulse phase (deg)')
                ax.set_ylabel('P(e)')
                ax.set_title('%s | %s' % (fits['frame']['summary'], fits['phase']['summary']), fontsize=7)
                ax.legend(fontsize=7)
            res.plot(draw)
        else:
            rows = list(refs)
            fw_det = board.q2.freq_word(args.freq_q + args.detune)
            for w, wu in zip(w_det, waits_us):
                inc = int(round(args.detune / (st.fs * 1000) * 2 ** 32 * 16 * (L + w))) & 0xFFFFFFFF
                rows.append(Row(blk, D(w), {0: st.fw_q, 1: inc, 2: 0, 3: w}, label='frame', x=wu))
                rows.append(Row(blk, D(w), {0: fw_det, 1: 0, 2: 0, 3: w}, label='physical', x=wu))
            out = QQ.run_rows(board, args, res, st, rs, rows, words, 'detune')
            QQ.store_run(res, 'detune', [r.info.get('x', np.nan) for r in rows], out)
            fits = {}
            for k in ('frame', 'physical'):
                y = np.array([out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k])
                res.store('detune_P_%s' % k, y)
                f = fits[k] = F.damped_cos(waits_us, y, out['sigma_P'], kind='ramsey %s detuning' % k)
                if f.get('ok'):
                    fr, _ = f['params']['frequency']
                    off = fr - abs(args.detune)
                    f['qubit_freq_candidates_MHz'] = [args.freq_q + off, args.freq_q - off]
                res.measure('detune: fit (%s)' % k, F.jsonable(f))
                print('  FIT ' + f['summary'])
                res.check('detune: significant Ramsey fringe with the %s detuning' % k, f['significant'], f['summary'],
                          'significant')
            if all(f['significant'] for f in fits.values()):
                (f1, e1), (f2, e2) = fits['frame']['params']['frequency'], fits['physical']['params']['frequency']
                res.within('detune: frame-made and physical detuning give the same fringe frequency', f1 - f2, 0.0,
                           max(3 * np.hypot(e1 or 0, e2 or 0), 0.01 * abs(args.detune)), 'MHz')
                res.measure('detune: T2* (frame, physical)', [fits['frame']['params']['T2'],
                                                              fits['physical']['params']['T2']], 'us')
                res.measure('detune: qubit frequency candidates (physical)',
                            fits['physical']['qubit_freq_candidates_MHz'], 'MHz')

            def draw(ax, fits=fits, out=out):
                for k, m in (('frame', 'o'), ('physical', 's')):
                    y = [out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k]
                    ax.plot(waits_us, y, m, ms=4, label='%s detuning' % k)
                    if fits[k].get('_model') is not None:
                        xx = np.linspace(0, waits_us[-1], 400)
                        ax.plot(xx, fits[k]['_model'](xx), '-', lw=0.8)
                ax.set_xlabel('wait (us)')
                ax.set_ylabel('P(e)')
                ax.set_title('%s | %s' % (fits['frame']['summary'], fits['physical']['summary']), fontsize=7)
                ax.legend(fontsize=7)
            res.plot(draw)


if __name__ == '__main__':
    sys.exit(Q.main('q2t13_frames', __doc__, add_args, body))
