#!/usr/bin/env python3
"""Q2T11 envelope paths on a qubit: Rabi with five envelope constructions, and a DRAG beta sweep.

The conductor runs s3_rows.hex (firmware/qick2/sw/s3_rows.c; host side qick.qick2.rows): every row
names its drive block and slot values, and every run has two reference rows, 'g' (no drive) and
'e' (the Gaussian pi pulse of --sigma-ns at --pi-amp), so each row's readout point becomes a
population P = projection on the g -> e line (0: g, 1: e).

rabi  one run per shape: rows = drive amplitude (slot 0) from 0 to --rabi-factor x the shape's
      expected pi amplitude (capped at the amplitude limit), --rows of them. Shapes (--shapes):
        gauss  the reference Gaussian (+-2 sigma, from the envelope table)
        flat   a constant envelope as long as the Gaussian's area (whole G clocks)
        hann   a cosine (Hann) table, twice that length
        drag   the Gaussian with Q = beta dI/dt (complex table; beta from the DRAG part when it is
               significant, else --drag-beta)
        tri    a triangle made by gain ramps on a flat envelope (two pulses: grate up from gain 0,
               then grate down from the row's gain; slots 0..2), twice the Gaussian's area in length.
               A drive tone without ramps (image g1: player CHIRP = 0, generator without ramps) cannot: the triangle then
               comes from a table (shape 'tri_table') unless --assume-ramps (the player then plays
               unramped flat pulses and raises its 'unsupported' flag, which the run records).
      Each shape's Rabi fit gives its pi amplitude; pi amplitude x envelope area is the rotation
      area, which must be the same for every shape (the scaling check across envelope paths:
      tables, constant, complex table, gain ramps): within 3 standard errors or --area-tol of the
      mean. The Gaussian's pi amplitude is also compared with --pi-amp (info).
drag  rows = beta (ns) x the pair X90-Y180 / Y90-X180 (each beta its own complex envelope; the pair's
      phases from slots 1 and 2), both ideally P = 0.5. A beta error tilts them apart in opposite
      directions: straight lines through both against beta cross at the optimal beta (fit
      q2_fit.line_crossing; significant when the slopes differ by >= 5 standard errors and the
      crossing lies inside the betas). Reported with the anharmonicity it implies to first order
      (alpha = -1 / (4 pi beta): info, the sign depends on the IQ convention).

Rows <= 60 per run (s3_rows), envelopes within the drive tone's memory (1.9 us on g1; the DRAG
part needs --beta-steps + 1 Gaussians). Shot period --period-us (rounded up to 1024 G cycles).
Checks per run as q2t06 (DONE, MARK, per-row counts, averager counters and flags, players,
emulator), limits and cards as q2t01. Dry run: the planted transmon of q2_qubit (three levels,
anharmonicity --fake-anharm-mhz).
"""
import sys

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_qubit as QQ

SHAPES = ('gauss', 'flat', 'hann', 'drag', 'tri')


def add_args(p):
    QQ.add_common(p, reps=500)
    p.add_argument('--parts', nargs='+', default=['drag', 'rabi'], choices=['drag', 'rabi'],
                   help='what to run, in order (default: drag rabi)')
    p.add_argument('--shapes', nargs='+', default=list(SHAPES), choices=list(SHAPES) + ['tri_table'])
    p.add_argument('--rows', type=int, default=25, help='Rabi amplitudes per shape (2 .. 58)')
    p.add_argument('--rabi-factor', type=float, default=2.2,
                   help='Rabi rows up to this x the expected pi amplitude of the shape (capped at the limit)')
    p.add_argument('--area-tol', type=float, default=0.05, help='rotation areas: relative tolerance (with 3 sigma)')
    p.add_argument('--drag-beta', type=float, default=0.0, help='DRAG beta (ns) for the Rabi part when the DRAG part '
                   'is not run or not significant')
    p.add_argument('--beta-range', type=float, nargs=2, default=[-3.0, 3.0], metavar=('LO', 'HI'), help='ns')
    p.add_argument('--beta-steps', type=int, default=11)
    p.add_argument('--reps-drag', type=int, default=1000, help='repetitions of the DRAG run')
    p.add_argument('--assume-ramps', action='store_true',
                   help='build the gain-ramp triangle even when the drive tone has no ramps')


def drag_part(board, args, res, st, words):
    from qick.qick2.rows import Row, RowSweep, len_g
    from qick.qick2.player_emu import Slot
    rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    pi_b = QQ.add_pi_block(rs, st)
    betas = np.linspace(args.beta_range[0], args.beta_range[1], args.beta_steps)
    g90, g180 = board.gain_word(st.pi_amp / 2), board.gain_word(st.pi_amp)
    rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
    for k, b in enumerate(betas):
        env = QQ.drag_env(args.sigma_ns, st.fs, b)
        try:
            a = rs.envelope('drag%d' % k, env)
        except ValueError as e:
            raise Q.Abort('DRAG: %s (fewer --beta-steps)' % e)
        L = len_g(len(env))
        blk = rs.block('pair%d' % k, [dict(t=0, freq=st.fw_q, gain=g90, env=a, dur=len(env), phase=Slot(1)),
                                       dict(t=L, freq=st.fw_q, gain=g180, env=a, dur=len(env), phase=Slot(2))])
        D = QQ.len_d(rs, blk, st)
        rows.append(Row(blk, D, {1: 0, 2: QQ.turns(90)}, label='X90-Y180', beta=b))
        rows.append(Row(blk, D, {1: QQ.turns(90), 2: 0}, label='Y90-X180', beta=b))
    rs.load(st.f_r_gen, st.nr)
    out = QQ.run_rows(board, args, res, st, rs, rows, words, 'drag', reps=args.reps_drag)
    if out['P'] is None:
        raise Q.Abort('drag: no reference rows')
    P = out['P']
    lab = out['labels']
    pa = np.array([P[i] for i, l_ in enumerate(lab) if l_ == 'X90-Y180'])
    pb = np.array([P[i] for i, l_ in enumerate(lab) if l_ == 'Y90-X180'])
    res.store('drag_beta', betas)
    res.store('drag_P_X90Y180', pa)
    res.store('drag_P_Y90X180', pb)
    QQ.store_run(res, 'drag', [r.info.get('beta', np.nan) for r in rows], out)
    fit = F.line_crossing(betas, pa, pb, out['sigma_P'], out['sigma_P'], kind='drag')
    res.measure('drag: fit', F.jsonable(fit))
    print('  FIT ' + fit['summary'])
    res.check('drag: the pair crosses inside the betas (slopes differ by >= 5 sigma)', fit['significant'],
              fit['summary'], 'significant')
    beta = None
    if fit['significant']:
        beta, eb = fit['params']['crossing']
        res.measure('drag: optimal beta', [beta, eb], 'ns')
        pc = fit['params']['intercept1'][0] + fit['params']['slope1'][0] * beta
        res.within('drag: population at the crossing (ideal 0.5)', pc, 0.5, 0.15)
        if abs(beta) > 1e-6:
            res.measure('drag: anharmonicity implied to first order, -1 / (4 pi beta) (info: sign convention)',
                        round(-1.0 / (4 * np.pi * beta * 1e-3), 1), 'MHz')

    def draw(ax):
        ax.plot(betas, pa, 'o', label='X90-Y180')
        ax.plot(betas, pb, 's', label='Y90-X180')
        if fit.get('_model'):
            bb = np.linspace(betas[0], betas[-1], 50)
            ax.plot(bb, fit['_model'][0](bb), '-')
            ax.plot(bb, fit['_model'][1](bb), '--')
        ax.set_xlabel('DRAG beta (ns)')
        ax.set_ylabel('P(e)')
        ax.set_title(fit['summary'], fontsize=8)
        ax.legend(fontsize=7)
    res.plot(draw)
    return beta


def shape_block(rs, st, board, shape, beta, ramps):
    """(block, area_ns, slot function amplitude -> {slot: value}, label) of one Rabi shape."""
    from qick.qick2.player_emu import Slot
    fs = st.fs
    e_ref, area_ref = st.ref_pulse()
    if shape == 'gauss':
        env = e_ref
    elif shape == 'flat':
        env = QQ.flat_env(QQ.whole_g(area_ref, fs))
    elif shape == 'hann':
        env = QQ.hann_env(QQ.whole_g(2 * area_ref, fs))
    elif shape == 'drag':
        env = QQ.drag_env(st.args.sigma_ns, fs, beta)
    elif shape == 'tri_table':
        env = QQ.tri_env(2 * QQ.whole_g(area_ref, fs))
    if shape != 'tri':
        st.check_drive_len(len(env), shape)
        a = rs.envelope(shape, env)
        b = rs.block(shape, [dict(t=0, freq=st.fw_q, gain=Slot(0), env=a, dur=len(env))])
        return b, QQ.area_ns(env, fs), (lambda g: {0: g}), shape
    nh = QQ.whole_g(area_ref, fs)                          # samples per ramp
    st.check_drive_len(2 * nh, shape)
    a = rs.envelope('tri_flat', QQ.flat_env(2 * nh))
    R = 1 << rs.cfg.rf
    b = rs.block('tri', [dict(t=0, freq=st.fw_q, gain=0, grate=Slot(1), env=a, dur=nh),
                         dict(t=nh // 16, freq=st.fw_q, gain=Slot(0), grate=Slot(2), env=a + nh // 16, dur=nh)])

    def slots(g):
        gr = int(round(g * R / nh))
        return {0: g, 1: gr, 2: -gr}
    return b, nh / fs, slots, 'tri (gain ramps)'


def rabi_part(board, args, res, st, words, beta):
    from qick.qick2.rows import Row, RowSweep
    if not 2 <= args.rows <= QQ.MAX_ROWS - 2:
        raise Q.Abort('--rows %d: 2 .. %d' % (args.rows, QQ.MAX_ROWS - 2))
    ramps = st.ramps or args.assume_ramps
    shapes = list(args.shapes)
    if 'tri' in shapes and not ramps:
        shapes[shapes.index('tri')] = 'tri_table'
        res.note('rabi: the drive tone has no ramps (player CHIRP and generator ramps): the triangle comes from '
                 'a table (tri_table); '
                 '--assume-ramps builds it from gain ramps anyway')
    limit = board.limits['max_gain']
    _, area_ref = st.ref_pulse()
    out_all = {}
    for shape in shapes:
        rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
        pi_b = QQ.add_pi_block(rs, st)
        b, area, slots, label = shape_block(rs, st, board, shape, beta, ramps)
        pi_exp = st.pi_amp * area_ref / area
        amax = min(limit, args.rabi_factor * pi_exp)
        if amax < 1.1 * pi_exp:
            res.note('rabi %s: the amplitude limit %.3f is below 1.1 x the expected pi amplitude %.3f'
                     % (shape, limit, pi_exp))
        amps = np.linspace(0.0, amax, args.rows)
        rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
        D = QQ.len_d(rs, b, st)
        for a_ in amps:
            rows.append(Row(b, D, slots(board.gain_word(a_)), label='amp', amp=a_))
        rs.load(st.f_r_gen, st.nr)
        name = 'rabi %s' % shape
        out = QQ.run_rows(board, args, res, st, rs, rows, words, name,
                          expect_unsupported=(shape == 'tri' and not st.ramps and QQ.ramps_raise_unsupported(st.t_drv)), ramps_sim=st.ramps)
        P = out['P'][2:]
        QQ.store_run(res, 'rabi_%s' % shape, [0, 0] + list(amps), out)
        fit = F.rabi_amp(amps, P, out['sigma_P'], kind=name)
        res.measure('%s: envelope area' % name, round(area, 4), 'ns')
        res.measure('%s: fit' % name, F.jsonable(fit))
        print('  FIT ' + fit['summary'])
        res.check('%s: significant Rabi fit' % name, fit['significant'], fit['summary'], 'significant')
        out_all[shape] = dict(amps=amps, P=P, fit=fit, area=area, label=label)
    good = {s: o for s, o in out_all.items() if o['fit']['significant']}
    areas = {}
    for s, o in good.items():
        pi, epi = o['fit']['params']['pi_amplitude']
        areas[s] = (pi * o['area'], (epi or np.nan) * o['area'])
    res.measure('rabi: rotation area (pi amplitude x envelope area) per shape',
                {s: [round(v, 5), None if not np.isfinite(e) else round(e, 5)] for s, (v, e) in areas.items()}, 'ns')
    if 'gauss' in good:
        res.within('rabi gauss: pi amplitude against --pi-amp (info)', good['gauss']['fit']['params']['pi_amplitude'][0],
                   st.pi_amp, 0.1 * st.pi_amp, required=False)
    if len(areas) >= 2:
        v = np.array([a for a, _ in areas.values()])
        e = np.array([x if np.isfinite(x) and x > 0 else np.nan for _, x in areas.values()])
        wts = np.where(np.isfinite(e), 1 / np.where(np.isfinite(e), e, 1) ** 2, 0)
        mean = float(np.sum(wts * v) / np.sum(wts)) if np.sum(wts) > 0 else float(np.mean(v))
        res.measure('rabi: mean rotation area', round(mean, 5), 'ns')
        for s, (a, ea) in areas.items():
            tol = max(3 * ea if np.isfinite(ea) else 0.0, args.area_tol * mean)
            res.within('rabi %s: rotation area equals the mean (ratio %.4f)' % (s, a / mean), a, mean, tol, 'ns')
    else:
        res.check('rabi: at least two shapes with a significant fit', False, len(areas), '>= 2')
        mean = None

    def draw(ax):
        for s, o in out_all.items():
            x = o['amps'] * o['area']
            ax.plot(x, o['P'], 'o', ms=3, label=o['label'])
            if o['fit'].get('_model') is not None:
                xx = np.linspace(0, o['amps'][-1], 200)
                ax.plot(xx * o['area'], o['fit']['_model'](xx), '-', lw=0.8)
        ax.set_xlabel('amplitude x envelope area (ns)')
        ax.set_ylabel('P(e)')
        ax.set_title('Rabi per envelope path: rotation areas %s' % ', '.join(
            '%s %.3f' % (s, a) for s, (a, _) in areas.items()), fontsize=8)
        ax.legend(fontsize=7)
    res.plot(draw)


def body(board, args, res):
    QQ.need_image(board)
    st = QQ.Setup(board, args, res)
    words = QQ.program(board, args, res, 's3_rows')
    beta = None
    for part in args.parts:
        if part == 'drag':
            beta = drag_part(board, args, res, st, words)
        else:
            b = beta if beta is not None else args.drag_beta
            res.measure('rabi: DRAG beta used', b, 'ns')
            rabi_part(board, args, res, st, words, b)


if __name__ == '__main__':
    sys.exit(Q.main('q2t11_envelopes', __doc__, add_args, body))
