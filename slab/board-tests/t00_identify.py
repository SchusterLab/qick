#!/usr/bin/env python3
"""T00 identify: load an image, check its files, UID and configuration; read-only.

Checks the sha256 of the .bit/.hwh against the lab manifest, loads the image, reads the firmware UID
(USR_ACCESS through fw_uid_gpio) and compares it with the manifest, checks that the RF data converter
tiles are locked and running, that the tProc is revision 31 with the late-dispatch and lost-push flags,
that generator 0 is the type the image should have, and runs an empty program to see the tProc count.
Reads the RF-board presence word without changing it. Dumps the full board configuration (soccfg)
into the result, which is what the offline mock configurations should be replaced with.

Cabling: none needed. Nothing is driven: the only program is an empty loop.
Run once per image: --image r31, then sgb, then intclk.
"""
import sys

import bt_harness as H

IMAGES = ('r31', 'sgb', 'intclk')
GEN0_TYPE = {'r31': 'axis_signal_gen_v6', 'intclk': 'axis_signal_gen_v6', 'sgb': 'axis_sg_b_v1'}
# tProc clocks (MHz) per image: time clock, core clock (NOTEBOOK 2026-11-28/29)
TPROC_CLK = {'r31': (430.08, 215.04), 'sgb': (430.08, 215.04), 'intclk': (449.28, 149.76)}
SYNC_PERIOD = {'r31': 28, 'sgb': 28, 'intclk': 3}


def body(board, args, res):
    board.allow(gens=(), ros=())
    cfg = board.cfg
    res.check('UID matches the manifest', True, res.firmware['uid_read'], res.firmware['manifest_uid'])

    # RF tiles
    locked = board.rf.clocks_locked()
    states = board.rf.tile_states()
    res.measure('clocks_locked', locked)
    res.measure('tile_states', states)
    all_locked = all(v for d in locked.values() for v in d.values())
    all_running = all(int(v) == 15 for d in states.values() for v in d.values())
    res.check('every RF tile PLL locked', all_locked, locked)
    res.check('every RF tile running (state 15)', all_running, states)

    # tProc
    t = cfg['tprocs'][0]
    res.check('tProc revision 31', t.get('revision') == 31, t.get('revision'), 31)
    res.check('late-dispatch flags present (LATE_FLAG)', bool(t.get('late_flags')), t.get('late_flags'), True)
    res.check('lost-push flags present (FIFO_GUARD 8)', bool(t.get('queue_flags')) and t.get('fifo_guard') == 8,
              t.get('fifo_guard'), 8)
    res.check('TIME_SYNC_PERIOD', t.get('time_sync_period') == SYNC_PERIOD[args.image],
              t.get('time_sync_period'), SYNC_PERIOD[args.image])
    f_time, f_core = TPROC_CLK[args.image]
    res.within('tProc time clock', t.get('f_time'), f_time, 0.01, 'MHz')
    res.within('tProc core clock', t.get('f_core'), f_core, 0.01, 'MHz', required=False)
    flags = board.flags()
    res.measure('register 9 after load', flags['raw_hex'])
    res.check('register 9 reads 9 in bits 3:0', flags['low_nibble'] == 9, flags['raw_hex'], '0x...9')

    # generators
    g0 = cfg['gens'][0]
    res.check('generator 0 type', g0['type'] == GEN0_TYPE[args.image], g0['type'], GEN0_TYPE[args.image])
    res.measure('generators', [(i, g['type'], g.get('dac'), g.get('fs')) for i, g in enumerate(cfg['gens'])])
    res.measure('readouts', [(i, r.get('ro_type'), r.get('adc'), r.get('fs')) for i, r in enumerate(cfg['readouts'])])
    if args.image == 'sgb':
        res.check('generator 0 latency_vs_v6 is 2 clocks', g0.get('latency_vs_v6') == 2, g0.get('latency_vs_v6'), 2)
        res.check('generator 0 COMPAT_HALF (same scale as v6)', g0.get('compat_half') is True, g0.get('compat_half'), True)

    # RF-board presence (read only; t05 does the gate)
    gate = board.gate_status()
    res.measure('rfb_gate status (read only)', gate)
    res.check('RF-board outputs not enabled after load', not gate['enabled'], gate['enabled'], False)
    res.note('RF-board presence word %s: %s' % (bin(gate['word']),
             'box (presence lines high)' if gate['present'] else 'no RF board seen (bare ZCU216?)'))

    # an empty program: the tProc runs and counts
    alive, count, secs = H.tproc_alive(board, reps=1000)
    res.check('tProc runs an empty program (1000 shots)', count == 1000, count, 1000)
    res.measure('empty program wall time', secs, 's')
    after = board.flags()
    res.check('no flags after the empty program', not after['late'] and not after['lost'], after['raw_hex'], '0x00000009')

    res.measure('soccfg', cfg)
    res.note('Configuration printout follows in the JSON (measured.soccfg); send this file back: '
             'it replaces the offline mock configuration.')
    print(board.soc)


def main(argv=None):
    return H.main('t00_identify', __doc__, IMAGES, 'r31', None, body, argv)


if __name__ == '__main__':
    sys.exit(main())
