#!/usr/bin/env python3
"""Q2T10 readout phase: the same within a load, across runs, after tile restarts and across loads.

Plays one tone (default: the readout tone) as a continuous train and takes --repeats raw captures
of it, each starting --settle-us after the train's start, --spacing-s apart. Each capture is
demodulated in software exactly as a readout window does it: LO phase = (readout word x absolute
ADC sample index) mod 2^32, with the readout word matched to the generator word
(Qick2Core.ro_word_for). Generator and readout both take their phase from absolute time, so the
phase measured this way changes only if a converter's latency (or the analog path) changes; the
start time, time zero and capture position do not enter (slab/notes/qick2-phase.md).

Groups, in this order (each --repeats captures):
  load 0             the image as found (--load auto attaches to it when the board server loaded it)
  zone toggle        (--zone-toggle) the DAC's Nyquist zone set to the other zone and back
  tile restart       (--restart-tiles) StartUp of the channel's RF-DAC tile and the capture's RF-ADC tile
  load 1 .. K        (--reloads K) the bitstream downloaded again in this process, then measured
Across runs: --ref RESULT.json (an earlier q2t10 result at the same frequency) compares this run's
load-0 phase with that run's.

Checks: every capture detects the tone (>= DETECT_SIGMA standard errors, so its phase means
something); within each group the phases agree within --tol-deg (the phase is stationary within
a state). Across groups and against --ref the differences are measured and, with
--require-reproducible (for an image with multi-tile sync), checked against --tol-deg; without
it they are reported only. For scale the result gives the phase one DAC sample (and one ADC
sample) of converter latency makes at this frequency, 360 f / fs mod 360.

Cold-sample limits as q2t01 (amplitude <= q2_harness.SAFE max_gain unless --max-amp). Dry run:
the simulated tone keeps its phase within a load and takes a new random one at every reload.
An image with tile sync ([clocks] tile_sync) is synced after every load and after the tile restart; the
latencies are in the result. Its dry run takes the phase from the simulated converters' latencies.
"""
import json
import sys
import time

import numpy as np

import q2_harness as Q
from q2t01_tone import filt, load_tone


def add_args(p):
    p.add_argument('--channel', type=int, default=None,
                   help='channel index (default: the channel of a tone named readout/ro, else 0)')
    p.add_argument('--tone', default=None, help="tone name or index (default: the channel's last tone)")
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--freq', type=float, default=None, help='tone frequency, MHz, any Nyquist zone (required on a board)')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='amplitude, fraction of full scale (default %(default)s)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2], help='DAC Nyquist zone (default from --freq)')
    p.add_argument('--words', type=int, default=1024, help='capture words (8 ADC samples each) per phase measurement')
    p.add_argument('--settle-us', type=float, default=2.0,
                   help='capture starts this long after the train starts (past the path delay)')
    p.add_argument('--repeats', type=int, default=8, help='captures per group')
    p.add_argument('--spacing-s', type=float, default=0.2, help='wait between captures')
    p.add_argument('--zone-toggle', action='store_true', help='group: Nyquist zone to the other zone and back')
    p.add_argument('--restart-tiles', action='store_true', help="group: restart the channel's DAC tile and the capture's ADC tile")
    p.add_argument('--reloads', type=int, default=0, help='groups: download the bitstream again this many times')
    p.add_argument('--ref', default=None, help='an earlier q2t10 result JSON: compare load-0 phases across runs')
    p.add_argument('--tol-deg', type=float, default=3.0, help='phase agreement within a group (and across, if required)')
    p.add_argument('--require-reproducible', action='store_true',
                   help='also check the phase across groups and against --ref within --tol-deg (multi-tile sync images)')


def wrap(d):
    return (np.asarray(d, dtype=float) + 180.0) % 360.0 - 180.0


def circ_mean(deg):
    return float(np.degrees(np.angle(np.mean(np.exp(1j * np.radians(deg))))))


def abs_phase(x, t0, ro_word, spg):
    """Phase (deg), amplitude (LSB) and the phase's standard error (deg) of a tone in capture x
    whose sample 0 is at system time t0, demodulated with readout word ro_word against absolute
    time: ADC sample n of the capture is absolute sample spg t0 + n, and the LO phase there is
    (ro_word x that index) mod 2^32 turns (as q2_ro computes it)."""
    x = np.asarray(x, dtype=float)
    n = np.uint64(spg * int(t0)) + np.arange(len(x), dtype=np.uint64)
    m = np.uint64(0xFFFFFFFF)
    th = 2 * np.pi * (((n & m) * np.uint64(ro_word)) & m).astype(float) / 2 ** 32   # uint64 wraps mod 2^64
    xc = x - x.mean()
    z = np.mean(xc * np.exp(-1j * th))
    resid = xc - 2 * np.real(z * np.exp(1j * th))
    se = float(np.std(resid) / np.sqrt(2 * len(x)) / max(abs(z), 1e-12))
    return float(np.degrees(np.angle(z))), float(2 * abs(z)), float(np.degrees(se))


def default_channel(d):
    for ch in d['channels']:
        for ti in ch['tones']:
            t = next(t for t in d['tones'] if t['index'] == ti)
            if t['name'] in ('readout', 'ro'):
                return ch['index']
    return 0


def body(board, args, res):
    q2, d = board.q2, board.desc
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (the tone frequency in MHz)')
        args.freq = 1000.0
    if args.channel is None:
        args.channel = default_channel(d)
    ch = d['channels'][args.channel]
    tone = args.tone if args.tone is not None else ch['tones'][-1]
    tone = q2.tone(int(tone) if str(tone).isdigit() else tone)['index']
    if q2.tone(tone).get('multi'):
        raise Q.Abort('tone %s is a multi-tone block: give a plain generator tone (--tone)' % q2.tone(tone)['name'])
    cap = d['captures'][args.capture]
    ck = d['clocks']
    g, fs_dac, fs_adc = ck['G_MHz'], ck['dac_fs_MSps'], ck['adc_fs_MSps']
    spg = int(round(fs_adc / g))
    if abs(spg - fs_adc / g) > 1e-9:
        raise Q.Abort('ADC samples per G clock %.6f is not an integer' % (fs_adc / g))
    if not 1 <= args.words <= min(cap['words'], Q.SAFE['max_cap_words']):
        raise Q.Abort('--words 1 .. %d' % min(cap['words'], Q.SAFE['max_cap_words']))
    gw = q2.freq_word(args.freq)
    rw = q2.ro_word_for(gw)
    f_played = gw * fs_dac / 2 ** 32
    deg_per_dac_sample = (360.0 * f_played / fs_dac) % 360.0
    res.measure('tone', q2.tone(tone)['name'])
    res.measure('frequency played (generator word 0x%08X, readout word 0x%08X)' % (gw, rw), round(f_played, 6), 'MHz')
    res.measure('phase per DAC sample of latency at this frequency', round(deg_per_dac_sample, 2), 'deg')
    res.measure('phase per ADC sample of latency at this frequency', round((360.0 * f_played / fs_adc) % 360.0, 2), 'deg')
    cap_us = args.words * cap['samples_per_word'] / fs_adc
    npulse = int(np.ceil((args.settle_us + cap_us + 0.5) * fs_dac / 1024))
    if npulse > 4 * Q.MAX_PULSES:
        raise Q.Abort('the train for --settle-us %.1f and --words %d needs %d pulses: shorten either' %
                      (args.settle_us, args.words, npulse))
    settle_g = int(round(args.settle_us * g))
    rng = np.random.default_rng(10)

    def fake_path():
        """Dry run with tile sync: the phase that the simulated converters' present latencies give."""
        dly = board.sync.conv.delay
        n = dly['dac', int(ch['dac'][0])] / fs_dac + dly['adc', int(cap['adc'][0])] / fs_adc
        board.window.inject([(f_played, 300.0, float(wrap(20.0 - 360.0 * f_played * n)))])

    def setup(load_no):
        board.set_dac_card(args.channel, args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
        board.set_adc_card(args.capture, args.adc_att, filt(args.adc_filter))
        z = board.dac_zone(args.channel, [args.freq], args.zone)
        if board.fake and board.sync:
            fake_path()
        elif board.fake:   # a fixed latency per load: a phase that stays until the next load
            board.window.inject([(f_played, 300.0, float(rng.uniform(-180, 180)))])
        return z

    def measure(group):
        out = []
        for i in range(args.repeats):
            b = load_tone(board, tone, args.freq, args.amp, npulse)
            t = board.ahead(16, 'tone start')
            q2.start_at(tone, b, t)
            q2.capture_arm(cap['index'], t + settle_g, args.words)
            board.check_ahead(t, 'the tone start')
            x, t0 = q2.capture_read(cap['index'], args.words)
            ph, amp, se = abs_phase(x, t0, rw, spg)
            out.append(dict(group=group, i=i, t=time.time(), phase=ph, amp=amp, se=se,
                            n_sigma=1.0 / max(np.radians(se), 1e-12)))     # |z| over its noise
            if args.spacing_s > 0 and i + 1 < args.repeats:
                time.sleep(args.spacing_s)
        return out

    rows = []
    z = setup(0)
    q2.clear_flags()
    rows += measure('load 0')
    if args.zone_toggle:
        board.set_nyquist(args.channel, 3 - z)
        board.set_nyquist(args.channel, z)
        rows += measure('zone toggle')
    if args.restart_tiles:
        board.restart_tiles(dac_tiles=[int(ch['dac'][0])], adc_tiles=[int(cap['adc'][0])])
        if board.fake and board.sync:
            fake_path()
        res.measure('tiles restarted', {'dac': int(ch['dac'][0]), 'adc': int(cap['adc'][0])})
        rows += measure('tile restart')
    for k in range(1, args.reloads + 1):
        board.reload()
        q2 = board.q2
        setup(k)
        rows += measure('load %d' % k)

    groups = []
    for r in rows:
        if r['group'] not in groups:
            groups.append(r['group'])
    worst_ns = min(r['n_sigma'] for r in rows)
    res.check('every capture detects the tone (>= %g standard errors)' % Q.DETECT_SIGMA, worst_ns >= Q.DETECT_SIGMA,
              round(worst_ns, 1), '>= %g' % Q.DETECT_SIGMA)
    means = {}
    for gname in groups:
        ph = np.array([r['phase'] for r in rows if r['group'] == gname])
        m = circ_mean(ph)
        means[gname] = m
        spread = float(np.max(np.abs(wrap(ph - m))))
        res.measure('%s: phases' % gname, [round(v, 2) for v in ph], 'deg')
        res.measure('%s: mean phase' % gname, round(m, 2), 'deg')
        res.check('%s: phase stationary (largest deviation from the mean)' % gname, spread <= args.tol_deg,
                  round(spread, 2), '<= %g' % args.tol_deg, 'deg')
    base = means['load 0']
    for gname in groups[1:]:
        dd = float(wrap(means[gname] - base))
        res.measure('%s - load 0' % gname, round(dd, 2), 'deg')
        res.check('%s: same phase as load 0' % gname, abs(dd) <= args.tol_deg, round(dd, 2),
                  '|.| <= %g' % args.tol_deg, 'deg', required=args.require_reproducible)
    if args.ref:
        with open(args.ref) as f:
            ref = json.load(f)
        rm = ref['measured']
        rkey = next((k for k in rm if k.startswith('frequency played')), None)
        if rkey is None or abs(rm[rkey]['value'] - f_played) > 1e-6:
            raise Q.Abort('--ref %s was taken at another frequency (%s)' % (args.ref, rm.get(rkey)))
        dd = float(wrap(base - rm['load 0: mean phase']['value']))
        res.measure('load 0 - load 0 of --ref (%s)' % ref.get('started'), round(dd, 2), 'deg')
        res.check('same load-0 phase as the --ref run', abs(dd) <= args.tol_deg, round(dd, 2), '|.| <= %g' % args.tol_deg,
                  'deg', required=args.require_reproducible)
    res.store('phases', np.array([[groups.index(r['group']), r['i'], r['phase'], r['amp'], r['se']] for r in rows]))
    fl = q2.flags()
    res.check('channel clip flag clear', not fl.get('clip%d' % args.channel, False), fl, 'clear')
    res.plot(lambda ax: ([ax.plot([j for j, r in enumerate(rows) if r['group'] == gname],
                                  [r['phase'] for r in rows if r['group'] == gname], 'o', label=gname)
                          for gname in groups], ax.set_xlabel('capture'), ax.set_ylabel('phase (deg)'), ax.legend()))


if __name__ == '__main__':
    sys.exit(Q.main('q2t10_phase', __doc__, add_args, body))
