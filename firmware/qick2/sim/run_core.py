"""End-to-end simulation of a generated q2_core, bit-exact against the models.

    python3 run_core.py CONFIG WORKDIR

Generates the design from CONFIG (firmware/qick2/q2cfg), then simulates its q2_core (all the
QICK II fabric; the top adds only pins, the block-design shell and clock buffers) in xsim
with tb_q2core.sv, everything through the AXI-Lite window as the PS would do it:

  1. system registers: ID, configuration hash, UID, G clock, an unmapped region;
  2. per tone: the player's tables (built with qick.qick2.player_drv) and the generator's
     envelope (random), loaded through the player's and generator's registers and the
     envelope port; time zero through q2_sys;
  3. case "overlap": every tone of a channel started at the same time through the command
     port (startAt), so a drive pulse and a readout pulse play at once on one DAC;
  4. case "clip": the same at full gain, so the sum leaves full scale: the DAC word must
     saturate and the channel's clip flag must be set (it was clear after case 3);
  5. a raw capture armed for a time inside case 4, read back, against the ADC words the
     bench fed in (T0 must be the first R clock at or after START); a second capture armed for
     a time already past (its "late" bit); with q2_rawcap a capture longer than one page, read
     on pages 0 and 1; at the end a capture with an odd START (T0 = START + 1);
  6. with an averager (readouts[].averager): the readout's trace and decision events against
     the readout model, EVD (decision event to first trace sample) measured, then a conductor
     program (sw/s3_avg.c) sweeping the readout pulse's gain over NROWS rows, round robin,
     with a feedback round around each sweep, and PS windows that are late, overlapping,
     beyond the rows and ignored; every row header, entry and counter against avg_model.py,
     the result words against the readout model (averaged windows must not write their bit:
     Q2_RESMASK_NEG=1 removes the collector's mask, and this check must then fail);
  7. with an averager, case "sweep": the conductor runs sw/s3_sweep.c twice from its parameter
     block (rows of drive length, then rows of delay before the readout; shots x reps round
     robin): every drive pulse's gain and length and every readout's start against the plan
     (qick.qick2.sweep.plan) on the logged arrivals, the DAC words bit-exact against the player
     emulator and generator model, the averager's counters, headers and entries against
     avg_model.py fed with the readout model's trace, the shot count in MARK.

Expected DAC words: for each tone, the player emulator (qick.qick2.player_emu) run on the
command arrival times the bench logged gives pulse records, and the generator's bit model
(slab/sim/qick2_generator/numerics.cand_rtl_output) their samples; the tones of a channel
are summed and saturated to 16 bits (q2_sum). The DAC words must equal them sample for
sample at one constant offset (the pipeline latency, reported). The player's flags and
counts are read back and compared with the emulator's.
"""
import copy
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import types

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
Q2 = os.path.normpath(os.path.join(HERE, ".."))
REPO = os.path.normpath(os.path.join(Q2, "..", ".."))
sys.path.insert(0, Q2)
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
import numerics as gm  # noqa: E402
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_readout"))
import ro_model as rm  # noqa: E402
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_avgcap"))
import avg_model as am  # noqa: E402
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_mtone"))
import mtone_model as mtm  # noqa: E402
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_mtbl"))
import mtbl_model as mbl  # noqa: E402
from q2cfg import schema, gen  # noqa: E402
from qick.qick2 import player_drv as drv  # noqa: E402
from qick.qick2.player_emu import Fixed, Inp, Lookup, Player, Slot, Tables  # noqa: E402
from qick.qick2 import stream as sm  # noqa: E402
from qick.qick2 import follow as fom  # noqa: E402

VSH = os.environ.get("VIVADO_SHELL", "/opt/xilinx/vivado-shell")
L, NENV = 16, 9
P_OUT = 15                   # the player's (qick2_player P_OUT); SLIM_CLOCKS less with [player] slim (main)
CAP_LEN = 64
CAP_PAGE = 4096              # q2_rawcap words per page (PAGE register)
CAP_ODD = 20001              # the odd-START capture after the time-jump phase (system time)
UID = 0x1234ABCD
SYS_ID = 0x51325450


MT_TABS = {}                 # tone index -> mtone_model.Table of a multi-tone block (written by main)
MT_BL = {}                   # tone index -> envelope address bits, for band-limited blocks (q2_mtbl)
MT_SWEEP = {}                # tone index -> the Table during case "sweep" (its readout set written by the library)
DESC = {}                    # the image description (written by main)


def is_raw(c, k):
    return c["captures"][k].get("type") == "q2_rawcap"


# ramps ([player] chirp): a chirp, a gain ramp and both together, with every ramp end. frate is 48 bits
# (16 fractional) per sample, grate signed 32 bits (16 fractional) per sample
CH_FRATE = 0x0003_1234_5678          # +0.012 of the sample rate over 64 samples (about 4 x fb's step)
CH_GRATE = (-(150 << 16) - 0x1234) % (1 << 32)   # -150.07 gain LSB per sample (a signed 32-bit word)
CH_GRATE_UP = (400 << 16) + 0x0ABC   # +400.04 per sample: from gain 1000 past full scale (saturates)


def tone_program(k, big, ramps=False):
    """Tables of tone k: tone 0 the drive-like program of the player bench (four pulses, a
    virtual Z, the first gain from slot 0); other tones one long readout-like pulse that
    overlaps them. big: gains near full scale. ramps (a tone with [player] chirp): the second
    pulse is a chirp with rampEnd toFrameStart (the fourth pulse, on the same frame, and the next
    repetition follow it), the fourth a falling chirp with a falling gain ramp (coherent); the
    readout-like pulse a coherent chirp with a rising gain ramp (saturating in the clip case).
    (toFrame is left out: its frame step depends on absolute time, and the bench's player model
    runs from t0; the player bench, slab/sim/qick2_player/chirp_check.py, covers it.)"""
    cfg = drv.default_cfg()
    fa, fb, fd = 0x0A3D70A4, 0x147AE148, 0x2E147AE1
    g = 32000 if big else 1
    rk = (lambda **kw: kw) if ramps else (lambda **kw: {})
    if k == 0:
        return cfg, drv.compile_pulses([
            dict(t=0, freq=fa, gain=Slot(0), env=0, dur=16),
            dict(t=1, freq=fb, gain=min(32000, 9000 * g), env=1, dur=32, **rk(frate=CH_FRATE, rampEnd="toFrameStart")),
            dict(t=3, freq=fa, gain=min(32000, 8000 * g), env=4, dur=16, frame=1, inc=1 << 30, when="before"),
            dict(t=4, freq=fd, phase=0x40000000, gain=min(32000, 7000 * g), env=5, dur=48,
                 **rk(frate=(-CH_FRATE) % (1 << 48), grate=CH_GRATE)),
        ], cfg, reps=2, length=8)
    f = (0x3B000000 + 0x01234567 * k) & 0xFFFFFFFF
    return cfg, drv.compile_pulses([dict(t=1, freq=f, phase=0x1000 * k, gain=min(32000, 8000 * g), env=0, dur=8 * L,
                                         **rk(frate=CH_FRATE >> 2, grate=CH_GRATE_UP if big else CH_GRATE_UP >> 4))],
                                   cfg, reps=1, length=10)


RO_F = 0x0A000000            # readout tone, frequency word per DAC sample (374.4 MHz at 9584.64 MS/s)
RO_DUR = 64                  # G clocks
RO_ENV = 16000
RO_PHASE = 0                  # loopback: the pulse returns at 45 deg with the DAC latency 54 (it turns 90 deg per 2 G of latency; 52 needed pi)
RO_BASE = 125000
S3_GAIN = [20000, 0, 20000, 20000, 0, 0, 20000, 0]   # sw/s3_reset.c GAIN[] (defaults)
RO_THR = 14_000_000           # half the I of a gain-20000 pulse (2.83e7): the bit follows the gain


def ro_tone_program():
    cfg = drv.default_cfg()
    return cfg, drv.compile_pulses([dict(t=0, freq=RO_F, gain=Slot(0), env=0, dur=RO_DUR * L)], cfg, reps=1,
                                   length=RO_DUR + 8)


def ro_word(tpl, T, sub, tag):
    """readout window command (q2_ro): data = tag << 16 | sub, T = system time, idx = template"""
    return ((tag & 0xFFFF) << 16) | (sub & 3) | ((T & ((1 << 48) - 1)) << 32) | (tpl << 152) | (1 << 164) | (1 << 167)


def ro_template(v, base, idx, pinc, phase, nm1, wen=0, waddr=0, thr=0, trace=0):
    v.w(base + 0x10, idx)
    v.w(base + 0x14, pinc)
    v.w(base + 0x18, phase)
    v.w(base + 0x1C, nm1)
    v.w(base + 0x20, (waddr & 0xFFFF) | (wen << 16) | (trace << 17))
    v.w(base + 0x24, thr & 0xFFFFFFFF)
    v.w(base + 0x28, (thr >> 32) & 0xFFFF)
    v.w(base + 0x2C, 1)
    v.p(base + 0x04, 10, 0)
    return dict(pinc=pinc & 0xFFFFFFFF, phase=phase & 0xFFFFFFFF, nm1=nm1, wen=wen, waddr=waddr,
                thr=thr & ((1 << 48) - 1), trace=trace)


def ro_read_results(v, base, n):
    for _ in range(n):
        for off in range(0x40, 0x5C, 4):
            v.r(base + off)
        v.w(base + 0x00, 1)


class Vec:
    def __init__(self):
        self.lines = []

    def w(self, a, v):
        self.lines.append(f"w {a:x} {v & 0xFFFFFFFF:x}")

    def r(self, a):
        self.lines.append(f"r {a:x}")

    def p(self, a, bit, val):
        self.lines.append(f"p {a:x} {bit} {val}")

    def mark(self, s):
        self.lines.append(f"mark {s}")

    def g(self, t):
        self.lines.append(f"g {t}")

    def n(self, k):
        self.lines.append(f"n {k}")

    def a(self, k):
        self.lines.append(f"a {k}")


FRAMES_ON = False                                        # [player] frames: every table load is for that player


def table_ops(tb, **kw):
    return drv.load_ops(tb, ledger=FRAMES_ON, **kw)


def main():
    global RO_BASE
    cfgpath, work = sys.argv[1], os.path.abspath(sys.argv[2])
    c, _ = schema.normalize(schema.load(cfgpath))
    # generator pipeline options delay the loopback by gen_pipe_clocks G (16 RO_F of phase per G):
    # turn the readout template with it so that the bits still follow the gains
    global RO_PHASE
    RO_PHASE = (RO_PHASE - 16 * RO_F * (schema.gen_pipe_clocks(c) + schema.gen_ramp_clocks(c))) & 0xFFFFFFFF
    gdir = os.path.join(work, "gen")
    out = gen.generate(c, gdir, uid=UID)
    P, desc = out["plan"], out["desc"]
    global P_OUT
    P_OUT = 15 - (schema.SLIM_CLOCKS if schema.player_slim(c) else 0)
    global FRAMES_ON
    FRAMES_ON = schema.player_frames(c)
    # the fixed times below hold for two tones; each further one adds a table load over the bus and its commands
    global ST_START
    more = max(0, len(P["tones"]) - 2)
    ST_START += 30000 * more
    FRM.update(period=FRM["period"] + 2200 * more, lead=FRM["lead"] + 2200 * more)
    DESC.clear()
    DESC.update(desc)
    global RO_QD
    RO_QD = P["readouts"][0]["qd"] if P["readouts"] else 4     # readout window queue (window_queue)
    n = c["name"].replace("-", "_")
    if os.environ.get("Q2_RESMASK_NEG"):
        # negative run: the result collector without its mask (every window writes its bit, as
        # before 2026-12-04); the averaging case's result-word check must fail
        cf = os.path.join(gdir, f"q2_core_{n}.sv")
        txt = open(cf).read()
        assert "_tag[15] || ro0_tag[14])" in txt
        open(cf, "w").write(txt.replace("(ro0_rbv && (ro0_tag[15] || ro0_tag[14]))", "(ro0_rbv)"))
    reg = {r["name"]: (r["region"] << 16) for r in P["regions"]}
    tones = P["tones"]
    NT = len(tones)
    rng = np.random.default_rng(7)
    # readout tones (with readouts) get a constant envelope as long as the readout pulse
    nenv = [RO_DUR if (P["readouts"] and t["k"] != 0) else NENV for t in tones]
    envs = [rng.integers(-23170, 23171, (ne + 4, L, 2), dtype=np.int64) for ne in nenv]
    for e, ne in zip(envs, nenv):
        e[ne:] = 0
    # envelopes for the clip case: near full scale (the generator's envelope range)
    v = Vec()
    v.mark("sys")
    for off in (0x00, 0x04, 0x08, 0x0C, 0x24):
        v.r(reg["sys"] + off)
    v.r(0xFF0000)                       # unmapped region
    v.r(reg["cmd"] + 0x28)
    v.r(reg["player0"] + drv.INFO)
    v.work = work
    os.makedirs(work, exist_ok=True)
    progs = {}
    for case in ("overlap", "clip", "cond"):
        progs[case] = [tone_program(t["k"] if t["k"] == 0 else 1 + t["index"], case == "clip", t["ramps"]) for t in tones]
    if P["readouts"]:
        # readout cases: tone 0 the drive program, the other tones one readout pulse (gain from
        # slot 0) with a constant envelope, so the looped-back pulse gives a steady I + jQ
        for case in ("ro", "loop"):
            progs[case] = [tone_program(0, False) if t["k"] == 0 else ro_tone_program() for t in tones]
        for t in tones:
            if t["k"] != 0:
                envs[t["index"]][:RO_DUR, :, 0] = RO_ENV
                envs[t["index"]][:RO_DUR, :, 1] = 0
    # load: per tone, envelope then tables of the first case; the second case's tables are
    # loaded after the first case has played
    for t in tones:
        i = t["index"]
        v.mark(f"env{i}")
        v.w(reg[f"gen{i}"] + 0x00, 0)
        v.w(reg[f"gen{i}"] + 0x04, 1)
        for a in range(nenv[i]):
            for j in range(L):
                e = envs[i]
                v.w(reg[f"env{i}"], ((int(e[a, j, 1]) & 0xFFFF) << 16) | (int(e[a, j, 0]) & 0xFFFF))
        v.w(reg[f"gen{i}"] + 0x04, 0)
        if t["multi"]:
            # multi-tone block: a random tone table (every set), written through the same stream
            # from sample address 16 x env_words (q2_mtone, description multi.table_base)
            nt, ns = t["multi"]["count"], t["multi"]["sets"]
            tab = mtm.Table(nt, ns)
            for s_ in range(ns):
                for k_ in range(nt):
                    tab.pinc[s_][k_] = int(rng.integers(0, 1 << 32))
                    tab.phase[s_][k_] = int(rng.integers(0, 1 << 32))
                    tab.gain[s_][k_] = int(rng.integers(-32768, 32768))
            if P["readouts"]:
                # the readout pulse's set (RO_F mod sets): tone 0 is the readout tone at RO_F, phase
                # 0, full gain; the others are silent, so the looped-back pulse is the single-tone one
                s_ = RO_F % ns
                for k_ in range(nt):
                    tab.pinc[s_][k_], tab.phase[s_][k_], tab.gain[s_][k_] = RO_F, 0, (32767 if k_ == 0 else 0)
            MT_TABS[i] = tab
            if t["multi"]["band"] == "limited":
                MT_BL[i] = t["env_log2"]
            v.mark(f"mtab{i}")
            base = desc["tones"][i]["multi"]["table_base"]
            for w0, vals in tab.words():
                v.w(reg[f"gen{i}"] + 0x00, base + w0)
                v.w(reg[f"gen{i}"] + 0x04, 1)
                for val in vals:
                    v.w(reg[f"env{i}"], val)
                v.w(reg[f"gen{i}"] + 0x04, 0)
    TZ_WAIT = 400

    def load_tables(case):
        for t in tones:
            i = t["index"]
            cfg, (tb, b) = progs[case][i]
            v.mark(f"tables{i}_{case}")
            v.w(reg[f"player{i}"] + drv.CTRL, 1)
            for kind, off, val in table_ops(tb):
                if kind == "w":
                    v.w(reg[f"player{i}"] + off, val)
                else:
                    v.p(reg[f"player{i}"] + drv.STATUS, 0, 0)
            v.w(reg[f"player{i}"] + drv.CTRL, 0)

    pushed = {t["index"]: [] for t in tones}
    pushed_ro = {r["target"]: [] for r in P["readouts"]}

    def push(i, word):
        for k in range(6):
            v.w(reg["cmd"] + 4 * k, (word >> (32 * k)) & 0xFFFFFFFF)
        v.w(reg["cmd"] + 0x18, i)
        v.w(reg["cmd"] + 0x1C, 1)
        (pushed if i in pushed else pushed_ro)[i].append(word)

    load_tables("overlap")
    v.mark("timezero")
    v.w(reg["sys"] + 0x10, 1)
    v.g(TZ_WAIT)
    starts = {}
    T_CAP = None
    for case, tg in (("overlap", 2000), ("clip", 12000 + 12000 * NT)):
        if case == "clip":
            load_tables("clip")
        v.g(tg)
        v.mark(f"cmds_{case}")
        # player time (system time + T_OFF): well ahead, also of the last push when there are many tones
        T = tg + 2500 + 600 * max(0, NT - 3) + 20
        starts[case] = T
        for t in tones:
            i = t["index"]
            cfg, (tb, b) = progs[case][i]
            if t["k"] == 0:
                push(i, drv.cmd_slot(0, 20000 if case == "overlap" else 32000))
            push(i, drv.cmd_start_at(b, T))
        if case == "clip":
            # a capture over the clip case's pulses (system time = player time - T_OFF)
            T_CAP = T - 20 - 16
            for k in range(len(c["captures"])):
                v.w(reg[f"cap{k}"] + 0x04, T_CAP)
                v.w(reg[f"cap{k}"] + 0x08, 0)
                v.w(reg[f"cap{k}"] + 0x0C, (CAP_PAGE + CAP_LEN if is_raw(c, k) else CAP_LEN) - 1)
                v.w(reg[f"cap{k}"] + 0x00, 1)
                v.r(reg[f"cap{k}"] + 0x10)
        v.p(reg["cmd"] + 0x20, 2, 1)             # every word has left for its player
        v.g(T + 300)
        v.mark(f"done_{case}")
        v.r(reg["sys"] + 0x20)                   # clip flags
        v.r(reg["cmd"] + 0x20)
        v.r(reg["cmd"] + 0x24)
        for t in tones:
            i = t["index"]
            v.w(reg[f"player{i}"] + drv.SNAP, 1)
            v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
            for off in (drv.FLAGS, drv.NPULSE, drv.NCMD):
                v.r(reg[f"player{i}"] + off)
        if case == "overlap":
            v.w(reg["sys"] + 0x10, 2)                # clear the sticky flags
            v.n(20)
            v.r(reg["sys"] + 0x20)
    for k in range(len(c["captures"])):
        v.mark(f"cap{k}")
        v.p(reg[f"cap{k}"] + 0x10, 2, 1)
        for off in (0x10, 0x18, 0x1C):
            v.r(reg[f"cap{k}"] + off)
        for a in range(CAP_LEN * 4):
            v.r(reg[f"cap{k}_data"] + 4 * a)
        if is_raw(c, k):
            v.r(reg[f"cap{k}"] + 0x14)                 # INFO
            v.w(reg[f"cap{k}"] + 0x20, 1)              # PAGE 1: words 4096 ..
            v.r(reg[f"cap{k}"] + 0x20)
            for a in range(CAP_LEN * 4):
                v.r(reg[f"cap{k}_data"] + 4 * a)
            v.w(reg[f"cap{k}"] + 0x20, 0)
        # armed for a time already past: starts at once, "late"
        v.w(reg[f"cap{k}"] + 0x04, 5)
        v.w(reg[f"cap{k}"] + 0x0C, 3)
        v.w(reg[f"cap{k}"] + 0x00, 1)
        v.p(reg[f"cap{k}"] + 0x10, 2, 1)
        v.r(reg[f"cap{k}"] + 0x10)
    # Q2_CASES=loop,ro,...: only these cases after the players' own (a long run can be split and its parts run side
    # by side; "sweep" needs "avg", "race" brings "ro" along, whose templates it uses, "cstream" and "frames" bring "stream")
    cases = [x for x in os.environ.get("Q2_CASES", "").split(",") if x]
    known = ("stream", "ro", "cond", "loop", "avg", "sweep", "cstream", "frames", "bits", "follow", "trig", "race")
    if set(cases) - set(known) or ("sweep" in cases and "avg" not in cases):
        sys.exit(f"Q2_CASES: {cases}; known: {', '.join(known)} (sweep needs avg)")
    if cases:
        print(f"PARTIAL RUN, cases {', '.join(cases)}")
        # the clip case leaves its sticky flag, which the readout case clears in a full run
        v.w(reg["sys"] + 0x10, 2)
        v.n(20)
    on = lambda *k: not cases or bool(set(k) & set(cases))   # noqa: E731
    strm = None
    if schema.player_stream(c) and not os.environ.get("Q2_FOLLOW") and on("stream", "cstream", "frames"):
        strm = stream_phase(P, v, reg, push)
        # the readout phase's fixed times come after it, and after its own loads (about 14000 more per tone beyond two)
        RO_BASE += 40000 + 35000 * max(0, len(P["tones"]) - 2)
    else:
        RO_BASE += 15000 * max(0, len(P["tones"]) - 2)
    only = bool(os.environ.get("Q2_FOLLOW"))                # only the feedback case after the players' own
    short = only or bool(os.environ.get("Q2_SHORT"))              # only the streaming, frames and bits cases after the players' own
    ro = None
    if P["readouts"] and not short and on("ro", "race"):
        ro = ro_phase(c, P, v, reg, load_tables, progs, push, envs)
    cond = None
    if c.get("conductor") and not short and on("cond"):
        cond = cond_phase(c, v, reg, load_tables, progs)
    loop = None
    if c.get("conductor") and P["readouts"] and not short and on("loop"):
        loop = loop_phase(c, P, v, reg, load_tables, progs, gdir)
    avg = None
    if c.get("conductor") and P["readouts"] and P["readouts"][0].get("avg") and not short and on("avg"):
        avg = avg_phase(c, P, v, reg, progs, push, gdir, None if loop else load_tables)
    swp = None
    if avg is not None and on("sweep"):
        swp = sweep_phase(c, P, v, reg, load_tables, progs, gdir)
    cst = None
    if schema.cond_stream(c) and not only and on("cstream"):
        cst = cstream_phase(c, P, v, reg, gdir, strm)
    frm = None
    if schema.player_frames(c) and strm is not None and not only and on("frames"):
        frm = frames_phase(c, P, v, reg, gdir, strm)
    btp = None
    if schema.player_bits(c) and c.get("conductor") and not only and on("bits"):
        btp = bits_phase(c, P, v, reg, gdir)
    fol = None
    if schema.follow_loops(c) and on("follow"):
        fol = follow_phase(c, P, v, reg)
    trg = None
    if P["triggers"] and on("trig"):
        trg = trig_phase(c, P, v, reg, gdir, len(pushed[0]))
    if strm is not None:
        with open(os.path.join(v.work, "smem.hex"), "w") as f:
            for b, d in strm["img"].items():
                d += bytes(-len(d) % 32)
                f.write("@%x\n" % (b * 32) + "\n".join(d[j:j + 32][::-1].hex() for j in range(0, len(d), 32)) + "\n")
    tzj = None
    if P["readouts"] and not short and on("race"):
        tzj = tz_phase(P, v, reg, push)
    for k in range(len(c["captures"]) if tzj is not None else 0):
        # a capture with an odd START, after the time jumps (time is near 4000 here; without a
        # readout there is no time-jump phase and the time is unknown here: no odd-START case)
        v.mark(f"capodd{k}_arm")
        v.w(reg[f"cap{k}"] + 0x04, CAP_ODD)
        v.w(reg[f"cap{k}"] + 0x08, 0)
        v.w(reg[f"cap{k}"] + 0x0C, 7)
        v.w(reg[f"cap{k}"] + 0x00, 1)
        v.g(CAP_ODD + 100)
        v.mark(f"capodd{k}")
        v.p(reg[f"cap{k}"] + 0x10, 2, 1)
        for off in (0x10, 0x18, 0x1C):
            v.r(reg[f"cap{k}"] + off)
        for a in range(8 * 4):
            v.r(reg[f"cap{k}_data"] + 4 * a)
    v.mark("end")

    # ---------------------------------------------------------------- bench files, simulation
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "vec.txt"), "w") as f:
        f.write("\n".join(v.lines) + "\n")
    nd, na = len(P["dac_blocks"]), len(P["adc_blocks"])
    conv = "".join(f", .dac{d}_tdata(dac[{k}])" for k, d in enumerate(P["dac_blocks"]))
    conv += "".join(f", .adc{a}_tdata(adc[{k}])" for k, a in enumerate(P["adc_blocks"]))
    if schema.tile_sync(c):      # the clock tree is not in q2_core: running from the start
        conv += ", .clk_ok(aresetn), .blk_rstn(aresetn), .clk_status(16'h011F), .clk_rst_req()"
    probes = []
    if strm is not None:
        conv += (", .mclk(mclk), .mresetn(mresetn), .mcalib(mcalib), .str_araddr(str_araddr), .str_arvalid(str_arvalid), "
                 ".str_arready(str_arready), .str_rdata(str_rdata), .str_rresp(str_rresp), .str_rlast(str_rlast), .str_rvalid(str_rvalid)")
        shutil.copy(os.path.join(HERE, "stream_mem.sv"), work)
    new_ops = bool((c.get("player") or {}).get("frames") or (c.get("player") or {}).get("bits"))
    for t in tones:
        i = t["index"]
        pl, gg = f"u_core.u_player{i}", f"u_core.u_gen{i}.sg_b_top_i"
        probes.append(
            f"always @(posedge gclk) begin "
            f"if ({pl}.m_wave_axis_tvalid) $fdisplay(fo, \"push {i} %0d\", {pl}.t_now); "
            f"if ({gg}.fifo_rd_en) $fdisplay(fo, \"issue {i} %0d\", {gg}.tcnt + 16); "
            # a command arrived (with [player] frames or bits: every op, but not the readouts' bit writes)
            + (f"if (arrv{i}) " if new_ops else
               f"if ({pl}.cmd_valid || {pl}.tslot_valid || {pl}.slot_we != 0 || {pl}.frame_we != 0 || {pl}.bus_we != 0) ") +
            f"$fdisplay(fo, \"arr {i} %0d\", {pl}.t_now); end")
        if new_ops:
            probes.append(f"logic arrv{i} = 1'b0; always @(posedge gclk) arrv{i} <= {pl}.c1.v;")
        if schema.follow_loops(c):                          # slot writes of the feedback loops, in the player's time
            probes.append(f"always @(posedge gclk) if ({pl}.slot_we != 0 && !arrv{i}) $fdisplay(fo, \"fsw {i} %0d %0d %0d\", {pl}.t_now, {pl}.slot_we, $signed({pl}.dat));")
        if (c.get("player") or {}).get("bits"):             # result bits written at a player, in its time
            probes.append(f"always @(posedge gclk) if ({pl}.bus_we != 0) $fdisplay(fo, \"bw {i} %0d %0d %0d\", {pl}.t_now, {pl}.bus_we, {pl}.bus_wdata);")
        # time zero at the generator: every edge of its "time leaves zero" toggle, and (generator
        # option TZ_FLAG) every cycle where the flag it uses differs from t_now == 0
        probes.append(
            f"logic tzp{i} = 0; always @(posedge gclk) begin tzp{i} <= {gg}.tz_tog; "
            f"if ({gg}.tz_tog !== tzp{i}) $fdisplay(fo, \"tzedge {i} %0d\", u_core.u_sys.t_now); end")
        if getattr(gen, "generator_tz_flag_option", lambda: False)():
            probes.append(
                f"always @(posedge gclk) if (u_core.u_sys.g_ready && ({gg}.t_zero !== ({gg}.t_time_abs_i == 48'd0))) "
                f"$fdisplay(fo, \"tzmis {i} %0d %b\", {gg}.t_time_abs_i, {gg}.t_zero);")
        # player rule (lab/qick2-player-build ff94b176): a block-table write in cycle w is seen by a
        # start command of that block in cycle w or later. The bench keeps a shadow of the block
        # table (every bt_we write), takes the entry each start should read (a write in the
        # start's own cycle included), and compares it with the word the player took (wq_r, valid
        # with cw2_v: 3 cycles after the start at the port, 4 with [player] slim, which reads the table
        # from the registered command; a word with X bits counts as wrong).
        # Starts next to a write are logged
        # (tblnear, with kind same / before) to show the cases were exercised.
        ip = f"{pl}.player"
        lag = 4 if schema.player_slim(c) else 3
        # the entry as the start queue has it; the stream fields (STREAM = 1) are beside the word
        ent = f"{{{ip}.wstx[{ip}.cw2_slot], {ip}.wq_r}}" if schema.player_stream(c) else f"{ip}.wq_r"
        probes.append(f"initial $display(\"player {i} PIPE %0d\", {ip}.PIPE);")
        probes.append(
            f"logic [$bits({ip}.bt_data)-1:0] bsh{i} [0:(1<<$bits({ip}.bt_addr))-1]; "
            f"logic [$bits({ip}.bt_data)-1:0] bex{i}_1, bex{i}_2, bex{i}_3, bex{i}_4; logic [3:0] bev{i} = 0; "
            f"logic bw{i}_v = 0; logic [$bits({ip}.bt_addr)-1:0] bw{i}_a; "
            f"always @(posedge gclk) begin "
            f"bw{i}_v <= {ip}.bt_we; bw{i}_a <= {ip}.bt_addr; "
            f"if ({ip}.bt_we) bsh{i}[{ip}.bt_addr] <= {ip}.bt_data; "
            f"bex{i}_1 <= ({ip}.bt_we && {ip}.bt_addr == {ip}.cmd_blk) ? {ip}.bt_data : bsh{i}[{ip}.cmd_blk]; "
            f"bex{i}_2 <= bex{i}_1; bex{i}_3 <= bex{i}_2; bex{i}_4 <= bex{i}_3; bev{i} <= {{bev{i}[2:0], {ip}.cmd_valid}}; "
            f"if ({ip}.cmd_valid && {ip}.bt_we && {ip}.bt_addr == {ip}.cmd_blk) "
            f"$fdisplay(fo, \"tblnear {i} %0d %0d same\", {pl}.t_now, {ip}.cmd_blk); "
            f"if ({ip}.cmd_valid && bw{i}_v && bw{i}_a == {ip}.cmd_blk) "
            f"$fdisplay(fo, \"tblnear {i} %0d %0d before\", {pl}.t_now, {ip}.cmd_blk); "
            f"if ({ip}.cw2_v) begin "
            f"if (!bev{i}[{lag - 1}]) $fdisplay(fo, \"tblalign {i} %0d\", {pl}.t_now); "
            f"else if ({ent} !== bex{i}_{lag} || ^{ent} === 1'bx) $fdisplay(fo, \"tblrace {i} %0d %h %h\", {pl}.t_now, {ent}, bex{i}_{lag}); "
            f"else $fdisplay(fo, \"tblok {i}\"); end end")
        # negative and forced runs (Q2_TBLRACE_NEG, not part of the pass set): force block-table
        # writes of the started block, with a word that differs from the table's, in the cycle of
        # each start (same) or in every other cycle (before); nobypass also removes the player's
        # same-cycle bypass, so the starts read the old word and the check must report it
        neg = os.environ.get("Q2_TBLRACE_NEG")
        # (the loader's own writes keep priority, so the tables are loaded as usual first)
        if neg in ("same", "nobypass", "before"):
            fw = f"{ip}.cmd_valid" if neg != "before" else f"!{ip}.cmd_valid"
            probes.append(f"initial begin force {ip}.bt_we = {pl}.bt_we || {fw}; "
                          f"force {ip}.bt_addr = {pl}.bt_we ? {pl}.waB[$bits({ip}.bt_addr)-1:0] : {ip}.cmd_blk; "
                          f"force {ip}.bt_data = {pl}.bt_we ? {pl}.wd : bsh{i}[{ip}.cmd_blk] ^ 1; end")
        if neg == "nobypass":
            probes.append(f"initial force {ip}.bwy1 = 1'b0;")
    for t in P["triggers"]:
        i = t["index"]
        conv += f", .trig{i}_pin()"
        probes.append(f"logic [{len(t['pins']) - 1}:0] tp{i} = 'x; logic tarrv{i} = 1'b0; always @(posedge gclk) begin tp{i} <= u_core.trig{i}_pin; "
                      f"if (u_core.trig{i}_pin !== tp{i}) $fdisplay(fo, \"pin {i} %0d %b\", `T_PLAYER, u_core.trig{i}_pin); "
                      f"tarrv{i} <= u_core.u_tplayer{i}.c1.v; if (tarrv{i}) $fdisplay(fo, \"tarr {i} %0d\", u_core.u_tplayer{i}.t_now); end")
    if c.get("conductor"):
        u = "u_core.u_cond"
        cclk = "rclk" if c["conductor"].get("clock") == "G/2" else "gclk"
        probes.append(
            f"always @(posedge {cclk}) begin "
            f"if ({u}.m_tvalid && {u}.m_tready) $fdisplay(fo, \"cpush %0d %h %0d\", {u}.m_target, {u}.m_tdata, u_core.u_sys.t_now); "
            f"if ({u}.acc && {u}.is_io && {u}.r_we && {u}.r_addr[5:2] == 4'd6) $fdisplay(fo, \"cmark %0d\", {u}.r_wdata); end")
    for r in P["readouts"]:
        k, u = r["index"], f"u_core.u_ro{r['index']}"
        probes.append(
            f"always @(posedge rclk) begin "
            f"if ({u}.rec_valid) $fdisplay(fo, \"roarr {k} %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d\", {u}.t_r, "
            f"{u}.rec_s, {u}.rec_sub, {u}.rec_nm1, {u}.rec_pinc, {u}.rec_phase, {u}.rec_wen, {u}.rec_waddr, "
            f"{u}.rec_thr, {u}.rec_tag, {u}.rec_trace); "
            f"if ({u}.res_valid) $fdisplay(fo, \"rores {k} %0d %0d\", {u}.t_r, $signed({u}.res_i)); end "
            f"always @(posedge gclk) if ({u}.rb_valid_g) $fdisplay(fo, \"rorb {k} %0d %0d %0d\", "
            f"u_core.u_sys.t_now, {u}.rb_bit_g, {u}.rb_tag_g); "
            f"always @(posedge rclk) if ({u}.t_jump) $fdisplay(fo, \"rojump {k} %0d\", u_core.u_sys.t_now); "
            + (f"always @(posedge rclk) begin if ({u}.tr_valid) $fdisplay(fo, \"rotr {k} %0d %0d %0d %0d %0d %0d\", {u}.t_r, "
               f"{u}.tr_first, {u}.tr_last, {u}.tr_tag, $signed({u}.tr_i), $signed({u}.tr_q)); "
               f"if ({u}.ev_dec != 0) $fdisplay(fo, \"roev {k} %0d %0d\", {u}.t_r, {u}.ev_dec); end "
               if r.get("avg") or schema.follow_loops(c) else "") +
            f"always @(posedge rclk) if ({u}.t_we) $fdisplay(fo, \"rotw {k} %0d\", "
            f"{u}.g_pend_r || {u}.c_w_v || ({u}.r_ack != {u}.tog_r)); "
            f"initial begin : inj{k} logic [7:0] last; last = 8'hFF; forever begin @(posedge rclk); "
            f"if ({u}.g_pend_r && {u}.g_w[31:24] == 8'h04 && {u}.g_w[23:16] != last) begin last = {u}.g_w[23:16]; "
            f"#100 force {u}.t_we = 1'b1; @(posedge rclk); #100 release {u}.t_we; end end end")
    # player time - system time, every player (a multi-tone block's player leads by its latency)
    for t in tones:
        probes.append(f"always @(posedge gclk) if (u_core.u_sys.t_now == 1000) "
                      f"$fdisplay(fo, \"delta %0d {t['index']}\", u_core.u_player{t['index']}.t_now - u_core.u_sys.t_now);")
    t_ref = next(t["index"] for t in tones if not t["lead"])   # the bench's player time: a player without lead
    with open(os.path.join(work, "tb_cfg.svh"), "w") as f:
        f.write(("`define STREAM_MEM\n" if strm is not None else "") + f"`define Q2_CORE q2_core_{n}\n`define ND {max(1, nd)}\n`define NA {max(1, na)}\n"
                f"`define LOOP_DAC {P['dac_blocks'].index(c['channels'][0]['dac'])}\n"      # the looped-back pulses play on channel 0
                f"`define CONV_PORTS {conv}\n`define T_PLAYER u_core.u_player{t_ref}.t_now\n"
                f"`define PROBES {' '.join(probes)}\n")
    srcs = [os.path.join(gdir, s) for s in open(os.path.join(gdir, f"sources_{n}.f")).read().split()
            if not s.endswith(f"q2_top_{n}.sv") and not s.endswith("rfb_gate.v")]
    shutil.copy(os.path.join(HERE, "tb_q2core.sv"), work)
    if strm is not None:
        srcs.append("stream_mem.sv")
    vhd = [s for s in srcs if s.endswith(".vhd")]
    sv = [s for s in srcs if not s.endswith((".vhd", ".svh"))]   # headers: found through -i
    adclo, adchi = (T_CAP - 100, T_CAP + 2 * CAP_LEN + 100) if not P["readouts"] else (0, 1 << 40)
    loopflag = 1 if P["readouts"] else 0
    script = (f"set -e; cd {work}; "
              f"xvhdl {' '.join(vhd)} > xvhdl.log 2>&1 || {{ grep ERROR xvhdl.log; exit 1; }}; "
              f"xvlog -sv -i {work} -i {os.path.join(gdir, 'src')} {' '.join(sv)} tb_q2core.sv $XILINX_VIVADO/data/verilog/src/glbl.v "
              "> xvlog.log 2>&1 || { grep ERROR xvlog.log; exit 1; }; "
              "xelab -debug off tb_q2core glbl -L xpm -L unisims_ver -s core > xelab.log 2>&1 "
              "|| { grep ERROR xelab.log; exit 1; }; "
              f"xsim core -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt -testplusarg ADCLO={adclo} "
              f"-testplusarg ADCHI={adchi} -testplusarg LOOP={loopflag} > xsim.log 2>&1 || {{ tail xsim.log; exit 1; }}")
    with open(os.path.join(work, "sim.sh"), "w") as f:
        f.write(script + "\n")
    neg = os.environ.get("Q2_TRIG_NEG")
    if neg and neg != "emulator":                                               # wrong on purpose (trig_check must fail): TRIG_NEG below
        fn, a, b_ = TRIG_NEG[neg]
        fn = os.path.join(gdir, fn.replace("CORE", n))
        txt = open(fn).read()
        assert txt.count(a) >= 1, (neg, a)
        open(fn, "w").write(txt.replace(a, b_))
    if "--nosim" not in sys.argv:
        subprocess.run(["nice", "-n", "15", VSH, "bash", os.path.join(work, "sim.sh")], check=True)
    return check(c, P, desc, work, v, progs, pushed, envs, starts, T_CAP, cond, ro, loop, tzj, avg, swp, strm, cst, frm, btp, fol, trg)


RO_QD = 4
ST_WAIT, ST_START = 4000, 110000        # the loads end near 97000 in s3-bf1-chip-stream


def stream_phase(P, v, reg, push):
    """Case "stream" ([player] stream): every tone plays its own stream from the memory behind the
    stream port (stream_mem.sv) at once (whole clocks only, as the generator plays them): segments of all three formats, overrides, a pulse from the tables at the
    end. The addresses go through q2_stream's registers, stream k of tone k."""
    rng = np.random.default_rng(99)
    sr = reg["stream"]
    v.mark("stream_load")
    v.p(sr + 0x08, 0, 1)
    v.r(sr + 0x00)
    v.r(sr + 0x04)
    img, cases = {}, []
    for t in P["tones"]:
        i = t["index"]
        tb = Tables(drv.default_cfg())
        for k in range(4):
            tb.pulse(freq=0x0A3D70A4 + 0x01234567 * (4 * i + k), phase=k << 30, gain=5000 + 900 * k, env=k, dur=[16, 32, 32, 16][k])
        segs = []
        for _ in range(3):
            segs.append(sm.segment(sm.GRID8, 2 * 90, rng.choice([0, 1, 2, 3, 255], 90), 2))
            segs.append(sm.segment(sm.SHORT32, 104, [(int(rng.integers(0, 4)), 3 + 4 * j, int(rng.integers(0, 1 << 32))) for j in range(25)]))
            segs.append(sm.segment(sm.FULL64, 80, [(int(rng.integers(0, 4)), 2 + 5 * j, 0, j % 4,
                                                    (int(rng.integers(2000, 9000)) << 16) | int(rng.integers(0, 1 << 16)) if j % 4 == 2
                                                    else int(rng.integers(0, 1 << 32))) for j in range(15)]))
        data = b"".join(segs)
        tb.block([], length=ST_WAIT, next=Fixed(1))
        tb.block([], length=8, reps=len(segs), next=Fixed(2))
        tb.block([(3, 2)], length=12)
        base = 5 + 16 * i
        img[base] = data
        v.w(sr + 0x10, base)
        v.w(sr + 0x14, len(data) // 8)
        v.w(sr + 0x18, i << 4 | i)
        v.p(sr + 0x08, 1, 0)
        v.w(reg[f"player{i}"] + drv.CTRL, 1)
        for kind, off, val in table_ops(tb, stream=[1], opens={0: i}):
            if kind == "w":
                v.w(reg[f"player{i}"] + off, val)
            else:
                v.p(reg[f"player{i}"] + drv.STATUS, 0, 0)
        v.w(reg[f"player{i}"] + drv.CTRL, 0)
        cases.append((tb, data, sum(len(sm.decode(x)) for x in segs)))
    v.g(ST_START - 3000)
    v.mark("stream_start")
    for t in P["tones"]:
        push(t["index"], drv.cmd_start_at(0, ST_START))
    for t in P["tones"]:
        v.p(sr + 0x0C, t["index"], 1)                # ready: enough is in the ring
    v.g(ST_START + ST_WAIT + 1400)
    v.mark("stream_done")
    for off in (0x08, 0x0C, 0x1C):
        v.r(sr + off)
    for t in P["tones"]:
        i = t["index"]
        v.w(reg[f"player{i}"] + drv.SNAP, 1)
        v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE, drv.STREAM):
            v.r(reg[f"player{i}"] + off)
    return dict(cases=cases, bursts=sum(-(-len(d) // 1024) for d in img.values()), img=img)


CST = dict(shots=9, period=5200, lead=2500, dir_kb=100, lg=3, seed=0x1234567, head=3000, idx=5)


def seq_image(rng, m, nseg=3, npulse=4):
    """m sequences of different lengths and formats (whole clocks), nseg segments each."""
    out = []
    for _ in range(m):
        segs = []
        for _ in range(nseg):
            n = int(rng.integers(20, 90))
            f = int(rng.integers(0, 3))
            if f == 0:
                segs.append(sm.segment(sm.GRID8, 2 * n, rng.choice([0, 1, 2, 3, 255], n), 2))
            elif f == 1:
                segs.append(sm.segment(sm.SHORT32, 4 * n + 4, [(int(rng.integers(0, npulse)), 3 + 4 * j, int(rng.integers(0, 1 << 32))) for j in range(n)]))
            else:
                segs.append(sm.segment(sm.FULL64, 4 * n + 4, [(int(rng.integers(0, npulse)), 2 + 4 * j, 0, 1, int(rng.integers(0, 1 << 32))) for j in range(n)]))
        out.append(b"".join(segs))
    return out


def load_program(v, cr, words, params=(), ram_bytes=0):
    v.w(cr + 0x00, 0)
    for a, ws in ((0, words), (ram_bytes - 2048, params)):
        if len(ws):
            v.w(cr + 0x08, a)
        for w in ws:
            v.w(cr + 0x0C, w & 0xFFFFFFFF)
            v.p(cr + 0x04, 2, 0)


def cstream_phase(c, P, v, reg, gdir, strm):
    """[conductor] stream: sw/s3_stream.c reads a directory of sequences through the conductor's own
    stream and gives every tone another sequence for every shot, while the PS writes table entries too."""
    kb = c["conductor"]["memory_kb"]
    prefix = os.path.join(v.work, "s3_stream")
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), prefix, os.path.join(Q2, "sw", "s3_stream.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    cr, sr, K = reg["cond"], reg["stream"], CST
    seqs = seq_image(np.random.default_rng(5), 1 << K["lg"])
    at, dr = K["dir_kb"] + 1, b""
    for s in seqs:
        strm["img"][at] = s
        dr += int(at | (len(s) // 8) << 32).to_bytes(8, "little")
        at += -(-len(s) // 1024)
    strm["img"][K["dir_kb"]] = dr
    tbs = []
    v.mark("cstream_load")
    for t in P["tones"]:
        tb = copy.deepcopy(strm["cases"][t["index"]][0])    # the pulses of the stream case, other blocks
        tb.blocks.clear()
        for s in (0, 1):
            tb.block([], length=K["head"], next=Fixed(2 * s + 1))
            tb.block([], length=8, reps=3)
        tbs.append(tb)
        r = reg[f"player{t['index']}"]
        v.w(r + drv.CTRL, 1)
        for kind, off, val in table_ops(tb, stream=[1, 3], opens={0: 0, 2: 1}):
            if kind == "w":
                v.w(r + off, val)
            else:
                v.p(r + drv.STATUS, 0, 0)
        v.w(r + drv.CTRL, 0)
    load_program(v, cr, words, [K["shots"], K["period"], K["lead"], K["dir_kb"], K["lg"], K["seed"], len(P["tones"]), K["idx"]], kb * 1024)
    v.mark("cstream_run")
    v.w(cr + 0x00, 1)
    for j in range(400):                                 # entries no block opens
        v.w(sr + 0x10, j)
        v.w(sr + 0x14, 8)
        v.w(sr + 0x18, 9)
        v.p(sr + 0x08, 1, 0)
    v.p(cr + 0x04, 1, 1)
    v.n(1200)
    v.mark("cstream_done")
    v.r(sr + 0x08)
    for t in P["tones"]:
        r = reg[f"player{t['index']}"]
        v.w(r + drv.SNAP, 1)
        v.p(r + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE):
            v.r(r + off)
    return dict(seqs=seqs, tbs=tbs, words=words)


class Early(dict):
    def get(self, k, d=None):
        return -1


def model_tone(tb, sched, t0, end, data, stream, opens, bits=()):
    """One tone's player model on the logged commands (player times, words) from t0 to end, with its records
    in time; bits: (player time, bit, value) written by the readouts."""
    p = sm.StreamPlayer(tb, data, stream=stream, opens=None)
    p.opens, p.rd = opens, sm.TraceReader(data, Early(), Early())
    inp = drv.cmd_inputs(sched, tb.cfg, t0)
    for t, b, val in bits:
        inp.setdefault(t - t0, Inp()).bus.append((b, val))
    for k in range(end - t0):
        p.step(inp.get(k))
    return p


def cstream_check(c, P, g, reads, cst, envs, arr_all, pushed, fails):
    K, NT = CST, len(P["tones"])
    lo, hi = g["marks"].index("cstream_run") + 1, g["marks"].index("cstream_done") + 1
    x, want = K["seed"], []
    for _ in range(K["shots"] * NT):
        x = (x ^ x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x = (x ^ x << 5) & 0xFFFFFFFF
        want.append(x & ((1 << K["lg"]) - 1))
    # (the marks of this phase: the last ones before the next phase's)
    mk = [m for m, k in zip(g["cmark"], g["cmark_m"]) if lo <= k < hi]
    ok = mk == want + [0x80000000 | K["shots"]]
    print(f"cstream: the conductor's draws {mk[:-1]}: {'as the host repeats them' if ok else 'WRONG'}")
    if not ok:
        return fails.append("cstream draws")
    ch, npl = {}, []
    for t in P["tones"]:
        i = t["index"]
        sched = phase_cmds(P, g, arr_all, pushed, i, lo, hi)
        t0 = sched[0][0] - 10
        data = [cst["seqs"][want[s * NT + i]] for s in range(K["shots"])]
        end = (sched[-1][1] >> 32 & (1 << 48) - 1) + K["period"]
        p = model_tone(cst["tbs"][i], sched, t0, end, data, [1, 3], sm.OpenOrder((0, 2)))
        res = types.SimpleNamespace(pulses=[r[1] for r in p.log if r[0] == "pulse"])
        fl = p.flags
        npl.append(len(res.pulses))
        if len(sched) != K["shots"] or fl.late or fl.underrun or fl.stale or fl.overlap:
            fails.append(f"cstream: {len(sched)} starts, model flags {fl}")
        ch.setdefault(t["channel"], []).append((t0, expected_tone(res, t0, envs[i], end + 200)))
    dac_phase(c, P, g, lo, ch, f"cstream: {K['shots']} shots, a sequence per tone and shot", fails)
    rr = [val for _, val in reads("cstream_done")]
    ok = rr[0] == 1 and all(rr[1 + 2 * i] is not None and rr[1 + 2 * i] & 0xFF == 0 and rr[2 + 2 * i] == npl[i] for i in range(NT))
    print(f"cstream: STATUS 0x{rr[0]:X}, flags and pulses {rr[1:]} (model {npl}): {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("cstream registers")


FRM = dict(shots=6, period=5200, lead=4300, head=2500, seed=0x2468ACE, shift=20, kb=300)


def frames_missing(P):
    """Mask of the tones that s3_frames.c sends commands for a frame they do not have."""
    return sum(1 << t["index"] for t in P["tones"] if t["index"] % 2 == 0 and drv.frame_count(DESC, t["index"]) < 8)


def frames_phase(c, P, v, reg, gdir, strm):
    """[player] frames: sw/s3_frames.c prepares each tone's frames and rates per shot; the shot loads them,
    plays pulses of all its frames, frame updates and pulses from a stream, and reads all frames again. Where a channel has
    fewer than eight, frame 7 is also named: by commands at the end (even tones) or by a pulse of the last block (odd)."""
    kb = c["conductor"]["memory_kb"]
    prefix = os.path.join(v.work, "s3_frames")
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), prefix, os.path.join(Q2, "sw", "s3_frames.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    cr, sr, K = reg["cond"], reg["stream"], FRM
    rng = np.random.default_rng(8)
    tbs, data = [], []
    v.mark("frames_load")
    for t in P["tones"]:
        i = t["index"]
        nf = drv.frame_count(DESC, i)
        tb = Tables(dataclasses.replace(drv.default_cfg(ledger=True, nframes=nf), frame_check=False))
        fw = 0x0A3D70A4 + 0x01234567 * i
        tb.pulse(freq=0, phase=0, gain=0, env=0, dur=0, load=True)
        for k in range(nf):
            tb.pulse(freq=fw + 0x00345678 * k, phase=k << 28, gain=6000 + 500 * k, env=k, dur=32, frame=k,
                     when=["none", "before", "after", "set"][k % 4], inc=0x11111111 * k)
        for k in range(nf):                               # updates alone, their value from the stream's record
            tb.pulse(freq=0, phase=0, gain=0, env=0, dur=0, frame=k, when=["before", "set"][k % 2], inc=0)
        tb.block([(0, 8)] + [(1 + k, 12 + 3 * k) for k in range(nf)], length=K["head"], next=Fixed(1))
        tb.block([], length=8, reps=3, next=Fixed(2))
        miss = [tb.pulse(freq=fw, phase=1 << 29, gain=7000, env=1, dur=32, frame=7, when="after", inc=99)] if nf < 8 and i % 2 else []
        tb.block([(1 + k, 2 + 3 * k) for k in range(nf)] + [(x, 30) for x in miss], length=40)
        d = b""
        for _ in range(3):
            rec, at = [], 2
            for _ in range(60):
                if rng.random() < 0.5:
                    rec.append((int(rng.integers(1 + nf, 1 + 2 * nf)), at, 0, 3, int(rng.integers(0, 1 << 32))))
                    at += 1
                else:
                    rec.append((int(rng.integers(1, 1 + nf)), at, 0, 1, int(rng.integers(0, 1 << 32))))
                    at += int(rng.integers(2, 5))
            d += sm.segment(sm.FULL64, at + 6, rec)
        tbs.append(tb)
        data.append(d)
        strm["img"][K["kb"] + 4 * i] = d
        v.w(sr + 0x10, K["kb"] + 4 * i)
        v.w(sr + 0x14, len(d) // 8)
        v.w(sr + 0x18, i << 4)
        v.p(sr + 0x08, 1, 0)
        r = reg[f"player{i}"]
        v.w(r + drv.CTRL, 1)
        for kind, off, val in table_ops(tb, stream=[1], opens={0: 0}):
            if kind == "w":
                v.w(r + off, val)
            else:
                v.p(r + drv.STATUS, 0, 0)
        v.w(r + drv.CTRL, 0)
    load_program(v, cr, words, [K["shots"], K["period"], K["lead"], frames_missing(P), 0, K["seed"], len(P["tones"]), K["shift"]], kb * 1024)
    v.mark("frames_run")
    v.w(cr + 0x00, 1)
    v.p(cr + 0x04, 1, 1)
    v.n(1500)
    v.mark("frames_done")
    for t in P["tones"]:
        r = reg[f"player{t['index']}"]
        v.w(r + drv.SNAP, 1)
        v.p(r + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE, drv.TIME_LO, *(drv.FRAMES + 4 * k for k in range(8))):
            v.r(r + off)
    return dict(tbs=tbs, data=data)


def phase_cmds(P, g, arr_all, pushed, i, lo, hi):
    """Tone i's conductor commands between two marks: [(player time, word)]."""
    n0 = len(pushed[i]) + sum(1 for (tg, _), (_, m) in zip(g["cpush"], g["cpush_t"]) if tg == i and m < lo)
    cw = [w for (tg, w), (_, m) in zip(g["cpush"], g["cpush_t"]) if tg == i and lo <= m < hi]
    return list(zip(arr_all[i][n0:], cw))


def dac_phase(c, P, g, lo, ch, what, fails):
    """The channels' DAC words from the first command on against the sum of their tones ch[channel] = [(t0, samples)];
    lo: the phase's first mark index."""
    for ci, ex in ch.items():
        s = np.zeros((max(len(e) for _, e in ex), L), dtype=np.int64)
        for _, e in ex:
            s[:len(e)] += e
        dk = P["dac_blocks"].index(c["channels"][ci]["dac"])
        tm = min(a for a, _ in ex)
        dac_compare(f"{what}, channel {c['channels'][ci]['name']}", np.clip(s, -32768, 32767),
                    {t: w for t, w in g["dac_ep"][g["ep_of_mark"][lo]].get(dk, {}).items() if t >= tm}, fails)


def frames_check(c, P, g, reads, frm, envs, arr_all, pushed, fails):
    K, NR = FRM, 11
    lo, hi = g["marks"].index("frames_run") + 1, g["marks"].index("frames_done") + 1
    ch, rr = {}, [val for _, val in reads("frames_done")]
    for t in P["tones"]:
        i = t["index"]
        sched = phase_cmds(P, g, arr_all, pushed, i, lo, hi)
        t0 = sched[0][0] - 10
        q = rr[NR * i:NR * (i + 1)]
        end = max(w >> 32 & (1 << 48) - 1 for _, w in sched if w >> 164 & 7 == drv.OP_START_AT) + K["head"] + 2000
        p = model_tone(frm["tbs"][i], sched, t0, end, [frm["data"][i]], [1], {0: 0})
        res = types.SimpleNamespace(pulses=[r[1] for r in p.log if r[0] == "pulse"])
        # the frames run on at their rates: take the model to the snapshot's cycle
        dt = (q[2] - drv.FRAMES_LAG - (t0 + p.t)) % (1 << 32)
        dt -= (dt >> 31) << 32
        nf = drv.frame_count(DESC, i)
        want = [(p.frames.get(k, 0) + p.rate[k] * dt) % (1 << 32) if k < nf else 0 for k in range(8)]
        npl = sum(e.dur > 0 for e in res.pulses)
        ok = q[0] & 0xFF == (0x80 if nf < 8 else 0) and p.no_frame == (nf < 8) and q[1] == npl and q[3:] == want
        ok = ok and len(sched) == (2 * nf + 1) * K["shots"] + 2 * (frames_missing(P) >> i & 1)
        fl = p.flags
        ok = ok and not (fl.late or fl.underrun or fl.stale or fl.overlap)
        print(f"frames: tone {i}: {len(sched)} commands, {q[1]} pulses (model {npl}, and {len(res.pulses) - npl} updates alone), flags 0x{q[0] & 0xFF:X}, "
              f"its {nf} frames read back at player time {q[2] - drv.FRAMES_LAG}: {'ok' if ok else 'FAIL'}")
        if not ok:
            fails.append(f"frames: tone {i}: read {[hex(x) for x in q]}, model {npl} {[hex(x) for x in want]} {fl}")
        ch.setdefault(t["channel"], []).append((t0, expected_tone(res, t0, envs[i], end + 200)))
    dac_phase(c, P, g, lo, ch, f"frames: {K['shots']} shots of loads, updates and pulses", fails)


BTS = dict(rounds=64, period=1700, lead=1500, seed=0x0BADCAFE, nw=3, spacing=100, nb=4, step=2, level=[0, 10000, 20000, 10000],
           thr=7_000_000, thr2=21_000_000, blen=400,
           # CTRL: bits 0..2 and the second bits 8..10 straight to the players, four derived entries
           ctrl=0x800F0707, der=[0x0007 | 1 << 24 | 12 << 28, 0x0007 | 2 << 16 | 13 << 28, 0x0700 | 1 << 16 | 14 << 28, 0x0007 | 3 << 16 | 15 << 28])


def bits_phase(c, P, v, reg, gdir):
    """[player] bits: sw/s3_bits.c plays rounds of three readout pulses (random levels) with a window each and a
    drive block that ends in a decision on their bits: direct ones, second-threshold ones, derived ones. The
    conductor reads no result. The decision moves later round by round, from too early (stale) on."""
    kb, K = c["conductor"]["memory_kb"], BTS
    prefix = os.path.join(v.work, "s3_bits")
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), prefix, os.path.join(Q2, "sw", "s3_bits.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    v.mark("bits_load")
    b = reg["bits"]
    v.r(b + 0x00)
    v.r(b + 0x04)
    for k, d in enumerate(K["der"]):
        v.w(b + 0x10 + 4 * k, d)
    v.w(b + 0x08, K["ctrl"])
    v.r(b + 0x08)
    v.r(b + 0x10)
    tpl = ro_template(v, reg["ro0"], 0, 4 * RO_F, RO_PHASE, 127, thr=K["thr"])
    v.w(reg["ro0"] + 0x60, K["thr2"])
    v.w(reg["ro0"] + 0x64, 0)
    cfg = drv.default_cfg(ledger=FRAMES_ON)
    dr, rd = Tables(cfg), Tables(cfg)
    for i in range(K["nw"]):
        rd.pulse(freq=RO_F, phase=0, gain=Slot(i), env=0, dur=16 * RO_DUR)
    rd.block([(i, i * K["spacing"]) for i in range(K["nw"])], length=K["nw"] * K["spacing"])
    for k in range(8):
        dr.pulse(freq=0x0A3D70A4 + 0x00456789 * k, phase=k << 29, gain=4000 + 1500 * k, env=k, dur=32)
    look = [(2,), (2, 10), (12,), (13, 14, 15)]          # the last window; with its second bit; parity; majority, any, all
    for bb in look:
        dr.block([], length=K["blen"], next=Lookup(bb, tuple(4 + j for j in range(1 << len(bb)))))
    for k in range(8):
        dr.block([(k, 0)], length=12)
    for i, tb in enumerate((dr, rd)):
        r = reg[f"player{i}"]
        v.w(r + drv.CTRL, 1)
        for kind, off, val in table_ops(tb):
            if kind == "w":
                v.w(r + off, val)
            else:
                v.p(r + drv.STATUS, 0, 0)
        v.w(r + drv.CTRL, 0)
    woff = DESC["timing"]["dac_latency"] + 16
    last = woff + (K["nw"] - 1) * K["spacing"] + 32       # the last window's end, from the round's start
    doff = last + 46 - K["blen"]                          # the first decision: too early even for a direct bit
    par = [K["rounds"], K["period"], K["lead"], K["seed"], K["nw"], woff, K["spacing"], 0, 0, 0, K["nb"], doff, K["step"],
           *K["level"], 0 | 1 << 8, 1]
    load_program(v, reg["cond"], words, par, kb * 1024)
    v.mark("bits_run")
    v.w(reg["cond"] + 0x00, 1)
    v.p(reg["cond"] + 0x04, 1, 1)
    v.n(600)
    v.mark("bits_done")
    v.r(b + 0x0C)
    for i in range(2):
        r = reg[f"player{i}"]
        v.w(r + drv.SNAP, 1)
        v.p(r + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE, drv.FFT_LO):
            v.r(r + off)
    v.w(b + 0x08, 0)
    return dict(words=words, par=par, tpl=tpl, tabs=(dr, rd), last=last, doff=doff)


def bits_check(c, P, g, reads, btp, envs, fails):
    """The whole phase against the emulator of the image (top_emu) with the RTL's I values as the measurement."""
    from qick.qick2 import top_emu
    K = BTS
    lo, hi = g["marks"].index("bits_run") + 1, g["marks"].index("bits_done") + 1
    I = [x for x, m in zip(g["rores_i"][0], g["rores_m"][0]) if lo <= m < hi]
    rb = [x for x, m in zip(g["rorb"][0], [m for k, _, m in g["rorb_m"] if k == 0]) if lo <= m < hi]
    cl = [sum(x >= t for t in (K["thr"], K["thr2"])) for x in I]
    print(f"bits: {len(I)} windows, classes {[cl.count(j) for j in range(3)]}, I from {min(I)} to {max(I)}")
    em = top_emu.Q2Emu(DESC)
    for i, tb in enumerate(btp["tabs"]):
        em.tables(i, (tb.cfg, tb))
    t = btp["tpl"]
    em.template(P["readouts"][0]["name"], 0, t["pinc"], t["phase"], t["nm1"], thr=t["thr"])
    em.threshold2(P["readouts"][0]["name"], K["thr2"])
    em.result_bits(K["ctrl"], K["der"])
    em.measure_with(lambda w: (I[w.seq], 0, int(I[w.seq] >= K["thr"])))
    mk = [m for m, k in zip(g["cmark"], g["cmark_m"]) if lo <= k < hi]
    r = em.run_aligned(btp["words"], 0, mk[0], params=btp["par"])
    ok = mk[-1] == 0x80000000 | K["rounds"] and len(I) == K["rounds"] * K["nw"] and min(cl.count(j) for j in range(3)) > 10
    # the result bus: every window's bit at the emulator's time
    lag = sorted({w.bit_at_g - x[0] for w, x in zip(r.windows, rb)})
    ok &= lag == [-2] and [x[1] for x in rb] == [w.bit for w in r.windows]
    print(f"bits: result bus against the emulator's collector time: {lag} G (probe offset -2): {'ok' if ok else 'FAIL'}")
    # and at the players: every write's time, bit and value
    want = sorted((t + DESC["timing"]["player_time_offset"], b, v) for t, b, v in em._player_bits(r.windows))
    for i in range(2):
        got = sorted((t, b, wd >> b & 1) for (k, t, we, wd), m in zip(g.get("bw", []), g.get("bw_m", [])) if k == i and lo <= m < hi
                     for b in range(16) if we >> b & 1)
        o = got == want
        print(f"bits: tone {i}: {len(got)} result-bit writes, times and values equal to the emulator's: {'ok' if o else 'FAIL'}"
              + ("" if o else f" first {[x for x in got if x not in want][:2]} against {[x for x in want if x not in got][:2]}"))
        ok &= o
    ch, rr = [], [val for _, val in reads("bits_done")]
    for i, n in enumerate(em.tone_names[:2]):
        res = r.tones[n]
        ch.append((res.t0, expected_tone(res, res.t0, envs[i], res.t0 + max(e.t for e in res.pulses) + 200)))
        fl, npl, fft = rr[1 + 3 * i:4 + 3 * i]
        first = r.players[n].first
        eft = (first.t + res.t0) % (1 << 32) if first is not None else 0
        o = (fl >> 2 & 1) == int(res.flags.stale) == 1 - i and fl & 0b1011 == 0 and npl == len(res.pulses) and (first is None or fft == eft)
        print(f"bits: tone {n}: flags 0x{fl & 0xFF:X} (model stale {res.flags.stale}), pulses {npl} (model {len(res.pulses)}), first fault at "
              f"{fft} (model {eft}): {'ok' if o else 'FAIL'}")
        ok &= o
    ok &= rr[0] == 0
    if not ok:
        fails.append("bits registers, result bus or flags")
    n0 = len(fails)
    dac_phase(c, P, g, lo, {0: ch}, f"bits: {K['rounds']} rounds, the drive pulse chosen by the players from the readouts' bits", fails)
    # latency: per kind of decision, the first start from which no round is stale, last ADC word in to first DAC word out
    lat = DESC["timing"]["dac_latency"]
    stale = [x.t + r.tones[em.tone_names[0]].t0 for x in r.tones[em.tone_names[0]].faults() if x.kind == "stale"]
    T0, off = mk[0], DESC["timing"]["player_time_offset"]
    good = {}
    for s in range(K["rounds"]):
        end = T0 + s * K["period"] + btp["doff"] + (s // K["nb"]) * K["step"] + K["blen"] + off
        good.setdefault(s % K["nb"], []).append((end - off - (T0 + s * K["period"] + btp["last"]), any(abs(x - end) < 60 for x in stale)))
    for k, what in enumerate(["direct bit", "direct bit and second bit", "parity of three", "majority, any and all of three"]):
        g0 = min((x for x, st in good[k] if not st), default=None)
        bad = [x for x, st in good[k] if st]
        if g0 is None or not bad or max(bad) > g0:
            fails.append(f"bits: no clean limit for {what}: {good[k]}")
            continue
        print(f"bits latency, {what}: the conditional pulse can start {g0} G after the window's end (2 G scan; stale at {max(bad)}); at the "
              f"q2_core ports, last ADC word of the window to its first DAC word: {g0 + lat + 2} G = {(g0 + lat + 2) / DESC['clocks']['G_MHz'] * 1000:.0f} ns")


FOL = dict(nblk=26, per=50, levels=[500, 12000, 500, 12000, 500, 12000], reps=8, tag=0x0A00, tz=6000,
           # one loop steers slot 0 of player 0, the other answers a rise with a pulse: bit 0 fired, bit 1 the state
           loops=[dict(k=4, sp=400000, kp=3000, ki=150, sh=16, u0=12000, lo=3000, hi=20000),
                  dict(k=5, y0=0, thh=500000, thl=200000, hold=80)])


def follow_phase(c, P, v, reg):
    """[follow]: one long window over a readout tone whose level jumps. Loop 0 steers the gain of the drive tone's pulses
    (slot 0), loop 1 sets result bits on which every block of the drive tone decides. Everything through registers and the software
    command port, after a time zero."""
    K, f, b, ro = FOL, reg["follow"], reg["bits"], P["readouts"][0]
    cfg = drv.default_cfg(ledger=FRAMES_ON)
    dr, rd = Tables(cfg), Tables(cfg)
    v.mark("follow_load")
    v.w(reg["cond"] + 0x00, 0)
    v.w(b + 0x08, 0x80000003)
    for x in (0x00, 0x04):
        v.r(f + x)
    for k, lp in enumerate(K["loops"]):
        q = dict(fom.DEFAULT, d=K["per"] - 1, **lp)
        a = f + 0x80 * k
        for off, val in ((0x0C, 0), (0x10, 0xFF00 << 16 | K["tag"]), (0x14, q["d"]), (0x18, q["pinc"]), (0x1C, q["p0"]), (0x20, q["y0"]), (0x24, q["sp"]),
                         (0x28, q["thh"]), (0x2C, q["thl"]), (0x30, q["kp"]), (0x34, q["ki"]), (0x38, q["u0"]), (0x3C, q["lo"]), (0x40, q["hi"]), (0x44, q["hold"])):
            v.w(a + off, val)
        v.w(a + 0x08, 1 | (2 if k == 0 else 12) | q["k"] << 8 | 0 << 12 | 1 << 16 | ro["index"] << 20 | q["sh"] << 24)
    for lev in K["levels"]:
        rd.pulse(freq=RO_F, phase=0, gain=lev, env=0, dur=16 * RO_DUR)
    for j in range(len(K["levels"])):
        rd.block([(j, 0)], length=RO_DUR, reps=K["reps"], **(dict(next=Fixed(j + 1)) if j + 1 < len(K["levels"]) else {}))
    for m in range(3):                                          # steered; the answer; the state's mark
        dr.pulse(freq=0x0A3D70A4 + 0x01456789 * m, phase=m << 29, gain=Slot(0) if m == 0 else 9000 * m, env=m, dur=32)
    n, M = 2 * K["per"], K["nblk"]
    for j in range(M):                                          # block 2 j: without, 2 j + 1: with the extra pulse
        nx = dict(next=Lookup((j % 2,), (2 * j + 2, 2 * j + 3))) if j + 1 < M else {}
        dr.block([(0, 0)], length=n, **nx)
        dr.block([(0, 0), (2 if j % 2 == 0 else 1, 10)], length=n, **nx)
    for i, tb in enumerate((dr, rd)):
        r = reg[f"player{i}"]
        v.w(r + drv.CTRL, 1)
        for kind, off, val in table_ops(tb):
            if kind == "w":
                v.w(r + off, val)
            else:
                v.p(r + drv.STATUS, 0, 0)
        v.w(r + drv.CTRL, 0)
    ln = K["reps"] * len(K["levels"]) * RO_DUR
    tpl = ro_template(v, reg["ro0"], 1, 4 * RO_F, RO_PHASE, 4 * ln - 1, trace=1)
    v.mark("follow_run")
    v.w(reg["sys"] + 0x10, 1)
    v.g(400)
    T, off = K["tz"], DESC["timing"]["player_time_offset"]
    S = T + DESC["timing"]["dac_latency"] + 16
    S += S % 2
    D = S + 2 * K["per"] + K["shift"]                           # the drive's first block
    cmds = [(0, drv.cmd_slot(0, 7000)), (1, drv.cmd_start_at(0, T + off)), (0, drv.cmd_start_at(0, D + off)), (ro["target"], ro_word(1, S, 0, K["tag"]))]
    for i, word in cmds:
        for k in range(6):
            v.w(reg["cmd"] + 4 * k, (word >> (32 * k)) & 0xFFFFFFFF)
        v.w(reg["cmd"] + 0x18, i)
        v.w(reg["cmd"] + 0x1C, 1)
    v.p(reg["cmd"] + 0x20, 2, 1)
    v.g(max(S + ln, D + n * M) + 1500)
    v.mark("follow_done")
    for i in range(2):
        r = reg[f"player{i}"]
        v.w(r + drv.SNAP, 1)
        v.p(r + drv.STATUS, 1, 0)
        for x in (drv.FLAGS, drv.NPULSE):
            v.r(r + x)
    for k in range(len(K["loops"])):
        v.r(f + 0x80 * k + 0x54)
        v.r(f + 0x80 * k + 0x58)
        for e in range(20):
            v.w(f + 0x80 * k + 0x48, e)
            v.r(f + 0x80 * k + 0x4C)
            v.r(f + 0x80 * k + 0x50)
        v.w(f + 0x80 * k + 0x08, 0)
    v.w(b + 0x08, 0)
    return dict(tabs=(dr, rd), cmds=cmds, S=S, D=D, n=n)


FOL["shift"] = 40


def follow_check(c, P, g, reads, fo, envs, fails):
    K, off = FOL, DESC["timing"]["player_time_offset"]
    lo, hi = g["marks"].index("follow_run") + 1, g["marks"].index("follow_done") + 1
    tr = [x for x, m in g["rotr"][0] if lo <= m < hi and x["tag"] == K["tag"]]
    I = [x["I"] for x in tr]
    ok = len(tr) > 1000 and tr[0]["first"] == 1 and [x["t"] for x in tr] == list(range(tr[0]["t"], tr[0]["t"] + len(tr)))
    print(f"follow: {len(tr)} trace samples without a gap, I from {min(I)} to {max(I)}: {'ok' if ok else 'FAIL'}")
    q = [val for _, val in reads("follow_done")]
    rd = [val for _, val in reads("follow_load") if val is not None]
    ok &= 0x51324657 in rd
    # each loop against its exact model on the trace the RTL gave; the times: constant from the sample on
    ups = [fom.run(dict(fom.DEFAULT, d=K["per"] - 1, **lp), I) for lp in K["loops"]]
    tG = lambda i: 2 * (tr[0]["t"] + i) + off                                                          # noqa: E731  player time of sample i's trace word
    sw = [(t, we, d) for k, t, we, d, m in g.get("fsw", []) if k == 0 and lo <= m < hi]
    lag = sorted({t - tG(u[0]) for (t, _, _), u in zip(sw, ups[0][0])})
    o = [(we, d) for _, we, d in sw] == [(1, u[2]) for u in ups[0][0]] and len(lag) == 1 and len({d for _, _, d in sw}) > 5
    print(f"follow: loop 0: {len(sw)} slot writes, {len({d for _, _, d in sw})} different values, equal to the model's; {lag} G after the trace sample: {'ok' if o else 'FAIL'}")
    ok &= o and not [1 for k, *_, m in g.get("fsw", []) if k != 0 and lo <= m < hi]
    for i in range(2):
        bw = [(t, we, wd) for (k, t, we, wd), m in zip(g["bw"], g["bw_m"]) if k == i and lo <= m < hi]
        lagb = sorted({t - tG(u[0]) for (t, _, _), u in zip(bw, ups[1][0])})
        o = [(we & 3, wd & 3) for _, we, wd in bw] == [(3, u[3] | u[4] << 1) for u in ups[1][0]] and len(lagb) == 1
        print(f"follow: loop 1 at player {i}: {len(bw)} writes of both bits, {sum(u[3] for u in ups[1][0])} fired, equal to the model's; {lagb} G after the trace sample: {'ok' if o else 'FAIL'}")
        ok &= o
    from qick.qick2 import top_emu                               # the emulator's times: the window's first sample at S
    d0 = 2 * tr[0]["t"] - fo["S"]
    o = lag == [top_emu.FO_SLOT_G - d0] and lagb == [top_emu.FO_BIT_G + top_emu.RO_BITS_G - d0]
    print(f"follow: from a sample (system time of its ADC word) to the slot write {lag[0] + d0} G, to the bits at the players {lagb[0] + d0} G; the emulator's {top_emu.FO_SLOT_G}, "
          f"{top_emu.FO_BIT_G + top_emu.RO_BITS_G}: {'ok' if o else 'FAIL'}")
    ok &= o and 2 <= ups[1][1] and ups[1][1] == sum(u[3] for u in ups[1][0])
    for k, (u, nf) in enumerate(ups):                            # counters and log
        z = q[4 + 42 * k:4 + 42 * (k + 1)]
        got = list(zip(z[2::2], z[3::2]))
        want = [(x[3] << 31 | x[4] << 30 | x[1] & 0xFFFFFFF, x[2] & 0xFFFFFFFF) for x in u[:20]]
        o = z[:2] == [len(u), nf] and got == want
        print(f"follow: loop {k}: {z[0]} updates and {z[1]} fires counted, the log's first 20: {'ok' if o else 'FAIL'}")
        ok &= o
    # the players on those writes, to the DAC words
    ch = {}
    for i, tb in enumerate(fo["tabs"]):
        words = [w for t, w in fo["cmds"] if t == i]
        sched = list(zip(g["arr"][i][-len(words):], words))
        t0 = min(t for t, _ in sched) - 10
        bw = [(t, b, wd >> b & 1) for (k, t, we, wd), m in zip(g["bw"], g["bw_m"]) if k == i and lo <= m < hi for b in range(16) if we >> b & 1]
        extra = [(t, drv.cmd_slot(0, d)) for t, _, d in sw] if i == 0 else []
        end = max(fo["D"] + fo["n"] * K["nblk"], fo["S"] + 6000) + 300
        p = model_tone(tb, sorted(sched + extra), t0, end, [], [], {}, bw)
        res = types.SimpleNamespace(pulses=[r[1] for r in p.log if r[0] == "pulse"])
        fl = p.flags
        o = q[2 * i] & 0xFF == 0 and not (fl.late or fl.underrun or fl.stale or fl.overlap) and q[2 * i + 1] == len(res.pulses)
        gains = {e.gain for e in res.pulses}
        print(f"follow: tone {i}: {q[2 * i + 1]} pulses (model {len(res.pulses)}), {len(gains)} different gains, flags 0x{q[2 * i] & 0xFF:X} (model {fl}): {'ok' if o else 'FAIL'}")
        ok &= o
        ch.setdefault(P["tones"][i]["channel"], []).append((t0, expected_tone(res, t0, envs[i], end + 200)))
    if not ok:
        fails.append("follow: loops, counters or flags")
    dac_phase(c, P, g, hi, ch, "follow: the drive steered and answered by the readout", fails)


# ---------------------------------------------------------------- trigger outputs ([[triggers]])
TRG = dict(T=9000, slots=(5, 3), bit=3, wait=3000)       # wait: the length of the block in which the result bit arrives
TRIG_NEG = dict(      # Q2_TRIG_NEG=<key>: the change to the generated or copied RTL
    late=("q2_core_CORE.sv", ".DLY(", ".DLY(1 + "),                                       # pins one clock late
    glitch=("src/q2_dig.sv", "   end else\n      last <= left == 16'd1;",
            "   end else begin\n      last <= left == 16'd1; if (left == 16'd1) lv <= '0; end"),   # low in a record's last clock
    pins=("src/q2_dig.sv", "s_wave_tdata[96 +: NP]", "{s_wave_tdata[96 +: NP-1], s_wave_tdata[96 + NP - 1]}"))   # pins turned by one


def trig_tables(t):
    """Block 0: records of 1 to 5 clocks right after one another, a pattern from slot 0, a length that is no whole
    clock, gaps; three times, then block 1, which branches on result bit 3: block 2 or block 3. Block 4: one clock on, one off, and
    forty records of one clock back to back."""
    full = (1 << len(t["pins"])) - 1
    tb = Tables(drv.default_cfg())
    p = [tb.pulse(gain=g & full, dur=d) for g, d in ((1, 16), (2, 16), (3, 48), (7, 32), (4 | 1, 100), (0, 16))]
    sl = tb.pulse(gain=Slot(0), dur=80)
    tb.block([(p[0], 0), (p[1], 1), (p[2], 2), (sl, 5), (p[3], 10), (p[0], 20), (p[4], 30)], length=40, reps=3, next=Fixed(1))
    tb.block([], length=TRG["wait"], next=Lookup((TRG["bit"],), (2, 3)))
    tb.block([(p[2], 0)], length=40, next=Fixed(4))
    tb.block([(p[3], 0), (p[1], 6)], length=40, next=Fixed(4))
    one = [tb.pulse(gain=k & full, dur=16) for k in range(8)]
    tb.block([(p[0], 2 * j) for j in range(8)] + [(one[(3 * j + j // 7) % 8], 20 + j) for j in range(40)], length=70)
    return tb


def trig_seq():
    """A sequence as an experiment gives it (qick.qick2.seq): triggers before, over and after pulses, one swept, two on one
    output that overlap, one that counts from the final readout, a gate that stays on past the shot's last pulse."""
    ro, t0, t1 = DESC["readouts"][0]["name"], DESC["triggers"][0], DESC["triggers"][-1]
    return dict(ro=dict(gen=DESC["tones"][1]["name"], ch=ro, freq=600.0, gain=0.5, length=0.2, trig_offset=0.1, windows=2,
                        **{"with": [dict(type="trigger", out=t0["name"], pins=[1], length=0.1, at=-0.05)]}),
                seq=[dict(type="delay", t=0.3),
                     dict(type="trigger", out=t0["name"], pins=[t0["pins"][0]], length=0.05, at=-0.2),
                     dict(type="pulse", name="a", gen=DESC["tones"][0]["name"], style="const", freq=1800.0, gain=0.4, length=0.1),
                     dict(type="trigger", out=t0["name"], pins=[0, 1], length={"sweep": [0.02, 0.2]}),
                     dict(type="trigger", out=t0["name"], pins=[0], length=0.1, at={"sweep": [0.05, 0.15]}),
                     dict(type="trigger", out=t1["name"], length=2.0, at=0.01),
                     dict(type="delay", t=0.2)],
                steps=3, reps=1, relax=0.5)


def trig_phase(c, P, v, reg, gdir, npush):
    """Case "trig": (a) tables and commands through the registers and the software port, with tone 0 playing at the same player
    time; the pins forced and inverted; (b) with a conductor and a readout: a sequence compiled by qick.qick2.seq, played by the
    program every experiment uses (slab/board-tests/qick2/sw/s3_seq.c)."""
    from qick.qick2 import trig, seq, top
    out = dict(tabs=[], cmds=[])
    v.mark("trig_load")
    if c.get("conductor"):
        v.w(reg["cond"] + 0x00, 0)

    def load(region, tb, ledger):
        v.w(region + drv.CTRL, 1)
        for kind, off, val in (drv.load_ops(tb, ledger=True) if ledger else drv.load_ops(tb)):
            if kind == "w":
                v.w(region + off, val)
            else:
                v.p(region + drv.STATUS, 0, 0)
        v.w(region + drv.CTRL, 0)
    for t in P["triggers"]:
        tb = trig_tables(t)
        out["tabs"].append(tb)
        load(reg[f"tplayer{t['index']}"], tb, False)
        for off in ("ID", "INFO", "INVERT", "FORCE", "STATUS"):
            v.r(reg[f"dig{t['index']}"] + trig.REGS[off])
    tb0 = Tables(drv.default_cfg(ledger=FRAMES_ON))
    tb0.pulse(freq=0x0A3D70A4, gain=30000, env=0, dur=4 * L)
    tb0.block([(0, 0)], length=20)
    out["tone"] = tb0
    load(reg["player0"], tb0, FRAMES_ON)
    v.w(reg["sys"] + 0x10, 1)
    v.g(400)
    v.mark("trig_run")
    T = TRG["T"]
    out["words"] = {}
    for t in P["triggers"]:
        k = t["index"]
        out["words"][k] = [drv.cmd_slot(0, TRG["slots"][k % 2]), drv.cmd_start_at(0, T), drv.cmd_bits(1 << TRG["bit"], (k % 2) << TRG["bit"])]
    tg = {t["index"]: t["target"] for t in P["triggers"]}
    # the result bits go once the blocks that branch on them have begun (a bit written before its block is stale)
    for i, w in ([(tg[k], w) for k, ws in out["words"].items() for w in ws[:2]] + [(0, drv.cmd_start_at(0, T)), (0, None)]
                 + [(tg[k], ws[2]) for k, ws in out["words"].items()]):
        if w is None:
            v.g(T + 300)
            continue
        for k in range(6):
            v.w(reg["cmd"] + 4 * k, (w >> (32 * k)) & 0xFFFFFFFF)
        v.w(reg["cmd"] + 0x18, i)
        v.w(reg["cmd"] + 0x1C, 1)
    out["cmds"] = [(0, drv.cmd_start_at(0, T))]
    v.p(reg["cmd"] + 0x20, 2, 1)
    v.g(T + TRG["wait"] + 600)
    v.mark("trig_done")
    for t in P["triggers"]:
        r = reg[f"tplayer{t['index']}"]
        v.w(r + drv.SNAP, 1)
        v.p(r + drv.STATUS, 1, 0)
        for x in (drv.FLAGS, drv.NPULSE):
            v.r(r + x)
    d0 = reg["dig0"]
    np0 = len(P["triggers"][0]["pins"])
    v.w(d0 + trig.REGS["FORCE"], 3 | 1 << 16)                       # pin 0 high, pin 1 low
    v.w(d0 + trig.REGS["INVERT"], 1 << (np0 - 1))                    # the last pin active low
    v.n(20)
    v.r(d0 + trig.REGS["STATUS"])
    v.w(d0 + trig.REGS["FORCE"], 0)
    v.w(d0 + trig.REGS["INVERT"], P["triggers"][0]["inv"])
    v.n(20)
    v.r(d0 + trig.REGS["STATUS"])
    if not (c.get("conductor") and P["readouts"]) or os.environ.get("Q2_TRIG_NEG"):
        return out
    # (b) the envelopes are kept short (32 words) so that their load does not take the bench's time
    d = copy.deepcopy(DESC)
    for t in d["tones"]:
        t["generator"]["env_words"] = 32
    q2 = top.Qick2Core(None, d)
    plan = seq.Plan(d, trig_seq(), q2.player_cfg)
    ch = plan.chunks[0]
    assert len(plan.chunks) == 1 and len(plan.trigs) == min(2, len(P["triggers"]))
    kb = c["conductor"]["memory_kb"]
    prefix = os.path.join(v.work, "s3_seq")
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), prefix, os.path.join(REPO, "slab", "board-tests", "qick2", "sw", "s3_seq.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    words = words + [0] * (seq.EVENTS // 4 - len(words)) + ch.events
    v.mark("tseq_load")
    for t, e in plan.envelopes.items():
        v.w(reg[f"gen{t}"] + 0x00, 0)
        v.w(reg[f"gen{t}"] + 0x04, 1)
        for x in e:
            v.w(reg[f"env{t}"], ((int(round(x.imag)) & 0xFFFF) << 16) | (int(round(x.real)) & 0xFFFF))
        v.w(reg[f"gen{t}"] + 0x04, 0)
    for i, tb in ch.tables.items():
        load(reg[f"player{i}"] if i < len(P["tones"]) else reg[f"tplayer{i - P['triggers'][0]['target']}"], tb, FRAMES_ON and i < len(P["tones"]))
    for i, (pinc, phase, ns, thr, wen) in enumerate(ch.templates):
        ro_template(v, reg["ro0"], i, pinc, phase, ns - 1, thr=thr)
    load_program(v, reg["cond"], words, ch.params(1), kb * 1024)
    v.mark("tseq_run")
    v.w(reg["cond"] + 0x00, 1)
    v.p(reg["cond"] + 0x04, 1, 1)
    v.n(2500)
    v.mark("tseq_done")
    for t in P["triggers"]:
        r = reg[f"tplayer{t['index']}"]
        v.w(r + drv.SNAP, 1)
        v.p(r + drv.STATUS, 1, 0)
        for x in (drv.FLAGS, drv.NPULSE):
            v.r(r + x)
    out.update(plan=plan, prog=words)
    return out


def trig_check(c, P, g, reads, trg, envs, arr_all, fails):
    """The pins' changes, cycle for cycle, against the emulator; the DAC word of the same player time in the same cycle."""
    from qick.qick2 import trig, top_emu
    lat, off = DESC["timing"]["dac_latency"], DESC["timing"]["player_time_offset"]
    bad = [x for x in g.get("pin", []) if "x" in x[2].lower() and x[3] > 0]
    first = {k: next(x for x in g["pin"] if x[0] == k) for k in range(len(P["triggers"]))}
    idle0 = all(first[t["index"]][2] == format(t["inv"], "0%db" % len(t["pins"])) for t in P["triggers"])
    print(f"trig: pins idle from the first clock on: {'ok' if idle0 else 'FAIL'}; unknown levels: {len(bad)}")
    if not idle0 or bad:
        fails.append("trig: idle levels")
    rr = [x for _, x in reads("trig_load")]
    ok = True
    for t in P["triggers"]:
        x = rr[5 * t["index"]:5 * t["index"] + 5]
        ok &= x == [trig.DIG_ID, len(t["pins"]) | DESC["triggers"][t["index"]]["delay_clocks"] << 8, t["inv"], 0, t["inv"]]
    rr = [x for _, x in reads("trig_done")]
    np0, inv0 = len(P["triggers"][0]["pins"]), P["triggers"][0]["inv"]
    ok &= rr[-2] == (1 | 1 << (np0 - 1) if np0 > 2 else rr[-2]) and rr[-1] == inv0
    print(f"trig: registers of the pins' block, forced and inverted levels: {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("trig: registers")

    def pins(mark0, mark1, k):
        lo, hi = g["marks"].index(mark0) + 1, g["marks"].index(mark1) + 1
        return [(int(t), int(x, 2)) for i, t, x, m in g["pin"] if i == k and lo <= m < hi]

    def compare(what, got, want):
        o = got == want and len(want) > 0
        j = next((j for j, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
        print(f"trig: {what}: {len(got)} changes of the pins, times and levels equal to the emulator's: {'ok' if o else 'FAIL'}"
              + ("" if o else f"; first difference at {j}: {got[j:j + 2]}, want {want[j:j + 2]}"))
        if not o:
            fails.append("trig: " + what)
    lo = g["marks"].index("trig_run") + 1
    T = TRG["T"]
    if os.environ.get("Q2_TRIG_NEG") == "emulator":
        lat += 1                                                    # a wrong prediction
    for t in P["triggers"]:
        k = t["index"]
        arr = [int(x[1]) for x in g["tarr"] if x[0] == k and x[3] == lo]
        res = Player(trg["tabs"][k]).run(T + TRG["wait"] + 500 - arr[0] + 10, drv.cmd_inputs(list(zip(arr, trg["words"][k])), trg["tabs"][k].cfg, arr[0] - 10))
        res.t0 = arr[0] - 10
        want = [(x + lat, lv) for x, lv in trig.edges(trig.records(res), len(t["pins"]), t["inv"])]
        compare(f"{t['name']}, tables and software commands", pins("trig_run", "trig_done", k), want)
        fl, npl = rr[2 * k:2 * k + 2]
        o = fl & 0xFF == 0 and npl == len(res.pulses) and not res.flags.any()
        print(f"trig: {t['name']}: flags 0x{fl:X}, pulses {npl} (emulator {len(res.pulses)}): {'ok' if o else 'FAIL'}")
        if not o:
            fails.append(f"trig: flags of {t['name']}")
    dk = P["dac_blocks"].index(c["channels"][0]["dac"])
    dac = g["dac_ep"][g["ep_of_mark"][lo]].get(dk, {})
    d0 = min((t for t in dac if t >= T), default=None)
    p0 = pins("trig_run", "trig_done", 0)[0][0]
    print(f"trig: a pulse and a trigger for player time {T}: first DAC word at +{None if d0 is None else d0 - T}, pin at +{p0 - T}: {'ok, same clock' if d0 == p0 else 'FAIL'}")
    if d0 != p0:
        fails.append("trig: pin and DAC word not in the same clock")
    if "plan" not in trg:
        return
    lo, hi = g["marks"].index("tseq_run") + 1, g["marks"].index("tseq_done") + 1
    ch = trg["plan"].chunks[0]
    em = top_emu.Q2Emu(DESC)
    for i, tb in ch.tables.items():
        em.tables(i, (tb.cfg, tb))
    for i, (pinc, phase, ns, thr, wen) in enumerate(ch.templates):
        em.template(P["readouts"][0]["name"], i, pinc, phase, ns - 1, thr=thr)
    em.measure_with(lambda w: 0)
    mk = [m for m, k in zip(g["cmark"], g["cmark_m"]) if lo <= k < hi]
    r = em.run_aligned(trg["prog"], 0, mk[0], params=ch.params(1), until=mk[0] + sum(x["period"] for x in ch.rows) + 4000)
    for t in P["triggers"]:
        ev = {}
        for b, x in enumerate(t["pins"]):
            for tm, lv in r.pins.get(x, []):
                ev.setdefault(tm, []).append((b, lv))
        want, cur = [], t["inv"]
        for tm in sorted(ev):
            for b, lv in ev[tm]:
                cur = cur & ~(1 << b) | lv << b
            want.append((tm + off + lat - DESC["timing"]["dac_latency"], cur))
        compare(f"{t['name']}, a sequence of seq.py played by the conductor", pins("tseq_run", "tseq_done", t["index"]), want)
        # and against the description itself, without the player model
        direct, at = [], mk[0]
        for x in ch.rows:
            direct += [(at + a, p["dur"] // 16, p["gain"]) for i, a, p in x["pulses"] if i == t["target"]]
            at += x["period"]
        o = [(a + off + lat, lv) for a, lv in trig.edges(sorted(direct), len(t["pins"]), t["inv"])] == want
        print(f"trig: {t['name']}: the emulator's edges are the plan's: {'ok' if o else 'FAIL'}")
        if not o:
            fails.append("trig: plan and emulator")
    fl = [x & 0xFF for _, x in reads("tseq_done")[0::2]]
    print(f"trig: player flags after the sequence {fl}: {'ok' if not any(fl) else 'FAIL'}")
    if any(fl):
        fails.append("trig: flags after the sequence")


def stream_check(c, P, g, reads, strm, envs, arr_all, pushed, fails):
    class Early(dict):
        def get(self, k, d=None):
            return -1                                 # everything is there in time
    ld = [val for _, val in reads("stream_load") if val is not None]
    rr = [val for _, val in reads("stream_done")]
    npl = {}
    ch_exp = {}
    for t in P["tones"]:
        i = t["index"]
        tb, data, _ = strm["cases"][i]
        n_start = [k for k, w in enumerate(pushed[i]) if w == drv.cmd_start_at(0, ST_START)][0]
        arr = arr_all[i][n_start]
        if arr >= ST_START:
            fails.append(f"stream case tone {i}: the start command came at {arr}, after its time {ST_START}")
            return print(fails[-1] + ": FAIL")
        t0 = arr - 10
        p = sm.StreamPlayer(tb, [data] * (i + 1), stream=[1], opens={0: i})
        p.rd = sm.TraceReader([data] * (i + 1), Early(), Early())
        inp = drv.cmd_inputs([(arr, pushed[i][n_start])], drv.default_cfg(), t0)
        for k in range(ST_START - t0 + ST_WAIT + 1400):
            p.step(inp.get(k) if isinstance(inp, dict) else inp[k] if k < len(inp) else None)
        res = types.SimpleNamespace(pulses=[r[1] for r in p.log if r[0] == "pulse"])
        npl[i] = len(res.pulses)
        fl = p.flags
        if fl.late or fl.underrun or fl.overlap or fl.stale:
            print(f"case stream, tone {i}: the model has flags {fl}")
        ch_exp.setdefault(t["channel"], []).append((expected_tone(res, t0, envs[i], ST_START + ST_WAIT + 1700), fl))
    for ci, ex in ch_exp.items():
        s = np.clip(np.sum([e for e, _ in ex], axis=0), -32768, 32767)
        dk = P["dac_blocks"].index(c["channels"][ci]["dac"])
        dac_compare(f"case stream, channel {c['channels'][ci]['name']} ({sum(npl[t['index']] for t in P['tones'] if t['channel'] == ci)} pulses)",
                    s, g["dac"].get(dk, {}), fails)
    nt = len(P["tones"])
    ok = ld[-2:] == [0x51325354, 0x01101000 | nt] and rr[0] == 1 and rr[1] == (1 << nt) - 1 and rr[2] == strm["bursts"]
    print(f"stream registers: ID, INFO {[hex(x) for x in ld[-2:]]}, STATUS 0x{rr[0]:X}, READY 0x{rr[1]:X}, BURSTS {rr[2]} "
          f"(want {strm['bursts']}): {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("stream registers")
    for t in P["tones"]:
        i = t["index"]
        f_, n_, s_ = (0xFFFFFFFF if x is None else x for x in rr[3 + 3 * i:6 + 3 * i])      # None: undefined bits
        fl = ch_exp[t["channel"]][[x["index"] for x in P["tones"] if x["channel"] == t["channel"]].index(i)][1]
        want = int(fl.late) | int(fl.overlap) << 1 | int(fl.stale) << 2 | int(fl.underrun) << 3
        okp = (f_ & 0xFF) == want and not want & 0xD and n_ == npl[i] and s_ & 7 == 0
        print(f"   tone {i}: flags 0x{f_ & 0xFF:X} (model 0x{want:X}), pulses {n_} (model {npl[i]}), STREAM 0x{s_:X}: {'ok' if okp else 'FAIL'}")
        if not okp:
            fails.append(f"stream case tone {i}")


def ro_phase(c, P, v, reg, load_tables, progs, push, envs):
    """Readout case (PS only): templates and weights loaded through q2_ro's registers; the
    readout tone played (looped back into the ADC by the bench); windows pushed through the
    command port: a boxcar window on the pulse, a weighted one back to back with odd start
    and length, two one-word-short ones back to back, then a late one, an overlapping one,
    and QD + 1 queued at once (the last is dropped; QD the window queue, 4 by default). Every result
    is read from the FIFO."""
    r0 = P["readouts"][0]
    base, tgt = reg["ro0"], r0["target"]
    rng = np.random.default_rng(11)
    load_tables("ro")
    v.mark("ro_load")
    tpl = {}
    tpl[0] = ro_template(v, base, 0, 4 * RO_F, RO_PHASE, 127, thr=RO_THR)
    tpl[1] = ro_template(v, base, 1, 4 * RO_F + 0x123457, 0x4000_0000, 200, wen=1, waddr=5, thr=12345)
    tpl[2] = ro_template(v, base, 2, 0x12345679, 0x0BAD_F00D, 7, thr=-5)
    nwt = 64
    wts = [int(x) for x in rng.integers(0, 1 << 32, nwt, dtype=np.uint64)]
    v.w(base + 0x30, 0)
    for wv in wts:
        v.w(base + 0x34, wv)
        v.p(base + 0x04, 10, 0)
    v.r(base + 0x08)                                   # INFO
    tr = P["tones"][[t["k"] for t in P["tones"]].index(1)]["index"] if len(P["tones"]) > 1 else 0
    v.g(RO_BASE)                                       # after the loads (they end near 92000 in s3)
    v.mark("ro_cmds")
    T = RO_BASE + 2501                                  # odd: window starts at both lane halves
    push(tr, drv.cmd_slot(0, 20000))
    push(tr, drv.cmd_start_at(progs["ro"][tr][1][1], T + DESC["timing"]["player_time_offset"]))
    wins = [(0, T + 68, 0, 0x8001), (1, T + 100, 3, 0x0002), (2, T + 161, 1, 0x0003), (2, T + 165, 0, 0x0004)]
    for tp, tw, sb, tg in wins:
        push(tgt, ro_word(tp, tw, sb, tg))
    v.g(T + 600)
    for tg in (5, 6):                                  # late, then overlapping
        push(tgt, ro_word(0, T + 200, 0, tg))
    v.mark("ro_queue")
    T3 = T + 9000
    for q in range(RO_QD + 1):                         # QD + 1 at once: the last is dropped
        push(tgt, ro_word(2, T3 + 40 * q, 0, 7 + q))
    v.g(T3 + 600 + 40 * RO_QD)
    v.mark("ro_done")
    for off in (0x04, 0x0C, 0x38, 0x3C):
        v.r(base + off)
    v.r(reg["sys"] + 0x20)
    ro_read_results(v, base, 6 + RO_QD)
    v.r(base + 0x04)                                   # FIFO now empty
    v.w(reg["sys"] + 0x10, 2)                          # clear the flags (also the readout's)
    v.n(20)
    v.mark("ro_clear")
    v.r(base + 0x04)
    v.r(reg["sys"] + 0x20)
    return dict(tpl=tpl, wts=wts, T=T, wins=wins, tgt=tgt)

AVG_NB, AVG_NR, AVG_M, AVG_SH, AVG_REPS = 8, 4, 2, 7, 3
AVG_THR = (1 << 47) - 1          # template 1: a threshold no window reaches (the averaged windows' bits are 0)
AVG_PS_T = 20000                 # the PS's own windows after the conductor's run (system time, after a time zero)


def avg_read6(v, a, space, idx):
    v.w(a + 0x20, (space << 28) | idx)
    for k in range(6):
        v.r(a + 0x24 + 4 * k)


def avg_phase(c, P, v, reg, progs, push, gdir, load_tables=None):
    """Averaging case (readouts[0].averager): q2_avg configured through its registers, RMODE set
    so the averaged windows' results skip the FIFO, a time zero (known times), then the
    conductor runs sw/s3_avg.c: REPS round-robin sweeps of the readout pulse's gain over NROWS
    rows, each sweep inside a feedback round (a first window with bit 1, the averaged windows,
    a last window with bit 0; the program writes the result word to MARK). Then the PS pushes
    windows that are late, beyond the rows (p >= NROWS), ignored (tag[15], odd T and sub 3)
    and overlapping. Every counter, row header and entry is read back, then a clear."""
    kb = c["conductor"]["memory_kb"]
    sw = os.path.join(Q2, "sw")
    prefix = os.path.join(v.work, "s3_avg")
    subprocess.run([os.path.join(sw, "build.sh"), prefix, os.path.join(sw, "s3_avg.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    r0 = P["readouts"][0]
    base, tgt, a, cr = reg["ro0"], r0["target"], reg["avg0"], reg["cond"]
    if load_tables:                                     # the loop case did not run before (Q2_CASES): its tables are not in yet
        load_tables("loop")
    v.mark("avg_load")
    tpl0 = ro_template(v, base, 0, 4 * RO_F, RO_PHASE, 127, thr=RO_THR)
    tpl1 = ro_template(v, base, 1, 4 * RO_F, RO_PHASE, 127, thr=AVG_THR, trace=1)
    v.w(base + 0x5C, 1)                                 # RMODE: averaged windows' results skip the FIFO
    v.w(a + 0x00, 0)
    for off, val in ((0x10, AVG_NB), (0x14, AVG_NR), (0x18, AVG_M), (0x1C, AVG_SH)):
        v.w(a + off, val)
    v.w(a + 0x04, 1)                                    # clear
    v.p(a + 0x08, 1, 0)
    v.w(a + 0x00, 1)
    v.r(a + 0x08)                                       # STATUS: configuration valid
    v.r(a + 0x0C)                                       # INFO
    v.w(cr + 0x00, 0)
    v.w(cr + 0x08, 0)
    for w in words:
        v.w(cr + 0x0C, w)
        v.p(cr + 0x04, 2, 0)
    br = progs["loop"][loop_tones(P)[-1]][1][1]         # the readout tone's block, as loop_phase gives s3_reset.c
    v.w(cr + 0x20, br | (AVG_NR << 8) | (AVG_REPS << 16))
    v.w(reg["sys"] + 0x10, 1)                           # time zero: the PS windows below need known times
    v.g(1000)
    v.r(base + 0x0C)                                    # NRES before
    v.mark("avg_run")
    v.w(cr + 0x00, 1)
    v.p(cr + 0x04, 1, 1)                                # DONE
    v.n(300)
    v.g(AVG_PS_T)
    v.mark("avg_ps")
    T = AVG_PS_T
    ps = [(1, T + 60, 0, 2),                            # late: arrives after its start
          (1, T + 3000, 0, AVG_NR + 3),                 # row beyond NROWS
          (1, T + 4001, 3, 0x8000),                     # ignored (tag[15]); odd T, sub 3: 17 trace samples
          (1, T + 5000, 0, 0),                          # accepted, row 0
          (1, T + 5010, 0, 3)]                          # overlaps the previous one: counted late
    for tp, tw, sb, tg in ps:
        push(tgt, ro_word(tp, tw, sb, tg))
    v.g(T + 7000)
    v.mark("avg_done")
    v.r(a + 0x08)
    for idx in (0, 1):
        avg_read6(v, a, 2, idx)
    for p_ in range(AVG_NR):
        avg_read6(v, a, 1, p_)
    for e in range(AVG_NR * AVG_NB):
        avg_read6(v, a, 0, e)
    v.r(base + 0x0C)                                    # NRES after
    v.r(cr + 0x04)
    v.r(base + 0x04)
    v.mark("avg_fifo")
    nfifo = 2 * AVG_REPS + 1                            # the feedback windows and the PS's tag[15] window
    ro_read_results(v, base, nfifo)
    v.r(base + 0x04)                                    # empty now
    v.mark("avg_clear")
    v.w(a + 0x04, 1)
    v.p(a + 0x08, 1, 0)
    avg_read6(v, a, 1, 0)
    avg_read6(v, a, 0, 0)
    avg_read6(v, a, 2, 0)
    v.w(base + 0x5C, 0)                                 # RMODE back to 0 for the next phases
    return dict(words=words, tpl={0: tpl0, 1: tpl1}, ps=ps, tgt=tgt, nfifo=nfifo, br=br, progs=progs["loop"])


def avg_check(c, P, g, reads, avg, fails):
    """Readout trace and decision events against the readout model; EVD measured; the averager's
    every counter, header and entry against avg_model.py fed with the model trace; the result
    words and the FIFO against the readout model; RMODE."""
    r0 = P["readouts"][0]
    k = r0["index"]
    marks = g["marks"]
    lo, hi = marks.index("avg_run") + 1, marks.index("avg_done") + 1
    ep = g["ep_of_mark"][lo]
    d = g["adc_ep"][ep].get(P["adc_blocks"].index(r0["adc"]), {})
    xd = {ts // 2: [((wv >> (16 * j)) & 0xFFFF) - (65536 if (wv >> (16 * j)) & 0x8000 else 0) for j in range(8)]
          for ts, wv in d.items() if ts % 2 == 0}
    arrs = [a for a, m in zip(g.get("roarr", {}).get(k, []), g.get("roarr_m", {}).get(k, [])) if lo <= m <= hi]
    trl = [t for t, m in g.get("rotr", {}).get(k, []) if lo <= m <= hi]
    evl = [(t, e) for t, e, m in g.get("roev", {}).get(k, []) if lo <= m <= hi]
    cfg = rm.Cfg(L=8, CPLX=0, W=1, NW=10, QD=RO_QD)
    t0 = min(a["t"] for a in arrs) - 4
    t1 = max(max(a["t"], a["S"] + ((a["sub"] + a["nm1"]) >> 3)) for a in arrs) + 400
    x = np.array([xd.get(t, [0] * 8) for t in range(t0, t1)], dtype=np.int64)
    arr = {a["t"]: dict(a) for a in arrs}
    starts, faults = rm.control(arr, t0, t1 - t0 - 40, cfg)
    mtr, mres, nsamp = [], [], []
    for (A, r, late, ovl, seq) in starts:
        q = (r["sub"] + r["nm1"]) >> cfg.lg
        I, Q, (yI, yQ) = rm.integrate(x[A - t0:A - t0 + q + 1], A, r, [0] * 1024, cfg)
        mres.append(dict(tag=r["tag"], seq=seq, A=A, I=I, Q=Q, bit=int(I >= rm.wrap(r["thr"], 48)), late=late, ovl=ovl))
        if r.get("trace"):
            nsamp.append((r["tag"], r["S"] * 8 + r["sub"], q + 1))
            for m_ in range(q + 1):
                mtr.append(dict(t=A + m_ + cfg.lat("tr"), first=int(m_ == 0), last=int(m_ == q), tag=r["tag"],
                                I=int(yI[m_]), Q=int(yQ[m_]), ev=(1 if late else 2 if ovl else 0)))
    okt = [{kk: vv for kk, vv in t.items() if kk != "ev"} for t in mtr] == trl
    print(f"averaging: {len(arrs)} windows reached the readout, {sum(1 for a in arrs if a['trace'])} with trace; "
          f"{len(trl)} trace samples from the readout, model {len(mtr)}; equal (time, first, last, tag, I, Q): "
          f"{'ok' if okt else 'FAIL'}")
    if not okt:
        fails.append("averaging trace vs readout model")
        for a_, b_ in zip(trl, mtr):
            if a_ != {kk: vv for kk, vv in b_.items() if kk != "ev"}:
                print("   got ", a_, "\n   want", b_)
                break
    # trace samples per window: one per R clock the window covers (n0 = 8 S + sub)
    cnt = []
    for t in trl:
        if t["first"]:
            cnt.append(0)
        cnt[-1] += 1
    rule = [((n0 % 8) + 127) // 8 + 1 for _, n0, _ in nsamp]
    okn = cnt == [n for _, _, n in nsamp] == rule
    print(f"averaging: trace samples per window {sorted(set(cnt))} (128-sample windows; 16 when n0 is a multiple of 8, "
          f"17 otherwise: {sorted(set(rule))}): {'ok' if okn else 'FAIL'}")
    if not okn:
        fails.append("trace samples per window")
    # EVD: decision event (ev_dec != 0) to the window's first trace sample, R clocks. The events come
    # in the order of the model's late / overlapping windows; only those with trace have a first sample.
    firsts = [t["t"] for t in trl if t["first"]]
    tr_starts = [s_ for s_ in starts if s_[1].get("trace")]
    flagged = [s_ for s_ in starts if s_[2] or s_[3]]
    ev_win = []
    for (te, e), s_ in zip(evl, flagged):
        if s_[1].get("trace"):
            ix = next(i_ for i_, u in enumerate(tr_starts) if u is s_)
            ev_win.append((e, firsts[ix] - te if ix < len(firsts) else None))
    evd = sorted(set(dd for _, dd in ev_win))
    okev = (len(evl) == len(flagged) and [e for _, e in evl] == [1 if s_[2] else 2 for s_ in flagged]
            and len(ev_win) >= 2 and evd == [schema.AVG_EVD])
    print(f"averaging: decision events {[e for _, e in evl]} (1 late, 2 overlap) match the model's late and "
          f"overlapping windows; EVD measured on the real readout for those with trace {[e for e, _ in ev_win]}: "
          f"{evd} R clocks from the event to the window's first trace sample (q2_avg EVD = {schema.AVG_EVD}): "
          f"{'ok' if okev else 'FAIL'}")
    if not okev:
        fails.append("EVD")
    # the averager: avg_model fed with the model trace and the decision event at each first sample
    av = P["readouts"][0]["avg"]
    mdl = am.AvgModel(av["aw"], av["rb"])
    mdl.enable(AVG_NB, AVG_NR, AVG_M, AVG_SH)
    for t in mtr:
        mdl.step(1, t["first"], t["last"], t["tag"], t["I"], t["Q"], t["ev"] if t["first"] else 0)
    rr = [val for _, val in reads("avg_done")]
    st = rr[0]
    k_ = 1
    stat = [rr[k_ + 6 * j: k_ + 6 * j + 6] for j in range(2)]
    k_ += 12
    hdr = [rr[k_ + 6 * j: k_ + 6 * j + 6] for j in range(AVG_NR)]
    k_ += 6 * AVG_NR
    ent = [rr[k_ + 6 * j: k_ + 6 * j + 6] for j in range(AVG_NR * AVG_NB)]
    k_ += 6 * AVG_NR * AVG_NB
    nres1, cst, rost = rr[k_], rr[k_ + 1], rr[k_ + 2]
    want_stat = [mdl.status_words(), mdl.fs_words()]
    want_hdr = [mdl.header_words(p_) for p_ in range(AVG_NR)]
    want_ent = [mdl.entry_words(e) for e in range(AVG_NR * AVG_NB)]
    oks = stat == want_stat
    okh = hdr == want_hdr
    oke = ent == want_ent
    flags_st = (st >> 4) & 0xF
    okst = (st & 9) == 9 and flags_st == (mdl.f_satin | (mdl.f_satacc << 1) | (mdl.f_len << 2) | (mdl.f_abort << 3))
    print(f"averager: counters accepted/late/row/off/ignored {stat[0][:5]} (model {want_stat[0][:5]}), flags 0x{stat[0][5]:X} "
          f"(model 0x{want_stat[0][5]:X}): {'ok' if oks else 'FAIL'}")
    print(f"averager: row headers (count, seq, flags) {[h[:3] for h in hdr]} equal the model: {'ok' if okh else 'FAIL'}")
    print(f"averager: {len(ent)} entries (I, Q, I^2+Q^2 sums of {AVG_NR} rows x {AVG_NB} bins, M = {AVG_M}, SHIFT {AVG_SH}) "
          f"equal the model bit for bit: {'ok' if oke else 'FAIL'}; STATUS 0x{st:X}: {'ok' if okst else 'FAIL'}")
    s64 = lambda lo_, hi_: (((hi_ << 32) | lo_) ^ (1 << 63)) - (1 << 63)   # noqa: E731
    for p_ in range(AVG_NR):
        n_ = hdr[p_][0]
        if n_:
            mI = [s64(e[0], e[1]) / n_ for e in ent[p_ * AVG_NB:(p_ + 1) * AVG_NB]]
            print(f"   row {p_}: {n_} windows, mean I per bin {[round(v_) for v_ in mI]}")
    if not (oks and okh and oke and okst):
        fails.append("averager table")
        for j, (a_, b_) in enumerate(zip(ent, want_ent)):
            if a_ != b_:
                print(f"   entry {j}: got {a_} want {b_}")
                break
    # the sweep: the program's averaged windows (the first (NROWS + 2) REPS windows), mean |I| per row
    # must grow with the row's gain (s3_avg.c GAIN[] 6000 .. 24000; the DAC is looped back to the ADC)
    prog_w = mres[:(AVG_NR + 2) * AVG_REPS]
    mrow = [float(np.mean([abs(d_["I"]) for d_ in prog_w if not d_["tag"] & 0xC000 and d_["tag"] == p_]))
            for p_ in range(AVG_NR)]
    oksw = mrow[0] > 0 and all(abs(m_ / mrow[0] - (p_ + 1)) < 0.02 * (p_ + 1) for p_, m_ in enumerate(mrow))
    print(f"averaging: the program's rows, mean |I| per window {[round(m_) for m_ in mrow]} for gains "
          f"6000, 12000, 18000, 24000: in proportion 1 : 2 : 3 : 4 within 2 % (each row's gain reached its shots): {'ok' if oksw else 'FAIL'}")
    if not oksw:
        fails.append("averaging sweep")
    # result words: the conductor's marks after T0 (bit 1 from the first window, bit 0 from the last)
    cm = [mv for mv, mk in zip(g["cmark"], g["cmark_m"]) if lo <= mk <= hi]
    fb = [d_ for d_ in mres if d_["tag"] & 0xC000]
    want_w = []
    for j in range(AVG_REPS):
        first, last = fb[2 * j], fb[2 * j + 1]
        want_w.append((first["bit"] << (first["tag"] & 15)) | (last["bit"] << (last["tag"] & 15)))
    avb = [d_["bit"] for d_ in mres if not d_["tag"] & 0xC000 and d_["tag"] < AVG_NR]
    okw = cm[1:] == want_w and len(cm) == AVG_REPS + 1 and all(w_ & 2 for w_ in want_w)
    print(f"averaging: result words {cm[1:]} (want {want_w}: bit 1 from the round's first window, which "
          f"{AVG_NR} averaged windows with tags 0..{AVG_NR - 1} and bits {sorted(set(avb))} followed): {'ok' if okw else 'FAIL'}")
    if not okw:
        fails.append("result word with averaged windows inside a feedback round")
    # FIFO with RMODE: only the windows with tag[15:14] != 00
    fres = ro_results(reads("avg_fifo"))
    keep = [d_ for d_ in mres if d_["tag"] & 0xC000]
    nres0 = [val for _, val in reads("avg_load")][-1]
    okf = [dict(r_, seq=None) for r_ in fres] == [dict(tag=d_["tag"], ovl=d_["ovl"], late=d_["late"], bit=d_["bit"],
                                                       seq=None, A=d_["A"], I=d_["I"], Q=d_["Q"]) for d_ in keep] \
        and nres1 - nres0 == len(keep)
    print(f"readout with RMODE = 1: {len(fres)} FIFO results (the {len(keep)} windows with tag[15:14] != 00 of "
          f"{len(mres)}), NRES +{nres1 - nres0}; equal to the model (seq aside): {'ok' if okf else 'FAIL'}")
    if not okf:
        fails.append("RMODE FIFO")
    rc = [val for _, val in reads("avg_clear")]
    okc = rc[:6] == [0, 0, 0, 0, 0, 0] and rc[6:12] == [0] * 6 and rc[12:18] == [0] * 6
    print(f"averager clear: row 0 header, entry 0 and counters all zero: {'ok' if okc else 'FAIL'}")
    if not okc:
        fails.append("averager clear")
    # the emulator's averager bookkeeping on the same program
    from qick.qick2 import top_emu
    desc = json.load(open(os.path.join(g["gdir"], f"{c['name']}.q2.json")))
    em = top_emu.Q2Emu(desc)
    for t_ in P["tones"]:
        em.tables(t_["index"], avg["progs"][t_["index"]])
    for i_, tp in avg["tpl"].items():
        em.template(r0["name"], i_, tp["pinc"], tp["phase"], tp["nm1"], tp["wen"], tp["waddr"], tp["thr"], tp["trace"])
    em.averager(r0["name"], AVG_NB, AVG_NR, AVG_M, AVG_SH)
    def model(w):                                       # the n-th window of the program: the n-th at the readout
        d_ = mres[w.seq] if w.seq < len(mres) else None
        return (d_["I"], d_["Q"], d_["bit"]) if d_ else (0, 0, 0)
    em.measure_with(model)
    er = em.run_aligned(avg["words"], avg["br"] | (AVG_NR << 8) | (AVG_REPS << 16), cm[0])
    ea = er.avg.get(r0["name"], {})
    cnt_rtl = [h[0] for h in hdr]
    n_ps_acc = 1                                         # the PS's accepted window (row 0) is not in the program
    cnt_emu = list(ea.get("count", []))
    if cnt_emu:
        cnt_emu[0] += n_ps_acc
    oke2 = er.marks[1:] == cm[1:] and cnt_emu == cnt_rtl
    print(f"emulator (top_emu, same program): result words {er.marks[1:]}, per-row counts {cnt_emu} (plus the PS's "
          f"row-0 window) against the RTL's {cnt_rtl}: {'ok' if oke2 else 'FAIL'}")
    if not oke2:
        fails.append("emulator averaging")


# case "sweep" (sw/s3_sweep.c): two runs, (kind, row values); shots x reps; G cycles
SW_RUNS = [("length", [16, 48, 128]), ("delay", [0, 6, 30])]   # lengths: whole clocks (generator SR = 0)
SW_SHOTS, SW_REPS, SW_PERIOD, SW_GAP, SW_DLEN, SW_DGAIN, SW_RGAIN = 1, 2, 2000, 4, 32, 9000, 20000
SW_SIG_MIN = 500000          # median trace magnitude the readout tone must give (about 2.5e6 when it plays)
SW_MAXLEN = 16 * NENV        # the drive envelope's length (DAC samples)
SW_T0 = 3000                 # the conductor's runs start after this system time (a time zero first)
SW_LEAD = 3000               # G cycles from the program's time read to its first shot


class _VecRegion:
    """A register region of the bench: writes become vector writes."""

    def __init__(self, v, base):
        self.v, self.base = v, base

    def write(self, off, val):
        self.v.w(self.base + off, val)


class _VecCore:
    """Just enough of qick.qick2.top.Qick2Core for qick.qick2.sweep to write a multi-tone
    readout block's tone set through the bench's vectors (the library's own code path)."""

    def __init__(self, v, reg, desc, i):
        from qick.qick2 import top
        self.desc = desc
        self.regions = {f"gen{i}": _VecRegion(v, reg[f"gen{i}"]), f"env{i}": _VecRegion(v, reg[f"env{i}"])}
        self.fs_dac = desc["clocks"]["dac_fs_MSps"]
        self._top = top

    def tone(self, i):
        return next(t for t in self.desc["tones"] if t["index"] == i or t["name"] == i)

    def freq_word(self, f):
        return self._top.Qick2Core.freq_word(self, f)

    def matched_freq_words(self, f):
        return RO_F, (4 * RO_F) & 0xFFFFFFFF, None        # the bench's readout frequency

    def set_freq_word(self, tone, s):
        return self._top.Qick2Core.set_freq_word(self, tone, s)

    def load_tone_set(self, *a, **k):
        return self._top.Qick2Core.load_tone_set(self, *a, **k)


def sweep_readout_word(v, reg, tones):
    """The readout tone's pulse word for case "sweep", through qick.qick2.sweep.Sweep.readout_words
    as q2t06 calls it. A multi-tone readout block: tone set 0 is first silenced by the bench, so
    the readout pulse plays only if the library writes the set its word selects (MT_SWEEP holds
    the table the model uses for this case)."""
    from qick.qick2 import sweep as SW
    t = tones[1]
    if not t["multi"]:
        return RO_F
    i = t["index"]
    core = _VecCore(v, reg, DESC, i)
    nt = t["multi"]["count"]
    v.mark("sweep_set_silence")
    core.load_tone_set(i, 0, None, gains=[0.0] * nt, freq_words=[0] * nt)
    sw = SW.Sweep.__new__(SW.Sweep)
    sw.q2, sw.tro = core, i
    word, _ = sw.readout_words(0.0)
    tab = MT_TABS[i].copy()
    s_ = word % t["multi"]["sets"]
    for k_ in range(nt):
        tab.pinc[s_][k_], tab.phase[s_][k_], tab.gain[s_][k_] = RO_F, 0, (32767 if k_ == 0 else 0)
    if s_ != 0:
        for k_ in range(nt):
            tab.gain[0][k_] = 0
    MT_SWEEP[i] = tab
    return word


def sweep_tables(tones, ro_word=RO_F):
    """Tables of case "sweep": tone 0 the drive block of qick.qick2.sweep (gain slot 0, length
    slot 1), the readout tone (index 1) its readout block (gain slot 0, RO_DUR clocks, pulse word
    ro_word), the others as case "loop"."""
    from qick.qick2 import sweep as SW
    sw = SW.Sweep.__new__(SW.Sweep)
    out = []
    for t in tones:
        cfg = drv.default_cfg()
        if t["index"] == 0:
            out.append((cfg, sw.drive_tables("length", 0x0A3D70A4, SW_MAXLEN)))
        elif t["k"] != 0:
            out.append((cfg, sw.readout_tables("length", ro_word, RO_DUR * L)))
        else:
            out.append(tone_program(0, False))
    return out


def sweep_phase(c, P, v, reg, load_tables, progs, gdir):
    """Case "sweep": the tables of qick.qick2.sweep, the averager (NB x rows, M, SH), template 1
    (trace on, a threshold no window reaches), RMODE 1, a time zero, then per run of SW_RUNS the
    parameter block (qick.qick2.sweep.params), a run of s3_sweep.c to DONE, and every counter,
    header and entry read back; then a clear and RMODE 0."""
    from qick.qick2 import sweep as SW
    kb = c["conductor"]["memory_kb"]
    sw = os.path.join(Q2, "sw")
    prefix = os.path.join(v.work, "s3_sweep")
    subprocess.run([os.path.join(sw, "build.sh"), prefix, os.path.join(sw, "s3_sweep.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    tones = P["tones"]
    progs["sweep"] = sweep_tables(tones, sweep_readout_word(v, reg, tones))
    r0 = P["readouts"][0]
    base, a, cr = reg["ro0"], reg["avg0"], reg["cond"]
    load_tables("sweep")
    v.mark("sweep_load")
    tpl1 = ro_template(v, base, 1, 4 * RO_F, RO_PHASE, 127, thr=AVG_THR, trace=1)
    v.w(base + 0x5C, 1)
    v.w(cr + 0x00, 0)
    v.w(cr + 0x08, 0)
    for w in words:
        v.w(cr + 0x0C, w)
        v.p(cr + 0x04, 2, 0)
    mode = progs["sweep"][0][1][1] | (progs["sweep"][1][1][1] << 8)
    woff = 2 * ((DESC["timing"]["dac_latency"] + 17) // 2)
    nt = len(tones)
    runs = []
    v.w(reg["sys"] + 0x10, 2)                           # clear the flags (the averaging case's late windows)
    v.n(20)
    v.w(reg["sys"] + 0x10, 1)                           # time zero
    v.g(SW_T0)
    for j, (kind, vals) in enumerate(SW_RUNS):
        prm = SW.params(kind, vals, SW_SHOTS, SW_REPS, SW_PERIOD, woff, SW_GAP, SW_DGAIN, SW_DLEN, SW_RGAIN, SW_LEAD,
                        0, 1, r0["target"], nt)
        v.w(a + 0x00, 0)
        for off, val in ((0x10, AVG_NB), (0x14, len(vals)), (0x18, AVG_M), (0x1C, AVG_SH)):
            v.w(a + off, val)
        v.w(a + 0x04, 1)                                # clear
        v.p(a + 0x08, 1, 0)
        v.w(a + 0x00, 1)
        v.w(cr + 0x00, 0)
        v.w(cr + 0x08, kb * 1024 - 2048)                # the parameter block (sw/qick2.h Q2_PARAMS)
        for w in prm:
            v.w(cr + 0x0C, w)
            v.p(cr + 0x04, 2, 0)
        v.w(cr + 0x20, mode)
        v.mark(f"sweep{j}_run")
        v.w(cr + 0x00, 1)
        v.p(cr + 0x04, 1, 1)                            # DONE
        v.n(SW_PERIOD + 600)                            # the last shot's readout and window
        v.mark(f"sweep{j}_done")
        v.r(a + 0x08)
        for idx in (0, 1):
            avg_read6(v, a, 2, idx)
        for p_ in range(len(vals)):
            avg_read6(v, a, 1, p_)
        for e in range(len(vals) * AVG_NB):
            avg_read6(v, a, 0, e)
        v.r(cr + 0x18)                                  # MARK: the shot count
        runs.append(dict(kind=kind, vals=vals, prm=prm))
    v.mark("sweep_end")
    for i in range(2):
        v.w(reg[f"player{i}"] + drv.SNAP, 1)
        v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
        v.r(reg[f"player{i}"] + drv.FLAGS)
    v.r(reg["sys"] + 0x20)
    v.w(a + 0x04, 1)
    v.p(a + 0x08, 1, 0)
    v.w(base + 0x5C, 0)
    return dict(words=words, mode=mode, woff=woff, runs=runs, tpl1=tpl1, tables=progs["sweep"])


def sweep_check(c, P, g, reads, swp, envs, arr_all, pushed, fails):
    """Case "sweep": per run the conductor's pushes and the players' pulses against the plan, the
    averager against avg_model on the readout model's trace; the DAC words of channel 0 over both
    runs bit-exact against the player emulator and generator model."""
    from qick.qick2 import sweep as SW
    r0 = P["readouts"][0]
    k = r0["index"]
    marks = g["marks"]
    toff = DESC["timing"]["player_time_offset"]
    lo_all = marks.index("sweep0_run") + 1
    hi_all = marks.index("sweep_end") + 1
    ep = g["ep_of_mark"][lo_all]
    # 1. the players on every command of the sweep (arrival times logged by the bench)
    cp_all = [(g["cpush"][j], g["cpush_t"][j][0]) for j in range(len(g["cpush"])) if lo_all <= g["cpush_t"][j][1] < hi_all]
    n_before = {i: len(pushed[i]) + sum(1 for (tg, _), (_, mk) in zip(g["cpush"], g["cpush_t"]) if tg == i and mk < lo_all)
                for i in range(2)}
    words = {i: [w for (tg, w), _ in cp_all if tg == i] for i in range(2)}
    sched = {i: list(zip(arr_all[i][n_before[i]:], words[i])) for i in range(2)}
    t0p = min(a_ for i in sched for a_, _ in sched[i]) - 10
    tend = max(a_ for i in sched for a_, _ in sched[i]) + SW_PERIOD + 600   # the last start is up to a period ahead
    res_all, exps = {}, []
    for i in range(2):
        cfg, (tb, b) = swp["tables"][i]
        res_i = Player(tb).run(tend - t0p, drv.cmd_inputs(sched[i], cfg, t0p))
        res_i.t0 = t0p
        res_all[i] = res_i
        keep = MT_TABS.get(i)
        if i in MT_SWEEP:
            MT_TABS[i] = MT_SWEEP[i]                     # the tone set as the library wrote it for this case
        try:
            exps.extend(tone_exps(res_i, t0p, envs[i], tend, i))
        finally:
            if keep is not None:
                MT_TABS[i] = keep
    sm = np.clip(np.sum(exps, axis=0), -32768, 32767)
    dk = P["dac_blocks"].index(c["channels"][0]["dac"])
    dac_compare("sweep, channel 0 (drive pulses of the rows' lengths and delays, readout pulses)", sm,
                {t: wv for t, wv in g["dac_ep"][ep].get(dk, {}).items() if t >= t0p}, fails)
    # a record's time is the time in its startAt word (system time + player_time_offset), also for a
    # player that leads (it reaches that time earlier in system time; the DAC time is the same)
    pd = [(e.t + t0p - toff, e.gain, e.dur) for e in res_all[0].pulses]
    pr = [(e.t + t0p - toff, e.gain) for e in res_all[1].pulses]
    # 2. per run: the plan, the averager
    cm = [mv for mv, mk in zip(g["cmark"], g["cmark_m"]) if lo_all <= mk <= hi_all]
    ip = 0
    for j, run in enumerate(swp["runs"]):
        lo, hi = marks.index(f"sweep{j}_run") + 1, marks.index(f"sweep{j}_done") + 1
        rm_ = [mv for mv, mk in zip(g["cmark"], g["cmark_m"]) if lo <= mk <= hi]
        sw = SW.Sweep.__new__(SW.Sweep)
        sw.kind, sw.values, sw.p, sw.nsamp, sw.dph = run["kind"], run["vals"], run["prm"], 128, 0
        plan = sw.plan(rm_[0]) if rm_ else []
        n = len(plan)
        got_d, got_r = pd[ip:ip + n], pr[ip:ip + n]
        ip += n
        want_d = [(s_["t_drive"], s_["gain"], s_["length"]) for s_ in plan if s_["t_drive"] is not None]
        want_r = [(s_["t_readout"], s_["readout_gain"]) for s_ in plan]
        okp = got_d == want_d and got_r == want_r and len(rm_) == 2 and rm_[1] == n
        print(f"sweep {run['kind']} {run['vals']}: {n} shots (MARK {rm_[1:]}); drive (time, gain, length) and "
              f"readout (time, gain) per shot equal the plan (qick.qick2.sweep): {'ok' if okp else 'FAIL'}")
        print(f"   readout - drive start per row: {sorted({s_['t_readout'] - s_['t_drive'] for s_ in plan})} G")
        if not okp:
            fails.append(f"sweep {run['kind']}: shots")
            print(f"   drive pulses {len(got_d)} of {len(want_d)}, readout pulses {len(got_r)} of {len(want_r)}; "
                  f"drive {got_d}; readout {got_r}")
            for a_, b_ in zip(got_d + got_r, want_d + want_r):
                if a_ != b_:
                    print("   got ", a_, "\n   want", b_)
                    break
        # the averager on the readout model's trace of this run's windows
        d = g["adc_ep"][ep].get(P["adc_blocks"].index(r0["adc"]), {})
        xd = {ts // 2: [((wv >> (16 * q)) & 0xFFFF) - (65536 if (wv >> (16 * q)) & 0x8000 else 0) for q in range(8)]
              for ts, wv in d.items() if ts % 2 == 0}
        arrs = [a_ for a_, m in zip(g.get("roarr", {}).get(k, []), g.get("roarr_m", {}).get(k, [])) if lo <= m <= hi]
        trl = [t for t, m in g.get("rotr", {}).get(k, []) if lo <= m <= hi]
        cfg = rm.Cfg(L=8, CPLX=0, W=1, NW=10, QD=RO_QD)
        t0 = min(a_["t"] for a_ in arrs) - 4
        t1 = max(max(a_["t"], a_["S"] + ((a_["sub"] + a_["nm1"]) >> 3)) for a_ in arrs) + 400
        x = np.array([xd.get(t, [0] * 8) for t in range(t0, t1)], dtype=np.int64)
        starts, _ = rm.control({a_["t"]: dict(a_) for a_ in arrs}, t0, t1 - t0 - 40, cfg)
        mtr = []
        for (A, r, late, ovl, seq) in starts:
            q = (r["sub"] + r["nm1"]) >> cfg.lg
            I, Q, (yI, yQ) = rm.integrate(x[A - t0:A - t0 + q + 1], A, r, [0] * 1024, cfg)
            for m_ in range(q + 1):
                mtr.append(dict(t=A + m_ + cfg.lat("tr"), first=int(m_ == 0), last=int(m_ == q), tag=r["tag"],
                                I=int(yI[m_]), Q=int(yQ[m_]), ev=(1 if late else 2 if ovl else 0)))
        okt = [{kk: vv for kk, vv in t.items() if kk != "ev"} for t in mtr] == trl
        nr = len(run["vals"])
        mdl = am.AvgModel(r0["avg"]["aw"], r0["avg"]["rb"])
        mdl.enable(AVG_NB, nr, AVG_M, AVG_SH)
        for t in mtr:
            mdl.step(1, t["first"], t["last"], t["tag"], t["I"], t["Q"], t["ev"] if t["first"] else 0)
        rr = [val for _, val in reads(f"sweep{j}_done")]
        stat = [rr[1 + 6 * q: 7 + 6 * q] for q in range(2)]
        hdr = [rr[13 + 6 * q: 19 + 6 * q] for q in range(nr)]
        ent = [rr[13 + 6 * nr + 6 * q: 19 + 6 * nr + 6 * q] for q in range(nr * AVG_NB)]
        mark_rd = rr[13 + 6 * nr + 6 * nr * AVG_NB]
        oka = (stat == [mdl.status_words(), mdl.fs_words()] and hdr == [mdl.header_words(q) for q in range(nr)]
               and ent == [mdl.entry_words(q) for q in range(nr * AVG_NB)])
        cnts = [h[0] for h in hdr]
        okc = cnts == [SW_SHOTS * SW_REPS] * nr and stat[0][:4] == [n, 0, 0, 0] and mark_rd == n
        # the readout signal itself: the demodulated trace of every window of the run (RTL) must
        # carry the looped-back readout tone (a sweep whose readout pulse plays nothing -- e.g. a
        # multi-tone block's tone set never written -- passes every count above with zeros)
        mag = [abs(complex(t["I"], t["Q"])) for t in trl]
        sig = float(np.median(mag)) if mag else 0.0
        oks = sig >= SW_SIG_MIN
        print(f"sweep {run['kind']}: demodulated readout trace, median |I + jQ| per R clock {sig:.0f} "
              f"(>= {SW_SIG_MIN}): {'ok' if oks else 'FAIL'}")
        if not oks:
            fails.append(f"sweep {run['kind']}: no readout signal")
        print(f"sweep {run['kind']}: {len(arrs)} windows, trace equal to the readout model: {'ok' if okt else 'FAIL'}; "
              f"averager counters {stat[0][:5]}, per-row counts {cnts}, MARK {mark_rd} (want {n}); headers and "
              f"{len(ent)} entries equal avg_model bit for bit: {'ok' if oka and okc else 'FAIL'}")
        if not (okt and oka and okc):
            fails.append(f"sweep {run['kind']}: averager")
    rr = [val for _, val in reads("sweep_end")]
    okf = (rr[0] & 0xFF) == 0 and (rr[1] & 0xFF) == 0 and rr[2] == 0 and \
        not res_all[0].flags.late and not res_all[1].flags.late
    print(f"sweep: player FLAGS 0x{rr[0]:X}, 0x{rr[1]:X}, system FLAGS 0x{rr[2]:X}; emulator late "
          f"{res_all[0].flags.late, res_all[1].flags.late}: {'ok' if okf else 'FAIL'}")
    if not okf:
        fails.append("sweep flags")


TZJ_OLD, TZJ_NEW = 3000, 2000


def tz_phase(P, v, reg, push):
    """Time jump on each phase of R: for K = 0, 1 a window is queued for system time
    TZJ_OLD, then a time zero is requested from an aclk edge at R phase K (the bench reports
    the G edge it lands on: an R edge or not), before that time. The readout must reset (the
    queued window is dropped: no result with its tag, although the new time passes TZJ_OLD
    too), and a window queued after the jump for TZJ_NEW must give its result, at the
    same start (A) relative to its time as before the jump."""
    r0 = P["readouts"][0]
    base, tgt = reg["ro0"], r0["target"]
    # Template race (STATUS[11]): template 3 rewritten around the push of a window that uses
    # it, at several offsets; the bench logs every template write with the readout's
    # in-flight state, and the flag must equal "a write met a window in flight" per trial.
    ro_template(v, base, 3, 0x1234567, 0, 7)
    v.w(reg["sys"] + 0x10, 1)
    v.g(400)
    trials = []
    for order in ("before", "after"):
        for d in range(4):
            name = f"race_{order}{d}"
            v.mark(name)
            word = ro_word(3, 0, 0, 0x300 + len(trials))
            for kk in range(6):
                v.w(reg["cmd"] + 4 * kk, (word >> (32 * kk)) & 0xFFFFFFFF)
            v.w(reg["cmd"] + 0x18, tgt)
            if order == "before":
                v.w(base + 0x2C, 1)                    # TWRITE (template 3, as staged)
                v.n(d)
                v.w(reg["cmd"] + 0x1C, 1)              # PUSH (time 0: starts late; harmless)
            else:
                v.w(reg["cmd"] + 0x1C, 1)
                v.n(d)
                v.w(base + 0x2C, 1)
            v.n(60)
            v.mark(name + "_st")
            v.r(base + 0x04)
            v.w(base + 0x00, 2)                        # clear BADCMD / LOST / TRACE
            v.n(20)
            trials.append(name)
    # The AXI path cannot place a template write inside the ~13 ns a window is in flight
    # (a write and a push are at least one AXI transaction apart, and both paths take about
    # 20 ns), so two trials inject the table write at the in-flight clock from the bench
    # (windows tagged 0x04xx): the flag, its crossing and the status bit are tested there.
    for q in range(2):
        name = f"race_inject{q}"
        v.mark(name)
        push(tgt, ro_word(3, 0, 0, 0x400 + q))
        v.n(60)
        v.mark(name + "_st")
        v.r(base + 0x04)
        v.w(base + 0x00, 2)
        v.n(20)
        trials.append(name)
    out = []
    for K in (0, 1):
        v.mark(f"tzj{K}_zero")
        v.w(reg["sys"] + 0x10, 1)                      # a plain time zero first: known times
        v.g(400)
        v.r(base + 0x0C)                               # NRES before
        push(tgt, ro_word(2, TZJ_OLD, 0, 0x100 + K))   # queued for the old time
        v.g(1000)
        v.mark(f"tzj{K}_jump")
        v.a(K)
        v.w(reg["sys"] + 0x10, 1)                      # the jump (lands at a G edge of phase ~K)
        v.n(10)
        v.g(400)
        push(tgt, ro_word(2, TZJ_NEW, 0, 0x200 + K))
        v.g(TZJ_OLD + 1000)
        v.mark(f"tzj{K}_done")
        v.r(base + 0x0C)                               # NRES after
        out.append(K)
    v.mark("tzj_end")
    return dict(ks=out, tgt=tgt, trials=trials)


def tz_check(P, g, reads, tzj, fails):
    k = P["readouts"][0]["index"]
    marks = g["marks"]
    tw = g.get("rotw", [])
    seen = []
    okall = True
    for name in tzj["trials"]:
        m0 = marks.index(name) + 1
        race = any(inf for kk, inf, m in tw if kk == k and m == m0)
        nw = sum(1 for kk, inf, m in tw if kk == k and m == m0)
        st = reads(name + "_st")[0][1]
        flag = bool(st & 0x800)
        seen.append(race)
        okall &= (flag == race) and nw == 1
        print(f"template race {name}: template writes {nw}, one met a window in flight: {race}; "
              f"STATUS 0x{st:X} TRACE {flag}: {'ok' if flag == race and nw == 1 else 'FAIL'}")
    okb = any(seen) and not all(seen) and all(r for n, r in zip(tzj["trials"], seen) if "inject" in n)
    print(f"template race: the trials include races and clean writes: {'ok' if okb else 'FAIL'}")
    if not (okall and okb):
        fails.append("template race flag")
    tz = g.get("tz", [])
    rb = g.get("rorb_m", [])
    jumps = g.get("rojump", [])
    arrs = g.get("roarr", {}).get(k, [])
    pars = []
    for K in tzj["ks"]:
        mj, md = marks.index(f"tzj{K}_jump") + 1, marks.index(f"tzj{K}_done") + 1
        par = [p for p, m in tz if m == mj]
        tags = [tg for kk, tg, m in rb if kk == k and mj <= m <= md]
        nj = [t for kk, t, m in jumps if kk == k and m == mj]
        n0, n1 = (val for _, val in reads(f"tzj{K}_zero")[:1] + reads(f"tzj{K}_done")[:1])
        rec = [a for a in arrs if a["tag"] == 0x200 + K]
        ok = (len(par) == 1 and tags == [0x200 + K] and nj and n1 - n0 == 1 and len(rec) == 1
              and rec[0]["S"] == TZJ_NEW >> 1)
        pars += par
        print(f"time jump {K}: taken at a G edge that is {'an R edge' if par and par[0] == 0 else 'between R edges'}"
              f" ({par}); readout reset seen ({len(nj)} R clocks with t_jump); results on the bus after it {[hex(t) for t in tags]}"
              f" (want only 0x{0x200 + K:X}; 0x{0x100 + K:X} was queued for the old time); NRES +{n1 - n0}; "
              f"record S {rec[0]['S'] if rec else None} (want {TZJ_NEW >> 1}): {'ok' if ok else 'FAIL'}")
        if not ok:
            fails.append(f"time jump {K}")
    okp = sorted(pars) == [0, 1]
    print(f"time jumps landed on both G phases of R ({pars}): {'ok' if okp else 'FAIL'}")
    if not okp:
        fails.append("time jump phases")


def loop_tones(P):
    """The drive and the readout tone of s3_reset.c: channel 0's first and last (Q2_DEF_DRIVE and Q2_DEF_READ of q2_build.h)."""
    ch0 = [t["index"] for t in P["tones"] if t["channel"] == 0]
    return [ch0[0], ch0[-1]]


def loop_phase(c, P, v, reg, load_tables, progs, gdir):
    """Closed loop (step 3): the conductor runs sw/s3_reset.c, built against this build's
    q2_build.h. Each round: a readout pulse (amplitude from the program's table), a window on
    it, the window's bit through the result bus to the conductor, and the drive pulse only
    when the bit is 1. The DAC is looped back to the ADC in the bench, so the bits follow the
    amplitudes."""
    kb = c["conductor"]["memory_kb"]
    tones = loop_tones(P)
    sw = os.path.join(Q2, "sw")
    prefix = os.path.join(v.work, "s3_reset")
    subprocess.run([os.path.join(sw, "build.sh"), prefix, os.path.join(sw, "s3_reset.c"), str(kb), f"-I{gdir}"], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    cr, base = reg["cond"], reg["ro0"]
    load_tables("loop")
    v.mark("loop_load")
    tpl0 = ro_template(v, base, 0, 4 * RO_F, RO_PHASE, 127, thr=RO_THR)
    v.w(cr + 0x00, 0)
    v.w(cr + 0x08, 0)
    for w in words:
        v.w(cr + 0x0C, w)
        v.p(cr + 0x04, 2, 0)
    blocks = [progs["loop"][i][1][1] for i in tones]
    rounds = 8
    v.w(cr + 0x20, blocks[0] | (blocks[1] << 8) | (rounds << 16))
    v.mark("loop_run")
    v.w(cr + 0x00, 1)
    v.p(cr + 0x04, 1, 1)                 # DONE
    v.n(300)
    v.mark("loop_done")
    for off in (0x04, 0x1C, 0x2C):
        v.r(cr + off)
    v.r(reg["sys"] + 0x20)
    for i in tones:
        v.w(reg[f"player{i}"] + drv.SNAP, 1)
        v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE, drv.NCMD):
            v.r(reg[f"player{i}"] + off)
    v.mark("loop_results")
    ro_read_results(v, base, rounds)
    return dict(words=words, blocks=blocks, rounds=rounds, tpl0=tpl0, tones=tones)


def cond_phase(c, v, reg, load_tables, progs):
    """Conductor case: the step-2 C program (sw/s2_test.c), built with the standard RISC-V
    GCC, loaded through the loader, run; it plays both tones of channel 0 at once, then
    waits for a result (written by the PS here) and starts one tone or the other."""
    kb = c["conductor"]["memory_kb"]
    sw = os.path.join(Q2, "sw")
    prefix = os.path.join(v.work, "s2_test")
    subprocess.run([os.path.join(sw, "build.sh"), prefix, os.path.join(sw, "s2_test.c"), str(kb)], check=True)
    words = [int(x, 16) for x in open(prefix + ".hex").read().split()]
    cr = reg["cond"]
    load_tables("cond")
    v.mark("cond_load")
    v.w(cr + 0x00, 0)
    v.w(cr + 0x08, 0)
    for w in words:
        v.w(cr + 0x0C, w)
        v.p(cr + 0x04, 2, 0)
    v.w(cr + 0x08, 0)
    for k in range(4):
        v.w(cr + 0x10, 1)
        v.p(cr + 0x04, 2, 0)
        v.r(cr + 0x14)
    blocks = [progs["cond"][i][1][1] for i in range(2)]
    v.w(cr + 0x20, blocks[0] | (blocks[1] << 8))
    v.mark("cond_run")
    v.w(cr + 0x00, 1)
    v.p(cr + 0x1C, 0, 1)                 # the first mark: the first commands are being pushed
    v.n(1500)                            # 15 us: past the first start (LEAD 3000 G cycles = 5 us)
    v.w(cr + 0x24, 1)                    # the result: bit 0 set
    v.p(cr + 0x04, 1, 1)                 # DONE
    v.n(1000)
    v.mark("cond_done")
    for off in (0x04, 0x18, 0x1C, 0x2C, 0x28):
        v.r(cr + off)
    for i in range(2):
        v.w(reg[f"player{i}"] + drv.SNAP, 1)
        v.p(reg[f"player{i}"] + drv.STATUS, 1, 0)
        for off in (drv.FLAGS, drv.NPULSE, drv.NCMD):
            v.r(reg[f"player{i}"] + off)
    return dict(words=words, blocks=blocks)


def dac_compare(label, s, got, fails):
    """DAC words `got` {player time: 256-bit word} against the expected samples s[time, lane]
    at one constant offset; returns the offset."""
    act = np.nonzero((s != 0).any(axis=1))[0]
    lo, hi = int(act.min()) - 4, int(act.max()) + 4
    R = 120
    ts = np.arange(lo - R, hi + R)
    arr = np.array([[(got.get(int(tt), 0) >> (16 * j)) & 0xFFFF for j in range(L)] for tt in ts], dtype=np.int64)
    arr = np.where(arr >= 32768, arr - 65536, arr)
    best = None
    for off in range(-R, R):
        gg = arr[R + off: R + off + hi - lo]
        ok = int((gg == s[lo:hi]).all(axis=1).sum())
        if best is None or ok > best[0]:
            best = (ok, off, gg)
    ok, off, gg = best
    bad = int((gg != s[lo:hi]).sum())
    stray = [tt for tt in got if lo + off - 50 <= tt < hi + off + 50 and not (lo + off <= tt < hi + off)]
    nsat = int((np.abs(s[lo:hi]) >= 32767).sum())
    good = bad == 0 and not stray
    print(f"{label}: {len(act)} clocks with output, words equal {ok}/{hi - lo} at offset {off}, samples "
          f"differing {bad}, saturated samples {nsat}; stray words {len(stray)}: {'ok' if good else 'FAIL'}")
    if not good:
        fails.append(label)
        rows = np.nonzero((gg != s[lo:hi]).any(axis=1))[0]
        for r in rows[:2]:
            print(f"   first differences: time {lo + r}: want {list(s[lo + r])}")
            print(f"   {' ' * (len(str(lo + r)) + 17)}got  {list(gg[r])}")
    return off


def cond_check(c, P, g, reads, cond, progs, envs, arr_all, pushed, fails):
    rb = [val for _, val in reads("cond_load")]
    ok = rb == cond["words"][:4]
    print(f"conductor: program {len(cond['words'])} words; loader read-back of the first 4 "
          f"{'agrees' if ok else 'DIFFERS'}")
    if not ok:
        fails.append("loader read-back")
    lo = g["marks"].index("cond_run") + 1
    hi = g["marks"].index("cond_done") + 1
    sel = [k for k, (_, mk) in enumerate(g["cpush_t"]) if lo <= mk < hi]
    g = dict(g, cpush=[g["cpush"][k] for k in sel], cmark=g["cmark"][:2])
    m = g["cmark"]
    b0, b1 = cond["blocks"]
    want = []
    if len(m) == 2:
        want = [(0, drv.cmd_slot(0, 20000)), (0, drv.cmd_start_at(b0, m[0])), (1, drv.cmd_start_at(b1, m[0])),
                (0, drv.cmd_start_at(b0, m[1]))]
    ok = g["cpush"] == want
    print(f"conductor: marks {m}; {len(g['cpush'])} words pushed, equal to the words the program means "
          f"(player_drv encodings): {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("conductor words")
        for a, b in zip(g["cpush"], want):
            print(f"   got {a[0]} {a[1]:042x}\n  want {b[0]} {b[1]:042x}")
        return
    sched = {}
    for i in range(2):
        cw = [w for tg, w in g["cpush"] if tg == i]
        sched[i] = list(zip(arr_all[i][len(pushed[i]):], cw))
    t0 = min(a for i in sched for a, _ in sched[i]) - 10
    exps, res_all = [], {}
    for i in range(2):
        cfg, (tb, b) = progs["cond"][i]
        res = Player(tb).run(m[1] + 400 - t0, drv.cmd_inputs(sched[i], cfg, t0))
        res_all[i] = res
        exps.extend(tone_exps(res, t0, envs[i], m[1] + 400, i))
        print(f"conductor case, tone {i}: {len(res.pulses)} pulses (emulator)")
    sm = np.clip(np.sum(exps, axis=0), -32768, 32767)
    dk = P["dac_blocks"].index(c["channels"][0]["dac"])
    dac_compare("conductor case, channel 0 (both tones at the first start, tone 0 again after the result)",
                sm, g["dac"].get(dk, {}), fails)
    rr = [val for _, val in reads("cond_done")]
    st, mark, nmark, npush = rr[0], rr[1], rr[2], rr[3]
    ok = (st & 3) == 3 and mark == m[1] and nmark == 2 and npush == 4
    print(f"conductor status 0x{st:X} (running, done), MARK {mark}, NMARK {nmark}, NPUSH {npush}: {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("conductor status")
    k = 5
    for i in range(2):
        fl, npulse, ncmd = rr[k], rr[k + 1], rr[k + 2]
        k += 3
        res = res_all[i]
        okp = (fl & 0xFF) == 0 and npulse == len(res.pulses) and ncmd == len(sched[i]) and not res.flags.late
        print(f"   tone {i}: flags 0x{fl & 0xFF:X}, pulses {npulse} (emulator {len(res.pulses)}), commands {ncmd}: "
              f"{'ok' if okp else 'FAIL'}")
        if not okp:
            fails.append(f"conductor case tone {i}")
    # latency: the result written by the PS to the conductor is not a hardware path; the
    # conductor's own: the time from TIME read to the push of the last word is in the marks


def ro_x(g, P, adc):
    """{readout clock m: 8 signed samples} from the bench's ADC log (word logged at system time
    2m belongs to readout clock m: q2_ro)"""
    d = g["adc"].get(P["adc_blocks"].index(adc), {})
    out = {}
    for ts, wv in d.items():
        if ts % 2:
            return None                  # an odd sampled time: time zero not aligned to R
        out[ts // 2] = [((wv >> (16 * j)) & 0xFFFF) - (65536 if (wv >> (16 * j)) & 0x8000 else 0) for j in range(8)]
    return out


def ro_model_run(xd, arrs, wts, t0, t1):
    cfg = rm.Cfg(L=8, CPLX=0, W=1, NW=10, QD=RO_QD)
    x = np.array([xd.get(t, [0] * 8) for t in range(t0, t1)], dtype=np.int64)
    wmem = [0] * (1 << cfg.NW)
    for k, wv in enumerate(wts):
        wmem[k] = wv
    arr = {a["t"]: dict(a) for a in arrs}
    return rm.run(x, t0, arr, wmem, cfg, t1 - t0 - 40)


def ro_results(rr):
    """result records from the RES0..RES6 reads (seven per result)"""
    out = []
    for k in range(0, len(rr) - 6, 7):
        w = [val for _, val in rr[k:k + 7]]
        A = w[2] | ((w[3] & 0xFFFF) << 32)
        I = (w[3] >> 16) | (w[4] << 16)
        Q = w[5] | ((w[6] & 0xFFFF) << 32)
        sx = lambda v: v - (1 << 48) if v >> 47 else v   # noqa: E731
        out.append(dict(tag=w[0] & 0xFFFF, ovl=(w[0] >> 29) & 1, late=(w[0] >> 30) & 1, bit=(w[0] >> 31) & 1,
                        seq=w[1], A=A, I=sx(I), Q=sx(Q)))
    return out


def ro_check(c, P, g, reads, ro, fails):
    r0 = P["readouts"][0]
    k = r0["index"]
    xd = ro_x(g, P, r0["adc"])
    if xd is None:
        print("readout: the ADC log has an odd system time at an R edge: time zero is not R-aligned: FAIL")
        fails.append("R alignment")
        return
    print(f"readout: every R edge sampled an even system time ({len(xd)} words logged): ok")
    arrs = g.get("roarr", {}).get(k, [])
    lo, hi = g["marks"].index("ro_cmds"), g["marks"].index("ro_done")
    # the records the readout got, against the window commands (template + time conversion)
    want = []
    for tp, tw, sb, tg in ro["wins"] + [(0, ro["T"] + 200, 0, 5), (0, ro["T"] + 200, 0, 6)] + \
            [(2, ro["T"] + 9000 + 40 * q, 0, 7 + q) for q in range(RO_QD + 1)]:
        t = ro["tpl"][tp]
        want.append(dict(S=tw >> 1, sub=((tw & 1) << 2) | sb, nm1=t["nm1"], pinc=t["pinc"], phase=t["phase"],
                         wen=t["wen"], waddr=t["waddr"] if t["wen"] else t["waddr"], thr=t["thr"], tag=tg,
                         trace=t["trace"]))
    got = [{kk: vv for kk, vv in a.items() if kk != "t"} for a in arrs[:len(want)]]
    okr = got == want
    print(f"readout: {len(arrs)} window records reached the readout; the first {len(want)} equal the commands "
          f"(template, S = T / 2, sub = 4 (T mod 2) + sub): {'ok' if okr else 'FAIL'}")
    if not okr:
        fails.append("readout records")
        for a, b in zip(got, want):
            if a != b:
                print("   got ", a, "\n   want", b)
    ph = arrs[:len(want)]
    t0 = min(a["t"] for a in ph) - 4
    t1 = max(max(a["t"], a["S"] + ((a["sub"] + a["nm1"]) >> 3)) for a in ph) + 400
    m = ro_model_run(xd, ph, ro["wts"], t0, t1)
    res = ro_results(reads("ro_done")[5:5 + 7 * (6 + RO_QD)])
    mres = [d for _, d in m["res"]]
    okm = res == mres
    print(f"readout: {len(res)} results from the FIFO, model {len(mres)}: tags {[d['tag'] for d in res]}, "
          f"bits {[d['bit'] for d in res]}, late {[d['late'] for d in res]}, overlap {[d['ovl'] for d in res]}; "
          f"equal to the model (I, Q, A, seq, bit, flags): {'ok' if okm else 'FAIL'}")
    if not okm:
        fails.append("readout results")
        for a, b in zip(res, mres):
            if a != b:
                print("   got ", a, "\n   want", b)
    rt = g.get("rores", {}).get(k, [])
    mt = [t for t, _ in m["res"]]
    okt = rt[:len(mt)] == mt
    print(f"readout: result clocks equal the model's (last word + {rm.Cfg().lat('res')} R clocks): "
          f"{'ok' if okt else 'FAIL ' + str(rt[:len(mt)]) + ' vs ' + str(mt)}")
    if not okt:
        fails.append("readout result times")
    rr = reads("ro_done")
    st, nres, fft, fftag, sysfl = (val for _, val in rr[:5])
    want_ff = m["ff"]
    okf = ((st >> 4) & 7) == (m["flags"][1] | (m["flags"][2] << 1) | (m["flags"][3] << 2)) and bool(st & 0x80) \
        and ((st >> 8) & 3) == want_ff["kind"] and fft == (want_ff["time"] & 0xFFFFFFFF) and fftag == want_ff["tag"]
    print(f"readout: STATUS 0x{st:X} (flags late/overlap/dropped {m['flags']}, first fault {want_ff}), "
          f"FF_TIME {fft}, FF_TAG {fftag}, NRES {nres}: {'ok' if okf and nres == len(mres) else 'FAIL'}")
    if not (okf and nres == len(mres)):
        fails.append("readout flags")
    bit = 1 << r0["flag_bit"] if "flag_bit" in r0 else 1 << (len(c["channels"]) + k)
    okfl = bool(sysfl & bit)
    print(f"readout: system FLAGS 0x{sysfl:X} has the readout's bit 0x{bit:X}: {'ok' if okfl else 'FAIL'}")
    empty = reads("ro_done")[-1][1]
    st2, sysfl2 = (val for _, val in reads("ro_clear"))
    okc = not (empty & 1) and (st2 & 0xF0) == 0 and not (sysfl2 & bit)
    print(f"readout: FIFO empty after the reads (STATUS 0x{empty:X}); after the flag clear STATUS 0x{st2:X}, "
          f"system FLAGS 0x{sysfl2:X}: {'ok' if okc else 'FAIL'}")
    if not okfl:
        fails.append("readout system flag")
    if not okc:
        fails.append("readout clear")
    rb = g.get("rorb", {}).get(k, [])
    print(f"readout: result bus in G: {len(rb)} pulses so far; first at system time "
          f"{rb[0][0] if rb else None} for the window ending at readout clock {m['starts'][0][0] if m['starts'] else None}")


def loop_check(c, P, g, reads, loop, progs, envs, arr_all, pushed, fails):
    r0 = P["readouts"][0]
    k = r0["index"]
    lo = g["marks"].index("loop_run") + 1
    hi = g["marks"].index("loop_done") + 1
    cp = [(g["cpush"][j], g["cpush_t"][j][0]) for j in range(len(g["cpush"])) if lo <= g["cpush_t"][j][1] < hi]
    tg_ro = r0["target"]
    arrs = [a for a, m in zip(g.get("roarr", {}).get(k, []), g.get("roarr_m", {}).get(k, [])) if lo <= m < hi]
    xd = ro_x(g, P, r0["adc"])
    t0 = min(a["t"] for a in arrs) - 4
    t1 = max(max(a["t"], a["S"] + ((a["sub"] + a["nm1"]) >> 3)) for a in arrs) + 400
    m = ro_model_run(xd, arrs, [], t0, t1)
    seq0 = sum(1 for m in g.get("rores_m", {}).get(k, []) if m < lo)     # windows finished before the loop
    mres = [dict(d, seq=d["seq"] + seq0) for _, d in m["res"]]
    bits = [d["bit"] for d in mres]
    print(f"loop: {loop['rounds']} rounds; model I, Q per window {[(d['I'], d['Q']) for d in mres]}; bits {bits}")
    want_bits = [int(g_ != 0) for g_ in S3_GAIN][:loop["rounds"]]
    okg = bits == want_bits
    print(f"loop: the bits follow the readout pulse's gain (s3_reset.c GAIN[]: {want_bits}): {'ok' if okg else 'FAIL'}")
    if not okg:
        fails.append("loop bits vs gains")
    # pushes per round: slot (readout tone), startAt (readout tone), window, [startAt drive if bit]
    seq, j, ok = [], 0, True
    td, tr = loop["tones"]
    for i in range(loop["rounds"]):
        grp = [w for w in cp[j:j + 3]]
        j += 3
        if len(grp) < 3 or grp[0][0][0] != tr or grp[1][0][0] != tr or grp[2][0][0] != tg_ro:
            ok = False
            break
        drv_push = j < len(cp) and cp[j][0][0] == td
        if drv_push:
            seq.append((i, grp[2][1], cp[j][1], cp[j][0][1]))
            j += 1
        if drv_push != bool(i < len(bits) and bits[i]):
            ok = False
    ok = ok and j == len(cp) and len(bits) == loop["rounds"]
    print(f"loop: conductor pushes follow the bits (drive pulse exactly in rounds with bit 1: "
          f"{[s[0] for s in seq]}): {'ok' if ok else 'FAIL'}")
    if not ok:
        fails.append("loop decisions")
        for (tg, w), t in cp:
            print(f"   push to {tg} at {t}: {w:042x}")
        return
    res = ro_results(reads("loop_results"))
    okr = res == mres
    print(f"loop: FIFO results equal the model: {'ok' if okr else 'FAIL'}")
    if not okr:
        fails.append("loop results")
        for a, b in zip(res, mres):
            if a != b:
                print("   got ", a, "\n   want", b)
    # DAC: both tones, bit-exact, from the emulator on the logged arrivals
    words = {i: [w for (tg, w), _ in cp if tg == i] for i in loop["tones"]}
    n_before = {i: len(pushed[i]) + sum(1 for (tg, _), (_, mk) in zip(g["cpush"], g["cpush_t"]) if tg == i and mk < lo)
                for i in loop["tones"]}
    sched = {i: list(zip(arr_all[i][n_before[i]:], words[i])) for i in loop["tones"]}
    t0p = min(a for i in sched for a, _ in sched[i]) - 10
    tend = max(a for i in sched for a, _ in sched[i]) + 600
    exps = []
    res_all = {}
    for i in loop["tones"]:
        cfg, (tb, b) = progs["loop"][i]
        res_i = Player(tb).run(tend - t0p, drv.cmd_inputs(sched[i], cfg, t0p))
        res_i.t0 = t0p
        res_all[i] = res_i
        exps.extend(tone_exps(res_i, t0p, envs[i], tend, i))
    sm = np.clip(np.sum(exps, axis=0), -32768, 32767)
    dk = P["dac_blocks"].index(c["channels"][0]["dac"])
    off = dac_compare("loop, channel 0 (readout pulses, drive pulses where the bit was 1)", sm,
                      {t: wv for t, wv in g["dac"].get(dk, {}).items() if t >= t0p}, fails)
    rr = reads("loop_done")
    st, done_n, npush, sysfl = (val for _, val in rr[:4])
    okp = True
    base = {x["name"]: (x["region"] << 16) for x in P["regions"]}
    ra = dict(rr[4:])                          # by address: another player's registers must not pass for this one's
    for i in loop["tones"]:
        fl, npulse, ncmd = (ra.get(base[f"player{i}"] + x) for x in (drv.FLAGS, drv.NPULSE, drv.NCMD))
        if None in (fl, npulse, ncmd):
            print(f"   tone {i}: its registers were not read")
            okp = False
            continue
        okp &= (fl & 0xFF) == 0 and npulse == len(res_all[i].pulses) and not res_all[i].flags.late
        print(f"   tone {i}: flags 0x{fl & 0xFF:X}, pulses {npulse} (emulator {len(res_all[i].pulses)}), "
              f"commands {ncmd}")
    okp &= (st & 3) == 3 and sysfl == 0
    print(f"loop: conductor STATUS 0x{st:X}, NPUSH {npush}; system FLAGS 0x{sysfl:X}; no player late: "
          f"{'ok' if okp else 'FAIL'}")
    if not okp:
        fails.append("loop status")
    # latencies, G cycles at the q2_core ports
    rb = [x for x in g.get("rorb", {}).get(k, []) if x[2] & 0x8000 and x[0] > 2 * m["starts"][0][0]][:loop["rounds"]]
    rows = []
    for i, (A, d) in enumerate(zip([s[0] for s in m["starts"]], mres)):
        q = (arrs[i]["sub"] + arrs[i]["nm1"]) >> 3
        last_g = 2 * (A + q)                       # system time of the window's last ADC word
        rbt = rb[i][0]
        row = dict(round=i, bit=d["bit"], last_word=last_g, bit_at_conductor=rbt - last_g)
        hit = [s for s in seq if s[0] == i]
        if hit:
            _, t_win, t_push, w = hit[0]
            Tp = (w >> 32) & ((1 << 48) - 1)      # player time of the drive start
            dac_first = Tp + off - DESC["timing"]["player_time_offset"]
            row.update(push_after_bit=t_push - rbt, start_minus_push=Tp - DESC["timing"]["player_time_offset"] - t_push,
                       dac_after_push=dac_first - t_push, total=dac_first - last_g)
        rows.append(row)
    for r in rows:
        print("   " + ", ".join(f"{kk2} {vv}" for kk2, vv in r.items()))
    emu_check(c, P, g, loop, progs, cp, bits, mres, res_all, xd, fails)
    tot = [r["total"] for r in rows if "total" in r]
    if tot:
        print(f"loop latency (G cycles at the q2_core ports, last ADC word of the window to the first DAC word of "
              f"the conditional pulse): {sorted(set(tot))}; of which ADC to bit at the conductor "
              f"{sorted(set(r['bit_at_conductor'] for r in rows))}, bit to command pushed "
              f"{sorted(set(r['push_after_bit'] for r in rows if 'push_after_bit' in r))}, command to DAC "
              f"{sorted(set(r['dac_after_push'] for r in rows if 'dac_after_push' in r))}; the start time was "
              f"{sorted(set(r['start_minus_push'] for r in rows if 'start_minus_push' in r))} G cycles after the push "
              f"(the program's fixed TFB less the real latency: room to shorten TFB, minus the player's notice)")


def emu_check(c, P, g, loop, progs, cp, bits, mres, res_all, xd, fails):
    """The same program on the emulator of the image (qick.qick2.top_emu), from the same
    configuration's description, with the readout's bit model on the bench's ADC words as the
    measurement: pushes, bits and pulses must equal the RTL's."""
    from qick.qick2 import top_emu
    desc = json.load(open(os.path.join(g["gdir"], f"{c['name']}.q2.json")))
    em = top_emu.Q2Emu(desc)
    for i in loop["tones"]:
        em.tables(i, progs["loop"][i])
    t = loop["tpl0"]
    em.template(P["readouts"][0]["name"], 0, t["pinc"], t["phase"], t["nm1"], t["wen"], t["waddr"], t["thr"])
    cfg = rm.Cfg(L=8, CPLX=0, W=1, NW=10, QD=RO_QD)

    def model(w):
        rec = dict(w.template, S=w.S, sub=w.sub_r, tag=w.tag)
        q = (w.sub_r + rec["nm1"]) >> 3
        xw = np.array([xd[m] for m in range(w.A, w.A + q + 1)], dtype=np.int64)
        I, Q, _ = rm.integrate(xw, w.A, rec, [0] * 1024, cfg)
        return I, Q, int(I >= rm.wrap(rec["thr"], 48))
    em.measure_with(model)
    mode = loop["blocks"][0] | (loop["blocks"][1] << 8) | (loop["rounds"] << 16)
    lo, hi = g["marks"].index("loop_run") + 1, g["marks"].index("loop_done") + 1
    lm = [mv for mv, mk in zip(g["cmark"], g["cmark_m"]) if lo <= mk <= hi]
    r = em.run_aligned(loop["words"], mode, lm[-1] if lm else 0)
    rtl = [(tg, w) for (tg, w), _ in cp]
    emu = [(tg, w) for _, tg, w in r.pushes]
    okp = rtl == emu
    ebits = [w.bit for w in r.windows]
    okb = ebits == bits and [(w.I, w.Q) for w in r.windows] == [(d["I"], d["Q"]) for d in mres]
    okt = True
    for i, name in enumerate(em.tone_names):
        if name not in r.tones:
            continue
        # the emulator's phase is kept relative to its run's start t0: compare in player time
        # from 0 (phase + 16 freq t0)
        ab = lambda e, t0: (e.phase + L * e.freq * t0) & 0xFFFFFFFF   # noqa: E731
        a = [(e.t + r.tones[name].t0, e.freq, ab(e, r.tones[name].t0), e.gain, e.dur) for e in r.tones[name].pulses]
        b = [(e.t + res_all[i].t0, e.freq, ab(e, res_all[i].t0), e.gain, e.dur) for e in res_all[i].pulses]
        if a != b:
            print(f"   tone {name}: emulator {a[:3]}\n          RTL      {b[:3]}")
        okt &= a == b
    # readout command latency (push to the readout's record, R clocks), window by window: the emulator's
    # arrive_r against the RTL's roarr records of the loop (push times differ by the speed model, so
    # each side relative to its own push; conductor pushes are at R edges, even G times)
    rk = P["readouts"][0]["index"]
    lo_m, hi_m = g["marks"].index("loop_run") + 1, g["marks"].index("loop_done") + 1
    ra = [a["t"] for a, m in zip(g.get("roarr", {}).get(rk, []), g.get("roarr_m", {}).get(rk, [])) if lo_m <= m <= hi_m]
    rt = [t for (tg, _), t in cp if tg == len(P["tones"]) + rk]
    et = [t for t, tg, _ in r.pushes if tg == len(P["tones"]) + rk]
    la_rtl = [a - (t >> 1) for a, t in zip(ra, rt)]
    la_emu = [w.arrive_r - (t >> 1) for w, t in zip([w for w in r.windows if w.index == rk], et)]
    okl = len(ra) == len(rt) and la_rtl == la_emu
    print(f"readout command latency (push to record, R clocks): RTL {sorted(set(la_rtl))}, emulator {sorted(set(la_emu))} "
          f"over {len(rt)} windows: {'ok' if okl else 'FAIL'}")
    if not okl:
        fails.append("emulator readout command latency")
    # player command latency: the RTL's arrival (first "arr" at or after the push) against the emulator's
    # CMD_DELAY + crossing + command slice. On G/2 the bench's cpush -> arr is 1 G less than the
    # emulator's push -> arrival (7 against 8 without the slice, 8 against 9 with it; 12-20): a
    # convention offset of the probes, harmless while commands are on time (the pulses play at T
    # either way); checked as that constant, so a change of the real latency still fails here. A
    # conductor on G has not been measured this way: printed only.
    ck = c["conductor"]["clock"]
    want = top_emu.CMD_DELAY + top_emu.CDC_CMD[ck] + desc["timing"].get("cmd_slice_clocks", 0) - (1 if ck == "G/2" else 0)
    # ("arr" is in player time: system time + player_time_offset + the tone's lead)
    po = {i: desc["timing"]["player_time_offset"] + desc["tones"][i].get("player", {}).get("lead", 0) for i in range(len(P["tones"]))}
    pa = sorted({min(a - po[tg] for a in g["arr"].get(tg, []) if a - po[tg] >= t) - t
                 for (tg, _), t in cp if tg < len(P["tones"])})
    okd = pa == [want] or ck != "G/2"
    print(f"player command latency (push to arrival, G): RTL {pa}, emulator {want}: "
          f"{('ok' if okd else 'FAIL') if ck == 'G/2' else 'not checked (conductor on G)'}")
    if not okd:
        fails.append("emulator player command latency")
    dt = [te - tr for (te, _, _), (_, tr) in zip(r.pushes, cp)]
    print(f"emulator (qick.qick2.top_emu, same description, program and templates): {len(emu)} pushes "
          f"{'equal' if okp else 'DIFFER'}, bits and I/Q {'equal' if okb else 'DIFFER'}, every tone's pulses "
          f"(time, frequency, phase, gain, length) {'equal' if okt else 'DIFFER'}; conductor speed model: push times "
          f"off by {min(dt)}..{max(dt)} G cycles ({r.ninstr} instructions): {'ok' if okp and okb and okt else 'FAIL'}")
    if not (okp and okb and okt):
        fails.append("emulator agreement")


def parse(path):
    g = dict(rd=[], dac={}, adc={}, arr={}, push={}, issue={}, marks=[], cpush=[], cmark=[], delta=[], adc_ep=[{}],
             dac_ep=[{}], ep_of_mark=[0], cmark_m=[])
    for line in open(path):
        f = line.split()
        if not f:
            continue
        if f[0] == "rd":
            g["rd"].append((int(f[1], 16), int(f[2], 16) if "x" not in f[2].lower() else None, len(g["marks"])))
        elif f[0] in ("dac", "adc") and any(ch in f[3] for ch in "xXzZ"):
            # before the first defined DAC word: the output registers' start-up value (no reset)
            g.setdefault("unknown" if g["dac"] else "unknown_startup", []).append(line)
        elif f[0] == "dac":
            # g["dac"]: up to the averaging phase, whose time zero restarts the player times (its words
            # must not land in the earlier phases' checks); dac_ep: per time epoch
            if "avg_load" not in g["marks"] and "trig_load" not in g["marks"]:        # (the trigger case restarts them too)
                g["dac"].setdefault(int(f[1]), {})[int(f[2])] = int(f[3], 16)
            g["dac_ep"][-1].setdefault(int(f[1]), {})[int(f[2])] = int(f[3], 16)
        elif f[0] == "adc":
            # g["adc"]: up to the sweep case, whose time zero restarts the system time over the
            # times of the readout and loop cases (adc_ep: per time epoch)
            if "sweep_load" not in g["marks"] and "trig_load" not in g["marks"]:
                g["adc"].setdefault(int(f[1]), {})[int(f[2])] = int(f[3], 16)
            g["adc_ep"][-1].setdefault(int(f[1]), {})[int(f[2])] = int(f[3], 16)   # per time epoch (time zeros)
        elif f[0] in ("pin", "tarr"):
            g.setdefault(f[0], []).append((int(f[1]), f[2], f[3] if f[0] == "pin" else "", len(g["marks"])))
        elif f[0] == "bw":
            g.setdefault("bw", []).append((int(f[1]), int(f[2]), int(f[3]), int(f[4])))
            g.setdefault("bw_m", []).append(len(g["marks"]))
        elif f[0] == "fsw":
            g.setdefault("fsw", []).append((int(f[1]), int(f[2]), int(f[3]), int(f[4]), len(g["marks"])))
        elif f[0] in ("arr", "push", "issue"):
            g[f[0]].setdefault(int(f[1]), []).append(int(f[2]))
        elif f[0] == "cpush":
            g["cpush"].append((int(f[1]), int(f[2], 16)))
            g.setdefault("cpush_t", []).append((int(f[3]), len(g["marks"])))
        elif f[0] == "roarr":
            k = int(f[1])
            vals = [int(x) for x in f[2:]]
            keys = ("t", "S", "sub", "nm1", "pinc", "phase", "wen", "waddr", "thr", "tag", "trace")
            g.setdefault("roarr", {}).setdefault(k, []).append(dict(zip(keys, vals)))
            g.setdefault("roarr_m", {}).setdefault(k, []).append(len(g["marks"]))
        elif f[0] == "rores":
            g.setdefault("rores", {}).setdefault(int(f[1]), []).append(int(f[2]))
            g.setdefault("rores_i", {}).setdefault(int(f[1]), []).append(int(f[3]))
            g.setdefault("rores_m", {}).setdefault(int(f[1]), []).append(len(g["marks"]))
        elif f[0] == "rorb":
            g.setdefault("rorb", {}).setdefault(int(f[1]), []).append((int(f[2]), int(f[3]), int(f[4])))
            g.setdefault("rorb_m", []).append((int(f[1]), int(f[4]), len(g["marks"])))
        elif f[0] == "rotw":
            g.setdefault("rotw", []).append((int(f[1]), int(f[2]), len(g["marks"])))
        elif f[0] == "rojump" and not f[2].isdigit():
            continue                                   # before reset: time unknown
        elif f[0] == "rojump":
            g.setdefault("rojump", []).append((int(f[1]), int(f[2]), len(g["marks"])))
        elif f[0] == "tz":
            g.setdefault("tz", []).append((int(f[1]), len(g["marks"])))
            g["adc_ep"].append({})
            g["dac_ep"].append({})
        elif f[0] == "cmark":
            g["cmark"].append(int(f[1]))
            g["cmark_m"].append(len(g["marks"]))
        elif f[0] == "rotr":
            k, vals = int(f[1]), [int(x) for x in f[2:]]
            g.setdefault("rotr", {}).setdefault(k, []).append((dict(zip(("t", "first", "last", "tag", "I", "Q"), vals)),
                                                               len(g["marks"])))
        elif f[0] == "roev":
            g.setdefault("roev", {}).setdefault(int(f[1]), []).append((int(f[2]), int(f[3]), len(g["marks"])))
        elif f[0] == "delta":
            g["delta"].append(int(f[1]))
            g.setdefault("delta_by", {})[int(f[2])] = int(f[1])
        elif f[0] == "mark":
            g["marks"].append(f[1])
            g["ep_of_mark"].append(len(g["adc_ep"]) - 1)
    return g


def expected_tone(res, t0, env, nclk):
    """Expected samples of a single tone from its player records. Ramps (frate, grate; 0 without
    [player] chirp) as the generator's RAMPS = 1, gain order 1 rules (gen_model.py, emu/samples.py):
    phase(n) = floor(((R ((phase + f n) mod 2^32) + frate tri(n)) mod 2^48) / R),
    gain(n) = sat16(floor((g R + grate n) / R)), R = 2^16, n samples from the pulse's first."""
    R = 1 << 16
    exp = np.zeros((nclk, L), dtype=np.int64)
    for e in res.pulses:
        for k in range(e.dur):
            s = (e.t + t0) * L + e.sub + k
            base = (e.phase + e.freq * L * t0 + e.freq * k) % (1 << 32)
            th = ((R * base + (e.frate % (1 << 48)) * (k * (k - 1) // 2)) % (1 << 48)) >> 16
            gk = max(-32768, min(32767, (e.gain * R + e.grate * k) >> 16))
            w, j = e.env + k // L, k % L
            exp[s // L, s % L] = gm.cand_rtl_output(np.array([th]), env[w, j, 0], env[w, j, 1], gk)[0]
    return exp


def tone_exps(res, t0, env, nclk, i):
    """Expected output words of tone i: [one array], or one per tone of a multi-tone block (each
    pulse with the tone's table frequency, table phase + pulse phase, sat16 gain product; the
    block plays whole clocks, so the pulse must start on a clock and last whole clocks)."""
    tab = MT_TABS.get(i)
    if tab is None:
        return [expected_tone(res, t0, env, nclk)]
    if i in MT_BL:
        # band-limited block: one output word; the record's time base is tAbs + L t0, the word
        # phase frame + phase, the set the frequency word mod sets (mtbl_model.from_records)
        pl = []
        ps = list(res.pulses)
        for j, e in enumerate(ps):
            assert e.sub == 0 and e.dur % L == 0, "multi-tone pulses start on a clock and last whole clocks"
            o = e.t + t0
            end = o + e.dur // L
            if j + 1 < len(ps):
                end = min(end, ps[j + 1].t + t0)
            pl.append(dict(o=o, end=end, t=(e.tAbs + L * t0) % (1 << 32), s=e.freq % tab.ns, addr=e.env,
                           outsel=0, wphase=(e.frame + e.ph0) % (1 << 32), gain=e.gain))
        return [mbl.from_records(pl, tab, env, MT_BL[i], nclk, gm.cand_rtl_output)]
    out = []
    for k in range(tab.nt):
        pk = []
        for e in res.pulses:
            assert e.sub == 0 and e.dur % L == 0, "multi-tone pulses start on a clock and last whole clocks"
            # the wave word's phase is frame + pulse phase (the generator adds frequency x time):
            # the record's phase is freq x tAbs + that, so the tone's is pinc_k x tAbs + its word phase
            w = dict(pinc=e.freq, phase=(e.frame + e.ph0) % (1 << 32), gain=e.gain)
            tw = mtm.tone_word(w, tab, k)
            pk.append(dataclasses.replace(e, freq=tw["pinc"], phase=(tw["phase"] + tw["pinc"] * e.tAbs) % (1 << 32),
                                          gain=tw["gain"]))
        out.append(expected_tone(types.SimpleNamespace(pulses=pk), t0, env, nclk))
    return out


def check(c, P, desc, work, v, progs, pushed, envs, starts, T_CAP, cond=None, ro=None, loop=None, tzj=None, avg=None,
          swp=None, strm=None, cst=None, frm=None, btp=None, fol=None, trg=None):
    g = parse(os.path.join(work, "out.txt"))
    g["gdir"] = os.path.join(work, "gen")
    fails = []
    marks = g["marks"]
    tl = [l for l in open(os.path.join(work, "out.txt")) if l.startswith("tbl")]
    races = [l for l in tl if l.startswith("tblrace ")]
    nal = [l for l in tl if l.startswith("tblalign ")]
    nok = len([l for l in tl if l.startswith("tblok ")])
    near = [l.split()[-1] for l in tl if l.startswith("tblnear ")]
    print(f"starts reading the latest block-table entry (a write in the start's cycle included): {nok} ok, "
          f"{len(races)} wrong" + (f" (first: {races[0].strip()})" if races else "")
          + f", {len(nal)} unaligned; starts next to a write: {near.count('same')} same cycle, "
          f"{near.count('before')} cycle before")
    if races or nal:
        fails.append(f"{len(races)} starts read a stale or wrong block entry, {len(nal)} unaligned")
    tzl = [l for l in open(os.path.join(work, "out.txt")) if l.startswith("tz")]
    tzm = [l for l in tzl if l.startswith("tzmis")]
    print(f"generator time-zero edges: {len([l for l in tzl if l.startswith('tzedge')])}; cycles where the generator's "
          f"zero flag differs from t_now == 0: {len(tzm)}" + (f" (first: {tzm[0].strip()})" if tzm else ""))
    if tzm:
        fails.append(f"{len(tzm)} cycles with a wrong time-zero flag at a generator")
    unk = [l for l in g.get("unknown", []) if l.startswith("dac")]
    nsu = len([l for l in g.get("unknown_startup", []) if l.startswith("dac")])
    print(f"DAC words with X or Z bits after the first defined word: {len(unk)}"
          + (f" (first: {unk[0].strip()})" if unk else ": ok") + f"; at start-up, before it: {nsu}")
    if unk:
        fails.append(f"{len(unk)} DAC words with X/Z")

    def reads(mark):
        k = marks.index(mark) + 1
        return [(a, val) for a, val, m in g["rd"] if m == k]

    reg = {r["name"]: (r["region"] << 16) for r in P["regions"]}
    # 1. system registers
    rs = dict(reads("sys"))
    want = {reg["sys"]: SYS_ID, reg["sys"] + 4: (gen.REGMAP_VERSION << 16) | gen.DESC_VERSION,
            reg["sys"] + 8: gen.cfg_hash(c), reg["sys"] + 0xC: UID,
            reg["sys"] + 0x24: int(round(P["clocks"]["G_MHz"] * 1000)), 0xFF0000: 0xDEADBEEF}
    for a, w in want.items():
        ok = rs.get(a) == w
        print(f"sys read 0x{a:06X} = {rs.get(a) if rs.get(a) is None else hex(rs.get(a))} (want 0x{w:X}): {'ok' if ok else 'FAIL'}")
        if not ok:
            fails.append(f"register 0x{a:06X}")
    info = rs.get(reg["cmd"] + 0x28)
    ntt = len(P["tones"]) + len(P["readouts"]) + len(P["triggers"])
    print(f"cmd INFO targets = {info & 0xFF}: {'ok' if (info & 0xFF) == ntt else 'FAIL'}")
    if (info & 0xFF) != ntt:
        fails.append("cmd INFO")
    pinfo = rs.get(reg["player0"] + drv.INFO)
    t_off = pinfo & 0xFF
    print(f"player INFO: T_OFF {t_off}, cnotice {(pinfo >> 8) & 0xFF}, kE {(pinfo >> 16) & 0xFF}, CMD_LAT {pinfo >> 24}")

    # 2. T_OFF consistency: the generator issues each word at the sample count the player meant
    for t in P["tones"]:
        i = t["index"]
        pu, iss = g["push"].get(i, []), g["issue"].get(i, [])
        d = {tc // L - (tn - 1 - P_OUT) for tn, tc in zip(pu, iss)}
        print(f"tone {i}: {len(pu)} wave words pushed, {len(iss)} issued; issue delay - T_OFF + P_OUT + 1: "
              f"{sorted(d)} (0 = T_OFF right)")
        if d != {0} and d:
            fails.append(f"T_OFF tone {i}: {d}")

    # 3. DAC words per case and channel
    arr_all = {i: list(g["arr"].get(i, [])) for i in pushed}
    for i in pushed:
        ncw = sum(1 for tg, _ in g["cpush"] if tg == i) + sum(1 for x in (fol, trg) for k, _ in (x or {}).get("cmds", ()) if k == i)     # (their pushes are last)
        if len(arr_all[i]) != len(pushed[i]) + ncw:
            fails.append(f"tone {i}: {len(arr_all[i])} arrivals for {len(pushed[i])} + {ncw} words")
            print(f"tone {i}: {len(arr_all[i])} arrivals for {len(pushed[i])} + {ncw} words: FAIL")
            return 1
    words_per_case = {}
    for t in P["tones"]:
        i = t["index"]
        k = 0
        for case in ("overlap", "clip"):
            nw = 2 if t["k"] == 0 else 1
            words_per_case[(i, case)] = list(zip(arr_all[i][k:k + nw], pushed[i][k:k + nw]))
            k += nw
    results = {}
    for case in ("overlap", "clip"):
        t0 = min(a for t in P["tones"] for a, _ in words_per_case[(t["index"], case)]) - 10
        ch_exp = {}
        for t in P["tones"]:
            i = t["index"]
            cfg, (tb, b) = progs[case][i]
            sched = words_per_case[(i, case)]
            res = Player(tb).run(starts[case] - t0 + 300, drv.cmd_inputs(sched, cfg, t0))
            results[(i, case)] = res
            nclk = starts[case] + 200
            ch_exp.setdefault(t["channel"], []).extend(tone_exps(res, t0, envs[i], nclk, i))
            fl = res.flags
            print(f"case {case}, tone {i}: {len(res.pulses)} pulses; emulator flags late {fl.late} overlap "
                  f"{fl.overlap} stale {fl.stale} underrun {fl.underrun}")
        for ci, exps in ch_exp.items():
            sm = np.sum(exps, axis=0)
            clip = bool(((sm > 32767) | (sm < -32768)).any())
            sm = np.clip(sm, -32768, 32767)
            dk = P["dac_blocks"].index(c["channels"][ci]["dac"])
            off = dac_compare(f"case {case}, channel {c['channels'][ci]['name']} (DAC {c['channels'][ci]['dac']}, "
                              f"{len(exps)} tones; sum beyond full scale: {clip})", sm, g["dac"].get(dk, {}), fails)
            results[("off", case, ci)] = off
            results[("clip", case, ci)] = clip
        # flags read back after this case
        rr = reads(f"done_{case}")
        fl_sys = rr[0][1]
        want_clip = sum(1 << ci for ci in range(len(c["channels"])) if results.get(("clip", case, ci)))
        okc = fl_sys == want_clip
        print(f"case {case}: system FLAGS 0x{fl_sys:X} (clip expected 0x{want_clip:X}): {'ok' if okc else 'FAIL'}; "
              f"cmd STATUS 0x{rr[1][1]:X}, pushed {rr[2][1]}")
        if not okc:
            fails.append(f"clip flag case {case}")
        k = 3
        for t in P["tones"]:
            i = t["index"]
            fl, npulse, ncmd = rr[k][1], rr[k + 1][1], rr[k + 2][1]
            k += 3
            res = results[(i, case)]
            want = dict(late=res.flags.late, overlap=res.flags.overlap, stale=res.flags.stale, underrun=res.flags.underrun)
            have = dict(late=bool(fl & 1), overlap=bool(fl & 2), stale=bool(fl & 4), underrun=bool(fl & 8))
            other = fl & (16 | 64 | 128)
            # counts are since the last release (tables load holds the player): this case only
            okp = have == want and not other and npulse == len(res.pulses) and ncmd == len(words_per_case[(i, case)])
            print(f"   tone {i}: flags {have} (emulator {want}), other 0x{other:X}, pulses {npulse} "
                  f"(emulator {len(res.pulses)}), commands {ncmd}: {'ok' if okp else 'FAIL'}")
            if not okp:
                fails.append(f"player flags tone {i} case {case}")
    rr = reads("done_overlap")
    cleared = rr[-1][1]
    print(f"system FLAGS after clear: 0x{cleared:X}: {'ok' if cleared == 0 else 'FAIL'}")
    if cleared:
        fails.append("flag clear")
    # 4. captures
    for k, cp in enumerate(c["captures"]):
        rr = reads(f"cap{k}")
        st, t0lo, t0hi = rr[0][1], rr[1][1], rr[2][1]
        T0 = t0lo | (t0hi << 32)
        adc = g["adc_ep"][g["ep_of_mark"][marks.index(f"cap{k}") + 1]].get(P["adc_blocks"].index(cp["adc"]), {})

        def cmp_words(data, T0, w0, nw):
            bad, miss = 0, 0
            for w in range(nw):
                x = adc.get(T0 + 2 * (w0 + w))
                if x is None:
                    miss += 1
                    continue
                got = 0
                for q in range(4):
                    got |= data[4 * w + q] << (32 * q)
                bad += got != x
            return bad, miss
        bad, miss = cmp_words([val for _, val in rr[3:3 + CAP_LEN * 4]], T0, 0, CAP_LEN)
        st2 = rr[-1][1]
        # T0: the first R clock (even system time) at or after START (fixed 2026-12-04: was START + 2 or + 3)
        okc = st & 4 and not st & 8 and bad == 0 and miss == 0 and T0 == T_CAP + (T_CAP & 1)
        print(f"capture {k} ({cp['name']}, ADC {cp['adc']}, {cp.get('type', 'q2_capture')}): STATUS 0x{st:X}, T0 {T0} "
              f"(asked {T_CAP}: +{T0 - T_CAP} G cycles, want +{T_CAP & 1}), {CAP_LEN} words, differing {bad}, not in "
              f"the bench log {miss}: {'ok' if okc else 'FAIL'}")
        if is_raw(c, k):
            info, page = rr[3 + CAP_LEN * 4][1], rr[4 + CAP_LEN * 4][1]
            b2, m2 = cmp_words([val for _, val in rr[5 + CAP_LEN * 4:5 + 2 * CAP_LEN * 4]], T0, CAP_PAGE, CAP_LEN)
            okr = (b2 == 0 and m2 == 0 and page == 1 and info >> 29 == 1 and (info >> 28) & 1 == 1
                   and ((info >> 8) & 0xFF) == cp["words"].bit_length() - 1)
            print(f"capture {k}: q2_rawcap INFO 0x{info:08X}, PAGE read back {page}; words {CAP_PAGE}..{CAP_PAGE + CAP_LEN - 1} "
                  f"through page 1: differing {b2}, not in the bench log {m2}: {'ok' if okr else 'FAIL'}")
            if not okr:
                fails.append(f"capture {k} page 1")
        if tzj is not None:
            ro_ = reads(f"capodd{k}")
            sto, T0o = ro_[0][1], ro_[1][1] | (ro_[2][1] << 32)
            adc = g["adc_ep"][g["ep_of_mark"][marks.index(f"capodd{k}") + 1]].get(P["adc_blocks"].index(cp["adc"]), {})
            bo, mo = cmp_words([val for _, val in ro_[3:3 + 32]], T0o, 0, 8)
            oko = sto & 4 and not sto & 8 and T0o == CAP_ODD + 1 and bo == 0 and mo == 0
            print(f"capture {k} with an odd START {CAP_ODD}: STATUS 0x{sto:X}, T0 {T0o} (want {CAP_ODD + 1}), 8 words, "
                  f"differing {bo}, not in the bench log {mo}: {'ok' if oko else 'FAIL'}")
            if not oko:
                fails.append(f"capture {k} odd start")
        okl = bool(st2 & 8) and bool(st2 & 4)
        print(f"capture {k} armed for a past time: STATUS 0x{st2:X} (done and late expected): {'ok' if okl else 'FAIL'}")
        if not okc:
            fails.append(f"capture {k}")
        if not okl:
            fails.append(f"capture {k} late")
    if strm is not None:
        stream_check(c, P, g, reads, strm, envs, arr_all, pushed, fails)
    if ro is not None:
        ro_check(c, P, g, reads, ro, fails)
    if cond is not None:
        cond_check(c, P, g, reads, cond, progs, envs, arr_all, pushed, fails)
    if loop is not None:
        loop_check(c, P, g, reads, loop, progs, envs, arr_all, pushed, fails)
    if avg is not None:
        avg_check(c, P, g, reads, avg, fails)
    if swp is not None:
        sweep_check(c, P, g, reads, swp, envs, arr_all, pushed, fails)
    if cst is not None:
        cstream_check(c, P, g, reads, cst, envs, arr_all, pushed, fails)
    if frm is not None:
        frames_check(c, P, g, reads, frm, envs, arr_all, pushed, fails)
    if btp is not None:
        bits_check(c, P, g, reads, btp, envs, fails)
    if fol is not None:
        follow_check(c, P, g, reads, fol, envs, fails)
    if trg is not None:
        trig_check(c, P, g, reads, trg, envs, arr_all, fails)
    if tzj is not None:
        tz_check(P, g, reads, tzj, fails)
    if g["delta"]:
        print(f"player time - system time: {min(g['delta_by'].values())} G cycles (a startAt for system time t: T = t + this)")
        want = {t["index"]: DESC["timing"]["player_time_offset"] + t["lead"] for t in P["tones"]}
        okd = g["delta_by"] == want
        print(f"player time - system time per player {g['delta_by']} (player_time_offset + lead: {want}): "
              f"{'ok' if okd else 'FAIL'}")
        if not okd:
            fails.append("player time offsets")
    # latency: system time of the startAt to the first DAC word (offset found above)
    for case in ("overlap", "clip"):
        for ci in range(len(c["channels"])):
            print(f"latency, case {case}: DAC word for player time T appears at player time T + "
                  f"{results[('off', case, ci)]} at the DAC port of q2_core")
            if results[('off', case, ci)] != desc["timing"]["dac_latency"]:
                fails.append(f"DAC latency {results[('off', case, ci)]}, description says {desc['timing']['dac_latency']}")
    print("RESULT", "ok" if not fails else "FAIL: " + "; ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
