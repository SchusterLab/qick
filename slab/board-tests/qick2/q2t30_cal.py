#!/usr/bin/env python3
"""Q2T30 calibrate a qubit from nothing with the readouts' integrated results: level, frequencies, pi pulse, coherence, single shots.

For images without a raw ADC capture and without an on-chip averager: every shot gives one I + jQ of the window, averaged here. Two layouts:
the readout pulse has a tone of its own (setups/bf5.toml), or one player plays the gates and the readout pulse (setups/bf1-four-chips.toml,
readout in phase frame 1). A readout pulse longer than the envelope memory is one flat piece over and over, as in q2t29_lanes.

Steps (--steps, in this order; each prints the value to use next and hands it to the steps after it):
  level   the readout tone at --level-amps, and off: received level (|I + jQ| per sample, in ADC LSB and as a fraction of full scale), noise per
          sample. --level-ref DBFS AMP: the difference to a reference that received DBFS at amplitude AMP
  rspec   readout frequency scan over --rspec-span; a resonance on a background with the line's delay
  qspec   qubit frequency scan over --qspec-span with a flat pulse of --qspec-us and --qspec-amp; then the line itself, finer, at 1/4 and 1/16 of the amplitude
  rabi    amplitude scan 0 .. --rabi-max of one Gaussian pulse (4 sigma long, --sigma-ns, DRAG with --drag-ns), then again over the first maximum
  ramsey  two half pulses, the second one's phase advancing at --detune: the exact frequency, T2*
  drag    the DRAG factor (--drag-ns) for which a pi pulse's axis is not tilted, +- --drag-span around the start value, from pairs of pi and -pi
  fine    the amplitudes of the 90 and of the 180 degree pulse, each from trains of up to 33 pulses (on a line that saturates, half
          the amplitude turns more than half as far)
  t1      pi pulse and wait
  shots   single shots prepared in g and e: rotation angle, threshold, histograms, fidelity; then again with the angle and the threshold in the
          readout's template, and the readout's own bits counted
level and rspec do not play the qubit tone: with a readout tone of its own only the readout's DAC is driven.

One qubit from the arguments, or several one after the other from --lanes FILE (the file of q2t29_lanes; here every value may be missing, and then
the argument counts). --write-lanes FILE: the results as a lane for q2t29_lanes (other lanes in the file stay). T2 echo is not measured here: the
file gets the smaller of 2 T1 and 1.5 T2* and says so.

Checked in every run: each window's time and tag, each player's number of pulses, every flag. Dry run: every row on the image's emulator, pulse by
pulse, with a simulated qubit and line behind it, whose planted values must come back. --dry-fault tone (the starts go to another player) |
late (commands sent too late) | swap (two qubits' cables exchanged, --lanes with two or more) must be seen.
"""
import json
import os
import sys

import numpy as np

import q2_fit as F
import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1

STEPS = ('level', 'rspec', 'qspec', 'rabi', 'ramsey', 'drag', 'fine', 't1', 'shots')
NEED_DRIVE = ('qspec', 'rabi', 'ramsey', 'drag', 'fine', 't1', 'shots')
TAIL = 40                                    # G cycles between the end of the drive and the readout pulse, at least
LEAD = 2500                                  # G cycles the commands of a shot are ahead
SHOTS, ROWS, TEMPLATES = 1000, 48, 16         # of one run: results (the readout's memory holds 1024), rows, frequencies
FS = 32768.0                                 # ADC full scale, LSB
# a tone of A LSB at the ADC gives |I + jQ| = 32 A per sample; noise of s LSB rms gives 64 s sqrt(n / 2) in I and in Q
TONE_GAIN, NOISE_GAIN = 32.0, 64.0
VALUES = ('f_q', 'pi_amp', 'half_amp', 'sigma_ns', 'drag_ns', 'f_r', 'amp_r', 'read_us', 'woff_ns', 'window_ns', 't1_us')


def add_args(p):
    p.add_argument('--steps', nargs='+', default=list(STEPS), choices=STEPS)
    p.add_argument('--keep-going', action='store_true', help='go on with a qubit after a step that found nothing')
    p.add_argument('--lanes', default=None, help='qubits with starting values, as for q2t29_lanes: a JSON file, or the JSON text itself')
    p.add_argument('--only', nargs='+', default=None, metavar='NAME', help='only these of the file')
    p.add_argument('--write-lanes', default=None, metavar='FILE', help='write the results as lanes for q2t29_lanes')
    p.add_argument('--name', default='q', help='name of the qubit')
    p.add_argument('--drive-tone', default=None, help='tone of the gates (required with several drive channels, unless only level and rspec are asked for)')
    p.add_argument('--read-tone', default=None, help="tone of the readout pulse (default: the image's only readout tone; if it has none, the drive tone)")
    p.add_argument('--readout', default=None, help='readout, name or index (default: the only one, or the one with the name of the tone)')
    p.add_argument('--freq-q', type=float, default=None, help='qubit frequency, MHz')
    p.add_argument('--freq-r', type=float, default=None, help='readout frequency, MHz')
    p.add_argument('--amp-r', type=float, default=Q.DEFAULT_AMP, help='readout amplitude (default %(default)s)')
    p.add_argument('--pi-amp', type=float, default=None, help='pi amplitude, if rabi is not run')
    p.add_argument('--half-amp', type=float, default=None, help='amplitude of the 90 degree pulse (default half of the pi amplitude; the step fine measures it)')
    p.add_argument('--drag-span', type=float, default=2.0, help='drag: scan of --drag-ns, this far to both sides, ns')
    p.add_argument('--drag-pairs', type=int, nargs='+', default=[2, 8], metavar='N', help='drag: pairs of pi and -pi, one scan each, finer from scan to scan')
    p.add_argument('--drag-points', type=int, default=7)
    p.add_argument('--sigma-ns', type=float, default=20.0)
    p.add_argument('--drag-ns', type=float, default=0.0, help='DRAG: the Q part is this times the slope of the I part')
    p.add_argument('--read-us', type=float, default=0.9, help='readout pulse')
    p.add_argument('--woff-ns', type=float, default=300.0, help='window start after the pulse start (converters and cables)')
    p.add_argument('--window-ns', type=float, default=600.0)
    p.add_argument('--gap-ns', type=float, default=0.0, help='added between the last gate and the readout (at least %d G cycles there)' % TAIL)
    p.add_argument('--t1-us', type=float, default=50.0, help='rough T1: delays and the wait between shots')
    p.add_argument('--relax-us', type=float, default=None, help='from a readout to the next shot (default 5 x T1; level, rspec: --relax-read-us)')
    p.add_argument('--relax-read-us', type=float, default=20.0)
    p.add_argument('--level-amps', type=float, nargs='+', default=None, help='default: 1, 1/2, 1/4 and 1/8 of --amp-r')
    p.add_argument('--level-freq', type=float, default=None, help='MHz (default --freq-r)')
    p.add_argument('--level-ref', type=float, nargs=2, default=None, metavar=('DBFS', 'AMP'))
    p.add_argument('--rspec-span', type=float, default=4.0, help='MHz')
    p.add_argument('--qspec-span', type=float, default=40.0, help='MHz')
    p.add_argument('--qspec-us', type=float, default=5.0)
    p.add_argument('--qspec-amp', type=float, default=0.02)
    p.add_argument('--rabi-max', type=float, default=None, help='largest amplitude (default 2.5 x --pi-amp, else 0.8)')
    p.add_argument('--ramsey-us', type=float, default=15.0, help='longest wait')
    p.add_argument('--detune', type=float, default=None, help='MHz (default: 8 turns over --ramsey-us)')
    p.add_argument('--points', type=int, nargs=5, default=[61, 81, 41, 61, 31], metavar=('RSPEC', 'QSPEC', 'RABI', 'RAMSEY', 'T1'))
    p.add_argument('--avg', type=int, nargs=6, default=[200, 100, 200, 300, 300, 300], metavar=('LEVEL', 'RSPEC', 'QSPEC', 'RABI', 'RAMSEY', 'T1'),
                   help='shots per point')
    p.add_argument('--shots', type=int, default=4000, help='shots: per prepared state')
    p.add_argument('--max-min', type=float, default=60.0, help='take no new run after this many minutes per qubit')
    p.add_argument('--program', default=None, help='the conductor program (default: s3_cal.hex of the bundle, or built here)')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2], help='Nyquist zone of the readout DAC (default: from the frequency)')
    p.add_argument('--drive-zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--seed', type=int, default=30)
    p.add_argument('--fake-compress', type=float, default=0.0, help='dry run: the drive line saturates, rotation ~ a / (1 + this x (a / pi amplitude)^2); BF5: about 0.015')
    p.add_argument('--dry-fault', default=None, choices=['tone', 'late', 'swap'])


def even(x):
    return 2 * int(np.ceil(x / 2))


# ------------------------------------------------------------------------------------------------ one qubit
class Qubit:
    """Settings of a qubit, its tables and its shots."""

    def __init__(self, board, args, res, spec, k, words):
        self.board, self.args, self.res, self.spec, self.k = board, args, res, spec, k
        q2, d = board.q2, board.desc
        self.name, self.log = spec['name'], {}
        for x in VALUES:
            setattr(self, x, spec[x] if spec.get(x) is not None else getattr(args, dict(f_q='freq_q', f_r='freq_r').get(x, x)))
        self.t_drv, self.t_read, self.ro = spec['drive'], spec['read'], spec['ro']
        self.shared = self.t_drv is not None and self.t_drv['index'] == self.t_read['index']
        self.g, self.fs, self.fs_adc = d['clocks']['G_MHz'] / 1e3, d['clocks']['dac_fs_MSps'] / 1e3, d['clocks']['adc_fs_MSps']
        if self.f_r is None or (self.t_drv is not None and self.f_q is None):
            if not board.fake:
                raise Q.Abort('%s: --freq-r%s required on a board (MHz)' % (self.name, '' if self.t_drv is None else ' and --freq-q are'))
            self.f_r, self.f_q = self.f_r or 750.0, self.f_q or 3000.0
        self.phase, self.thr = 0, (1 << 47) - 1
        self.rng = np.random.default_rng([args.seed, k])
        self.nsamp = 8 * int(round(self.window_ns * self.fs_adc / 8000.0))
        self.woff = 2 * (int(round(self.woff_ns * self.g)) // 2)
        self.wend = self.woff + self.nsamp // 4
        self.layout()
        if self.woff + self.nsamp // 4 > self.rlen + 400:
            raise Q.Abort('%s: the window ends %.0f ns after the readout pulse: --window-ns, --woff-ns or --read-us' % (self.name, (self.wend - self.rlen) / self.g))
        self.words = words
        S1.clean_start(board, res, self.ro['index'])
        self.run = S1.Runner(board, args, res, self, words, [])
        self.fake = Fake(self) if board.fake else None

    def layout(self):
        """Envelope memories: the gate and a flat piece for the drive; a flat piece for the readout pulse (the same one on a shared player)."""
        q2 = self.board.q2
        env = QQ.drag_env(self.sigma_ns, self.fs, self.drag_ns)
        if np.abs(env.imag).max() > 32767:
            raise Q.Abort('%s: --drag-ns is too large' % self.name)
        self.L = len(env) // 16                                                  # a gate, G cycles
        self.env = {}
        if self.t_drv is not None:
            mem = self.t_drv['generator']['env_words']
            self.flat = min(mem - self.L, 256)
            if self.flat < 48:
                raise Q.Abort('%s: a gate of %d words leaves no room in the envelope memory of %s (%d)' % (self.name, self.L, self.t_drv['name'], mem))
            self.env[self.t_drv['index']] = np.concatenate([env, np.full(16 * self.flat, 32767.0)])
        if not self.shared:
            self.rflat = min(self.t_read['generator']['env_words'], 256)
            self.env[self.t_read['index']] = np.full(16 * self.rflat, 32767.0 + 0j)
        else:
            self.rflat = self.flat
        self.nread, self.rpiece = self.pieces(self.read_us, self.rflat)
        self.rlen = self.nread * self.rpiece
        for t, e in self.env.items():
            q2.load_envelope(t, np.round(e.real).astype(int), np.round(e.imag).astype(int))
        if getattr(self, 'fake', None):
            self.fake.new_envelope()

    def pieces(self, us, most):
        """A flat pulse as equal pieces back to back: (how many, G cycles of one)."""
        n = max(24, int(round(us * 1e3 * self.g)))
        k = -(-n // most)
        return k, -(-n // k)

    # -------------------------------------------------------------------------------- rows
    @property
    def half(self):
        return self.half_amp or self.pi_amp / 2

    def gate(self, amp, deg=0.0, freq=None):
        return dict(freq=self.board.q2.freq_word(freq or self.f_q), phase=QQ.turns(deg), gain=self.board.gain_word(amp), env=0, dur=16 * self.L, frame=0)

    def row(self, x, drive=(), wait=0, read=True, f_r=None, amp_r=None):
        """drive: [(pulse, G cycles to the next one, times)]; wait: G cycles more between the last gate and the readout."""
        fw, pinc, f = self.board.q2.matched_freq_words(f_r or self.f_r)
        r = dict(x=x, drive=list(drive), pinc=pinc, f=f, phase=self.phase, thr=self.thr, read=None)
        if read:
            r['read'] = dict(freq=fw, phase=0, gain=self.board.gain_word(self.amp_r if amp_r is None else amp_r), env=self.L if self.shared else 0,
                             dur=16 * self.rpiece, frame=int(self.shared))
        r['len'] = sum(n * m for _, n, m in r['drive'])
        r['D'] = even(r['len'] + max(TAIL, int(round(self.args.gap_ns * self.g))) + wait) if r['drive'] else 0
        return r

    def chunk(self, rows):
        """Tables, templates and program parameters of some rows."""
        from qick.qick2.player_emu import Fixed, Tables
        q2 = self.board.q2
        tabs = {t: Tables(q2.player_cfg(t)) for t in self.env}
        pulses, blocks, tpl, par = {}, {}, {}, []

        def pulse(t, p):
            key = (t,) + tuple(sorted(p.items()))
            if key not in pulses:
                pulses[key] = tabs[t].pulse(**p)
            return pulses[key]

        def chain(t, steps):
            """Blocks that play the steps one after the other; the first one's number."""
            key = (t,) + tuple((pulse(t, p), n, m) for p, n, m in steps)
            if key not in blocks:
                nx = {} if len(steps) == 1 else dict(next=Fixed(chain(t, steps[1:])))
                blocks[key] = tabs[t].block([(key[1][0], 0)], length=steps[0][1], reps=steps[0][2], **nx)
            return blocks[key]
        for r in rows:
            i = tpl.setdefault((r['pinc'], r['phase'], r['thr']), len(tpl))
            w = i << 16
            if r['drive']:
                w |= chain(self.t_drv['index'], r['drive']) | 1 << 24
            if r['read']:
                w |= chain(self.t_read['index'], [(r['read'], self.rpiece, self.nread)]) << 8 | 1 << 25
            par += [w, r['D']]
        for t in tabs:                                                           # a player that has nothing to do
            if not tabs[t].blocks:
                tabs[t].block([], length=64)
        return dict(rows=rows, tabs=tabs, tpl=tpl, par=par)

    def params(self, c, n, relax):
        t = self.t_drv or self.t_read
        return [n, relax, LEAD, self.woff, t['index'], self.t_read['index'], self.ro['target'], len(c['rows'])] + c['par']

    def acquire(self, rows, avg, what, relax_us=None):
        """Averages ``avg`` shots of each row, the rows in turn in a random order. [I + jQ of every shot] per row, and the bits."""
        relax_us = relax_us or self.args.relax_us or 5 * self.t1_us
        relax = even(max(relax_us * 1e3 * self.g, max(self.wend, self.rlen) + LEAD + 3000))
        order, chunks, now, seen = self.rng.permutation(len(rows)), [], [], set()
        for i in order:
            key = (rows[i]['pinc'], rows[i]['phase'], rows[i]['thr'])
            if len(now) == ROWS or len(seen | {key}) > TEMPLATES:
                chunks.append(now)
                now, seen = [], set()
            now.append(i)
            seen.add(key)
        chunks = [(c, self.chunk([rows[i] for i in c]), [0]) for c in chunks + [now]]
        secs = avg * sum(r['D'] + relax for r in rows) / (self.g * 1e9)
        print('%s: %d rows x %d shots, about %.0f s of play and %.0f s to read the results' % (what, len(rows), avg, secs, avg * len(rows) * 9 * self.board.io['read']))
        z, bits, short = [[] for _ in rows], [[] for _ in rows], False
        while any(done[0] < avg for _, _, done in chunks) and not short:
            for idx, c, done in chunks:
                m = min(SHOTS // len(idx), avg - done[0])
                if m <= 0:
                    continue
                if self.run.out_of_time():
                    short = True
                    break
                rr = self.play(c, m, relax, what)
                if rr is None:
                    if len(self.run.bad) > 3:
                        raise Q.Abort('%s: more than three runs with a fault' % what)
                    done[0] += m                                                 # a run with a fault is not used
                    continue
                v = np.array([complex(r['I'], r['Q']) for r in rr]).reshape(m, len(idx))
                b = np.array([r['bit'] for r in rr]).reshape(m, len(idx))
                for j, i in enumerate(idx):
                    z[i].append(v[:, j])
                    bits[i].append(b[:, j])
                done[0] += m
        if short:
            self.res.note('%s %s: stopped by --max-min' % (self.name, what))
        if any(not x for x in z):
            raise Q.Abort('%s: no result for some rows (faults, or --max-min)' % what)
        return [np.concatenate(x) for x in z], [np.concatenate(x) for x in bits]

    def play(self, c, m, relax, what):
        rows, q2 = c['rows'], self.board.q2
        n = m * len(rows)
        D = np.array([r['D'] for r in rows])
        gap = np.tile(D + relax, m)
        t = np.cumsum(gap) - gap[0]
        want = {i: 0 for i in c['tabs']}
        for r in rows:
            if r['drive']:
                want[self.t_drv['index']] += m * sum(k for _, _, k in r['drive'])
            if r['read']:
                want[self.t_read['index']] += m * self.nread
        plan = dict(tag=[0x4000 | s for s in range(n)], t=t, seconds=float(t[-1] + relax) / (self.g * 1e9), pulses=want,
                    tail=float(self.wend + self.rlen) / (self.g * 1e9))
        nm = '%s %s' % (self.name, what)
        for (pinc, phase, thr), i in c['tpl'].items():
            q2.ro_template(self.ro['index'], i, pinc, phase, self.nsamp, thr=thr)
        if self.fake is None:
            self.run.tables = [(i, tb, (), None) for i, tb in c['tabs'].items()]
            return self.run.play(self.params(c, n, relax), plan, nm)
        if 'fake' not in c:
            for i, tb in c['tabs'].items():
                q2.load_tables(i, tb)                                            # it checks the sizes
            c['fake'] = self.emulate(c, nm)
        v = self.fake.shots(c['fake'], m)
        rr = [dict(tag=0x4000 | s, A=int(t[s]) // 2, I=int(v[s].real), Q=int(v[s].imag), bit=int(v[s].real >= rows[s % len(rows)]['thr']), late=0, overlap=0) for s in range(n)]
        return self.run.judge([n], plan, nm, S1.END | n, rr, {i: dict(pulses=k) for i, k in want.items()}, [])

    # -------------------------------------------------------------------------------- the emulator
    def emulate(self, c, what):
        """One shot of every row on the image's emulator: the pulses and windows must be the planned ones. What the line gets, per row."""
        from qick.qick2 import top_emu
        d, rows, fault = self.board.desc, c['rows'], self.args.dry_fault
        relax = even(max(self.wend, self.rlen) + LEAD + 3000)
        par = self.params(c, len(rows), relax)
        if fault == 'late':
            par[2] = 20
        if fault == 'tone':                                                      # another player gets the starts
            par[5] = next(t['index'] for t in d['tones'] if t['index'] not in c['tabs'])
            par[4] = par[5] if self.shared else par[4]
        em = top_emu.Q2Emu(d)
        for i, tb in c['tabs'].items():
            em.tables(i, (tb.cfg, tb))
        if fault == 'tone':
            em.tables(par[5], (c['tabs'][self.t_read['index']].cfg, c['tabs'][self.t_read['index']]))
        for (pinc, phase, thr), i in c['tpl'].items():
            em.template(self.ro['name'], i, pinc, phase, self.nsamp - 1, thr=thr)
        em.measure_with(lambda w: (0, 0, 0))
        r = em.run_conductor(self.words, params=par, until=sum(x['D'] + relax for x in rows) + 20000, max_instr=30_000_000)
        off = d['timing']['player_time_offset']
        R = r.marks[0] + np.cumsum([0] + [x['D'] + relax for x in rows[1:]])
        got, ok, count = {}, [], 0
        for i in c['tabs']:
            tr = r.tones.get(d['tones'][i]['name'])
            got[i] = [dict(T=e.t + tr.t0 - off, t=e.t, tAbs=e.tAbs, freq=e.freq, phase=e.phase, gain=e.gain, env=e.env, dur=e.dur, frate=0, grate=0) for e in tr.pulses] if tr else []
            want = []
            for x, R0 in zip(rows, R):
                steps = [(int(R0) - x['D'], x['drive'])] if self.t_drv is not None and i == self.t_drv['index'] else []
                if x['read'] and i == self.t_read['index']:
                    steps.append((int(R0), [(x['read'], self.rpiece, self.nread)]))
                for at, st in steps:
                    for p, n, m in st:
                        want += [(at + j * n, p['freq'], p['phase'], p['gain'], p['env'], p['dur']) for j in range(m)]
                        at += n * m
            have = [(e['T'], e['freq'], (e['phase'] - e['freq'] * 16 * e['t']) % 2 ** 32, e['gain'], e['env'], e['dur']) for e in got[i]]
            ok.append(have == want)
            count += len(have)
            if have != want:
                j = next((j for j, (a, b) in enumerate(zip(have, want)) if a != b), min(len(have), len(want)))
                print('  tone %s: %d pulses, %d planned; first difference at %d: %s, planned %s' % (d['tones'][i]['name'], len(have), len(want), j, have[j:j + 1], want[j:j + 1]))
        flags = {k: [a for a, b in f.items() if b] for k, f in r.flags.items() if any(f.values())}
        wins = [(w.T, w.tag) for w in r.windows] == [(int(x) + self.woff, 0x4000 | s) for s, x in enumerate(R)] and r.marks[-1] == S1.END | len(rows)
        good = all(ok) and wins and not flags
        key = '%s: on the emulator every pulse and window is as planned, no flag' % what
        if not good or key not in [x['name'] for x in self.res.checks]:
            self.res.check(key, good, dict(pulses=count, windows=wins, flags=flags), 'as planned')
        out, prev = [], -10 ** 12
        for x, R0, w in zip(rows, R, r.windows):
            dr = [e for e in got.get(self.t_drv['index'] if self.t_drv is not None else -1, []) if prev < e['T'] < R0]
            rd = [e for e in got[self.t_read['index']] if R0 <= e['T'] < R0 + self.rlen + 200]
            tr = r.tones.get((self.t_drv or self.t_read)['name'])
            out.append(self.fake.line(x, dr, rd, w, (int(R0) + off - tr.t0) * 16 if tr else 0))
            prev = R0 + self.rlen
        return out


# ------------------------------------------------------------------------------------------------ simulated qubit and line
class Fake:
    """A transmon behind a readout resonator in transmission, a cable delay and noise. Planted values: ``true``."""

    def __init__(self, q):
        from types import SimpleNamespace
        self.q, s, k = q, q.spec, q.k
        o = s.get('other') or q                                                  # swapped cables: the other qubit answers
        f_q, f_r = (o['f_q'], o['f_r']) if isinstance(o, dict) else (q.f_q, q.f_r)
        self.true = SimpleNamespace(
            f_q=s.get('fake_f_q', (f_q or 0) + (3.3 if k % 2 == 0 else -4.1) - 0.3 * k), f_r=s.get('fake_f_r', f_r + 0.35 - 0.07 * k), kappa=0.8, chi=0.6,
            t1=s.get('fake_t1_us', 0.8 * q.t1_us), t2=s.get('fake_t2_us', 12.0), pi=s.get('fake_pi_amp', 1.1 * q.pi_amp if q.pi_amp else 0.23 + 0.02 * k),
            delay_ns=250.0, gain=1500.0, noise=300.0)                            # gain: LSB at the ADC for full scale at the DAC
        env = q.env[(q.t_drv or q.t_read)['index']]
        area = QQ.area_ns(QQ.gauss_env(q.sigma_ns, q.fs), q.fs)
        fq = dict(f_q=self.true.f_q, T1=self.true.t1, T2=self.true.t2, alpha=-200.0, omega=np.pi / (self.true.pi * area), thermal=0.02)
        self.sim = QQ.QubitSim(fq, q.board.q2.player_cfg((q.t_drv or q.t_read)['index']), q.fs, env)
        self.rng = np.random.default_rng([q.args.seed, 77, k])

    def new_envelope(self):
        """The simulated qubit is driven with what is in the envelope memory now."""
        self.sim.env = np.asarray(self.q.env[(self.q.t_drv or self.q.t_read)['index']], dtype=complex)
        self.sim.__dict__.pop('_ucache', None)

    def passes(self, f, state):
        """The resonator's transmission for the qubit in ``state``."""
        t = self.true
        return 1 - 0.7 / (1 + 2j * (f - t.f_r + state * t.chi) / t.kappa)

    def line(self, row, drive, read, w, t_read):
        """(P(e) at the readout's start, I + jQ of the window with the qubit in g, in e, decay time in windows)."""
        q, t = self.q, self.true
        k = q.args.fake_compress
        if k and drive:                                                          # an amplifier that saturates; the planted pi amplitude stays
            full = t.pi * 32767.0
            drive = [dict(e, gain=int(round(e['gain'] * (1 + k) / (1 + k * (e['gain'] / full) ** 2)))) for e in drive]
        pe = self.sim.run(drive, t_read) if drive else 0.02
        z = []
        a0, spg = w.T + 0.0, q.fs_adc / 1e3 / q.g                                # samples per G cycle
        n = sum(max(0.0, min(a0 + q.nsamp / spg, e['T'] + t.delay_ns * q.g + e['dur'] / 16) - max(a0, e['T'] + t.delay_ns * q.g)) for e in read) * spg
        for s in (0, 1):
            v = 0j
            if read:
                e = read[0]
                miss = ((w.template['pinc'] - q.board.q2.ro_word_for(e['freq']) + 2 ** 31) % 2 ** 32 - 2 ** 31) / 2 ** 32         # turns per sample
                amp = t.gain * e['gain'] / 32767.0 * self.passes(row['f'], s) * np.exp(-2j * np.pi * row['f'] * t.delay_ns * 1e-3)
                v = TONE_GAIN * amp * n * np.sinc(miss * q.nsamp)
            z.append(v * np.exp(-2j * np.pi * w.template['phase'] / 2 ** 32))
        return pe, z[0], z[1]

    def shots(self, line, m):
        n, T = m * len(line), self.true.t1 * 1e3 / self.q.window_ns
        pe, g, e = [np.tile([x[k] for x in line], m) for k in range(3)]
        up = self.rng.random(n) < pe
        part = np.where(up, np.minimum(self.rng.exponential(T, n), 1.0), 0.0)     # of the window in e
        s = NOISE_GAIN * self.true.noise * np.sqrt(self.q.nsamp / 2)
        return g + (e - g) * part + s * (self.rng.normal(size=n) + 1j * self.rng.normal(size=n))


# ------------------------------------------------------------------------------------------------ steps
def points(z):
    """Mean of each row and one row's error (of I and of Q)."""
    m = np.array([v.mean() for v in z])
    return m, float(np.sqrt(np.mean([(v.real.var(ddof=1) + v.imag.var(ddof=1)) / 2 / len(v) for v in z])))


def keep(q, step, x, z, **more):
    m, _ = points(z)
    e = np.array([np.sqrt((v.real.var(ddof=1) + v.imag.var(ddof=1)) / 2 / len(v)) for v in z])
    q.res.store('%s_%s' % (q.name, step), np.column_stack([np.asarray(x, float), m.real, m.imag, e]))


def draw(q, step, x, y, err, xlabel, model=None, mark=None, ylabel='signal (I, Q along the largest change)'):
    x, y = np.asarray(x, float), np.asarray(y, float)

    def fn(ax):
        ax.errorbar(x, y, err, fmt='o', ms=3)
        if model is not None:
            u = np.linspace(x.min(), x.max(), 500)
            ax.plot(u, model(u), '-')
        if mark is not None:
            ax.axvline(mark, color='k', ls=':')
        ax.set_title('%s %s' % (q.name, step), fontsize=9)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
    q.res.plot(fn)


def use(q, step, what, value, err=None, unit='', planted=None, tol=0.0):
    """Print and record a result; in a dry run it must be the planted one."""
    e = 0.0 if err is None or not np.isfinite(err) else float(err)
    old = getattr(q, what, None)
    q.res.measure('%s %s: %s' % (q.name, step, what), [float(value), e], unit)
    show = lambda v: ('%.5f' if unit == 'MHz' else '%d' if isinstance(value, int) else '%.6g') % v          # noqa: E731
    print('  NEXT %s: %s = %s%s %s%s' % (q.name, what, show(value), ' +- %.2g' % e if e else '', unit, '' if old is None else ' (was %s)' % show(old)))
    if q.fake is not None and planted is not None:
        q.res.check('%s: planted %s comes back' % (q.name, what), abs(value - planted) < 4 * e + tol, '%s +- %.2g' % (show(value), e), show(planted))
    value = value if isinstance(value, int) else float(value)
    setattr(q, what, value)
    q.log[what] = value


def found(q, step, fit, what):
    """The check that a step saw something; False ends the qubit's chain."""
    q.res.measure('%s %s: fit' % (q.name, step), F.jsonable(fit))
    print('  ' + fit['summary'])
    return bool(q.res.check('%s %s: %s' % (q.name, step, what), bool(fit['ok'] and fit['significant']), fit['summary'], 'a significant fit'))


def level(q, a):
    amps = a.level_amps or [q.amp_r * x for x in (1, 0.5, 0.25, 0.125)]
    f = a.level_freq or q.f_r
    z, _ = q.acquire([q.row(0.0, read=False, f_r=f)] + [q.row(x, f_r=f, amp_r=x) for x in amps], a.avg[0], 'level', a.relax_read_us)
    m = np.array([v.mean() for v in z])
    e = np.array([np.sqrt((v.real.var(ddof=1) + v.imag.var(ddof=1)) / 2 / len(v)) for v in z])
    lsb, dl = np.abs(m) / TONE_GAIN / q.nsamp, e / TONE_GAIN / q.nsamp
    noise = np.array([np.sqrt((v.real.var(ddof=1) + v.imag.var(ddof=1)) / 2) for v in z]) / NOISE_GAIN / np.sqrt(q.nsamp / 2)
    db = lambda x: 20 * np.log10(max(x, 1e-9) / FS)                              # noqa: E731
    print('  %.4f MHz, window %.0f ns (%d samples)' % (f, q.nsamp / q.fs_adc * 1e3, q.nsamp))
    print('  amplitude   |I+jQ| per sample   level at the ADC (LSB)   of full scale      dBFS   noise (LSB rms per sample)')
    for x, l, d, s in zip([0.0] + list(amps), lsb, dl, noise):
        print('  %9.5f %19.4g %17.3f +- %.3f %15.3e %9.1f %12.1f' % (x, l * TONE_GAIN, l, d, l / FS, db(l), s))
    q.res.store('%s_level' % q.name, np.column_stack([[0.0] + list(amps), lsb, dl, noise]))
    q.res.measure('%s level: tone off, level and noise' % q.name, [float(lsb[0]), float(noise[0])], 'ADC LSB')
    q.res.measure('%s level: amplitudes, level as a fraction of full scale' % q.name, [[float(x), float(l / FS)] for x, l in zip(amps, lsb[1:])])
    i = int(np.argmax(amps)) + 1
    ratio = [db(l) - 20 * np.log10(x) for x, l, d in zip(amps, lsb[1:], dl[1:]) if x > 0 and l > 10 * d]
    if len(ratio) > 1:
        q.res.measure('%s level: dBFS at amplitude 1, smallest and largest over the amplitudes' % q.name, [min(ratio), max(ratio)], 'dBFS')
        print('  scaled to amplitude 1: %.1f .. %.1f dBFS (equal if the line is linear)' % (min(ratio), max(ratio)))
    if a.level_ref:
        diff = db(lsb[i]) - 20 * np.log10(amps[i - 1]) - (a.level_ref[0] - 20 * np.log10(a.level_ref[1]))
        q.res.measure('%s level: difference to the reference' % q.name, float(diff), 'dB')
        print('  RESULT %+.1f dB against the reference (%.1f dBFS at amplitude %g)' % (diff, a.level_ref[0], a.level_ref[1]))
    if lsb[0] > 5 * dl[0]:
        q.res.note('%s level: with the tone off there is still a level of %.3f LSB at this frequency' % (q.name, lsb[0]))
    if q.fake is not None and f == q.f_r:
        want = q.fake.true.gain * amps[i - 1] * abs(q.fake.passes(q.board.q2.matched_freq_words(f)[2], 0))
        q.res.check('%s: planted level comes back' % q.name, abs(lsb[i] - want) < 4 * dl[i] + 0.04 * want, round(float(lsb[i]), 2), round(float(want), 2))
    draw(q, 'level', [0.0] + list(amps), lsb, dl, 'amplitude (of full scale)', ylabel='level at the ADC (LSB)')
    return q.res.check('%s level: the readout tone arrives at the ADC' % q.name, abs(m[i] - m[0]) > 6 * np.hypot(e[i], e[0]), round(float(lsb[i]), 2), 'more than 6 standard errors above the tone off')


def resonance(f, z, err):
    """z = exp(-2 pi i (f - fc) tau) (a + b / (1 + 2 i (f - f0) / kappa)): fit dict as those of q2_fit."""
    f, fc = np.asarray(f, float), float(np.mean(f))
    x, span, step = f - fc, float(np.ptp(f)), float(np.ptp(f)) / (len(f) - 1)

    def linear(tau, L):
        """Residual sum of squares without and with the resonance columns L (.., len(f)), and the coefficients."""
        w = z * np.exp(2j * np.pi * x * tau)
        d, l = w - w.mean(), L - L.mean(axis=-1, keepdims=True)
        b = (np.conj(l) @ d) / np.maximum((np.abs(l) ** 2).sum(axis=-1), 1e-30)
        return (np.abs(d) ** 2).sum(), (np.abs(d) ** 2).sum() - np.abs(b) ** 2 * (np.abs(l) ** 2).sum(axis=-1), w.mean() - b * L.mean(axis=-1), b
    taus = np.linspace(-0.3, min(3.0, 0.9 / step - 0.3), 600)
    s = np.array([abs(np.sum(z * np.exp(2j * np.pi * x * t))) for t in taus])
    t0 = float(taus[int(np.argmax(s))])
    f0, ka = np.linspace(x[0], x[-1], 2 * len(x)), np.geomspace(step, 2 * span, 16)
    L = 1 / (1 + 2j * (x[None, None, :] - f0[None, :, None]) / ka[:, None, None])
    best = None
    for t in t0 + np.linspace(-0.5, 0.5, 21) / span:
        _, ss, _, _ = linear(t, L)
        k = np.unravel_index(int(np.argmin(ss)), ss.shape)
        if best is None or ss[k] < best[0]:
            best = (ss[k], t, f0[k[1]], ka[k[0]])
    plain = min(linear(t, np.exp(x)[None])[0] for t in t0 + np.linspace(-1, 1, 201) / span)
    _, t, c, kk = best
    _, _, a, b = linear(t, 1 / (1 + 2j * (x - c) / kk))
    u = np.abs(z).max()

    def model(v, x):
        return np.exp(-2j * np.pi * x * v[2]) * u * (v[3] + 1j * v[4] + (v[5] + 1j * v[6]) / (1 + 2j * (x - v[0]) / v[1]))

    def fun(v):
        r = (model(v, x) - z) / err
        return np.concatenate([r.real, r.imag])
    v, C, chi = LV.least_squares(fun, [c, kk, t, a.real / u, a.imag / u, b.real / u, b.imag / u],
                                 [x[0], step / 4, t - 1 / span, -20, -20, -20, -20], [x[-1], 4 * span, t + 1 / span, 20, 20, 20, 20])
    red = max(chi / max(2 * len(f) - 7, 1), 1.0)
    e = np.sqrt(np.maximum(np.diag(C), 0) * red)
    gain = (plain / err ** 2 - chi) / red
    inside = x[0] + step < v[0] < x[-1] - step
    out = F._result('resonance', len(f))
    out.update(ok=True, significant=bool(gain > F.DCHI2_MIN and inside and v[1] < 2 * span), dchi2=float(gain), sigma=err,
               params=dict(center=[fc + v[0], e[0]], fwhm=[v[1], e[1]], delay_us=[v[2], e[2]], depth=[float(abs(v[5] + 1j * v[6]) / max(abs(v[3] + 1j * v[4]), 1e-9)), None]),
               reason='', _model=lambda g: model(v, np.asarray(g, float) - fc))
    main = 'center %.4f +- %.4f MHz, width %.3f MHz, delay %.0f ns' % (fc + v[0], e[0], v[1], 1e3 * v[2])
    if not out['significant']:
        out['reason'] = 'at the edge of the scan' if not inside else 'dchi2 %.1f' % gain
    out['summary'] = 'resonance: %s (%s)' % (main, 'significant, dchi2 %.0f' % gain if out['significant'] else 'not significant: ' + out['reason'])
    return out


def rspec(q, a):
    f = q.f_r + np.linspace(-0.5, 0.5, a.points[0]) * a.rspec_span
    rows = [q.row(x, f_r=x) for x in f]
    f = np.array([r['f'] for r in rows])                                         # as played: generator and readout share the frequency exactly
    z, _ = q.acquire(rows, a.avg[1], 'rspec', a.relax_read_us)
    m, err = points(z)
    keep(q, 'rspec', f, z)
    fit = resonance(f, m, err)
    draw(q, 'rspec', f, np.abs(m), err, 'readout frequency (MHz)', lambda u: np.abs(fit['_model'](u)), fit['params']['center'][0], '|I + jQ|')
    if not found(q, 'rspec', fit, 'a resonance'):
        return False
    q.res.measure('%s rspec: line width (MHz), delay of the line (ns)' % q.name, [fit['params']['fwhm'][0], 1e3 * fit['params']['delay_us'][0]])
    use(q, 'rspec', 'f_r', *fit['params']['center'], unit='MHz', planted=q.fake and q.fake.true.f_r, tol=0.01)
    return True


def axis(z):
    m, err = points(z)
    y, th = F.principal_axis(m)
    return y, err


def qspec(q, a):
    n, piece = q.pieces(a.qspec_us, q.flat)
    fit = seen = None
    for name, span, amp, pts in (('qspec', a.qspec_span, a.qspec_amp, a.points[1]), ('qspec_fine', None, a.qspec_amp / 4, 81),
                                 ('qspec_narrow', None, a.qspec_amp / 16, 81)):
        if span is None:                                                         # the line itself, with less power
            # (a line narrower than the step, or driven through several turns, gives a wrong centre: hence the third scan)
            span = 8 * max(seen['params']['fwhm'][0] / 2, step)
        step = span / (pts - 1)
        f = q.f_q + np.linspace(-0.5, 0.5, pts) * span
        p = dict(phase=0, gain=q.board.gain_word(amp), env=q.L, dur=16 * piece, frame=0)
        print('  pulse of %.2f us at amplitude %g (gain word %d), step %.3f MHz' % (n * piece / q.g / 1e3, amp, p['gain'], step))
        z, _ = q.acquire([q.row(x, [(dict(p, freq=q.board.q2.freq_word(x)), piece, n)]) for x in f], a.avg[2], name)
        keep(q, name, f, z)
        y, err = axis(z)
        fit = F.lorentzian(f, y, err, name, 'MHz')
        draw(q, name, f, y, err, 'qubit frequency (MHz)', fit.get('_model'), fit['params'].get('center', [None])[0])
        if name == 'qspec':
            if not found(q, name, fit, 'a line'):
                print('  no line: a wider --qspec-span, a stronger --qspec-amp (also if the line is narrower than the step), or more --avg')
                return False
        elif not (fit['ok'] and fit['significant']):
            q.res.note('%s: the line is not seen at amplitude %g: its frequency comes from the scan before' % (q.name, amp))
            continue                                                             # (a pulse of a whole number of turns shows nothing: less power may)
        seen = fit
        c, dc = fit['params']['center']
        use(q, name, 'f_q', c, dc, 'MHz', q.fake and name != 'qspec' and q.fake.true.f_q or None,
            0.05 if name == 'qspec_narrow' else step)
    return True


def rabi(q, a):
    """The amplitude scan, then again only over the first maximum until the pi amplitude stays: with a drive line that saturates, the
    turns further out are longer, and one cosine through all of them gives too large a pi pulse (BF5: 15 %)."""
    top = a.rabi_max or (2.5 * q.pi_amp if q.pi_amp else 0.8)
    old, known = None, q.fake and q.fake.true.pi
    for name in ('rabi', 'rabi_fine', 'rabi_fine2'):
        x = np.linspace(0, top, a.points[2])
        z, _ = q.acquire([q.row(v, [(q.gate(v), q.L, 1)]) for v in x], a.avg[3], name)
        keep(q, name, x, z)
        y, err = axis(z)
        fit = F.rabi_amp(x, y, err)
        draw(q, name, x, y, err, 'amplitude (of full scale)', fit.get('_model'), fit['params'].get('pi_amplitude', [None])[0])
        if not found(q, name, fit, 'an oscillation'):
            return False
        pi, dpi = fit['params']['pi_amplitude']
        use(q, name, 'pi_amp', pi, dpi, planted=known if name != 'rabi' else None, tol=0.02 * (known or 0))
        if old is not None and abs(pi / old - 1) < 0.03:
            break
        if old is not None and name == 'rabi_fine' and abs(pi / old - 1) > 0.05:
            q.res.note('%s: the pi amplitude of the wide scan was %.1f %% off: the drive line is not linear' % (q.name, 100 * (old / pi - 1)))
        old, top = pi, 1.4 * pi
    return True


def ramsey(q, a):
    w = np.round(np.linspace(0, a.ramsey_us * 1e3 * q.g, a.points[3])).astype(int)
    x = (w + q.L) / q.g / 1e3                                                    # from pulse to pulse, us
    det = a.detune if a.detune is not None else 8.0 / a.ramsey_us
    z, _ = q.acquire([q.row(t, [(q.gate(q.half), q.L + int(n), 1), (q.gate(q.half, 360.0 * ((det * t) % 1.0)), q.L, 1)]) for n, t in zip(w, x)], a.avg[4], 'ramsey')
    keep(q, 'ramsey', x, z)
    y, err = axis(z)
    fit = F.damped_cos(x, y, err)
    draw(q, 'ramsey', x, y, err, 'time between the pulses (us)', fit.get('_model'))
    if not found(q, 'ramsey', fit, 'a fringe'):
        return False
    f, df = fit['params']['frequency']
    half = 0.5 * (len(x) - 1) / a.ramsey_us                                      # a fringe faster than this looks slower
    print('  the drive was off by %+.4f MHz (the scan tells offsets between %.2f and %.2f MHz)' % (det - f, det - half, det))
    use(q, 'ramsey', 'f_q', q.f_q + det - f, df, 'MHz', q.fake and q.fake.true.f_q, 0.003)
    use(q, 'ramsey', 't2_us', *fit['params']['T2'], unit='us', planted=q.fake and q.fake.true.t2, tol=0.15 * (q.fake.true.t2 if q.fake else 0))
    return True


def population(q, rows, avg, what):
    """(excited fraction between the rows prepared in g and in e, its error) of the rows after those two."""
    z, _ = q.acquire([q.row(0), q.row(1, [(q.gate(q.pi_amp), q.L, 1)])] + rows, avg, what)
    m = np.array([v.mean() for v in z])
    u = (m[1] - m[0]) / abs(m[1] - m[0]) ** 2
    s, e = ((m - m[0]) * np.conj(u)).real, np.array([np.std((v * np.conj(u)).real) / np.sqrt(len(v)) for v in z])
    return s[2:], np.maximum(e[2:], 1e-4)


def small_angle(model, s, err, span):
    """The angle in +-span for which s = offset + model(angle), and its error (offset free)."""
    w = 1 / err ** 2

    def chi2(d):
        r = s - model(d)
        return float((w * (r - (w * r).sum() / w.sum()) ** 2).sum())
    x = np.linspace(-span, span, 401)
    d = x[int(np.argmin([chi2(v) for v in x]))]
    h = span / 200
    x = np.linspace(d - h, d + h, 201)
    d = float(x[int(np.argmin([chi2(v) for v in x]))])
    bend = (chi2(d + h) + chi2(d - h) - 2 * chi2(d)) / h ** 2
    return d, float(np.sqrt(2 / bend * max(1.0, chi2(d) / max(len(s) - 2, 1)))) if bend > 0 else np.inf


def drag(q, a):
    """The DRAG factor for which a pi pulse turns about an axis in the plane: n pairs (pi, -pi), then a half pulse about +-Y. An axis that
    is tilted out of the plane makes each pair a small turn about Y; amplitude errors cancel in a pair. The difference of the two rows is
    the sine of all pairs' turn. (From the equator, after a half pulse about X, the state would lie along Y and show nothing.)"""
    x0, span = q.drag_ns, a.drag_span
    for n in a.drag_pairs:
        x, y, ye, rows = np.linspace(x0 - span, x0 + span, a.drag_points), [], [], []
        for b in x:
            q.drag_ns = float(b)
            q.layout()
            pairs = [(q.gate(q.pi_amp), q.L, 1), (q.gate(q.pi_amp, 180), q.L, 1)] * n
            s, e = population(q, [q.row(p, pairs + [(q.gate(q.half, p), q.L, 1)]) for p in (90, 270)], a.avg[4], 'drag, %d pairs, %.2f ns' % (n, b))
            y.append(s[0] - s[1])
            ye.append(float(np.hypot(*e)))
            rows.append([b, *s, *e])
        y, ye, dof = np.array(y), np.array(ye), max(len(x) - 2, 1)
        q.res.store('%s_drag_%d_pairs' % (q.name, n), np.array(rows))               # DRAG in ns, excited fraction after the half pulse at 90 and at 270, errors
        print('  %d pairs, DRAG in ns: difference (sum): ' % n + ', '.join('%.2f: %+.3f (%.3f)' % (b, u - v, u + v) for b, u, v, _, _ in rows))
        best = None                                                              # y = A sin(k (x - x0)), A = 1: k from a grid, then x0
        for k in np.linspace(-1.5, 1.5, 601) * np.pi / 2 / span:
            for c in np.linspace(x[0], x[-1], 81):
                v = float((((y - np.sin(k * (x - c))) / ye) ** 2).sum())
                if best is None or v < best[0]:
                    best = (v, k, c)
        v, k, c = best
        x0, dx = float(c), float(np.sqrt(max(1.0, v / dof) / np.sum((k / ye) ** 2 * np.cos(k * (x - c)) ** 2)) if k else np.inf)
        ok = np.isfinite(dx) and dx < span / 4 and v < 40 * dof
        print('  %d pairs: no tilt at %.3f +- %.3f ns; %.2f degrees per pi pulse and ns (chi2 %.0f of %d)' % (n, x0, dx, np.degrees(k) / 2 / n, v, dof))
        if not ok:
            break
        q.phase_ns, span = np.degrees(k) / 2 / n, max(span / 4, 4 * dx)
    q.res.check('%s drag: the tilt of a pi pulse goes through zero in the scan' % q.name, bool(ok), [x0, dx], 'an error below a quarter of the scan')
    if not ok:
        q.drag_ns = q.spec.get('drag_ns') or a.drag_ns
        q.layout()
        return False
    use(q, 'drag', 'drag_ns', x0, dx, 'ns')
    q.layout()
    q.res.measure('%s drag: turn by a tilted pi pulse' % q.name, [q.phase_ns, abs(q.phase_ns) * dx], 'degrees per ns, error in degrees')
    return True


def fine(q, a):
    """Amplitudes of the 90 and of the 180 degree pulse, each from trains that add up its error: 1, 3, 5, .. half pulses end on the
    equator, a half pulse and 0, 1, 2, .. pi pulses too; the errors tip them up and down in turn."""
    if not q.half_amp:
        q.half_amp = q.pi_amp / 2
    for top in (9, 33):
        m = np.unique(np.round(np.linspace(0, (top - 1) // 2, 9)).astype(int)) * 2 + 1
        s, e = population(q, [q.row(int(k), [(q.gate(q.half), q.L, int(k))]) for k in m], a.avg[4], 'fine, up to %d half pulses' % top)
        sign = np.where((m // 2) % 2, -1, 1)
        dh, eh = small_angle(lambda d: 0.5 * sign * np.sin(m * d), s, e, 1.5 / top)
        use(q, 'fine, %d half pulses' % top, 'half_amp', q.half / (1 + dh / (np.pi / 2)), q.half * eh / (np.pi / 2))
        k = np.unique(np.round(np.linspace(0, top - 1, 9)).astype(int))
        s, e = population(q, [q.row(int(j), [(q.gate(q.half), q.L, 1)] + ([(q.gate(q.pi_amp), q.L, int(j))] if j else [])) for j in k], a.avg[4], 'fine, up to %d pi pulses' % (top - 1))
        sign = np.where(k % 2, -1, 1)
        dp, ep = small_angle(lambda d: 0.5 * sign * np.sin(k * d), s, e, 1.5 / top)
        use(q, 'fine, %d pi pulses' % (top - 1), 'pi_amp', q.pi_amp / (1 + dp / np.pi), q.pi_amp * ep / np.pi)
        print('  the 90 degree pulse was off by %+.2f +- %.2f degrees, the 180 degree pulse by %+.2f +- %.2f' % tuple(np.degrees([dh, eh, dp, ep])))
    q.res.measure('%s fine: last correction of the 90 and 180 degree pulse' % q.name, [float(np.degrees(v)) for v in (dh, eh, dp, ep)], 'degrees: value, error, value, error')
    q.res.check('%s fine: the last correction is small' % q.name, max(abs(dh), abs(dp)) < np.radians(1.5) + 4 * max(eh, ep), [round(float(np.degrees(v)), 2) for v in (dh, dp)], 'below 1.5 degrees')
    if q.fake:
        t, c = q.fake.true, q.args.fake_compress                                 # what turns half as far on the simulated line
        h = np.linspace(0.4, 0.6, 2001) * t.pi
        h = float(h[np.argmin(abs(h * (1 + c) / (1 + c * (h / t.pi) ** 2) - t.pi / 2))])
        q.res.check('%s: planted 90 degree amplitude comes back' % q.name, abs(q.half / h - 1) < 0.01, round(q.half, 5), round(h, 5))
        q.res.check('%s: planted 180 degree amplitude comes back' % q.name, abs(q.pi_amp / t.pi - 1) < 0.01, round(q.pi_amp, 5), round(t.pi, 5))
    return True


def t1(q, a):
    w = np.round(np.linspace(0, 4 * q.t1_us * 1e3 * q.g, a.points[4])).astype(int)
    rows = [q.row(0, [(q.gate(q.pi_amp), q.L, 1)], wait=int(n)) for n in w]
    x = np.array([r['D'] - q.L for r in rows]) / q.g / 1e3
    guess = q.t1_us
    z, _ = q.acquire(rows, a.avg[5], 't1')
    keep(q, 't1', x, z)
    y, err = axis(z)
    fit = F.exp_decay(x, y, err)
    draw(q, 't1', x, y, err, 'wait (us)', fit.get('_model'))
    if not found(q, 't1', fit, 'a decay'):
        return False
    use(q, 't1', 't1_us', *fit['params']['T'], unit='us', planted=q.fake and q.fake.true.t1, tol=0.05 * (q.fake.true.t1 if q.fake else 0))
    if q.t1_us > 2 * guess:
        q.res.note('%s: T1 is much longer than assumed (%.0f us): repeat the steps before with this one' % (q.name, guess))
    return True


def shots(q, a):
    def take(what, n):
        z, b = q.acquire([q.row(0), q.row(1, [(q.gate(q.pi_amp), q.L, 1)])], n, what)
        return z, b
    q.phase, q.thr = 0, (1 << 47) - 1
    z, _ = take('shots', a.shots)
    d = z[1].mean() - z[0].mean()
    err = np.sqrt(sum(v.var(ddof=1) / len(v) for v in z))
    angle = float(np.degrees(np.angle(d)))
    q.res.store('%s_shots_g' % q.name, z[0].astype(np.complex64))
    q.res.store('%s_shots_e' % q.name, z[1].astype(np.complex64))
    if not q.res.check('%s shots: g and e differ' % q.name, abs(d) > 6 * err, round(float(abs(d) / err), 1), 'more than 6 standard errors'):
        return False
    r = [(v * np.exp(-1j * np.radians(angle))).real for v in z]
    h = F.gauss2_hist(*r)
    ok = found(q, 'shots', h, 'two clouds at least 2 sigma apart')
    p = {k: v[0] for k, v in h['params'].items()} if h['ok'] else dict(threshold=float(np.mean(r)))
    thr = p['threshold']

    def hist(ax):
        b = np.linspace(min(v.min() for v in r), max(v.max() for v in r), 90)
        for v, n in zip(r, ('g', 'e')):
            ax.hist(v, b, alpha=0.5, label='prepared ' + n)
        ax.axvline(thr, color='k', ls=':')
        ax.set_title('%s shots' % q.name, fontsize=9)
        ax.set_xlabel('I after rotation')
        ax.legend(fontsize=7)
    q.res.plot(hist)
    fid = 1 - (np.mean(r[0] >= thr) + np.mean(r[1] < thr)) / 2
    use(q, 'shots', 'angle_deg', angle, float(np.degrees(err / abs(d))), 'deg')
    use(q, 'shots', 'threshold', int(round(thr)))
    use(q, 'shots', 'fidelity', fid, float(np.sqrt(0.25 / sum(map(len, r)))))
    # with the angle and the threshold in the readout's template: its own bits
    q.phase, q.thr = QQ.turns(angle), int(round(thr))
    z2, b = take('shots, readout bits', min(a.shots, 2000))
    left = float(np.degrees(np.angle(z2[1].mean() - z2[0].mean())))
    odd = sum(int((np.asarray(x) != (v.real >= q.thr)).sum()) for x, v in zip(b, z2))
    fid2 = 1 - (np.mean(b[0]) + 1 - np.mean(b[1])) / 2
    lim = 5 * np.sqrt(0.25 / len(b[0]) + 0.25 / len(r[0])) + 0.01
    print('  RESULT %s: fidelity %.4f (g read as e %.4f, e read as g %.4f); by the readout\'s own bits %.4f' % (q.name, fid, np.mean(r[0] >= thr), np.mean(r[1] < thr), fid2))
    q.res.check('%s shots: with the angle in the template e - g lies on +I' % q.name, abs(left) < 10, round(left, 1), 'within 10 deg')
    q.res.check('%s shots: every bit of the readout is I >= threshold' % q.name, odd == 0, odd, 0)
    q.res.check('%s shots: the readout\'s bits give the same fidelity' % q.name, abs(fid2 - fid) < lim, round(float(fid2), 4), '%.4f +- %.3f' % (fid, lim))
    q.phase, q.thr = 0, (1 << 47) - 1
    return ok


# ------------------------------------------------------------------------------------------------ the file of q2t29_lanes
def lane(q, spec, d):
    """The qubit as a lane, or what is missing."""
    out = {k: v for k, v in spec.items() if k not in ('drive', 'read', 'ro', 'other')}
    out.update(name=q.name, tone=q.t_drv['name'] if q.t_drv else None, readout=q.ro['name'], **{k: getattr(q, k) for k in VALUES})
    if not q.shared:
        out['read_tone'] = q.t_read['name']
    out['t2_us'] = getattr(q, 't2_us', None) or spec.get('t2_us')
    if out['t2_us'] and (spec.get('t2e_us') is None or 't2_us' in q.log or 't1_us' in q.log) and not (spec.get('t2e_us') and not spec.get('t2e_guess')):
        out['t2e_us'], out['t2e_guess'] = round(min(2 * q.t1_us, 1.5 * out['t2_us']), 3), True       # not measured
    for k in ('angle_deg', 'threshold', 'fidelity'):
        if k in q.log:
            out[k] = q.log[k]
    for k in ('dac_att', 'dac_filter', 'adc_att', 'adc_filter'):
        if (d.get('rf_board') or {}).get('present', True):
            out.setdefault(k, getattr(q.args, k))
    from q2t29_lanes import NEED
    return out, [k for k in NEED if out.get(k) is None]


def write_lanes(path, qs, res, d):
    doc = json.load(open(path)) if os.path.exists(path) else dict(lanes=[])
    for q in qs:
        out, miss = lane(q, q.spec, d)
        if miss:
            res.note('%s is not in %s: %s not known' % (q.name, path, ', '.join(miss)))
            print('  %s is not written: %s not known' % (q.name, ', '.join(miss)))
            continue
        doc['lanes'] = [x for x in doc['lanes'] if x.get('name') != q.name] + [out]
        print('  %s written to %s%s' % (q.name, path, ' (T2 echo is a guess)' if out.get('t2e_guess') else ''))
    with open(path, 'w') as f:
        json.dump(doc, f, indent=1)


# ------------------------------------------------------------------------------------------------ the test
def choose(board, args):
    """The qubits: dicts with their tones and readout."""
    d = board.desc
    drives = any(s in NEED_DRIVE for s in args.steps)
    if args.lanes:
        specs = Q.read_lanes(args.lanes)
        if args.only:
            miss = set(args.only) - {s.get('name') for s in specs}
            if miss:
                raise Q.Abort('not in %s: %s' % (args.lanes, ', '.join(sorted(miss))))
            specs = [s for s in specs if s.get('name') in args.only]
    else:
        specs = [dict(name=args.name, tone=args.drive_tone, read_tone=args.read_tone, readout=args.readout)]
    ros = [t for t in d['tones'] if Q.is_readout_tone(d, t)]
    out = []
    for k, s in enumerate(specs):
        s = dict(s, name=s.get('name') or 'q%d' % k)
        t, r = s.get('tone'), s.get('read_tone')
        rt = Q.find_tone(d, r) if r is not None else ros[0] if len(ros) == 1 else next((x for x in ros if x['name'] == 'readout'), None)
        if rt is None and ros:
            raise Q.Abort('%s: say which tone plays the readout pulse: %s' % (s['name'], ', '.join(x['name'] for x in ros)))
        if t is None and (drives or rt is None):
            if Q.several_drives(d):
                raise Q.Abort('this image has several drive channels: %s needs its tone (--drive-tone). %s' % (s['name'], Q.channel_list(d)))
            dt = Q.pick_tones(d, None, None if rt is None else rt['name'])[0]
        else:
            dt = Q.find_tone(d, t) if t is not None else None
        rt = rt or dt
        if not drives and dt is not None and dt['index'] != rt['index']:
            dt = None                                                            # only the readout's DAC is driven
        for x in (dt, rt):
            if x is not None and x.get('multi'):
                raise Q.Abort('tone %s is a multi-tone block' % x['name'])
        out.append(dict(s, drive=dt, read=rt, ro=Q.pick_readout(d, s.get('readout'), rt['name'] if dt is None else dt['name'])))
    if len({s['name'] for s in out}) < len(out):
        raise Q.Abort('two qubits with one name')
    return out


def settings(board, args, specs):
    """Cards, filters and Nyquist zones."""
    ch, seen = {}, set()
    for s in specs:
        for t, f in ((s['drive'], s.get('f_q') or args.freq_q or (3000.0 if board.fake else None)), (s['read'], s.get('f_r') or args.freq_r or (750.0 if board.fake else None))):
            if t is not None and f is not None:
                ch.setdefault(t['channel'], []).append((s, f, t is s['read']))
    for c, x in ch.items():
        s = x[0][0]
        board.set_dac_card(c, *s.get('dac_att', args.dac_att), filt=QQ.filt(s['dac_filter']) if isinstance(s.get('dac_filter'), str) else s.get('dac_filter') or QQ.filt(args.dac_filter))
        board.dac_zone(c, [f for _, f, _ in x], args.zone if any(r for _, _, r in x) else args.drive_zone)
    for s in specs:
        if s['ro']['adc'] not in seen:
            seen.add(s['ro']['adc'])
            board.set_ro_card(s['ro']['index'], s.get('adc_att', args.adc_att), QQ.filt(s['adc_filter']) if isinstance(s.get('adc_filter'), str) else s.get('adc_filter') or QQ.filt(args.adc_filter))


def body(board, args, res):
    Q.need_image(board, avg=False)
    specs = choose(board, args)
    if args.dry_fault == 'swap':
        if len(specs) < 2:
            raise Q.Abort('--dry-fault swap: two qubits')
        for s, o in zip(specs, specs[1:] + specs[:1]):
            s['other'] = {k: o[k] for k in ('f_q', 'f_r')}
    board.will_drive([t for s in specs for t in ((s['drive'], s['read']) if s['drive'] else (s['read'],))])
    settings(board, args, specs)
    words = S1.program(board, args, res, 's3_cal')
    qs = []
    for k, s in enumerate(specs):
        q = Qubit(board, args, res, s, k, words)
        print('--- %s: %s, readout pulse on %s in %d x %.0f ns, readout %s, window %.0f ns after %.0f ns' % (
            q.name, 'gates on ' + q.t_drv['name'] if q.t_drv else 'no gates', q.t_read['name'], q.nread, q.rpiece / q.g, q.ro['name'], q.nsamp / q.fs_adc * 1e3, q.woff / q.g))
        qs.append(q)
        for step in [x for x in STEPS if x in args.steps]:
            if step in ('ramsey', 'drag', 'fine', 't1', 'shots') and not q.pi_amp:
                res.check('%s %s: the pi amplitude is known' % (q.name, step), False, None, 'rabi before it, or --pi-amp')
                break
            if not globals()[step](q, args) and not args.keep_going:
                left = [x for x in STEPS[STEPS.index(step) + 1:] if x in args.steps]
                if left:
                    print('  %s ends here; not run: %s (--keep-going runs them all the same)' % (q.name, ', '.join(left)))
                    res.note('%s: not run after %s: %s' % (q.name, step, ', '.join(left)))
                break
        q.run.finish()
        res.measure('%s: values to use next' % q.name, q.log)
        out, miss = lane(q, q.spec, board.desc)
        if not miss:                 # for the next job, which cannot read a file of this one
            res.measure('%s: lane for q2t29_lanes' % q.name, out)
            print('  %s, as --lanes of q2t29_lanes: %s' % (q.name, json.dumps(dict(lanes=[out]), default=float)))
        flags = dict(f_q='--freq-q %.6f', f_r='--freq-r %.6f', pi_amp='--pi-amp %.5f', t1_us='--t1-us %.1f')
        if q.log:
            print('  %s, for the next command: %s' % (q.name, ' '.join(flags[k] % q.log[k] for k in flags if k in q.log)))
    if args.write_lanes:
        write_lanes(args.write_lanes, qs, res, board.desc)


if __name__ == '__main__':
    sys.exit(Q.main('q2t30_cal', __doc__, add_args, body))
