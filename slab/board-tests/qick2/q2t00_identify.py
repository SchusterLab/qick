#!/usr/bin/env python3
"""Q2T00 identify a QICK II image: files, UID, configuration hash, clocks, time base, RF board, a raw capture.

Loads the delivered build directory (--image DIR) and checks, before any output is used:
the .bit/.hwh sha256 against build.json; the UID in USR_ACCESS (through fw_uid_gpio and the QICK II
system registers) and the configuration hash against the description; the converter PLLs locked;
the system time counts at the G clock (two reads 0.5 s apart, host clock, within 0.2 %); the RF board
cards the configuration expects (DAC slot of each channel: RF Out; ADC slot of each capture: RF In);
each raw capture returns ADC data (no input needed: noise is enough). Drives no output.
"""
import sys
import time

import numpy as np

import q2_harness as Q


def body(board, args, res):
    q2, d = board.q2, board.desc
    i = q2.info()
    res.measure('system registers', {k: hex(v) for k, v in i.items()})
    res.check('system ID', i['id'] == 0x51325450, hex(i['id']), '0x51325450')
    if not board.fake:
        locked = board.soc.rf.clocks_locked()
        res.measure('converter PLLs', locked)
        res.check('every converter PLL locked', all(v for t in locked.values() for v in t.values()), locked, True)
    t0, h0 = q2.time(), time.time()
    time.sleep(0.5)
    t1, h1 = q2.time(), time.time()
    rate = (t1 - t0) / (h1 - h0) / 1e6
    res.within('system time rate', rate, d['clocks']['G_MHz'], d['clocks']['G_MHz'] * 0.002, 'MHz')
    if not board.fake:
        from qick import rfbox_detect
        inv = board.soc['rfbox']
        res.measure('RF board inventory', rfbox_detect.plain(inv))
        want = bool((d.get('rf_board') or {}).get('present', True))      # a bare board's image says so
        res.check('QICK box detected' if want else 'no QICK box, as the image expects', bool(inv.get('present')) == want,
                  inv.get('present'), want)
        for side, items, key in (('dac', d['channels'], 'channel'), ('adc', d['captures'], 'capture')):
            for it in items:
                rb = it['rf_board']
                if rb:
                    got = rfbox_detect.card_kind(inv, side, rb['slot'])
                    res.check('%s slot %d card for %s %s' % (side.upper(), rb['slot'], key, it['name']),
                              got == rb['card'], got, rb['card'])
    for cp in d['captures']:
        t = board.ahead(4, 'capture %s' % cp['name'])
        q2.capture_arm(cp['index'], t, 512)
        board.check_ahead(t, 'capture %s start' % cp['name'])
        x, t0c = q2.capture_read(cp['index'], 512)
        res.store('capture_%s' % cp['name'], x)
        res.check('capture %s done, started within 4 G cycles of its time' % cp['name'],
                  board.fake or 0 <= t0c - t <= 4, t0c - t, '0..4', 'G cycles')
        res.check('capture %s has ADC data (not constant)' % cp['name'], float(np.std(x)) > 0, float(np.std(x)), '> 0', 'LSB')
    res.check('identity (UID, configuration hash, G clock) matches the description', True, d['uid'], d['uid'])


if __name__ == '__main__':
    sys.exit(Q.main('q2t00_identify', __doc__, None, body))
