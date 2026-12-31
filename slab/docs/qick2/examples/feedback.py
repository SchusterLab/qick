"""Compile feedback.c, give the players their tables and the readout its template, and run it in the emulator."""
import os
import subprocess

from common import CACHE, Q2, image

from qick.qick2 import player_drv as drv
from qick.qick2 import top_emu

HERE = os.path.dirname(os.path.abspath(__file__))


def main(states=(1, 0, 0, 1)):
    d, desc = image()
    out = os.path.join(CACHE, "feedback")
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), out, os.path.join(HERE, "feedback.c"), str(desc["conductor"]["memory_kb"]), "-I" + d],
                   check=True, stderr=subprocess.DEVNULL)
    program = [int(x, 16) for x in open(out + ".hex").read().split()]

    emu = top_emu.Q2Emu(desc)
    cfg = drv.default_cfg()
    fs = desc["clocks"]["dac_fs_MSps"]
    word = lambda f: round(f / fs * 2 ** 32)                                         # noqa: E731
    emu.tables("readout.tone", (cfg, drv.compile_pulses([dict(t=0, freq=word(750.1), gain=2000, env=0, dur=16 * 900)], cfg, length=900)[0]))
    emu.tables("qubit.drive", (cfg, drv.compile_pulses([dict(t=0, freq=word(3563.6), gain=5000, env=0, dur=16 * 80)], cfg, length=80)[0]))
    emu.template("ro0", 0, pinc=4 * word(750.1) % 2 ** 32, nm1=8 * 414 - 1, thr=0)    # 414 readout clocks = 1.5 us; the bit is I >= 0
    windows = iter(states)
    emu.measure_with(lambda w: next(windows))                                      # the "qubit": the bit of each window
    r = emu.run_conductor(program, until=40000)

    t0 = r.marks[0]
    offset = desc["timing"]["player_time_offset"]
    drive = r.tones["qubit.drive"]
    pulses = [e.t + drive.t0 - offset - t0 for e in drive.pulses]
    late = any(any(f.values()) for f in r.flags.values())
    print("bits", r.marks[1:-1], "-> pi pulses at", pulses, "cycles; flags:", late)
    return r.marks[1:-1], pulses, late


if __name__ == "__main__":
    main()
