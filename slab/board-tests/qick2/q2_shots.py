"""Shared parts of q2t21_rb and q2t22_reset: runs of single shots started by a conductor program, their results read
from the readout's FIFO while they play, and every flag of the image checked per run.

* ``program``: the words of a program of sw/ next to this file: from the image directory, from programs/<cfg hash>/
  (make_serve_bundle.py puts them there), or built here when the RISC-V GCC is on this host.
* ``clean_start``: empties the result FIFO, clears every sticky flag (the readout's "lost" flag has its own clear bit,
  which q2.clear_flags does not touch) and stops the test when one stays set.
* ``Runner``: loads the tables, starts the program, drains the FIFO, compares results, tags, start times, pulse counts
  and flags with the plan. A run with any fault is not used, and fails the test.
The emulator is only used in dry runs (``board.fake``): it is far too slow on the board's processor.
"""
import os
import subprocess
import tempfile
import time

import numpy as np

import q2_harness as Q
import q2_qubit as QQ

HERE = os.path.dirname(os.path.abspath(__file__))
PLAYER_BAD = ('late', 'overlap', 'stale', 'underrun', 'cmd_lost', 'slot_late', 'wave_lost', 'unsupported')
END = 0x80000000


def add_args(p, max_min):
    p.add_argument('--max-amp-r', type=float, default=None, help='optional amplitude limit of the readout tone; --max-amp limits both tones')
    p.add_argument('--max-min', type=float, default=max_min, help='take no new run after this many minutes (default %(default)s)')


def program(board, args, res, name):
    from qick.qick2 import top
    for f in (args.program, os.path.join(args.image_dir, name + '.hex'),
              os.path.join(HERE, 'programs', board.desc['cfg_hash'], name + '.hex')):
        if f and os.path.exists(f):
            res.measure('program', f)
            return top.read_hex(f)
    if args.program:
        raise Q.Abort('%s not found' % args.program)
    if not os.path.exists(os.path.join(QQ.GCC_BIN, 'riscv-none-elf-gcc')):
        raise Q.Abort('%s.hex is not there and no RISC-V GCC to build it (make_serve_bundle.py builds it)' % name)
    out = os.path.join(os.path.abspath(args.out), 'programs')
    build_program(args.image_dir, name, out, board.desc['conductor']['memory_kb'])
    res.measure('program', name + '.hex (built here)')
    return top.read_hex(os.path.join(out, name + '.hex'))


def build_program(image_dir, name, out, memory_kb):
    os.makedirs(out, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:                            # several tests may build the same program at once
        subprocess.run(['bash', os.path.join(QQ.SW, 'build.sh'), os.path.join(tmp, name), os.path.join(HERE, 'sw', name + '.c'),
                        str(memory_kb), '-I' + image_dir], check=True, stdout=subprocess.DEVNULL)
        for f in os.listdir(tmp):
            os.replace(os.path.join(tmp, f), os.path.join(out, f))


def readout_limit(board, args):
    if args.max_amp_r is not None and args.amp_r > args.max_amp_r:
        raise Q.Abort('--amp-r %.3f is above the readout limit --max-amp-r %.3f' % (args.amp_r, args.max_amp_r))
    board.gain_word(args.amp_r)


def ro_faults(q2, ro):
    s = q2.ro_status(ro)
    return ['readout ' + k for k in ('late', 'overlap', 'dropped', 'lost', 'badcmd', 'template_race') if s[k]]


def clear_all(q2, ro):
    """Empty the result FIFO and clear the readout's and the system's sticky flags."""
    from qick.qick2 import top
    q2.ro_results(ro)
    q2._ro(ro).write(top.RO_REGS['CTRL'], 2)               # LOST and BADCMD: a clear of their own
    time.sleep(0.001)
    q2.clear_flags()
    time.sleep(0.001)


def clean_start(board, res, ro):
    q2 = board.q2
    n = len(q2.ro_results(ro))
    was = ro_faults(q2, ro) + [k for k, v in q2.flags().items() if v]
    clear_all(q2, ro)
    left = ro_faults(q2, ro) + [k for k, v in q2.flags().items() if v]
    res.measure('flags left by earlier runs (cleared)', dict(flags=was, results_in_fifo=n))
    if left:
        raise Q.Abort('flags that do not clear: %s: load the image again' % left)
    res.check('no flag set at the start', True, 'none', 'none')


def name_of(desc, k):
    """The name of a player by its command target: a tone or a trigger output."""
    return desc['tones'][k]['name'] if k < len(desc['tones']) else next(t['name'] for t in desc['triggers'] if t['target'] == k)


class Runner:
    """Runs of single shots. ``tables``: [(tone index, Tables, stream blocks, opens)], loaded before every run
    (which also clears the players' flags and counts)."""

    def __init__(self, board, args, res, st, words, tables):
        self.board, self.args, self.res, self.st, self.words = board, args, res, st, words
        self.q2, self.ro, self.tables = board.q2, st.ro['index'], tables
        self.g = board.desc['clocks']['G_MHz'] * 1e6
        self.t0, self.nrun, self.bad, self.loaded = time.time(), 0, [], False

    def out_of_time(self):
        return time.time() - self.t0 > 60 * self.args.max_min

    def play(self, params, plan, name):
        """One run on the board. plan: dict(tag, t: window starts after the first one's (G), seconds, tail: seconds the last
        shot takes, drive: function(results) -> pulses the drive tone must have played, read: the readout tone's; or for both pulses: {tone index: pulses}, or function(results) -> that;
        or follow: function(results) -> dict(tag, t, pulses), where what was played depends on them). Results, or None after a fault."""
        q2 = self.q2
        clear_all(q2, self.ro)
        for tone, tb, stream, opens in self.tables:
            q2.load_tables(tone, tb, stream=stream, opens=opens)
        if not self.loaded:
            q2.cond_load(self.words, verify=True)
            self.loaded = True
        q2.cond_params(params)
        q2.cond_run()
        rr, t1 = [], time.time()
        while True:
            c = q2.cond_status()                      # before the FIFO: after the end nothing new is started
            rr += q2.ro_results(self.ro)
            if c['done']:
                break
            if time.time() - t1 > 2 * plan['seconds'] + 5:
                q2.cond_stop()
                raise Q.Abort('%s: the conductor program did not end in %.0f s' % (name, 2 * plan['seconds'] + 5))
            time.sleep(0.002)
        time.sleep(0.002 + plan.get('tail', 0))       # the program ends when the last shot has been sent, not played
        rr += q2.ro_results(self.ro)
        snaps = {tone: q2.player(tone).snapshot() for tone, _, _, _ in self.tables}
        faults = ro_faults(q2, self.ro) + [k for k, v in q2.flags().items() if v]
        return self.judge(params, plan, name, c['mark'], rr, snaps, faults)

    def judge(self, params, plan, name, mark, rr, snaps, faults):
        """The run's results if everything is as planned; else None, with a failed check that says what was wrong."""
        why = list(faults)
        if 'follow' in plan:
            plan = dict(plan, **plan['follow'](rr))
        for tone, s in snaps.items():
            nm = name_of(self.board.desc, tone)
            bad = [k for k in PLAYER_BAD if s.get(k)] + ['stream ' + k for k in ('late', 'bad_header') if (s.get('stream') or {}).get(k)]
            if bad:
                why.append('tone %s: %s, first %s' % (nm, bad, s.get('first')))
        if mark != END | params[0]:
            why.append('end mark 0x%08X' % mark)
        if [r['tag'] for r in rr] != list(plan['tag']):
            why.append('%d results, %d planned, or in another order' % (len(rr), len(plan['tag'])))
        else:
            t = np.array([2 * (r['A'] - rr[0]['A']) for r in rr])
            k = np.nonzero(t != np.asarray(plan['t']))[0]
            if len(k):
                why.append('%d windows not at their planned time, the first is window %d' % (len(k), k[0]))
            if any(r['late'] or r['overlap'] for r in rr):
                why.append('windows late or overlapping')
            for tone, want in (plan['pulses'](rr) if callable(plan['pulses']) else plan['pulses']).items() if 'pulses' in plan else ((self.st.t_drv['index'], plan['drive'](rr)), (self.st.t_read['index'], plan['read'])):
                if snaps[tone]['pulses'] != want:
                    why.append('tone %s played %d pulses, not %d' % (name_of(self.board.desc, tone), snaps[tone]['pulses'], want))
        self.nrun += 1
        if why:
            self.bad.append(name)
            self.res.check('%s: no late, stale, underrun or lost flag; every pulse and result as planned' % name, False, why, 'none')
            return None
        return rr

    def finish(self):
        self.res.check('every run without a late, stale, underrun or lost flag, every pulse counted, every window at its time',
                       self.nrun > 0 and not self.bad, '%d of %d runs bad' % (len(self.bad), self.nrun), 0)


def readout_tables(board, st):
    """The readout tone's block 0: one flat pulse, or st.pieces equal ones back to back; the envelope is loaded."""
    from qick.qick2.player_emu import Tables
    e = np.full(16 * st.piece, 32767, dtype=np.int64)
    board.q2.load_envelope(st.t_read['index'], e, np.zeros_like(e))
    tb = Tables(board.q2.player_cfg(st.t_read['index']))
    tb.pulse(freq=st.f_r_gen, gain=st.rgain, env=0, dur=16 * st.piece)
    tb.block([(0, i * st.piece) for i in range(st.pieces)], length=st.nr // 16)
    return tb


def fake_blobs(rng, state, sep=4.0, angle=0.7):
    """Single-shot readout of a planted qubit: state 0 .. 1 (between: it decayed inside the window). I + jQ."""
    z = 2e5 + np.asarray(state) * sep * 1e5 * np.exp(1j * angle)
    return z + 1e5 * (rng.normal(size=np.shape(state)) + 1j * rng.normal(size=np.shape(state)))
