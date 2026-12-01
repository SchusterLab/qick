"""Board check of the QICK II player image (make_bd.py --variant standard --sg-b --player):
generator channel 0 driven the old way (a tProc wave word, passed through the player to
axis_sg_b_v1, as in the standard-sgb image) against the same pulse driven by the player.

Run on the board (PYNQ), with this repository's qick installed (the same commit as the
image) and a loopback cable from DAC channel 0 to an ADC readout (default readout 0):

    python3 player_ch0_check.py --bit /path/to/slab_tprocv2_216rfb_standard-sgb-player.bit

It plays, in separate shots, one Gaussian-edged pulse on channel 0
  A  as today: the tProc sends the pulse's wave word at tProc time T0;
  B  through the player: the tProc sends a player "start" command at tProc time T0; the
     player's table holds the same pulse (same frequency, phase, gain, envelope, length
     word for word, taken from A's compiled wave word);
and captures both with the same decimated readout. Then it reports
  - the delay of B against A (cross-correlation of the envelopes);
  - the amplitude ratio B / A and the carrier phase difference where both are on;
  - the player's flags and counters (snapshot).

Expected (from the simulation bench, slab/sim/qick2_player/integ_check.py; not yet seen on
hardware): the same waveform, amplitude ratio 1, phase difference 0 (both paths take the
phase from the generator's sample counter, which restarts at tProc time zero), and B later
than A by a fixed number of generator clocks, printed below as "expected delay" (the
player's command path, its notice and its time offset; the bench measures it). No flags
set; one wave word sent by the player in B, one passed in A.

Nothing here changes the board's clocks; the RF board must be enabled as for any lab image
(rfb_gate_gpio) if one is attached.
"""
import argparse
import sys

import numpy as np

from qick import QickSoc
from qick.asm_v2 import AveragerProgramV2, Waveform
from qick.qick2 import player_drv as drv

# B - A in generator clocks, from the simulation bench (integ_check.py, XING cases: tProc
# port to the first DAC word, start command against a passed wave word)
EXPECTED_DELAY_CLK = 48     # 91.5-92.0 (start) - 43.5-44.4 (wave word), xsim, 3 clock phases


class Shot(AveragerProgramV2):
    """One pulse on channel 0 (A: the wave word; B: a player start command), one readout."""

    def _initialize(self, cfg):
        g, r = cfg["gen_ch"], cfg["ro_ch"]
        self.declare_gen(ch=g, nqz=1)
        self.declare_readout(ch=r, length=cfg["ro_len"])
        self.add_readoutconfig(ch=r, name="ro", freq=cfg["freq"], gen_ch=g)
        self.add_gauss(ch=g, name="env", sigma=cfg["sigma"], length=cfg["length"])
        self.add_pulse(ch=g, name="p", style="arb", envelope="env", freq=cfg["freq"], phase=0,
                       gain=cfg["gain"])
        if cfg["path"] == "B":
            self.add_raw_pulse("cmd", [Waveform(freq=0, phase=0, env=0, gain=0, length=3,
                                                conf=cfg["cmd_conf"], name="cmd")], gen_ch=g)

    def _body(self, cfg):
        g, r = cfg["gen_ch"], cfg["ro_ch"]
        self.send_readoutconfig(ch=r, name="ro", t=0)
        self.pulse(ch=g, name="p" if cfg["path"] == "A" else "cmd", t=cfg["t0"])
        self.trigger(ros=[r], pins=[0], t=cfg["trig"])


class MMIO:
    """pynq MMIO with the read/write(offset, value) interface player_drv expects."""

    def __init__(self, ip):
        self.m = ip.mmio

    def read(self, off):
        return self.m.read(off)

    def write(self, off, v):
        self.m.write(off, int(v) & 0xFFFFFFFF)


def capture(soc, cfg, rounds):
    prog = Shot(soc, reps=1, final_delay=5.0, cfg=cfg)
    iq = np.asarray(prog.acquire_decimated(soc, rounds=rounds, progress=False)[0])
    iq = iq.reshape(-1, iq.shape[-2], 2)[0]           # (samples, I/Q) of the one trigger
    return prog, iq[:, 0] + 1j * iq[:, 1]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bit", required=True, help="the image's .bit (the .hwh beside it)")
    ap.add_argument("--ro", type=int, default=0, help="readout channel with the loopback from DAC 0")
    ap.add_argument("--freq", type=float, default=500.0, help="MHz")
    ap.add_argument("--gain", type=float, default=0.5)
    ap.add_argument("--rounds", type=int, default=100)
    args = ap.parse_args()

    soc = QickSoc(bitfile=args.bit)
    if soc["gens"][0]["type"] != "axis_sg_b_v1":
        sys.exit("generator 0 is %s, not axis_sg_b_v1: not the player image" % soc["gens"][0]["type"])
    player = drv.Player(MMIO(getattr(soc, "axis_qick2_player_v1_0")))
    info = player.info()
    print("player:", info)

    cfg = dict(gen_ch=0, ro_ch=args.ro, freq=args.freq, gain=args.gain, sigma=0.02, length=0.1,
               ro_len=0.5, t0=0.3, trig=0.2, path="A", cmd_conf=0)
    # A: as today
    player.hold(True)                    # the player passes wave words while it is held too
    progA, a = capture(soc, cfg, args.rounds)

    # B: the same wave word's numbers in the player's pulse table, one block, one start
    w = progA.pulses["p"].waveforms[0]
    if not isinstance(w, Waveform):
        w = progA._get_wave(w)
    tb, blk = drv.compile_pulses([dict(t=0, freq=int(w.freq), phase=int(w.phase), gain=int(w.gain),
                                       env=int(w.env), dur=16 * int(w.length))])
    word = drv.cmd_start(blk)
    regs = drv.tproc_wave_regs(word)
    player.load(tb)                      # held while loading
    player.release()
    cfgB = dict(cfg, path="B", cmd_conf=regs["conf"])
    # the start command's word is all in conf (op, block); its data and time fields are 0
    assert all(v == 0 for k, v in regs.items() if k != "conf")
    progB, b = capture(soc, cfgB, args.rounds)
    snap = player.snapshot()
    player.hold(True)

    # compare
    fs = soc["readouts"][args.ro]["f_output"]          # MHz, decimated sample rate
    ea, eb = np.abs(a), np.abs(b)
    xc = np.correlate(eb - eb.mean(), ea - ea.mean(), mode="full")
    lag = int(np.argmax(xc)) - (len(ea) - 1)
    on = ea > 0.5 * ea.max()
    idx = np.nonzero(on)[0]
    idx = idx[(idx + lag >= 0) & (idx + lag < len(b))]
    ratio = np.abs(b[idx + lag]).mean() / np.abs(a[idx]).mean()
    dphi = np.angle(np.sum(b[idx + lag] * np.conj(a[idx])), deg=True)
    print(f"delay B - A: {lag} readout samples = {lag / fs * 1e3:.1f} ns "
          f"(generator clocks: {lag / fs * soc['gens'][0]['f_fabric']:.1f})")
    print(f"amplitude ratio B / A: {ratio:.4f}; carrier phase B - A: {dphi:.2f} deg "
          "(the delay rotates the downconverted phase by 360 f delay unless the readout's own phase "
          "reference also restarts; compare with the expected value below)")
    exp_phase = (-360 * args.freq * lag / fs) % 360
    print(f"expected from the delay alone: {exp_phase:.2f} deg (mod 360)")
    print("player snapshot:", {k: v for k, v in snap.items() if k != "first"}, "first fault:", snap["first"])
    bad = [k for k in ("late", "overlap", "stale", "underrun", "cmd_lost", "slot_late", "wave_lost", "unsupported")
           if snap[k]]
    print("flags set:", bad or "none", "| player wave words:", snap["pulses"], "commands:", snap["cmds"])
    np.savez("player_ch0_check.npz", a=a, b=b, lag=lag, fs=fs)
    print("traces saved to player_ch0_check.npz")


if __name__ == "__main__":
    main()
