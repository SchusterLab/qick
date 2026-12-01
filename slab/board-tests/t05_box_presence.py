#!/usr/bin/env python3
"""T05 RF-board presence and output gate (F1): the lab image sees whether a QICK box RF board is there,
keeps every RF-board control output high-impedance until software enables it, and refuses to enable it
on a bare ZCU216.

rfb_gate_gpio channel 2 bits: 0 present, 1 FANFAILn, 2 OVERTEMPn, 3 outputs enabled
(firmware/projects/slab_tprocv2_216/hdl/rfb_gate.v).

  --expect bare   presence word 0b0000 after load; writing enable (no bypass) leaves bit 3 at 0: the gate
                  refuses without a box. Written back to 0 at the end.
  --expect box    presence word 0b0111 (present, no fan or temperature alarm), outputs not enabled after
                  load. Only with --toggle-gate: enable, read bit 3 = 1, disable, read bit 3 = 0. Enabling
                  drives the RF-board select and SPI lines at their idle levels; on a box that is what the
                  library does before using the RF board anyway.
The presence bypass bit is never set by this script.

Not covered: the card inventory with rfbox={'probe': True} (lab/box-detect), whose library is not in
this branch. See README.

Cabling: none. On a bare ZCU216 keep the ADCIO/DACIO headers unconnected.
"""
import sys

import bt_harness as H

IMAGES = ('r31', 'sgb', 'intclk')


def add_args(p):
    p.add_argument('--expect', choices=['bare', 'box'], required=True, help='what the board is')
    p.add_argument('--toggle-gate', action='store_true', help='box only: enable then disable the gate')


def body(board, args, res):
    board.allow()
    g = board.gate_status()
    res.measure('presence word after load', bin(g['word']))
    res.measure('gate status after load', g)
    res.check('outputs not enabled after load', not g['enabled'], g['enabled'], False)
    if args.expect == 'bare':
        res.check('bare board: presence word 0b0000', g['word'] == 0, bin(g['word']), '0b0')
        try:
            board.gate_control(enable=True, bypass=False)
            g2 = board.gate_status()
        finally:
            board.gate_control(enable=False, bypass=False)
        res.measure('gate status with enable written', g2)
        res.check('bare board: enable without a box is refused', not g2['enabled'], g2['enabled'], False)
        g3 = board.gate_status()
        res.check('gate disabled at the end', not g3['enabled'], g3['enabled'], False)
    else:
        res.check('box: presence word 0b0111', g['word'] == 0b0111, bin(g['word']), '0b111')
        res.check('box: no fan alarm (FANFAILn high)', g['fanfail_n'], g['fanfail_n'], True)
        res.check('box: no temperature alarm (OVERTEMPn high)', g['overtemp_n'], g['overtemp_n'], True)
        if args.toggle_gate:
            try:
                board.gate_control(enable=True, bypass=False)
                g2 = board.gate_status()
            finally:
                board.gate_control(enable=False, bypass=False)
            g3 = board.gate_status()
            res.check('box: gate enables', g2['enabled'], g2['enabled'], True)
            res.check('box: gate disables again', not g3['enabled'], g3['enabled'], False)
        else:
            res.note('gate not toggled (add --toggle-gate)')


def main(argv=None):
    return H.main('t05_box_presence', __doc__, IMAGES, 'r31', add_args, body, argv, box_guard=False)


if __name__ == '__main__':
    sys.exit(main())
