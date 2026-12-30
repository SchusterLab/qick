#!/usr/bin/env python3
"""Q2T18 streams chosen by the conductor: every shot plays another sequence from the PL DDR4 on every tone.

For images with [conductor] stream = true (g1-bfg1-branch; slab/notes/qick2-stream-rtl.md). The memory holds 8
random sequences of different lengths (GRID8, one gate every --step G cycles) and a directory of them. The
conductor (s3_stream.hex) reads the directory through its own stream, and for every shot and tone draws a
sequence (xorshift32), writes its address into the stream table and starts the tone's block that opens it, while
the shot before still plays.
Pass: the conductor made exactly the expected starts and ended with its end mark; every player counted exactly
the gates of the sequences the host's own copy of the draws gives (every sequence has its own number of gates); no late,
stale, underrun or lost-command flag, no late record or header. Repeated with --runs seeds.

Amplitude --play-amp (default 0.001: only counts and flags matter). Limits as q2t01. Dry run: the program runs
on the image's emulator with the tables, streams and table entries this test wrote; --dry-fault shows that the
checks catch a conductor whose table writes do nothing (stuck) and a sequence with a missing gate (drop).
"""
import sys
import time

import numpy as np

import q2_harness as Q
from q2t17_stream import setup_env

M = 8


def add_args(p):
    p.add_argument('--tones', nargs='+', default=None, metavar='NAME', help=Q.TONES_HELP)
    p.add_argument('--shots', type=int, default=20000)
    p.add_argument('--runs', type=int, default=3)
    p.add_argument('--step', type=int, default=2)
    p.add_argument('--gates', type=int, default=1500, help='gates of the longest sequence')
    p.add_argument('--head', type=int, default=3000, help='G cycles between opening a stream and playing it')
    p.add_argument('--lead', type=int, default=2500)
    p.add_argument('--play-amp', type=float, default=0.001)
    p.add_argument('--freq', type=float, default=1000.0, help='MHz (only counts matter)')
    p.add_argument('--seed', type=int, default=18)
    p.add_argument('--dry-shots', type=int, default=12)
    p.add_argument('--dry-fault', default=None, choices=['stuck', 'drop'])


def xorshift(x):
    x = (x ^ x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    return (x ^ x << 5) & 0xFFFFFFFF


def need(board, what, program, option='sequence streaming'):
    """The conductor program's words; Skip if the image lacks the option or the program."""
    import os
    from qick.qick2 import top
    f = os.path.join(board.args.image_dir, program)
    if not what:
        raise Q.Skip('this image has no %s, and this test needs it' % option)
    if not os.path.exists(f):
        raise Q.Skip('the program %s is not in the image directory' % program)
    return top.read_hex(f)


def run_program(board, words, params, seconds):
    """Load and run a conductor program; its final status. (Board only.)"""
    q2 = board.q2
    q2.cond_load(words)
    q2.cond_params(params)
    q2.cond_run()
    t1 = time.time()
    while not q2.cond_status()['done']:
        if time.time() - t1 > seconds + 2:
            q2.cond_stop()
            raise Q.Abort('the conductor program did not end in %.1f s' % (seconds + 2))
        time.sleep(0.002)
    time.sleep(0.002)
    return q2.cond_status()


def body(board, args, res):
    from qick.qick2 import stream as S, stream_drv, top_emu
    from qick.qick2.player_emu import Fixed, Tables
    q2, d = board.q2, board.desc
    words = need(board, d.get('stream') and (d['conductor'] or {}).get('stream'), 's3_stream.hex')
    on, silent = Q.pick_many(d, args.tones)
    board.will_drive(on, silent)
    on = {t['index'] for t in on}
    st = stream_drv.Streams(q2, mem=stream_drv.FakeMem() if board.fake else None)
    st.wait_memory()
    rng = np.random.default_rng(args.seed)
    nt = len(d['tones'])
    ng = [args.gates - 37 * k - (k * k) % 11 for k in range(M)]              # all different
    if min(ng) < 1 or len(set(ng)) < M:
        raise Q.Abort('--gates %d is too small for %d different lengths' % (args.gates, M))
    kb, directory = 4, b''
    for k in range(M):
        gates = rng.integers(0, 4, ng[k])
        data = S.segment(S.GRID8, args.step * ng[k], gates, args.step)
        if args.dry_fault == 'drop' and board.fake and k == 3:
            gates[20] = S.REST
        st.mem.write(kb * 1024, (lambda b: b + bytes(-len(b) % 64))(S.segment(S.GRID8, args.step * ng[k], gates, args.step)))
        directory += int(kb | len(data) // 8 << 32).to_bytes(8, 'little')
        kb += -(-len(data) // 1024)
    st.mem.write(0, directory + bytes(-len(directory) % 64))
    if st.mem.read(0, 64) != directory:
        raise Q.Abort('the directory reads back differently')
    period = args.head + args.step * max(ng) + 400
    if not 0 < args.lead < period:
        raise Q.Abort('--lead must be shorter than a shot (%d G)' % period)
    shots = args.dry_shots if board.fake else args.shots
    tbs = []
    for t in d['tones']:
        setup_env(board, t['index'])
        tb = Tables(q2.player_cfg(t['index']))
        fw = Q.pulse_freq_word(board, t['index'], args.freq)
        for k in range(4):
            tb.pulse(freq=fw, phase=k << 30, gain=board.gain_word(args.play_amp) if t['index'] in on else 0, env=0, dur=16 * args.step)
        for s in (0, 1):
            tb.block([], length=args.head, next=Fixed(2 * s + 1))
            tb.block([], length=8, reps=1)
        tbs.append(tb)
    g = d['clocks']['G_MHz'] * 1e6
    res.measure('shots per run', '%d of %.1f us, %d tones, gates %d .. %d' % (shots, period / g * 1e6, nt, min(ng), max(ng)))
    for run in range(args.runs if not board.fake else 1):
        seed = int(np.random.default_rng(args.seed + 100 + run).integers(1, 1 << 31))
        x, draws = seed, []
        for _ in range(shots * nt):
            x = xorshift(x)
            draws.append(x & (M - 1))
        for i, tb in enumerate(tbs):
            q2.load_tables(i, tb, stream=[1, 3], opens={0: 0, 2: 1})        # also clears flags and counts
        par = [shots, period, args.lead, 0, 3, seed, nt, 5]
        if board.fake:
            em = top_emu.Q2Emu(d)
            em.stream_memory(st.mem.read)
            for i, tb in enumerate(tbs):
                em.tables(i, (tb.cfg, tb), stream=[1, 3], opens={0: 0, 2: 1})
            if args.dry_fault == 'stuck':                 # every table entry leads to sequence 0
                em.stream_memory(lambda off, n: st.mem.read(off, n) if off else directory[:8] * M)
            r = em.run_conductor(words, params=par, until=(shots + 2) * period + 9000)
            c = dict(done=True, mark=r.marks[-1], npush=len(r.pushes))
            snaps = [dict(r.flags[t['name']], cmd_lost=False, pulses=len(r.tones[t['name']].pulses), first=None,
                          stream=dict(late=False, bad_header=False)) for t in d['tones']]
        else:
            c = run_program(board, words, par, shots * period / g)
            snaps = [q2.player(i).snapshot() for i in range(nt)]
        nm = 'run %d' % (run + 1)
        res.check('%s: the conductor started every shot on every tone' % nm, c['mark'] == 0x80000000 | shots and c['npush'] == shots * nt,
                  dict(mark='0x%08X' % c['mark'], npush=c['npush']), dict(mark='0x%08X' % (0x80000000 | shots), npush=shots * nt))
        for i, t in enumerate(d['tones']):
            want = sum(ng[k] for k in draws[i::nt])
            s = snaps[i]
            res.check('%s, tone %s: exactly the gates of the drawn sequences' % (nm, t['name']), s['pulses'] == want, s['pulses'], want)
            bad = [k for k in ('late', 'stale', 'underrun', 'cmd_lost') if s[k]] + [k for k in ('late', 'bad_header') if s['stream'][k]]
            res.check('%s, tone %s: no late, stale, underrun or lost-command flag' % (nm, t['name']), not bad,
                      dict(flags=bad, first=s['first'], stream=s['stream']) if bad else 'none', 'none')
    if not board.fake:
        s = st.status()
        res.check('no read error', not s['read_error'], s, 'none')


if __name__ == '__main__':
    sys.exit(Q.main('q2t18_condstream', __doc__, add_args, body))
