#!/usr/bin/env python3
"""Q2T08 start-slip check: does a pulse ever start one clock late, depending on the start?

The check that found stock bug B29 (slab/UPSTREAM-LOG.md on main: on the stock tProc v2 firmware a
full-speed generator plays every other pulse one fabric clock late in about a quarter of program
starts, from the asynchronous FIFO between the tProc and the generators), on a QICK II image.

The carrier is put inside the envelope (raw samples at the DAC rate, cos and sin of 2 pi f n / fs,
pulse frequency word 0). Then the carrier moves with the pulse's start: a pulse one G clock late
shows as a carrier phase step of 360 x frac(f / G) degrees (G = the generator clock). (With an
ordinary pulse the generator takes its phase from absolute time and a slip only moves the envelope,
by 1.86 ns at N = 35.) Each shot is --pulses-per-shot pulses, --period-g G clocks apart; the shot
is captured raw and every pulse's phase is measured single-shot against its own scheduled start
(the capture's T0 and the start times are system times; 4 ADC samples per G at N = 35). This is
repeated over --starts starts. Each start is a new schedule from the host, after a time zero
(--no-time-zero: without). --pulses-per-shot takes several values (default 1 2 3 4): odd and even
numbers of words per shot, which on the stock firmware decided whether the slip alternated.

Expectation for QICK II: one cluster in every start. The conductor and the players share a clock
(the conductor at R = G / 2 from the same clock root, registered crossings with a 2-G multicycle;
q2_cond_cdc.sv), and players, generators and the DAC's fabric port all run on G. The host's
commands do cross an asynchronous FIFO (q2_cmd_sw.sv, AXI clock to G), but a startAt carries its
own system time, so the crossing's latency cannot move the pulse (if it arrives late, the player's
late flag is set, which this script checks). The RF-DAC's own FIFO between the fabric clock and the
converter is fixed for a power-up and moves every pulse alike.

Pass criteria: per start and per pulse index, the circular mean phase (against the run's mean)
within --tol-deg; single-shot spread stated; no player late flag; tone detected. Measures: the
phase table (start x pulse), the step a one-clock slip would give, the largest deviation.
Cold-sample limits as q2t01 (q2_harness.SAFE).
"""
import math
import sys

import numpy as np

import q2_harness as Q
from q2t01_tone import filt


def add_args(p):
    p.add_argument('--channel', type=int, default=0)
    p.add_argument('--tone', default=None, help="tone (default: the channel's first tone, a full-band generator)")
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--freq', type=float, default=None,
                   help='carrier inside the envelope, MHz, below fs (above fs/2: the second Nyquist zone, '
                        'mixed mode unless --zone 1); best near (k + 1/2) G: a slip then gives ~180 deg')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='(default %(default)s; the limit applies, '
                   'or --unsafe-limits)')
    p.add_argument('--len-g', type=int, default=64, help='pulse length, G clocks')
    p.add_argument('--period-g', type=int, default=128, help='pulse spacing within a shot, G clocks')
    p.add_argument('--pulses-per-shot', type=int, nargs='+', default=[1, 2, 3, 4])
    p.add_argument('--starts', type=int, default=40, help='starts per pulses-per-shot value')
    p.add_argument('--no-time-zero', action='store_true', help='do not reset the system time between starts')
    p.add_argument('--tol-deg', type=float, default=None,
                   help='largest allowed deviation (default: from the measured SNR, TOL_SIGMA x the per-pulse phase '
                        'noise, at least 2 deg)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dry-slip', action='store_true',
                   help='dry run only: the model plays every other pulse one G clock late in every fourth start (B29), to see the check fail')


TOL_SIGMA = 6.0        # default tolerance: this many standard deviations of a pulse's phase (from the SNR)


def carrier_env(f_mhz, fs_dac, nsamp, scale=1.0):
    """The carrier as envelope samples (I = cos, Q = sin), full scale x scale; the pulse's gain sets
    the amplitude."""
    n = np.arange(nsamp)
    a = 32767 * scale
    ph = 2 * np.pi * f_mhz / fs_dac * n
    return np.round(a * np.cos(ph)).astype(np.int64), np.round(a * np.sin(ph)).astype(np.int64)


def circ_mean(ph):
    return float(np.angle(np.mean(np.exp(1j * np.asarray(ph)))))


def wrap(x):
    return (np.asarray(x) + np.pi) % (2 * np.pi) - np.pi


def body(board, args, res):
    from qick.qick2 import player_drv as drv
    q2, d = board.q2, board.desc
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (MHz)')
        args.freq = 1075.2 * 0.5 + 537.6 * 0.5                     # (k + 1/2) G at N = 35
    gain = board.gain_word(args.amp)          # the amplitude limit (board.limits: --unsafe-limits lifts it)
    ck = d['clocks']
    G, fs_dac, fs_adc = ck['G_MHz'], ck['dac_fs_MSps'], ck['adc_fs_MSps']
    spg = fs_adc / G                                                # ADC samples per G clock
    if abs(spg - round(spg)) > 1e-9:
        raise Q.Abort('ADC samples per G clock %g not whole' % spg)
    spg = int(round(spg))
    if not 0 < args.freq < fs_dac:
        raise Q.Abort('--freq in 0 .. fs = %.1f MHz (the carrier is in the envelope; above fs/2 its image in the '
                      'second zone is used)' % fs_dac)
    if args.freq > fs_dac / 2:
        res.note('--freq %.1f MHz is in the second Nyquist zone: the envelope holds its first-zone image '
                 '(%.1f MHz, the same samples) and the DAC is set to the second zone' % (args.freq, fs_dac - args.freq))
    ch = d['channels'][args.channel]
    tn = args.tone if args.tone is not None else ch['tones'][0]
    tone = q2.tone(int(tn) if str(tn).isdigit() else tn)
    if tone.get('multi'):
        raise Q.Abort('tone %s is a multi-tone block: pick a full-band generator (--tone)' % tone['name'])
    cap = d['captures'][args.capture]
    step_deg = 360.0 * ((args.freq / G) % 1.0)
    step_deg = step_deg if step_deg <= 180 else step_deg - 360
    res.measure('carrier phase step a one-G-clock slip would give', round(step_deg, 2), 'deg')
    if abs(step_deg) < 4 * 2.0:
        res.note('--freq gives a slip step of only %.1f deg: choose f near (k + 1/2) x %.1f MHz' % (step_deg, G))
    board.set_dac_card(args.channel, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, filt(args.adc_filter))
    board.dac_zone(args.channel, [args.freq], args.zone)
    nsamp = 16 * args.len_g
    ei, eq = carrier_env(args.freq, fs_dac, nsamp, 1.0)
    q2.load_envelope(tone['index'], ei, eq)
    f_seen = Q.alias_mhz(args.freq, fs_adc)
    if board.fake:
        board.window.inject([(f_seen, 300.0)])
    pmax = max(args.pulses_per_shot)
    span_g = (pmax - 1) * args.period_g + args.len_g + 64
    pre_g = 32
    delay_g = int(2000 * G / 1000) + 16                              # the onset search (tone_in_capture: 2 us)
    nwords = min(cap['words'], Q.SAFE['max_cap_words'],
                 int(np.ceil((pre_g + span_g + delay_g) * spg / cap['samples_per_word'])) + 8)
    w0, w1 = int(0.25 * args.len_g * spg), int(0.75 * args.len_g * spg)  # the pulse's middle half
    table = {}
    late_any = False
    det = []
    mags = []
    lag = None
    # the loop delay (converters, cables, fridge) from one single-pulse shot first: with several
    # pulses the onset search could lock onto a later one
    for npp in [1] + list(args.pulses_per_shot):
        calib = lag is None
        pl = [dict(t=k * args.period_g, freq=0, gain=gain, env=0, dur=nsamp) for k in range(npp)]
        tb, b = drv.compile_pulses(pl, reps=1, length=(npp - 1) * args.period_g + args.len_g + 2)
        q2.load_tables(tone['index'], tb)
        rows = []
        for s in range(args.starts):
            if not args.no_time_zero:
                q2.time_zero()
            q2.clear_flags()
            t = board.ahead(12, 'shot start')
            q2.start_at(tone['index'], b, t)
            q2.capture_arm(cap['index'], t - pre_g, nwords)
            board.check_ahead(t - pre_g, 'the capture start')
            x, t0 = q2.capture_read(cap['index'], nwords)
            x = np.asarray(x, dtype=float)
            if board.fake:
                # a model of the shot for the dry run: each pulse's carrier from its own start (no slip),
                # 200 samples of loop delay, noise
                rng = np.random.default_rng(1000 * npp + s)
                x = rng.normal(0, 30.0, len(x))
                for k in range(npp):
                    n0 = (t + k * args.period_g - t0) * spg + 200
                    if args.dry_slip and s % 4 == 1 and k % 2 == 1 and not calib:
                        n0 += spg
                    nn = np.arange(args.len_g * spg)
                    x[n0:n0 + len(nn)] += 300.0 * np.cos(2 * np.pi * f_seen / fs_adc * nn)
            if calib:
                r = Q.tone_in_capture(x, fs_adc, f_seen, nsamp * spg // 16, (t - t0) * spg)
                det.append(r)
                lag = r['at'] - (t - t0) * spg
                res.measure('loop delay (start time to onset)', round(lag / fs_adc * 1000, 1), 'ns')
                break
            ph, mg = [], []
            for k in range(npp):
                n0 = (t + k * args.period_g - t0) * spg + lag
                seg = x[n0 + w0:n0 + w1]
                n = np.arange(w0, w1)                                   # sample index from the pulse's start
                z = np.mean(seg * np.exp(-2j * np.pi * f_seen / fs_adc * n))
                ph.append(float(np.angle(z)))
                mg.append(float(abs(z)))
            rows.append(ph)
            mags.append(mg)
            if not board.fake:
                late_any |= bool(q2.player(tone['index']).snapshot()['late'])
        if not calib:
            table[npp] = np.array(rows)
    allph = np.concatenate([v.ravel() for v in table.values()])
    ref = circ_mean(allph)                                              # one reference for the whole run
    # the tolerance from the measured SNR: a pulse's phase is the angle of the mean of Nw demodulated
    # samples; with the noise sigma (complex rms per sample, the calibration shot before its onset)
    # its standard deviation is sigma / (sqrt(2 Nw) |z|) radians
    nw = w1 - w0
    zm = float(np.median(np.concatenate([np.ravel(m) for m in mags]))) if mags else 0.0
    sig = det[0]['sigma'] if det else float('nan')
    sd_deg = math.degrees(sig / (math.sqrt(2 * nw) * zm)) if zm > 0 else float('inf')
    tol = args.tol_deg if args.tol_deg is not None else max(2.0, TOL_SIGMA * sd_deg)
    res.measure('per-pulse phase noise from the SNR (noise sigma %.2f LSB, %d samples, |z| %.2f LSB)'
                % (sig, nw, zm), round(sd_deg, 2), 'deg')
    res.measure('tolerance (%s)' % ('--tol-deg' if args.tol_deg is not None else '%g x the phase noise, at least 2 deg'
                                     % TOL_SIGMA), round(tol, 2), 'deg')
    res.check('the SNR separates a slip: tolerance below half the slip step', tol < abs(step_deg) / 2,
              round(tol, 2), '< %.1f' % (abs(step_deg) / 2), 'deg')
    worst, lines = 0.0, []
    for npp, A in table.items():
        dev = np.degrees(wrap(A - ref))                                 # starts x pulses
        res.store('phase_dev_deg_%dpp' % npp, dev)
        worst = max(worst, float(np.max(np.abs(dev))))
        spread = float(np.std(dev))
        # clusters: pulses nearer the slip step than 0
        nslip = int(np.sum(np.abs(wrap(np.radians(dev - step_deg))) < np.abs(np.radians(dev))))
        lines.append('%d pulse(s) per shot: %d starts, spread %.2f deg, largest %.2f deg, %d of %d pulses at the slip step'
                     % (npp, len(A), spread, float(np.max(np.abs(dev))), nslip, A.size))
        res.check('%d pulse(s) per shot: every pulse of every start within %.1f deg of the run mean' % (npp, tol),
                  bool(np.all(np.abs(dev) <= tol)), round(float(np.max(np.abs(dev))), 2), '<= %.1f' % tol, 'deg')
        res.check('%d pulse(s) per shot: no pulse nearer the slip step than 0' % npp, nslip == 0, nslip, 0)
    for ln in lines:
        print('  ' + ln)
    res.measure('summary', lines)
    res.check('tone detected in the single-pulse calibration shot', all(r['detected'] for r in det),
              [round(r['n_sigma'], 1) for r in det], '>= %g' % Q.DETECT_SIGMA)
    if not board.fake:
        res.check('player: no late flag', not late_any, late_any, False)
    fl = q2.flags()
    res.check('channel clip flag clear', not fl.get('clip%d' % args.channel, False), fl, 'clear')
    res.measure('verdict', 'one cluster in every start' if worst <= tol else
                'deviations up to %.1f deg (slip step %.1f deg): look at the stored table' % (worst, step_deg))


if __name__ == '__main__':
    sys.exit(Q.main('q2t08_startslip', __doc__, add_args, body))
