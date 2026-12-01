#!/usr/bin/env python3
"""T09 sample-rate override and the tProc reset (UPSTREAM-LOG B11): does changing the rate of the tile
that clocks the tProc leave the tProc core in reset?

  --image r31     the tProc's clocks come from DAC tile 2 through an MMCM reset only by the PL reset.
                  Lowering DAC tiles 1-3 to 6635.52 Msps (N=54/M=2; tiles 1-3 are one clock group) is
                  predicted to leave the MMCM unlocked and the tProc in reset until the next bitstream
                  load (B11). Prediction: stuck after the change, still stuck after restoring the rate,
                  running after a reload.
  --image intclk  the MMCM is fed from ADC tile 2 and mmcm_relock.v resets it when it stays unlocked.
                  Lowering the ADC tiles to 2334.72 Msps (N=38) is predicted to recover by itself:
                  running after the change and after restoring N=39.
Pass: the behaviour matches the prediction for the image, and the tProc runs at the end (after a reload
on r31). If the prediction fails, the result file says how; that is a finding, not a broken board.

Cabling: none. Nothing is driven. Run this last: if the board stops answering (an AXI access to a block
whose clock stopped can hang the processor), power-cycle it; nothing is damaged by that.
"""
import sys

import bt_harness as H

IMAGES = ('r31', 'intclk')


def add_args(p):
    p.add_argument('--timeout', type=float, default=2.0, help='seconds to wait for the tProc each time')


def tile_fs(tiles, kind, t):
    d = tiles[kind]
    return d[t]['fs'] if t in d else d[str(t)]['fs']


def body(board, args, res):
    board.allow()
    tiles = board.cfg['rf']['tiles']
    alive, count, _ = H.tproc_alive(board, timeout=args.timeout)
    res.check('tProc runs before the change', alive, count, 1000)
    if not alive:
        raise H.Abort('the tProc does not run even before the change; nothing to test')
    if args.image == 'r31':
        group = [1, 2, 3]
        orig = {t: tile_fs(tiles, 'dac', t) for t in group}
        low = {t: 6635.52 for t in group}
        change = dict(dac_sample_rates=low)
        restore = dict(dac_sample_rates=orig)
        predict_stuck = True
    else:
        group = sorted(int(t) for t in tiles['adc'])
        orig = {t: tile_fs(tiles, 'adc', t) for t in group}
        change = dict(adc_sample_rates={t: 61.44 * 38 for t in group})
        restore = dict(adc_sample_rates=orig)
        predict_stuck = False
    res.measure('rate change', {k: v for k, v in change.items()})
    res.measure('prediction', 'tProc stuck until reload (B11)' if predict_stuck else 'tProc recovers by itself')

    board.rf.configure_sample_rates(**change)
    ok, t_lock, _, states = H.wait_tiles(board, timeout=args.timeout)
    res.check('tiles locked and running after the change', ok, states)
    alive_after, count_after, secs = H.tproc_alive(board, timeout=args.timeout)
    res.measure('tProc after the change', {'runs': alive_after, 'count': count_after, 's': secs})

    board.rf.configure_sample_rates(**restore)
    ok2, _, _, states2 = H.wait_tiles(board, timeout=args.timeout)
    res.check('tiles locked and running after restoring the rate', ok2, states2)
    alive_restored, count_restored, _ = H.tproc_alive(board, timeout=args.timeout)
    res.measure('tProc after restoring the rate', {'runs': alive_restored, 'count': count_restored})

    if predict_stuck:
        res.check('as predicted: tProc stuck after the change', not alive_after,
                  'running' if alive_after else 'stuck', 'stuck')
        res.check('as predicted: still stuck after restoring the rate', not alive_restored,
                  'running' if alive_restored else 'stuck', 'stuck')
        board.reload()
        alive_end, count_end, _ = H.tproc_alive(board, timeout=args.timeout)
        res.check('tProc runs after a bitstream reload', alive_end, count_end, 1000)
        verdict = 'B11 confirmed' if (not alive_after and not alive_restored) else 'B11 not confirmed'
    else:
        res.check('as predicted: tProc recovers after the change', alive_after,
                  'running' if alive_after else 'stuck', 'running')
        res.check('as predicted: tProc runs after restoring N=39', alive_restored,
                  'running' if alive_restored else 'stuck', 'running')
        verdict = 'relock works' if (alive_after and alive_restored) else 'relock did not recover the tProc'
    res.measure('verdict', verdict)


def main(argv=None):
    return H.main('t09_rate_override', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
