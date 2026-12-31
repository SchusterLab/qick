"""The player by itself: a random gate sequence with a pulse every 16 cycles, a counted loop, and a branch on a result bit.

A player owns its DAC tone's schedule: pulses (what), blocks (when), and what comes after each block. Nothing else runs while it plays."""
import random

from common import image

from qick.qick2 import player_drv as drv
from qick.qick2 import top_emu
from qick.qick2.player_emu import Cmd, Fixed, Inp, Lookup, Loop, Player, Stop, Tables

TURN = 1 << 32                     # phases and frequencies are fractions of a turn, 32 bits
WIDTH = 16                         # cycles per gate: 29 ns at 552.96 MHz


def gates(n=1000, seed=1):
    """n random gates of four in one block: 1000 schedule entries, 4 pulses."""
    _, desc = image()
    fs = desc["clocks"]["dac_fs_MSps"]
    tb = Tables(drv.default_cfg())
    f = round(3563.6 / fs * TURN)
    four = [tb.pulse(freq=f, phase=p, gain=g, env=0, dur=16 * WIDTH) for g in (4000, 8000) for p in (0, TURN // 4)]
    order = random.Random(seed).choices(four, k=n)
    block = tb.block([(p, i * WIDTH) for i, p in enumerate(order)], length=n * WIDTH)
    emu = top_emu.Q2Emu(desc)
    emu.tables("qubit.drive", (tb.cfg, tb))
    start = 3000
    emu.ps_push(1000, desc["tones"][5]["index"], drv.cmd_start_at(block, start + desc["timing"]["player_time_offset"]))
    r = emu.run_conductor([0x0000006F], until=start + n * WIDTH + 500)               # a conductor that does nothing ("j .")
    played = r.tones["qubit.drive"].pulses
    assert [e.gain for e in played] == [tb.pulses[p].gain for p in order] and not any(r.flags["qubit.drive"].values())
    return len(played), played[1].t - played[0].t


def loop_and_branch(bit):
    """Block 0 plays five times (a counted loop), block 1 is empty and ends in a decision on result bit 0: 1 leads to block 2, 0 stops."""
    tb = Tables(drv.default_cfg())
    a, b = tb.pulse(gain=1000, dur=64), tb.pulse(gain=2000, dur=64)
    tb.block([(a, 0)], length=20, next=Loop(lvl=0, count=5, body=0, exit=1))
    tb.block([], length=200, next=Lookup((0,), (None, 2)))                           # targets for bit 0 = 0 and 1; None: stop
    tb.block([(b, 0)], length=20, next=Stop())
    r = Player(tb).run(600, {0: Inp(cmds=[Cmd.start(0)]), 200: Inp(bus=[(0, bit)])})
    return [e.gain for e in r.pulses]


def main():
    n, gap = gates()
    print("%d gates, one every %d cycles, no flag" % (n, gap))
    one, zero = loop_and_branch(1), loop_and_branch(0)
    print("bit = 1:", one, " bit = 0:", zero)
    return n, gap, one, zero


if __name__ == "__main__":
    main()
