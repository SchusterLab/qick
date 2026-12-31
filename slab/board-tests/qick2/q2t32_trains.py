#!/usr/bin/env python3
"""Q2T32 long sideband trains over many storage modes on one line, with a phase ledger in hardware: how short can a slot get?

A Trotter train plays one short pulse per mode and cycle, all on one DAC, and every pulse shifts the phase of every other mode. Here a pulse adds its
row of an M x M matrix (made up; --seed) to the M phase frames of its tone: its own frame with the pulse, the others as entries of duration 0, one per
G cycle after it. No program is recompiled and no phase is written by software.

  loop        the modes in a fixed order, --cycles times: one block, repeated.
  palindrome  forward, then backward (--cycles / 2 times): symmetric, so its Trotter error is smaller.
  random      as many pulses as `loop` in a random order: a stream from the board's memory. (--shots plays of one order.)

Each is played at every --slots length (G cycles, 1.81 ns at N = 36; the pulse fills its slot but for --gap), on all --tones at once, every tone with an
order and matrix of its own. Amplitude 0 unless --play-amp: then nothing reaches the device, and the check is digital.

Pass: every pulse counted; the M frames read back equal the sum of all rows, bit for bit; no late, stale, underrun or lost-command flag. The sum does not
depend on the order of the pulses: the order is checked on the emulator, and on a board by a cable (q2t17 pattern, q2t19 phase). A slot of --expect-from
cycles or more must pass; shorter ones are measured: the shortest without a fault is the result.
"""
import sys
import time

import numpy as np

import q2_harness as Q
from q2t17_stream import setup_env

PARTS = ('loop', 'palindrome', 'random')
STORAGE_MHZ = [342.0, 513.0, 689.0, 868.0, 1044.0, 1236.0, 1414.0, 1500.0]


def add_args(p):
    p.add_argument('--parts', nargs='+', default=list(PARTS), choices=PARTS)
    p.add_argument('--tones', nargs='+', default=None, metavar='NAME', help='the tones that play, all at the same time (required with several drive channels)')
    p.add_argument('--modes', type=int, default=7, help='modes, one phase frame each (default %(default)s)')
    p.add_argument('--freqs', type=float, nargs='+', default=STORAGE_MHZ, help='their frequencies, MHz')
    p.add_argument('--cycles', type=int, default=400)
    p.add_argument('--slots', type=int, nargs='+', default=[44, 24, 16, 12, 10, 8], help='G cycles per pulse')
    p.add_argument('--gap', type=int, default=1, help='G cycles between pulses')
    p.add_argument('--expect-from', type=int, default=24, help='slots from here up must pass (default %(default)s)')
    p.add_argument('--shots', type=int, default=500)
    p.add_argument('--wait', type=int, default=8000, help='G cycles before each train')
    p.add_argument('--play-amp', type=float, default=0.0)
    p.add_argument('--seed', type=int, default=32)
    p.add_argument('--dry-fault', default=None, choices=['drop', 'row'])


def order(part, m, cycles, rng):
    """The pulses of one block and its repeats."""
    if part == 'random':
        return rng.integers(0, m, m * cycles).tolist(), 1
    ring = list(range(m))
    return (ring, cycles) if part == 'loop' else (ring + ring[::-1], cycles // 2)


def build(board, i, part, slot, args, rng, gain):
    """(tables, stream or None, sums per frame and shot, played entries per shot with a duration)."""
    from qick.qick2 import stream as S
    from qick.qick2.player_emu import Fixed, Loop, Tables
    m = args.modes
    c = (10 ** rng.uniform(-2, 0.78, (m, m)) * rng.choice([-1, 1], (m, m)) / 360 * 2 ** 32).round().astype(np.int64)      # 0.01 to 6 degrees
    seq, reps = order(part, m, args.cycles, rng)
    tb = Tables(board.q2.player_cfg(i))
    dur = 16 * max(1, min(slot - args.gap, 64))
    own = [tb.pulse(freq=Q.pulse_freq_word(board, i, args.freqs[k]), gain=gain, env=0, dur=dur, frame=k, inc=int(c[k, k]) % 2 ** 32, when='after') for k in range(m)]
    upd = [[tb.pulse(gain=0, dur=0, frame=j, inc=int(c[k, j]) % 2 ** 32, when='after') for j in range(m) if j != k] for k in range(m)]
    want = np.bincount(seq, minlength=m) * reps @ c
    if args.dry_fault == 'row' and board.fake:
        tb.pulses[upd[0][0]].inc = 0

    def entries(part_seq):
        return [(p, n * slot + a) for n, k in enumerate(part_seq) for a, p in enumerate([own[k]] + upd[k])]
    tb.block([], length=args.wait, next=Fixed(1))
    data = None
    if part == 'random':
        per = 60000 // slot
        cut = [seq[a:a + per] for a in range(0, len(seq), per)]
        ent = [entries(s) for s in cut]
        if args.dry_fault == 'drop' and board.fake:
            del ent[0][8 * m]
        data = b''.join(S.segment(S.FULL64, len(s) * slot, [(p, t, 0, 0, 0) for p, t in e]) for s, e in zip(cut, ent))
        tb.block([], length=8, reps=len(cut), next=Fixed(2))
    else:
        tb.block(entries(seq), length=len(seq) * slot, reps=reps, next=Fixed(2))
    tb.block([], length=64, next=Loop(0, args.shots, 0, None))
    return tb, data, [int(x) for x in want], len(seq) * reps


def emulate(board, st, i, tb, cycles):
    from qick.qick2 import stream as S
    from qick.qick2.player_emu import Cmd, Inp
    data, kw = b'', {}
    if (i, 0) in st.table and st.used:
        base, n = st.table[(i, 0)]
        data, kw = st.mem.read(base * 1024, n + -n % 64)[:n], dict(stream=[1], opens={0: 0})
    shots = board.args.shots
    p = S.StreamPlayer(tb, [data] * shots, **kw)
    S.lockstep([p], S.Mem(seed=3), cycles, inputs={0: {0: Inp([Cmd.start(0)])}})
    f = p.flags
    return dict(late=f.late, stale=f.stale, underrun=f.underrun, overlap=False, cmd_lost=False, first=p.first, running=False,
                pulses=sum(r[0] == 'pulse' and r[1].dur > 0 for r in p.log), stream=dict(late=f.underrun, bad_header=False),
                frames=[p.frames.get(k, 0) for k in range(p.cfg.nFrames)])


def one(board, args, res, st, part, slot, tones, silent):
    """Play one train on all tones; {tone: [faults]}."""
    q2, d = board.q2, board.desc
    st.next, st.used = 0, part == 'random'
    todo, train = {}, args.modes * args.cycles * slot
    for i in tones:
        setup_env(board, i)
        tb, data, want, n = build(board, i, part, slot, args, np.random.default_rng([args.seed, i, PARTS.index(part)]), board.gain_word(args.play_amp))
        if data:
            st.put(i, 0, data)
            q2.load_tables(i, tb, stream=[1], opens={0: 0})
        else:
            q2.load_tables(i, tb)
        todo[i] = tb, want, n
    cycles = args.shots * (args.wait + train + 64)
    q2.clear_flags()
    before = {i: [0] * 8 if board.fake else q2.player(i).snapshot()['frames'] for i in tones}
    t = board.ahead(12 * len(tones), 'the start')
    for i in tones:
        q2.start_at(i, 0, t)
    board.check_ahead(t, 'the start')
    if not board.fake:
        time.sleep(cycles / (d['clocks']['G_MHz'] * 1e6) + 0.01)
    out = {}
    for i in tones:
        tb, want, n = todo[i]
        s = emulate(board, st, i, tb, cycles + 100) if board.fake else q2.player(i).snapshot()
        bad = [k for k in ('late', 'stale', 'underrun', 'cmd_lost') if s[k]] + ['stream ' + k for k in ('late', 'bad_header') if s['stream'][k]]
        if s['running']:
            bad.append('still running')
            q2.player(i).hold(True)
        if s['pulses'] != n * args.shots:
            bad.append('%d of %d pulses' % (s['pulses'], n * args.shots))
        off = [(a - b - w * args.shots) % 2 ** 32 for a, b, w in zip(s['frames'], before[i], want)]
        if any(off):
            bad.append('frames off by %s deg' % [round(((x + 2 ** 31) % 2 ** 32 - 2 ** 31) * 360 / 2 ** 32, 3) for x in off])
        out[d['tones'][i]['name']] = bad
    return out


def body(board, args, res):
    from qick.qick2 import stream_drv
    d = board.desc
    on, _ = Q.pick_many(d, args.tones)
    on = [t for t in on if board.q2.has_frames(t) and board.q2.frame_count(t['index']) >= args.modes]
    if not on:
        raise Q.Skip('none of the tones has %d phase frames' % args.modes)
    if len(args.freqs) < args.modes:
        raise Q.Abort('--freqs: %d modes need as many frequencies' % args.modes)
    if min(args.slots) < args.modes + 1:
        raise Q.Abort('--slots: a pulse with %d frames to update needs %d cycles or more' % (args.modes, args.modes + 1))
    if args.play_amp:
        board.will_drive(on)
        for ch in sorted({t['channel'] for t in on}):
            board.set_nyquist(ch, 2 if max(args.freqs[:args.modes]) > d['clocks']['dac_fs_MSps'] / 2 else 1)
    else:
        board.will_drive([], on)
    if board.fake:
        args.shots, args.cycles = min(args.shots, 2), min(args.cycles, 60)
    parts, st = list(args.parts), None
    if 'random' in parts and not d.get('stream'):
        parts.remove('random')
        res.note('this image has no streams: part random left out')
    if d.get('stream'):
        st = stream_drv.Streams(board.q2, mem=stream_drv.FakeMem() if board.fake else None)
        st.wait_memory()
    else:
        st = type('NoStream', (), dict(table={}))()
    ns = 1000 / d['clocks']['G_MHz']
    res.measure('train', '%d modes x %d cycles = %d pulses a shot, %d shots, on %s at once' % (
        args.modes, args.cycles, args.modes * args.cycles, args.shots, ', '.join(t['name'] for t in on)))
    for part in parts:
        good = []
        for slot in sorted(args.slots, reverse=True):
            r = one(board, args, res, st, part, slot, [t['index'] for t in on], None)
            bad = {k: v for k, v in r.items() if v}
            if not bad:
                good.append(slot)
            what = '%s, slot %.1f ns (%d G)' % (part, slot * ns, slot)
            if slot >= args.expect_from:
                res.check('%s: all pulses, phases exact, no flag' % what, not bad, bad or 'ok', 'ok')
            else:
                res.measure(what, bad or 'ok')
                print('  %-5s %s%s' % ('ok' if not bad else 'fault', what, '' if not bad else ': %s' % bad), flush=True)
        res.measure('%s: shortest slot without a fault' % part, round(min(good) * ns, 1) if good else None, 'ns')


if __name__ == '__main__':
    sys.exit(Q.main('q2t32_trains', __doc__, add_args, body))
