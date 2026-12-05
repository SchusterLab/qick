#!/usr/bin/env python3
"""T03 lost push: the sticky lost-push flags (FIFO_GUARD, tProc revision 29+) report a timed instruction
dropped by a full dispatcher queue, and the default pause-on-nearly-full loses nothing.

  pause    (default tProc setting) 300 readout-0 triggers 1.5 us apart, unrolled  -> register 9 = 0x00000009
  nopause  the same with TPROC_CFG bit 11 set (do not pause on a full queue)      -> lost 'trigger' (0x...109);
           in xsim 244 of 600 trigger pushes were lost this way.
Bit 11 is cleared again afterwards, also on an error.

Cabling: none. Only readout 0's trigger port is used.
"""
import sys
import time

import bt_harness as H

IMAGES = ('r31', 'sgb', 'intclk')
NOPAUSE_BIT = 1 << 11


def add_args(p):
    p.add_argument('--ro', type=int, default=0)


def program(soccfg, ro, case):
    from qick.asm_v2 import AveragerProgramV2

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=0.1)    # a readout must be declared to be triggered

        def _body(self, cfg):
            for i in range(300):
                self.trigger(ros=[ro], t=1.0 + 1.5 * i)
    return P(soccfg, reps=1, final_delay=1.0, cfg={'plan': {'kind': 'flags', 'case': case, 'ro': ro}})


def body(board, args, res):
    ro = args.ro
    board.allow(ros=[ro])
    base = board.tproc_cfg
    res.measure('TPROC_CFG before', hex(base))
    if base & NOPAUSE_BIT:
        res.note('TPROC_CFG bit 11 was already set before the test; clearing it for the control run')
    try:
        prog = program(board.soc, ro, 'pause')
        board.tproc_cfg = base & ~NOPAUSE_BIT
        board.run(prog, wait_s=0.05)
        f = board.flags()
        res.measure('register 9: pause', f['raw_hex'])
        res.check('pause on: nothing lost', not f['lost'], f['lost'], [])
        res.check('pause on: nothing late', not f['late'], f['late'], [], required=False)

        prog = program(board.soc, ro, 'nopause')
        board.check_prog(prog)
        prog.config_all(board.soc)          # config_all() rewrites start_src, so set bit 11 after it
        board.soc.start_src('internal')
        board.tproc_cfg = board.tproc_cfg | NOPAUSE_BIT
        board.soc.start_tproc()
        time.sleep(0.05)
        f = board.flags()
        res.measure('register 9: nopause', f['raw_hex'])
        res.check('pause off: lost trigger push flagged', 'trigger' in f['lost'], f['lost'], ['trigger'])
        res.measure('late flags with pause off (not decided in simulation)', f['late'])
    finally:
        board.tproc_cfg = board.tproc_cfg & ~NOPAUSE_BIT
    res.check('TPROC_CFG bit 11 restored', not (board.tproc_cfg & NOPAUSE_BIT), hex(board.tproc_cfg), 'bit 11 clear')


def main(argv=None):
    return H.main('t03_lost_push', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
