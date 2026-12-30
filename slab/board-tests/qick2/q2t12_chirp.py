#!/usr/bin/env python3
"""Q2T12 frequency ramps (chirps) on a qubit: adiabatic rapid passage, and phase continuity across a chirp.

Needs a drive tone that plays ramps end to end: the player built with CHIRP = 1 and a generator that
takes the ramp fields, as the image description says (tones[].player.params.CHIRP and
tones[].generator.ramps; configuration option [player] chirp = true). A CHIRP = 1 player alone is not
enough: in front of a generator without ramps it plays every ramp flat and sets its 'unsupported' flag.
The g1 images have neither: on such a board the test SKIPs (with --assume-ramps it runs anyway and
records the player's flags: the pulses then play unramped; a CHIRP = 1 player sets 'unsupported',
a CHIRP = 0 player drops the ramps silently). A dry run on such an image
simulates a tone with ramps and says so.

The conductor runs s3_rows.hex (as q2t11), reference rows 'g' and 'e' give each row's population P.

arp         rows = drive amplitude (slot 0) x two pulses with the same Hann envelope (--chirp-ns):
            a chirp from --freq-q - --span-mhz to --freq-q + --span-mhz (one frequency ramp, frate),
            and the unchirped pulse at --freq-q (Rabi). Landau-Zener gives the passage's amplitude
            scale a0 = sqrt(2 rate / pi) / Omega_1 (rate = 2 pi x 2 span / chirp length; Omega_1 = the
            Rabi rate at full scale from --pi-amp and the Gaussian's area). Checks: above 3 a0 the
            chirp inverts (mean P >= --plateau-min) and stays flat (P within --plateau-spread), while
            the unchirped pulse over the same amplitudes oscillates (P spans >= 0.5). Info: the fit
            P = c + A (1 - exp(-(a / a0)^2)) against the prediction.
continuity  X90 - chirp - X90(phi), phi = 0 .. 720 deg (--phase-step-deg), three blocks in one run: no
            chirp (an empty slot of the chirp's length), a chirp with rampEnd 'coherent', and with
            'toFrame'. The chirp is far off resonance (--far-mhz above the qubit, sweeping --far-span-mhz
            up, Hann envelope at --far-amp x --pi-amp: it does not drive the qubit; its AC Stark phase
            is about a degree at the defaults). The frequency step of the ramp is a multiple of
            2^18 / 2^32 of the DAC rate and the shots start on multiples of 1024 G cycles (s3_rows'
            alignment), so toFrame's frame update is the same in every shot. Checks: with 'coherent'
            the fringe phase equals the no-chirp one (the lab head's rule: a later pulse has the phase
            f t_abs + frame + phase as if the chirp had not happened); with 'toFrame' it is shifted by
            what the player model computes for the second pulse (q2_qubit.block_events), each within 3
            standard errors + 3 deg.

Rows <= 60 per run, period --period-us (a multiple of 1024 G cycles). Checks per run as q2t06;
limits and cards as q2t01. Dry run: q2_qubit's planted transmon.
"""
import sys

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_qubit as QQ


def add_args(p):
    QQ.add_common(p, reps=500)
    p.add_argument('--parts', nargs='+', default=['arp', 'continuity'], choices=['arp', 'continuity'])
    p.add_argument('--assume-ramps', action='store_true', help='run on a drive player without ramps (CHIRP = 0)')
    p.add_argument('--chirp-ns', type=float, default=500.0, help='arp: chirp length (Hann envelope)')
    p.add_argument('--span-mhz', type=float, default=10.0, help='arp: the chirp sweeps --freq-q +- this')
    p.add_argument('--amps', type=int, default=29, help='arp: amplitudes (rows per pulse, at most 29)')
    p.add_argument('--arp-max', type=float, default=None, help='arp: largest amplitude (default: the limit)')
    p.add_argument('--plateau-min', type=float, default=0.8, help='arp: mean P on the plateau at least this')
    p.add_argument('--plateau-spread', type=float, default=0.25, help='arp: P on the plateau within this')
    p.add_argument('--far-mhz', type=float, default=50.0, help='continuity: chirp start above the qubit')
    p.add_argument('--far-span-mhz', type=float, default=10.0, help='continuity: chirp sweep (rounded to the grid)')
    p.add_argument('--far-ns', type=float, default=238.1, help='continuity: chirp length (rounded to 2048 x 2^k '
                   'samples / 2^k: a power of two of DAC samples)')
    p.add_argument('--far-amp', type=float, default=0.2, help='continuity: chirp amplitude, x --pi-amp')
    p.add_argument('--phase-step-deg', type=float, default=40.0, help='continuity: phase step (0 .. 720 deg)')


def chirp_words(q2, f0_mhz, span_mhz, dur, cfg, grid_bits=18):
    """(start frequency word, frate, frequency step word) of a ramp from f0 over span in dur samples; the
    step is a multiple of 2^grid_bits (shot-independent toFrame) and frate x dur = step x 2^rf exactly
    (dur a power of two)."""
    fw0 = q2.freq_word(f0_mhz)
    step = int(round(span_mhz / q2.fs_dac * 2 ** 32 / 2 ** grid_bits)) << grid_bits
    num = step << cfg.rf
    if num % dur:
        raise ValueError('the ramp is not exact: %d samples must divide %d' % (dur, num))
    return fw0, num // dur, step


def arp_part(board, args, res, st, words, ramps_sim, expect_unsup):
    from qick.qick2.rows import Row, RowSweep
    from qick.qick2.player_emu import Slot
    if not 4 <= args.amps <= (QQ.MAX_ROWS - 2) // 2:
        raise Q.Abort('--amps %d: 4 .. %d' % (args.amps, (QQ.MAX_ROWS - 2) // 2))
    rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    pi_b = QQ.add_pi_block(rs, st)
    n = QQ.whole_g(args.chirp_ns, st.fs)
    st.check_drive_len(n, 'arp chirp')
    env = QQ.hann_env(n)
    a = rs.envelope('hann', env)
    fw0 = board.q2.freq_word(args.freq_q - args.span_mhz)
    dfw = int(round(2 * args.span_mhz / board.q2.fs_dac * 2 ** 32))
    frate = int(round(dfw * (1 << rs.cfg.rf) / n)) % rs.cfg.emask
    span_played = (frate * n >> rs.cfg.rf) * board.q2.fs_dac / 2 ** 32
    b_arp = rs.block('arp', [dict(t=0, freq=fw0, frate=frate, gain=Slot(0), env=a, dur=n)])
    b_rabi = rs.block('rabi', [dict(t=0, freq=st.fw_q, gain=Slot(0), env=a, dur=n)])
    amax = min(board.limits['max_gain'], args.arp_max if args.arp_max is not None else 1.0)
    amps = np.linspace(0.0, amax, args.amps)
    rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
    for b, lab in ((b_arp, 'chirp'), (b_rabi, 'rabi')):
        D = QQ.len_d(rs, b, st)
        for a_ in amps:
            rows.append(Row(b, D, {0: board.gain_word(a_)}, label=lab, x=a_))
    rs.load(st.f_r_gen, st.nr)
    out = QQ.run_rows(board, args, res, st, rs, rows, words, 'arp', expect_unsupported=expect_unsup,
                      ramps_sim=ramps_sim)
    QQ.store_run(res, 'arp', [r.info.get('x', np.nan) for r in rows], out)
    P = {k: np.array([out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k]) for k in ('chirp', 'rabi')}
    _, area_ref = st.ref_pulse()
    om1 = np.pi / (st.pi_amp * area_ref)                         # rad/ns at full scale
    rate = 2 * np.pi * (span_played * 1e-3) / (n / st.fs)        # rad/ns^2
    a0 = np.sqrt(2 * rate / np.pi) / om1
    res.measure('arp: chirp (start MHz, span played MHz, length ns, frate)',
                [args.freq_q - args.span_mhz, round(span_played, 6), round(n / st.fs, 2), frate])
    res.measure('arp: Landau-Zener amplitude scale a0 predicted', round(float(a0), 5))
    plat = amps >= 3 * a0
    res.check('arp: at least 4 amplitudes above 3 a0 (the plateau)', int(np.sum(plat)) >= 4, int(np.sum(plat)), '>= 4')
    if np.sum(plat) >= 1:
        pc, pr = P['chirp'][plat], P['rabi'][plat]
        res.check('arp: the chirp inverts on the plateau (mean P)', float(np.mean(pc)) >= args.plateau_min,
                  round(float(np.mean(pc)), 4), '>= %.2f' % args.plateau_min)
        res.check('arp: the inversion is flat against amplitude (max - min of P on the plateau)',
                  float(np.ptp(pc)) <= args.plateau_spread, round(float(np.ptp(pc)), 4), '<= %.2f' % args.plateau_spread)
        res.check('arp: the unchirped pulse oscillates over the same amplitudes (max - min of P)',
                  float(np.ptp(pr)) >= 0.5, round(float(np.ptp(pr)), 4), '>= 0.5')
    fit = F.lz_fit(amps, P['chirp'], out['sigma_P'])
    res.measure('arp: fit', F.jsonable(fit))
    print('  FIT ' + fit['summary'])
    if fit['ok']:
        res.within('arp: fitted a0 against the Landau-Zener prediction (info)', fit['params']['a0'][0], a0, 0.5 * a0,
                   required=False)
    rf = F.rabi_amp(amps, P['rabi'], out['sigma_P'], kind='arp unchirped')
    res.measure('arp: unchirped Rabi fit', F.jsonable(rf))

    def draw(ax):
        ax.plot(amps, P['chirp'], 'o', ms=4, label='chirp +-%.1f MHz' % args.span_mhz)
        ax.plot(amps, P['rabi'], 's', ms=4, label='no chirp (Rabi)')
        if fit.get('_model') is not None:
            xx = np.linspace(0, amps[-1], 200)
            ax.plot(xx, fit['_model'](xx), '-', lw=0.8)
        ax.axvline(3 * a0, ls=':', c='k')
        ax.set_xlabel('amplitude')
        ax.set_ylabel('P(e)')
        ax.set_title('ARP: %s; plateau from 3 a0 = %.3f' % (fit['summary'], 3 * a0), fontsize=8)
        ax.legend(fontsize=7)
    res.plot(draw)


def continuity_part(board, args, res, st, words, ramps_sim, expect_unsup):
    from qick.qick2.rows import Row, RowSweep, len_g
    from qick.qick2.player_emu import Slot
    phis = np.arange(0.0, 720.0 + 1e-9, args.phase_step_deg)
    if 3 * len(phis) + 2 > QQ.MAX_ROWS:
        raise Q.Abort('--phase-step-deg %.1f: %d rows (at most %d)' % (args.phase_step_deg, 3 * len(phis) + 2,
                                                                       QQ.MAX_ROWS))
    rs = RowSweep(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    pi_b = QQ.add_pi_block(rs, st)
    e, _ = st.ref_pulse()
    a = rs.envelope('x90', e)
    L = len_g(len(e))
    nc = 1 << int(round(np.log2(max(16, args.far_ns * st.fs))))        # a power of two of samples
    st.check_drive_len(nc + len(e), 'continuity chirp')
    ac = rs.envelope('chirp', QQ.hann_env(nc))
    Lc = nc // 16
    try:
        fw0, frate, step = chirp_words(board.q2, args.freq_q + args.far_mhz, args.far_span_mhz, nc, rs.cfg)
    except ValueError as e_:
        raise Q.Abort('continuity: %s' % e_)
    g90, gc = board.gain_word(st.pi_amp / 2), board.gain_word(args.far_amp * st.pi_amp)
    p1 = dict(t=0, freq=st.fw_q, gain=g90, env=a, dur=len(e), frame=0)
    p2 = dict(t=L + Lc, freq=st.fw_q, gain=g90, env=a, dur=len(e), frame=0, phase=Slot(1))
    blk = {'none': rs.block('none', [p1, p2], length=2 * L + Lc)}
    for end in ('coherent', 'toFrame'):
        blk[end] = rs.block(end, [p1, dict(t=L, freq=fw0, frate=frate, gain=gc, env=ac, dur=nc, frame=0, rampEnd=end),
                                  p2])
    rs.load(st.f_r_gen, st.nr)
    # the second pulse's phase in each block (player model, slot 1 = 0, frames from 0, aligned shot)
    off = board.desc['timing']['player_time_offset']
    ph2 = {k: QQ.block_events(rs.dtb, b, [0, 0, 0, 0], t_player=off, ramps=True)[-1]['phase'] for k, b in blk.items()}
    expect = {k: ((ph2['none'] - ph2[k]) % 2 ** 32) / 2 ** 32 * 360.0 for k in blk}
    expect = {k: (v + 180) % 360 - 180 for k, v in expect.items()}
    res.measure('continuity: chirp (start MHz, step MHz, length ns, frate)',
                [args.freq_q + args.far_mhz, step * board.q2.fs_dac / 2 ** 32, nc / st.fs, frate])
    res.measure('continuity: fringe shift the player model predicts (deg)', expect)
    rows = QQ.ref_rows(rs, st, dict(pi=pi_b), Row)
    for k in ('none', 'coherent', 'toFrame'):
        D = QQ.len_d(rs, blk[k], st)
        for ph in phis:
            rows.append(Row(blk[k], D, {1: QQ.turns(ph)}, label=k, x=ph))
    out = QQ.run_rows(board, args, res, st, rs, rows, words, 'continuity', expect_unsupported=expect_unsup,
                      ramps_sim=ramps_sim)
    QQ.store_run(res, 'continuity', [r.info.get('x', np.nan) for r in rows], out)
    fits = {}
    for k in ('none', 'coherent', 'toFrame'):
        y = np.array([out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k])
        fits[k] = F.cos_phase(phis, y, out['sigma_P'], free_period=False, kind='continuity %s' % k)
        res.measure('continuity: fit (%s)' % k, F.jsonable(fits[k]))
        print('  FIT ' + fits[k]['summary'])
        res.check('continuity: significant fringe (%s)' % k, fits[k]['significant'], fits[k]['summary'], 'significant')
    if all(f['significant'] for f in fits.values()):
        p0, e0 = fits['none']['params']['phase']
        for k in ('coherent', 'toFrame'):
            pk, ek = fits[k]['params']['phase']
            d = (pk - p0 + 180) % 360 - 180
            res.measure('continuity: fringe shift %s - none' % k, [round(d, 3), round(float(np.hypot(e0, ek)), 3)], 'deg')
            res.within('continuity: %s shifts the fringe as the player model says (%.2f deg)' % (k, expect[k]),
                       (d - expect[k] + 180) % 360 - 180, 0.0, 3 * np.hypot(e0, ek) + 3.0, 'deg')

    def draw(ax):
        for k, m in (('none', 'o'), ('coherent', 's'), ('toFrame', '^')):
            y = [out['P'][i] for i, l_ in enumerate(out['labels']) if l_ == k]
            ax.plot(phis, y, m, ms=4, label=k)
            if fits[k].get('_model') is not None:
                xx = np.linspace(0, phis[-1], 300)
                ax.plot(xx, fits[k]['_model'](xx), '-', lw=0.8)
        ax.set_xlabel('second X90 phase (deg)')
        ax.set_ylabel('P(e)')
        ax.set_title(' | '.join(fits[k]['summary'] for k in fits), fontsize=6)
        ax.legend(fontsize=7)
    res.plot(draw)


def ramp_plan(tone, fake, assume_ramps, res):
    """(expect the player's unsupported flag, simulate ramps) for the drive tone (description entry):
    with ramps (q2_qubit.has_ramps) or without; raises Q.Skip on a board whose drive tone has none
    (unless --assume-ramps)."""
    name = tone['name']
    if QQ.has_ramps(tone):
        return False, True
    if fake:
        res.note('this image\'s drive tone has no ramps (player CHIRP and generator ramps): a board run SKIPs '
                 '(or, with --assume-ramps, plays the pulses unramped); this dry run simulates a tone with ramps')
        return False, True
    if not assume_ramps:
        raise Q.Skip('the drive tone %s has no frequency ramps (the description needs player CHIRP = 1 and '
                     'generator ramps): an image built with [player] chirp = true is needed (--assume-ramps '
                     'runs anyway)' % name)
    unsup = QQ.ramps_raise_unsupported(tone)
    res.note('--assume-ramps on a tone without ramps: the chirps play unramped; the player\'s unsupported '
             'flag is %s' % ('expected (CHIRP = 1 player, generator without ramps)' if unsup else
                             'not expected (a CHIRP = 0 player drops the ramps at its table read)'))
    return unsup, False


def body(board, args, res):
    QQ.need_image(board)
    if args.freq_q is None and board.fake:
        args.freq_q = 1500.0
    fq = args.freq_q or 0.0
    st = QQ.Setup(board, args, res, drive_freqs=[fq - args.span_mhz, fq + args.span_mhz, fq + args.far_mhz,
                                                 fq + args.far_mhz + args.far_span_mhz])
    expect_unsup, ramps_sim = ramp_plan(st.t_drv, board.fake, args.assume_ramps, res)
    words = QQ.program(board, args, res, 's3_rows')
    for part in args.parts:
        if part == 'arp':
            arp_part(board, args, res, st, words, ramps_sim, expect_unsup)
        else:
            continuity_part(board, args, res, st, words, ramps_sim, expect_unsup)


if __name__ == '__main__':
    sys.exit(Q.main('q2t12_chirp', __doc__, add_args, body))
