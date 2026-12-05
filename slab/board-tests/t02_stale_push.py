#!/usr/bin/env python3
"""T02 stale push: a program stopped while the tProc is paused on a full queue must not leave a held
entry that the next program dispatches first (held-push fix, tProc revision 30/31; F9, UPSTREAM-LOG B1 on main).

Each cycle:
  A  a long loop of readout-0 triggers 1 us apart, which keeps the trigger queue nearly full so the core
     is paused almost all the time; it is stopped from Python after --stop-ms (as an aborted acquisition).
  B  a short program of readout-0 triggers 1 us apart followed by a long tail (longer than any time stamp
     A can have left behind), run to the end.
With the fix, B finishes with register 9 = 0x00000009. Without it, the held entry from A (time stamp
about --stop-ms in the future of B's time zero) sits at the head of the queue, B's triggers leave after
it, and the late flag reads 'trigger' on readout 0's port (in xsim: 0 of 29 readout windows in time).
The test can show the bug's absence only on firmware with the late flag; it cannot provoke the bug.

Cabling: none. Only readout 0's trigger port is used.
"""
import sys
import time

import numpy as np

import bt_harness as H

IMAGES = ('r31', 'sgb', 'intclk')


def add_args(p):
    p.add_argument('--ro', type=int, default=0)
    p.add_argument('--cycles', type=int, default=10, help='A/B cycles (default 10)')
    p.add_argument('--stop-ms', type=float, default=2.0, help='stop A after this many ms (default 2)')


def program_a(soccfg, ro):
    from qick.asm_v2 import AveragerProgramV2

    class A(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=0.1)    # a readout must be declared to be triggered

        def _body(self, cfg):
            for i in range(50):
                self.trigger(ros=[ro], t=i * 1.0)
            self.delay(50.0)
    # 400 x 50 us = 20 ms of triggers: still running (and paused) when it is stopped
    return A(soccfg, reps=400, final_delay=None, cfg={'plan': {'kind': 'flags', 'case': 'stale_A', 'ro': ro}})


def program_b(soccfg, ro, tail_us):
    from qick.asm_v2 import AveragerProgramV2

    class B(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=0.1)    # a readout must be declared to be triggered

        def _body(self, cfg):
            for i in range(20):
                self.trigger(ros=[ro], t=1.0 + i * 1.0)
            self.delay(tail_us)
    return B(soccfg, reps=1, final_delay=None, cfg={'plan': {'kind': 'flags', 'case': 'stale_B', 'ro': ro}})


def body(board, args, res):
    ro = args.ro
    board.allow(ros=[ro])
    port = board.cfg['readouts'][ro]['trigger_port']
    # A is stopped at stop_ms; its queued entries reach at most ~0.3 ms beyond (511 entries, 2 per trigger,
    # 1 us apart), so a tail of 10x that is safely longer than any stale time stamp
    tail_us = max(10000.0, 10 * 1000 * args.stop_ms)
    a = program_a(board.soc, ro)
    b = program_b(board.soc, ro, tail_us)
    raws, bad = [], 0
    for i in range(args.cycles):
        board.run(a, wait_s=0)
        time.sleep(args.stop_ms / 1000)
        board.stop()
        board.run(b, wait_s=tail_us / 1e6 + 0.05)
        f = board.flags()
        raws.append(f['raw'])
        if f['late'] or f['lost']:
            bad += 1
            res.note('cycle %d: register 9 %s late %s first %s' % (i, f['raw_hex'], f['late'], f['first_late']))
    res.store('register9_after_B', np.array(raws, dtype=np.int64))
    res.measure('cycles', args.cycles)
    res.measure('cycles with a flag after B', bad)
    res.check('no stale entry: B clean after every stopped A', bad == 0, bad, 0)
    res.measure('readout trigger port', port)
    res.note('A stale entry would show as late trigger, first ("trigger", %d), raw about 0x00%02X0809' % (port, 0x80 | port))

    def draw(ax):
        ax.plot(np.array(raws) != 9, 'o')
        ax.set_xlabel('cycle')
        ax.set_ylabel('B flagged')
        ax.set_yticks([0, 1])
    res.plot(draw)


def main(argv=None):
    return H.main('t02_stale_push', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
