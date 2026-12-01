#!/usr/bin/env python3
"""T11 bias outputs on a QICK box (A21, notes/qick2-bias-realtime.md on lab/qick2-bias): readback of
the 20-bit bias DAC setpoint, today's software update rate, and (with a scope) the output step through
the 1 uF filter capacitor.

  readback   set 0, +vmax, -vmax, vmax/2, 0 V; rfb_get_bias() returns what rfb_set_bias() set, within
             one LSB (19.07 uV). This reads the DAC register, not the connector voltage.
  latency    200 alternating set calls: time per call (estimate 0.1-1 ms with millisecond jitter).
             Pass: median below 5 ms.
  step       (--scope) a step from 0 to --step-v; type the 10-90 % rise time read on the scope. A pure RC
             (53.5 ohm, 1 uF) gives 118 us; the amplifier's current limit may slow large steps (estimate
             10-30 V/ms). Information.
Library-dependent parts of A21 (update-mode setting 0x4e00, hold-at-start, cut frames) need the
lab/qick2-bias library and are skipped when it is absent (README).

Sequence: checks the RF board is present (rfb_gate_gpio), enables the RF-board gate, builds the RF-board
library object on the loaded image (RFQickSoc216V1, no second download), runs the parts, sets the bias
to 0 V and closes the gate again. Building the RF-board object initialises every card as the stock
library does, including the bias DACs (they may go to 0 V).

Cabling: QICK box only. Nothing connected to any bias output except, for --scope, a high-impedance
probe on --bias-ch. Bias outputs drive up to +/-10 V: never connect a device under test. The script
refuses to run without --bias-outputs-free, which states that nothing (no fridge line) is connected to
any of the eight bias outputs. Never on a box whose chips are cold.
"""
import sys
import time

import numpy as np

import bt_harness as H

IMAGES = ('r31', 'sgb', 'intclk')
LSB = 20.0 / 2 ** 20


def add_args(p):
    p.add_argument('--bias-ch', type=int, default=0)
    p.add_argument('--vmax', type=float, default=0.1, help='largest |V| set in readback/latency (default 0.1)')
    p.add_argument('--scope', action='store_true')
    p.add_argument('--step-v', type=float, default=1.0)
    p.add_argument('--bias-outputs-free', action='store_true',
                   help='required: nothing is connected to any bias output (this test drives them)')


def rf_soc(board):
    if board.fake:
        return board.soc.fake_rfb()
    from qick.rfboard import RFQickSoc216V1
    bit, _ = H.find_image_files(board.args.images_dir, board.entry['name'])
    return H.load_soc(bit, cls=RFQickSoc216V1, download=False)


def body(board, args, res):
    board.allow()
    g = board.gate_status()
    res.measure('presence word', bin(g['word']))
    if not g['present']:
        raise H.Skip('no RF board seen on the presence lines: this test needs a QICK box')
    if not args.bias_outputs_free:
        raise H.Abort('this test drives the bias outputs and builds RFQickSoc216V1 (0 V on all eight): give '
                      '--bias-outputs-free only if nothing is connected to any of them')
    if abs(args.vmax) > 1.0 or abs(args.step_v) > 2.0:
        raise H.Abort('refusing |vmax| > 1 V or |step| > 2 V in a test')
    ch = args.bias_ch
    board.gate_control(enable=True)
    try:
        st = board.gate_status()
        res.check('RF-board gate enabled', st['enabled'], st['enabled'], True)
        soc = rf_soc(board)
        board.soc = soc
        board.verify_uid()

        vals = [0.0, args.vmax, -args.vmax, args.vmax / 2, 0.0]
        errs = []
        for v in vals:
            set_v = soc.rfb_set_bias(ch, v)
            got = soc.rfb_get_bias(ch)
            errs.append(abs(got - set_v))
        res.store('readback_err_V', errs)
        res.between('readback equals setpoint (max error)', float(max(errs)), 0.0, 1.01 * LSB, 'V')

        dts = []
        for i in range(200):
            t0 = time.perf_counter()
            soc.rfb_set_bias(ch, args.vmax / 10 if i % 2 else 0.0)
            dts.append(time.perf_counter() - t0)
        dts = np.array(dts) * 1e3
        res.store('set_call_ms', dts)
        res.measure('set call p99', float(np.percentile(dts, 99)), 'ms')
        res.between('set call median', float(np.median(dts)), 0.0, 5.0, 'ms')

        if args.scope:
            board.prompt('High-impedance scope probe on bias output %d, trigger on a rising edge near %.2f V.'
                         % (ch, args.step_v / 2))
            soc.rfb_set_bias(ch, 0.0)
            time.sleep(0.01)
            soc.rfb_set_bias(ch, args.step_v)
            rise = board.ask_number('10-90 %% rise time of the step to %.2f V, us' % args.step_v)
            if rise is not None:
                res.measure('step rise time 10-90 %', rise, 'us')
                res.check('rise time near the RC value 118 us (estimate)', 80 <= rise <= 200, rise, [80, 200], 'us',
                          required=False)
        try:
            from qick.drivers.hardware import BiasDAC11001
            has_lab = hasattr(BiasDAC11001, 'CONFIG1_KNOWN')
        except Exception:
            has_lab = False
        res.measure('lab/qick2-bias library present', has_lab)
        if not has_lab:
            res.note('update-mode, hold-at-start and cut-frame checks skipped: they need the lab/qick2-bias library')
    finally:
        try:
            board.soc.rfb_set_bias(ch, 0.0)
        except Exception:
            pass
        board.gate_control(enable=False)
    end = board.gate_status()
    res.check('gate closed at the end', not end['enabled'], end['enabled'], False)


def main(argv=None):
    return H.main('t11_bias', __doc__, IMAGES, 'r31', add_args, body, argv)


if __name__ == '__main__':
    sys.exit(main())
