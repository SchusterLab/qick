#!/usr/bin/env python3
"""T01 late flag: the tProc's sticky late-dispatch flags (A2, F9) set when, and only when, a timed
instruction leaves its queue after its scheduled time.

Programs use only the readout-0 trigger port (tProc trigger port of readout 0; no DAC, no pin):
  control      two triggers in time order, 0.5 us apart                 -> register 9 = 0x00000009
  out_of_order second trigger scheduled before the first one            -> late 'trigger', first on readout 0's port
  too_close    trigger of width 1 tProc cycle (set and clear 1 cycle    -> late 'trigger' (one pop per port per
               apart on one port)                                          3 cycles)
  cleared      the control again                                         -> clean: start clears the flags
  library      out_of_order through run_rounds()                         -> RuntimeError naming the late dispatch
  spacing      (information) triggers in a tProc loop at decreasing spacing: the first spacing that goes late
               measures how fast the core can issue timed triggers.

Cabling: none. Readout 0's input may be open: its buffer captures noise that nobody reads.
"""
import sys

import numpy as np

import bt_harness as H

IMAGES = ('r31', 'sgb', 'intclk')


def add_args(p):
    p.add_argument('--ro', type=int, default=0, help='readout whose trigger port is used (default 0)')
    p.add_argument('--spacings', default='1.0,0.5,0.2,0.1,0.05,0.03,0.02,0.01',
                   help='loop spacings (us) for the information sweep')


def trigger_program(soccfg, ro, case, spacing=None, reps=1):
    from qick.asm_v2 import AveragerProgramV2
    f_time = soccfg['tprocs'][0]['f_time']

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_readout(ch=ro, length=0.1)    # a readout must be declared to be triggered

        def _body(self, cfg):
            if case in ('control', 'cleared'):
                self.trigger(ros=[ro], t=1.0)
                self.trigger(ros=[ro], t=1.5)
            elif case in ('out_of_order', 'library'):
                self.trigger(ros=[ro], t=1.0)
                self.trigger(ros=[ro], t=0.5)
            elif case == 'too_close':
                self.trigger(ros=[ro], t=1.0, width=1.0 / f_time)
            elif case == 'spacing':
                self.trigger(ros=[ro], t=0)
                self.delay(spacing)
    plan = {'kind': 'flags', 'case': case, 'spacing': spacing, 'ro': ro}
    return P(soccfg, reps=reps, final_delay=None if case == 'spacing' else 1.0, cfg={'plan': plan})


def body(board, args, res):
    ro = args.ro
    board.allow(ros=[ro])
    soccfg = board.soc
    port = soccfg['readouts'][ro]['trigger_port']
    res.measure('trigger port of readout %d' % ro, port)

    def run(case, **kw):
        prog = trigger_program(soccfg, ro, case, **kw)
        board.run(prog, wait_s=0.05)
        f = board.flags()
        res.measure('register 9: %s%s' % (case, '' if kw.get('spacing') is None else ' %g us' % kw['spacing']),
                    f['raw_hex'])
        return f

    f = run('control')
    res.check('control: no flag', not f['late'] and not f['lost'] and f['low_nibble'] == 9, f['raw_hex'], '0x00000009')

    f = run('out_of_order')
    res.check('out of order: late trigger flag', f['late'] == ['trigger'], f['late'], ['trigger'])
    res.check('out of order: first late is readout %d trigger port' % ro, f['first_late'] == ('trigger', port),
              f['first_late'], ('trigger', port))
    res.check('out of order: no lost push', not f['lost'], f['lost'], [])

    f = run('too_close')
    res.check('one-cycle-wide trigger: late trigger flag', f['late'] == ['trigger'], f['late'], ['trigger'])

    f = run('cleared')
    res.check('flags cleared by the next start', not f['late'] and not f['lost'], f['raw_hex'], '0x00000009')

    # the library raises on a late dispatch at the end of each round
    prog = trigger_program(soccfg, ro, 'library')
    try:
        board.run_rounds(prog)
        raised = None
    except RuntimeError as e:
        raised = str(e)
    res.check('run_rounds() raises on a late dispatch', raised is not None and 'late' in raised,
              (raised or 'no exception')[:120], 'RuntimeError ... late ...')

    # information: how fast can a loop issue triggers on time
    spacings = [float(s) for s in args.spacings.split(',')]
    late = []
    for s in spacings:
        f = run('spacing', spacing=s, reps=300)
        late.append(bool(f['late']))
    first_late = next((s for s, l in zip(spacings, late) if l), None)
    res.store('spacing_us', spacings)
    res.store('spacing_late', np.array(late, dtype=int))
    res.measure('largest loop spacing that went late', first_late, 'us')
    res.check('slow loop (1 us spacing) is on time', not late[0], late[0], False, required=False)

    def draw(ax):
        ax.semilogx(spacings, late, 'o-')
        ax.set_xlabel('trigger spacing in a tProc loop (us)')
        ax.set_ylabel('late flag set')
        ax.set_yticks([0, 1])
        ax.grid(True)
    res.plot(draw)


def main(argv=None):
    return H.main('t01_late_flag', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
