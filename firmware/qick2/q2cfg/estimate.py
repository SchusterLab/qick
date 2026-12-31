"""Resource and timing-risk estimate of a configuration, before any build.

Per-block numbers are measurements where they exist (source given) and estimates otherwise
(marked est). They are sums of out-of-context results: a full design usually needs a few
percent more logic (routing, replication) and has less timing margin than out of context.
"""
from . import board

# band-limited block (q2_mtbl), routed out of context at 1.860 ns, NS = 16, N = 9, PIPE 1/1/2/1:
# 6 tones 20005 LUT, 30845 FF, 33 tiles, 261 DSP, WNS +0.175 ns; per tone from the 6- and 3-tone
# runs with the adder trees in DSP slices (15538 and 13834 LUT; the per-tone part does not
# contain the trees); fixed = the 6-tone run - 6 x per tone
BL_PER = (568, 290, 4, 0, 7)
BL_FIXED = (20005 - 6 * 568, 30845 - 6 * 290, 33 - 6 * 4, 0, 261 - 6 * 7)
BL_SLACK = 0.175
BL_RISK = ("+0.175 ns routed out of context at 537.6 MHz, 6 tones (measured); worst path in the carrier offset's "
           "product, then the generator core's phase")

# (LUT, FF, RAMB36 tiles, URAM, DSP), source, clock, out-of-context setup slack in ns at that clock
BLOCKS = {
    "shell": dict(res=(6000, 8000, 0, 0, 0), src="est: PS interconnect, RF-data-converter AXI, RF-board SPI/GPIO",
                  clock="AXI 100 MHz", slack=None),
    "sys": dict(res=(600, 900, 0, 0, 0), src="est (q2_sys, splitter, command port)", clock="G", slack=None),
    # tone player with its AXI wrapper: CHIRP = 1 ([player] chirp) measured routed; CHIRP = 0 (every
    # image without the option) = that run less the synthesis difference CHIRP 1 -> 0 of the same RTL
    # (qick2-player-rtl.md, seventh round: -994 LUT, -1005 FF, -1 RAMB18, -18 DSP)
    "player": dict(res=(9444 - 994, 10859 - 1005, 12.0, 0, 21 - 18),
                   src="est: the CHIRP=1 routed run less the measured synthesis difference to CHIRP=0 "
                       "(slab/notes/qick2-player-rtl.md, seventh round)", clock="G", slack=0.053),
    # [player] slim (SLIM = 1, CHIRP = 0)
    "player_slim": dict(res=(4914 - 747, 10467 + 196, 11.5, 0, 12),
                        src="est: the routed OOC run without streaming (slab/notes/qick2-slim-player.md) less the measured "
                            "saving of slab/notes/qick2-lean.md (routed, with streaming and frames)", clock="G", slack=0.156),
    # [player] stream: per tone on top of player_slim (ring, unpacker, queues), and once
    "stream_tone": dict(res=(786, 1474, 4, 0, 0), src="measured, routed OOC at 537.6 MHz: player_slim with streaming less without "
                        "(slab/notes/qick2-stream-rtl.md)", clock="G", slack=0.118),
    "stream_reader": dict(res=(749, 1331, 1, 0, 0), src="measured, routed OOC at 333 MHz, 17 clients", clock="mem", slack=0.835),
    "stream_memory": dict(res=(16018, 21757, 25.5, 0, 3), src="measured, routed in g1-bfg1-stream: DDR4 controller 10355, SmartConnect 5649 LUT",
                          clock="mem", slack=None),
    # [player] frames: eight phase frames with rates, per tone; bits: once (q2_bits) and per readout
    "frames_tone": dict(res=(966, 2175, 0, 0, 0), src="measured, routed OOC at 537.6 MHz: player_slim with streaming, frames less without "
                        "(slab/notes/qick2-frames.md)", clock="G", slack=0.104),
    "bits": dict(res=(536, 500, 0, 0, 0), src="LUT measured, routed in g1-bfg1-branch (two players, one readout); FF est", clock="G", slack=None),
    "follow": dict(res=(1200, 1900, 1, 0, 3), src="the loop measured alone out of context (886 LUT, 695 FF, 3 DSP, 0.5 BRAM); registers and crossing est", clock="R", slack=1.22),
    "bits_readout": dict(res=(60, 90, 0, 0, 0), src="est (second threshold and its bit index)", clock="R", slack=None),
    # [[triggers]]: a slim player (what only a generator needs is trimmed) and q2_dig with eight pins
    "trigger": dict(res=(4242 + 134, 8073 + 246, 11.5, 0, 12), src="measured, routed OOC at 553 MHz on the PMOD pads "
                    "(slab/notes/qick2-triggers.md)", clock="G", slack=0.145),
    # the generator with SLIM = 1, N = 12
    "generator_slim": dict(res=(1932, 9546, 12, 8, 82), src="measured, routed OOC at 537.6 MHz (slab/notes/qick2-lean.md)",
                           clock="G", slack=0.405),
    "player_chirp": dict(res=(9444, 10859, 12.5, 0, 21),
                         src="measured, routed OOC, CHIRP=1 (slab/notes/qick2-player-rtl.md)", clock="G", slack=0.053),
    "generator": dict(res=(7239, 8399, 10, 8, 51),
                      src="measured, routed OOC, N=12 (slab/notes/qick2-generator.md, fourth run)", clock="G", slack=0.169),
    # [player] chirp: the generator core with RAMPS = 1, gain order 1 (48-bit lane phase, 54-bit lane
    # gain, one more prepare stage). By difference of the generator's 4th and 5th OOC runs (ramps
    # alone ~ +8.5 k LUT, +11.5 k FF, +8 DSP, the 8 DSP being the ramp-end report, which QICK II
    # leaves unconnected: the player computes it); +80 bits of wave FIFO (16 deep, LUT RAM)
    "generator_ramps": dict(res=(8500 + 40, 11500 + 80, 0, 0, 0),
                            src="est: ramps alone by difference of the generator's OOC runs 4 and 5 "
                                "(slab/notes/qick2-generator.md 9.4); ramp-end report DSPs trimmed (unconnected)",
                            clock="G", slack=0.090),
    "generator_in_design": dict(res=None, src="measured in the tProc v2 lab design: +0.003 ns (box-firmware)",
                                clock="G", slack=0.003),
    # multi-tone block (q2_mtone): fixed part (issue stage, FIFO, write path, tone table) and per
    # tone (a generator core with the step-3 pipeline options, its gain product); the envelope
    # memory is added by depth (board.env_cost)
    "multitone_fixed": dict(res=(1173, 2470, 0, 0, 0),
                            src="measured, routed OOC at 537.6 MHz, NT=6 NS=16 N=9, PIPE 1/1/2/1 (slab/notes/qick2-top.md, multi-tone)",
                            clock="G", slack=0.141),
    "multitone_per_tone": dict(res=(9560, 17880, 8, 0, 52),
                               src="measured, same run: cand_gen_core with the pipeline options (16 RAMB18) + 1 DSP gain",
                               clock="G", slack=0.141),
    # band-limited multi-tone block (q2_mtbl): fixed part (issue stage, FIFOs, tone table, carrier,
    # half-band interpolators, ring, the one generator core) and per tone (NCO, sine tables, gain
    # products, sum); the envelope (lanes 5 and 13 only) is counted with it
    "mtbl_fixed": dict(res=BL_FIXED,
                       src="measured, routed OOC at 537.6 MHz, NT=6 and NT=3, NS=16 N=9, PIPE 1/1/2/1 (slab/notes/qick2-top.md, band-limited)",
                       clock="G", slack=BL_SLACK),
    "mtbl_per_tone": dict(res=BL_PER, src="measured, the difference of the NT=6 and NT=3 runs / 3", clock="G",
                          slack=BL_SLACK),
    "sum_per_extra_tone": dict(res=(400, 300, 0, 0, 0), src="est (16 lanes x 17-bit add + saturate)", clock="G", slack=None),
    "dac_options": dict(res=(3840, 1960, 0, 0, 0),
                        src="measured, routed OOC at 537.6 MHz: q2_sum OPT 1 against OPT 0, two tones (slab/sim/qick2_dacopt/run_ooc.sh)",
                        clock="G", slack=0.006),
    "capture_4096": dict(res=(400, 600, 14.5, 0, 0), src="est (128 x 4096 block RAM)", clock="R", slack=None),
    "conductor": dict(res=(1777, 1736, 4.5, 0, 4),
                      src="measured, routed OOC as a system, rq_np_zicond_mulreg_rrr (slab/notes/qick2-conductor-cores.md)",
                      clock="G", slack=0.012),
    "readout_fullband": dict(res=(4750 - 3809, 5445 - 1746, 7, 0, 59),
                             src="est: the routed OOC run of candidate A, NW=10 (slab/notes/qick2-readout.md) less the measured "
                                 "saving of slab/notes/qick2-lean.md (routed, in q2_ro)", clock="R", slack=0.616),
    "averager": dict(res=(2229, 3312, 7.5, 32, 4),
                     src="measured, routed OOC at 299.52 MHz, q2_avg AW=16 RB=12 (slab/notes/qick2-avgcap.md 12.8); URAM scales with AW",
                     clock="R", slack=0.370),
    "rawcap": dict(res=(231, 858, 0, 16, 0),
                   src="measured, routed OOC at 299.52 MHz, q2_rawcap AW=15 (slab/notes/qick2-avgcap.md 12.8); URAM scales with words",
                   clock="R", slack=0.886),
    # conductor.cmd_slice (q2_axis_skid, W = 168): a player's ready is constant 1, so its slice
    # keeps only the output entry (168 + 2 FF; the input mux is the merge's); a readout's slice
    # keeps both entries and the output entry's 2:1 mux
    "cmd_slice_player": dict(res=(4, 170, 0, 0, 0), src="est (q2_axis_skid output entry: 168 data + valid + ready FF)",
                             clock="G", slack=None),
    "cmd_slice_readout": dict(res=(172, 339, 0, 0, 0), src="est (q2_axis_skid, both entries: 2 x 168 data FF, 168 mux LUT)",
                              clock="G", slack=None),
    "readout_port": dict(res=(900, 1400, 0, 0, 0), src="est (q2_ro: templates, loaders, crossings; FIFO counted apart)",
                         clock="R", slack=None),
}


def schema_has_multi(c):
    return any(tn.get("kind") == "multi" for ch in c.get("channels", []) for tn in ch.get("tones", []))


# LUT and FF per tone to take from the routed run (eight frames, RTL before frame_count) for k frames: synthesis differences of
# one player (qick2-frames.md), with what the RTL change itself saved; in between, straight lines
FRAMES_SAVE = {8: (190, -23), 4: (600, 1038), 3: (696, 1302), 2: (807, 1568), 1: (924, 1832)}


def frames_res(k):
    """The ledger with k frames, per tone: the routed run with eight less the measured saving."""
    ks = sorted(FRAMES_SAVE)
    lo = max([x for x in ks[:-1] if x <= k] or ks[:1])
    hi = ks[ks.index(lo) + 1]
    f = (k - lo) / (hi - lo)
    d = [round(a + (b - a) * f) for a, b in zip(FRAMES_SAVE[lo], FRAMES_SAVE[hi])]
    l, r, *z = BLOCKS["frames_tone"]["res"]
    return (l - d[0], r - d[1], *z)


def estimate(c):
    """Return dict(rows=[(name, count, res)], total, percent, risks=[...])."""
    rows = []
    rows.append(("shell (PS side, RF-board control)", 1, BLOCKS["shell"]["res"]))
    rows.append(("system registers, AXI split, command port", 1, BLOCKS["sys"]["res"]))
    ntone = sum(len(ch["tones"]) for ch in c["channels"])
    if ntone:
        from . import schema as _s
        nramp = sum(1 for ch in c["channels"] for tn in ch["tones"] if _s.tone_ramps(tn, c))
        if ntone - nramp:
            rows.append(("tone player" + (" (slim)" if _s.player_slim(c) else ""), ntone - nramp,
                         BLOCKS["player_slim" if _s.player_slim(c) else "player"]["res"]))
        if nramp:
            rows.append(("tone player with ramps (CHIRP = 1)", nramp, BLOCKS["player_chirp"]["res"]))
        if _s.player_stream(c):
            rows.append(("streaming, per tone (ring, unpacker, queues)", ntone, BLOCKS["stream_tone"]["res"]))
            rows.append(("streaming, shared burst reader", 1, BLOCKS["stream_reader"]["res"]))
            rows.append(("PL DDR4 controller and SmartConnect", 1, BLOCKS["stream_memory"]["res"]))
        if _s.player_frames(c):
            for ch in range(len(c["channels"])):
                k = _s.frame_count(c, ch)
                rows.append((f"phase frames, {k} per tone, channel {c['channels'][ch]['name']}", len(c["channels"][ch]["tones"]), frames_res(k)))
        if _s.player_bits(c):
            rows.append(("result bits to the players", 1, BLOCKS["bits"]["res"]))
            rows.append(("second threshold, per readout", len(c["readouts"]), BLOCKS["bits_readout"]["res"]))
        if _s.follow_loops(c):
            rows.append(("feedback loops from a readout's trace", _s.follow_loops(c), BLOCKS["follow"]["res"]))
        g = BLOCKS["generator_slim" if _s.player_slim(c) else "generator"]["res"]
        mf, mp = BLOCKS["multitone_fixed"]["res"], BLOCKS["multitone_per_tone"]["res"]
        for ch in c["channels"]:
            for tn in ch["tones"]:
                el, eb, eu = board.env_cost(tn["envelope_words"])
                mem = board.env_memory(tn["envelope_words"]).replace("lutram", "LUT RAM").replace("block", "block RAM").replace("ultra", "UltraRAM")
                if tn.get("kind") == "multi" and tn.get("band", "full") == "limited":
                    n, ns = tn["count"], tn["sets"]
                    bf, bp = BLOCKS["mtbl_fixed"]["res"], BLOCKS["mtbl_per_tone"]["res"]
                    tab = (n * ns * 80 + 63) // 64
                    envb = max(0.0, tn["envelope_words"] * 64 / 36864 - 1.0)   # lanes 5 and 13; 512 words in the fixed part
                    rows.append((f"band-limited block {tn['name']} ({n} tones, {ns} sets, {tn['envelope_words']} env words)", 1,
                                 tuple(bf[i] + n * bp[i] + (tab if i == 0 else envb if i == 2 else 0) for i in range(5))))
                    continue
                if tn.get("kind") == "multi":
                    n, ns = tn["count"], tn["sets"]
                    tab = (n * ns * 80 + 63) // 64            # tone table in LUT RAM (64 bits per LUT)
                    rows.append((f"multi-tone block {tn['name']} ({n} tones, {ns} sets, {tn['envelope_words']} env words, {mem})", 1,
                                 tuple(mf[i] + n * mp[i] + (el + tab if i == 0 else eb if i == 2 else eu if i == 3 else 0)
                                       for i in range(5))))
                    continue
                rows.append((f"generator {tn['name']} ({tn['envelope_words']} env words, {mem})", 1,
                             (g[0] + el, g[1], g[2] + eb, eu, g[4])))
                if _s.tone_ramps(tn, c):
                    rows.append((f"   ramps on generator {tn['name']} (RAMPS = 1)", 1, BLOCKS["generator_ramps"]["res"]))
        from . import schema
        extra = sum(sum(schema.subtones(tn) for tn in ch["tones"]) - 1 for ch in c["channels"])
        if extra:
            rows.append(("summing stage, per extra tone", extra, BLOCKS["sum_per_extra_tone"]["res"]))
        nopt = sum(1 for ch in c["channels"] if ch.get("output_options"))
        if nopt:
            rows.append(("DAC output options (q2_dacopt), per channel", nopt, BLOCKS["dac_options"]["res"]))
    for cp in c["captures"]:
        if cp.get("type") == "q2_rawcap":
            r = BLOCKS["rawcap"]["res"]
            rows.append((f"raw burst {cp['name']} ({cp['words']} words, UltraRAM)", 1,
                         (r[0], r[1], 0, board.rawcap_uram(cp["words"]), 0)))
            continue
        r = BLOCKS["capture_4096"]["res"]
        f = cp["words"] / 4096
        rows.append((f"raw capture {cp['name']} ({cp['words']} words)", 1, (r[0], r[1], max(0.5, r[2] * f), 0, 0)))
    for ro in c.get("readouts", []):
        r, q = BLOCKS["readout_fullband"]["res"], BLOCKS["readout_port"]["res"]
        wram = max(0.5, ro["weight_clocks"] / 1024 * 1.0) - 1.0      # 1 RAMB36 of weights in the measured block
        fifo = 224 * ro["results"] / 36864.0                          # 224-bit result records
        rows.append((f"readout {ro['name']} (full band, {ro['weight_clocks']} weight clocks, {ro['results']} results)", 1,
                     (r[0] + q[0], r[1] + q[1], r[2] + wram + round(fifo + 0.49), 0, r[4])))
        av = ro.get("averager")
        if av:
            r = BLOCKS["averager"]["res"]
            tb = 0 if av["mem"] == "ultra" else (1 << av["aw"]) * 144 / 36864
            rows.append((f"averager on {ro['name']} (2^{av['aw']} entries, {av['mem']})", 1,
                         (r[0], r[1], r[2] + tb, board.avg_uram(av["aw"], av["mem"]), r[4])))
    ntrig = len(c.get("triggers") or [])
    if ntrig:
        rows.append(("trigger output (player and pins)", ntrig, BLOCKS["trigger"]["res"]))
    if c.get("conductor"):
        r = BLOCKS["conductor"]["res"]
        mem = c["conductor"]["memory_kb"] / 16 * 4.5
        rows.append(("conductor (RISC-Q + helper registers)", 1, (r[0], r[1], mem, 0, r[4])))
        if c["conductor"].get("cmd_slice"):
            nt = sum(len(ch["tones"]) for ch in c["channels"]) + ntrig
            nro = len(c.get("readouts", []))
            rows.append(("command slices to players (conductor.cmd_slice)", nt, BLOCKS["cmd_slice_player"]["res"]))
            if nro:
                rows.append(("command slices to readouts (conductor.cmd_slice)", nro, BLOCKS["cmd_slice_readout"]["res"]))
    total = [0.0] * 5
    for _, n, r in rows:
        for i in range(5):
            total[i] += n * r[i]
    avail = (board.DEVICE["lut"], board.DEVICE["ff"], board.DEVICE["bram36"], board.DEVICE["uram"], board.DEVICE["dsp"])
    pct = [100.0 * t / a for t, a in zip(total, avail)]
    risks = []
    gm = 7.68 * c["clocks"]["N"] * 2          # G and R from the plan (B = 7.68 N MHz)
    gl, rl = f"G {gm:.2f} MHz", f"R {gm / 2:.2f} MHz"
    slow = gm < 599.04 - 1e-6
    hi = "medium (slower G than measured)" if slow else "high"
    if ntone:
        risks.append(("generator", gl, hi,
                      "+0.169 ns out of context; +0.003 ns in the tProc v2 lab design (measured)"))
        risks.append(("player", gl, hi, "+0.053 ns out of context with its AXI wrapper; at 599.04 MHz the full step-3 builds missed by -0.04 to -0.17 ns (measured)"))
        from . import schema as _s
        if _s.player_chirp(c):
            risks.append(("ramps ([player] chirp)", gl, hi,
                          "players CHIRP = 1: +0.053 ns OOC routed at 599.04 MHz is the CHIRP = 1 run (+0.071 ns CHIRP = 0 "
                          "at synthesis), 18 more DSP each; generator RAMPS = 1: +0.090 ns OOC with sample resolution "
                          "and ramps together (est. for ramps alone, between that and +0.169 ns); not yet in a full design "
                          "(the g1 build without ramps closed at +0.020 ns)"))
    if any(tn.get("band") == "limited" for ch in c["channels"] for tn in ch["tones"]):
        risks.append(("band-limited block", gl, "medium" if slow else "high",
                      BL_RISK))
    if any(tn.get("kind") == "multi" and tn.get("band", "full") == "full" for ch in c["channels"] for tn in ch["tones"]):
        risks.append(("multi-tone", gl, "medium" if slow else "high",
                      "+0.141 ns routed out of context at 537.6 MHz, 6 tones (measured); worst path in a core's phase, "
                      "as the generator"))
    if any(len(ch["tones"]) > 1 for ch in c["channels"]):
        risks.append(("summing stage", gl, "low (est)", "one adder and a saturation per register stage"))
    if any(ch.get("output_options") for ch in c["channels"]):
        risks.append(("output options", gl, "medium" if slow else "high",
                      "+0.006 ns routed out of context at 537.6 MHz (measured); worst path the dither add into the lane's offset"))
    if ntrig:
        risks.append(("trigger outputs", gl, "medium", "+0.145 ns routed out of context at 553 MHz, the player at the PMOD pads' end of the device (measured)"))
    if c.get("conductor"):
        risks.append(("conductor", gl if c["conductor"].get("clock") == "G" else rl, hi if c["conductor"].get("clock") == "G" else "low", "+0.012 ns out of context as a system (measured)"))
    if c.get("readouts"):
        risks.append(("readout", rl, "low", "+0.954 ns routed out of context at 307.2 MHz (measured)"))
    if c["captures"]:
        risks.append(("capture", rl, "low (est)", "block RAM write, compare of a 48-bit time"))
    if any(ro.get("averager") for ro in c.get("readouts", [])):
        risks.append(("averager", rl, "low", "+0.370 ns routed out of context at 299.52 MHz (measured); its table sits in "
                      "the UltraRAM column X0, far from the readout (two R registers between them)"))
    names = ("LUT", "FF", "RAMB36", "URAM", "DSP")
    for n, p in zip(names, pct):
        if p > 70:
            risks.append(("placement", n, "high" if p > 85 else "medium", f"{p:.0f} % of the device"))
    return dict(rows=rows, total=total, avail=avail, percent=pct, risks=risks, names=names)


# What finished builds needed, against this estimate (LUT, FF in % of the device). The estimate leaves out what routing and
# replication add, so it is scaled by the one 16-channel image built from today's blocks (x16-slim-bfg1: estimate 34.9 / 49.4,
# built 41.74 / 44.38). Slices fill long before LUTs do; built LUT % + FF % orders the builds well.
BUILT = (  # name, built LUT %, FF %, CLB %, how it went
    ("g1-bfg1-branch", 14.28, 13.52, 29.07, "closed at the first try"),
    ("x16-slim-bfg1", 41.74, 44.38, 84.93, "closed at +0.001 ns; earlier tries missed"),
    ("x16-bfg1", 54.50, 56.53, 97.95, "closed only after repeated repairs"),
)
SCALE = (41.74 / 34.9, 44.38 / 49.4)


def fit(c, e=None):
    """Will it fit? dict(level, lut, ff, why): level 'ok' (no more than the largest image that closed without long repairs),
    'tight' (up to the largest image ever closed), 'too big' (more than any image built). Based on size only, not on timing."""
    e = e or estimate(c)
    p = e["percent"]
    lut, ff = p[0] * SCALE[0], p[1] * SCALE[1]
    s, slim, full = lut + ff, sum(BUILT[1][1:3]), sum(BUILT[2][1:3])
    hard = [f"{n} {x:.0f} %" for n, x in zip(e["names"][2:], p[2:]) if x > 90]
    level = "too big" if s > full or hard else "tight" if s > slim + 0.5 else "ok"
    ref = BUILT[2] if level == "too big" else BUILT[1]
    why = (f"expected LUT {lut:.0f} %, FF {ff:.0f} % (sum {s:.0f}); {BUILT[1][0]} has sum {slim:.0f} and {BUILT[1][4]}; "
           f"{BUILT[2][0]} has sum {full:.0f} and {BUILT[2][4]}")
    if hard:
        why += "; over 90 %: " + ", ".join(hard)
    return dict(level=level, lut=round(lut, 1), ff=round(ff, 1), why=why, nearest=ref[0])


def report(c):
    e = estimate(c)
    out = [f"Resource estimate for {c['name']} (sums of per-block numbers; see estimate.py for sources)", ""]
    out.append(f"{'block':52s} {'n':>3s} {'LUT':>8s} {'FF':>8s} {'RAMB36':>7s} {'URAM':>5s} {'DSP':>5s}")
    for name, n, r in e["rows"]:
        out.append(f"{name[:52]:52s} {n:3d} {n*r[0]:8.0f} {n*r[1]:8.0f} {n*r[2]:7.1f} {n*r[3]:5.0f} {n*r[4]:5.0f}")
    t, a, p = e["total"], e["avail"], e["percent"]
    out.append(f"{'total':52s} {'':3s} {t[0]:8.0f} {t[1]:8.0f} {t[2]:7.1f} {t[3]:5.0f} {t[4]:5.0f}")
    out.append(f"{'device':52s} {'':3s} {a[0]:8d} {a[1]:8d} {a[2]:7d} {a[3]:5d} {a[4]:5d}")
    out.append(f"{'percent':52s} {'':3s} {p[0]:7.1f}% {p[1]:7.1f}% {p[2]:6.1f}% {p[3]:4.0f}% {p[4]:4.1f}%")
    out.append("")
    f = fit(c, e)
    out.append(f"Fit: {f['level'].upper()}: {f['why']}")
    out.append("")
    out.append("Timing risk (worst first):")
    for blk, clk, lvl, why in e["risks"]:
        out.append(f"  {blk:14s} {clk:14s} {lvl:10s} {why}")
    return "\n".join(out), e
