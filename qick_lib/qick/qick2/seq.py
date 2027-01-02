"""Measurements on a QICK II image from a description of the sequence: the compiler behind labdev's experiments.

``compile_cfg(desc, cfg)`` takes the description labdev's generic program takes (board_side/qexp.py in the labdev repository: 'ro', 'seq',
'reset', 'steps', 'steps2', 'reps', 'rounds', 'relax', 'x', 'shots') and gives a ``Plan``: per sweep point the pulses of every tone and the
readout windows, in G cycles, and those points packed into chunks that fit the players' tables and the conductor's memory. ``collect``
turns the windows' sums into what qexp.run returns. The conductor program is slab/board-tests/qick2/sw/s3_seq.c, the board side q2seq.py.

Differences from a tProc image:
  * 'gen' and 'ch' are names of the image's tones and readouts ('qubit.drive', 'ro0'), or their numbers;
  * pulses and windows start on whole G cycles (G = 15.36 MHz x N, 1.8 ns at N = 36; windows on even ones); lengths too. 'x' is what was played;
  * the Nyquist zone follows from the frequency ('nqz' is not used), there is no digital mixer;
  * 'flat_top' (length in all, sigma, nsigma): gain is the amplitude of the flat part and the top of the ramps, as for every other pulse here
    (a tProc image plays the flat part at half its gain register). Its length may be swept, not its ramps;
  * a pulse may have 'drag' (ns): Q = drag x dI/dt, for 'gauss' and for the ramps of 'flat_top';
  * shots are always on the scale of the averages (shots_correction 1, 0, 0);
  * 'decimated' (a trace of the final readout's window): the bins are readout windows one right after the other, as many per shot as the readout
    queues, moved along the window from shot to shot; so an averaged trace of N bins takes N / 16 times the shots. The bins are as short as
    128 of them allow, or 'trace_dt' (us) long; with 'shots' all bins are in one shot. 'x' is the start of each bin, 'dt' its length;
  * ro 'weights': labdev's (int16 columns i, q; the factor is q - j i, times 2^-16), one per readout clock (8 samples of the ADC, 3.6 ns at
    N = 36), or one per bin of an averaged or a per-shot trace of the same window;
  * ro 'segments': [[length us, gain, deg], ..] makes the readout pulse of pieces without a gap: their gains are multiplied by ro 'gain', their phases
    added to ro 'phase'; 'pulse_length' is then not used;
  * a 'measure' item may have its own 'length', 'trig_offset', 'segments' and 'weights' beside freq, gain, phase and pulse_length; what it does not name is
    the final readout's. 'weights': False is without, 'segments': False a constant pulse. The readout holds one set of weights, so the windows of a program
    that have weights have the same;
  * {'type': 'trigger', 'out': 'trig0', 'pins': [0], 'length': us, 'at': us} in 'seq' sets pins of a trigger output high ([[triggers]] of the
    image; pins: positions or names, absent: all of the output's; length and at can be swept). 'at' (default 0, may be negative) counts from
    the start of the pulse group before it (the pulse without 'at' that later ones refer to), or, after a delay, a measurement or
    at the start, from where the next pulse would start. In ro 'with' it counts from the final readout's pulse. A trigger moves nothing
    else: the items after it are where they would be without it. Pulses of one pin that overlap are one long pulse;
  * {'type': 'train', 'name', 'gen', 'pulses': [{style, freq, gain, length, sigma, nsigma, drag, phase}, ..], 'order': [0, 1, ..], 'cycles': n, 'slot': us,
    'matrix': [[deg, ..], ..], 'keep': 'frames' | 'table'} in 'seq' plays the pulses named by 'order', one per slot, the whole order n times (n, slot, the
    frequencies, gains and lengths may be swept). matrix[a][b] is what a pulse b adds to the phase of every later pulse a. keep: 'frames' (the default), the
    tone's phase frames hold these phases, one frame per pulse of the list, and pulse and phase tables stay small; 'table', they are worked out here. With
    'x': ['pulse', name, 'cycles' | 'slot']; pulse b's own numbers go by the name 'NAME.b'. With 'at' (us) it starts
    that long after the start of the train or pulse before it, on another tone at the same time;
  * with 'clocks': True every tone keeps its own time (so do the trigger outputs; the readout's is its tone's): an item starts when the one before it
    on the same tone has ended, whatever the others do, also if they share a DAC. {'type': 'sync'} brings all of them to the time of the last one,
    {'type': 'sync', 'gens': [..]} those named; {'type': 'delay', 't': us, 'gen': tone} moves one on, and without 'gen' it is a sync and then the
    time for all. There is no gap between items then, and no 'at' except a trigger's. A reset reads on the readout's clock; its pulse
    comes when the outcome is known, or when its tone is free if that is later;
  * with 'clocks', {'type': 'measure', 'name': n, 'threshold': x, 'settle': us} has an outcome (I >= x per sample), known settle us after its window
    (at least DECIDE cycles), and a pulse or a delay of one tone with 'if': [n, 1 or 0] starts then at the earliest. The pulse plays when the outcome
    is that; its time passes either way, so the rest of the shot does not move. {'type': 'either'}, items for one outcome, {'type': 'else'}, items for
    the other, {'type': 'end'}: both begin at the same time, and what follows comes after the longer one;
  * with 'clocks', {'type': 'behind', 'pulse': {a const or flat_top pulse without a length}, 'guard': us} starts a pulse that lasts until {'type': 'release'}
    or, without one, until the shot's last readout has ended, and guard more. Syncs and waits of all leave its tone out meanwhile;
  * with 'clocks', {'type': 'until', 'rounds': n, 'clear': c, 'threshold': x, 'settle': us, 'pulses': [[pulse items], ..]} and what a 'measure' item has of its own:
    a reset that reads until the qubit is clearly in g, at most n times. I < c (per sample) ends the rounds; c <= I < x is not clear: the next round, without
    a pulse; I >= x: the round's pulses first (the lists are taken in turn). All tones are brought together before every round and after the last.
    All n rounds are laid out here, and the conductor leaves out those it does not need: what follows comes where the next round would have begun, so
    the time of the shot is not known beforehand, but everything within a round and after the last one keeps its distances. It takes the readout's second
    threshold (an image with [player] bits), which has one value per program: every such reset has the same 'threshold' and window;
  * 'offsets': {tone: us} holds everything on a tone back by a fixed time (cables), after all of the above, in whole G cycles;
  * a reset's pi pulse comes read_wait + wait after its window, but not before DECIDE G cycles after it.
What is not made raises ``Unsupported`` with its name, before anything plays."""
import hashlib
import json
from bisect import bisect_right

import numpy as np

from . import trig
from .player_emu import Fixed, Tables

EVENTS = 4096                     # byte offset of the event list in the conductor's RAM (s3_seq.c Q2_EVENTS)
PARAMS = 2048                     # the RAM's end that is not ours (parameters, stack)
LEAD = 3000                       # G cycles an event is sent before its time
SEND = 300                        # G cycles the conductor needs to send a window (measured on BF5: about 240)
DECIDE = 600                      # G cycles from the end of a reset's window to its pulse, at least
READY = 350                       # G cycles from the end of a window to where the conductor has its outcome, at most
EACH = 250                        # G cycles the conductor takes to send one block
SKIP = 150                        # G cycles it takes to leave out the rest of a reset's rounds (about 100 on the emulator, where a block takes 190)
AHEAD = 1500                      # what is due this soon after a conditional block is sent before its outcome is waited for
JOIN = 1200                       # pulses of a tone closer than this are one block of the player
EXTRA = 0.11                      # s a run takes besides what it plays (BF5, 1 Jan 2027: 0.06 to 0.2)
RESULTS = 1000                    # windows of one run: the readout's memory holds 1024
BINS = 128                        # bins of an averaged trace at most, unless trace_dt asks for more
AFTER = 0.01                      # us between items that follow each other, as qexp
MOST = dict(pulses=256, blocks=256, entries=4096)


class Unsupported(ValueError):
    """The description asks for something this backend does not make."""


def value(v, k, n, k2, n2):
    """A number of the description at point k of n (and k2 of n2 of the inner sweep)."""
    if isinstance(v, dict):
        if set(v) == {'sweep'}:
            a, b = v['sweep']
            return a if n == 1 else a + (b - a) * k / (n - 1)
        if set(v) == {'sweep2'}:
            a, b = v['sweep2']
            return a if n2 == 1 else a + (b - a) * k2 / (n2 - 1)
        raise Unsupported('a swept value is {"sweep": [a, b]} or {"sweep2": [a, b]}, not %s' % v)
    return v


RO_KEYS = {'gen', 'nqz', 'ch', 'freq', 'gain', 'length', 'pulse_length', 'trig_offset', 'phase', 'phrst', 'ro_phrst', 'windows', 'window_gap',
           'with', 'adc_freq', 'weights', 'segments', 'mixer_freq', 'lo'}
MEASURE_KEYS = {'type', 'name', 'freq', 'gain', 'phase', 'length', 'pulse_length', 'trig_offset', 'segments', 'weights', 'threshold', 'settle'}
UNTIL_KEYS = MEASURE_KEYS - {'name'} | {'rounds', 'clear', 'pulses'}
PULSE_KEYS = {'type', 'if', 'name', 'gen', 'nqz', 'style', 'freq', 'gain', 'phase', 'length', 'sigma', 'nsigma', 'at', 'same_as', 'span', 'taper', 'amp',
              'env_phase', 'drag', 'phrst', 'mixer_freq'}
TRAIN_KEYS = {'type', 'name', 'gen', 'pulses', 'order', 'cycles', 'slot', 'matrix', 'keep', 'at'}
TRIG_KEYS = {'type', 'name', 'out', 'pins', 'length', 'at'}


class Compiler:
    def __init__(self, desc, cfg):
        self.desc, self.cfg = desc, cfg
        c = desc['clocks']
        self.g, self.fs, self.fsa = c['G_MHz'], c['dac_fs_MSps'], c['adc_fs_MSps']            # cycles, samples per us
        self.steps, self.steps2 = int(cfg.get('steps') or 1), int(cfg.get('steps2') or 1)
        if cfg.get('steps2') and not (cfg.get('steps') and cfg.get('shots')):
            raise ValueError('steps2 (a second, inner sweep loop) needs steps and shots')
        ro = self.ro = dict(cfg['ro'])
        if ro.get('adc_freq') is not None:
            raise Unsupported("QICK II backend: ro 'adc_freq' is not made yet")
        self._known(ro, RO_KEYS, 'ro')
        self.read, self.adc = self.tone(ro['gen']), self.readout(ro['ch'])
        self.env = {}                                                            # tone -> {'at': words used, 'have': {shape: (address, words)}, 'data': [..]}
        self.waves = {}
        self.names = {}
        self._reset_cfg()
        self._scan()
        self.slack = {}                                                          # window -> cycles its outcome is used later than it could be, so that the conductor keeps up
        self.offsets = {self.lane(k): self.cyc(float(x)) for k, x in (self.cfg.get('offsets') or {}).items()}
        if any(x < 0 for x in self.offsets.values()):
            raise ValueError("'offsets' hold a tone back: 0 or more, counted from the earliest one")
        i = self.read['index']                                                   # windows start on even cycles
        self.offsets[i] = 2 * round(self.offsets.get(i, 0) / 2)
        self._trace_cfg()
        self._weights_cfg()
        self._until_cfg()

    # ---------------------------------------------------------------- names
    def _known(self, d, keys, what):
        bad = set(d) - keys
        if bad:
            raise Unsupported('QICK II backend: %s does not take %s' % (what, ', '.join(sorted(bad))))
        for k in ('phrst', 'ro_phrst'):
            if d.get(k):
                raise Unsupported("QICK II backend: '%s' (phase resets) is not made: pulses are phase coherent without it" % k)

    def _find(self, lst, x, what):
        for d in lst:
            if d['name'] == x or (not isinstance(x, str) and d['index'] == x):
                return d
        raise ValueError('this image has no %s %r; it has %s' % (what, x, ', '.join(d['name'] for d in lst)))

    def tone(self, x):
        t = self._find(self.desc['tones'], x, 'tone')
        if t.get('multi'):
            raise Unsupported('QICK II backend: tone %s is a multi-tone block' % t['name'])
        return t

    def trig(self, x):
        t = trig.find(self.desc, x) if x is not None else None
        if t is None:
            have = [t['name'] for t in trig.triggers(self.desc)]
            raise ValueError('this image has no trigger output %r; it has %s' % (x, ', '.join(have) or 'none ([[triggers]] in its configuration)'))
        return t

    def lane(self, x):
        """The player behind a tone or a trigger output: what has a clock of its own."""
        t = trig.find(self.desc, x) if isinstance(x, str) else None
        return self.tone(x)['index'] if t is None else t['target']

    def out_name(self, t):
        """The name of a player: a tone's index, or a trigger output's command target."""
        return self.desc['tones'][t]['name'] if t < len(self.desc['tones']) else self.trig(t)['name']

    def readout(self, x):
        return self._find(self.desc['readouts'], x, 'readout')

    # ---------------------------------------------------------------- numbers
    def cyc(self, us):
        return int(round(us * self.g))

    def freq_word(self, mhz):
        return int(round(mhz / self.fs * 2 ** 32)) & 0xFFFFFFFF

    @staticmethod
    def turns(deg):
        return int(round(deg / 360.0 * 2 ** 32)) & 0xFFFFFFFF

    def gain_word(self, x, what):
        if not -1 <= x <= 1:
            raise ValueError('%s: gain %g is beyond full scale' % (what, x))
        return int(round(x * 32767))

    # ---------------------------------------------------------------- envelopes
    def shape(self, t, key, make):
        """(address, words) of an envelope in the tone's memory."""
        e = self.env.setdefault(t['index'], dict(at=0, have={}, data=[]))
        if key not in e['have']:
            y = np.asarray(make(), dtype=complex)
            y = np.concatenate([y, np.zeros(-len(y) % 16)])
            if max(np.abs(y.real).max(), np.abs(y.imag).max()) > 32767.5:
                raise ValueError('an envelope on %s is beyond full scale (drag too large?)' % t['name'])
            n = len(y) // 16
            if e['at'] + n > t['generator']['env_words']:
                raise ValueError('the envelopes of tone %s do not fit its memory (%d words of 16 samples): %d more needed after %d'
                                 % (t['name'], t['generator']['env_words'], n, e['at']))
            e['have'][key] = (e['at'], n)
            e['data'].append(y)
            e['at'] += n
        return e['have'][key]

    def flat(self, t):
        """The flat piece constant pulses are made of: it takes what the shaped ones leave, at most 256 words."""
        e = self.env.setdefault(t['index'], dict(at=0, have={}, data=[]))
        if ('flat',) not in e['have']:
            n = min(256, t['generator']['env_words'] - e['at'])
            if n < 16:
                raise ValueError('the envelopes of tone %s leave no room for its constant pulses' % t['name'])
            self.shape(t, ('flat',), lambda: np.full(16 * n, 32767.0))
        return e['have'][('flat',)]

    def shaped(self, t, s):
        """(address, words) for a pulse item with an envelope of its own; None for a constant one."""
        st = s['style']
        if st == 'const':
            return None
        if st == 'gauss':
            if any(isinstance(s.get(k), dict) for k in ('sigma', 'nsigma', 'drag')):
                raise Unsupported('QICK II backend: a swept sigma or drag is not made (one job per value)')
            sig, ns, drag = float(s['sigma']), float(s.get('nsigma', 4)), float(s.get('drag') or 0.0)

            def make():
                n = max(2, 2 * int(round(sig * ns * self.g / 2))) * 16
                x, si = np.arange(n) - (n / 2 - 0.5), sig * self.fs
                y = 32767 * np.exp(-x ** 2 / (2 * si ** 2))
                return y + 1j * (drag * 1e-3 * self.fs) * (-x / si ** 2) * y
            return self.shape(t, ('gauss', sig, ns, drag), make)
        if st == 'flat_top':                                                     # the two ramps, one after the other: the halves of a gaussian
            if any(isinstance(s.get(k), dict) for k in ('sigma', 'nsigma', 'drag')):
                raise Unsupported('QICK II backend: a swept sigma or drag is not made (one job per value)')
            sig, ns, drag = float(s['sigma']), float(s.get('nsigma', 4)), float(s.get('drag') or 0.0)

            def make():
                n = max(1, int(round(sig * ns * self.g / 2))) * 32
                x, si = np.arange(n) - (n / 2 - 0.5), sig * self.fs
                y = 32767 * np.exp(-x ** 2 / (2 * si ** 2))
                return y + 1j * (drag * 1e-3 * self.fs) * (-x / si ** 2) * y       # (0 at the top: no step to the flat part)
            return self.shape(t, ('ramps', sig, ns, drag), make)
        if isinstance(s.get('length'), dict):
            raise Unsupported('QICK II backend: a swept length of a %s pulse is not made' % st)
        n = max(1, self.cyc(float(s['length']))) * 16
        if st == 'chirp':
            span, taper = float(s['span']), float(s.get('taper', 0.1))

            def make():
                x = (np.arange(n) + 0.5) / self.fs
                T = n / self.fs
                ph = 2 * np.pi * (-0.5 * span * x + 0.5 * span / T * x ** 2)
                tp = max(1, int(round(taper * n)))
                w = np.ones(n)
                w[:tp] = 0.5 * (1 - np.cos(np.pi * (np.arange(tp) + 0.5) / tp))
                w[-tp:] = w[:tp][::-1]
                return 32767 * w * np.exp(1j * ph)
            return self.shape(t, ('chirp', n, span, taper), make)
        if st == 'shaped':
            def make():
                u = (np.arange(n) + 0.5) / n
                am = np.clip(np.interp(u, np.linspace(0, 1, len(s['amp'])), np.asarray(s['amp'], float)), 0, 1)
                ph = np.interp(u, np.linspace(0, 1, len(s['env_phase'])), np.asarray(s['env_phase'], float)) if s.get('env_phase') else np.zeros(n)
                return 32767 * am * np.exp(1j * ph)
            return self.shape(t, ('shaped', n, json.dumps([s['amp'], s.get('env_phase')])), make)
        raise Unsupported('QICK II backend: pulse style %r' % (st,))

    # ---------------------------------------------------------------- traces and weights
    def _clocks(self, length=None):
        """A window (the final one) in readout clocks."""
        return max(1, int(round(float(self.ro['length'] if length is None else length) * self.fsa / 8)))

    def _bins(self, most, length=None):
        """(clocks of a bin, bins) when the window is cut into at most ``most`` bins."""
        n = self._clocks(length)
        b = -(-n // most)
        return b, -(-n // b)

    def _queue(self):
        """Windows the final readout may have waiting: the readout's queue less the shot's other windows."""
        n = sum(s['type'] in ('measure', 'until') for s in self.cfg.get('seq', [])) + (self.rst['rounds'] * sum(s['type'] == 'reset' for s in self.cfg['seq']) if self.rst else 0)
        return max(1, self.adc.get('window_queue', 4) - n)

    def _trace_cfg(self):
        self.trace = None
        if not self.cfg.get('decimated'):
            return
        if self.cfg.get('steps') or 'windows' in self.ro or any(isinstance(self.ro.get(k), dict) for k in ('freq', 'gain', 'length', 'trig_offset', 'pulse_length', 'phase')):
            raise ValueError('a trace (decimated) takes no sweep and no readout windows: one job per setting')
        q, n = self._queue(), self._clocks()
        b, nb = self._bins(q if self.cfg.get('shots') else BINS)
        if self.cfg.get('trace_dt'):
            b = max(1, int(round(float(self.cfg['trace_dt']) * self.fsa / 8)))
            nb = -(-n // b)
        if self.cfg.get('shots') and nb > q:
            raise Unsupported('QICK II backend: the trace of every shot has at most %d bins, so trace_dt is at least %.4f us for this window' % (q, -(-n // q) * 8 / self.fsa))
        self.trace = dict(clocks=b, bins=nb, burst=min(q, nb), rows=-(-nb // min(q, nb)))

    def _weights_cfg(self):
        self.weights, w, length = None, self.ro.get('weights') or None, self.ro['length']
        own = [(x['weights'], x.get('length', length)) for x in self.cfg.get('seq', []) if x['type'] in ('measure', 'until') and x.get('weights')]
        same = lambda a, b: a is b or all(np.array_equal(a[k], b[k]) for k in 'iq')      # noqa: E731
        if any(not isinstance(x, dict) or 'i' not in x or 'q' not in x for x in ([w] if w else []) + [x for x, _ in own]):
            raise ValueError('readout weights: {i, q} (int16)')
        if w is None and own:
            w, length = own[0]
        if w is None:
            return
        if any(not same(w, x) for x, _ in own):
            raise Unsupported('QICK II backend: readout %s holds one set of weights, and the measurements of this program have different ones' % self.adc['name'])
        if 'windows' in self.ro or self.trace or isinstance(length, dict):
            raise ValueError('readout weights with readout windows, a trace or a swept length: not made')
        a = np.stack([np.asarray(w['i']), np.asarray(w['q'])], 1)
        if np.any(a != np.rint(a)) or np.abs(a).max() > 32766:
            raise ValueError('readout weights are integers with |w| <= 32766')
        n, h = self._clocks(length), hashlib.sha256(np.ascontiguousarray(a.astype('<i2')).tobytes()).hexdigest()[:16]
        if w.get('hash') and w['hash'] != h:
            raise ValueError('readout weights: hash %s given, the arrays hash to %s' % (w['hash'], h))
        if n > self.adc.get('weight_clocks', 0):
            raise Unsupported('QICK II backend: readout %s holds weights for %d clocks, a window of %.4f us has %d' % (self.adc['name'], self.adc.get('weight_clocks', 0), n * 8 / self.fsa, n))
        fits = {n: 1}
        for most in (self._queue(), BINS):
            b, nb = self._bins(most, length)
            fits.setdefault(nb, b)
        if len(a) not in fits:
            raise ValueError('%d readout weights; this window takes %s' % (len(a), ' or '.join('%d (%.1f ns each)' % (k, b * 8e3 / self.fsa) for k, b in sorted(fits.items(), reverse=True))))
        a = np.repeat(a, fits[len(a)], axis=0)[:n].astype(int)
        self.weights = dict(re=a[:, 1], im=-a[:, 0], hash=h, n=len(w['i']), scale=float(w.get('scale', 1.0)))

    def _until_cfg(self):
        """The second threshold, which tells excited from not clear, as the readout's sum has it; None: no reset asks for it."""
        self.second = None
        for s in [s for s in self.cfg.get('seq', []) if s['type'] == 'until']:
            length = s.get('length', self.ro['length'])
            if isinstance(length, dict):
                raise ValueError('a reset that reads until the qubit is clearly in g has a window of fixed length')
            thr = int(round(float(s['threshold']) * 8 * self._clocks(length) * (2 if s.get('weights', self.ro.get('weights')) else 1)))
            if self.second not in (None, thr):
                raise Unsupported('QICK II backend: readout %s has one second threshold, and the resets of this program that read until the qubit is clearly in g need different ones '
                                  '(threshold, length and weights have to be the same)' % self.adc['name'])
            self.second = thr

    # ---------------------------------------------------------------- the description
    def _reset_cfg(self):
        self.rst, r = None, self.cfg.get('reset')
        if not any(s['type'] == 'reset' for s in self.cfg.get('seq', [])):
            return
        if not isinstance(r, dict) or 'threshold' not in r or 'pi' not in r:
            raise ValueError("a reset item needs cfg['reset'] = {threshold, pi, rounds?, phase?, wait?, read_wait?, ef?}")
        self._known(r, {'threshold', 'pi', 'rounds', 'phase', 'wait', 'read_wait', 'ef'}, 'reset')
        if any(isinstance(v, dict) for k, v in r.items() if k not in ('pi', 'ef')) or any(isinstance(self.ro.get(k), dict) for k in ('freq', 'gain', 'length', 'trig_offset', 'pulse_length', 'phase')):
            raise ValueError('active reset: its settings and the readout\'s must be fixed, not swept')
        if 'windows' in self.ro:
            raise ValueError('active reset with readout windows: not made')
        self.rst = dict(rounds=int(r.get('rounds', 1)), phase=float(r.get('phase', self.ro.get('phase') or 0)), wait=float(r.get('wait', 0.5)),
                        read_wait=float(r.get('read_wait', 0.1)), threshold=float(r['threshold']), pi=r['pi'], ef=r.get('ef'))
        if not 1 <= self.rst['rounds'] <= 8:
            raise ValueError('reset.rounds is 1 to 8')

    def _scan(self):
        """Every shaped envelope first (the flat piece takes the rest); names of the pulses; what is refused."""
        with_ = list(self.ro.get('with') or [])
        for s in [s for s in self.cfg.get('seq', []) + with_ if s.get('type') == 'trigger']:
            self._known(s, TRIG_KEYS, 'trigger')
            trig.mask(self.trig(s.get('out')), s.get('pins'))
            if 'length' not in s:
                raise ValueError("a trigger item needs 'out' and 'length' (us)")
        items = [s for s in self.cfg.get('seq', []) if s['type'] == 'pulse'] + [s for s in with_ if s.get('type') != 'trigger']
        items += [p for s in self.cfg.get('seq', []) if s['type'] == 'until' for e in s.get('pulses') or [] for p in e]
        if self.rst:
            items += [p for p in (self.rst['pi'], self.rst['ef']) if p]
        for s in items:
            self._known(s, PULSE_KEYS, 'pulse %r' % s.get('name'))
            if s.get('same_as'):
                continue
            if s['name'] in self.names and self.names[s['name']] is not s and self.names[s['name']] != s:
                raise ValueError('two different pulses are named %r' % s['name'])
            self.names[s['name']] = s
            self.shaped(self.tone(s['gen']), s)
        decides, fork = [], False
        for s in self.cfg.get('seq', []):
            fork = s['type'] == 'either' or fork and s['type'] != 'end'
            if self.cfg.get('clocks') and 'at' in s and s['type'] != 'trigger':
                raise ValueError("with 'clocks' a pulse has no 'at': give its tone a delay")
            if s.get('if') is not None:
                if s['type'] not in ('pulse', 'delay') or s['if'][0] not in decides or s['if'][1] not in (0, 1):
                    raise ValueError("'if': [name of an earlier measure item with a threshold, 1 or 0], on a pulse or a delay of one tone; here %s" % (s['if'],))
            if s['type'] == 'train':
                self._train_scan(s)
            elif s['type'] == 'measure':
                self._known(s, MEASURE_KEYS, 'a measure item')
                if s.get('threshold') is not None:
                    if not self.cfg.get('clocks') or not s.get('name'):
                        raise ValueError("a measure item with a threshold needs a name and 'clocks': True")
                    decides.append(s['name'])
            elif s['type'] == 'until':
                self._known(s, UNTIL_KEYS, 'an until item')
                if not self.cfg.get('clocks') or fork:
                    raise ValueError("an until item needs 'clocks': True, and does not go between 'either' and 'end'")
                if not self.desc.get('bits'):
                    raise Unsupported('QICK II backend: a reset that reads until the qubit is clearly in g needs the second threshold of the readout, which this image does not have ([player] bits = true)')
                if not isinstance(s.get('rounds'), int) or not 1 <= s['rounds'] <= 64 or not s.get('pulses') or s.get('clear') is None or s.get('threshold') is None or s['clear'] > s['threshold']:
                    raise ValueError("an until item has 'rounds' (1 to 64), 'pulses' (a list of lists), and 'clear' not above 'threshold'")
            elif s['type'] == 'acquire':
                raise Unsupported("QICK II backend: 'acquire' items are not made yet")
            elif s['type'] == 'sync':
                self._known(s, {'type', 'gens'}, 'a sync item')
                if not self.cfg.get('clocks'):
                    raise ValueError("a sync item needs 'clocks': True; without it every item follows the one before")
                [self.lane(x) for x in s.get('gens') or []]
            elif s['type'] in ('either', 'else', 'end', 'release') and self.cfg.get('clocks'):
                pass
            elif s['type'] == 'behind' and self.cfg.get('clocks'):
                p = s['pulse']
                if p['style'] not in ('const', 'flat_top'):
                    raise ValueError('a pulse behind others is const or flat_top')
                self.names[p['name']] = p
                self.shaped(self.tone(p['gen']), p)
            elif s['type'] == 'delay' and s.get('gen') is not None:
                if not self.cfg.get('clocks'):
                    raise ValueError("a delay of one tone needs 'clocks': True")
                self.lane(s['gen'])
            elif s['type'] not in ('pulse', 'delay', 'reset', 'trigger', 'train'):
                raise ValueError('unknown sequence item type %r' % s['type'])

    def _train_scan(self, s):
        self._known(s, TRAIN_KEYS, 'train %r' % s.get('name'))
        t, n = self.tone(s['gen']), len(s['pulses'])
        m = s.get('matrix') or [[0.0] * n] * n
        if len(m) != n or any(len(r) != n for r in m) or not s.get('order') or not all(o in range(n) for o in s['order']):
            raise ValueError('train %r: a matrix of %d x %d and an order of pulses 0..%d' % (s['name'], n, n, n - 1))
        if s.get('keep', 'frames') not in ('frames', 'table'):
            raise ValueError("train %r: keep is 'frames' or 'table'" % s['name'])
        prm = (t.get('player') or {}).get('params') or {}
        have = int(prm.get('NFRAMES', 8)) if prm.get('FRAMES') else 0
        if s.get('keep', 'frames') == 'frames' and have < n:
            raise ValueError("train %r: %d pulses with phases of their own, and tone %s has %d phase frames; keep='table' does without" % (s['name'], n, t['name'], have))
        for b, p in enumerate(s['pulses']):
            self._known(p, PULSE_KEYS - {'at', 'same_as', 'name', 'type', 'gen'}, 'pulse %d of train %r' % (b, s['name']))
            q = dict(p, name='%s.%d' % (s['name'], b), gen=s['gen'])
            self.names[q['name']] = q
            self.shaped(t, q)

    def row(self, k, k2=0, part=0):
        """One sweep point: dict(pulses [(tone, start, record)], events, windows, period, played). Times in G cycles from the shot's start.
        part: of a trace, which bins."""
        v = lambda x: value(x, k, self.steps, k2, self.steps2)                    # noqa: E731
        ro, g = self.ro, self.g
        pulses, wins, decide, played, trigs, ledger, loops = [], [], [], {}, {}, {}, []      # ledger: (tone, cycle) -> phase, where a frame holds it
        marks = []                                                               # (tone, start, cycles, name, '' or the outcome it needs, 'e' or 'g'): for drawings
        cond = {}                                                                # tone -> (window, outcome) its last pulse needed
        ref = end = 0
        until, edge = [], [0]                                                    # the resets that read until g: dict(wins, at: where each round begins, and what follows); where the last of them ended

        def trigger(s, at):
            """A trigger item that counts from cycle `at`."""
            t, a, n = self.trig(s['out']), at + self.cyc(float(v(s.get('at') or 0))), max(1, self.cyc(float(v(s['length']))))
            if a < edge[0]:
                raise ValueError("a trigger on %s starts %.4f us before the %s: put a delay first" % (s['out'], (edge[0] - a) / g, 'end of the reset in front of it' if edge[0] else 'shot'))
            trigs.setdefault(t['target'], []).append((a, n, trig.mask(t, s.get('pins'))))
            if s.get('name'):
                played[s['name']] = dict(length=n / g, at=(a - at) / g)

        def train(s, at):
            """A train item from cycle `at`: its end."""
            t, frames = self.tone(s['gen']), s.get('keep', 'frames') == 'frames'
            np_, i = len(s['pulses']), t['index']
            slot, cycles = self.cyc(float(v(s['slot']))), int(round(float(v(s['cycles']))))
            m = [[self.turns(x) for x in r] for r in s.get('matrix') or [[0.0] * np_] * np_]
            recs, led = [], [0] * np_
            for b in range(np_):
                n, rec = record(t, self.names['%s.%d' % (s['name'], b)], 0)
                upd = [a for a in range(np_) if a != b and m[a][b]] if frames else []
                last = rec[-1][0]
                if n > slot or last + len(upd) >= slot:
                    raise ValueError('train %r: pulse %d takes %d cycles and %d phase updates, the slot has %d' % (s['name'], b, n, len(upd), slot))
                recs.append((rec, [(last + 1 + j, a) for j, a in enumerate(upd)]))
            if frames and cycles:
                if at < edge[0] + np_ + 9:
                    raise ValueError('train %r: put a delay of %.3f us or more first' % (s['name'], (np_ + 9) / g))
                pulses.extend((i, at - np_ - 8 + a, dict(gain=0, dur=0, frame=a, inc=0, when='set')) for a in range(np_))
            if frames and cycles > 1 and 8 <= len(s['order']) * slot < 60000:    # one block, repeated
                loops.append((i, at, len(s['order']) * slot, cycles))
            for c in range(cycles):
                for j, b in enumerate(s['order']):
                    t0 = at + (c * len(s['order']) + j) * slot
                    rec, upd = recs[b]
                    marks.append((i, t0, rec[-1][0] + rec[-1][1]['dur'] // 16, '%s.%d' % (s['name'], b), ''))
                    for q, (a0, p) in enumerate(rec):
                        if frames:
                            ledger[i, t0 + a0] = (p['phase'] + led[b]) % 2 ** 32
                            p = dict(p, frame=b, **(dict(inc=m[b][b], when='after') if m[b][b] and q == len(rec) - 1 else {}))
                        else:
                            p = dict(p, phase=(p['phase'] + led[b]) % 2 ** 32)
                        pulses.append((i, t0 + a0, p))
                    pulses.extend((i, t0 + a0, dict(gain=0, dur=0, frame=a, inc=m[a][b], when='after')) for a0, a in upd)
                    led = [(x + m[a][b]) % 2 ** 32 for a, x in enumerate(led)]
            played[s['name']] = dict(cycles=cycles, slot=slot / g)
            end = at + cycles * len(s['order']) * slot
            if frames and cycles:                                                # the tone's other pulses are in frame 0: leave it at zero
                pulses.append((i, end, dict(gain=0, dur=0, frame=0, inc=0, when='set')))
                end += 2
            return end

        def play(t, s, at, only_if=None, want=1):
            """A pulse item at cycle `at`: its end. only_if: number of the window whose bit decides; want: what it has to be."""
            n, rec = record(t, s, at)
            if not rec:
                return at
            marks.append((t['index'], at, n, s['name'], '' if only_if is None else 'ge'[want]))
            if only_if is None:
                pulses.extend((t['index'], a0, p) for a0, p in rec)
            else:
                last = next((d for d in reversed(decide) if d[1] == t['index']), None)
                if cond.get(t['index']) == (only_if, want) and last and at - last[2][-1][0] < JOIN:
                    last[2].extend(rec)                                          # one block for pulses that hang on the same outcome
                else:
                    decide.append((only_if, t['index'], rec, want))
            cond[t['index']] = None if only_if is None else (only_if, want)
            return at + n

        def record(t, s, at):
            """(cycles, [(cycle, record), ..]) of a pulse that starts at `at`."""
            f, gain, ph = float(v(s['freq'])), float(v(s['gain'])), float(v(s.get('phase') or 0))
            fw = self.freq_word(f)
            w = dict(freq=fw, phase=self.turns(ph), gain=self.gain_word(gain, s['name']))
            a = self.shaped(t, s)
            if a is None or s['style'] == 'flat_top':
                n = self.cyc(float(v(s['length'])))
                n = max(1, n) if a or n or not self.cfg.get('clocks') else 0     # (with 'clocks' a constant pulse of length 0 is none)
                a0, most = self.flat(t)
                rec, at0, left = [], at, n
                up = a[1] // 2 if a else 0
                if up:
                    if abs(n - 2 * up) < 2:                                      # the ramps alone
                        n = 2 * up
                    elif n < 2 * up + 2:
                        raise ValueError('flat_top %r: %.4f us leave no flat part between its two ramps (%.4f us)' % (s['name'], n / g, 2 * up / g))
                    rec.append((at, dict(w, env=a[0], dur=16 * up)))
                    at0, left = at + up, n - 2 * up
                while left:
                    m = min(left, most)
                    if 0 < left - m < 2:                                         # a rest too short to follow
                        m -= 2
                    rec.append((at0, dict(w, env=a0, dur=16 * m)))
                    at0, left = at0 + m, left - m
                if up:
                    at0 = at + n - up
                    rec.append((at0, dict(w, env=a[0] + up, dur=16 * up)))
            else:
                n, rec = a[1], [(at, dict(w, env=a[0], dur=16 * a[1]))]
            played[s['name']] = dict(freq=((fw / 2 ** 32) + round(f / self.fs - fw / 2 ** 32)) * self.fs, gain=w['gain'] / 32767.0, phase=ph, length=n / g)
            return n, rec

        def readout(at, over, name, phase=None, bit=None, windows=1, trace=None):
            """The readout pulse at `at` and its window(s): the end of both."""
            f = float(v(over.get('freq', ro['freq'])))
            fw, pinc, f = matched(f, self.fs, self.fsa)
            length = float(v(over.get('length', ro['length'])))
            pl = over.get('pulse_length', ro.get('pulse_length'))
            n = max(8, 8 * int(round(length * self.fsa / 8)))
            wl = n / self.fsa * g                                                # G cycles, not always whole
            trig, gap = float(v(over.get('trig_offset', ro['trig_offset']))), float(ro.get('window_gap') or 0.0)
            step = 2 * int(np.ceil((wl + gap * g) / 2 - 1e-9))
            first = 0
            L = float(v(pl)) if pl is not None else length if windows == 1 else ((windows - 1) * step + wl) / g
            s = dict(style='const', name=name, freq=f, gain=over.get('gain', ro['gain']), phase=ro.get('phase') or 0 if phase is None else phase, length=L)
            if 'phase' in over:
                s['phase'] = over['phase']
            segments, weighted = over.get('segments', ro.get('segments')), bool(over.get('weights', ro.get('weights')))
            if weighted and len(self.weights['re']) * 8 != n:
                raise ValueError('the readout weights are for a window of %.4f us, this one has %.4f us' % (len(self.weights['re']) * 8 / self.fsa, n / self.fsa))
            if segments:
                e, us, gain, ph, m = at, 0.0, float(v(s['gain'])), float(v(s['phase'] or 0)), len(marks)
                for a, b, c in segments:
                    us += float(a)
                    if at + self.cyc(us) > e:
                        e = play(self.read, dict(s, gain=gain * float(b), phase=ph + float(c), length=(at + self.cyc(us) - e) / g), e)
                marks[m:] = [(self.read['index'], at, e - at, name, '')]
                played[name].update(gain=gain, phase=ph, length=(e - at) / g)
            else:
                e = play(self.read, s, at)
            played[name]['freq'] = f
            if trace:                                                            # the pulse is as ever, the window is cut
                n, windows = 8 * trace['clocks'], trace['burst']
                wl = n / self.fsa * g
                step, first = int(round(wl)), part * windows
            for j in range(first, first + windows):
                t = at + 2 * int(round(trig * g / 2)) + j * step
                thr = int(round(bit * n * (2 if weighted else 1))) if bit is not None else (1 << 47) - 1
                wins.append(dict(t=t, pinc=pinc, phase=0, n=n, thr=thr, kind='m' if bit is None else {'ro_rst': 'r', 'ro_until': 'u'}.get(name, 'd'), length=wl, weighted=weighted))
                e = max(e, int(np.ceil(t + wl)))
            return e

        held = {}                                                                # tone -> (start, item) of a pulse that lasts as long as what is in front of it

        def release(now, end):
            for i, (t0, s) in held.items():
                n = end + self.cyc(float(s.get('guard') or 0)) - t0
                now[i] = play(self.tone(i), dict(s['pulse'], length=max(n, 1) / g), t0)
            held.clear()

        def clocks():
            """The items when every tone keeps its own time: (start of the final readout, end of everything)."""
            now, base, nm = {}, 0, 0                                             # base: where the last sync of all put those that did nothing since
            at = lambda i: now.get(i, base)                                      # noqa: E731
            read, known = self.read['index'], {}                                 # known: measurement -> (its window, when its outcome can be used)
            usable = lambda i, end, us: end + max(self.cyc(us), DECIDE + max(0, self.offsets[read] - self.offsets.get(i, 0)))      # noqa: E731
            for s in self.cfg.get('seq', []):
                ty = s['type']
                if s.get('gen') is not None or s.get('same_as'):
                    i = self.lane(self.names[s['same_as']]['gen'] if s.get('same_as') else s['gen'])
                    if i in held:
                        raise ValueError('%s is busy with the pulse behind this' % self.out_name(i))
                if ty == 'behind':
                    i = self.lane(s['pulse']['gen'])
                    held[i] = (at(i), s)
                elif ty == 'release':
                    release(now, max([base, *(x for i, x in now.items() if i not in held)]))
                elif ty in ('pulse', 'train'):
                    p = self.names[s['same_as']] if s.get('same_as') else s
                    t = self.tone(p['gen'])
                    i, t0, c = t['index'], at(t['index']), None
                    if s.get('if'):
                        w, e, us = known[s['if'][0]]
                        t0, c = max(t0, usable(i, e, us)), (w, int(s['if'][1]))
                    if cond.get(i) != c and t0 == at(i) and t0:                  # another command to the player: a little room
                        t0 += self.cyc(AFTER)
                    if ty == 'pulse':
                        now[i] = play(t, p, t0, *(c or ()))
                    else:
                        now[i], cond[i] = train(s, t0), None
                elif ty == 'either':
                    fork = dict(now), base, dict(cond)
                elif ty == 'else':
                    one = (now, base)
                    now, base, cond_ = dict(fork[0]), fork[1], fork[2]
                    cond.clear()
                    cond.update(cond_)
                elif ty == 'end':                                                # (two commands for one tone at the same time, and one of them plays)
                    a, b = one[0], dict(now)
                    now = {i: max(a.get(i, one[1]), b.get(i, base)) for i in {**a, **b}}
                    base = max(base, one[1])
                elif ty == 'trigger':
                    i = self.trig(s['out'])['target']
                    trigger(s, at(i))
                    now[i] = max(at(i), sum(trigs[i][-1][:2]))
                elif ty == 'delay' and s.get('gen') is not None:
                    i, n = self.lane(s['gen']), max(0, self.cyc(float(v(s['t']))))
                    now[i] = (max(at(i), usable(i, *known[s['if'][0]][1:])) if s.get('if') else at(i)) + n
                    if s.get('tag'):
                        tags[s['tag']] = n / g
                elif ty == 'delay' or ty == 'sync' and not s.get('gens'):
                    n = max(0, self.cyc(float(v(s.get('t', 0)))))
                    base, now = max([base, *(x for i, x in now.items() if i not in held)]) + n, {}
                    if s.get('tag'):
                        tags[s['tag']] = n / g
                elif ty == 'sync':
                    which = [self.lane(x) for x in s['gens']]
                    now.update(dict.fromkeys(which, max(at(i) for i in which)))
                elif ty == 'measure':
                    now[read] = readout(2 * -(-at(read) // 2), s, 'ro_m%d' % nm, bit=s.get('threshold'))
                    if s.get('threshold') is not None:
                        known[s['name']] = (len(wins) - 1, now[read] + self.slack.get(len(wins) - 1, 0), float(s.get('settle') or 0))
                    nm += 1
                elif ty == 'until':
                    if held:
                        raise ValueError('a reset that reads until the qubit is clearly in g cannot have a pulse behind it: nobody knows how long it takes')
                    u, n0, us = dict(wins=[], at=[]), len(wins), float(s.get('settle') or 0)
                    for j in range(s['rounds']):
                        base, now = 2 * -(-max([base, *now.values()]) // 2), {}  # (even, as windows need it: then what follows can move by whole rounds)
                        u['at'].append(base)
                        u['wins'].append(len(wins))
                        now[read] = readout(base, s, 'ro_until', bit=s['clear'])
                        known_, c = now[read] + self.slack.get(n0, 0), (len(wins) - 1, 1)      # one slack for all rounds: they stay alike
                        for p in s['pulses'][j % len(s['pulses'])]:
                            p = self.names[p['same_as']] if p.get('same_as') else p
                            t = self.tone(p['gen'])
                            i = t['index']
                            t0 = max(at(i), usable(i, known_, us))
                            if cond.get(i) != c and t0 == at(i):
                                t0 += self.cyc(AFTER)
                            now[i] = play(t, p, t0, *c)
                        now[read] = max(now[read], usable(read, known_, us))     # without a pulse the decision takes its time too
                    base, now = 2 * -(-max([base, *now.values()]) // 2), {}
                    u['at'].append(base)
                    until.append(u)
                    edge[0] = base
                    base += self.slack.get(~n0, 0)                               # (what follows needs more time than a round does: once, not in each)
                else:
                    r = self.rst
                    for j in range(r['rounds']):
                        if j and r['ef']:
                            i = self.tone(r['ef']['gen'])['index']
                            now[i] = now[read] = play(self.tone(r['ef']['gen']), r['ef'], max(at(i), at(read)))
                        now[read] = readout(2 * -(-at(read) // 2), {}, 'ro_rst', phase=r['phase'], bit=r['threshold'])
                        t = self.tone(r['pi']['gen'])
                        i = t['index']
                        now[i] = play(t, r['pi'], max(at(i), usable(i, now[read], r['read_wait'] + r['wait'])), only_if=len(wins) - 1) + self.cyc(AFTER)
                        if j + 1 < r['rounds']:
                            now[read] = max(now[read], now[i])
            return at(read), max([base, *now.values()])

        after, nm, group, tags = False, 0, None, {}
        if self.cfg.get('clocks'):
            ref, end = clocks()
        for s in [] if self.cfg.get('clocks') else self.cfg.get('seq', []):
            ty = s['type']
            if ty == 'pulse':
                p = self.names[s['same_as']] if s.get('same_as') else s
                if 'at' in s:
                    if group is None:
                        raise ValueError("pulse %r has 'at' but does not follow a pulse" % s.get('name'))
                    at = ref + self.cyc(float(v(s['at'])))
                    if at < ref:
                        raise ValueError("pulse %r: 'at' is an offset >= 0" % s.get('name'))
                else:
                    if after:
                        ref = end + self.cyc(AFTER)
                    at, group = ref, True
                end = max(end, play(self.tone(p['gen']), p, at))
                after = True
            elif ty == 'train':
                if 'at' in s:                                                    # beside the train or pulse before it
                    at = self.cyc(float(v(s['at'])))
                    if group is None or at < 0:
                        raise ValueError("train %r: 'at' is an offset >= 0 from the pulse or train before it" % s['name'])
                    end = max(end, train(s, ref + at))
                else:
                    if after:
                        ref = end + self.cyc(AFTER)
                    end = max(end, train(s, ref))
                after, group = True, True
            elif ty == 'trigger':
                trigger(s, end + self.cyc(AFTER) if after and group is None else ref)
            elif ty == 'delay':
                n = max(0, self.cyc(float(v(s['t']))))
                if s.get('tag'):
                    tags[s['tag']] = n / g
                ref = end = max(end, ref) + n
                after, group = False, None
            elif ty == 'measure':
                if after:
                    ref = end + self.cyc(AFTER)
                ref = 2 * -(-ref // 2)
                end = max(end, readout(ref, s, 'ro_m%d' % nm))
                nm, after, group = nm + 1, True, None
            else:                                                                # reset
                r = self.rst
                if after:
                    ref = end + self.cyc(AFTER)
                for j in range(r['rounds']):
                    if j and r['ef']:
                        ref = max(end, play(self.tone(r['ef']['gen']), r['ef'], ref)) + self.cyc(AFTER)
                    ref = 2 * -(-ref // 2)
                    end = readout(ref, {}, 'ro_rst', phase=r['phase'], bit=r['threshold'])
                    ref = end + max(self.cyc(r['read_wait'] + r['wait']), DECIDE)
                    end = play(self.tone(r['pi']['gen']), r['pi'], ref, only_if=len(wins) - 1)
                    ref = end = end + self.cyc(AFTER)
                after, group = False, None
        if after:
            ref = end + self.cyc(AFTER)
        ref = 2 * -(-ref // 2)
        nw = self.trace['burst'] if self.trace else int(ro.get('windows') or 1)
        end = max(end, readout(ref, {}, 'ro', windows=nw, trace=self.trace))
        if held:
            late = {}
            release(late, end)
            end = max([end, *late.values()])
        for x in wins[-nw:]:
            x['kind'] = 'f'
        for p in ro.get('with') or []:
            if p.get('type') == 'trigger':
                trigger(p, ref)
                continue
            end = max(end, play(self.tone(p['gen']), p, ref + self.cyc(float(v(p['at'])))))
        for t, x in trigs.items():
            pulses += [(t, a, dict(gain=m, dur=16 * n)) for a, n, m in trig.merge(x)]
            end = max([end] + [a + n for a, n, _ in x])
        win_t = [(w['t'] - ref) / g for w in wins[-nw:]]
        off = self.offsets
        if any(off.values()):
            hold = lambda x: [(y[0], y[1] + off.get(y[0], 0), *y[2:]) for y in x]                   # noqa: E731
            pulses, marks, loops = hold(pulses), hold(marks), hold(loops)
            decide = [(n, t, [(a + off.get(t, 0), p) for a, p in rec], want) for n, t, rec, want in decide]
            ledger = {(t, a + off.get(t, 0)): p for (t, a), p in ledger.items()}
            for w in wins:
                w['t'] += off[self.read['index']]
            end += max(off.values())
        period = 2 * int(np.ceil((end + float(self.cfg.get('relax') or 0) * g) / 2)) + 200
        lead = max(LEAD, 2000 + SEND * nw) if 1 < nw <= self.adc.get('window_queue', 4) else LEAD
        if lead > LEAD:                                                          # sent early enough, and a shot's windows only once the last one's have run
            period = max(period, 2 * (max(int(np.ceil(x['t'] + x['length'])) for x in wins) // 2) + lead + 1000)
        self._check(pulses, decide, wins)
        return dict(lead=lead, ledger=ledger, pulses=pulses, loops=loops, decide=decide, wins=wins, until=until, period=period, played=played, tags=tags, marks=marks,
                    win_t=win_t, win_length=wins[-1]['length'] / g)

    def _check(self, pulses, decide, wins):
        by = {}
        for t, at, p, need in [(*x, None) for x in pulses] + [(t, at, p, (w, want)) for w, t, rec, want in decide for at, p in rec]:
            if p['dur']:                                                         # (an entry of duration 0 only changes a phase)
                by.setdefault(t, []).append((at, at + p['dur'] // 16, need))
        for t, x in by.items():
            x.sort(key=lambda y: y[:2])
            for a, b in ((a, b) for k, a in enumerate(x) for b in x[k + 1:k + 1 + (len(x) if a[2] else 1)] if b[0] < a[1]):
                if not (a[2] and b[2] and a[2][0] == b[2][0] and a[2][1] != b[2][1]):
                    raise ValueError('two pulses on tone %s overlap: %.4f us and %.4f us after the shot\'s start' % (self.out_name(t), a[0] / self.g, b[0] / self.g))
        w = sorted((x['t'], x['length']) for x in wins)
        if any(b[0] < a[0] + a[1] - 1e-6 for a, b in zip(w, w[1:])):
            raise ValueError('two readout windows overlap')

    @staticmethod
    def _near(seg, at):
        """Whether a pulse at `at` still belongs to the event whose last segment this is."""
        if seg[3] > 1:
            return at - seg[0] - seg[2] * seg[3] < JOIN
        return at - (seg[1][-1][0] + seg[0]) < JOIN and at - seg[0] < 60000

    @staticmethod
    def _close(seg, at):
        """The segment before one that starts at `at`."""
        if seg[3] > 1:
            if seg[0] + seg[2] * seg[3] != at:
                raise Unsupported('two trains on one tone less than %d cycles apart' % JOIN)
        else:
            seg[2] = at - seg[0]
            if seg[2] < 6:                                                       # (the player fetches the next block during this one)
                raise ValueError('a train starts %d cycles after what is before it on its tone, at least 6 are needed: put a short delay between them' % seg[2])

    def behind_time(self, row):
        """(window, cycles) for what the conductor would send too late because it waited for that window's outcome, or None; on every way through the rounds
        of a reset. Of such rounds the first one's window, or ~ that for what comes after the last."""
        cpu, last, ends = None, None, [x['t'] + x['length'] for x in row['wins']]
        if not row['decide'] and not row['until']:
            return None
        group = {w: u for u in row['until'] for w in u['wins']}
        then = {}                                                                # event -> (when the conductor comes to it at the latest after leaving out what is before it, its window)
        for k, (at, op, t, x, on) in enumerate(self.blocks(row)):
            if k in then and then[k][0] > cpu:
                cpu, last = then[k]
            start = at - row['lead']
            if op in (4, 6):
                ready = ends[on[0]] + READY
                if ready >= max(start, cpu if cpu is not None else ready):
                    last = on[0]
                start = max(start, ready)
            if last is None:                                                     # (before the first wait everything is sent well ahead)
                continue
            cpu = max(start, cpu if cpu is not None else start) + (SEND if op in (2, 3) else SKIP if op == 6 else EACH)
            if op == 6:
                n, d, _ = x
                then[k + 1 + n] = max(then.get(k + 1 + n, (0, 0)), (cpu + d, last))
            elif cpu > at:
                if last in group:                                                # one slack for all rounds, and one for what follows
                    u = group[last]
                    last = u['wins'][0] if at - self.offsets.get(self.read['index'] if op in (2, 3) else t, 0) < u['at'][-1] else ~u['wins'][0]
                return last, int(np.ceil(cpu - at))
        return None

    def blocks(self, row):
        """A row's events in the order they are sent, as _blocks gives them. With rounds that end when the qubit is clearly in g each round is by itself, and
        after it (0, 6, 0, (events, cycles, windows) that are left out when its window, whose number is in `on`, says so, on)."""
        if not row['until']:
            return self._blocks(row)
        edges = [(x, u, j) for u in row['until'] for j, x in enumerate(u['at'][1:])]
        ends = [x for x, _, _ in edges]
        part = lambda t, at: bisect_right(ends, at - self.offsets.get(t, 0))     # noqa: E731
        parts = [dict(row, pulses=[], loops=[], decide=[], wins=[]) for _ in range(len(ends) + 1)]
        for x in row['pulses']:
            parts[part(*x[:2])]['pulses'].append(x)
        for x in row['loops']:
            parts[part(*x[:2])]['loops'].append(x)
        for x in row['decide']:
            parts[part(x[1], x[2][0][0])]['decide'].append(x)
        for x in row['wins']:
            parts[part(self.read['index'], x['t'])]['wins'].append(x)
        parts, out = [self._blocks(x) for x in parts], []
        for k, ev in enumerate(parts):
            out += ev
            if k < len(edges) and edges[k][2] + 2 < len(edges[k][1]['at']):
                at, u, j = edges[k]
                more = len(u['wins']) - 1 - j                                    # rounds that are left
                out.append((0, 6, 0, (sum(map(len, parts[k + 1:k + 1 + more])) + more - 1, u['at'][-1] - at, more), (u['wins'][j], 0)))
        return out

    def _blocks(self, row):
        """A row's events in the order they are sent: [(time, op, target, what)], what a window or the blocks played one after the other:
        ((entries (dt, pulse), length or None (as short as it can be), repeats), ..)."""
        ev, by = [], {}
        fix = lambda p: tuple(sorted(p.items()))                                 # noqa: E731
        loops = {}
        for t, at, n, reps in sorted(row['loops']):
            loops.setdefault(t, []).append((at, n, reps))
        cuts = {}                                                                # a conditional pulse in between: not one block
        for _, t, rec, _ in row['decide']:
            cuts.setdefault(t, []).append(rec[0][0])
        near = lambda t, seg, at: self._near(seg, at) and not any(seg[0] < x <= at and not (seg[1] and x <= seg[0] + seg[1][-1][0]) for x in cuts.get(t, ()))      # noqa: E731
        for t, at, p in sorted(row['pulses'], key=lambda x: (x[0], x[1])):
            b, inside = by.setdefault(t, []), next((x for x in loops.get(t, ()) if x[0] <= at < x[0] + x[1] * x[2]), None)
            # b: [[start, [segment, ..]], ..], a segment [start, entries, length, reps]; the segments of one event follow each other without a gap
            if inside:
                t0, n, reps = inside
                if at >= t0 + n:                                                 # a later pass of the same block
                    continue
                if not (b and b[-1][1][-1][0] == t0 and b[-1][1][-1][3] == reps):
                    seg = [t0, [], n, reps]
                    if b and near(t, b[-1][1][-1], t0):
                        self._close(b[-1][1][-1], t0)
                        b[-1][1].append(seg)
                    else:
                        b.append([t0, [seg]])
                b[-1][1][-1][1].append((at - t0, fix(p)))
            elif b and near(t, b[-1][1][-1], at):
                seg = b[-1][1][-1]
                if seg[3] > 1:
                    seg = [seg[0] + seg[2] * seg[3], [], None, 1]
                    b[-1][1].append(seg)
                seg[1].append((at - seg[0], fix(p)))
            else:
                b.append([at, [[at, [(0, fix(p))], None, 1]]])
        for t, bs in by.items():
            ev += [(at, 1, t, tuple((tuple(e), n, reps) for _, e, n, reps in segs), None) for at, segs in bs]
        for i, t, rec, want in row['decide']:
            ev.append((rec[0][0], 4, t, ((tuple((at - rec[0][0], fix(p)) for at, p in rec), None, 1),), (i, want)))
            if len(rec) and rec[-1][0] - rec[0][0] > 60000:
                raise Unsupported('a reset pulse longer than 100 us')
        for x in row['wins']:
            ev.append((x['t'], 3 if x['kind'] in 'rdu' else 2, self.adc['target'], (x['pinc'], x['phase'], x['n'], x['thr'], int(x['weighted'])), None))
        ev.sort(key=lambda e: (e[0], e[1]))
        k = 0
        while k < len(ev):                                                       # the conductor sends nothing while it waits for an outcome: what is due soon goes first
            if ev[k][1] == 4:
                busy, first, keep, j = {ev[k][2]}, [], [], k + 1                 # (what comes after on the same tone stays after)
                while j < len(ev) and ev[j][0] <= ev[k][0] + AHEAD:
                    e = ev[j]
                    if e[1] == 4 or e[2] in busy:
                        busy.add(e[2])
                        keep.append(e)
                    else:
                        first.append(e)
                    j += 1
                ev[k:j] = first + [ev[k]] + keep
                k += len(first)
            k += 1
        return ev


def gaps(row, clear):
    """What the rounds of a shot leave out, [(from, to), ..] in cycles before the offsets; clear(window): whether its outcome ends the rounds."""
    out = []
    for u in row['until']:
        j = next((j for j, w in enumerate(u['wins'][:-1]) if clear(w)), None)
        if j is not None:
            out.append((u['at'][j + 1], u['at'][-1]))
    return out


def earlier(cut, at):
    """How much earlier something at cycle `at` (before the offsets) comes because of these gaps; None: it is left out."""
    return None if any(a <= at < b for a, b in cut) else sum(b - a for a, b in cut if at >= b)


def matched(f, fs_dac, fs_adc):
    """top.matched_words, with the frequency that is played."""
    from . import top
    gw, rw, fr = top.matched_words(f, fs_dac, fs_adc)
    return gw, rw, fr


def chain(blocks, segs):
    """The segments of an event in the block table {(entries, length, repeats, next block): index}, the last one first: index of the first."""
    then = None
    for e, n, reps in reversed(segs):
        then = blocks.setdefault((e, n, reps, then), len(blocks))
    return then


class Chunk:
    """Some rows and the tables that play them."""

    def __init__(self, comp, first):
        self.c, self.first, self.rows, self.ev = comp, first, [], []
        self.pulses, self.blocks, self.tpl, self.words, self.nwin = {}, {}, {}, 0, 0

    def add(self, row):
        """Take one more row if everything still fits."""
        ev = self.c.blocks(row)
        pu = {t: dict(x) for t, x in self.pulses.items()}
        bl = {t: dict(x) for t, x in self.blocks.items()}
        tp = dict(self.tpl)
        for _, op, t, x, _ in ev:
            if op == 6:
                continue
            if op in (1, 4):
                p, b = pu.setdefault(t, {}), bl.setdefault(t, {})
                for e, _, _ in x:
                    for _, w in e:
                        p.setdefault(w, len(p))
                chain(b, x)
            else:
                tp.setdefault(x, len(tp))
        words = self.words + 2 + 2 * len(ev)
        room = (self.c.desc['conductor']['memory_kb'] * 1024 - PARAMS - EVENTS) // 4
        nwin = self.nwin + len(row['wins'])
        if (any(len(p) > MOST['pulses'] for p in pu.values()) or any(len(b) > MOST['blocks'] or sum(len(k[0]) for k in b) > MOST['entries'] for b in bl.values())
                or len(tp) > self.c.adc['templates'] or words > room or nwin > RESULTS):
            return False
        self.pulses, self.blocks, self.tpl, self.words, self.nwin = pu, bl, tp, words, nwin
        self.rows.append(row)
        self.ev.append(ev)
        return True

    def finish(self, player_cfg):
        """tables {tone: Tables}, templates [(pinc, phase, n, thr, weights on)], events (words)."""
        self.tables = {}
        for t in {**self.blocks}:
            tb = self.tables[t] = Tables(player_cfg(t))
            for w in self.pulses[t]:
                tb.pulse(**dict(w))
            for b, n, reps, then in self.blocks[t]:
                tb.block([(self.pulses[t][w], dt) for dt, w in b], length=n or max(8, b[-1][0] + 2), reps=reps, **({} if then is None else dict(next=Fixed(then))))
        self.templates = list(self.tpl)
        self.events, second = [], (self.c.second is not None) << 29               # with second bits on, every op 3 asks for both of its bits
        for row, ev in zip(self.rows, self.ev):
            self.events += [len(ev), row['period']]
            bits, n, used = [], 0, set()                                         # windows with an outcome, in the order they are sent; those a pulse has asked for
            round_ = {w for u in row['until'] for w in u['wins']}
            for at, op, t, x, on in ev:
                if op == 6:                                                      # (its window is the last that was sent)
                    n_, d, more = x
                    if n_ >= 1 << 16 or d >= 1 << 24:
                        raise Unsupported('the rounds of a reset take longer than %.0f us' % ((1 << 24) / self.c.g))
                    self.events += [6 | n_ << 4 | 1 << 28, d | more << 24]
                    continue
                if op == 4:
                    back = len(bits) - 1 - bits.index(on[0])
                    if back > 63:
                        raise Unsupported('a condition on a measurement more than 63 measurements ago')
                    if back or on[1] == 0 or on[0] in used or on[0] in round_:
                        op = 5 | back << 20 | (on[1] == 0) << 28 | (on[0] in round_) << 29      # (of a round: the second bit, excited)
                    used.add(on[0])
                elif op != 1:
                    bits += [n] if op == 3 else []
                    n += 1
                    op |= second if op == 3 else 0
                self.events += [op | t << 4 | (chain(self.blocks[t], x) if op in (1, 4) or op & 15 == 5 else self.tpl[x]) << 12, at]
        return self

    def params(self, passes):
        return [passes * len(self.rows), max(r['lead'] for r in self.rows), len(self.rows)]

    def expected(self, passes):
        """(tags, window times after the first one's (G), pulses per tone without the conditional ones, those [(window, tone, pulses, outcome they need)], seconds).
        With rounds that may be left out: as if none were, see follow."""
        tags, t, T, n, count, cond = [], [], 0, 0, {k: 0 for k in self.tables}, []
        for _ in range(passes):
            for row, ev in zip(self.rows, self.ev):
                first = n
                for at, op, tg, x, on in ev:
                    if op == 1:
                        count[tg] += sum(reps * sum(dict(w)['dur'] > 0 for _, w in e) for e, _, reps in x)                  # (an entry that only changes a phase is not counted)
                    elif op == 6:
                        continue
                    elif op == 4:
                        cond.append((first + on[0], tg, sum(dict(w)['dur'] > 0 for _, w in x[0][0]), on[1]))
                    else:
                        tags.append((0x8000 | (n & 0x3ff) << 4 if self.c.second is None else 0xA200 | (n & 31) << 4) if op == 3 else 0x4000 | (n & 0x1ff) << 4 | 4)
                        t.append(T + at)
                        n += 1
                T += row['period']
        return tags, np.array(t) - t[0], count, cond, T / (self.c.g * 1e6)

    def follow(self, passes, rr):
        """What a run with these results (dicts with I and bit) has to be when the rounds of a reset end early: dict(tag, t: as expected gives them, pulses: played per
        tone, keep: which of the planned windows they are, shots: per row and pass (its windows' bits {window: (first, second)}, its gaps, cycles the shot began earlier)).
        Results that are missing count as clear: then more windows are planned than came."""
        tags, t, _, _, _ = self.expected(passes)
        keep, at, count, shots, lost, n, off = [], [], dict.fromkeys(self.tables, 0), [], 0, 0, self.c.offsets
        fixed = self.__dict__.setdefault('_fixed', {})                           # (row, gaps) -> the pulses that hang on nothing
        for _ in range(passes):
            for q, row in enumerate(self.rows):
                bits, out, last = {}, set(), {w: u['wins'] for u in row['until'] for w in u['wins']}
                for w in range(len(row['wins'])):
                    if w in out:
                        continue
                    x = rr[len(keep)] if len(keep) < len(rr) else dict(I=-1 << 60, bit=0)
                    bits[w] = b = (int(x['bit']), int(x['I'] >= self.c.second))
                    if w in last and not b[0]:
                        out.update(v for v in last[w] if v > w)
                    keep.append(n + w)
                cut = gaps(row, lambda w: not bits[w][0])
                at += [t[n + w] - lost - earlier(cut, row['wins'][w]['t'] - off[self.c.read['index']]) for w in bits]
                if (q, *cut) not in fixed:
                    fixed[(q, *cut)] = [(i, sum(1 for j, a, p in row['pulses'] if j == i and p['dur'] and earlier(cut, a - off.get(i, 0)) is not None)) for i in self.tables]
                for i, k in fixed[(q, *cut)]:
                    count[i] += k
                for w, i, rec, need in row['decide']:
                    if w in bits and bits[w][w in last] == need:
                        count[i] += sum(p['dur'] > 0 for _, p in rec)
                shots.append((bits, cut, lost))
                lost += sum(b - a for a, b in cut)
                n += len(row['wins'])
        return dict(tag=[tags[k] for k in keep], t=np.array(at), pulses=count, keep=np.array(keep), shots=shots)


class Plan:
    def __init__(self, desc, cfg, player_cfg):
        self.c, self.cfg = c, cfg = Compiler(desc, cfg), cfg
        rows = lambda: [c.row(0, 0, j) for j in range(c.trace['rows'])] if c.trace else [c.row(k, k2) for k in range(c.steps) for k2 in range(c.steps2)]      # noqa: E731
        self.rows = rows()
        for _ in range(60):
            late = [x for x in map(c.behind_time, self.rows) if x]
            if not late:
                break
            for w in {x[0] for x in late}:
                c.slack[w] = c.slack.get(w, 0) + 2 * -(-max(n for v, n in late if v == w) // 2)
            self.rows = rows()
        else:
            raise Unsupported('QICK II backend: too much hangs on outcomes here for the conductor to keep up; put waits between')
        self.reps, self.rounds = int(cfg['reps']), int(cfg.get('rounds') or 1)
        if c.trace:                                                              # labdev counts a trace's shots in rounds of one
            self.reps, self.rounds = self.reps * self.rounds, 1
        self.chunks = []
        for i, r in enumerate(self.rows):
            if not self.chunks or not self.chunks[-1].add(r):
                self.chunks.append(Chunk(c, i))
                if not self.chunks[-1].add(r):
                    raise Unsupported('QICK II backend: one point of this sequence does not fit the tables (%d events, %d windows)' % (len(c.blocks(r)), len(r['wins'])))
        for ch in self.chunks:
            ch.finish(player_cfg)
        self.envelopes = {t: np.concatenate(e['data']) for t, e in c.env.items()}
        players = sorted({t for ch in self.chunks for t in ch.tables})
        self.tones, self.trigs = [t for t in players if t < len(desc['tones'])], [t for t in players if t >= len(desc['tones'])]
        self.freqs = {}                                                          # per DAC channel, for its Nyquist zone
        for ch in self.chunks:
            for t in set(ch.pulses) & set(self.tones):
                self.freqs.setdefault(desc['tones'][t]['channel'], set())
        for r in self.rows:
            for name, p in r['played'].items():
                if 'freq' not in p:                                              # a trigger, or a train as a whole
                    continue
                s = c.names.get(name)
                self.freqs[(c.tone(s['gen']) if s else c.read)['channel']].add(p['freq'])

    @property
    def x(self):
        """What was played at each point of the outer sweep."""
        xp, rows = self.cfg.get('x'), self.rows[::self.c.steps2]
        if not xp:
            return None
        if xp[0] == 'time':
            return np.array([r['tags'][xp[1]] for r in rows])
        if xp[0] == 'pulse':
            return np.array([r['played'][xp[1]][xp[2]] for r in rows])
        if xp[0] == 'measure':
            n = sum(s['type'] == 'measure' for s in self.cfg.get('seq', []))
            k = int(xp[1]) % (n + 1)
            return np.array([r['played']['ro' if k == n else 'ro_m%d' % k]['length' if xp[2] == 'pulse_length' else xp[2]] for r in rows])
        raise Unsupported('QICK II backend: x = %r' % (xp,))

    def seconds(self, reps):
        return reps * sum(r['period'] for r in self.rows) / (self.c.g * 1e6)

    def runs(self, reps):
        """How many runs the board makes of them: the readout's memory holds RESULTS windows."""
        return sum(-(-reps // max(1, RESULTS // ch.nwin)) for ch in self.chunks)


def mean(plan, z):
    """The final readout's average at each point: x of on_round."""
    nw = int(plan.c.ro.get('windows') or 1)
    return z[:, :, -nw:].mean(-1).mean(0)


def collect(plan, z):
    """qexp.run's output from z: complex (reps, points, windows of a shot), per sample."""
    cfg, c = plan.cfg, plan.c
    if c.trace:
        return dict(collect_trace(plan, z), **collect_rounds(plan, z))
    nw, kinds = int(c.ro.get('windows') or 1), [w['kind'] for w in plan.rows[0]['wins']]
    ridx, keep = [k for k, x in enumerate(kinds) if x == 'r'], [k for k, x in enumerate(kinds) if x not in 'ru']
    more, rst, wz, z = collect_rounds(plan, z), z[:, :, ridx], z[:, :, len(kinds) - nw:], z[:, :, keep]
    if 'windows' in c.ro:
        z = np.concatenate([z[:, :, :-nw], wz.mean(-1, keepdims=True)], -1)
    m = z.mean(0).T                                                              # (readouts, points)
    out = dict(i=m[-1].real, q=m[-1].imag, **more)
    if ridx:
        r = rst.mean(0).T
        out.update(reset_i=r.real, reset_q=r.imag)
    if len(m) > 1:
        out.update(reads_i=m.real, reads_q=m.imag)
    if c.weights:
        out.update(weights_hash=np.array(c.weights['hash']), weights_n=c.weights['n'], weights_scale=c.weights['scale'], weights_readouts=sum(w['weighted'] for w in plan.rows[0]['wins']))
    if plan.x is not None:
        out['x'] = plan.x
    if 'windows' in c.ro:
        w, r0 = wz.mean(0).T, plan.rows[0]
        out.update(win_i=w.real, win_q=w.imag, windows=nw, win_length=r0['win_length'], win_t=np.array(r0['win_t']))
        out['win_gap'] = float(np.min(np.diff(out['win_t']))) - out['win_length'] if nw > 1 else 0.0
    if cfg.get('shots'):
        lead = (len(z),) + ((c.steps,) if cfg.get('steps') else ()) + ((c.steps2,) if cfg.get('steps2') else ())
        out['shots_correction'] = np.array([1.0, 0.0, 0.0])
        sh = lambda a: a.reshape(lead + a.shape[-1:])                            # noqa: E731
        if ridx:
            out.update(shots_reset_i=sh(rst).real, shots_reset_q=sh(rst).imag)
        if 'windows' in c.ro:
            out.update(shots_win_i=sh(wz).real, shots_win_q=sh(wz).imag)
        out.update(si=z[:, :, -1].real.ravel(), sq=z[:, :, -1].imag.ravel())
        if z.shape[-1] > 1:
            out.update(shots_i=sh(z).real, shots_q=sh(z).imag)
    return out


def collect_rounds(plan, z):
    """Of the resets that read until the qubit is clearly in g: rounds and gave_up (resets, points), the mean number of rounds and the fraction of the shots whose last
    one was not clear; until_i, until_q, until_n (rounds of all of them, points): the average of each round over the shots that had it, and how many those
    are. With shots: shots_rounds, shots_gave_up (.., resets), shots_until_i, shots_until_q (.., rounds), nan for what was left out."""
    row, c, cfg = plan.rows[0], plan.c, plan.cfg
    if not row['until']:
        return {}
    n, gave = [], []
    for u in row['until']:
        x, w = z[:, :, u['wins']], row['wins'][u['wins'][0]]
        n.append(np.isfinite(x.real).sum(-1))
        last = np.take_along_axis(x.real, n[-1][..., None] - 1, -1)[..., 0]
        gave.append(np.rint(last * w['n'] * (2 if w['weighted'] else 1)) >= w['thr'])      # (as the readout compares it: the whole sum)
    n, gave, x = np.stack(n, -1), np.stack(gave, -1), z[:, :, [w for u in row['until'] for w in u['wins']]]
    had = np.isfinite(x.real)
    k = had.sum(0)
    m = np.where(k, np.where(had, x, 0).sum(0) / np.maximum(k, 1), np.nan).T
    out = dict(rounds=n.mean(0).T, gave_up=gave.mean(0).T, until_i=np.where(k.T, m.real, np.nan), until_q=np.where(k.T, m.imag, np.nan), until_n=k.T)
    if cfg.get('shots'):
        lead = (len(z),) + ((c.steps,) if cfg.get('steps') else ()) + ((c.steps2,) if cfg.get('steps2') else ()) if not c.trace else z.shape[:2]
        out.update({'shots_' + a: b.reshape(lead + b.shape[-1:]) for a, b in dict(rounds=n, gave_up=gave, until_i=x.real, until_q=np.where(had, x.imag, np.nan)).items()})
    return out


def collect_trace(plan, z):
    """The same for a trace: x (us, start of each bin from the start of the window), i, q; with shots trace_i, trace_q (shots, bins)."""
    tr = plan.c.trace
    z = z[:, :, -tr['burst']:].reshape(len(z), -1)[:, :tr['bins']]
    dt, m = tr['clocks'] * 8 / plan.c.fsa, z.mean(0)
    out = dict(x=np.arange(tr['bins']) * dt, i=m.real, q=m.imag, dt=dt)
    if plan.cfg.get('shots'):
        out.update(trace_i=z.real, trace_q=z.imag, reps_per_round=len(z), rounds=1)
    return out
