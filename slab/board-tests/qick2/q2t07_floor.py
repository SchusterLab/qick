#!/usr/bin/env python3
"""Q2T07 small-gain output floor and zero-crossing diagnostics on a QICK II image.

Background: slab/notes/qick2-dac-floor.md (this image family) and slab/notes/dac-zero-crossing.md
(the stock firmware campaign, its hypotheses). A tone is played at gains from 0 and 1 LSB up on a
log grid of both signs and read back coherently by the readout's window and the averager (rows =
gain index, all rows interleaved round robin, so drifts spread over the rows). The fit per setting:

    A(g) = k g + s k sign(g) + c          (complex; g the gain word, s the step in codes)

s is the sign-dependent step that a mid-scale DAC defect predicts (in phase with the tone, the
same for both signs of g); c is anything that does not follow the tone (leakage, ADC-side, the
receiver), measured directly by the gain-0 row and the "held" row (no start at all). s is given
in codes of the 16-bit word and in fractions of full scale, with its standard error from
--batches independent repetitions.

Parts (--parts, default "transfer"):
  transfer  the curve once, at --freq, tone phase 0
  phase     the curve at tone phase 0, 90, 180, 270 deg (a DAC step follows the phase; leakage not)
  freq      the curve at every --freqs (an fs/4 or fs/8 carrier lands on code 0 every half cycle)
  zone      Nyquist zone 1 and 2 (NRZ and mix-mode)
  decoder   RF-DAC decoder max SNR and max linearity (qick.qick2.rfdc_dac)
  dsa       two ADC step-attenuator settings (--dsa-list): a DAC floor scales with the signal, an
            ADC-side floor does not
  options   with the image's DAC output options (channels[].output_options): DC offset (0, small,
            FS/4), dither (white, high-pass), round14
  raw       raw-code square waves (output options): the step between code pairs at mid-scale and
            elsewhere, read from the raw capture's spectrum at the square wave's fundamental;
            the low two bits (0/1, 0/2, 0/3, 0/4 codes: what the RF-DAC does with them)
  dc        the bias channel (DC Out card): slow ramps through zero both ways, small steps around 0
            and around other carries, long holds; read back by --dc-source (capture NAME through a
            DC In card, or "external": the script plays and logs the schedule for an instrument)
How the measurement cannot make a floor of its own:
  - the previous shot: --period-us long against the line's ring-down; the gain-0 and held rows are
    measured interleaved with the others, so a tail of a strong row would show in them;
  - readout pulse and window: the tone under test is the only tone playing (the channel's other
    tones are held: gain 0 and no start), and the window lies inside its pulse (--woff-ns);
  - another tone at the same frequency: none is started (one tone at that frequency);
  - the ADC side: the gain-0 / held rows give the receiver's own output at that frequency; the dsa
    part changes the ADC level by a known step: a DAC-side s keeps its ratio to k.
"""
import math
import os
import sys
import time

import numpy as np

import q2_harness as Q
from q2t01_tone import filt

PARTS = ('transfer', 'phase', 'freq', 'zone', 'decoder', 'dsa', 'options', 'raw', 'dc')


def add_args(p):
    p.add_argument('--parts', default='transfer', help='comma list of: ' + ', '.join(PARTS) + ' (or "all")')
    p.add_argument('--program', default=None, help='default: s3_sweep.hex in the image directory')
    p.add_argument('--tone', default=None, help='tone under test (default: the first tone of channel 0)')
    p.add_argument('--freq', type=float, default=None, help='tone frequency, MHz (RF; any zone)')
    p.add_argument('--freqs', type=float, nargs='+', default=None, help='freq part: frequencies, MHz')
    p.add_argument('--gmax', type=int, default=256, help='largest gain word of the log grid')
    p.add_argument('--per-decade', type=int, default=6, help='grid points per decade of gain')
    p.add_argument('--shots', type=int, default=1)
    p.add_argument('--reps', type=int, default=200, help='round-robin repetitions per batch')
    p.add_argument('--batches', type=int, default=4, help='independent repetitions (standard errors)')
    p.add_argument('--read-us', type=float, default=6.0, help="pulse length (at most the tone's envelope memory: 7.6 us for a 4096-word generator at N = 35)")
    p.add_argument('--woff-ns', type=float, default=500.0, help='window start after the pulse start')
    p.add_argument('--window-ns', type=float, default=5000.0)
    p.add_argument('--presum', type=int, default=16)
    p.add_argument('--period-us', type=float, default=50.0)
    p.add_argument('--held', type=int, default=200, help='held-row windows (Python-timed, no start)')
    p.add_argument('--dac-att', type=float, nargs=2, default=[15.0, 15.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=10.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dsa-list', type=float, nargs=2, default=[0.0, 6.0])
    p.add_argument('--offsets', type=int, nargs='+', default=[0, 64, 8192], help='options part: DC offsets, codes')
    p.add_argument('--dither', type=int, nargs='+', default=[4, 8], help='options part: dither K (+-2^K codes)')
    p.add_argument('--sq-half', type=int, default=8, help='raw part: square-wave half period, DAC samples')
    p.add_argument('--dc-source', default='external', help='dc part: "external" or a capture name')
    p.add_argument('--dc-hold-ms', type=float, default=200.0, help='dc part: hold per level')


def grid(gmax, per_decade):
    """0, then +-g on a log grid from 1 to gmax (integers, no repeats)."""
    n = int(math.ceil(math.log10(gmax) * per_decade)) + 1
    g = sorted({int(round(10 ** (i / per_decade))) for i in range(n)} | {1, 2, 3, 4})
    g = [x for x in g if 1 <= x <= gmax]
    return [0] + g + [-x for x in g]


def fit(gs, A, Aerr=None):
    """A(g) = k g + s k sign(g) + c: least squares in (k, ks, c); returns k, s (codes), c."""
    g = np.asarray(gs, dtype=float)
    M = np.stack([g, np.sign(g), np.ones_like(g)], axis=1)
    sol, *_ = np.linalg.lstsq(M.astype(complex), np.asarray(A, dtype=complex), rcond=None)
    k, ks, c = sol
    return k, ks / k if k != 0 else np.nan, c


def verdict_s(s, se, fs=32768.0):
    """One line: is there a sign-dependent step, in phase with the tone?"""
    if not np.isfinite(se) or se == 0:
        return 'step %+.2f codes (no error estimate)' % s.real
    z = s.real / se
    return ('step %+.2f +- %.2f codes (%.1e of full scale): %s' %
            (s.real, se, s.real / fs, 'present (> 3 sigma)' if abs(z) > 3 else 'not seen (< 3 sigma)'))


class Floor:
    def __init__(self, board, args, res):
        from qick.qick2 import sweep as SW, top
        self.b, self.a, self.res = board, args, res
        self.q2, self.d = board.q2, board.desc
        d = self.d
        if d.get('conductor') is None or not d.get('averagers'):
            raise Q.Skip('this image has no averager (readouts[].averager) or no conductor')
        ch = d['channels'][0]
        self.ch = ch
        tn = args.tone
        self.tone = d['tones'][ch['tones'][0]] if tn is None else self.q2.tone(int(tn) if str(tn).isdigit() else tn)
        if self.tone.get('multi'):
            raise Q.Abort('tone %s is a multi-tone block: pick a single tone (--tone)' % self.tone['name'])
        others = [d['tones'][i] for i in ch['tones'] if i != self.tone['index']]
        self.other = next((t for t in others if not t.get('multi')), others[0] if others else self.tone)
        self.av = d['averagers'][0]
        self.ro = d['readouts'][self.av['readout']]
        prog = args.program or os.path.join(args.image_dir, 's3_sweep.hex')
        if not os.path.exists(prog):
            raise Q.Abort('%s not found: deliver the image with q2.py deliver (or --add-programs)' % prog)
        self.words = top.read_hex(prog)
        self.SW = SW
        self.gpn = d['clocks']['G_MHz'] / 1000.0
        if board.fake:
            from qick.qick2 import rfdc_dac
            self.rf = rfdc_dac.FakeRF()
        else:
            self.rf = board.soc.rf
        self.gs = grid(args.gmax, args.per_decade)
        res.measure('gain grid (words)', self.gs)
        board.set_dac_card(ch['index'], args.dac_att[0], args.dac_att[1], filt(args.dac_filter))
        board.set_ro_card(self.ro['index'], args.adc_att, filt(args.adc_filter))

    # ------------------------------------------------------------- one curve
    def curve(self, label, freq, phase_deg=0.0, zone=None):
        a, q2 = self.a, self.q2
        self.b.dac_zone(self.ch['index'], [freq], zone if zone is not None else a.zone)
        kg, kr, f_played = q2.matched_freq_words(freq)
        # the tone under test is the sweep's "readout" tone (its gain is the row); the channel's
        # other tone is the sweep's "drive" tone at gain 0 (never started)
        sw = self.SW.Sweep(q2, self.other['index'], self.tone['index'], self.ro['index'], self.av['name'])
        nr, a.woff_ns, a.window_ns = Q.fit_readout(self.b, self.tone['index'], a.read_us * 1000, a.woff_ns,
                                                   a.window_ns, self.res)
        ph = math.radians(phase_deg)
        env = np.full(nr, 32767 * complex(round(math.cos(ph), 12), round(math.sin(ph), 12)))
        sw.load('readout_gain', 0, kg, 32, nr, ro_env=env)
        fs_adc = self.d['clocks']['adc_fs_MSps']
        nclk = int(round(a.window_ns * fs_adc / 1000.0)) // 8
        nbins = max(1, nclk // a.presum)
        nsamp = 8 * nbins * a.presum
        period = 2 * (int(round(a.period_us * 1000 * self.gpn)) // 2)
        woff = 2 * (int(round(a.woff_ns * self.gpn)) // 2)
        vals = list(self.gs)
        per_batch = []
        for bi in range(a.batches):
            try:
                sw.configure('readout_gain', vals, nsamp, kr, shots=a.shots, reps=a.reps, period=period, woff=woff,
                             gap=4, dgain=0, dlen=32, rgain=0, nbins=nbins, presum=a.presum)
            except ValueError as e:
                raise Q.Abort(str(e))
            q2.clear_flags()
            st = sw.run(self.words)
            if self.b.fake:
                for sh in sw.plan(0):
                    q2.ro_avg_window(self.ro['index'], sh['template'], 1000, sh['row'])
                st['mark'] = len(vals) * a.shots * a.reps
            cnt, mean, rows = sw.read()
            n = len(vals) * a.shots * a.reps
            self.res.check('%s batch %d: shots and per-row counts' % (label, bi),
                           st['mark'] == n and (cnt == a.shots * a.reps).all(), [st['mark'], cnt.tolist()], n)
            A = np.array([np.mean(m) for m in mean]) / max(1, nsamp)       # per ADC sample
            if self.b.fake:                                                  # a model tone for the dry run
                rng = np.random.default_rng(bi)
                k = 0.02 + 0.01j                                             # a step of 0.4 codes
                A = k * (np.array(vals) + 0.4 * np.sign(vals)) + rng.normal(0, 0.003, len(vals)) \
                    + 1j * rng.normal(0, 0.003, len(vals))
            per_batch.append(A)
        fl = q2.flags()
        self.res.check('%s: system flags clear' % label, not any(fl.values()), fl, 'all False')
        B = np.array(per_batch)
        Am = B.mean(axis=0)
        k, s, c = fit(vals, Am)
        ss = [fit(vals, x)[1] for x in B]
        se = float(np.std(np.real(ss), ddof=1) / math.sqrt(len(ss))) if len(ss) > 1 else float('nan')
        i0 = vals.index(0)
        out = dict(label=label, freq=f_played, phase=phase_deg, k=k, s=s, s_err=se, c=c, A0=Am[i0],
                   A=Am, batches=B)
        self.res.store('%s_A' % label, Am)
        self.res.measure('%s fit' % label, dict(k=[k.real, k.imag], s_codes=[s.real, s.imag], s_err=se,
                                               c=[c.real, c.imag], gain0=[Am[i0].real, Am[i0].imag]))
        print('  %-28s k %.4g, %s; quadrature %+.2f; c %.3g' % (label, abs(k), verdict_s(s, se), s.imag, abs(c)))
        return out

    def held(self, label='held'):
        """Windows with nothing started: the receiver's own output at the window's frequency."""
        q2, a = self.q2, self.a
        if a.held <= 0:
            return None
        # board.ahead() is already a system time (now + lead). Until 2026-12-05 this added q2.time()
        # to it: windows at twice the current time, which held the readout's window queue for as
        # long again, and every averaged window after them was dropped (ro0 set) -- on BF1 the first
        # option rows, which looked like a fault of dac_options.
        ro_i = self.ro['index']
        z = []
        t = 0
        for _ in range(a.held):
            t = self.b.ahead(2, 'held window')
            q2.ro_window(ro_i, 1, t, tag=0x8000)
            z += [x['I'] + 1j * x['Q'] for x in q2.ro_results(ro_i)]
        t_end = t + int(round((a.window_ns / 1000.0 + 50) * self.gpn * 1000))   # the last window, plus 50 us
        t0 = time.time()
        while len(z) < a.held and q2.time() < t_end + int(self.gpn * 1e6) and time.time() - t0 < 2:
            z += [x['I'] + 1j * x['Q'] for x in q2.ro_results(ro_i)]
        z = np.array(z)
        m = complex(z.mean()) if len(z) else complex('nan')
        self.res.check('%s: every window returned' % label, len(z) == a.held, len(z), a.held)
        self.res.measure('%s: windows, mean I+jQ' % label, [len(z), [m.real, m.imag]])
        return m

    # ------------------------------------------------------------- parts
    def run(self, parts):
        a, outs = self.a, {}
        f0 = a.freq
        if 'transfer' in parts:
            outs['transfer'] = [self.curve('transfer', f0)]
            self.held()
        if 'phase' in parts:
            outs['phase'] = [self.curve('phase%d' % p, f0, p) for p in (0, 90, 180, 270)]
        if 'freq' in parts:
            fs = self.d['clocks']['dac_fs_MSps']
            fl = a.freqs or [fs / 4, fs / 8, f0]
            outs['freq'] = [self.curve('freq%.3f' % f, f) for f in fl]
        if 'zone' in parts:
            outs['zone'] = [self.curve('zone%d' % z, f0, zone=z) for z in (1, 2)]
        if 'decoder' in parts:
            from qick.qick2 import rfdc_dac
            dac = self.ch['dac']
            self.res.measure('RF-DAC %s settings before' % dac, rfdc_dac.read(self.rf, dac))
            outs['decoder'] = []
            for m in ('snr', 'linearity'):
                rfdc_dac.set_decoder(self.rf, dac, m)
                outs['decoder'].append(self.curve('decoder_%s' % m, f0))
            rfdc_dac.set_decoder(self.rf, dac, 'snr')
        if 'dsa' in parts:
            outs['dsa'] = []
            for db in a.dsa_list:
                if not self.b.fake:
                    self.b.soc.set_adc_attenuator(self.ro['adc'], db)
                outs['dsa'].append(self.curve('dsa%.0f' % db, f0))
        if 'options' in parts:
            outs['options'] = self.options(f0)
        if 'raw' in parts:
            outs['raw'] = self.raw()
        if 'dc' in parts:
            outs['dc'] = self.dc()
        return outs

    def _need_options(self, ch):
        if not self.q2.has_dac_options(ch):
            self.res.note('channel %s has no DAC output options in this image: part skipped (build U has them)'
                          % self.d['channels'][ch]['name'])
            return False
        return True

    def options(self, f0):
        ch = self.ch['index']
        if not self._need_options(ch):
            return None
        out = []
        try:
            for off in self.a.offsets:
                self.q2.dac_options(ch, offset=off)
                out.append(self.curve('offset%d' % off, f0))
            for k in self.a.dither:
                for shape in ('white', 'highpass'):
                    self.q2.dac_options(ch, dither=k, shape=shape)
                    out.append(self.curve('dither%d_%s' % (k, shape), f0))
            self.q2.dac_options(ch, round14=True)
            out.append(self.curve('round14', f0))
        finally:
            self.q2.dac_options(ch)
        return out

    def raw(self):
        """Square waves of code pairs; the fundamental's amplitude from the raw capture, per pair,
        relative to the pair's nominal step."""
        ch = self.ch['index']
        if not self._need_options(ch):
            return None
        caps = self.d['captures']
        if not caps:
            self.res.note('no capture in this image: raw part skipped')
            return None
        cap = caps[0]
        fs_dac, fs_adc = self.d['clocks']['dac_fs_MSps'], self.d['clocks']['adc_fs_MSps']
        f_sq = fs_dac / (2 * self.a.sq_half)
        f_al = Q.alias_mhz(f_sq, fs_adc)
        pairs = [(-4, 0), (0, 4), (-8, 4), (-4, 8), (-64, 60), (-68, 64),       # mid-scale and around it
                 (8188, 8192), (8192, 8196), (16380, 16384), (-16388, -16384),  # FS/4, FS/2 carries
                 (0, 1), (0, 2), (0, 3), (0, 4), (-1, 0), (-2, 0), (-3, 0)]      # the two low bits
        out = []
        try:
            for A, B in pairs:
                self.q2.dac_options(ch, mode='square', codes=(A, B), half=self.a.sq_half)
                t = self.b.ahead(4, 'capture')            # a system time already (not + time())
                self.q2.capture_arm(cap['name'], t)
                x, t0 = self.q2.capture_read(cap['name'])
                x = np.asarray(x, dtype=float)
                n = np.arange(len(x))
                amp = 2 * abs(np.mean(x * np.exp(-2j * np.pi * f_al / fs_adc * n)))
                out.append(dict(codes=(A, B), step=B - A, amp=amp))
        finally:
            self.q2.dac_options(ch)
        ref = [o['amp'] / o['step'] for o in out if abs(o['step']) == 4 and o['codes'][0] not in (-4, 0)] or \
              [o['amp'] / o['step'] for o in out if o['step'] == 4]
        unit = float(np.median(ref)) if ref else 1.0
        for o in out:
            o['dac_steps'] = o['amp'] / unit / 4.0
        self.res.measure('raw square-wave fundamentals: codes, measured and nominal step (RF-DAC steps of 4 codes, scaled to the 4-code steps away from mid-scale)',
                         [(o['codes'], round(o['dac_steps'], 4), (o['codes'][1] - o['codes'][0]) / 4.0) for o in out])
        # a mid-scale defect: the pairs that straddle 0 differ from equal steps elsewhere (nominal last)
        lowbits = {o['codes']: o['dac_steps'] for o in out if o['codes'][0] in (0, -1, -2, -3) and abs(o['step']) < 4}
        self.res.measure('two low bits: steps seen for 1, 2, 3 codes (0: dropped; 0.25, 0.5, 0.75: used; 0, 1, 1: rounded)',
                         lowbits)
        return out

    def dc(self):
        """The bias channel: ramps through zero both ways, small steps around 0 and other carries,
        holds. Readback: a capture through a DC In card, or an external instrument (schedule logged)."""
        dcs = [c for c in self.d['channels'] if c.get('rf_board') and c['rf_board']['card'] == 'dc_out']
        if not dcs:
            self.res.note('no channel on a DC Out card: dc part skipped')
            return None
        ch = dcs[0]['index']
        if not self._need_options(ch):
            return None
        src = self.a.dc_source
        hold = self.a.dc_hold_ms / 1000.0
        g = self.d['clocks']['G_MHz'] * 1e6
        sched = []

        def play(name, **st):
            self.q2.dac_options(ch, **st)
            sched.append(dict(name=name, t_host=time.time(), settings=st))
            if not self.b.fake:
                time.sleep(hold)

        try:
            for a_, b_ in ((-64, 64), (64, -64)):
                # 1 code per 2^14 G clocks (~30 us): a slow ramp through mid-scale, then held
                play('ramp %d -> %d' % (a_, b_), mode='ramp', codes=(a_, b_), step=1, clocks=1 << 14)
            for base in (0, 4096, 8192, 16384, -16384):
                for dv in (-8, -4, -2, -1, 0, 1, 2, 4, 8):
                    play('level %d' % (base + dv), mode='const', codes=(base + dv, 0))
            play('triangle +-256', mode='ramp', codes=(-256, 256), step=1, clocks=64, bounce=True)
            play('sign flip square +-4, 2^12 G half period', mode='square', codes=(-4, 4), half=16 << 12)
        finally:
            self.q2.dac_options(ch)
        self.res.measure('dc schedule (host times; source %s)' % src,
                         [(s['name'], round(s['t_host'] - sched[0]['t_host'], 3)) for s in sched])
        if src != 'external':
            self.res.note('dc readback from capture %s: needs a DC In card on its ADC (none in the BF1 images)' % src)
        return sched


def body(board, args, res):
    parts = PARTS if args.parts == 'all' else tuple(p.strip() for p in args.parts.split(','))
    bad = [p for p in parts if p not in PARTS]
    if bad:
        raise Q.Abort('unknown part(s) %s: %s' % (bad, ', '.join(PARTS)))
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (MHz)')
        args.freq = 1500.0
    fl = Floor(board, args, res)
    t0 = time.time()
    outs = fl.run(parts)
    res.measure('seconds', round(time.time() - t0, 1), 's')
    # verdicts
    lines = []
    tr = (outs.get('transfer') or [None])[0]
    if tr:
        lines.append('sign-dependent step at %.1f MHz: %s' % (tr['freq'], verdict_s(tr['s'], tr['s_err'])))
    if outs.get('phase'):
        s = [o['s'].real for o in outs['phase']]
        lines.append('step against tone phase 0/90/180/270: %s codes (a DAC step: the same; leakage: varies)'
                     % ', '.join('%+.2f' % v for v in s))
    for key, what in (('freq', 'frequency'), ('zone', 'zone'), ('decoder', 'decoder'), ('dsa', 'ADC attenuation'),
                      ('options', 'option')):
        if outs.get(key):
            lines.append('step per %s: %s' % (what, '; '.join('%s %+.2f' % (o['label'], o['s'].real)
                                                               for o in outs[key])))
    for ln in lines:
        print('  VERDICT ' + ln)
    res.measure('verdicts', lines)


if __name__ == '__main__':
    sys.exit(Q.main('q2t07_floor', __doc__, add_args, body))
