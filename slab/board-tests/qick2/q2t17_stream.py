#!/usr/bin/env python3
"""Q2T17 sequence streaming: 1e5 random gates per shot from the PL DDR4 at one gate every 2 G cycles (3.7 ns).

For images with [player] stream = true (g1-bfg1-stream; slab/notes/qick2-stream-rtl.md). Parts (--parts):

  play      every tone plays its own random sequence of --gates gates (GRID8, 1 byte per gate, one every
            --step G cycles) and a recovery pulse, --shots times, all tones at once; each shot opens its
            stream again. Pass: the player counts exactly shots x (gates + 1) pulses; no late, stale,
            underrun or lost-command flag; no late record or header; the reader read exactly the streams'
            bursts, without an error. (Overlap flags are expected: a pulse is longer than the spacing.)
  pattern   the readout tone plays --pattern-gates slow gates (--pattern-step G cycles each) with random
            phases 0/90/180/270 from memory; the raw capture takes the gates near the END of the stream.
            --pattern-reps plays are averaged coherently: each capture is turned by the tone's exact phase at
            its absolute time, so a tone far below the receiver's noise in one capture still shows.
            Pass: the captured phases follow the sequence: the coherent sum over the gates, each turned
            back by its programmed phase, is at least 6 times what shuffled sequences give (both at their
            best delay). Shows that the right record plays at the right time after a long stream.
  underrun  the play stream with a wait of only --short-wait cycles in front of it: the data cannot be
            there. Pass: the player raises underrun, with a time and record number. (A fault here is the wanted result.)
  rate      how fast the memory path delivers: all tones play records of 8 bytes every 2 G cycles, more than the
            memory can give, and the reader's burst counter is read against the system time. The players run dry and
            play late: only the rate counts. Pass (4 tones or more): at least --min-rate GB/s. Boards only.

Amplitudes: play uses --play-amp (default 0.001: only counts and flags matter), pattern --amp. Limits and
cards as q2t01. Dry run: the parts run on the emulator (qick.qick2.stream) with the tables and the streams
read back from a stand-in memory; --dry-fault shows that the checks catch a dropped gate (drop), a wrong
order (order: neighbouring gates swapped) and a missing underrun flag (noflag).
"""
import sys

import numpy as np

import q2_harness as Q
import q2t01_tone as T1

PARTS = ('play', 'pattern', 'underrun', 'rate')
CTL = 200                                     # shuffled sequences for the pattern's noise level


def add_args(p):
    p.add_argument('--parts', nargs='+', default=list(PARTS), choices=PARTS)
    p.add_argument('--tones', nargs='+', default=None, metavar='NAME', help='play, underrun, rate: ' + Q.TONES_HELP)
    p.add_argument('--gates', type=int, default=100000)
    p.add_argument('--step', type=int, default=2, help='play: G cycles per gate')
    p.add_argument('--shots', type=int, default=20)
    p.add_argument('--wait', type=int, default=8000, help='G cycles between opening a stream and playing it')
    p.add_argument('--short-wait', type=int, default=64)
    p.add_argument('--play-amp', type=float, default=0.001)
    p.add_argument('--freq', type=float, default=None, help='tone frequency, MHz (required on a board)')
    p.add_argument('--amp', type=float, default=Q.DEFAULT_AMP, help='pattern: amplitude, fraction of full scale')
    p.add_argument('--channel', type=int, default=None, help='pattern: channel (default: the last one, the readout; required with several drive channels, or --tone)')
    p.add_argument('--tone', default=None, help='pattern: tone (default: the last one of the channel)')
    p.add_argument('--capture', type=int, default=0)
    p.add_argument('--min-rate', type=float, default=5.7, help='rate: GB/s of all tones together')
    p.add_argument('--rate-records', type=int, default=40000)
    p.add_argument('--pattern-gates', type=int, default=20000)
    p.add_argument('--pattern-step', type=int, default=64)
    p.add_argument('--pattern-reps', type=int, default=200, help='pattern: captures averaged (0.1 s of play per 40)')
    p.add_argument('--zone', type=int, default=None, choices=[1, 2])
    p.add_argument('--dac-att', type=float, nargs=2, default=[20.0, 20.0], metavar=('ATT1', 'ATT2'))
    p.add_argument('--adc-att', type=float, default=20.0)
    p.add_argument('--dac-filter', default='bypass')
    p.add_argument('--adc-filter', default='bypass')
    p.add_argument('--seed', type=int, default=17)
    p.add_argument('--dry-fault', default=None, choices=['drop', 'order', 'noflag'])


def grid_stream(seq, step):
    """GRID8 segments (at most 65536 cycles each) of a gate sequence, and their number."""
    from qick.qick2 import stream as S
    n = -(-len(seq) * step // 65000)
    return b''.join(S.segment(S.GRID8, step * len(s), s, step) for s in np.array_split(seq, n)), n


def tables(board, tone, freq_word, gain, dur, nseg, wait, shots, recovery=True):
    """Block 0 opens stream 0 and waits, block 1 plays it, block 2 ends the shot. Pulses 0..3: the gate
    at 0, 90, 180, 270 degrees."""
    from qick.qick2.player_emu import Fixed, Loop, Tables
    tb = Tables(board.q2.player_cfg(tone))
    for k in range(4):
        tb.pulse(freq=freq_word, phase=k << 30, gain=gain, env=0, dur=dur)
    rec = tb.pulse(freq=freq_word, phase=0x12345678, gain=gain, env=0, dur=dur)
    tb.block([], length=wait, next=Fixed(1))
    tb.block([], length=8, reps=nseg, next=Fixed(2))
    tb.block([(rec, 0)] if recovery else [], length=max(8, dur // 16 + 1), next=Loop(0, shots, 0, None))
    return tb


def emulate(board, st, tone, tb, seconds, late=None):
    """The tone's player on the emulator with its stream read back from the stand-in memory (its first
    shot; memory as measured). Returns (flags, pulses, first fault)."""
    from qick.qick2 import stream as S
    from qick.qick2.player_emu import Cmd, Inp
    base, n = st.table[(tone, 0)]
    data = st.mem.read(base * 1024, n + -n % 64)[:n]
    p = S.StreamPlayer(tb, [data], stream=[1], opens={0: 0})
    S.lockstep([p], S.Mem(seed=3), int(seconds), inputs={0: {0: Inp([Cmd.start(0)])}})
    return p.flags, [r[1] for r in p.log if r[0] == 'pulse'], p.first


def setup_env(board, tone, n=1024):
    env = np.full(n, 32767, dtype=np.int64)
    board.q2.load_envelope(tone, env, np.zeros_like(env))


def play_gain(board, tone):
    """--play-amp for the tones that play, 0 for the others."""
    return board.gain_word(board.args.play_amp) if tone in [t['index'] for t in board.args.on] else 0


def play(board, args, res, st, short=False):
    q2, d = board.q2, board.desc
    name = 'underrun' if short else 'play'
    rng = np.random.default_rng(args.seed)
    wait = args.short_wait if short else args.wait
    shots = 1 if short else args.shots
    tones = [t['index'] for t in d['tones']]
    tbs, nb = {}, 0
    for i in tones:
        seq = rng.integers(0, 4, args.gates)
        if args.dry_fault == 'drop' and board.fake and i == tones[-1]:
            seq[args.gates // 2] = 255                # a grid slot without a gate
        data, nseg = grid_stream(seq, args.step)
        setup_env(board, i)
        tbs[i] = tables(board, i, Q.pulse_freq_word(board, i, args.freq), play_gain(board, i), 32, nseg, wait, shots)
        st.put(i, 0, data)
        nb += -(-len(data) // 1024) * shots
        q2.load_tables(i, tbs[i], stream=[1], opens={0: 0})
    b0 = st.status()['bursts']
    cycles = shots * (wait + args.gates * args.step + 8)
    t = board.ahead(12 * len(tones), '%s start' % name)
    for i in tones:
        q2.start_at(i, 0, t)
    board.check_ahead(t, 'the %s start' % name)
    if not board.fake:
        import time
        time.sleep(cycles / (d['clocks']['G_MHz'] * 1e6) + 0.05)
        while q2.time() < t + cycles + 2000:
            time.sleep(0.01)
    s = st.status()
    res.measure('%s: played' % name, '%d shots of %d gates, one per %.2f ns, on %d tones: %.2f ms' % (
        shots, args.gates, args.step * 1000 / d['clocks']['G_MHz'], len(tones), cycles / d['clocks']['G_MHz'] / 1000))
    for i in tones:
        nm = '%s, tone %s' % (name, d['tones'][i]['name'])
        if board.fake:
            fl, pl, first = emulate(board, st, i, tbs[i], cycles / shots + 40 if not short else 12000)
            snap = dict(late=fl.late, stale=fl.stale, underrun=fl.underrun, cmd_lost=False, pulses=len(pl) * shots,
                        stream=dict(late=fl.underrun, bad_header=False, t=first.t if first else None, record=0))
            if args.dry_fault == 'noflag' and short:
                snap['underrun'] = snap['stream']['late'] = False
        else:
            snap = q2.player(i).snapshot()
        y = snap['stream']
        if short:
            res.check('%s: underrun flagged when the data cannot be there' % nm, snap['underrun'] and y['late'],
                      dict(underrun=snap['underrun'], t=y['t'], record=y['record']), 'underrun, with time and record')
            continue
        res.check('%s: every pulse counted' % nm, snap['pulses'] == shots * (args.gates + 1), snap['pulses'], shots * (args.gates + 1))
        bad = [k for k in ('late', 'stale', 'underrun', 'cmd_lost') if snap[k]] + [k for k in ('late', 'bad_header') if y[k]]
        res.check('%s: no late, stale, underrun or lost-command flag, no late record or header' % nm, not bad,
                  dict(flags=bad, first=snap.get('first'), stream=y) if bad else 'none', 'none')
    if short:
        for i in tones:                               # leave no player behind that waits for data
            q2.player(i).hold(True)
        return
    if not board.fake:
        res.check('play: the reader read exactly the streams', (s['bursts'] - b0) % (1 << 32) == nb, (s['bursts'] - b0) % (1 << 32), nb)
        res.check('play: no read error', not s['read_error'], s, 'none')


def rate(board, args, res, st):
    if board.fake:
        res.note('rate: measured on a board only')
        return
    from qick.qick2 import stream as S
    from qick.qick2.player_emu import Fixed, Tables
    q2, d = board.q2, board.desc
    n, per = args.rate_records, 8000
    segs = [min(per, n - k) for k in range(0, n, per)]
    data = b''.join(S.segment(S.FULL64, 2 * m + 8, [(1, 2 * k, 0, 1, 0) for k in range(m)]) for m in segs)
    tones = [t['index'] for t in d['tones']]
    for i in tones:
        setup_env(board, i)
        tb = Tables(q2.player_cfg(i))
        fw = Q.pulse_freq_word(board, i, args.freq)
        tb.pulse(gain=0, dur=0, load=True)
        tb.pulse(freq=fw, phase=0, gain=play_gain(board, i), env=0, dur=32)
        tb.block([], length=2000, next=Fixed(1))
        tb.block([], length=8, reps=len(segs), next=Fixed(2))
        tb.block([], length=16)
        st.put(i, 0, data)
        q2.load_tables(i, tb, stream=[1], opens={0: 0})
    total = len(tones) * -(-len(data) // 1024)
    b0 = st.status()['bursts']
    t = board.ahead(12 * len(tones), 'rate start')
    for i in tones:
        q2.start_at(i, 0, t)
    board.check_ahead(t, 'the rate start')
    while q2.time() < t:
        pass
    pts, end = [], t + int(0.5 * d['clocks']['G_MHz'] * 1e6)
    while q2.time() < end:
        a = q2.time()
        b = (st.r.read(stream_reg('BURSTS')) - b0) % (1 << 32)
        pts.append(((a + q2.time()) / 2 - t, b))
        if b >= total:
            break
    for i in tones:
        q2.player(i).hold(True)
    s = st.status()
    x = np.array([p for p in pts if 0.1 * total < p[1] < 0.9 * total], float).reshape(-1, 2)
    res.check('rate: every stream was read to its end', pts[-1][1] == total, pts[-1][1], total)
    res.check('rate: no read error', not s['read_error'], s, 'none')
    if len(x) < 5:
        raise Q.Abort('rate: only %d readings while the memory was busy; use more --rate-records' % len(x))
    slope = np.polyfit(x[:, 0], x[:, 1], 1)[0] * 1024 * d['clocks']['G_MHz'] / 1000          # bytes per ns
    res.measure('rate: read from the memory by %d tones together' % len(tones), round(float(slope), 3), 'GB/s')
    if len(tones) >= 4:
        res.check('rate: at least %.1f GB/s' % args.min_rate, slope >= args.min_rate, round(float(slope), 3), args.min_rate)


def stream_reg(name):
    from qick.qick2 import stream_drv
    return stream_drv.REGS[name]


def pattern_score(z, seq):
    """Coherent sum of the gates' amplitudes z[delay, gate], each turned back by its programmed phase, at
    the best delay and for the better sense of rotation (a mixer in front of the ADC can invert it); the
    same for CTL shuffles of the sequence. Returns (score, shuffled maxima, delay index, sense)."""
    rng = np.random.default_rng(1)
    turn = np.exp(-0.5j * np.pi * seq)

    def both(w):
        return np.abs(np.stack([z @ w, z @ w.conj()]))
    s = both(turn)
    ctl = np.array([both(rng.permutation(turn)).max() for _ in range(CTL)])
    k, i = np.unravel_index(int(s.argmax()), s.shape)
    return float(s.max()), ctl, int(i), 1 if k == 0 else -1


def tone_cycles(word, n, spg):
    """Phase (in turns, 0..1) of a tone with this 32-bit frequency word at absolute ADC samples n, spg to the
    G cycle. Exact integers: the word advances by word * 16 / spg per ADC sample, and an image in another DAC
    or ADC zone differs by whole turns or by its sign, which pattern_score() tries."""
    step = np.uint64(word * 16 // spg % 2**32)
    return ((np.asarray(n, np.uint64) * step) & np.uint64(0xFFFFFFFF)).astype(float) / 2.0**32


def pattern(board, args, res, st):
    q2, d = board.q2, board.desc
    ch, tone = Q.pick_channel(d, args.channel, args.tone, default=len(d['channels']) - 1)
    ci, tone = ch['index'], tone['index']
    board.will_drive([d['tones'][tone]])
    cap = d['captures'][args.capture]
    fs, g = d['clocks']['adc_fs_MSps'], d['clocks']['G_MHz']
    spg = int(round(fs / g))                          # ADC samples per G cycle
    st_, N = args.pattern_step, args.pattern_gates
    if st_ * 16 > 1024 * 4:
        raise Q.Abort('--pattern-step: at most 256')
    board.set_dac_card(ci, args.dac_att[0], args.dac_att[1], T1.filt(args.dac_filter))
    board.set_adc_card(args.capture, args.adc_att, T1.filt(args.adc_filter))
    board.dac_zone(ci, [args.freq], args.zone)
    seq = np.random.default_rng(args.seed + 1).integers(0, 4, N)
    data, nseg = grid_stream(seq, st_)
    if args.dry_fault == 'order' and board.fake:
        data, _ = grid_stream(seq.reshape(-1, 2)[:, ::-1].ravel(), st_)
    nenv = min(d['tones'][tone]['generator']['env_words'], st_)
    setup_env(board, tone, 16 * nenv)
    tb = tables(board, tone, Q.pulse_freq_word(board, tone, args.freq), board.gain_word(args.amp), 16 * nenv, nseg, args.wait, 1, recovery=False)
    st.put(tone, 1, data)
    q2.load_tables(tone, tb, stream=[1], opens={0: 1})
    nw = min(cap['words'], Q.SAFE['max_cap_words'])
    span = nw * cap['samples_per_word'] // spg        # G cycles captured
    dly = int(round(2.0 * g))                         # delays searched: 0 .. 2 us
    ng = (span - dly) // st_ - 1                      # gates analysed
    k0 = N - ng - 2                                   # the first of them: near the end of the stream
    if k0 < 0 or ng < 16:
        raise Q.Abort('the capture holds %d gates of %d G; use more --pattern-gates or a shorter --pattern-step' % (ng, st_))
    word = int(Q.pulse_freq_word(board, tone, args.freq))
    off = np.arange(0, dly * spg, 4 * spg)
    e = off[:, None] + np.arange(ng) * st_ * spg
    z, reps = 0, max(1, args.pattern_reps)
    for rep in range(reps):
        t = board.ahead(24, 'pattern start')
        t0_gate = t + args.wait + k0 * st_
        q2.start_at(tone, 0, t)
        q2.capture_arm(cap['index'], t0_gate - 8, nw)   # it may begin a cycle late
        board.check_ahead(t, 'the pattern start')
        if board.fake:
            from qick.qick2 import stream as S
            base, n = st.table[(tone, 1)]
            pl = [x[2] for x in S.decode(st.mem.read(base * 1024, n + -n % 64)[:n]) if x[1] == 'R']
            x = np.random.default_rng(5 + rep).normal(0, 40.0, nw * cap['samples_per_word'])
            m = np.arange(len(x))
            gk = np.minimum(k0 + np.maximum(m - 8 * spg - 700 * spg // 2, 0) // (st_ * spg), N - 1)
            x += 6.0 * np.cos(2 * np.pi * tone_cycles(word, (t0_gate - 8) * spg + m, spg) + 0.3 + np.pi / 2 * np.asarray(pl)[gk])
            board.window.mem[('cap', cap['index'])] = np.round(x).astype(np.int16)
        x, tc = q2.capture_read(cap['index'], nw)
        if rep == 0:
            res.store('pattern', x)
        if int(t0_gate) < int(tc):
            raise Q.Abort('the capture began after the first gate')
        x = np.asarray(x, float)
        first = int(t0_gate - tc) * spg               # sample of the first gate at zero delay
        n = int(tc) * spg + np.arange(len(x))         # absolute sample numbers
        y = np.concatenate([[0], np.cumsum((x - x.mean()) * np.exp(-2j * np.pi * tone_cycles(word, n, spg)))])
        if first + e.max() + st_ * spg > len(x):
            raise Q.Abort('the capture is too short for the gates analysed')
        z = z + (y[first + e + st_ * spg] - y[first + e]) / reps
    res.store('pattern_mean', z)
    res.measure('pattern: captures averaged', reps)
    score, ctl, i, sense = pattern_score(z, seq[k0:k0 + ng])
    lim = float(ctl.mean() + Q.DETECT_SIGMA * ctl.std())
    res.measure('pattern: gates %d .. %d of %d, %.1f ns each' % (k0, k0 + ng - 1, N, st_ * 1000 / g), ng)
    res.measure('pattern: coherent sum / best of shuffled sequences', round(score / float(ctl.max()), 2))
    res.measure('pattern: sense of rotation (-1: a mixer inverts the spectrum)', sense)
    res.measure('pattern: delay from the gate time to the capture', round(off[i] / fs * 1000, 1), 'ns')
    ph = np.angle(z[i] * np.exp(-0.5j * sense * np.pi * seq[k0:k0 + ng]))
    ph = np.angle(np.exp(1j * (ph - np.angle(np.exp(1j * ph).mean()))))
    res.measure('pattern: phase scatter per gate', round(float(np.degrees(ph.std())), 1), 'deg')
    res.check('pattern: the captured phases follow the streamed sequence near its end', score >= lim, round(score, 1),
              '>= %.1f (shuffled %.1f + %g x %.1f)' % (lim, ctl.mean(), Q.DETECT_SIGMA, ctl.std()))
    wrong = int((np.abs(ph) > np.pi / 4).sum())
    res.check('pattern: gates in the wrong quadrant (a shift of the whole sequence reads as delay)', wrong <= 0.05 * ng, wrong,
              '<= %d of %d' % (0.05 * ng, ng))
    if not board.fake:
        s = q2.player(tone).snapshot()
        res.check('pattern: no late, stale or underrun flag', not (s['late'] or s['stale'] or s['underrun']), s['first'], 'none')


def without_capture(board, parts, part):
    """The parts this image can run: ``part`` needs a raw capture. Skip if it was the only one."""
    if part not in parts or board.desc.get('captures'):
        return parts
    if list(parts) == [part]:
        board.need_capture('part %s' % part)
    board.res.note('this image has no raw ADC capture: part %s left out' % part)
    print('  part %s left out: this image has no raw ADC capture' % part)
    return [x for x in parts if x != part]


def body(board, args, res):
    from qick.qick2 import stream_drv
    if not board.desc.get('stream'):
        raise Q.Skip('this image has no sequence streaming ([player] stream)')
    args.parts = without_capture(board, args.parts, 'pattern')
    if set(args.parts) - {'pattern'}:                                     # every player runs; only the named ones have an amplitude
        args.on, silent = Q.pick_many(board.desc, args.tones)
        board.will_drive(args.on, silent)
    if args.freq is None:
        if not board.fake:
            raise Q.Abort('--freq is required on a board (the tone frequency in MHz)')
        args.freq = 1000.0
    st = stream_drv.Streams(board.q2, mem=stream_drv.FakeMem() if board.fake else None)
    st.wait_memory()
    for part in args.parts:
        st.next = 0
        if part == 'pattern':
            pattern(board, args, res, st)
        elif part == 'rate':
            rate(board, args, res, st)
        else:
            play(board, args, res, st, short=part == 'underrun')


if __name__ == '__main__':
    sys.exit(Q.main('q2t17_stream', __doc__, add_args, body))
