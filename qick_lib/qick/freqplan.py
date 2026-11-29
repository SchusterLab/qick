"""Frequency planning from a board description: where a generator's images land,
which RF frequencies a readout folds together, and which frequencies to avoid.

Everything works from a ``QickConfig`` (or the plain dict saved from one); no board
is needed. Frequencies are in MHz. The functions are tools to call by hand; nothing
here is used when a program is compiled.

    from qick import QickConfig
    from qick import freqplan as fp
    soccfg = QickConfig('soccfg.json')
    fp.ro_aliases(soccfg, 0, 6950)          # what the ADC folds onto 6950 MHz
    fp.gen_images(soccfg, 0, 6950)          # where the DAC puts copies of 6950 MHz
    fp.check_freq(soccfg, 6950, gen_ch=0, ro_ch=0)   # [] means clean
    print(fp.describe(soccfg, 5000, 8500, gen_ch=0, ro_ch=0))

How far to trust a "clean" verdict
----------------------------------
Exact (arithmetic on the sample rates in the config):
  - ADC aliasing: every RF frequency k fs +- f folds onto the same digital frequency.
  - DAC images at k fs +- f, and their ideal levels: sinc(f/fs) in normal mode
    (Nyquist zone 1), sin(pi f/2fs) sinc(f/2fs) in mix-mode (zone 2). The analog
    output network (balun, board) is not included.
  - Nyquist edges k fs/2, and which DAC images land on the readout's digital
    frequency after ADC aliasing.
  - Locations of the clock harmonics and of the ADC interleaving coincidences.
Estimated (the location is exact, whether it matters is not):
  - Fabric and tProc clock harmonics coupling onto DAC outputs and ADC inputs.
    Their levels depend on the board; many will be invisible. Counted up to
    order ``harm_order`` (5) and frequency ``harm_max`` (3 GHz): there is no
    measurement of which harmonics are visible on our boards, and for an ideal
    square-wave clock the n-th harmonic is 1/n of the fundamental (-14 dB at
    n = 5), so higher orders of the slow clocks are not given equal weight.
    harm_order=0 restores the clock-plan study's rule (every harmonic up to
    harm_max). Fixed clocks (PS, AXI, reference) are not counted.
  - ADC interleaving spurs (PG269: offset spurs at k fs/4, gain/timing spurs at
    +-f + k fs/4 for a 4-way interleaved RF-ADC). Flagged where such a spur lands on
    the tone itself, i.e. f near a multiple of fs/8.
  - The margins: +-50 MHz at Nyquist edges keeps the mirror image >= 100 MHz away,
    which a practical filter rejects by 20-40 dB; +-10 MHz at narrow spurs (a
    readout IF bandwidth or a qubit sweep). Both are choices, not device limits.
  - DAC reach: Nyquist zones 1-2 (PG269: higher zones "typically not used"); the
    IMR datapath bands 0-0.20 fs and 0.30-0.45 fs (plus zone-2 mirrors); the
    interpolation filter passing about 80 % of the generator's DDS band.
Not modelled: harmonic distortion of the DAC/ADC (2f, 3f ...), intermodulation
between tones, the ADC's analog input bandwidth, phase noise, and anything outside
the converters (mixers, amplifiers, filters, the fridge).

The same model, with the same default margins, is used by the clock-plan study
on branch ``lab/clock-plan`` (slab/tools/clock_plan.py); see slab/notes/freqplan.md.

Severities, from worst:
  'error'   - will not work as asked (outside the DDS range or the DAC's IMR band).
  'warning' - exact arithmetic puts something where it hurts: a Nyquist edge, an
              image or alias in the readout band, the DAC in the wrong mode.
  'caution' - an estimated spur sits on the frequency (see above).
  'info'    - worth knowing, not counted as bad by bad_ranges() and describe().
"""
import copy
import math
from fractions import Fraction

SEVERITIES = ('info', 'caution', 'warning', 'error')
_RANK = {s: i for i, s in enumerate(SEVERITIES)}
_EPS = 1e-6

DEFAULTS = dict(
    edge_margin=50.0,   # MHz each side of a Nyquist edge
    spur_margin=10.0,   # MHz each side of a narrow spur or coincidence
    ro_bw=20.0,         # MHz, full width of the readout band (2 x spur_margin by default)
    harm_max=3000.0,    # MHz, highest clock harmonic counted
    harm_order=5,       # highest harmonic order counted per clock (0: no limit)
    ilv=4,              # RF-ADC interleaving factor (4 for the quad-tile ADC; 1 to ignore)
    rf_max=10000.0,     # MHz, highest RF frequency considered for images and aliases
    passband=0.8,       # fraction of +-f_dds/2 passed flat by an interpolating DAC
    estimates=True,     # False: only issues that rest on exact arithmetic
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _r(x):
    return None if x is None else round(float(x), 6)


def fold(f, fs):
    """Digital frequency in [0, fs/2], Nyquist zone (1 = [0, fs/2]) and whether the
    spectrum is inverted (even zones) for a real signal at f sampled at fs."""
    half = fs / 2
    zone = int(math.floor(f / half + 1e-9)) + 1
    r = f % fs
    d = r if r <= half else fs - r
    if abs(d) < 1e-9:
        d = 0.0
    return d, zone, zone % 2 == 0


def _sinc(x):
    return 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)


def dac_response(f, fs, nqz=1):
    """Ideal amplitude response of the RF-DAC at f (relative to DC in normal mode):
    nqz=1 normal (NRZ) mode, |sinc(f/fs)|; nqz=2 mix-mode, |sin(pi f/2fs) sinc(f/2fs)|."""
    if nqz == 1:
        return abs(_sinc(f / fs))
    return abs(math.sin(math.pi * f / (2 * fs)) * _sinc(f / (2 * fs)))


def _db(a):
    return 20 * math.log10(max(a, 1e-10))


def _fs_mult(fr):
    """Fraction of fs as text: 3/2 fs, fs, 2 fs."""
    fr = Fraction(fr).limit_denominator(64)
    if fr == 1:
        return 'fs'
    return '%s fs' % fr


def _grid(step, off, lo, hi):
    """(m, x) with x = off + m*step in [lo, hi]."""
    m0 = int(math.ceil((lo - off) / step - 1e-9))
    m1 = int(math.floor((hi - off) / step + 1e-9))
    return [(m, off + m * step) for m in range(m0, m1 + 1)]


def _cfg(soccfg):
    return soccfg._cfg if hasattr(soccfg, '_cfg') else soccfg


def _gen(soccfg, ch):
    g = soccfg['gens'][ch]
    fs = g['fs']
    interp = g.get('interpolation', 1)
    datapath = None
    try:
        datapath = soccfg['rf']['dacs'][g['dac']].get('datapath')
    except (KeyError, TypeError):
        pass
    return dict(fs=fs, interp=interp, f_dds=g.get('f_dds', fs / interp),
                has_mixer=bool(g.get('has_mixer')), datapath=datapath)


def _ro(soccfg, ch):
    r = soccfg['readouts'][ch]
    return dict(fs=r['fs'])


def clocks(soccfg):
    """Fabric and tProc clocks of the firmware, {MHz: name}."""
    out = {}

    def add(f, name):
        if f:
            k = round(float(f), 6)
            if name not in out.setdefault(k, []):
                out[k].append(name)
    for g in soccfg['gens']:
        add(g.get('f_fabric'), 'generator fabric clock')
    for r in soccfg['readouts']:
        add(r.get('f_fabric'), 'readout fabric clock')
    for t in soccfg['tprocs'][:1]:
        add(t.get('f_time'), 'tProc time clock')
        add(t.get('f_core'), 'tProc core clock')
    return {k: ' / '.join(v) for k, v in sorted(out.items())}


def _scaled(soccfg, factor):
    """Copy of the config with every sample and clock rate that freqplan reads scaled
    by factor (a tile-PLL change of every tile by the same ratio, e.g. N/39)."""
    cfg = copy.deepcopy(_cfg(soccfg))
    for g in cfg['gens']:
        for k in ('fs', 'f_dds', 'f_fabric'):
            if k in g:
                g[k] *= factor
    for r in cfg['readouts']:
        for k in ('fs', 'f_dds', 'f_fabric', 'f_output'):
            if k in r:
                r[k] *= factor
    for t in cfg['tprocs']:
        for k in ('f_time', 'f_core'):
            if k in t:
                t[k] *= factor
    return cfg


# ---------------------------------------------------------------------------
# What a tone does
# ---------------------------------------------------------------------------
def gen_images(soccfg, gen_ch, f, nqz=None, mixer_freq=None, fmax=10000.0):
    """Where the DAC of a generator puts copies of a tone at f, and how strong they are.

    Parameters
    ----------
    nqz : int or None
        DAC Nyquist-zone setting (1 normal mode, 2 mix-mode), as in declare_gen.
        None: the zone of f if it is 1 or 2, otherwise the mode with more output.
    mixer_freq : float or None
        DAC mixer (NCO) frequency for generators with a mixer, reported back with
        the tone's offset from it (``dds_offset``). The images do not depend on it.
    fmax : float
        Highest image frequency listed.

    Returns
    -------
    dict with
        f, fs (DAC), zone (Nyquist zone of f), nqz (setting used), mode,
        gain_db: ideal response at f relative to DC in normal mode (exact),
        f_digital: frequency in [0, fs/2] the DAC is synthesising,
        mixer_freq, dds_offset (when a mixer frequency is given),
        images: list of {f, zone, level_db, kind}, sorted by f.
          kind 'nyquist': k fs +- f, level_db relative to the tone (ideal sinc, exact).
          kind 'interpolation' (interpolating generators): the copies at
          f + j fs/L mod fs (j = 1 .. L-1, L the interpolation), where they fall in
          the tone's own Nyquist zone; the interpolation filter attenuates them
          strongly, so level_db is None (not modelled).
    """
    g = _gen(soccfg, gen_ch)
    fs = g['fs']
    fd, zone, _ = fold(f, fs)
    if nqz is None:
        nqz = zone if zone in (1, 2) else max((1, 2), key=lambda n: dac_response(f, fs, n))
    a0 = dac_response(f, fs, nqz)
    images = []
    seen = set()
    for k in range(0, int((fmax + f) / fs) + 2):
        for x in (abs(k * fs - f), k * fs + f):
            key = round(x, 6)
            if x > fmax or abs(x - f) < _EPS or key in seen:
                continue
            seen.add(key)
            images.append(dict(f=_r(x), zone=fold(x, fs)[1],
                               level_db=round(_db(dac_response(x, fs, nqz)) - _db(a0), 1),
                               kind='nyquist'))
    out = dict(f=_r(f), fs=_r(fs), zone=zone, nqz=nqz,
               mode='normal' if nqz == 1 else 'mix-mode',
               gain_db=round(_db(a0), 2), f_digital=_r(fd))
    if g['has_mixer'] and mixer_freq is not None:
        out['mixer_freq'] = _r(mixer_freq)
        out['dds_offset'] = _r(f - mixer_freq)
    if g['interp'] > 1:
        # interpolation by L leaves copies at f + j fs/L (mod fs), j = 1 .. L-1;
        # listed where they appear in the tone's own Nyquist zone
        base = (zone // 2) * fs
        for j in range(1, g['interp']):
            d = fold(f + j * g['f_dds'], fs)[0]
            x = base + d if zone % 2 else base - d
            if abs(x - f) > _EPS and x <= fmax:
                images.append(dict(f=_r(x), zone=zone, level_db=None, kind='interpolation'))
    out['images'] = sorted(images, key=lambda i: i['f'])
    return out


def ro_aliases(soccfg, ro_ch, f, fmin=0.0, fmax=10000.0, bw=0.0, ilv=4):
    """Every RF frequency the readout's ADC folds onto the same digital frequency as f:
    what an analog filter in front of the ADC must reject.

    Parameters
    ----------
    bw : float
        Width of the readout band around f (MHz). Each alias is returned as the band
        [lo, hi] of that width; 0 gives single frequencies.
    ilv : int
        ADC interleaving factor, for the list of interleaving spurs.

    Returns
    -------
    dict with
        f, fs (ADC), zone, inverted (spectrum flipped: even zone), f_digital in [0, fs/2],
        aliases: list of {f, zone, lo, hi, is_input} in [fmin, fmax] (exact),
        ilv_spurs: digital frequencies of the tone's own interleaving spurs,
          {f_digital, kind ('offset' or 'gain/timing'), on_tone} (locations exact,
          levels unknown; see the module docstring).
    """
    fs = _ro(soccfg, ro_ch)['fs']
    fd, zone, inv = fold(f, fs)
    aliases = []
    seen = set()
    for k in range(int(math.floor((fmin - bw) / fs)) - 1, int(fmax / fs) + 2):
        for x in (k * fs - fd, k * fs + fd):
            key = round(x, 6)
            if key in seen or x + bw / 2 < fmin or x - bw / 2 > fmax or x < -_EPS:
                continue
            seen.add(key)
            aliases.append(dict(f=_r(x), zone=fold(x, fs)[1], lo=_r(x - bw / 2), hi=_r(x + bw / 2),
                                is_input=abs(x - f) < _EPS))
    spurs = {}
    for k in range(1, max(ilv, 1)):
        for x, kind in ((k * fs / ilv, 'offset'), (k * fs / ilv + fd, 'gain/timing'),
                        (k * fs / ilv - fd, 'gain/timing')):
            d = round(fold(x, fs)[0], 6)
            spurs.setdefault(d, kind)
    return dict(f=_r(f), fs=_r(fs), zone=zone, inverted=inv, f_digital=_r(fd),
                aliases=sorted(aliases, key=lambda a: a['f']),
                ilv_spurs=[dict(f_digital=d, kind=k, on_tone=abs(d - fd) < _EPS)
                           for d, k in sorted(spurs.items())])


# ---------------------------------------------------------------------------
# The bad-frequency model: one list of rules over a window of the swept frequency
# ---------------------------------------------------------------------------
def _rule(rules, lo, hi, at, severity, kind, exact, what, short):
    rules.append(dict(lo=lo, hi=hi, at=at, severity=severity, kind=kind, exact=exact, what=what, short=short))


def _points(rules, pts, margin, lo, hi, severity, kind, exact):
    for x, text, short in pts:
        if x + margin >= lo and x - margin <= hi:
            _rule(rules, x - margin, x + margin, x, severity, kind, exact, text, short)
    return rules


def _edges(rules, fs, conv, lo, hi, o):
    m = o['edge_margin']
    pts = []
    for k, x in _grid(fs / 2, 0.0, max(lo - m, 0.0), hi + m):
        if k == 0:
            continue
        pts.append((x, 'the %s Nyquist edge at %.2f MHz (%s): a signal mirrored across the edge '
                       'lands only twice as far away, too close to filter' % (conv, x, _fs_mult(Fraction(k, 2))),
                    '%s Nyquist edge %.1f' % (conv, x)))
    _points(rules, pts, m, lo, hi, 'warning', 'nyquist_edge', True)
    if lo - m <= 0:
        _rule(rules, -m, m, 0.0, 'warning', 'near_dc', False,
              'DC (the converters are AC-coupled through baluns)', 'near DC')


def _harmonics(soccfg, o):
    out = []
    for fc, name in clocks(soccfg).items():
        nmax = int(o['harm_max'] / fc + 1e-9)
        if o['harm_order']:
            nmax = min(nmax, int(o['harm_order']))
        for n in range(1, nmax + 1):
            out.append((n * fc, n, fc, name))
    return out


def _rules(soccfg, lo, hi, gen_ch, ro_ch, ro_freq, nqz, mixer_freq, o):
    rules = []
    sm, rf_max = o['spur_margin'], o['rf_max']
    harm = _harmonics(soccfg, o) if (gen_ch is not None or ro_ch is not None) else []
    g = _gen(soccfg, gen_ch) if gen_ch is not None else None
    fa = _ro(soccfg, ro_ch)['fs'] if ro_ch is not None else None
    inf = float('inf')

    if g is not None:
        fs = g['fs']
        # reach: Nyquist zones 1-2, or the IMR datapath band
        dp = g['datapath']
        if dp in (2, 3):
            a, b = (0.0, 0.20) if dp == 2 else (0.30, 0.45)
            bands = [(a * fs, b * fs), ((1 - b) * fs, (1 - a) * fs)]
            gaps = [(x, y) for x, y in zip([-inf] + [q for _, q in bands], [p for p, _ in bands] + [fs]) if y > x]
            for x, y in gaps:
                _rule(rules, x, y, None, 'error', 'dac_range', False,
                      'outside the band of the DAC\'s IMR datapath mode %d (%.0f-%.0f and %.0f-%.0f MHz; PG269)'
                      % ((dp,) + tuple(v for bd in bands for v in bd)), 'outside DAC IMR band')
        _rule(rules, fs, inf, None, 'warning', 'dac_range', True,
              'above the DAC\'s second Nyquist zone (fs = %.2f MHz): weak output, PG269 says higher zones '
              'are typically not used' % fs, 'DAC zone 3 or higher')
        # interpolating generators: DDS range and filter passband around the mixer
        if g['interp'] > 1 and not (g['has_mixer'] and mixer_freq is None):
            c = mixer_freq if g['has_mixer'] else 0.0
            h = g['f_dds'] / 2
            p = o['passband'] * h
            for x, y in ((-inf, c - h), (c + h, inf)):
                _rule(rules, x, y, None, 'error', 'dds_range', True,
                      'outside the generator\'s DDS range (%.2f +- %.2f MHz): QICK refuses it' % (c, h),
                      'outside DDS range')
            for x, y in ((c - h, c - p), (c + p, c + h)):
                _rule(rules, x, y, None, 'caution', 'interp_rolloff', False,
                      'in the roll-off of the DAC interpolation filter (flat to about +-%.0f MHz around '
                      'the mixer at %.2f MHz)' % (p, c), 'interpolation roll-off')
        # DAC mode against the zone of the tone
        if nqz in (1, 2):
            other = (fs / 2, fs) if nqz == 1 else (0.0, fs / 2)
            _rule(rules, other[0], other[1], None, 'warning', 'dac_mode', True,
                  'the DAC is set for Nyquist zone %d (%s) but the tone is in zone %d, where %s gives '
                  'more output' % (nqz, 'normal mode' if nqz == 1 else 'mix-mode', 3 - nqz,
                                   'mix-mode' if nqz == 1 else 'normal mode'), 'DAC in the wrong mode')
        _edges(rules, fs, 'DAC', lo, hi, o)
        _points(rules, [(x, 'harmonic %d of the %.2f MHz %s (may couple onto the DAC output)' % (n, fc, name),
                         'clock %d x %.2f' % (n, fc)) for x, n, fc, name in harm], sm, lo, hi, 'caution', 'clock_spur', False)

    if fa is not None and ro_freq is None:
        _edges(rules, fa, 'ADC', lo, hi, o)
        ilv = o['ilv']
        if ilv > 1:
            pts = [(x, 'an ADC interleaving coincidence at %.2f MHz (%s): a sub-ADC mismatch spur at '
                       'k fs/%d +- f lands on the tone itself' % (x, _fs_mult(Fraction(m, 2 * ilv)), ilv),
                    'ADC interleave %s' % _fs_mult(Fraction(m, 2 * ilv)))
                   for m, x in _grid(fa / (2 * ilv), 0.0, max(lo - sm, 0.0), hi + sm)
                   if m > 0 and not (m % ilv == 0 and o['edge_margin'] >= sm)]
            _points(rules, pts, sm, lo, hi, 'caution', 'adc_interleave', False)
        pts = []
        for h, n, fc, name in harm:
            for s in (1, -1):
                for m, x in _grid(fa, s * h, max(lo - sm, 0.0), hi + sm):
                    pts.append((x, 'an ADC alias of harmonic %d of the %.2f MHz %s (%.2f MHz)' % (n, fc, name, h),
                                'clock %d x %.2f (ADC alias)' % (n, fc)))
        _points(rules, pts, sm, lo, hi, 'caution', 'clock_spur', False)

    if g is not None and fa is not None:
        fs = g['fs']
        kmax = int((rf_max + hi) / fs) + 1
        if ro_freq is None:
            # the tone is generated and read: DAC images k fs_dac +- f against the tone's own alias
            pts = []
            for k in range(1, kmax + 1):
                # image k fs - f crosses the tone's alias where f = k fs/2 mod fs_adc/2,
                # image k fs + f where f = -k fs/2 mod fs_adc/2
                for s in (-1, 1):
                    for m, x in _grid(fa / 2, -s * k * fs / 2, max(lo - sm, 0.0), hi + sm):
                        img = abs(k * fs + s * x)
                        if img > rf_max or abs(img - x) < _EPS:
                            continue
                        pts.append((x, 'the point where the DAC image %d fs_dac %s f (%.1f MHz there) folds onto '
                                       'the readout\'s digital frequency' % (k, '+' if s > 0 else '-', img),
                                    'DAC image %.1f in readout' % img))
                if abs(math.remainder(k * fs, fa)) < _EPS and k * fs - rf_max <= hi:
                    at = None
                    if lo == hi:
                        at = min(i for i in (abs(k * fs - lo), k * fs + lo))
                    _rule(rules, -inf, inf, at, 'info', 'image_locked', True,
                          'the DAC images %d fs_dac +- f%s fold exactly onto the readout frequency for every f '
                          '(%d fs_dac is a multiple of fs_adc): a fixed IQ offset unless an analog filter '
                          'removes them' % (k, '' if at is None else ' (%.1f MHz here)' % at, k),
                          'DAC image locked to readout')
            _points(rules, pts, sm, lo, hi, 'warning', 'image_in_readout', True)
        else:
            # f is a drive tone; the readout sits at ro_freq
            rd = fold(ro_freq, fa)[0]
            w = o['ro_bw'] / 2
            pts = []
            for s in (1, -1):
                for m, x in _grid(fa, s * rd, max(lo - w, 0.0), hi + w):
                    pts.append((x, 'the drive frequency that folds onto the readout at %.2f MHz (ADC alias)' % ro_freq,
                                'aliases into readout'))
            _points(rules, pts, w, lo, hi, 'warning', 'alias_in_readout', True)
            pts = []
            for k in range(1, kmax + 1):
                for s in (1, -1):
                    for t in (1, -1):
                        for m, x in _grid(fa, t * k * fs + s * rd, max(lo - w, 0.0), hi + w):
                            img = abs(k * fs - x) if t == 1 else k * fs + x
                            if img <= rf_max:
                                pts.append((x, 'the drive frequency whose DAC image (%.1f MHz) folds onto the '
                                               'readout at %.2f MHz' % (img, ro_freq),
                                            'DAC image %.1f aliases into readout' % img))
            _points(rules, pts, w, lo, hi, 'warning', 'image_in_readout', True)
    if not o['estimates']:
        rules = [r for r in rules if r['exact']]
    return rules


def _opts(kw):
    bad = set(kw) - set(DEFAULTS)
    if bad:
        raise TypeError('unknown option(s): %s' % ', '.join(sorted(bad)))
    o = dict(DEFAULTS)
    o.update(kw)
    return o


def _issue(r, f):
    if r['at'] is not None and r['kind'] != 'image_locked':
        dist = abs(f - r['at'])
        reason = '%.1f MHz from %s' % (dist, r['what'])
        where = r['at']
    else:
        ends = [e for e in (r['lo'], r['hi']) if abs(e) != float('inf')]
        dist = min(abs(f - e) for e in ends) if ends else 0.0
        where = min(ends, key=lambda e: abs(f - e)) if ends else f
        if r['kind'] == 'image_locked':
            where, dist = r['at'], 0.0
        reason = r['what']
    return dict(severity=r['severity'], kind=r['kind'], where=_r(where), distance=round(dist, 3),
                exact=r['exact'], reason=reason)


def check_freq(soccfg, f, gen_ch=None, ro_ch=None, ro_freq=None, nqz=None, mixer_freq=None, **options):
    """Everything the model finds wrong with one frequency.

    Parameters
    ----------
    f : float
        The frequency (MHz): the tone a generator plays, the frequency a readout
        listens at, or both (a readout tone with gen_ch and ro_ch).
    gen_ch, ro_ch : int or None
        Generator and readout channels to check against.
    ro_freq : float or None
        With gen_ch and ro_ch: the readout frequency, when f is a different tone
        (e.g. a qubit drive). Then the check reports f, or a DAC image of f,
        folding into the readout band, plus anything wrong with ro_freq itself.
    nqz : int or None
        DAC Nyquist-zone setting (1 or 2) for the generator; None: not checked.
    mixer_freq : float or None
        DAC mixer frequency for generators with a mixer; None: the DDS range and
        the interpolation passband are not checked.
    **options
        edge_margin (50 MHz), spur_margin (10), ro_bw (20, full width of the
        readout band), harm_max (3000), harm_order (5), ilv (4), rf_max (10000),
        passband (0.8), estimates (True; False keeps only issues resting on exact
        arithmetic, i.e. drops every ``exact`` False issue); see DEFAULTS.

    Returns
    -------
    list of dict
        {severity, kind, where (MHz), distance (MHz), exact, reason}, worst first.
        ``exact`` False means the issue rests on an estimate (see module docstring).
        An empty list means clean in this model.
    """
    o = _opts(options)
    rules = _rules(soccfg, f, f, gen_ch, ro_ch, ro_freq, nqz, mixer_freq, o)
    issues = [_issue(r, f) for r in rules if r['lo'] <= f <= r['hi']]
    if ro_freq is not None and ro_ch is not None:
        for r in _rules(soccfg, ro_freq, ro_freq, None, ro_ch, None, None, None, o):
            if r['lo'] <= ro_freq <= r['hi']:
                i = _issue(r, ro_freq)
                i['reason'] = 'readout at %.2f MHz: %s' % (ro_freq, i['reason'])
                issues.append(i)
    issues.sort(key=lambda i: (-_RANK[i['severity']], i['distance']))
    return issues


def bad_ranges(soccfg, fmin, fmax, gen_ch=None, ro_ch=None, ro_freq=None, nqz=None, mixer_freq=None,
               min_severity='caution', **options):
    """The check_freq model over a band, as merged intervals.

    Returns
    -------
    list of dict
        {lo, hi, severity (worst inside), kinds, reasons}, sorted by lo, clipped to
        [fmin, fmax]. ``reasons`` are short labels; check_freq() at a frequency
        inside gives the full sentences. Rules below min_severity are ignored
        ('info' is left out by default). No grid is used: the interval ends are
        exact for the model and margins.
    """
    o = _opts(options)
    rules = [r for r in _rules(soccfg, fmin, fmax, gen_ch, ro_ch, ro_freq, nqz, mixer_freq, o)
             if _RANK[r['severity']] >= _RANK[min_severity] and r['hi'] >= fmin and r['lo'] <= fmax]
    rules.sort(key=lambda r: r['lo'])
    out = []
    for r in rules:
        lo, hi = max(r['lo'], fmin), min(r['hi'], fmax)
        if hi - lo < 1e-9:
            continue
        if out and lo <= out[-1]['hi']:
            cur = out[-1]
            cur['hi'] = max(cur['hi'], hi)
            if _RANK[r['severity']] > _RANK[cur['severity']]:
                cur['severity'] = r['severity']
        else:
            cur = dict(lo=lo, hi=hi, severity=r['severity'], kinds=[], reasons=[])
            out.append(cur)
        if r['kind'] not in cur['kinds']:
            cur['kinds'].append(r['kind'])
        if r['short'] not in cur['reasons']:
            cur['reasons'].append(r['short'])
    for c in out:
        c['lo'], c['hi'] = _r(c['lo']), _r(c['hi'])
    return out


def clean_fraction(ranges, fmin, fmax):
    """Fraction of [fmin, fmax] outside the given bad ranges."""
    return 1 - sum(r['hi'] - r['lo'] for r in ranges) / (fmax - fmin)


def describe(soccfg, fmin, fmax, gen_ch=None, ro_ch=None, ro_freq=None, nqz=None, mixer_freq=None,
             detail=False, max_lines=20, **options):
    """One printable summary of bad_ranges() for a band: the clean fraction with and
    without the estimated spurs ('caution'), then the ranges to avoid, lowest first
    (at most max_lines). By default only 'warning' and 'error' ranges are listed and
    the estimated spur locations are counted in one line; detail=True lists them too."""
    o = _opts(options)
    rs = bad_ranges(soccfg, fmin, fmax, gen_ch, ro_ch, ro_freq, nqz, mixer_freq, **o)
    hard = bad_ranges(soccfg, fmin, fmax, gen_ch, ro_ch, ro_freq, nqz, mixer_freq, min_severity='warning', **o)
    on = ' / '.join(s for s in ('gen %d' % gen_ch if gen_ch is not None else '',
                                'ro %d' % ro_ch if ro_ch is not None else '') if s) or 'no channel'
    if ro_freq is not None:
        on += ', readout at %g MHz' % ro_freq
    lines = ['%g-%g MHz on %s: %.1f %% clean, %.1f %% ignoring estimated spurs ("caution") '
             '(edges +-%g MHz, spurs +-%g MHz)'
             % (fmin, fmax, on, 100 * clean_fraction(rs, fmin, fmax), 100 * clean_fraction(hard, fmin, fmax),
                o['edge_margin'], o['spur_margin'])]
    shown = rs if detail else hard
    for r in shown[:max_lines]:
        lines.append('  avoid %.1f-%.1f [%s]: %s' % (r['lo'], r['hi'], r['severity'], '; '.join(r['reasons'])))
    if len(shown) > max_lines:
        lines.append('  ... %d more ranges (bad_ranges() lists them all)' % (len(shown) - max_lines))
    if not detail:
        n = sum(1 for r in rs if r['severity'] == 'caution')
        if n:
            lines.append('  plus %d estimated spur location%s (caution); describe(..., detail=True) lists them'
                         % (n, '' if n == 1 else 's'))
    return '\n'.join(lines)


def compare_plans(soccfg, freqs, plans, gen_ch=None, ro_ch=None, **options):
    """Which clock plan is clean for each of a set of frequencies.

    Parameters
    ----------
    freqs : list of float
        Frequencies to check (each as in check_freq).
    plans : dict
        name -> a scale factor applied to every sample and clock rate of soccfg (a
        tile-PLL change, e.g. {'N39': 1, 'N37': 37/39}), or a config of its own.

    Returns
    -------
    list of dict
        {f, clean (names of plans with no issue at 'caution' or worse), issues
        ({name: [kind, ...]})}, one per frequency.
    """
    cfgs = {name: (_scaled(soccfg, p) if isinstance(p, (int, float)) else p) for name, p in plans.items()}
    out = []
    for f in freqs:
        row = dict(f=f, clean=[], issues={})
        for name, cfg in cfgs.items():
            iss = [i for i in check_freq(cfg, f, gen_ch, ro_ch, **options) if i['severity'] != 'info']
            row['issues'][name] = sorted(set(i['kind'] for i in iss))
            if not iss:
                row['clean'].append(name)
        out.append(row)
    return out
