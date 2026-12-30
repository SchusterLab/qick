#!/usr/bin/env python3
"""Q2T28 real-time tracking of the qubit's frequency and of its charge parity.

For images with [player] bits. The conductor (sw/s3_track.c) plays Ramsey probes back to back, a reset by reading until g between them (its first
readout is the probe's outcome), and after every outcome moves two estimates that steer the next pulses:
  frequency: an offset, one step up or down per outcome of a ge Ramsey whose second pulse is 90 degrees off;
  parity:    a log-likelihood, one step up or down per outcome of a Ramsey between h and the next level (i), whose frequency has two values,
             center +- split, one for each charge parity; its sign chooses the frequency of the pulses that follow.
One 16-bit word per shot is kept in the conductor's RAM, so a run is several thousand shots without a gap (0.05 to 1 s), far more than the
readout's FIFO holds. Stages (--stages, in this order):
  levels    g, e, f, h, i as the readout sees them
  slope     Ramsey from 1 to 16 us: the qubit's frequency now, without the ambiguity of a long probe (one turn: 1 / --probe-us); it is used from
            then on. Then the frequency probe with offsets of +- --slope-khz: the sign and the size of its answer
  lock      the estimate starts --lock-khz too high, then too low: how soon the loop takes the error away
  noise     the frequency probe alone at a fixed frequency: how long a frequency error lasts (only errors that outlast a few shots can be tracked)
  freq      Ramsey (and echo) contrast against the time between the pulses: at the tracked frequency, and at a fixed one, in turn in the same run
  split     Ramsey between h and i against the time between the pulses: the splitting now
  parity    the parity probe alone: the two values against time; how long a parity lasts
  steer     h-i Ramsey contrast at the frequency of the tracked parity, and at the center, in turn in the same run
The run is not used unless the log says what the first 1024 results say, every pulse that the log asks for is counted, every window is at its time,
the estimates at the end are those that the outcomes give, and no player was late.
Dry run: a frequency that wanders, a parity that jumps; what was planted must come back. The emulator runs the conductor program on some of the
results and must do the same. --dry-fault order (the conductor starts the reset with another pulse) | sign (it moves the frequency the wrong way).
"""
import sys
import time

import numpy as np

import q2_harness as Q
import q2_levels as LV
import q2_qubit as QQ
import q2_shots as S1
import q2t22_reset as RS

CHAIN = (('ge',), ('ef', 'ge'), ('fh', 'ef', 'ge'), ('hi', 'fh', 'ef', 'ge'))
STAGES = ('levels', 'slope', 'lock', 'noise', 'freq', 'split', 'parity', 'steer')
PARAMS, FIFO = 2048, 1024


def add_args(p):
    RS.add_args(p)
    p.set_defaults(period_us=1500.0, latency_g=260, shots=6000)
    for a in p._actions:
        if a.dest == 'dry_fault':
            a.choices = ['order', 'sign']
    p.add_argument('--stages', nargs='+', choices=STAGES, default=list(STAGES))
    p.add_argument('--g-sigma', type=float, default=0.0, help='clearly g: I below this many standard deviations above the centre of g')
    p.add_argument('--max-rounds', type=int, default=40)
    p.add_argument('--slope-khz', type=float, default=4.0)
    p.add_argument('--probe-us', type=float, default=20.0, help='time between the pulses of the frequency probe')
    p.add_argument('--gain-hz', type=float, default=150.0, help='step of the frequency estimate per outcome')
    p.add_argument('--max-khz', type=float, default=40.0, help='limit of the frequency estimate')
    p.add_argument('--taus-us', type=float, nargs='+', default=[5, 20, 40, 60, 90, 130, 180, 230])
    p.add_argument('--passes', type=int, default=6, help='of freq and steer over their times')
    p.add_argument('--split-ns', type=float, nargs='+', default=[84, 120, 170, 230, 300, 390, 500, 640, 820, 1050])
    p.add_argument('--parity-runs', type=int, default=20)
    p.add_argument('--idle-us', type=float, nargs='+', default=[0.0], help='extra wait between the shots of the parity stage: jumps per second, or per readout?')
    p.add_argument('--lock-khz', type=float, default=9.0, help='less than a quarter turn of the probe: 250 / --probe-us')
    p.add_argument('--noise-us', type=float, nargs='+', default=[10.0, 20.0, 40.0], help='noise: times between the pulses')
    p.add_argument('--noise-runs', type=int, default=6)
    p.add_argument('--freq-idle-us', type=float, default=0.0, help='extra wait between the shots of noise and freq: do the readouts themselves disturb the qubit?')
    p.add_argument('--parity-ns', type=float, default=None, help='time between the pulses of the parity probe (default: a quarter turn of the splitting, measured before every run)')
    p.add_argument('--parity-gain', type=int, default=3, help='step of the parity estimate per outcome')
    p.add_argument('--parity-max', type=int, default=2, help='its limit: how soon it can turn (below the step: the last outcome alone decides, right when the parity jumps within a few shots)')
    p.add_argument('--steer-ns', type=float, nargs='+', default=[300, 600, 1000, 1600, 2500, 4000])
    p.add_argument('--shots-log', type=int, default=None, help='shots per run (default: what the log holds)')
    p.add_argument('--fake-noise-khz', type=float, default=4.0, help='dry run: the frequency wanders by this much (standard deviation)')
    p.add_argument('--fake-noise-ms', type=float, default=60.0, help='and forgets in this time')
    p.add_argument('--fake-split-mhz', type=float, default=1.4)
    p.add_argument('--fake-parity-ms', type=float, default=5.0, help='mean time between parity jumps')


class Qubit:
    """Dry run: five levels, a frequency that wanders (Ornstein-Uhlenbeck) and a parity that jumps, in the time of the run."""

    def __init__(self, args, rng, g):
        self.a, self.rng, self.g = args, rng, g
        self.df, self.par, self.t = rng.normal() * args.fake_noise_khz, 1, 0
        self.trace = []

    def at(self, t):
        """Frequency offset (kHz) and parity (+-1) at time t, G cycles after the start of the run."""
        a, ms = self.a, (t - self.t) / self.g / 1e6
        k = np.exp(-ms / a.fake_noise_ms)
        self.df = self.df * k + a.fake_noise_khz * np.sqrt(1 - k * k) * self.rng.normal()
        if self.rng.random() < (1 - np.exp(-2 * ms / a.fake_parity_ms)) / 2:
            self.par = -self.par
        self.t = t
        self.trace.append((t, self.df, self.par))
        return self.df, self.par


class Track:
    def __init__(self, t, gauss):
        self.t, self.st, self.args, self.board, self.res, self.g = t, t.st, t.args, t.board, t.res, t.st.g
        st, a, board = t.st, t.args, t.board
        self.clouds = (mg, me), (sg, se) = gauss
        s = (sg + se) / 2
        self.lo, self.hi = int(round(mg + a.g_sigma * s)), int(round((mg + me) / 2))
        if self.lo > self.hi:
            raise Q.Abort('--g-sigma is beyond the middle between the clouds')
        t.thr = self.lo
        t.template()
        self.env = QQ.drag_env(a.sigma_ns, st.fs, a.drag_ns)
        self.slot = len(self.env) // 16 + 2                                      # a pulse and its gap, G
        self.lines = dict(ge=(st.fw_q, st.pi_amp), ef=t.ef, fh=t.fh, hi=t.hi)
        self.names = [x for x in ('ge', 'ef', 'fh', 'hi') if self.lines[x]]
        self.resets = [x for x in CHAIN if set(x) <= set(self.names)]
        self.decide = t.decide
        self.rspace = RS.even(t.decide + len(self.names) * self.slot + st.gap)
        self.rest = RS.even(self.rspace + 1500)
        self.words = S1.program(board, a, t.res, 's3_track')
        self.log = 4 * (len(self.words) + 16)
        room = board.desc['conductor']['memory_kb'] * 1024 - PARAMS - self.log - 8
        self.nmax = min(room // 2, a.shots_log or room)
        t.res.measure('shots per run', self.nmax)
        self.ctrl = board.q2.bits_config(second=True)
        board.q2.threshold2(st.ro['index'], self.hi)
        self.lsb = st.fs * 1e6 / 2 ** 32                                         # kHz per step of a frequency word
        self.acc, self.split, self.center, self.turn, self.sign = 0, None, 0.0, 0.0, 1
        self.raw = []
        self.rng = np.random.default_rng(a.seed + 7)
        self.fq = Qubit(a, self.rng, self.g) if board.fake else None
        self.t0, self.nrun, self.bad, self.loaded, self.emulated = time.time(), 0, [], False, set()

    # -------------------------------------------------------------------------------- tables: one drive block per row
    def word(self, name, khz=0.0):
        return (self.lines[name][0] + int(round(khz / self.lsb))) & 0xFFFFFFFF

    def grid(self, ns):
        return max(self.slot, int(round(ns * self.g)))

    def tables(self, rows):
        """rows: dicts kind ('ge', 'echo', 'hi': two half pulses, the second tau ns after the first; or a tuple of pi pulses), tau, phi (degrees),
        src ('fixed', 'tracked')."""
        from qick.qick2.player_emu import Fixed, Slot, Stop, Tables
        tb, n, dur = Tables(self.board.q2.player_cfg(self.st.t_drv['index'])), self.slot, len(self.env)
        seen = {}

        def pulse(name, half=False, phi=0, src='fixed'):
            key = (name, half, phi % 360, src)
            if key not in seen:
                f = self.lines[name][0] if src == 'fixed' else Slot(0 if name == 'ge' else 1)
                if src == 'fixed' and name == 'hi':
                    f = self.word('hi', self.center)
                seen[key] = tb.pulse(freq=f, phase=QQ.turns(phi), gain=self.board.gain_word(self.lines[name][1] * (0.5 if half else 1)), env=0, dur=dur)
            return seen[key]
        self.first = [tb.block([(pulse(x), i * n) for i, x in enumerate(c)], length=len(c) * n, next=Stop()) for c in self.resets][0]
        for r in rows:
            if isinstance(r['kind'], tuple):
                e = [(pulse(x), i * n) for i, x in enumerate(r['kind'])] or [(tb.pulse(freq=0, gain=0, env=0, dur=dur), 0)]
            else:
                d, line = self.grid(r['tau']), 'hi' if r['kind'] == 'hi' else 'ge'
                pre, post = (('ge', 'ef', 'fh'), ('fh', 'ef', 'ge')) if line == 'hi' else ((), ())
                t = len(pre) * n
                e = [(pulse(x), i * n) for i, x in enumerate(pre)] + [(pulse(line, True, 0, r['src']), t)]
                if r['kind'] == 'echo':
                    d = 2 * max(n, d // 2)
                    e.append((pulse('ge', False, 90, r['src']), t + d // 2))
                e.append((pulse(line, True, r['phi'], r['src']), t + d))
                e += [(pulse(x), t + d + n + i * n) for i, x in enumerate(post)]
                r['d'] = d
            r['D'] = RS.even(e[-1][1] + n + self.st.gap)
            parts, base = [[]], 0                                                # a pulse starts at most 65535 G into its block: long waits take several
            for x, t in e:
                while t - base > 60000:
                    cut = min(60000, t - base - 100)
                    parts[-1], base = (parts[-1], cut), base + cut
                    parts.append([])
                parts[-1].append((x, t - base))
            parts[-1] = parts[-1], e[-1][1] + n - base
            k = len(tb.blocks)
            r['block'] = k
            for i, (x, length) in enumerate(parts):
                tb.block(x, length=length, next=Fixed(k + i + 1) if i + 1 < len(parts) else Stop())
        return tb

    def params(self, rows, n, gain, acc, llr_gain):
        st, a = self.st, self.args
        w = []
        for r in rows:
            f = r.get('ftrk', 0) if self.t.fault != 'sign' or not r.get('ftrk') else 3 - r['ftrk']
            w += [r['block'] | (r.get('kick', 0) ^ (self.t.fault == 'order')) << 8 | f << 12 | r.get('ltrk', 0) << 14, r['D']]
        up, dn = (self.word('hi', self.center + s * (self.split or 0)) for s in (1, -1)) if 'hi' in self.names else (0, 0)
        return [n, self.rest, 800, st.woff, st.t_drv['index'], st.t_read['index'], st.ro['target'], 0, a.max_rounds, self.log, st.fw_q, self.rspace, len(rows), 0,
                self.decide, len(self.resets), self.first, acc, gain, int(a.max_khz / self.lsb), up, dn, llr_gain, a.parity_max] + w

    def follow(self, par, rows, log):
        """What the log asks for: start of every shot, start of its last readout (G after the first shot's start), acc and llr before every shot and at the
        end, the outcome, whether it counts (the shot before ended in g), and the drive's pulses [(time, block, slots)]."""
        fmax, gain, lgain, lmax = par[19], par[18], par[22], par[23]
        n, acc, llr, good, t = len(log), par[17], 0, False, 0
        T, R, A, L, ok, starts = np.zeros(n, np.int64), np.zeros(n, np.int64), np.zeros(n + 1, np.int64), np.zeros(n + 1, np.int64), np.zeros(n, bool), []
        o = (log >> 15 & 1).astype(bool)
        move = lambda v, how, up, g, m: max(-m, min(m, v + (g if (how == 1) == up else -g))) if how else v                      # noqa: E731
        for s in range(n):
            r, rounds = rows[s % len(rows)], int(log[s]) & 63
            T[s], A[s], L[s], ok[s] = t, acc, llr, good
            starts.append((t, r['block']))
            R[s] = t + r['D'] + self.rspace * ((par[8] if rounds == 63 else rounds) - 1)
            if good:
                acc = move(acc, r.get('ftrk', 0), bool(o[s]), gain, fmax)
                llr = move(llr, r.get('ltrk', 0), bool(o[s]), lgain, lmax)
            good, t = rounds != 63, int(R[s]) + self.rest
        A[n], L[n] = acc, llr
        return dict(T=T, R=R, acc=A, llr=L, o=o, ok=ok, starts=starts)

    # -------------------------------------------------------------------------------- one run
    def run(self, rows, name, n=None, gain=0, acc=None, llr_gain=0, idle_us=0.0):
        """A run without gaps. dict(row, o, ok, T, acc, llr per shot), or None after a fault."""
        n = min(n or self.nmax, self.nmax)
        self.rest = RS.even(self.rspace + 1500 + idle_us * 1e3 * self.g)
        tb = self.tables(rows)
        par = self.params(rows, n, int(round(gain / 1e3 / self.lsb)), self.acc if acc is None else acc, llr_gain)
        if self.board.fake:
            log, rr, end = self.fake(par, rows)
            if name.split(',')[0] not in self.emulated:
                self.emulated.add(name.split(',')[0])
                self.emulate(tb, par, rows)
            played = None
        else:
            log, rr, end, played, faults = self.play(tb, par, n, name)
        f = self.follow(par, rows, log)
        self.raw.append((dict(name=name, acc=par[17], gain=par[18], llr_gain=par[22], rest=self.rest, fbase=par[10], fplus=par[20], fminus=par[21],
                              rows=[{k: v for k, v in r.items()} for r in rows]), log.astype(np.uint16)))
        why = [] if self.board.fake else faults
        k = [len(rows[s % len(rows)]['kind']) if isinstance(rows[s % len(rows)]['kind'], tuple) else dict(ge=2, echo=3, hi=8)[rows[s % len(rows)]['kind']] for s in range(min(n, len(rows)))]
        k = [max(1, x) for x in k]
        want = sum(k[s % len(rows)] for s in range(n))
        for s in range(n):
            q = rows[s % len(rows)].get('kick', 0)
            want += sum(len(self.resets[(q + i) % len(self.resets)]) for i in range(int(log[s]) >> 6 & 255))
        rounds = np.where((log & 63) == 63, par[8], log & 63)
        if played and played != (want, int(rounds.sum())):
            why.append('pulses played %s, the log asks for %s' % (played, (want, int(rounds.sum()))))
        if (int(f['acc'][n]), int(f['llr'][n])) != end:
            why.append('estimates at the end %s, the outcomes give %s' % (end, (int(f['acc'][n]), int(f['llr'][n]))))
        why += self.compare(rr, rows, log, f, rounds)
        self.nrun += 1
        if why:
            self.bad.append(name)
            self.res.check('%s: log, results, pulses, times and estimates agree; no late, stale or underrun flag' % name, False, why, 'none')
            return None
        f.update(row=np.arange(n) % len(rows), gave_up=float(np.mean((log & 63) == 63)), rounds=float(rounds.mean()), seconds=float(f['R'][-1] / (self.g * 1e9)))
        if gain:
            self.acc = int(f['acc'][n])
        return f

    def compare(self, rr, rows, log, f, rounds):
        """The first results from the FIFO against the log and the planned times."""
        why, i = [], 0
        for s in range(len(log)):
            p, kicks = s % len(rows), 0
            for j in range(int(rounds[s])):
                if i >= len(rr):
                    return why
                r = rr[i]
                R = int(f['T'][s]) + rows[p]['D'] + j * self.rspace
                two = int(r['I'] >= self.lo), int(r['I'] >= self.hi)
                kicks += two == (1, 1)
                last = j + 1 == rounds[s]
                if r['tag'] != 0x8000 | 0x2000 | 1 << 9 | p << 4 or 2 * (r['A'] - rr[0]['A']) != R - rows[0]['D']:
                    why.append('window %d (shot %d, round %d) not at its time or with another tag' % (i, s, j))
                if r['bit'] != two[0] or (j == 0 and (two[1], two[0]) != (int(log[s]) >> 15, int(log[s]) >> 14 & 1)) or (not last and not two[0]) \
                        or (last and bool(two[0]) != (int(log[s]) & 63 == 63)) or (last and kicks != int(log[s]) >> 6 & 255):
                    why.append('result %d (shot %d, round %d) is not what the log says' % (i, s, j))
                if r['late'] or r['overlap']:
                    why.append('window %d late or overlapping' % i)
                if len(why) > 3:
                    return why
                i += 1
        return why

    def play(self, tb, par, n, name):
        q2, st = self.board.q2, self.st
        S1.clear_all(q2, st.ro['index'])
        q2.load_tables(st.t_drv['index'], tb)
        q2.load_tables(st.t_read['index'], self.t.read)
        if not self.loaded:
            q2.cond_load(self.words, verify=True)
            self.loaded = True
        q2.cond_params(par)
        q2.cond_run()
        t1 = time.time()
        while not q2.cond_status()['done']:                                      # the FIFO is left alone: it keeps the first 1024
            if time.time() - t1 > 60:
                q2.cond_stop()
                raise Q.Abort('%s: the conductor program did not end in 60 s' % name)
            time.sleep(0.005)
        time.sleep(0.002)
        mark = q2.cond_status()['mark']
        w = q2.cond_read(self.log, (n + 1) // 2 + 2)
        log = np.array(w[:-2], dtype=np.uint32).view(np.uint16)[:n].astype(np.int64)
        end = tuple(int(np.int32(np.uint32(x))) for x in w[-2:])
        rr = q2.ro_results(st.ro['index'])
        snap = [q2.player(x['index']).snapshot() for x in (st.t_drv, st.t_read)]
        total = snap[1]['pulses']
        faults = [x for x in S1.ro_faults(q2, st.ro['index']) if x != 'readout lost' or total <= FIFO]
        faults += [k for k, v in q2.flags().items() if v and not (total > FIFO and k == st.ro['name'])]
        for s, x in zip(snap, ('drive', 'readout')):
            faults += ['%s tone: %s' % (x, k) for k in S1.PLAYER_BAD if s.get(k)]
        if mark != S1.END | n:
            faults.append('end mark 0x%08X' % mark)
        if len(rr) not in (min(total, FIFO), min(total, FIFO + 1)):                # its output register holds one more
            faults.append('%d results in the FIFO, %d windows' % (len(rr), total))
        return log, rr, end, (snap[0]['pulses'], total), faults

    # -------------------------------------------------------------------------------- dry run
    def fake(self, par, rows, n=None, results=None):
        """(log, results, (acc, llr)) of the planted qubit under the conductor's rules. The parameter block is what the conductor gets, faults included."""
        a, rng, q = self.args, self.rng, self.fq
        (mg, me), (sg, _) = self.clouds
        pair = dict(ge=(0, 1), ef=(1, 2), fh=(2, 3), hi=(3, 4))
        n, acc, llr, good, t = n or par[0], par[17], 0, False, 0
        q.t, q.trace, log, rr, s = 0, [], np.zeros(n, np.int64), [], int(rng.random() < a.fake_thermal)

        def pulse(s, names):
            for x in names:
                if s in pair[x] and rng.random() >= a.fake_pi_error:
                    s = pair[x][1 - pair[x].index(s)]
            return s

        def decay(s, us):
            while s and rng.random() < 1 - np.exp(-us * s / a.fake_t1_us):
                s -= 1
            return s
        for i in range(n):
            r = rows[i % len(rows)]
            df, parity = q.at(t)
            w = par[24 + 2 * (i % len(rows))]
            if isinstance(r['kind'], tuple):
                s = pulse(s, r['kind'])
            else:
                lo, us = (3, r['d'] / self.g / 1e3) if r['kind'] == 'hi' else (0, r['d'] / self.g / 1e3)
                if lo:
                    s = pulse(s, ('ge', 'ef', 'fh'))
                    drv = (np.int64(par[20] if llr >= 0 else par[21]) - self.lines['hi'][0]) * self.lsb if r['src'] == 'tracked' else self.center
                    f = parity * a.fake_split_mhz * 1e3 - drv
                else:
                    f = df - (acc * self.lsb if r['src'] == 'tracked' else 0)
                f = 0 if r['kind'] == 'echo' else f
                if s in (lo, lo + 1):
                    c = np.exp(-us / (2 * a.fake_t1_us / (lo + 1)))
                    up = 0.5 + 0.5 * c * np.cos(2 * np.pi * f * us * 1e-3 - np.radians(r['phi'])) * (1 - a.fake_pi_error)
                    s = lo + int(rng.random() < up) if s == lo else lo + 1 - int(rng.random() < up)
                    s = decay(s, us / 2)
                if lo:
                    s = pulse(s, ('fh', 'ef', 'ge'))
            R, j, k, kicks = t + r['D'], 0, w >> 8 & 15, 0
            while True:
                I = int(round(mg + (me - mg) * (s > 0) + sg * rng.normal()))
                two = int(I >= self.lo), int(I >= self.hi)
                rr.append(dict(I=I, Q=0, bit=two[0], tag=0x8000 | 0x2000 | 1 << 9 | (i % len(rows)) << 4, A=(R - rows[0]['D']) // 2, late=0, overlap=0))
                if not j:
                    first = two
                if two == (1, 1):
                    s, k, kicks = pulse(s, self.resets[k]), (k + 1) % len(self.resets), kicks + 1
                j += 1
                if not two[0] or j == par[8]:
                    break
                s, R = decay(s, self.rspace / self.g / 1e3), R + self.rspace
            for v, sh in (('acc', 12), ('llr', 14)):
                how = w >> sh & 3
                if good and how:
                    d = (par[18] if v == 'acc' else par[22]) * (1 if (how == 1) == bool(first[1]) else -1)
                    if v == 'acc':
                        acc = max(-par[19], min(par[19], acc + d))
                    else:
                        llr = max(-par[23], min(par[23], llr + d))
            good = not two[0]
            log[i], t = first[1] << 15 | first[0] << 14 | kicks << 6 | (j if good else 63), R + self.rest
        return log, rr[:FIFO] if n == par[0] else rr, (acc, llr)

    def emulate(self, tb, par, rows):
        """Some shots on the image's emulator with planted results: pulses (time, frequency, phase, gain), windows, log and estimates."""
        from qick.qick2 import top_emu
        st, d = self.st, self.board.desc
        n = min(2 * len(rows), 24)
        fault, self.t.fault = self.t.fault, None
        good = self.params(rows, n, par[18], par[17], par[22])                   # what it should do; ``par`` may hold a planted fault
        self.t.fault = fault
        q = self.fq.t, self.fq.df, self.fq.par
        log, rr, end = self.fake(good, rows, n=n, results=True)
        self.fq.t, self.fq.df, self.fq.par = q
        f = self.follow(good, rows, log)
        em = top_emu.Q2Emu(d)
        em.tables(st.t_drv['index'], (tb.cfg, tb))
        em.tables(st.t_read['index'], (self.t.read.cfg, self.t.read))
        em.template(st.ro['name'], 0, 0, 0, st.nsamp - 1, thr=self.lo)
        em.threshold2(st.ro['name'], self.hi)
        em.result_bits(*self.ctrl)
        em.measure_with(lambda w: (rr[w.seq]['I'], 0, rr[w.seq]['bit']) if w.seq < len(rr) else (0, 0, 0))
        r = em.run_conductor(self.words, params=[n] + par[1:], until=int(f['R'][-1]) + self.rspace + 20000, max_instr=60_000_000)
        tr, off = r.tones[st.t_drv['name']], d['timing']['player_time_offset']
        t0 = r.marks[0]
        got = [(e.t + tr.t0 - off - t0, e.freq % 2 ** 32, e.gain) for e in tr.pulses]
        want, i = [], 0
        for s in range(n):
            slots = [(good[10] + int(f['acc'][s])) & 0xFFFFFFFF, good[20] if f['llr'][s] >= 0 else good[21], 0, 0]

            def ev(b, t):
                out = [(e['t'], e['freq'] % 2 ** 32, e['gain']) for e in QQ.block_events(tb, b, slots, t_player=t)]
                nx = getattr(tb.blocks[b].next, 'b', None)
                return out if nx is None else out + ev(nx, t + tb.blocks[b].len)
            p = rows[s % len(rows)]
            want += ev(p['block'], int(f['T'][s]))
            k, R = p.get('kick', 0), int(f['T'][s]) + p['D']
            while True:
                if rr[i]['I'] >= self.hi:
                    want += ev(self.first + k, R + self.decide)
                    k = (k + 1) % len(self.resets)
                i, R = i + 1, R + self.rspace
                if rr[i - 1]['I'] < self.lo or (R > int(f['R'][s])):
                    break
        nm = 'emulator, %s' % ' '.join(sorted({r['kind'] if isinstance(r['kind'], str) else 'levels' for r in rows}))
        self.res.check('%s: %d shots play the pulses that the results ask for: time, frequency, gain' % (nm, n), got == want, len(got), len(want))
        self.res.check('%s: every window at its time' % nm, [x.T - t0 for x in r.windows] == [2 * (x['A'] - rr[0]['A']) + rows[0]['D'] + st.woff for x in rr] and r.marks[-1] == S1.END | n, len(r.windows), len(rr))
        m = np.frombuffer(r.ram, np.uint16)[self.log // 2:][:n].astype(np.int64)
        e = tuple(int(x) for x in np.frombuffer(r.ram, np.int32)[self.log // 4 + (n + 1) // 2:][:2])
        self.res.check('%s: the log and the estimates at the end' % nm, list(m) == list(log) and e == end, e, end)
        self.res.check('%s: no late, stale, underrun or overlap flag' % nm, not any(any(v.values()) for v in r.flags.values()), r.flags, 'none')

    def finish(self):
        self.res.measure('runs (log_<k>: the conductor\'s words)', [x[0] for x in self.raw])
        for k, x in enumerate(self.raw):
            self.res.store('log_%d' % k, x[1])
        self.res.check('every run: log, results, pulses, times and estimates agree, no late, stale or underrun flag', self.nrun > 0 and not self.bad, '%d of %d runs bad' % (len(self.bad), self.nrun), 0)

    def out_of_time(self):
        return time.time() - self.t0 > 60 * self.args.max_min


# ------------------------------------------------------------------------------------------------ stages
def rate(f, k):
    """Mean outcome of row k (shots that started in g) and its error."""
    x = f['o'][(f['row'] == k) & f['ok']]
    m = (x.sum() + 0.5) / (len(x) + 1)
    return float(x.mean()) if len(x) else np.nan, float(np.sqrt(m * (1 - m) / max(1, len(x))))


def turn_sums(fs, ks):
    """Rows ks at 0, 90, 180, 270 degrees: complex contrast (1: full) and its error, over all runs fs."""
    p = np.array([[rate(f, k) for k in ks] for f in fs])
    m, e = p[:, :, 0].mean(axis=0), np.sqrt((p[:, :, 1] ** 2).sum(axis=0)) / len(fs)
    return complex(m[0] - m[2], m[1] - m[3]), float(np.sqrt((e ** 2).sum() / 2))


def levels(u):
    chain = ('ge', 'ef', 'fh', 'hi')[:len(u.names)]
    rows = [dict(kind=chain[:k], kick=max(0, k - 1)) for k in range(len(chain) + 1)]
    f = u.run(rows, 'levels')
    if f is None:
        return
    p = {'gefhi'[k]: rate(f, k) for k in range(len(rows))}
    print('  RESULT read as excited: %s; %.2f rounds per shot, gave up %.4f' % ('  '.join('%s %.4f+-%.4f' % (k, *v) for k, v in p.items()), f['rounds'], f['gave_up']))
    u.res.measure('read as excited, per level', p)
    u.res.check('g is told from every other level', p['g'][0] < 0.25 and min(v[0] for k, v in p.items() if k != 'g') > 0.6, p, 'g < 0.25, others > 0.6')


def find(u):
    """The ge frequency from Ramsey phases at 1 to 16 us; used from then on."""
    taus = [1, 2, 4, 8, 16]
    f = u.run([dict(kind='ge', tau=t * 1e3, phi=x, src='fixed') for t in taus for x in (0, 90, 180, 270)], 'find')
    if f is None:
        return
    z = [turn_sums([f], range(4 * k, 4 * k + 4)) for k in range(len(taus))]
    d = np.array([u.grid(t * 1e3) / u.g / 1e6 for t in taus])                    # ms
    x = np.arange(-400, 400, 0.1)                                                # kHz
    v = np.abs(sum(c[0] * np.exp(-2j * np.pi * x * t) for c, t in zip(z, d)))
    k = int(v.argmax())
    print('  RESULT ge is %+.1f kHz from --freq-q: contrast at %s us: %s' % (x[k], taus, ' '.join('%.2f' % (abs(c[0]) / 1) for c in z)))
    u.res.measure('ge frequency from --freq-q, kHz', float(x[k]))
    if u.res.check('the Ramsey phases agree on one frequency', v[k] > 0.8 * sum(abs(c[0]) for c in z), round(float(v[k] / sum(abs(c[0]) for c in z)), 3), '> 0.8'):
        u.st.fw_q = u.word('ge', x[k])
        u.lines['ge'] = (u.st.fw_q, u.lines['ge'][1])


def slope(u):
    find(u)
    a = u.args
    rows = [dict(kind='ge', tau=a.probe_us * 1e3, phi=x, src='tracked') for x in (90, 270)]
    s = {}
    for sg in (1, -1, -1, 1) * 8:                                                # many short runs: the qubit wanders in between
        f = u.run(rows, 'slope', n=600, acc=int(sg * a.slope_khz / u.lsb))
        if f is None:
            return
        p, q = rate(f, 0), rate(f, 1)
        s.setdefault(sg, []).append((p[0] - q[0], np.hypot(p[1], q[1])))
    d = [np.mean([x[0] for x in s[k]]) for k in (1, -1)]
    e = np.sqrt(sum(x[1] ** 2 for k in s for x in s[k])) / len(s[1])
    e = max(e, float(np.sqrt(sum(np.var([x[0] for x in s[k]], ddof=1) for k in s) / len(s[1]))))        # the scatter from run to run, if larger
    per = (d[1] - d[0]) / (2 * a.slope_khz)
    print('  RESULT frequency probe (%.0f us): %+.3f with the drive %.1f kHz up, %+.3f with it down (+- %.3f): %.3f per kHz' % (a.probe_us, d[0], a.slope_khz, d[1], e, per))
    u.res.measure('probe outcome with the drive up, down, error', [d[0], d[1], e])
    if u.res.check('the probe tells the sign of a frequency error', abs(d[1] - d[0]) > 3 * e, round(float(d[1] - d[0]), 4), '> %.3f' % (3 * e)):
        u.sign = 1 if per > 0 else -1
    u.res.measure('sign of the frequency probe', u.sign)


def probe(u, k):
    """The frequency probe: 90 and 270 degrees in turn, so that a readout error does not shift the estimate."""
    up = (k % 2 == 0) == (u.sign > 0)
    return dict(kind='ge', tau=u.args.probe_us * 1e3, phi=90 + 180 * (k % 2), src='tracked', ftrk=1 if up else 2)


def lock(u):
    a, res, got = u.args, u.res, {}
    for sg in (1, -1, -1, 1) * 3:
        f = u.run([probe(u, 0), probe(u, 1)], 'lock', gain=a.gain_hz, acc=int(sg * a.lock_khz / u.lsb))
        if f is not None:
            got.setdefault(sg, []).append((f['T'] / (u.g * 1e6), f['acc'][:-1] * u.lsb))
    if len(got) < 2:
        return
    end = float(np.mean([y[len(y) // 2:].mean() for v in got.values() for _, y in v]))
    grid = np.linspace(0, min(x[-1] for v in got.values() for x, _ in v), 400)
    m = {sg: np.mean([np.interp(grid, x, y) for x, y in v], axis=0) - end for sg, v in got.items()}
    d = (m[1] - m[-1]) / 2                                                       # the planted error alone
    k = np.nonzero(d < d[0] / np.e)[0]
    sd = float(np.std([y[len(y) // 2:].std() for v in got.values() for _, y in v])), float(np.mean([y[len(y) // 2:].std() for v in got.values() for _, y in v]))
    t = float(grid[k[0]]) if len(k) else float('inf')
    print('  RESULT an error of %.1f kHz falls to 1/e in %.1f ms (%d probes) and to %.2f kHz at the end; the estimate then wanders by %.2f kHz' % (a.lock_khz, t, int(t / np.mean(np.diff(got[1][0][0]))) if len(k) else -1, d[-100:].mean(), sd[1]))
    res.measure('lock: 1/e time (ms), left at the end (kHz), wander (kHz)', [t, float(d[-100:].mean()), sd[1]])
    res.store('lock', np.column_stack([grid, m[1], m[-1]]))
    # the runs are at different times: the qubit's own wander between them does not cancel in d
    top = min(0.15 * a.lock_khz + 3 * sd[1] / np.sqrt(sum(len(v) for v in got.values())), 0.5 * a.lock_khz)
    res.check('the loop takes a planted frequency error away', abs(d[-100:].mean()) < top, round(float(d[-100:].mean()), 2), '< %.1f kHz' % top)
    u.acc = int(end / u.lsb)


def noise(u):
    a, edges = u.args, np.geomspace(1e-5, 1.0, 26)
    for us in a.noise_us:
        n = [0, 0, 0]
        rows = [dict(kind='ge', tau=us * 1e3, phi=90 + 180 * k, src='fixed') for k in range(2)]
        for i in range(a.noise_runs):
            f = u.run(rows, 'noise, %.0f us, run %d' % (us, i + 1), idle_us=a.freq_idle_us)
            if f is not None:
                s, t, _ = telegraph(f, 1)
                n = [x + y for x, y in zip(n, correlate(centred(s, f), t, u.g, edges))]
        if not np.ndim(n[0]):
            continue
        ok = n[2] > 300
        c, x, e = n[0][ok] / n[2][ok], n[1][ok] / n[2][ok], 1 / np.sqrt(n[2][ok])
        print('  RESULT probe of %.0f us: correlation of its outcomes at a distance of (ms) %s' % (us, '  '.join('%.3g: %+.3f(%d)' % (1e3 * q, v, round(1e3 * w)) for q, v, w in zip(x, c, e))))
        u.res.store('noise_%.0f' % us, np.column_stack([x, c, e]))


def freq(u):
    a, res = u.args, u.res
    out, trace, order = {x: [] for x in a.taus_us}, [], np.random.default_rng(a.seed + 3)
    warm = u.run([probe(u, 0), probe(u, 1)], 'freq, settle', gain=a.gain_hz)
    if warm is None:
        return
    fixed = u.acc                                                                # the fixed frequency: what a calibration just before gives
    base = u.lines['ge']
    u.lines['ge'] = ((base[0] + fixed) & 0xFFFFFFFF, base[1])
    t0 = time.time()
    try:
        for i in range(a.passes):
            for tau in order.permutation(a.taus_us):
                if u.out_of_time():
                    break
                test = [dict(kind='ge', tau=tau * 1e3, phi=x, src=s) for x in (0, 90, 180, 270) for s in ('tracked', 'fixed')]
                test += [dict(kind='echo', tau=tau * 1e3, phi=x, src='fixed') for x in (0, 180)]
                rows = [r for k, x in enumerate(test) for r in (probe(u, k), x)]
                f = u.run(rows, 'freq, %.0f us, pass %d' % (tau, i + 1), gain=a.gain_hz, idle_us=a.freq_idle_us)
                if f is not None:
                    out[tau].append(f)
                    trace.append((time.time() - t0, f['acc'][:-1:20] * u.lsb, f['T'][::20] / (u.g * 1e9)))
    finally:
        u.lines['ge'] = base
    tab = []
    for tau in a.taus_us:
        if out[tau]:
            tr, fx = turn_sums(out[tau], range(1, 16, 4)), turn_sums(out[tau], range(3, 17, 4))
            p = np.array([[rate(f, 17), rate(f, 19)] for f in out[tau]])
            ec = float((p[:, 0, 0] - p[:, 1, 0]).mean()), float(np.sqrt((p[:, :, 1] ** 2).sum()) / len(p))
            tab.append((tau, abs(tr[0]) / 2, tr[1] / 2, abs(fx[0]) / 2, fx[1] / 2, abs(ec[0]), ec[1], float(np.degrees(np.angle(tr[0])))))
            print('    %5.0f us: contrast tracked %.3f+-%.3f (%.0f deg)  fixed %.3f+-%.3f  echo %.3f+-%.3f  (%d runs)' % (tau, *[2 * v if k in (0, 1, 3, 4) else v for k, v in enumerate((
                tab[-1][1], tab[-1][2]))], tab[-1][7], 2 * tab[-1][3], 2 * tab[-1][4], tab[-1][5], tab[-1][6], len(out[tau])))
    if len(tab) < 3:
        return
    tab = np.array(tab)
    tab[:, 1:5] *= 2
    res.store('freq', tab)
    res.store('freq_trace', np.concatenate([np.stack([np.full(len(x), t), s, x], axis=1) for t, x, s in trace]))
    fit = {}
    for nm, k in (('tracked', 1), ('fixed', 3), ('echo', 5)):
        x, cov, chi = LV.least_squares(lambda v: (v[0] * np.exp(-(tab[:, 0] / v[1]) ** v[2]) - tab[:, k]) / np.maximum(tab[:, k + 1], 0.005), [0.8, 80.0, 1.5], [0.1, 3.0, 0.7], [1.05, 2000.0, 3.0])
        fit[nm] = dict(contrast=float(x[0]), T_us=float(x[1]), dT=float(np.sqrt(cov[1, 1])), power=float(x[2]), chi2=chi)
        print('  RESULT %s: 1/e after %.0f +- %.0f us (power %.2f, chi2 %.1f of %d points)' % (nm, x[1], fit[nm]['dT'], x[2], chi, len(tab)))
    res.measure('Ramsey and echo decay', fit)
    acc = np.concatenate([x for _, x, _ in trace])
    print('  RESULT the estimate moved by %.2f kHz (standard deviation), %.1f to %.1f kHz' % (acc.std(), acc.min(), acc.max()))
    res.measure('frequency estimate, kHz: mean, deviation', [float(acc.mean()), float(acc.std())])
    if u.board.fake:
        res.check('tracking keeps the contrast longer', fit['tracked']['T_us'] > 1.3 * fit['fixed']['T_us'], fit['tracked']['T_us'], '> 1.3 x %.0f' % fit['fixed']['T_us'])

    def draw(ax):
        for nm, k in (('tracked', 1), ('fixed', 3), ('echo', 5)):
            ax.errorbar(tab[:, 0], tab[:, k], tab[:, k + 1], fmt='o', label='%s: %.0f us' % (nm, fit[nm]['T_us']))
            x = np.linspace(0, tab[-1, 0], 200)
            ax.plot(x, fit[nm]['contrast'] * np.exp(-(x / fit[nm]['T_us']) ** fit[nm]['power']), 'C%d' % (k // 2), lw=1)
        ax.set_xlabel('time between the pulses (us)')
        ax.set_ylabel('contrast')
        ax.legend()
    res.plot(draw)


def split(u, quiet=False):
    """Frequency splitting now: Ramsey between h and i at 0 and 90 degrees; averaged over the parity cos(2 pi (center) d - phi + turn) cos(2 pi split d);
    turn: what the pulses' light shifts add."""
    a = u.args
    rows = [dict(kind='hi', tau=x, phi=p, src='fixed', kick=3 * (k + i & 1)) for k, x in enumerate(a.split_ns[:10]) for i, p in enumerate((0, 90))]
    keep, u.center = u.center, 0.0
    f = u.run(rows, 'split')
    u.center = keep
    if f is None:
        return None
    d = np.array([r['d'] / u.g / 1e3 for r in rows])                             # us
    ph = np.radians([r['phi'] for r in rows])
    p = np.array([rate(f, k) for k in range(len(rows))])
    model = lambda v: v[0] + v[1] * np.exp(-d / v[2]) * np.cos(2 * np.pi * v[3] * d) * np.cos(2 * np.pi * v[4] * d - ph + v[5])          # noqa: E731
    best = None
    for s0 in np.arange(0.1, 3.3, 0.2):
        for c0 in (-0.1, 0.1):
            r = LV.least_squares(lambda v: (model(v) - p[:, 0]) / p[:, 1], [0.5, 0.4, 3.0, s0, c0, 0.0], [0.2, 0.05, 0.3, 0.0, -0.5, -0.8], [0.8, 0.55, 60.0, 3.5, 0.5, 0.8], steps=30)
            if best is None or r[2] < best[2]:
                best = r
    v, cov, chi = best
    o = dict(split=float(v[3]), dsplit=float(np.sqrt(cov[3, 3])), center=float(v[4]), dcenter=float(np.sqrt(cov[4, 4])), contrast=float(2 * v[1]), T_us=float(v[2]), turn=float(np.degrees(v[5])), chi2=chi, n=len(rows))
    if not quiet:
        print('  RESULT h to i: center %+.1f +- %.1f kHz from --hi-freq, split +- %.3f +- %.3f MHz, phase offset %+.0f deg, contrast %.2f, chi2 %.0f of %d points' % (
            1e3 * o['center'], 1e3 * o['dcenter'], o['split'], o['dsplit'], o['turn'], o['contrast'], chi, len(rows)))
    u.res.arrays['split_%d' % len([k for k in u.res.arrays if k.startswith('split_')])] = np.column_stack([d, ph, p, model(v)])
    if o['dsplit'] < 0.1 * max(o['split'], 0.1) and chi < 6 * len(rows):
        u.split, u.center, u.turn = 1e3 * o['split'], 1e3 * o['center'] * u.sign, o['turn']
        return o
    return None


def parity_rows(u):
    """The parity probe: the pulses a quarter turn of the split apart, 90 and 270 degrees in turn. None when the split is too small or too large."""
    ns = u.args.parity_ns or 250.0 / (u.split / 1e3)
    if ns > 1500:
        return None
    ns = max(ns, u.slot / u.g)
    see = abs(np.sin(2 * np.pi * u.split * ns * 1e-6))                            # what one outcome can tell of the parity: 1 at a quarter turn
    if u.split and see < 0.5:
        u.res.note('the parity probe of %.0f ns is nearly blind at a splitting of +- %.2f MHz (%.2f of the full contrast): a quarter turn is %.0f ns' % (ns, u.split / 1e3, see, 2.5e5 / u.split))
        return None
    return [dict(kind='hi', tau=ns, phi=90 + 180 * k + u.turn, src='fixed', ltrk=1 if (k == 0) == (u.sign > 0) else 2, kick=0) for k in range(2)]


def telegraph(f, sign):
    """Outcomes as +-1 with the sign of the parity, and their times (s); shots that did not start in g left out."""
    s = np.where(f['o'], 1.0, -1.0) * np.where(f['row'] % 2 == 0, 1, -1) * sign
    return s[f['ok']], f['T'][f['ok']], f


def centred(s, f):
    """Outcomes less the mean of their row (a readout error or a phase offset is no correlation)."""
    r = f['row'][f['ok']]
    return s - np.array([s[r == k].mean() for k in (0, 1)])[r]


def correlate(s, t, g, edges):
    """Sums and counts of s(t) s(t + x) per bin of x (edges, s), from all pairs of up to len/4 shots apart."""
    num, cnt, sm = np.zeros(len(edges) - 1), np.zeros(len(edges) - 1), np.zeros(len(edges) - 1)
    t = t / (g * 1e9)
    lags = np.unique(np.round(np.geomspace(1, len(s) // 4, 60)).astype(int))
    for k in lags:
        x = t[k:] - t[:-k]
        b = np.digitize(x, edges) - 1
        ok = (b >= 0) & (b < len(num))
        num += np.bincount(b[ok], (s[k:] * s[:-k])[ok], len(num))
        sm += np.bincount(b[ok], x[ok], len(num))
        cnt += np.bincount(b[ok], minlength=len(num))
    return num, sm, cnt


def by_lag(runs, g, lags=(1, 2, 3, 4, 5, 6, 8, 10, 13, 17, 22, 30, 40, 60, 100)):
    """Correlation at a distance of k shots: rows (mean distance (s), value, error from the scatter of the runs or the counts). Not binned by the time
    between two shots: a shot's duration depends on its outcome, so a narrow time bin selects outcomes."""
    out = []
    for k in lags:
        c = np.array([np.mean(x[k:] * x[:-k]) for x in (centred(s, f) for s, _, f in runs)])
        n = sum(len(s) - k for s, _, _ in runs)
        dt = np.mean([np.mean(t[k:] - t[:-k]) for _, t, _ in runs]) / (g * 1e9)
        out.append((dt, c.mean(), max(c.std(ddof=1) / np.sqrt(len(c)) if len(c) > 3 else 0.0, 1 / np.sqrt(n))))
    return np.array(out)


def filtered(s, t, g, c, rate_hz):
    """Two-state filter: probability of + after every outcome; c: contrast of an outcome, rate_hz: jumps per second."""
    p, out, t = 0.5, np.zeros(len(s)), t / (g * 1e9)
    for i in range(len(s)):
        if i:
            m = 0.5 * (1 - np.exp(-2 * rate_hz * (t[i] - t[i - 1])))
            p = p * (1 - m) + (1 - p) * m
        a, b = p * (1 + c * s[i]), (1 - p) * (1 - c * s[i])
        p = a / (a + b)
        out[i] = p
    return out


def parity(u):
    for x in u.args.idle_us:
        parity_at(u, x, ', %.0f us idle' % x if len(u.args.idle_us) > 1 else '')


def parity_at(u, idle, label):
    a, res = u.args, u.res
    key = label and '_%.0f' % idle
    runs, splits = [], []
    for i in range(a.parity_runs):
        if u.out_of_time():
            break
        o = split(u, quiet=i > 0) if i == 0 or not a.parity_ns else o
        if a.parity_ns and not o:                                                # the probe does not need the splitting
            o, u.split = dict(split=np.nan, dsplit=np.nan, center=0.0), u.split or 0.0
        rows = parity_rows(u) if o else None
        if rows is None:
            res.note('parity run %d left out: %s' % (i + 1, 'no clear splitting' if not o else 'splitting too small'))
            continue
        splits.append((time.time() - u.t0, o['split'], o['dsplit'], o['center']))
        f = u.run(rows, 'parity, run %d' % (i + 1), llr_gain=a.parity_gain, idle_us=idle)
        if f is None:
            continue
        s, t, f = telegraph(f, u.sign)
        runs.append((s, t, f))
    if not runs:
        res.note('no parity run' + label)
        return
    x, c, e = by_lag(runs, u.g).T
    fit = lambda v: v[0] ** 2 * np.exp(-2 * np.exp(v[1]) * x) + v[2]                                      # noqa: E731
    best = min((LV.least_squares(lambda v: (fit(v) - c) / e, [0.6, np.log(r0), 0.0], [0.02, np.log(0.1), -0.2], [1.0, np.log(3e4), 0.2]) for r0 in (3, 30, 300, 3000)), key=lambda r: r[2])
    v, cov, chi = best
    con, hz = float(v[0]), float(np.exp(v[1]))
    dhz = hz * float(np.sqrt(cov[1, 1]))
    per = np.mean([np.diff(t).mean() / (u.g * 1e3) for _, t, _ in runs])
    splits = np.array(splits)
    print('  RESULT parity%s: %d runs of %d shots, %.1f readouts each, one every %.1f us; contrast of one outcome %.2f; %.1f +- %.1f jumps per second (one in %.2f ms), chi2 %.0f of %d; split %.2f to %.2f MHz' % (
        label, len(runs), len(runs[0][0]), np.mean([f['rounds'] for _, _, f in runs]), per, con, hz, dhz, 1e3 / hz, chi, len(c), np.nanmin(splits[:, 1]) if np.isfinite(splits[:, 1]).any() else np.nan, np.nanmax(splits[:, 1]) if np.isfinite(splits[:, 1]).any() else np.nan))
    p = [filtered(s, t, u.g, min(con, 0.98), hz) for s, t, _ in runs]
    sure = float(np.mean([np.maximum(q, 1 - q).mean() for q in p]))
    live = float(np.mean([((f['llr'][:-1][f['ok']] >= 0) == (q >= 0.5)).mean() for q, (_, _, f) in zip(p, runs)]))
    seen = 0                                                                     # a jump: from more than 0.9 sure of one parity to more than 0.9 of the other
    for q in p:
        z = np.where(q > 0.9, 1, np.where(q < 0.1, -1, 0))
        seen += np.count_nonzero(np.diff(z[z != 0]))
    jumps = float(seen / sum(f['seconds'] for _, _, f in runs))
    print('  RESULT the best filter afterwards is %.1f %% sure of the parity on average and sees %.0f jumps per second; the conductor\'s estimate agrees with it in %.1f %% of the shots' % (100 * sure, jumps, 100 * live))
    res.measure('parity' + label, dict(runs=len(runs), shot_us=float(per), contrast=con, jumps_per_s=hz, error=dhz, offset=float(v[2]), chi2=chi, sure=sure, conductor_agrees=live, seen_per_s=jumps))
    res.store('splits' + key, splits)
    res.store('correlation' + key, np.column_stack([x, c, e, fit(v)]))
    for k, (s, t, _) in enumerate(runs):
        res.store('telegraph%s_%d' % (key, k), np.column_stack([t / (u.g * 1e9), s, p[k]]).astype(np.float32))
    u.parity = con, hz
    if u.board.fake:
        true = 500.0 / a.fake_parity_ms * 2
        res.check('the planted jump rate comes back', abs(hz - true) < 4 * dhz + 0.15 * true, round(hz, 1), round(true, 1))
        res.check('the planted splitting comes back', abs(np.median(splits[:, 1]) - a.fake_split_mhz) < 0.05, float(np.median(splits[:, 1])), a.fake_split_mhz)

    def draw(ax):
        s, t, _ = runs[-1]
        m = t < t[0] + 0.05 * u.g * 1e9
        y = t[m] / (u.g * 1e6)
        ax.plot(y, s[m] * 1.1, '.', ms=2, color='0.6', label='outcomes')
        ax.plot(y, 2 * p[-1][m] - 1, 'C0', label='parity from them')
        ax.set_xlabel('time (ms)')
        ax.set_ylabel('charge parity')
        ax.legend(loc='center right')
    res.plot(draw)


def steer(u):
    a, res = u.args, u.res
    out, order = {x: [] for x in a.steer_ns}, np.random.default_rng(a.seed + 4)
    for i in range(a.passes):
        for ns in order.permutation(a.steer_ns):
            if u.out_of_time():
                break
            o = split(u, quiet=True) if not (a.parity_ns and u.split) else True
            pr = parity_rows(u) if o else None
            if pr is None:
                continue
            test = [dict(kind='hi', tau=ns, phi=x, src=s, kick=0) for x in (0, 90, 180, 270) for s in ('tracked', 'fixed')]
            rows = [r for k, x in enumerate(test) for r in (pr[k % 2], x)]
            f = u.run(rows, 'steer, %.0f ns, pass %d' % (ns, i + 1), llr_gain=a.parity_gain)
            if f is not None:
                out[ns].append(f)
    tab = []
    for ns in a.steer_ns:
        if out[ns]:
            q = []
            for ks in (range(1, 16, 4), range(3, 17, 4)):                        # the splitting differs from run to run: combine the sizes
                z = [turn_sums([f], ks) for f in out[ns]]
                sq = np.array([abs(c) ** 2 - 2 * e ** 2 for c, e in z])
                m = float(np.sqrt(max(sq.mean(), 0)))
                q += [m, float(np.mean([e for _, e in z]) / np.sqrt(len(z)))]
            tab.append([ns] + q)
            print('    %5.0f ns: contrast at the tracked parity\'s frequency %.3f+-%.3f, at the center %.3f+-%.3f (%d runs)' % (*tab[-1], len(out[ns])))
    if not tab:
        res.note('no steer run')
        return
    tab = np.array(tab)
    res.store('steer', tab)
    m = tab[:, 0] >= 500
    if m.any():
        x = [float((tab[m, k] / tab[m, k + 1] ** 2).sum() / (1 / tab[m, k + 1] ** 2).sum()) for k in (1, 3)]
        print('  RESULT from 0.5 us on: mean contrast %.3f with the parity tracked, %.3f at the center' % tuple(x))
        res.measure('steer: mean contrast tracked, center', x)
        if u.board.fake:
            res.check('the tracked parity gives more contrast', x[0] > x[1] + 0.05, x[0], '> %.3f + 0.05' % x[1])


def body(board, args, res):
    if not board.desc.get('bits'):
        raise Q.Skip('this image has no second threshold ([player] bits)')
    need = [x for x in ('split', 'parity', 'steer') if x in args.stages]
    if need and not (args.ef_freq and args.fh_freq and args.hi_freq):
        raise Q.Abort('%s: --ef-freq, --fh-freq and --hi-freq' % ' '.join(need))
    if not 1 <= args.max_rounds <= 62:
        raise Q.Abort('--max-rounds 1 .. 62')
    S1.readout_limit(board, args)
    args.rounds = 1
    fault, args.dry_fault = args.dry_fault, None
    try:
        t = RS.Test(board, args, res)
        t.fault = None
        gauss = RS.calibrate(t)
        t.fault = fault if board.fake else None
        u = Track(t, gauss)
        for x in STAGES:
            if x in args.stages:
                print('  %s' % x)
                globals()[x](u)
        u.finish()
    finally:
        board.q2.bits_config()


if __name__ == '__main__':
    sys.exit(Q.main('q2t28_track', __doc__, add_args, body))
