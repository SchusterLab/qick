#!/usr/bin/env python3
"""Q2T16 sequencer and queue stress: find each queue's edge on the board, show the flags trip past
it, and run at a high rate for a minute with no flag.

reads  short repeated readouts (s3_shots.hex, host side qick.qick2.rows.Shots): every shot has
       --rounds readout rounds (a short readout pulse --s-read-ns, a window --s-window-ns at
       --s-woff-ns), RSPACE apart; the conductor pushes round j + 1 only after round j's result came
       back. RSPACE goes from --rspace-start-ns down by --rspace-factor to below the readout pulse.
       Per spacing: a result per round, results in order, the readout's late / overlap / dropped /
       lost flags, the readout player's flags; the emulator's prediction (late or overlapping
       window, readout player flags) for the same spacing. Reported: the smallest spacing with no
       flag on the board and in the emulator, and that the flags do trip below it (board).
cmdq   the command queues, at their depths from the description (top.queue_limits: the drive
       player's start_queue, the readout's window_queue):
         PS bursts of k start commands (k = depth - 1, depth, depth + 1, 2 depth) for times after
         the last push: lost (player cmd_lost) exactly when k > depth, and the pulses played =
         min(k, depth);
         PS bursts of k windows (same k for the window queue): dropped exactly when k > depth, and
         results = min(k, depth);
         the conductor streaming Clifford starts (s3_rbseq.hex, q2t15's ClifSweep, gain 0) with a
         wide gap so that it runs ahead: with its pace at the player's depth no lost command, with
         twice the depth a lost one (the pace rule is what keeps the queue from overflowing).
       The emulator does not model these queues' overflow: the prediction is the description's depth.
fifo   the readout's result FIFO (description readouts[].results): N single-shot windows that nobody
       drains, N = results - 8, results, results + 1, results + 64: 'full' when N >= results, 'lost'
       (and the system's readout flag) when N > results, and exactly min(N, results) results to read.
long   about --long-s seconds at a high rate: half of it repeated readouts at 1.25 x the smallest
       clean spacing of 'reads' (or the emulator's in a dry run), every run's results drained and
       counted; half the conductor streaming Clifford starts (gain 0) back to back at the smallest
       gap without a late start (q2t15's pace scan): no flag at any point.

A table at the end lists each limit measured against the description and the emulator. The drive
plays nothing (gain 0 unless --s-drive-amp); the readout plays --amp-r. Limits and cards as q2t01.
The fake window has no queues and no flags: in a dry run the board-only checks are skipped and
said so; the emulator's predictions still run.
"""
import sys
import time

import numpy as np

import q2_harness as Q
import q2_qubit as QQ

PARTS = ('reads', 'cmdq', 'fifo', 'long')
PLAYER_BAD = ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late', 'wave_lost')


def add_args(p):
    QQ.add_common(p, reps=1)
    p.add_argument('--parts', nargs='+', default=list(PARTS), choices=list(PARTS))
    p.add_argument('--s-read-ns', type=float, default=400.0, help='stress readout pulse')
    p.add_argument('--s-window-ns', type=float, default=100.0, help='stress readout window')
    p.add_argument('--s-woff-ns', type=float, default=None,
                   help='window start after the readout start (default: the DAC to ADC latency, as RowSweep)')
    p.add_argument('--rounds', type=int, default=15, help='readout rounds per shot (1..15)')
    p.add_argument('--rspace-start-ns', type=float, default=4000.0)
    p.add_argument('--rspace-factor', type=float, default=0.85)
    p.add_argument('--s-drive-amp', type=float, default=0.0, help='drive amplitude of the stress pulses')
    p.add_argument('--long-s', type=float, default=60.0, help='the long run, seconds')
    p.add_argument('--stream-cliffords', type=int, default=20000, help='long / cmdq: Cliffords per streamed sequence')
    # q2t15's options its helpers read
    p.add_argument('--half-amp', type=float, default=None)
    p.add_argument('--pulse-gap-ns', type=float, default=0.0)
    p.add_argument('--seed', type=int, default=2026)
    p.add_argument('--pace-cliffords', type=int, default=3000)
    p.add_argument('--pace-reps', type=int, default=5)
    p.add_argument('--pace-step-g', type=int, default=2)
    p.add_argument('--recovery', default='clifford', choices=['rotation', 'clifford'])
    p.add_argument('--drive-tones', default=None,
                   help='long / cmdq: comma-separated drive tones streamed at once (default the drive tone)')
    p.add_argument('--freq-qs', type=float, nargs='+', default=None)
    p.add_argument('--one-readout', action='store_true')
    p.add_argument('--board-emulate-starts', type=int, default=100)
    p.add_argument('--emulate-starts', type=int, default=2500)


def even(x):
    return int(x) + (int(x) & 1)


class Ctx:
    pass


def setup(board, args, res):
    from qick.qick2 import top
    from qick.qick2.rows import Shots, len_g
    args.read_us = args.s_read_ns / 1000.0
    args.window_ns = args.s_window_ns
    if args.s_woff_ns is None:
        g = board.desc['clocks']['G_MHz'] / 1000.0
        args.s_woff_ns = 2 * ((board.desc['timing']['dac_latency'] + 17) // 2) / g
    args.woff_ns = args.s_woff_ns
    st = QQ.Setup(board, args, res, need_avg=False)
    c = Ctx()
    c.st, c.q2, c.g = st, board.q2, st.g
    c.words = QQ.program(board, args, res, 's3_shots')
    sh = Shots(board.q2, st.t_drv['index'], st.t_read['index'], st.ro['index'])
    a = sh.envelope('flat', QQ.flat_env(16))
    c.b_short = sh.block('short', [dict(t=0, freq=st.fw_q, gain=board.gain_word(args.s_drive_amp), env=a, dur=16)])
    sh.load(st.f_r_gen, st.nr)
    nsamp = int(round(args.window_ns * st.fs_adc / 1000.0))
    nsamp -= nsamp % 8
    sh.template(st.pinc, nsamp)
    c.sh, c.nsamp = sh, nsamp
    c.read_g = len_g(st.nr)
    c.wend = st.woff + nsamp // 4
    c.limits = top.queue_limits(board.desc)
    c.sq = c.limits['starts'][st.t_drv['index']]
    c.wq = c.limits['windows'][st.ro['index']]
    c.results = sh.results_max
    c.avg = any(a['readout'] == st.ro['index'] for a in board.desc.get('averagers', []))
    if not c.avg and {'cmdq', 'long'} & set(args.parts):
        res.note('this image has no on-chip averager: the conductor gate stream (s3_rbseq) of the parts cmdq and long is left out')
        print('  the conductor gate stream of the parts cmdq and long is left out: this image has no on-chip averager')
    for av in board.desc.get('averagers', []):
        if av['readout'] == st.ro['index']:
            board.q2.avg_enable(av['name'], False)
    board.q2.ro_skip_averaged_results(st.ro['index'], False)
    res.measure('stress readout: pulse (G), window start, end (G after the readout start)', [c.read_g, st.woff, c.wend])
    res.measure('queues from the description: drive start queue, readout window queue, result FIFO',
                [c.sq, c.wq, c.results])
    c.table = []
    return c


def snap_bad(board, tone):
    if board.fake:
        return []
    s = board.q2.player(tone).snapshot()
    return [k for k in PLAYER_BAD if s.get(k)]


def fake_windows(board, c, plan):
    for pl in plan:
        board.q2.ro_window(c.st.ro['index'], 0, 1000, 0, pl['tag'])


# ---------------------------------------------------------------------------------------------- reads
EMU_CAP = 20_000      # emulator instructions per s3_shots check: 10x a fake run's 1997 (printed per spacing);
                      # on a board the emulator runs on the ARM (2M instructions took 29 min)


def shots_run(board, c, rspace, nrounds, nshots, check_emu=True):
    """One s3_shots run: dict ok, bad (board flags), nres, emu (emulator flags list)."""
    from qick.qick2.rows import shots_params
    st, sh, q2 = c.st, c.sh, c.q2
    tpre = 64
    period = even(tpre + nrounds * rspace + 400)
    period = max(period, 2000)
    sh.p = shots_params(nshots, [0], period, st.woff, 20000, sh.tdrv, sh.tro, sh.target, st.rgain, sh.rtb[1], None,
                        0, tpre, rspace, nrounds, 0, 0, 0)
    q2.load_tables(st.t_read['index'], sh.rtb[0])            # clears the readout player's sticky flags
    q2.clear_flags()
    cs = sh.run(c.words)
    if board.fake:
        fake_windows(board, c, sh.plan([0] * (nshots * nrounds)))
    rr = q2.ro_results(st.ro['index'])
    out = dict(rspace=rspace, nres=len(rr), want=nshots * nrounds, done=cs['done'] or board.fake)
    bad = []
    if not board.fake:
        ros = q2.ro_status(st.ro['index'])
        bad = ['ro_' + k for k in ('late', 'overlap', 'dropped', 'lost', 'badcmd') if ros.get(k)]
        bad += ['player_' + k for k in snap_bad(board, st.t_read['index'])]
        bad += [k for k, v in q2.flags().items() if v]
        if len(rr) != nshots * nrounds:
            bad.append('results %d of %d' % (len(rr), nshots * nrounds))
        if not cs['done']:
            bad.append('not DONE')
    out['bad'] = bad
    if check_emu:
        short = max(2000, even(tpre + nrounds * rspace + 800))
        import time as _t
        t0 = _t.time()
        pr = sh.emulate(c.words, 100000, [0] * (2 * nrounds), nshots=2, period=short, max_instr=EMU_CAP)
        out['emu_instr'] = (pr.ninstr, round(_t.time() - t0, 2))
        e = [k for k, v in pr.flags.get(st.t_read['name'], {}).items() if v]
        e += ['window_late' for w in pr.windows if w.late][:1] + ['window_overlap' for w in pr.windows if w.ovl][:1]
        out['emu'] = e
    return out


def reads_part(board, args, res, c):
    G = c.g
    R = max(1, min(15, args.rounds))
    nshots = max(1, (c.results - 8) // R)
    r = even(args.rspace_start_ns * G)
    floor = max(2, even(0.4 * c.read_g))
    rows = []
    board_bad_run = 0
    while r >= floor:
        o = shots_run(board, c, r, R, nshots)
        rows.append(o)
        print('  reads: RSPACE %5d G (%7.1f ns): board %s; emulator %s (%s instructions, %s s)' % (
            r, r / G, 'dry run' if board.fake else (', '.join(o['bad']) or 'clean'), ', '.join(o['emu']) or 'clean',
            *o.get('emu_instr', ('-', '-'))))
        if o['bad'] and not board.fake:
            board_bad_run += 1
        if board_bad_run >= 3 and any(x['emu'] for x in rows):
            break
        r2 = even(r * args.rspace_factor)
        r = r2 if r2 < r else r - 2
    res.measure('reads: per spacing (G): board flags, emulator flags',
                [[o['rspace'], o['bad'], o['emu']] for o in rows])
    emu_ok = [o['rspace'] for o in rows if not o['emu']]
    emu_edge = min(emu_ok) if emu_ok else None
    res.check('reads: emulator: windows clean at the widest spacing', bool(rows) and not rows[0]['emu'],
              rows[0]['emu'] if rows else None, 'clean')
    res.check('reads: emulator: flags trip below the edge (the model sees the limit)', any(o['emu'] for o in rows),
              [o['rspace'] for o in rows if o['emu']][:3], 'some spacing flagged')
    out = dict(emu_edge=emu_edge, edge=None)
    c.table.append(('readout rounds: smallest clean spacing, emulator', emu_edge, 'G',
                    'readout pulse %d G, window end %d G' % (c.read_g, c.wend)))
    if board.fake:
        res.note('reads: the fake window has no flags: board edge not measured in a dry run')
        res.check('reads: a result per round (dry run)', all(o['nres'] == o['want'] for o in rows),
                  [o['nres'] for o in rows][:3], rows[0]['want'] if rows else None)
        out['edge'] = emu_edge
        return out
    ok = [o['rspace'] for o in rows if not o['bad']]
    edge = None
    for o in rows:                                    # the smallest spacing with every wider one clean
        if o['bad']:
            break
        edge = o['rspace']
    out['edge'] = edge
    res.check('reads: board: clean at the widest spacing', bool(rows) and not rows[0]['bad'],
              rows[0]['bad'] if rows else None, 'clean')
    res.check('reads: board: the flags trip below the edge (the flags work)', any(o['bad'] for o in rows),
              [o['rspace'] for o in rows if o['bad']][:3], 'some spacing flagged')
    if edge is not None:
        res.measure('reads: board: smallest clean spacing (G, ns), emulator (G)', [edge, round(edge / G, 1), emu_edge])
        if emu_edge is not None:
            step = max(2, int(edge * (1 / args.rspace_factor - 1)) + 2)
            res.within('reads: board edge against the emulator\'s (one step)', edge, emu_edge, step, 'G',
                       required=False)
    res.measure('reads: clean spacings (G)', ok)
    c.table.append(('readout rounds: smallest clean spacing, board', edge, 'G', ''))
    return out


# ---------------------------------------------------------------------------------------------- cmdq
def ps_burst_starts(board, c, k, spacing):
    from qick.qick2 import player_drv as drv
    st, q2 = c.st, c.q2
    q2.load_tables(st.t_drv['index'], c.sh.dtb)
    s0 = q2.player(st.t_drv['index']).snapshot() if not board.fake else {}
    t0 = board.ahead(12 * k + 8, 'start burst')
    for i in range(k):
        q2.push(st.t_drv['index'], drv.cmd_start_at(c.b_short, t0 + i * spacing + q2.player_offset))
    late = q2.time() > t0 - 64
    wait = (t0 + k * spacing + 2000 - q2.time()) / (board.desc['clocks']['G_MHz'] * 1e6)
    time.sleep(max(0.0, wait) + 0.001)
    if board.fake:
        return dict(k=k, late_push=late)
    s1 = q2.player(st.t_drv['index']).snapshot()
    return dict(k=k, late_push=late, lost=bool(s1.get('cmd_lost')), pulses=s1.get('pulses', 0) - s0.get('pulses', 0),
                bad=[x for x in PLAYER_BAD if s1.get(x)])


def ps_burst_windows(board, c, k, spacing):
    st, q2 = c.st, c.q2
    q2.ro_results(st.ro['index'])
    q2.clear_flags()
    t0 = board.ahead(12 * k + 8, 'window burst')
    for i in range(k):
        q2.ro_window(st.ro['index'], 0, t0 + i * spacing, 0, 0x4000)     # TAG_BIT: to the FIFO, completes no word
    late = q2.time() > t0 - 64
    wait = (t0 + k * spacing + 4000 - q2.time()) / (board.desc['clocks']['G_MHz'] * 1e6)
    time.sleep(max(0.0, wait) + 0.002)
    if board.fake:
        return dict(k=k, late_push=late, nres=len(q2.ro_results(st.ro['index'])))
    ros = q2.ro_status(st.ro['index'])
    rr = q2.ro_results(st.ro['index'])
    return dict(k=k, late_push=late, dropped=bool(ros.get('dropped')), nres=len(rr),
                bad=[x for x in ('late', 'overlap', 'dropped', 'lost') if ros.get(x)])


def stream_sweep(board, args, c, gap, m, reps, sq=None):
    """q2t15's ClifSweep with gain-0 Clifford blocks at gate gap `gap` (G): (rs, rows, words) configured."""
    import q2t15_rb as RB
    from qick.qick2.rows import Row
    st = c.st
    saved = (st.pi_amp, args.half_amp)
    st.pi_amp, args.half_amp = args.s_drive_amp, args.s_drive_amp / 2
    try:
        table, index = RB.clifford_table()
        rs, pi_b, _, Lg = RB.seq_sweep(board, args, st, table, index, 'stream', gap)
    finally:
        st.pi_amp, args.half_amp = saved
    rows = RB.seq_rows(rs, st, pi_b, [m], 1, np.random.default_rng(args.seed + 7), Row)
    rs.load(st.f_r_gen, st.nr)
    words = QQ.program(board, args, c.res, 's3_rbseq')
    av = next((a for a in board.desc.get('averagers', []) if a['readout'] == st.ro['index']), None)
    if av is None:
        raise Q.Skip('no averager on the readout: s3_rbseq needs one')
    st.nsamp, st.nbins = c.nsamp, max(1, c.nsamp // (8 * args.presum))
    try:
        rs.configure(rows, st.nsamp, st.pinc, shots=1, reps=reps, relax=max(4000, c.wend + c.read_g + 200),
                     woff=st.woff, rgain=st.rgain, nbins=st.nbins, presum=args.presum, shift=args.shift,
                     gap_ro=st.gap, pi_block=pi_b,
                     sq=c.sq if sq is None else sq)
    except ValueError as e:
        raise Q.Abort('stream: %s' % e)
    return rs, rows, words


def stream_run(board, c, rs, words):
    q2, st = c.q2, c.st
    sw = [rs] + list(getattr(rs, 'extra', []))          # every streamed drive tone (--drive-tones)
    for o in sw:
        q2.load_tables(o.tdrv, o.dtb)
    q2.clear_flags()
    t0 = time.time()
    cs = rs.run(words)
    secs = time.time() - t0
    if board.fake:
        for sh in rs.plan(0):
            q2.ro_avg_window(st.ro['index'], sh['template'], 1000, sh['row'])
            for ro_i, _ in getattr(rs, 'extra_ros', []):
                q2.ro_avg_window(ro_i, sh['template'], 1000, sh['row'])
    cnt, _, _ = rs.read()
    rs.read_extra()
    snaps = [q2.player(o.tdrv).snapshot() for o in sw] if not board.fake else [{}]
    snap = snaps[0]
    return dict(done=cs['done'] or board.fake, secs=secs, counts=cnt.tolist(),
                bad=sorted({x for sn in snaps for x in PLAYER_BAD if sn.get(x)}),
                lost=any(bool(sn.get('cmd_lost')) for sn in snaps),
                pulses=snap.get('pulses'), cmds=snap.get('cmds'))


def cmdq_part(board, args, res, c):
    sq, wq = c.sq, c.wq
    rows = []
    for k in sorted(set([max(1, sq - 1), sq, sq + 1, 2 * sq])):
        o = ps_burst_starts(board, c, k, 64)
        rows.append(o)
        res.check('cmdq: PS burst of %d starts written before the first one is due' % k, not o['late_push'],
                  o['late_push'], False)
        if not board.fake:
            res.check('cmdq: %d starts into a queue of %d: lost command %s' % (k, sq, 'set' if k > sq else 'clear'),
                      o['lost'] == (k > sq), o['bad'], 'cmd_lost' if k > sq else 'none')
            res.check('cmdq: %d starts: pulses played = min(k, depth)' % k, o['pulses'] == min(k, sq), o['pulses'],
                      min(k, sq))
    res.measure('cmdq: PS start bursts (k, lost, pulses)', [[o['k'], o.get('lost'), o.get('pulses')] for o in rows])
    wl = c.wend - c.st.woff + 16
    wrows = []
    for k in sorted(set([max(1, wq - 1), wq, wq + 1, 2 * wq])):
        o = ps_burst_windows(board, c, k, even(wl))
        wrows.append(o)
        res.check('cmdq: PS burst of %d windows written before the first one opens' % k, not o['late_push'],
                  o['late_push'], False)
        if not board.fake:
            res.check('cmdq: %d windows into a queue of %d: dropped %s' % (k, wq, 'set' if k > wq else 'clear'),
                      o['dropped'] == (k > wq), o['bad'], 'dropped' if k > wq else 'none')
            res.check('cmdq: %d windows: results = min(k, depth)' % k, o['nres'] == min(k, wq), o['nres'], min(k, wq))
    res.measure('cmdq: PS window bursts (k, dropped, results)', [[o['k'], o.get('dropped'), o['nres']] for o in wrows])
    # the conductor ahead of a slow stream: pace at the depth, then at twice it
    for sqx, expect in ((sq, False), (2 * sq, True)) if c.avg else ():
        rs, rows_s, words = stream_sweep(board, args, c, 300, 300, 1, sq=sqx)
        o = stream_run(board, c, rs, words)
        res.check('cmdq: conductor stream (gap 300 G, it runs ahead) paced at %d with a queue of %d: DONE' % (sqx, sq),
                  o['done'], o['done'], True)
        if not board.fake:
            res.check('cmdq: conductor paced at %d, queue %d: lost command %s' % (sqx, sq, 'set' if expect else 'clear'),
                      o['lost'] == expect, o['bad'], 'cmd_lost' if expect else 'none')
    c.table.append(('drive start queue (lost beyond)', sq, 'commands', 'description start_queue'))
    c.table.append(('readout window queue (dropped beyond)', wq, 'windows', 'description window_queue'))
    if board.fake:
        res.note('cmdq: the fake window has no queues: the lost / dropped checks run on a board only')


# ---------------------------------------------------------------------------------------------- fifo
def fifo_part(board, args, res, c):
    from qick.qick2.rows import shots_params
    st, sh, q2 = c.st, c.sh, c.q2
    n0 = c.results
    rspace = even(max(c.wend + 400, c.read_g + 64))
    tpre = 64
    period = max(2000, even(tpre + rspace + 400))
    rows = []
    for N in (n0 - 8, n0, n0 + 1, n0 + 64):
        sh.p = shots_params(N, [0], period, st.woff, 20000, sh.tdrv, sh.tro, sh.target, st.rgain, sh.rtb[1], None, 0,
                            tpre, rspace, 1, 0, 0, 0)
        q2.clear_flags()
        cs = sh.run(c.words)
        if board.fake:
            fake_windows(board, c, sh.plan([0] * N))
            rr = q2.ro_results(st.ro['index'])
            rows.append(dict(N=N, nres=len(rr)))
            continue
        ros = q2.ro_status(st.ro['index'])
        fl = q2.flags()
        rr = q2.ro_results(st.ro['index'])
        o = dict(N=N, full=ros['full'], lost=ros['lost'], nres=len(rr), sysflag=fl.get('ro%d' % st.ro['index']),
                 done=cs['done'])
        rows.append(o)
        res.check('fifo: %d windows undrained (FIFO %d): DONE' % (N, n0), cs['done'], cs['done'], True)
        res.check('fifo: %d windows: full %s' % (N, 'set' if N >= n0 else 'clear'), o['full'] == (N >= n0), o['full'],
                  N >= n0)
        res.check('fifo: %d windows: lost %s (and the system readout flag)' % (N, 'set' if N > n0 else 'clear'),
                  o['lost'] == (N > n0) and bool(o['sysflag']) == (N > n0), [o['lost'], o['sysflag']], N > n0)
        res.check('fifo: %d windows: min(N, FIFO) results to read' % N, o['nres'] == min(N, n0), o['nres'], min(N, n0))
    res.measure('fifo: per N: full, lost, results', [[o['N'], o.get('full'), o.get('lost'), o['nres']] for o in rows])
    c.table.append(('readout result FIFO (lost beyond)', n0, 'results', 'description results'))
    if board.fake:
        res.note('fifo: the fake FIFO has no depth: the full / lost checks run on a board only')


# ---------------------------------------------------------------------------------------------- long
def long_part(board, args, res, c, edge):
    G = c.g
    R = max(1, min(15, args.rounds))
    nshots = max(1, (c.results - 8) // R)
    half = args.long_s / 2
    if edge is None:
        res.check('long: a clean readout spacing from reads (or the emulator)', False, None, 'found')
        return
    rspace = even(1.25 * edge)
    t_end = time.time() + half
    nrun, nres, bad = 0, 0, []
    while time.time() < t_end:
        o = shots_run(board, c, rspace, R, nshots, check_emu=False)
        nrun += 1
        nres += o['nres']
        if o['bad'] or o['nres'] != o['want']:
            bad.append((nrun, o['bad'], o['nres']))
            if len(bad) > 3:
                break
    rate = nres / max(1e-9, half)
    res.measure('long: readouts at %d G (%.0f ns) apart: runs, results, results per second' % (rspace, rspace / G),
                [nrun, nres, round(rate, 1)])
    res.check('long: repeated readouts for %.0f s: every result, no flag' % half, not bad, bad[:3], 'none')
    print('  long: readouts: %d runs, %d results, %s' % (nrun, nres, 'clean' if not bad else 'FLAGS %s' % bad[:3]))
    if not c.avg:
        return
    # drive: the conductor streaming at the smallest gap without a late start (q2t15's pace)
    import q2t15_rb as RB
    table, index = RB.clifford_table()
    saved = (c.st.pi_amp, args.half_amp)
    c.st.pi_amp, args.half_amp = args.s_drive_amp, args.s_drive_amp / 2
    words = QQ.program(board, args, res, 's3_rbseq')
    try:
        pace = RB.pace_part(board, args, res, c.st, words, table, index)
    finally:
        c.st.pi_amp, args.half_amp = saved
    gap = pace.get('min_gap')
    if gap is None:
        res.check('long: a gap at which the conductor keeps up (pace)', False, None, 'found')
        return
    m = args.stream_cliffords
    probe_rs, rows, words = stream_sweep(board, args, c, gap, m, 1)
    seq_s = probe_rs.run_seconds()
    reps = max(1, int(half / max(seq_s, 1e-6)))
    rs, rows, words = stream_sweep(board, args, c, gap, m, reps)
    o = stream_run(board, c, rs, words)
    starts = len(rows[2].info['starts']) * reps
    res.measure('long: conductor stream at gap %d G: repetitions, starts, seconds, pulses, commands (player)'
                % gap, [reps, starts, round(o['secs'], 1), o['pulses'], o['cmds']])
    res.check('long: conductor stream for %.0f s: DONE, every window' % o['secs'],
              o['done'] and all(x == reps for x in o['counts']), [o['done'], o['counts']], reps)
    if not board.fake:
        res.check('long: conductor stream: no late, underrun or lost command in %d starts' % starts, not o['bad'],
                  o['bad'], 'none')
    if board.fake:
        print('  long: stream: %d repetitions x %d starts at gap %d G (%.0f s on a board; the fake does not run them)'
              % (reps, len(rows[2].info['starts']), gap, reps * seq_s))
    else:
        print('  long: stream: %d starts at gap %d G in %.1f s: %s' % (starts, gap, o['secs'], o['bad'] or 'clean'))
    c.table.append(('conductor Clifford stream: smallest gate gap without late (pace)', gap, 'G', ''))


def body(board, args, res):
    c = setup(board, args, res)
    c.res = res
    G_s = board.desc['clocks']['G_MHz'] * 1e6
    est = (12 * 0.05 if 'reads' in args.parts else 0) + (2 if 'cmdq' in args.parts else 0) + \
        (4 * 1.1 * c.results * 3000 / G_s if 'fifo' in args.parts else 0) + (args.long_s + 20 if 'long' in args.parts else 0)
    print('--- estimated: about %.0f s of runs (plus register I/O)' % est, flush=True)
    edge = None
    for part in args.parts:
        if part == 'reads':
            edge = reads_part(board, args, res, c)['edge']
        elif part == 'cmdq':
            cmdq_part(board, args, res, c)
        elif part == 'fifo':
            fifo_part(board, args, res, c)
        elif part == 'long':
            if edge is None:
                o = reads_part(board, args, res, c) if 'reads' not in args.parts else {'edge': None}
                edge = o['edge']
            long_part(board, args, res, c, edge)
    print('  limits:')
    for name, v, unit, note in c.table:
        print('    %-66s %8s %-9s %s' % (name, v, unit, note))
    res.measure('limits table (name, value, unit, note)', [list(x) for x in c.table])


if __name__ == '__main__':
    sys.exit(Q.main('q2t16_stress', __doc__, add_args, body))
