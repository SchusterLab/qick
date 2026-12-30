#!/usr/bin/env python3
"""Q2T19 the phase frames of every tone (as many as its channel has): preload, rates, set, updates from the tables and from a stream, readback.

For images with [player] frames = true (g1-bfg1-branch; slab/notes/qick2-frames.md). The conductor (s3_frames.hex)
prepares new frames and rates per tone for every shot while the shot before still plays; the shot loads them,
plays pulses in all frames, changes the frames (add before, add after, set) from the tables and from a stream, and
ends with pulses in all frames.

  digital    --shots shots, every value new per shot (xorshift32), --runs seeds. Pass: the frames read back from
             every player equal the emulator's for the last shot, turned on at their rates to the moment of the
             snapshot, bit for bit; the exact number of pulses; no late, stale, underrun or lost-command flag.
  phase      the readout tone plays the same one-shot program --reps times and ends with --marks long pulses in the
             eight frames, in random order; the raw capture takes them, averaged coherently as in q2t17. Pass: the
             captured phases follow the emulator's frames: the coherent sum over the pulses, each turned back by
             its predicted phase, is far above what shuffled predictions give. This shows that the frame that is
             read back is also the one the tone plays with. (Needs a cable from the tone to the capture.)

Amplitudes: digital --play-amp (default 0.001), phase --amp. Limits and cards as q2t01. Dry run: the programs run on the
image's emulator and the capture is made from its pulses; --dry-fault shows that the checks catch a rate that is not
loaded (rate), a set that adds (set) and pulses in the wrong frame (frame, part phase).
"""
import sys

import numpy as np

import q2_harness as Q
import q2t01_tone as T1
from q2t17_stream import CTL, setup_env, tone_cycles
from q2t18_condstream import need, run_program, xorshift

PARTS = ('digital', 'phase')
LAG_MARK = 64                                    # G cycles between two pulses of the phase part


ORDER = [int(k) for k in np.random.default_rng(0).integers(0, 8, 4096)]      # frames of the phase part's long pulses: no
# period, so that neither a delay nor a wrong frame can look like another place in the order


def add_args(p):
    p.add_argument('--parts', nargs='+', default=list(PARTS), choices=PARTS)
    p.add_argument('--tones', nargs='+', default=None, metavar='NAME', help='digital: ' + Q.TONES_HELP)
    p.add_argument('--shots', type=int, default=20000)
    p.add_argument('--runs', type=int, default=3)
    p.add_argument('--play-amp', type=float, default=0.001)
    p.add_argument('--head-tone', type=int, default=900, help='G cycles of head per tone (at least %d in all): '
                   'each tone needs 6.4 kB per shot from the one memory' % HEAD)
    p.add_argument('--rate-shift', type=int, default=16, help='rates are 32-bit draws >> this')
    p.add_argument('--freq', type=float, default=None, help='tone frequency, MHz (required on a board)')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='phase: amplitude, fraction of full scale')
    p.add_argument('--channel', type=int, default=None, help='phase: channel (default: the last one, the readout; required with several drive channels, or --tone)')
    p.add_argument('--tone', default=None, help='phase: tone (default: the last one of the channel)')
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--marks', type=int, default=240)
    p.add_argument('--reps', type=int, default=200)
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--seed', type=int, default=19)
    p.add_argument('--dry-shots', type=int, default=3)
    p.add_argument('--dry-fault', default=None, choices=['rate', 'set', 'frame'])


HEAD, LEAD = 5000, 2300                         # LEAD: G cycles per tone for its commands (17 with eight frames)


def tables(board, i, rng, gain, dur, marks=0):
    """(tables, stream, G cycles of a shot) of tone i. Block 0: the load, pulses in all frames with every kind of
    update, the wait for the stream; block 1 the stream (updates, and pulses with added phases); block 2 pulses in all frames."""
    from qick.qick2 import stream as S
    from qick.qick2.player_emu import Fixed, Tables
    tb = Tables(board.q2.player_cfg(i))
    head = max(HEAD, board.args.head_tone * len(board.desc['tones']))
    nf = tb.cfg.nFrames
    fw = Q.pulse_freq_word(board, i, board.args.freq)
    tb.pulse(gain=0, dur=0, load=True)
    for k in range(nf):
        tb.pulse(freq=fw, phase=int(rng.integers(0, 1 << 32)), gain=gain, env=0, dur=32, frame=k,
                 when=['none', 'before', 'after', 'set'][k % 4], inc=int(rng.integers(0, 1 << 32)))
    for k in range(nf):
        tb.pulse(gain=0, dur=0, frame=k, when=['before', 'set'][k % 2])
    for k in range(nf):
        tb.pulse(freq=fw, phase=0, gain=gain, env=0, dur=dur, frame=k)
    tb.block([(0, 8)] + [(1 + k, 12 + 3 * k) for k in range(nf)], length=head, next=Fixed(1))
    tb.block([], length=8, reps=4, next=Fixed(2))
    n = marks or nf
    order = [k % nf for k in ORDER[:n]] if marks else range(nf)
    tb.block([(1 + 2 * nf + k, 8 + j * (dur // 16)) for j, k in enumerate(order)], length=16 + n * (dur // 16))
    data, total = b'', head + 16 + n * (dur // 16)
    for _ in range(4):
        rec, at = [], 2
        for _ in range(200):
            v = int(rng.integers(0, 1 << 32))
            if rng.random() < 0.6:
                rec.append((int(rng.integers(1 + nf, 1 + 2 * nf)), at, 0, 3, v))
                at += 1
            else:
                rec.append((int(rng.integers(1, 1 + nf)), at, 0, 1, v))
                at += int(rng.integers(2, 6))
        data += S.segment(S.FULL64, at + 6, rec)
        total += at + 6
    return tb, data, total


def last_shot(board, tb, data, draws, shift, T, total):
    """The player model after the shot that starts at player time T with these sixteen draws."""
    import copy
    from qick.qick2 import stream as S
    from qick.qick2.player_emu import Cmd, Inp
    t2 = copy.copy(tb)
    nf = tb.cfg.nFrames
    t2.fpre, t2.frate = list(draws[:nf]), [x >> shift for x in draws[8:8 + nf]]
    p = S.StreamPlayer(t2, [], stream=[1], opens={0: 0}, reader=lambda: S.MemReader(lambda k: data))
    p.run(total + 200, {0: Inp([Cmd.start_at(0, 100)])})
    p.t0 = T - 100                               # player time of the model's cycle 0
    return p


def faulty(tb, fault):
    """Tables as a faulty player would play them (dry runs)."""
    import copy
    import dataclasses
    if fault not in ('set', 'frame'):
        return tb
    t2, nf = copy.copy(tb), tb.cfg.nFrames
    if fault == 'set':
        t2.pulses = [dataclasses.replace(p, when='after') if p.when == 'set' else p for p in tb.pulses]
    else:
        t2.pulses = [dataclasses.replace(p, frame=(p.frame + 1) % nf) if k > 2 * nf else p for k, p in enumerate(tb.pulses)]
    return t2


def emulate(board, words, par, tbs, streams, st, fault=None):
    from qick.qick2 import top_emu
    em = top_emu.Q2Emu(board.desc)
    em.stream_memory(st.mem.read, st.table)
    for i, tb in tbs.items():
        em.tables(i, (tb.cfg, faulty(tb, fault)), stream=[1], opens={0: 0})
    if fault == 'rate':
        par = par[:7] + [31]
    return em.run_conductor(words, params=par, until=4000 + par[2] + par[0] * par[1])


def digital(board, args, res, st, words):
    q2, d = board.q2, board.desc
    g, nt = d['clocks']['G_MHz'] * 1e6, len(d['tones'])
    on, silent = Q.pick_many(d, args.tones)
    board.will_drive(on, silent)
    on = {t['index'] for t in on}
    rng = np.random.default_rng(args.seed)
    shots = args.dry_shots if board.fake else args.shots
    tbs, streams, total = {}, {}, 0
    for i in range(nt):
        setup_env(board, i)
        tbs[i], streams[i], n = tables(board, i, rng, board.gain_word(args.play_amp) if i in on else 0, 32)
        st.put(i, 0, streams[i])
        total = max(total, n)
    period = max(total + 200, LEAD * nt + 400)
    for run in range(1 if board.fake else args.runs):
        seed = int(np.random.default_rng(args.seed + 100 + run).integers(1, 1 << 31))
        x = seed
        for _ in range((shots - 1) * nt * 16):
            x = xorshift(x)
        draws = []
        for _ in range(nt * 16):
            x = xorshift(x)
            draws.append(x)
        for i in range(nt):
            q2.load_tables(i, tbs[i], stream=[1], opens={0: 0})
        par = [shots, period, LEAD * nt, 0, 0, seed, nt, args.rate_shift]
        if board.fake:
            r = emulate(board, words, par, tbs, streams, st, args.dry_fault)
            mark, snaps = r.marks[-1], []
            for t in d['tones']:
                p, z = r.players[t['name']], r.tones[t['name']]
                at = 1777                                     # the snapshot comes this much later
                snaps.append(dict(r.flags[t['name']], cmd_lost=False, first=None, pulses=sum(e.dur > 0 for e in z.pulses),
                                  frames=[(p.frames.get(k, 0) + p.rate[k] * at) % (1 << 32) for k in range(p.cfg.nFrames)], frames_t=p.t + z.t0 + at,
                                  stream=dict(late=False, bad_header=False)))
        else:
            c = run_program(board, words, par, shots * period / g)
            mark, snaps = c['mark'], [q2.player(i).snapshot() for i in range(nt)]
        res.measure('digital, run %d' % (run + 1), '%d shots of %.1f us on %d tones' % (shots, period / g * 1e6, nt))
        for i, t in enumerate(d['tones']):
            s, nm = snaps[i], 'digital, run %d, tone %s' % (run + 1, t['name'])
            T = s['frames_t'] - ((s['frames_t'] - mark - d['timing']['player_time_offset']) & 0xFFFFFFFF)    # the last shot's player time
            p = last_shot(board, tbs[i], streams[i], draws[16 * i:16 * i + 16], args.rate_shift, T, total)
            dt = s['frames_t'] - (p.t0 + p.t)
            want = [(p.frames.get(k, 0) + p.rate[k] * dt) % (1 << 32) for k in range(p.cfg.nFrames)]
            off = [((a - b + (1 << 31)) % (1 << 32) - (1 << 31)) * 360 / 2 ** 32 for a, b in zip(s['frames'], want)]
            res.check('%s: the frames read back as predicted' % nm, s['frames'] == want, 'largest difference %.4g deg' % max(map(abs, off)), 'equal')
            n = shots * sum(r[0] == 'pulse' and r[1].dur > 0 for r in p.log)
            res.check('%s: every pulse counted' % nm, s['pulses'] == n, s['pulses'], n)
            bad = [k for k in ('late', 'stale', 'underrun', 'cmd_lost') if s[k]] + [k for k in ('late', 'bad_header') if s['stream'][k]]
            res.check('%s: no late, stale, underrun or lost-command flag' % nm, not bad, dict(flags=bad, first=s['first']) if bad else 'none', 'none')


def score(z, phi):
    """Largest coherent sum of z[delay, pulse] turned back by phi (turns), over the delays and both senses of rotation;
    the same for CTL shuffles of phi. Returns (score, shuffled scores, delay index, sense)."""
    rng = np.random.default_rng(1)
    turn = np.exp(-2j * np.pi * phi)

    def both(w):
        return np.abs(np.stack([z @ w, z @ w.conj()]))
    s = both(turn)
    k, i = np.unravel_index(int(s.argmax()), s.shape)
    return float(s.max()), np.array([both(rng.permutation(turn)).max() for _ in range(CTL)]), int(i), 1 if k == 0 else -1


def phase(board, args, res, st, words):
    q2, d = board.q2, board.desc
    ch, tone = Q.pick_channel(d, args.channel, args.tone, default=len(d['channels']) - 1)
    ci, tone, cap = ch['index'], tone['index'], d['captures'][args.capture]
    board.will_drive([d['tones'][tone]], d['tones'][:tone])
    fs, g = d['clocks']['adc_fs_MSps'], d['clocks']['G_MHz']
    spg = int(round(fs / g))
    board.set_dac_card(ci, args.dac_att[0], args.dac_att[1], T1.filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, T1.filt(args.adc_filter))
    board.dac_zone(ci, [args.freq], args.zone)
    rng = np.random.default_rng(args.seed + 1)
    setup_env(board, tone, 16 * LAG_MARK)
    N = args.marks
    tb, data, total = tables(board, tone, rng, board.gain_word(args.amp), 16 * LAG_MARK, marks=N)
    nf = tb.cfg.nFrames
    st.put(tone, 1, data)
    seed = int(rng.integers(1, 1 << 31))
    nt = tone + 1
    x, draws = seed, []
    for _ in range(16 * nt):
        x = xorshift(x)
        draws.append(x)
    for i in range(tone):
        silent = tables(board, i, np.random.default_rng(3), 0, 32)
        st.put(i, 1, silent[1])
        q2.load_tables(i, silent[0], stream=[1], opens={0: 1})
    t0_marks = total - (16 + N * LAG_MARK) + 8                    # the first long pulse, from the shot's start
    dly = int(round(2.0 * g))
    nw = min(cap['words'], Q.SAFE['max_cap_words'])
    ng = min(N, (nw * cap['samples_per_word'] // spg - dly - 16) // LAG_MARK)
    if ng < 64:
        raise Q.Abort('the capture holds only %d pulses' % ng)
    word = int(Q.pulse_freq_word(board, tone, args.freq))
    # the predicted phase of every pulse beyond the tone's own at absolute time: its frame, in turns
    p = last_shot(board, tb, data, draws[16 * tone:], args.rate_shift, 100, total)
    marks = [r[1] for r in p.log if r[0] == 'pulse'][-N:]
    phi = np.array([(e.phase - e.freq * e.tAbs) % (1 << 32) for e in marks]) / 2.0 ** 32
    off = np.arange(0, dly * spg, 4 * spg)
    e = off[:, None] + np.arange(ng) * LAG_MARK * spg
    par = [1, total + 200, 0, 0, 0, seed, nt, args.rate_shift]
    lead = q2.lead_cycles(24) if not board.fake else 20000
    par[2] = int(lead)
    if not board.fake:
        q2.cond_load(words)
    z = 0
    for rep in range(max(1, args.reps)):
        q2.load_tables(tone, tb, stream=[1], opens={0: 1})
        if board.fake:
            t = q2.time() + int(0.05 * g * 1e6)
        else:
            q2.cond_params(par)
            q2.cond_run()
            while q2.cond_status()['nmark'] < 1:
                pass
            now, m = q2.time(), q2.cond_status()['mark']
            t = now + ((m - now + (1 << 31)) % (1 << 32) - (1 << 31))           # the shot's system time
        first_t = t + t0_marks
        q2.capture_arm(cap['index'], first_t - 8, nw)
        if board.fake:
            f = last_shot(board, faulty(tb, args.dry_fault), data, draws[16 * tone:], 31 if args.dry_fault == 'rate' else args.rate_shift, 100, total)
            ph = np.array([(q.phase - q.freq * q.tAbs) % (1 << 32) for q in [r[1] for r in f.log if r[0] == 'pulse'][-N:]]) / 2.0 ** 32
            n = np.arange(nw * cap['samples_per_word'])
            k = np.minimum(np.maximum(n - 8 * spg - 700 * spg // 2, 0) // (LAG_MARK * spg), N - 1)
            x = np.random.default_rng(rep).normal(0, 40.0, len(n)) + 6.0 * np.cos(2 * np.pi * (tone_cycles(word, (first_t - 8) * spg + n, spg) + ph[k]) + 0.3)
            board.window.mem[('cap', cap['index'])] = np.round(x).astype(np.int16)
        x, tc = q2.capture_read(cap['index'], nw)
        if int(first_t) < int(tc):
            raise Q.Abort('the capture began after the first pulse')
        x = np.asarray(x, float)
        n = int(tc) * spg + np.arange(len(x))
        y = np.concatenate([[0], np.cumsum((x - x.mean()) * np.exp(-2j * np.pi * tone_cycles(word, n, spg)))])
        first = int(first_t - tc) * spg
        z = z + (y[first + e + LAG_MARK * spg] - y[first + e]) / max(1, args.reps)
    res.store('phase_mean', z)
    s, ctl, i, sense = score(z, phi[:ng])
    lim = float(ctl.mean() + Q.DETECT_SIGMA * ctl.std())
    err = np.angle(z[i] * np.exp(-2j * np.pi * sense * phi[:ng]))
    err = np.angle(np.exp(1j * (err - np.angle(np.exp(1j * err).mean()))))
    by = [np.degrees(np.angle(np.exp(1j * err[np.array(ORDER[:ng]) % nf == k]).mean())) for k in range(nf)]
    res.measure('phase: pulses analysed, captures averaged', [int(ng), int(args.reps)])
    res.measure('phase: delay to the capture', round(off[i] / fs * 1000, 1), 'ns')
    res.measure('phase: scatter per pulse', round(float(np.degrees(err.std())), 1), 'deg')
    res.measure('phase: mean error per frame', [round(float(v), 1) for v in by], 'deg')
    res.check('phase: the captured phases follow the predicted frames', s >= lim, round(s, 1), '>= %.1f (shuffled %.1f)' % (lim, ctl.mean()))
    wrong = int((np.abs(err) > np.pi / 4).sum())
    res.check('phase: pulses more than 45 deg off', wrong <= 0.05 * ng, wrong, '<= %d of %d' % (0.05 * ng, ng))
    if not board.fake:
        s = q2.player(tone).snapshot()
        res.check('phase: no late, stale or underrun flag', not (s['late'] or s['stale'] or s['underrun']), s['first'], 'none')


def body(board, args, res):
    from qick.qick2 import stream_drv
    board.args = args
    words = need(board, board.q2.has_frames() and board.desc.get('stream'), 's3_frames.hex', 'phase frames with streaming')
    from q2t17_stream import without_capture
    args.parts = without_capture(board, args.parts, 'phase')
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (the tone frequency in MHz)')
        args.freq = 1000.0
    st = stream_drv.Streams(board.q2, mem=stream_drv.FakeMem() if board.fake else None)
    st.wait_memory()
    for part in args.parts:
        st.next = 0
        (digital if part == 'digital' else phase)(board, args, res, st, words)


if __name__ == '__main__':
    sys.exit(Q.main('q2t19_frames', __doc__, add_args, body))
