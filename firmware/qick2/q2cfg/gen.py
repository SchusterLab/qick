"""Generate a QICK II design from a normalized configuration.

Outputs (in one directory, all named after the build):
  q2_core_<n>.sv     the fabric design: time base, AXI split, command port, players,
                     generators, summing stages, captures (simulated end to end)
  q2_top_<n>.sv      pins, the block-design shell, clock buffers, the RF-board output gate,
                     USR_ACCESS, and q2_core
  shell_<n>.tcl      the block design: PS, RF data converter, RF-board SPI/GPIO, AXI
                     interconnect, the UID and gate GPIOs (what PYNQ's .hwh must describe)
  <n>.xdc            pins (from the lab image's ios.xdc) and timing constraints
  build_<n>.tcl      Vivado project, synthesis, implementation, reports, bitstream
  sources_<n>.f      every HDL file, one per line (also used by the simulation)
  <n>.q2.json        the description the library reads (address map, channels, clocks)
  build.json         the build record (UID, configuration, source commit); finish_build.py
                     adds timing, utilisation and sha256s after the build

Why a SystemVerilog top with a small block design (and not one large block design):
- PYNQ needs a .hwh, which only a block design produces, and its RF-data-converter and SPI
  drivers read their parameters from it. So PS, RF data converter and the RF-board IPs stay
  in a block design, named exactly as in the stock RF-board design so the library's RF-board
  code (rfboard.py, rfbox, rfbox_detect) works unchanged.
- Everything QICK II is plain RTL generated from the configuration, instantiated by name,
  parameters written out, readable and diffable; no IP packaging, no module references, no
  block-design regeneration when a channel is added. The library learns it from <n>.q2.json.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess

from . import board, schema

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.normpath(os.path.join(HERE, "..", ".."))          # firmware/
REPO = os.path.normpath(os.path.join(FW, ".."))
STOCK_BD = os.path.join(FW, "projects", "qick_tprocv2_216_rfbv2_standard", "bd_2023-1.tcl")
IOS_XDC = os.path.join(FW, "projects", "slab_tprocv2_216", "ios.xdc")
VIVADO = "2024.1"
DESC_VERSION = 1
REGMAP_VERSION = 1
# Pipeline numbers of the generated core, measured in simulation (firmware/qick2/sim/run_core.py
# prints them; the bench fails if they change). G cycles unless stated.
TIMING = dict(
    player_time_offset=15,      # player time - system time: startAt for system time t carries T = t + 15
    dac_latency=54,             # DAC word for player time T leaves q2_core at player time T + 54 (q2_sum PIPE 2)
    readout_lead_r=19,          # a window must reach q2_ro 19 R clocks before its first word (17 + 2 for the registered take)
    # closed loop, measured in the step-3 bench (q2_core ports, G cycles):
    ro_bit_to_conductor=28,     # last ADC word of a window -> its bit in the result register (conductor on G; on G/2 the
                                # bench counts to the same G-side register, the R crossing follows)
    ro_bit_to_push=53,          # bit -> s3_reset.c's startAt leaves the conductor (conductor on G; see TIMING_COND)
    loop_adc_to_dac=201,        # last ADC word -> first DAC word of s3_reset.c's conditional pulse at the default TFB
                                # (conductor on G: its start was 66 G after the push)
)
# per conductor clock (conductor.clock), measured in the same bench with s3_reset.c
TIMING_COND = {
    "G": dict(ro_bit_to_push=53, s3_tfb=248, loop_adc_to_dac=201),
    "G/2": dict(ro_bit_to_push=110, s3_tfb=280, loop_adc_to_dac=234),
}


def timing(c):
    """The image's timing: TIMING, the conductor clock's numbers, and the generator pipeline
    options (each adds a G cycle between the player and the DAC: dac_latency follows; the player's
    time offset and T_OFF do not, the options sit after the issue stage). loop_adc_to_dac does not
    change: s3_reset.c places its window at Q2_DAC_LATENCY + 16 after the readout pulse, so the
    window's last ADC word moves with the DAC (measured: 233 G on G/2, 202 G on G with 3 added
    cycles, within the 1 G of R-phase alignment); the room between push and start shrinks by the
    added cycles instead (42 -> 38 on G/2, 66 -> 64 on G)."""
    t = dict(TIMING, **(TIMING_COND[c["conductor"]["clock"]] if c.get("conductor") else {}))
    if schema.player_slim(c):
        # [player] slim: T_OFF is SLIM_CLOCKS less, so a player's time runs that much less ahead of
        # system time, and its output for player time T comes that much sooner after T. In system
        # time a pulse for player time T is where it was.
        t["player_time_offset"] -= schema.SLIM_CLOCKS
        t["dac_latency"] -= schema.SLIM_CLOCKS
    n = schema.gen_pipe_clocks(c)
    t["gen_pipe_clocks"] = n
    t["dac_latency"] += n
    if schema.player_chirp(c):
        # [player] chirp: the single tones' generator cores have ramps, RAMP_CLOCKS later (measured
        # in run_core.py); like a pipeline option the whole image's DAC latency follows (a multi-tone
        # block's player leads that much less instead: schema.player_lead)
        t["gen_ramp_clocks"] = schema.gen_ramp_clocks(c)
        t["dac_latency"] += t["gen_ramp_clocks"]
    # a multi-tone block adds clocks before its generator core(s) (MT_LAT full-rate, mtbl_lat
    # band-limited); its player runs that far ahead instead (schema.player_lead: T_OFF and the
    # generator's TZ_LOAD), so every tone keeps the DAC latency of a plain generator and no other
    # path is delayed; the block's commands need that much more notice
    t["max_player_lead"] = schema.max_player_lead(c)
    t["player_pipe"] = schema.player_pipe(c)   # the model's Cfg.pipe (flags only; no time changes)
    if schema.cmd_slice_clocks(c):
        # conductor.cmd_slice: every command (conductor and PS) reaches its player or readout this many
        # G later; command times keep their meaning, the room between a push and its start shrinks by it
        t["cmd_slice_clocks"] = schema.cmd_slice_clocks(c)
    return t


Q2_BASE = 0x4_0100_0000          # PS address of the QICK II window (16 MB, 256 regions of 64 KB)
Q2_RANGE = 0x0100_0000

# player build parameters (qick2_player_axi); T_OFF = P_OUT + 1 + generator issue delay, measured
# by the step-1 simulation (sim/run_s1.py) for this generator: see slab/notes/qick2-top.md
AVG_PIPE = 2          # R registers between a readout's trace outputs and its averager (all signals alike)
PLAYER = dict(CHIRP=0, KE=16, D_LEAD=24, CNOTICE=24, FIFO=32, LW=4, T_OFF=20, TIME_ZERO=1, TP_NUM=1, TP_DEN=1)
# With [player] chirp a single tone's player also gets CHIRP = 1 and RAMP_WORD = 1 (player_params).
# FIFO: pulse records outstanding at the generator (not a command limit). CMDQ (from the
# configuration, player_start_queue, default 8): startAt commands a player holds before their
# times; one more is dropped and sets cmd_lost.

def player_params(t, c):
    """qick2_player_axi parameters of plan tone t (T_OFF with its lead; CMDQ apart). A tone with
    ramps (schema.tone_ramps): CHIRP = 1 and the 240-bit wave word (RAMP_WORD = 1)."""
    prm = dict(PLAYER, T_OFF=PLAYER["T_OFF"] + t["lead"])
    if schema.player_slim(c):
        # PASS = 0: the slim generator does not play today's wave words
        prm.update(SLIM=1, PASS=0, T_OFF=prm["T_OFF"] - schema.SLIM_CLOCKS)
    if t.get("ramps"):
        prm.update(CHIRP=1, RAMP_WORD=1)
    if schema.player_stream(c):
        prm.update(STREAM=1)
    if schema.player_frames(c):
        prm.update(FRAMES=1, NFRAMES=schema.frame_count(c, t["channel"]))
    if schema.player_bits(c):
        prm.update(BITS=1)
    if schema.follow_loops(c):
        prm.update(FOLLOW=1)
    return prm


TRIG_FIXED = 11        # G cycles from the player time of a slim player to q2_dig's pins, without its DLY (run_core.py)


def trigger_params(c):
    """Of a trigger output: (qick2_player_axi parameters, q2_dig's DLY). Always the slim player. Its time is the tones' own
    (same T_OFF rule, so the same offset to system time in every image) and its pins change when a DAC word of the same
    player time leaves q2_core (timing.dac_latency, counted from the player time; so is TRIG_FIXED, whatever T_OFF is)."""
    prm = dict(PLAYER, SLIM=1, PASS=0)
    if schema.player_slim(c):
        prm["T_OFF"] -= schema.SLIM_CLOCKS
    if schema.player_bits(c):
        prm.update(BITS=1)
    return prm, timing(c)["dac_latency"] - TRIG_FIXED


def wave_width(t):
    """Bits of tone t's wave word: 240 with ramps (frate, grate), else the v6 word's 160."""
    return 240 if t.get("ramps") else 160


SOURCES_CORE = [
    "qick2/hdl/q2_axil_split.sv", "qick2/hdl/q2_sys.sv", "qick2/hdl/q2_cmd_sw.sv",
    "qick2/hdl/q2_axil_stream.sv", "qick2/hdl/q2_sum.sv", "qick2/hdl/q2_dacopt.sv", "qick2/hdl/q2_capture.sv",
    "ip/qick2_player_v1/src/qick2_player.sv", "ip/qick2_player_v1/src/qick2_player_axi.sv",
    "ip/axis_sg_b_v1/src/cand_gen_pkg.sv", "ip/axis_sg_b_v1/src/cand_gen_core.sv",
    "ip/axis_sg_b_v1/src/sg_b_envmem.sv", "ip/axis_sg_b_v1/src/sg_b_top.sv", "ip/axis_sg_b_v1/src/axis_sg_b_v1.v",
    "hdl/fifo_xpm.sv", "hdl/fifo_dc_axi_xpm.sv",
    "ip/axis_signal_gen_v6/src/synchronizer_n.vhd", "ip/axis_signal_gen_v6/src/data_writer.vhd",
    "ip/axis_signal_gen_v6/src/axi_slv_sg_v6.vhd",
]
SOURCES_TOP = ["projects/slab_tprocv2_216/hdl/rfb_gate.v"]
SHELL_IP = ["qick_vec2bit"]          # QICK IP cells in the shell (rfb_control)
SOURCES_RO = ["ip/qick2_readout_v1/src/qick2_ro_pkg.sv", "ip/qick2_readout_v1/src/qick2_ro_tone.sv",
              "ip/qick2_readout_v1/src/qick2_readout.sv", "qick2/hdl/q2_ro.sv"]
SOURCES_STREAM = ["qick2/hdl/q2_stream_ch.sv", "qick2/hdl/q2_stream_rd.sv", "qick2/hdl/q2_stream.sv"]
SOURCES_BITS = ["qick2/hdl/q2_bits.sv"]
SOURCES_TRIG = ["qick2/hdl/q2_dig.sv"]
SOURCES_FOLLOW = ["qick2/hdl/q2_follow.sv"]
SOURCES_SYNC = ["qick2/hdl/q2_sysref_div.sv", "qick2/hdl/q2_clktree.sv", "qick2/hdl/q2_clkregs.sv"]
SOURCES_COND = ["qick2/hdl/q2_helper.sv", "qick2/hdl/riscq/rq_np_zicond_mulreg.v", "qick2/hdl/q2_cond.sv",
                "qick2/hdl/q2_cond_cdc.sv"]

# RF-board pins (ios.xdc). Outputs go through rfb_gate (in the order of its port list).
RFB_OUT = ["DB_1V8_BRD_SEL", "DB_1V8_BRD_SEL_SEL0", "DB_1V8_BRD_SEL_SEL1", "DB_1V8_BRD_SEL_SEL2",
           "DB_1V8_PE_SI", "DB_1V8_PE_CLK", "DB_1V8_PE_LE", "DB_1V8_SDI", "DB_1V8_SER_CLK",
           "DB_1V8_CSn", "DB_1V8_SEL0", "DB_1V8_SEL1", "DB_1V8_SEL2",
           "DAC_1V8_BIAS_SCLK", "DAC_1V8_BIAS_SDIN", "DAC_1V8_BIAS_CLRn", "DAC_1V8_BIAS_SYNCn",
           "DAC_1V8_BIAS_S0", "DAC_1V8_BIAS_S1", "DAC_1V8_BIAS_S2", "DAC_1V8_BIAS_SWEN",
           "TWOMHZ_1V8_PWR_SYNC", "SPARE0_1V8", "SPARE1_1V8", "SPARE2_1V8", "SPARE3_1V8", "SPARE4_1V8"]
RFB_VEC = {"DB_1V8_PE_LE", "DAC_1V8_BIAS_CLRn", "DAC_1V8_BIAS_SWEN"}   # [0:0] in the block design and gate
RFB_IN = ["DB_1V8_SDO", "DAC_1V8_BIAS_SDO", "FANFAILn_1V8", "OVERTEMPn_1V8"]


# ------------------------------------------------------------------------------------------------
# Plan: everything derived from the configuration (used by every output)
# ------------------------------------------------------------------------------------------------
def gen_type(t):
    """The generator region's type for plan tone t."""
    if not t["multi"]:
        return "axis_sg_b_v1"
    return "q2_mtbl" if t["multi"]["band"] == "limited" else "q2_mtone"


def nwords(t):
    """Output words plan tone t gives its DAC's sum stage."""
    return t["multi"]["count"] if t["multi"] and t["multi"]["band"] != "limited" else 1


def ck_g_mhz(c):
    """The G clock in MHz (the band-limited block's baseband runs at 2 complex samples per G)."""
    return board.clock_plan("integer", c["clocks"]["N"])["G_MHz"]


def plan(c):
    ck = board.clock_plan("integer", c["clocks"]["N"])
    tones = []
    for i, ch in enumerate(c["channels"]):
        for k, tn in enumerate(ch["tones"]):
            tones.append(dict(index=len(tones), channel=i, k=k, name=tn["name"],
                              env_words=tn["envelope_words"], env_log2=tn["envelope_words"].bit_length() - 1,
                              multi=(dict(count=tn["count"], sets=tn["sets"], band=tn.get("band", "full"),
                                          lat=schema.block_lat(tn, c))
                                     if tn.get("kind") == "multi" else None),
                              lead=schema.player_lead(tn, c), ramps=schema.tone_ramps(tn, c)))
    dac_blocks = sorted({ch["dac"] for ch in c["channels"]})
    adc_blocks = sorted({cp["adc"] for cp in c["captures"]} | {ro["adc"] for ro in c.get("readouts", [])})
    # The sample clock goes from the distribution tile to the others through each tile in
    # between (no tile hopping): every tile from the lowest to the highest used one, the
    # distribution tile included, is enabled. A tile no channel uses gets block 0, fed zeros
    # (the stock design has all tiles on, so it never meets this).
    # tile_sync: the converter IP offers the sync only when tile 0 is on, and only for tiles whose block 0 is on (tried
    # with the IP, 2026-12-29: otherwise it ignores the setting with a warning): these are switched on as fillers.
    TS = schema.tile_sync(c)
    def span(used, ck):
        return list(range(0 if TS else min(used | {ck}), max(used | {ck}) + 1))
    dac_tiles = span({int(d[0]) for d in dac_blocks}, board.DAC_CLOCK_TILE)
    adc_tiles = span({int(a[0]) for a in adc_blocks}, board.ADC_CLOCK_TILE) if adc_blocks else []
    filler_dac = ["%d0" % t for t in dac_tiles if not any(int(d[0]) == t and (not TS or d[1] == "0") for d in dac_blocks)]
    filler_adc = ["%d0" % t for t in adc_tiles if not any(int(a[0]) == t and (not TS or a[1] == "0") for a in adc_blocks)]
    # G comes from the lowest DAC tile that has a channel
    g_tile = int(dac_blocks[0][0]) if dac_blocks else board.DAC_CLOCK_TILE
    # address map: region numbers (64 KB each)
    regions = [dict(region=0, name="sys", type="q2_sys"), dict(region=1, name="cmd", type="q2_cmd_sw")]
    if c.get("conductor"):
        regions.append(dict(region=2, name="cond", type="q2_cond"))
    if schema.player_stream(c):
        regions.append(dict(region=3, name="stream", type="q2_stream"))
    if schema.player_bits(c):
        regions.append(dict(region=4, name="bits", type="q2_bits"))
    if schema.follow_loops(c):
        regions.append(dict(region=5, name="follow", type="q2_follow"))
    if schema.tile_sync(c):
        regions.append(dict(region=6, name="clktree", type="q2_clkregs"))
    for t in tones:
        b = 16 + 3 * t["index"]
        regions += [dict(region=b, name=f"player{t['index']}", type="qick2_player_axi", tone=t["index"]),
                    dict(region=b + 1, name=f"gen{t['index']}", type=gen_type(t), tone=t["index"]),
                    dict(region=b + 2, name=f"env{t['index']}", type="q2_axil_stream", tone=t["index"])]
    for i, ch in enumerate(c["channels"]):
        if ch.get("output_options"):
            regions.append(dict(region=224 + i, name=f"dacopt{i}", type="q2_dacopt", channel=i))
    for i, cp in enumerate(c["captures"]):
        ct = cp.get("type", "q2_capture")
        regions += [dict(region=128 + 2 * i, name=f"cap{i}", type=ct, capture=i),
                    dict(region=129 + 2 * i, name=f"cap{i}_data", type=ct + "_data", capture=i)]
    for i, ro in enumerate(c.get("readouts", [])):
        regions.append(dict(region=160 + i, name=f"ro{i}", type="q2_ro", readout=i))
        if ro.get("averager"):
            regions.append(dict(region=192 + i, name=f"avg{i}", type="q2_avg", readout=i))
    for i, tr in enumerate(schema.triggers(c)):
        regions += [dict(region=240 + 2 * i, name=f"tplayer{i}", type="qick2_player_axi", trigger=i),
                    dict(region=241 + 2 * i, name=f"dig{i}", type="q2_dig", trigger=i)]
    assert len({r["region"] for r in regions}) == len(regions) and all(r["region"] < 256 for r in regions)
    for r in regions:
        r["addr"] = Q2_BASE + (r["region"] << 16)
    readouts = [dict(index=i, target=len(tones) + i, name=ro["name"], adc=ro["adc"],
                     nw=ro["weight_clocks"].bit_length() - 1, tl=ro["templates"].bit_length() - 1,
                     fd=ro["results"].bit_length() - 1, qd=ro.get("window_queue", 4), avg=ro.get("averager"))
                for i, ro in enumerate(c.get("readouts", []))]
    # trigger outputs come after the readouts, so the other command targets keep their numbers
    trigs = [dict(index=i, target=len(tones) + len(readouts) + i, name=tr["name"], pins=tr["pins"],
                  inv=sum(1 << k for k, x in enumerate(tr["pins"]) if x in tr.get("invert", [])))
             for i, tr in enumerate(schema.triggers(c))]
    return dict(clocks=ck, tones=tones, readouts=readouts, triggers=trigs, dac_blocks=dac_blocks, adc_blocks=adc_blocks, dac_tiles=dac_tiles,
                adc_tiles=adc_tiles, filler_dac=filler_dac, filler_adc=filler_adc, g_tile=g_tile, regions=regions)


def cfg_hash(c):
    return int.from_bytes(hashlib.sha256(schema.canonical(c).encode()).digest()[:4], "big")


# ------------------------------------------------------------------------------------------------
# q2_core
# ------------------------------------------------------------------------------------------------
def gen_core(c, P):
    n = c["name"].replace("-", "_")
    tones, regs = P["tones"], P["regions"]
    NT, NS = len(tones), len(regs)
    ROs = P["readouts"]
    NR = len(ROs)
    TRs = P["triggers"]
    NTT = NT + NR + len(TRs)            # command targets: tones, then readouts, then trigger outputs
    NPL = NT + len(TRs)                 # players (of q2_bits): tones, then trigger outputs
    RW = schema.result_bits(c)          # conductor result word: 16, or 32 with more than 16 readouts
    IW = RW.bit_length() - 1
    nch = len(c["channels"])
    NF = max(1, nch + NR)
    L = []
    a = L.append
    a(f"// q2_core_{n}: generated by firmware/qick2/q2cfg (do not edit; edit the configuration and regenerate).")
    a(f"// Build '{c['name']}': {c.get('description', '')}")
    a("// Clocks: aclk (AXI, 100 MHz), gclk (G, generator clock), rclk (R = G / 2, same root).")
    a("// Address map (offsets in the PS window; region = 64 KB):")
    for r in regs:
        a(f"//   region {r['region']:3d}  0x{r['addr']:010X}  {r['name']:12s} {r['type']}")
    a("`timescale 1ns/1ps")
    a(f"module q2_core_{n} (")
    ports = ["input  wire aclk", "input  wire aresetn",
             "input  wire [31:0] s_axi_awaddr", "input  wire s_axi_awvalid", "output wire s_axi_awready",
             "input  wire [31:0] s_axi_wdata", "input  wire [3:0] s_axi_wstrb", "input  wire s_axi_wvalid",
             "output wire s_axi_wready", "output wire [1:0] s_axi_bresp", "output wire s_axi_bvalid",
             "input  wire s_axi_bready", "input  wire [31:0] s_axi_araddr", "input  wire s_axi_arvalid",
             "output wire s_axi_arready", "output wire [31:0] s_axi_rdata", "output wire [1:0] s_axi_rresp",
             "output wire s_axi_rvalid", "input  wire s_axi_rready",
             "input  wire [31:0] uid", "input  wire uid_valid",
             "input  wire gclk", "input  wire rclk"]
    TS = schema.tile_sync(c)
    if TS:
        ports += ["input  wire clk_ok", "input  wire blk_rstn", "input  wire [15:0] clk_status", "output wire clk_rst_req"]
    # resets: of the G and R domains, and of the AXI side of the blocks that talk to them (tile_sync: q2_clktree makes both)
    RG, RB = ("clk_ok", "blk_rstn") if TS else ("aresetn", "aresetn")
    for d in P["dac_blocks"]:
        ports.append(f"output wire [255:0] dac{d}_tdata")
    for ad in P["adc_blocks"]:
        ports.append(f"input  wire [127:0] adc{ad}_tdata")
    for t in TRs:
        ports.append(f"output wire [{len(t['pins']) - 1}:0] trig{t['index']}_pin")
    STR = schema.player_stream(c)
    if STR:
        ports += ["input  wire mclk", "input  wire mresetn", "input  wire mcalib", "output wire [31:0] str_araddr",
                  "output wire str_arvalid", "input  wire str_arready", "input  wire [255:0] str_rdata",
                  "input  wire [1:0] str_rresp", "input  wire str_rlast", "input  wire str_rvalid"]
    a("   " + ",\n   ".join(ports))
    a(");")
    a("")
    a("// ---------------------------------------------------------------- resets")
    a("(* ASYNC_REG = \"TRUE\" *) reg [3:0] g_rs = 4'd0, r_rs = 4'd0;")
    a(f"always @(posedge gclk or negedge {RG}) if (!{RG}) g_rs <= 4'd0; else g_rs <= {{g_rs[2:0], 1'b1}};")
    a(f"always @(posedge rclk or negedge {RG}) if (!{RG}) r_rs <= 4'd0; else r_rs <= {{r_rs[2:0], 1'b1}};")
    a("wire gresetn = g_rs[3];")
    # one registered copy of the G reset per block (dont_touch): the single net reached every
    # block across the device (build I: g_rs -> player t_now, -0.145 ns, 1.5 ns of route);
    # every block leaves reset one G later, all together
    grs = ["sys", "cmd", "cond", "core"] + [f"p{t['index']}" for t in P["tones"]] + \
          [f"g{t['index']}" for t in P["tones"]] + [f"ro{r['index']}" for r in P.get("readouts", [])] + \
          [f"{x}{t['index']}" for t in TRs for x in ("tp", "td")]
    SL = schema.cmd_slice_clocks(c)     # conductor.cmd_slice: a register slice per command target
    if SL:
        grs += [f"k{k}" for k in range(NTT)]
    # ... each fed by one of a few copies of the synchroniser's last stage (same cycle), one per
    # GRF blocks: that stage alone, held at the synchroniser, was 1.6 ns of wire from the far blocks
    GRF = 6
    ng = (len(grs) + GRF - 1) // GRF
    a(f"(* dont_touch = \"true\" *) reg [{ng - 1}:0] g_rsc = {ng}'d0;")
    a(f"always @(posedge gclk or negedge {RG}) if (!{RG}) g_rsc <= {ng}'d0; else g_rsc <= {{{ng}{{g_rs[2]}}}};")
    a("(* dont_touch = \"true\" *) reg " + ", ".join(f"gr_{x} = 1'b0" for x in grs) + ";")
    a("always @(posedge gclk) begin " + " ".join(f"gr_{x} <= g_rsc[{i // GRF}];" for i, x in enumerate(grs)) + " end")
    a("wire rresetn = r_rs[3];")
    a("// R phase in G without a per-cycle R-to-G path: gph toggles every G; R samples it at every R")
    a("// edge (G to R, a plain register path) and always sees the same value, which reaches G through a")
    a("// static synchroniser (false path). g_redge: the coming G edge is an R edge.")
    a("reg gph = 1'b0, r_gph = 1'b0;")
    a("(* ASYNC_REG = \"TRUE\" *) reg [2:0] gph_s = 3'd0;")
    a("always @(posedge gclk) begin gph <= ~gph; gph_s <= {gph_s[1:0], r_gph}; end")
    a("always @(posedge rclk) r_gph <= gph;")
    a("wire g_redge = gph == gph_s[2];")
    a("")
    a("// ---------------------------------------------------------------- AXI split")
    region_param = "".join("8'd%d, " % r["region"] for r in reversed(regs)).rstrip(", ")
    a(f"localparam int NS = {NS};")
    for sig, w in (("awaddr", 16), ("araddr", 16), ("wdata", 32), ("rdata", 32), ("wstrb", 4), ("bresp", 2), ("rresp", 2)):
        a(f"wire [NS*{w}-1:0] m_{sig};")
    for sig in ("awvalid", "awready", "wvalid", "wready", "bvalid", "bready", "arvalid", "arready", "rvalid", "rready"):
        a(f"wire [NS-1:0] m_{sig};")
    a(f"q2_axil_split #(.NS(NS), .REGION({{{region_param}}})) u_split (")
    a("   .aclk(aclk), .aresetn(aresetn),")
    a("   .s_awaddr(s_axi_awaddr), .s_awvalid(s_axi_awvalid), .s_awready(s_axi_awready),")
    a("   .s_wdata(s_axi_wdata), .s_wstrb(s_axi_wstrb), .s_wvalid(s_axi_wvalid), .s_wready(s_axi_wready),")
    a("   .s_bresp(s_axi_bresp), .s_bvalid(s_axi_bvalid), .s_bready(s_axi_bready),")
    a("   .s_araddr(s_axi_araddr), .s_arvalid(s_axi_arvalid), .s_arready(s_axi_arready),")
    a("   .s_rdata(s_axi_rdata), .s_rresp(s_axi_rresp), .s_rvalid(s_axi_rvalid), .s_rready(s_axi_rready),")
    a("   .m_awaddr(m_awaddr), .m_awvalid(m_awvalid), .m_awready(m_awready), .m_wdata(m_wdata), .m_wstrb(m_wstrb),")
    a("   .m_wvalid(m_wvalid), .m_wready(m_wready), .m_bresp(m_bresp), .m_bvalid(m_bvalid), .m_bready(m_bready),")
    a("   .m_araddr(m_araddr), .m_arvalid(m_arvalid), .m_arready(m_arready), .m_rdata(m_rdata), .m_rresp(m_rresp),")
    a("   .m_rvalid(m_rvalid), .m_rready(m_rready));")
    a("")

    def axi(k, aw=16, prefix="s_axi_", prot=False):
        """port connections of split master k for a slave with prefix and address width aw"""
        p = prefix
        s = [f".{p}awaddr(m_awaddr[16*{k} +: {aw}])", f".{p}awvalid(m_awvalid[{k}])", f".{p}awready(m_awready[{k}])",
             f".{p}wdata(m_wdata[32*{k} +: 32])", f".{p}wstrb(m_wstrb[4*{k} +: 4])", f".{p}wvalid(m_wvalid[{k}])",
             f".{p}wready(m_wready[{k}])", f".{p}bresp(m_bresp[2*{k} +: 2])", f".{p}bvalid(m_bvalid[{k}])",
             f".{p}bready(m_bready[{k}])", f".{p}araddr(m_araddr[16*{k} +: {aw}])", f".{p}arvalid(m_arvalid[{k}])",
             f".{p}arready(m_arready[{k}])", f".{p}rdata(m_rdata[32*{k} +: 32])", f".{p}rresp(m_rresp[2*{k} +: 2])",
             f".{p}rvalid(m_rvalid[{k}])", f".{p}rready(m_rready[{k}])"]
        if prot:
            s += [f".{p}awprot(3'd0)", f".{p}arprot(3'd0)"]
        return ", ".join(s)

    idx = {r["name"]: k for k, r in enumerate(regs)}
    a("// ---------------------------------------------------------------- system registers, time base")
    a("wire [47:0] t_now;")
    nz = max(1, len(tones))
    tzf = generator_tz_flag_option()
    a(f"wire [{nz}-1:0] t_zero;   // t_now == 0, one registered copy per generator (q2_sys)")
    a("wire clr_g;")
    BITS = schema.player_bits(c)
    if BITS:
        a(f"wire [16*{NPL}-1:0] pb_we, pb_wd; wire two_on;   // readout results to the players (q2_bits)")
    FOL = schema.follow_loops(c)
    if FOL:
        a(f"wire [{NT - 1}:0] fo_v; wire [2:0] fo_i; wire [31:0] fo_d;   // slot writes of the feedback loops (q2_follow)")
    a(f"wire [{NF}-1:0] flag_g;")
    ghz_khz = int(round(P["clocks"]["G_MHz"] * 1000))
    a(f"q2_sys #(.CFG_HASH(32'h{cfg_hash(c):08X}), .VERSION(32'h{REGMAP_VERSION:04X}{DESC_VERSION:04X}), "
      f".GCLK_KHZ(32'd{ghz_khz}), .NF({NF}), .NZ({nz})) u_sys (")
    a(f"   .aclk(aclk), .aresetn(aresetn), {axi(idx['sys'], prefix='s_')},")
    a("   .uid(uid), .uid_valid(uid_valid), .r_ready(rresetn),")
    a("   .gclk(gclk), .gresetn(gr_sys), .g_redge(g_redge), .t_now(t_now), .t_zero(t_zero), .flag_g(flag_g), .clr_g(clr_g));")
    if TS:
        a(f"q2_clkregs u_clkregs (.aclk(aclk), .aresetn(aresetn), {axi(idx['clktree'], prefix='s_')},")
        a("   .status(clk_status), .rst_req(clk_rst_req));")
    a("")
    if NTT:
        a("// ---------------------------------------------------------------- command port (software)")
        a((f"// targets 0..{NT - 1}: tone players; {NT}..{NT + NR - 1}: readouts" if NR else f"// targets 0..{NT - 1}: tone players")
          + (f"; {NT + NR}..{NTT - 1}: trigger outputs" if TRs else ""))
        a(f"wire [{NTT}*168-1:0] cmd_tdata;")
        a(f"wire [{NTT}-1:0] cmd_tvalid, cmd_tready;")
        a(f"q2_cmd_sw #(.NT({NTT})) u_cmd (.aclk(aclk), .aresetn({RB}), {axi(idx['cmd'], prefix='s_')},")
        a("   .gclk(gclk), .gresetn(gr_cmd), .m_tdata(cmd_tdata), .m_tvalid(cmd_tvalid), .m_tready(cmd_tready));")
        a("")
        a(f"wire [{NTT}*168-1:0] pc_tdata;")
        a(f"wire [{NTT}-1:0] pc_tvalid, pc_tready;")
        cd = c.get("conductor")
        CST = schema.cond_stream(c)
        cs1 = ", .STREAM(1)" if CST else ""
        cs2 = ",\n   .cs_rst(cs_rst), .cs_req(cs_req), .cs_we(cs_we), .cs_addr(cs_addr), .cs_wdata(cs_wdata), .cs_rv(cs_rv), .cs_rdata(cs_rdata)" if CST else ""
        if CST:
            a("wire cs_rst, cs_req, cs_we, cs_rv; wire [2:0] cs_addr; wire [31:0] cs_wdata, cs_rdata;   // conductor.stream")
        if cd:
            aw = (cd["memory_kb"] * 1024).bit_length() - 1
            a("// ---------------------------------------------------------------- conductor")
            a("// Its command output goes to target c_target (tone or readout); it has priority over the software port")
            a("// (a word from software waits in q2_cmd_sw's output register while the conductor's passes).")
            a(f"wire [167:0] c_tdata; wire [7:0] c_target; wire [{NTT}-1:0] c_onehot; wire c_bad, c_tvalid, c_tready;")
            a(f"wire res_set_g; wire [{RW - 1}:0] res_bits_g;")
            if cd["clock"] == "G/2":
                a("// on the R clock (conductor.clock = \"G/2\"): time, results and commands cross in q2_cond_cdc")
                a(f"wire [47:0] t_c; wire res_set_c; wire [{RW - 1}:0] res_bits_c;")
                a(f"wire [167:0] cc_tdata; wire [7:0] cc_target; wire [{NTT}-1:0] cc_onehot; wire cc_bad, cc_tvalid, cc_tready;")
                a(f"q2_cond #(.AW({aw}), .NT({NTT}), .HELPER({int(bool(cd['helper']))})" + (f", .RW({RW})" if RW != 16 else "") + cs1 + f") u_cond (.aclk(aclk), .aresetn({RB}),")
                a(f"   {axi(idx['cond'], prefix='s_')},")
                a("   .gclk(rclk), .gresetn(rresetn), .t_now(t_c), .res_set_g(res_set_c), .res_bits_g(res_bits_c),")
                a("   .m_tdata(cc_tdata), .m_target(cc_target), .m_sel(cc_onehot), .m_bad(cc_bad), .m_tvalid(cc_tvalid), .m_tready(cc_tready)" + cs2 + ");")
                a(f"q2_cond_cdc #(.NT({NTT})" + (f", .RW({RW})" if RW != 16 else "") + ") u_ccdc (.gclk(gclk), .g_redge(g_redge), .rclk(rclk), .t_now(t_now), .t_c(t_c),")
                a("   .res_set_g(res_set_g), .res_bits_g(res_bits_g), .res_set_c(res_set_c), .res_bits_c(res_bits_c),")
                a("   .s_tdata(cc_tdata), .s_sel(cc_onehot), .s_bad(cc_bad), .s_tvalid(cc_tvalid), .s_tready(cc_tready),")
                a("   .m_tdata(c_tdata), .m_sel(c_onehot), .m_bad(c_bad), .m_tvalid(c_tvalid), .m_tready(c_tready));")
                a("assign c_target = cc_target;   // (for the bench; the merge uses the one-hot select)")
            else:
                a(f"q2_cond #(.AW({aw}), .NT({NTT}), .HELPER({int(bool(cd['helper']))})" + (f", .RW({RW})" if RW != 16 else "") + cs1 + f") u_cond (.aclk(aclk), .aresetn({RB}),")
                a(f"   {axi(idx['cond'], prefix='s_')},")
                a("   .gclk(gclk), .gresetn(gr_cond), .t_now(t_now), .res_set_g(res_set_g), .res_bits_g(res_bits_g),")
                a("   .m_tdata(c_tdata), .m_target(c_target), .m_sel(c_onehot), .m_bad(c_bad), .m_tvalid(c_tvalid), .m_tready(c_tready)" + cs2 + ");")
            a(f"wire [{NTT}-1:0] c_sel;")
            mg = "mg" if SL else "pc"
            if SL:
                a("// conductor.cmd_slice: the merge drives mg_*; a register slice per target (q2_axis_skid) gives pc_*")
                a(f"wire [{NTT}*168-1:0] mg_tdata;")
                a(f"wire [{NTT}-1:0] mg_tvalid, mg_tready;")
            a("genvar gi;")
            a(f"generate for (gi = 0; gi < {NTT}; gi++) begin : g_merge")
            a("   assign c_sel[gi] = c_tvalid & c_onehot[gi];")
            a(f"   assign {mg}_tdata[168*gi +: 168] = c_sel[gi] ? c_tdata : cmd_tdata[168*gi +: 168];")
            a(f"   assign {mg}_tvalid[gi] = c_sel[gi] | cmd_tvalid[gi];")
            a(f"   assign cmd_tready[gi] = {mg}_tready[gi] & ~c_sel[gi];")
            a("end endgenerate")
            a(f"assign c_tready = |(c_sel & {mg}_tready) | (c_tvalid & c_bad);   // a bad target is dropped")
            if SL:
                a("// Every output of a slice is a register (valid, data, and the ready back to the merge), so the")
                a("// route from the conductor's crossing to a target splits at the slice; each slice has its own")
                a("// reset copy. Commands reach the targets 1 G later (description: timing.cmd_slice_clocks).")
                for k in range(NTT):
                    a(f"q2_axis_skid #(.W(168)) u_cslice{k} (.clk(gclk), .rstn(gr_k{k}), "
                      f".s_tdata(mg_tdata[168*{k} +: 168]), .s_tvalid(mg_tvalid[{k}]), .s_tready(mg_tready[{k}]),")
                    a(f"   .m_tdata(pc_tdata[168*{k} +: 168]), .m_tvalid(pc_tvalid[{k}]), .m_tready(pc_tready[{k}]));")
        else:
            a("assign pc_tdata = cmd_tdata; assign pc_tvalid = cmd_tvalid; assign cmd_tready = pc_tready;")
        a("")
    if STR:
        a("// ---------------------------------------------------------------- pulse records from the PL memory")
        a(f"wire [{NT}-1:0] st_rst, so_valid, sh_we, sh_room, sr_we, sr_room, st_rdy, st_ferr;")
        a(f"wire [{NT}*4-1:0] so_idx; wire [{NT}*40-1:0] sh_dat; wire [{NT}*62-1:0] sr_dat; wire [{NT}*13-1:0] st_lvl;")
        a(f"q2_stream #(.NT({NT}){', .COND(1)' if schema.cond_stream(c) else ''}) u_stream (.aclk(aclk), .aresetn({RB}), {axi(idx['stream'], prefix='s_')},")
        a("   .gclk(gclk), .st_rst(st_rst), .so_valid(so_valid), .so_idx(so_idx), .sh_we(sh_we), .sh_dat(sh_dat), .sh_room(sh_room),")
        a("   .sr_we(sr_we), .sr_dat(sr_dat), .sr_room(sr_room), .st_rdy(st_rdy), .st_ferr(st_ferr), .st_lvl(st_lvl),")
        if schema.cond_stream(c):
            a(f"   .cclk({'rclk' if c['conductor']['clock'] == 'G/2' else 'gclk'}), .cs_rst(cs_rst), .cs_req(cs_req), .cs_we(cs_we), .cs_addr(cs_addr), .cs_wdata(cs_wdata), .cs_rv(cs_rv), .cs_rdata(cs_rdata),")
        a("   .mclk(mclk), .mresetn(mresetn), .mcalib(mcalib), .m_araddr(str_araddr), .m_arvalid(str_arvalid), .m_arready(str_arready),")
        a("   .m_rdata(str_rdata), .m_rresp(str_rresp), .m_rlast(str_rlast), .m_rvalid(str_rvalid));")
        a("")
    gpp = c.get("generator") or {k: 0 for k in schema.GEN_PIPE}
    for t in tones:
        i = t["index"]
        a(f"// ---------------------------------------------------------------- tone {i}: {t['name']} "
          f"(channel {c['channels'][t['channel']]['name']}, DAC {c['channels'][t['channel']]['dac']})")
        a(f"wire [{wave_width(t) - 1}:0] wave{i}_tdata; wire wave{i}_tvalid, wave{i}_tready;")
        nsub = nwords(t)
        a(f"wire [{256 * nsub - 1}:0] tone{i}_tdata; wire tone{i}_tvalid;")
        a(f"wire [31:0] env{i}_tdata; wire env{i}_tvalid, env{i}_tready;")
        # a block's player leads by its block latency (schema.player_lead): T_OFF + lead
        prm = ", ".join(f".{k}({v})" for k, v in player_params(t, c).items())
        if schema.player_start_queue(c) != 8:
            prm += f", .CMDQ({schema.player_start_queue(c)})"
        if t["lead"]:
            a(f"// player {i} runs {t['lead']} G cycles ahead (T_OFF {player_params(t, c)['T_OFF'] - t['lead']} + {t['lead']}): its block adds "
              f"{t['lead']} clocks, so its output for player time T leaves at T + the DAC latency like every tone's")
        a(f"qick2_player_axi #({prm}) u_player{i} (")
        a(f"   .s_axi_aclk(aclk), .s_axi_aresetn({RB}), {axi(idx['player%d' % i], aw=8, prot=True)},")
        a(f"   .aclk(gclk), .aresetn(gr_p{i}),")
        a(f"   .s_cmd_axis_tdata(pc_tdata[168*{i} +: 168]), .s_cmd_axis_tvalid(pc_tvalid[{i}]), .s_cmd_axis_tready(pc_tready[{i}]),")
        a(f"   .m_wave_axis_tdata(wave{i}_tdata), .m_wave_axis_tvalid(wave{i}_tvalid), .m_wave_axis_tready(wave{i}_tready),")
        if STR:
            a(f"   .st_rst(st_rst[{i}]), .so_valid(so_valid[{i}]), .so_idx(so_idx[4*{i} +: 4]), .sh_we(sh_we[{i}]), .sh_dat(sh_dat[40*{i} +: 40]), "
              f".sh_room(sh_room[{i}]), .sr_we(sr_we[{i}]), .sr_dat(sr_dat[62*{i} +: 62]), .sr_room(sr_room[{i}]),")
            a(f"   .st_rdy(st_rdy[{i}]), .st_ferr(st_ferr[{i}]), .st_lvl(st_lvl[13*{i} +: 13]),")
        a(f"   .t_clk(gclk), .t_time_abs(t_now)" + (f", .ro_we(pb_we[16*{i} +: 16]), .ro_wd(pb_wd[16*{i} +: 16])" if BITS else "")
          + (f", .fo_v(fo_v[{i}]), .fo_i(fo_i), .fo_d(fo_d)" if FOL else "") + ");")
        if schema.player_pipe(c) != 12:
            # qick2_player_axi does not pass PIPE on: set it on the player inside (one more emitter stage)
            a(f"defparam u_player{i}.player.PIPE = {schema.player_pipe(c)};")
        a(f"q2_axil_stream u_env{i} (.aclk(aclk), .aresetn({RB}), {axi(idx['env%d' % i], prefix='s_')},")
        a(f"   .m_tdata(env{i}_tdata), .m_tvalid(env{i}_tvalid), .m_tready(env{i}_tready));")
        tzl = (16 * t["lead"]) & 0xFFFFFFFF   # the generator's sample count at time zero: 16 x the player's lead
        if t["multi"] and t["multi"]["band"] == "limited":
            a(f"// band-limited multi-tone block: {t['multi']['count']} tones from one player summed at baseband, "
              f"{t['multi']['sets']} tone sets (q2_mtbl; adds {t['multi']['lat']} clocks)")
            a(f"q2_mtbl #(.N({t['env_log2']}), .NT({t['multi']['count']}), .NS({t['multi']['sets']}), .TIME_ZERO(1), "
              f".TZ_LOAD({tzl}), .EXTRA_LAT(0), .PIPE_IN({gpp['pipe_in']}), .PIPE_PH({gpp['pipe_ph']}), "
              f".PIPE_DSP({gpp['pipe_dsp']}), .PIPE_OUT({gpp['pipe_out']})" + (", .TZ_FLAG(1)" if tzf else "") + f") u_gen{i} (")
        elif t["multi"]:
            a(f"// multi-tone block: {t['multi']['count']} tones from one player, {t['multi']['sets']} tone sets "
              f"(q2_mtone; tone k of the block at tone{i}_tdata[256 k +: 256])")
            a(f"q2_mtone #(.N({t['env_log2']}), .NT({t['multi']['count']}), .NS({t['multi']['sets']}), .TIME_ZERO(1), "
              f".TZ_LOAD({tzl}), .EXTRA_LAT(0), .PIPE_IN({gpp['pipe_in']}), .PIPE_PH({gpp['pipe_ph']}), "
              f".PIPE_DSP({gpp['pipe_dsp']}), .PIPE_OUT({gpp['pipe_out']})" + (", .TZ_FLAG(1)" if tzf else "") + f") u_gen{i} (")
        else:
            if t["ramps"]:
                a(f"// frequency and gain ramps ([player] chirp): 240-bit wave word, core {schema.RAMP_CLOCKS} G later")
            a(f"axis_sg_b_v1 #(.N({t['env_log2']}), .COMPAT_HALF(0), .TIME_ZERO(1), .TZ_LOAD(0), .EXTRA_LAT(0), "
              f".PIPE_IN({gpp['pipe_in']}), .PIPE_PH({gpp['pipe_ph']}), .PIPE_DSP({gpp['pipe_dsp']}), .PIPE_OUT({gpp['pipe_out']})"
              + (", .TZ_FLAG(1)" if tzf else "") + (", .RAMPS(1)" if t["ramps"] else "")
              + (", .SLIM(1)" if schema.player_slim(c) else "") + f") u_gen{i} (")
        a(f"   .s_axi_aclk(aclk), .s_axi_aresetn({RB}), {axi(idx['gen%d' % i], aw=6, prot=True)},")
        a(f"   .s0_axis_aclk(aclk), .s0_axis_aresetn({RB}), .s0_axis_tdata(env{i}_tdata), .s0_axis_tvalid(env{i}_tvalid), .s0_axis_tready(env{i}_tready),")
        a(f"   .aclk(gclk), .aresetn(gr_g{i}), .s1_axis_tdata(wave{i}_tdata), .s1_axis_tvalid(wave{i}_tvalid), .s1_axis_tready(wave{i}_tready),")
        a(f"   .m_axis_tready(1'b1), .m_axis_tvalid(tone{i}_tvalid), .m_axis_tdata(tone{i}_tdata),")
        a(f"   .t_clk(gclk), .t_time_abs(t_now)" + (f", .t_time_zero(t_zero[{tones.index(t)}])" if tzf else "") + ");")
        a("")
    for t in TRs:
        i, tg = t["index"], t["target"]
        prm, dly = trigger_params(c)
        prm = ", ".join(f".{k}({v})" for k, v in prm.items())
        if schema.player_start_queue(c) != 8:
            prm += f", .CMDQ({schema.player_start_queue(c)})"
        a(f"// ---------------------------------------------------------------- trigger output {i}: {t['name']} (command target {tg}), pins {', '.join(t['pins'])}")
        a(f"wire [159:0] twave{i}_tdata; wire twave{i}_tvalid, twave{i}_tready;")
        a(f"qick2_player_axi #({prm}) u_tplayer{i} (")
        a(f"   .s_axi_aclk(aclk), .s_axi_aresetn({RB}), {axi(idx['tplayer%d' % i], aw=8, prot=True)},")
        a(f"   .aclk(gclk), .aresetn(gr_tp{i}),")
        a(f"   .s_cmd_axis_tdata(pc_tdata[168*{tg} +: 168]), .s_cmd_axis_tvalid(pc_tvalid[{tg}]), .s_cmd_axis_tready(pc_tready[{tg}]),")
        a(f"   .m_wave_axis_tdata(twave{i}_tdata), .m_wave_axis_tvalid(twave{i}_tvalid), .m_wave_axis_tready(twave{i}_tready),")
        a("   .t_clk(gclk), .t_time_abs(t_now)" + (f", .ro_we(pb_we[16*{NT + i} +: 16]), .ro_wd(pb_wd[16*{NT + i} +: 16])" if BITS else "") + ");")
        if schema.player_pipe(c) != 12:
            a(f"defparam u_tplayer{i}.player.PIPE = {schema.player_pipe(c)};")
        np_ = len(t["pins"])
        a(f"// its pins change when a DAC word of the same player time leaves this module (timing.dac_latency {timing(c)['dac_latency']})")
        a(f"q2_dig #(.NP({np_}), .DLY({dly}), .INV({np_}'d{t['inv']})) u_dig{i} (.aclk(aclk), .aresetn({RB}), {axi(idx['dig%d' % i], aw=8, prefix='s_')},")
        a(f"   .gclk(gclk), .gresetn(gr_td{i}), .s_wave_tdata(twave{i}_tdata), .s_wave_tvalid(twave{i}_tvalid), .s_wave_tready(twave{i}_tready),")
        a(f"   .pin(trig{i}_pin));")
        a("")
    flags = []
    for ci, ch in enumerate(c["channels"]):
        ts = [t for t in tones if t["channel"] == ci]
        K = sum(nwords(t) for t in ts)
        cat = ", ".join(f"tone{t['index']}_tdata" for t in reversed(ts))
        a(f"// ---------------------------------------------------------------- channel {ci}: {ch['name']}, DAC {ch['dac']}, {K} tone(s)")
        a(f"wire clip{ci};")
        if ch.get("output_options"):
            a(f"// output options (offset, dither, raw codes, round to 14 bits): q2_dacopt, region dacopt{ci}")
            a(f"wire [16*18-1:0] od{ci}; wire raw_en{ci}, rnd14_{ci}; wire [16*16-1:0] raw_w{ci};")
            a(f"q2_dacopt u_dopt{ci} (.aclk(aclk), .aresetn({RB}), {axi(idx['dacopt%d' % ci], aw=8, prefix='s_')},")
            a(f"   .gclk(gclk), .od(od{ci}), .raw_en(raw_en{ci}), .rnd14(rnd14_{ci}), .raw_w(raw_w{ci}));")
            a(f"q2_sum #(.K({K}), .OPT(1)) u_sum{ci} (.clk(gclk), .din({{{cat}}}), .dout(dac{ch['dac']}_tdata), .clip(clip{ci}),")
            a(f"   .od(od{ci}), .raw_en(raw_en{ci}), .rnd14(rnd14_{ci}), .raw_w(raw_w{ci}));")
        else:
            a(f"q2_sum #(.K({K})) u_sum{ci} (.clk(gclk), .din({{{cat}}}), .dout(dac{ch['dac']}_tdata), .clip(clip{ci}),")
            a("   .od('0), .raw_en(1'b0), .rnd14(1'b0), .raw_w('0));")
        flags.append(f"clip{ci}")
        a("")
    for r in ROs:
        flags.append(f"ro{r['index']}_fault")
        a(f"wire ro{r['index']}_rbv, ro{r['index']}_bit, ro{r['index']}_fault; wire [15:0] ro{r['index']}_tag;")
        if BITS:
            a(f"wire ro{r['index']}_fb, ro{r['index']}_sb, ro{r['index']}_bit2;")
        if r.get("avg") or FOL:
            k = r["index"]
            a(f"wire ro{k}_trv, ro{k}_trf, ro{k}_trl; wire [15:0] ro{k}_trt; wire [26:0] ro{k}_tri, ro{k}_trq; wire [1:0] ro{k}_evd;")
    a("assign flag_g = {" + (", ".join(reversed(flags)) if flags else "1'b0") + "};"
      + ("   // bit k < channels: clip of channel k; then one bit per readout: a readout fault" if NR else ""))
    a("")
    for i, cp in enumerate(c["captures"]):
        aw = cp["words"].bit_length() - 1
        a(f"// ---------------------------------------------------------------- capture {i}: {cp['name']}, ADC {cp['adc']}")
        if cp.get("type") == "q2_rawcap":
            a("// raw burst in UltraRAM (q2_rawcap: q2_capture's ports and registers, plus PAGE at 0x20)")
            a(f"q2_rawcap #(.L(8), .AW({aw}), .MEM(\"ultra\"), .RL({schema.AVG_RL})) u_cap{i} (.aclk(aclk), .aresetn({RB}),")
        else:
            a(f"q2_capture #(.L(8), .AW({aw})) u_cap{i} (.aclk(aclk), .aresetn({RB}),")
        a(f"   {axi(idx['cap%d' % i], prefix='s_')},")
        a(f"   {axi(idx['cap%d_data' % i], prefix='m_')},")
        a(f"   .rclk(rclk), .rresetn(rresetn), .gclk(gclk), .g_redge(g_redge), .t_now_g(t_now), .x(adc{cp['adc']}_tdata));")
        a("")
    for r in ROs:
        k = r["index"]
        a(f"// ---------------------------------------------------------------- readout {k}: {r['name']}, ADC {r['adc']} (command target {r['target']})")
        qd = f", .QD({r['qd']})" if r["qd"] != 4 else ""
        qd += ", .BITS(1)" if BITS else ""
        a(f"q2_ro #(.NW({r['nw']}), .TL({r['tl']}), .FD({r['fd']}){qd}) u_ro{k} (.aclk(aclk), .aresetn({RB}),")
        a(f"   {axi(idx['ro%d' % k], prefix='s_')},")
        a(f"   .gclk(gclk), .g_redge(g_redge), .gresetn(gr_ro{k}), .t_now(t_now), .clr_g(clr_g),")
        a(f"   .s_tdata(pc_tdata[168*{r['target']} +: 168]), .s_tvalid(pc_tvalid[{r['target']}]), .s_tready(pc_tready[{r['target']}]),")
        a(f"   .rb_valid_g(ro{k}_rbv), .rb_bit_g(ro{k}_bit), .rb_tag_g(ro{k}_tag), .fault_g(ro{k}_fault),"
          + (f" .rb_fb_g(ro{k}_fb), .rb_sb_g(ro{k}_sb), .rb_bit2_g(ro{k}_bit2)," if BITS else ""))
        av = r.get("avg")
        if not av:
            tr = f",\n   .tr_valid(ro{k}_trv), .tr_first(ro{k}_trf), .tr_last(ro{k}_trl), .tr_tag(ro{k}_trt), .tr_i(ro{k}_tri), .tr_q(ro{k}_trq), .ev_dec(ro{k}_evd)" if FOL else ""
            a(f"   .rclk(rclk), .rresetn(rresetn), .x(adc{r['adc']}_tdata){tr});")
            a("")
            continue
        a(f"   .rclk(rclk), .rresetn(rresetn), .x(adc{r['adc']}_tdata),")
        a(f"   .tr_valid(ro{k}_trv), .tr_first(ro{k}_trf), .tr_last(ro{k}_trl), .tr_tag(ro{k}_trt), .tr_i(ro{k}_tri), "
          f".tr_q(ro{k}_trq), .ev_dec(ro{k}_evd));")
        a(f"// averager {k} on readout {k}'s trace (q2_avg, slab/notes/qick2-avgcap.md section 12). Every trace signal")
        a(f"// and ev_dec pass the same {AVG_PIPE} R registers (the readout sits by the ADC, the table in the UltraRAM")
        a(f"// column), so ev_dec still leads the first trace sample by EVD = {schema.AVG_EVD} R clocks.")
        a(f"(* shreg_extract = \"no\" *) reg [74:0] avp{k} [0:{AVG_PIPE - 1}];")
        a(f"initial for (int j = 0; j < {AVG_PIPE}; j++) avp{k}[j] = '0;")
        a(f"always_ff @(posedge rclk) begin avp{k}[0] <= {{ro{k}_evd, ro{k}_trq, ro{k}_tri, ro{k}_trt, ro{k}_trl, ro{k}_trf, ro{k}_trv}};"
          + (f" for (int j = 1; j < {AVG_PIPE}; j++) avp{k}[j] <= avp{k}[j-1];" if AVG_PIPE > 1 else "") + " end")
        q = f"avp{k}[{AVG_PIPE - 1}]"
        a(f"q2_avg #(.AW({av['aw']}), .RB({av['rb']}), .MEM(\"{av['mem']}\"), .MEMH(\"block\"), .RL({schema.AVG_RL}), "
          f".EVD({schema.AVG_EVD})) u_avg{k} (.aclk(aclk), .aresetn({RB}),")
        a(f"   {axi(idx['avg%d' % k], prefix='s_')},")
        a(f"   .rclk(rclk), .rresetn(rresetn), .tr_valid({q}[0]), .tr_first({q}[1]), .tr_last({q}[2]), "
          f".tr_tag({q}[18:3]), .tr_i({q}[45:19]), .tr_q({q}[72:46]), .ev_dec({q}[74:73]));")
        a("")
    if BITS:
        cat = lambda x: "{" + ", ".join(x.replace("#", str(r["index"])) for r in reversed(ROs)) + "}"      # noqa: E731
        a("// ---------------------------------------------------------------- results to the players")
        fk = (lambda x: ("fw_" + x + ", ") if FOL else "")                                                 # noqa: E731
        if FOL:
            a("// ---------------------------------------------------------------- feedback during a measurement")
            a("// A loop's two bits go on like those of one more readout.")
            a(f"wire [{FOL - 1}:0] fw_fv, fw_fb, fw_sv, fw_sb; wire [{4 * FOL - 1}:0] fw_fi, fw_si;")
            a(f"q2_follow #(.NK({FOL}), .NR({NR}), .NT({NT})) u_follow (.aclk(aclk), .aresetn({RB}), {axi(idx['follow'], prefix='s_')},")
            a(f"   .rclk(rclk), .rresetn(rresetn), .tr_v({cat('ro#_trv')}), .tr_f({cat('ro#_trf')}), .tr_t({cat('ro#_trt')}),")
            a(f"   .tr_i({cat('ro#_tri')}), .tr_q({cat('ro#_trq')}),")
            a("   .gclk(gclk), .g_redge(g_redge), .gresetn(gr_core), .fb_v(fw_fv), .fb_b(fw_fb), .sb_v(fw_sv), .sb_b(fw_sb), .fb_i(fw_fi), .sb_i(fw_si),")
            a("   .fo_v(fo_v), .fo_i(fo_i), .fo_d(fo_d));")
        cf = lambda k, x: "{" + fk(k) + cat(x)[1:]                                                         # noqa: E731
        a(f"q2_bits #(.NT({NPL}), .NR({NR + FOL}), .KD({schema.BITS_DERIVED})) u_bits (.aclk(aclk), .aresetn({RB}), {axi(idx['bits'], prefix='s_')},")
        a(f"   .gclk(gclk), .gresetn(gr_core), .fb_v({cf('fv', 'ro#_fb')}), .fb_b({cf('fb', 'ro#_bit')}), .sb_v({cf('sv', 'ro#_sb')}), .sb_b({cf('sb', 'ro#_bit2')}),")
        a(f"   .fb_i({cf('fi', 'ro#_tag[3:0]')}), .sb_i({cf('si', 'ro#_tag[12:9]')}), .two(two_on), .pb_we(pb_we), .pb_wd(pb_wd));")
        a("")
    if NR and c.get("conductor"):
        a("// ---------------------------------------------------------------- results to the conductor")
        a(f"// A window's bit goes to bit tag[{IW - 1}:0] of the result word ({RW} bits) when tag[15] or tag[14] is set; a window")
        a("// with tag[15] set delivers the word (RES_WAIT returns it) and starts a new one. A window with")
        a("// tag[15:14] = 00 (an averaged window: tag[14:0] is its row p for q2_avg) leaves the word alone,")
        a("// so averaged windows may sit between the feedback windows of one result word.")
        a(f"reg [{RW - 1}:0] res_acc = '0, res_word = '0; reg res_fire = 1'b0;")
        a("always @(posedge gclk) begin : res_collect")
        a(f"   logic [{RW - 1}:0] acc; logic fire;")
        a("   acc = res_acc; fire = 1'b0;")
        for r in ROs:
            k = r["index"]
            if BITS:
                a(f"   if (ro{k}_sb && two_on) acc[ro{k}_tag[12:9]] = ro{k}_bit2;     // [player] bits: the second threshold's bit")
            a(f"   if (ro{k}_rbv && (ro{k}_tag[15] || ro{k}_tag[14])) begin acc[ro{k}_tag[{IW - 1}:0]] = ro{k}_bit; fire = fire | ro{k}_tag[15]; end")
        a("   res_fire <= gr_core & fire; res_word <= acc;")
        a("   res_acc <= (!gr_core || fire) ? '0 : acc;")
        a("end")
        a("assign res_set_g = res_fire; assign res_bits_g = res_word;")
        a("")
    elif c.get("conductor"):
        a("assign res_set_g = 1'b0; assign res_bits_g = '0;   // no readout: the PS stand-in RES only")
        a("")
    a("endmodule")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------
# q2_top
# ------------------------------------------------------------------------------------------------
# the DDR4 pins of the shell with [player] stream (placed by the controller from the board files)
DDR4_PINS = [("act_n", "output", ""), ("adr", "output", "[16:0] "), ("ba", "output", "[1:0] "), ("bg", "output", "[1:0] "),
             ("ck_c", "output", ""), ("ck_t", "output", ""), ("cke", "output", ""), ("cs_n", "output", "[1:0] "),
             ("dm_n", "inout ", "[3:0] "), ("dq", "inout ", "[31:0] "), ("dqs_c", "inout ", "[3:0] "),
             ("dqs_t", "inout ", "[3:0] "), ("odt", "output", ""), ("reset_n", "output", "")]
STOCK_DDR4 = os.path.join(FW, "projects", "qick_tprocv2_216_standard", "bd_2023-1.tcl")   # the controller's settings
STREAM_MEM = 0x5_0000_0000       # PS address of the PL DDR4 (4 GB, second PS master port)


def gen_top(c, P):
    n = c["name"].replace("-", "_")
    rfb = c["rf_board"]["present"]
    L = []
    a = L.append
    a(f"// q2_top_{n}: generated by firmware/qick2/q2cfg (do not edit; edit the configuration and regenerate).")
    a("// Pins, the block-design shell (q2_shell), clock buffers, the RF-board output gate, USR_ACCESS, q2_core.")
    a("`timescale 1ns/1ps")
    a(f"module q2_top_{n} (")
    ports = []
    for d in P["dac_blocks"] + P["filler_dac"]:
        ports += [f"output wire vout{d}_v_p", f"output wire vout{d}_v_n"]
    for ad in P["adc_blocks"] + P["filler_adc"]:
        ports += [f"input  wire vin{ad}_v_p", f"input  wire vin{ad}_v_n"]
    ports += ["input  wire dac2_clk_clk_p", "input  wire dac2_clk_clk_n"]
    if P["adc_tiles"]:
        ports += ["input  wire adc2_clk_clk_p", "input  wire adc2_clk_clk_n"]
    ports += ["input  wire sysref_in_diff_p", "input  wire sysref_in_diff_n",
              "output wire [1:0] CLK104_CLK_SPI_MUX_SEL_LS"]
    if rfb:
        ports += [f"output wire {p}" for p in RFB_OUT] + [f"input  wire {p}" for p in RFB_IN]
    for t in P["triggers"]:
        ports += [f"output wire {x}" for x in t["pins"]]
    TS = schema.tile_sync(c)
    if TS:
        ports += ["input  wire pl_clk_p", "input  wire pl_clk_n", "input  wire pl_sysref_p", "input  wire pl_sysref_n"]
    STR = schema.player_stream(c)
    if STR:
        ports += [f"{d} wire {w}ddr4_sdram_c0_{p}" for p, d, w in DDR4_PINS]
        ports += ["input  wire default_sysclk_c0_300mhz_clk_p", "input  wire default_sysclk_c0_300mhz_clk_n"]
    a("   " + ",\n   ".join(ports))
    a(");")
    a("")
    a("wire pl_clk0, pl_clk1, aresetn;" if TS else "wire pl_clk0, pl_clk1, aresetn, clk_g_src;")
    a("wire [39:0] q2_awaddr, q2_araddr;")
    a("wire q2_awvalid, q2_awready, q2_wvalid, q2_wready, q2_bvalid, q2_bready, q2_arvalid, q2_arready, q2_rvalid, q2_rready;")
    a("wire [31:0] q2_wdata, q2_rdata; wire [3:0] q2_wstrb; wire [1:0] q2_bresp, q2_rresp;")
    a("wire [2:0] q2_awprot, q2_arprot;")
    a("wire [31:0] uid; wire uid_valid;")
    a("wire [1:0] gate_ctrl; wire [3:0] gate_status;")
    a("")
    if TS:
        a("// ---------------------------------------------------------------- clocks: G and R = G / 2 from the clock chip")
        a("// PL_CLK / 4 on a SYSREF edge, then one MMCM: /2 and /4 of its VCO (q2_clktree). Synchronous to each other,")
        a("// and always at the same phase against SYSREF, to which the converter tiles are aligned.")
        a("wire g_src, r_src, clk_ok, blk_rstn, clk_rst_req, user_sysref_dac, user_sysref_adc; wire [15:0] clk_status;")
        a("wire gclk, rclk;")
        a("(* CLOCK_DELAY_GROUP = \"q2_gr\" *) wire gclk_n;")
        a("(* CLOCK_DELAY_GROUP = \"q2_gr\" *) wire rclk_n;")
        a("BUFGCE u_bufg_g (.I(g_src), .CE(1'b1), .O(gclk_n));")
        a("BUFGCE u_bufg_r (.I(r_src), .CE(1'b1), .O(rclk_n));")
        a(f"q2_clktree #(.N({P['clocks']['N']})) u_clktree (")
        a("   .pl_clk_p(pl_clk_p), .pl_clk_n(pl_clk_n), .pl_sysref_p(pl_sysref_p), .pl_sysref_n(pl_sysref_n),")
        a("   .aclk(pl_clk0), .aresetn(aresetn), .rst_req(clk_rst_req), .clk_ok(clk_ok), .blk_rstn(blk_rstn), .status(clk_status),")
        a("   .g_src(g_src), .r_src(r_src), .gclk(gclk), .rclk(rclk), .user_sysref_dac(user_sysref_dac), .user_sysref_adc(user_sysref_adc));")
    else:
        a("// ---------------------------------------------------------------- clocks: G and R = G / 2 from one source")
        a("// Two BUFGCE_DIV on the RF-DAC tile clock (DIV 1 and 2), in one clock-delay group: G and R are")
        a("// synchronous (timed against each other); no MMCM, so no added jitter on the 599 MHz paths.")
        a("wire gclk, rclk;")
        a("(* CLOCK_DELAY_GROUP = \"q2_gr\" *) wire gclk_n;")
        a("(* CLOCK_DELAY_GROUP = \"q2_gr\" *) wire rclk_n;")
        a("BUFGCE_DIV #(.BUFGCE_DIVIDE(1)) u_bufg_g (.I(clk_g_src), .CE(1'b1), .CLR(1'b0), .O(gclk_n));")
        a("BUFGCE_DIV #(.BUFGCE_DIVIDE(2)) u_bufg_r (.I(clk_g_src), .CE(1'b1), .CLR(1'b0), .O(rclk_n));")
    a("assign gclk = gclk_n;")
    a("assign rclk = rclk_n;")
    a("")
    a("// ---------------------------------------------------------------- UID (USR_ACCESS, set at write_bitstream)")
    a("USR_ACCESSE2 u_uid (.CFGCLK(), .DATA(uid), .DATAVALID(uid_valid));")
    a("")
    # RF data converter AXIS
    for d in P["dac_blocks"]:
        a(f"wire [255:0] dac{d}_tdata;")
    for d in P["filler_dac"]:
        a(f"wire [255:0] dac{d}_tdata = 256'd0;   // clock-distribution tile, no channel: zeros")
    for ad in P["adc_blocks"] + P["filler_adc"]:
        a(f"wire [127:0] adc{ad}_tdata;")
    a("")
    if rfb:
        for p in RFB_OUT:
            a(f"wire {'[0:0] ' if p in RFB_VEC else ''}bd_{p};")
    a("")
    a("// ---------------------------------------------------------------- block-design shell")
    s = ["   .pl_clk0(pl_clk0)", "   .pl_clk1(pl_clk1)", "   .aresetn_100(aresetn)"]
    if TS:
        s.append("   .user_sysref_dac(user_sysref_dac)")
        if P["adc_tiles"]:
            s.append("   .user_sysref_adc(user_sysref_adc)")
    else:
        s.append(f"   .clk_dac{P['g_tile']}(clk_g_src)")
    for sig, w in (("awaddr", 40), ("awprot", 3), ("awvalid", 1), ("awready", 1), ("wdata", 32), ("wstrb", 4),
                   ("wvalid", 1), ("wready", 1), ("bresp", 2), ("bvalid", 1), ("bready", 1), ("araddr", 40),
                   ("arprot", 3), ("arvalid", 1), ("arready", 1), ("rdata", 32), ("rresp", 2), ("rvalid", 1),
                   ("rready", 1)):
        s.append(f"   .M_AXI_Q2_{sig}(q2_{sig})")
    for t in P["dac_tiles"]:
        s += [f"   .dac{t}_aclk(gclk)", f"   .dac{t}_aresetn(aresetn_g)"]
    for d in P["dac_blocks"] + P["filler_dac"]:
        s += [f"   .s{d}_axis_tdata(dac{d}_tdata)", f"   .s{d}_axis_tvalid(1'b1)", f"   .s{d}_axis_tready()",
              f"   .vout{d}_v_p(vout{d}_v_p)", f"   .vout{d}_v_n(vout{d}_v_n)"]
    for t in P["adc_tiles"]:
        s += [f"   .adc{t}_aclk(rclk)", f"   .adc{t}_aresetn(aresetn_r)"]
    for ad in P["adc_blocks"] + P["filler_adc"]:
        s += [f"   .m{ad}_axis_tdata(adc{ad}_tdata)", f"   .m{ad}_axis_tvalid()", f"   .m{ad}_axis_tready(1'b1)",
              f"   .vin{ad}_v_p(vin{ad}_v_p)", f"   .vin{ad}_v_n(vin{ad}_v_n)"]
    s += ["   .dac2_clk_clk_p(dac2_clk_clk_p)", "   .dac2_clk_clk_n(dac2_clk_clk_n)"]
    if P["adc_tiles"]:
        s += ["   .adc2_clk_clk_p(adc2_clk_clk_p)", "   .adc2_clk_clk_n(adc2_clk_clk_n)"]
    s += ["   .sysref_in_diff_p(sysref_in_diff_p)", "   .sysref_in_diff_n(sysref_in_diff_n)",
          "   .CLK104_CLK_SPI_MUX_SEL_LS(CLK104_CLK_SPI_MUX_SEL_LS)",
          "   .fw_uid_in(uid)", "   .fw_uid_valid_in(uid_valid)",
          "   .gate_ctrl(gate_ctrl)", "   .gate_status(gate_status)"]
    if STR:
        a("wire mclk, mresetn, mcalib, str_arvalid, str_arready, str_rlast, str_rvalid;")
        a("wire [31:0] str_araddr; wire [255:0] str_rdata; wire [1:0] str_rresp;")
        if TS:
            a("// the memory side of the streams is reset with the fabric clocks")
            a("(* ASYNC_REG = \"TRUE\" *) reg [2:0] am_s = 3'd0;")
            a("always @(posedge mclk or negedge blk_rstn) if (!blk_rstn) am_s <= 3'd0; else am_s <= {am_s[1:0], 1'b1};")
            a("wire mresetn_b = mresetn & am_s[2];")
        s += [f"   .ddr4_sdram_c0_{p}(ddr4_sdram_c0_{p})" for p, _, _ in DDR4_PINS]
        s += ["   .default_sysclk_c0_300mhz_clk_p(default_sysclk_c0_300mhz_clk_p)",
              "   .default_sysclk_c0_300mhz_clk_n(default_sysclk_c0_300mhz_clk_n)",
              "   .ddr_ui_clk(mclk)", "   .ddr_aresetn(mresetn)", "   .ddr_calib(mcalib)",
              "   .S_AXI_STR_araddr(str_araddr)", "   .S_AXI_STR_arlen(8'd31)", "   .S_AXI_STR_arsize(3'd5)",
              "   .S_AXI_STR_arburst(2'b01)", "   .S_AXI_STR_arcache(4'b0011)", "   .S_AXI_STR_arprot(3'b000)",
              "   .S_AXI_STR_arlock(1'b0)", "   .S_AXI_STR_arqos(4'd0)",
              "   .S_AXI_STR_arvalid(str_arvalid)", "   .S_AXI_STR_arready(str_arready)", "   .S_AXI_STR_rdata(str_rdata)",
              "   .S_AXI_STR_rresp(str_rresp)", "   .S_AXI_STR_rlast(str_rlast)", "   .S_AXI_STR_rvalid(str_rvalid)",
              "   .S_AXI_STR_rready(1'b1)"]
    if rfb:
        for p in RFB_OUT:
            if p != "TWOMHZ_1V8_PWR_SYNC" and not p.startswith("SPARE"):
                s.append(f"   .rfb_{p}(bd_{p})")
        s += ["   .rfb_DB_1V8_SDO(DB_1V8_SDO)", "   .rfb_DAC_1V8_BIAS_SDO(DAC_1V8_BIAS_SDO)"]
    a("q2_shell q2_shell_i (\n" + ",\n".join(s) + ");")
    a("")
    a("// resets of the converter interfaces, in their clocks")
    a("(* ASYNC_REG = \"TRUE\" *) reg [2:0] ag_s = 3'd0, ar_s = 3'd0;")
    RG = "clk_ok" if TS else "aresetn"
    a(f"always @(posedge gclk or negedge {RG}) if (!{RG}) ag_s <= 3'd0; else ag_s <= {{ag_s[1:0], 1'b1}};")
    a(f"always @(posedge rclk or negedge {RG}) if (!{RG}) ar_s <= 3'd0; else ar_s <= {{ar_s[1:0], 1'b1}};")
    a("wire aresetn_g = ag_s[2], aresetn_r = ar_s[2];")
    a("")
    if rfb:
        a("// ---------------------------------------------------------------- RF-board output gate (hdl/rfb_gate.v)")
        a("// Outputs high-impedance until software sets rfb_gate_gpio bit 0 and the box is detected")
        a("// (or bit 1, bypass). SPARE0-4 are not used by this design: driven low when enabled.")
        g = ["   .clk(pl_clk0)", "   .ctrl(gate_ctrl)", "   .status(gate_status)",
             "   .FANFAILn_1V8(FANFAILn_1V8)", "   .OVERTEMPn_1V8(OVERTEMPn_1V8)"]
        for p in RFB_OUT:
            if p == "TWOMHZ_1V8_PWR_SYNC":
                src = "pl_clk1"
            elif p.startswith("SPARE"):
                src = "1'b0"
            else:
                src = f"bd_{p}"
            g.append(f"   .{p}_i({src})")
            g.append(f"   .{p}({p})")
        a("rfb_gate u_gate (\n" + ",\n".join(g) + ");")
    else:
        a("assign gate_status = 4'd0;")
    a("")
    a("// ---------------------------------------------------------------- QICK II fabric")
    core = [f"q2_core_{n} u_core (", "   .aclk(pl_clk0), .aresetn(aresetn),"]
    for sig in ("awaddr", "araddr"):
        core.append(f"   .s_axi_{sig}(q2_{sig}[31:0]),")
    for sig in ("awvalid", "awready", "wdata", "wstrb", "wvalid", "wready", "bresp", "bvalid", "bready",
                "arvalid", "arready", "rdata", "rresp", "rvalid", "rready"):
        core.append(f"   .s_axi_{sig}(q2_{sig}),")
    core.append("   .uid(uid), .uid_valid(uid_valid), .gclk(gclk), .rclk(rclk)" +
                (",\n   .clk_ok(clk_ok), .blk_rstn(blk_rstn), .clk_status(clk_status), .clk_rst_req(clk_rst_req)" if TS else "") +
                "".join(f",\n   .dac{d}_tdata(dac{d}_tdata)" for d in P["dac_blocks"]) +
                "".join(f",\n   .adc{ad}_tdata(adc{ad}_tdata)" for ad in P["adc_blocks"]) +
                "".join(f",\n   .trig{t['index']}_pin({{{', '.join(reversed(t['pins']))}}})" for t in P["triggers"]) +
                (f",\n   .mclk(mclk), .mresetn({'mresetn_b' if TS else 'mresetn'}), .mcalib(mcalib), .str_araddr(str_araddr), .str_arvalid(str_arvalid), "
                 ".str_arready(str_arready),\n   .str_rdata(str_rdata), .str_rresp(str_rresp), .str_rlast(str_rlast), "
                 ".str_rvalid(str_rvalid)" if STR else "") + ");")
    a("\n".join(core))
    a("endmodule")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------
# block-design shell
# ------------------------------------------------------------------------------------------------
def _stock_blocks():
    s = open(STOCK_BD).read()
    ps = re.search(r"(  set zynq_ultra_ps_e_0 \[ create_bd_cell .*?\] \$zynq_ultra_ps_e_0\n)", s, re.S).group(1)
    hier = re.search(r"(# Hierarchical cell: rfb_control\nproc create_hier_cell_rfb_control .*?\n\}\n)", s, re.S).group(1)
    return ps, hier


def rfdc_props(c, P):
    ck = P["clocks"]
    fs_dac = ck["dac_fs_MSps"] / 1000
    fs_adc = ck["adc_fs_MSps"] / 1000
    f = lambda x: ("%.6f" % x).rstrip("0").rstrip(".")
    pr = {}
    for t in P["dac_tiles"]:
        pr[f"DAC{t}_PLL_Enable"] = "true"
        pr[f"DAC{t}_Refclk_Freq"] = "%.3f" % board.REFCLK_MHZ
        pr[f"DAC{t}_Sampling_Rate"] = f(fs_dac)
        pr[f"DAC{t}_Outclk_Freq"] = "%.3f" % ck["G_MHz"]
        if schema.tile_sync(c):
            pr[f"DAC{t}_Multi_Tile_Sync"] = "true"
        if t == board.DAC_CLOCK_TILE:
            pr[f"DAC{t}_Clock_Dist"] = "1"
        else:
            pr[f"DAC{t}_Clock_Source"] = "6"
    if c.get("dac_power", "VOP") == "20mA":
        pr["DAC_VOP_Mode"] = "0"      # as the stock design (20 mA, the IP's default current)
    for d in P["dac_blocks"] + P["filler_dac"]:
        # as the stock design's full-speed DACs (00-03): real data, 16 samples per clock,
        # no interpolation, coarse mixer bypassed (datapath mode 4 at this rate)
        pr.update({f"DAC_Slice{d}_Enable": "true", f"DAC_Data_Type{d}": "0", f"DAC_Data_Width{d}": "16",
                   f"DAC_Interpolation_Mode{d}": "1", f"DAC_Mixer_Mode{d}": "2", f"DAC_Mixer_Type{d}": "1",
                   f"DAC_Coarse_Mixer_Freq{d}": "3", f"DAC_Mode{d}": "3"})
    for t in P["adc_tiles"]:
        pr[f"ADC{t}_PLL_Enable"] = "true"
        pr[f"ADC{t}_Refclk_Freq"] = "%.3f" % board.REFCLK_MHZ
        pr[f"ADC{t}_Sampling_Rate"] = f(fs_adc)
        pr[f"ADC{t}_Outclk_Freq"] = "%.3f" % ck["R_MHz"]
        if schema.tile_sync(c):
            pr[f"ADC{t}_Multi_Tile_Sync"] = "true"
        if t == board.ADC_CLOCK_TILE:
            pr[f"ADC{t}_Clock_Dist"] = "1"
        else:
            pr[f"ADC{t}_Clock_Source"] = "2"
        if t == 1:
            pr["ADC1_Link_Coupling"] = "1"      # as the stock design
    for ad in P["adc_blocks"] + P["filler_adc"]:
        # as the stock design's ADC 20 (dynamic readout): real, 8 samples per clock, no decimation
        pr.update({f"ADC_Slice{ad}_Enable": "true", f"ADC_Data_Width{ad}": "8", f"ADC_Decimation_Mode{ad}": "1",
                   f"ADC_Mixer_Type{ad}": "1", f"ADC_Coarse_Mixer_Freq{ad}": "3"})
    # the stock IP default enables ADC 00 and DACs on every tile: switch off what this build does not use
    for t in board.DAC_TILES:
        for b in board.BLOCKS:
            d = f"{t}{b}"
            pr.setdefault(f"DAC_Slice{d}_Enable", "false")
    for t in board.ADC_TILES:
        for b in board.BLOCKS:
            pr.setdefault(f"ADC_Slice{t}{b}_Enable", "false")
    return pr


def gen_shell(c, P):
    ps, hier = _stock_blocks()
    rfb = c["rf_board"]["present"]
    G = P["clocks"]["G_MHz"]
    R = P["clocks"]["R_MHz"]
    o = []
    a = o.append
    a(f"# q2_shell for build '{c['name']}': generated by firmware/qick2/q2cfg from the stock design")
    a("# qick_tprocv2_216_rfbv2_standard (PS configuration and the rfb_control hierarchy copied verbatim).")
    a("set design_name q2_shell")
    a("create_bd_design $design_name")
    a("current_bd_design $design_name")
    a("set script_folder [file dirname [info script]]")
    a("")
    if rfb:
        a(hier)
    a("proc create_q2_shell {} {")
    a("  set parentObj [get_bd_cells /]")
    a("  current_bd_instance $parentObj")
    a(ps)
    STR = schema.player_stream(c)
    a("  # QICK II: one master port (HPM0 FPD, 32 bits), no PS slave ports, no interrupts")
    if STR:
        a("  # ([player] stream: and HPM1 FPD, 128 bits, to the PL DDR4)")
        a("  set_property -dict [list CONFIG.PSU__USE__M_AXI_GP1 {1} CONFIG.PSU__MAXIGP1__DATA_WIDTH {128} CONFIG.PSU__USE__S_AXI_GP0 {0} \\")
    else:
        a("  set_property -dict [list CONFIG.PSU__USE__M_AXI_GP1 {0} CONFIG.PSU__USE__S_AXI_GP0 {0} \\")
    a("    CONFIG.PSU__USE__IRQ0 {0} CONFIG.PSU__MAXIGP0__DATA_WIDTH {32}] $zynq_ultra_ps_e_0")
    a("")
    nmi = 1 + (5 if rfb else 0) + 3 + 1
    a("  set ps8_0_axi_periph [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 ps8_0_axi_periph ]")
    a(f"  set_property CONFIG.NUM_MI {{{nmi}}} $ps8_0_axi_periph")
    a("  set rst_ps8_0_99M [ create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_ps8_0_99M ]")
    a("  set usp_rf_data_converter_0 [ create_bd_cell -type ip -vlnv xilinx.com:ip:usp_rf_data_converter:2.6 usp_rf_data_converter_0 ]")
    pr = rfdc_props(c, P)
    a("  set_property -dict [list \\")
    for k in sorted(pr):
        a(f"    CONFIG.{k} {{{pr[k]}}} \\")
    a("  ] $usp_rf_data_converter_0")
    for k in sorted(k for k in pr if k.endswith("_Multi_Tile_Sync")):       # the IP ignores a setting it does not allow
        a(f"  if {{[get_property CONFIG.{k} $usp_rf_data_converter_0] ne {{true}}}} {{ error \"SHELL the converter IP did not take {k}\" }}")
    a("  set clk104_gpio [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 clk104_gpio ]")
    a("  set_property -dict [list CONFIG.C_ALL_OUTPUTS {1} CONFIG.C_GPIO_WIDTH {2}] $clk104_gpio")
    a("  # lab: the bitstream UID (USR_ACCESS) and DATAVALID, inputs (as the lab tProc v2 image)")
    a("  set fw_uid_gpio [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 fw_uid_gpio ]")
    a("  set_property -dict [list CONFIG.C_ALL_INPUTS {1} CONFIG.C_GPIO_WIDTH {32} CONFIG.C_IS_DUAL {1} \\")
    a("    CONFIG.C_ALL_INPUTS_2 {1} CONFIG.C_GPIO2_WIDTH {1}] $fw_uid_gpio")
    a("  # lab: RF-board output gate (ch 1 out: bit 0 enable, bit 1 bypass presence; ch 2 in: status)")
    a("  set rfb_gate_gpio [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 rfb_gate_gpio ]")
    a("  set_property -dict [list CONFIG.C_ALL_OUTPUTS {1} CONFIG.C_GPIO_WIDTH {2} CONFIG.C_DOUT_DEFAULT {0x00000000} \\")
    a("    CONFIG.C_IS_DUAL {1} CONFIG.C_ALL_INPUTS_2 {1} CONFIG.C_GPIO2_WIDTH {4}] $rfb_gate_gpio")
    if rfb:
        a("  create_hier_cell_rfb_control [current_bd_instance .] rfb_control")
    a("")
    a("  # ports")
    a("  set M_AXI_Q2 [ create_bd_intf_port -mode Master -vlnv xilinx.com:interface:aximm_rtl:1.0 M_AXI_Q2 ]")
    a("  set_property -dict [list CONFIG.ADDR_WIDTH {40} CONFIG.DATA_WIDTH {32} CONFIG.PROTOCOL {AXI4LITE} \\")
    a("    CONFIG.FREQ_HZ {99999985} CONFIG.HAS_BURST {0} CONFIG.HAS_CACHE {0} CONFIG.HAS_LOCK {0} CONFIG.HAS_QOS {0} CONFIG.HAS_REGION {0}] $M_AXI_Q2")
    a("  set pl_clk0 [ create_bd_port -dir O -type clk pl_clk0 ]")
    a("  set_property -dict [list CONFIG.ASSOCIATED_BUSIF {M_AXI_Q2} CONFIG.FREQ_HZ {99999985}] $pl_clk0")
    a("  create_bd_port -dir O pl_clk1")
    a("  create_bd_port -dir O -type rst aresetn_100")
    # tile_sync: the converters' SYSREF from the fabric, in G and in R; G itself does not come from a tile
    USR = (["user_sysref_dac"] + (["user_sysref_adc"] if P["adc_tiles"] else [])) if schema.tile_sync(c) else []
    for u in USR:
        a(f"  create_bd_port -dir I {u}")
    if not USR:
        a(f"  create_bd_port -dir O -type clk clk_dac{P['g_tile']}")
    for t in P["dac_tiles"]:
        busif = ":".join(f"s{d}_axis" for d in P["dac_blocks"] + P["filler_dac"] if int(d[0]) == t)
        a(f"  set dac{t}_aclk [ create_bd_port -dir I -type clk -freq_hz {int(round(G * 1e6))} dac{t}_aclk ]")
        if busif:
            a(f"  set_property CONFIG.ASSOCIATED_BUSIF {{{busif}}} $dac{t}_aclk")
        a(f"  create_bd_port -dir I -type rst dac{t}_aresetn")
    for d in P["dac_blocks"] + P["filler_dac"]:
        a(f"  set s{d}_axis [ create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:axis_rtl:1.0 s{d}_axis ]")
        a(f"  set_property -dict [list CONFIG.FREQ_HZ {{{int(round(G * 1e6))}}} CONFIG.TDATA_NUM_BYTES {{32}} CONFIG.HAS_TREADY {{1}}] $s{d}_axis")
        a(f"  create_bd_intf_port -mode Master -vlnv xilinx.com:interface:diff_analog_io_rtl:1.0 vout{d}")
    for t in P["adc_tiles"]:
        busif = ":".join(f"m{ad}_axis" for ad in P["adc_blocks"] + P["filler_adc"] if int(ad[0]) == t)
        a(f"  set adc{t}_aclk [ create_bd_port -dir I -type clk -freq_hz {int(round(R * 1e6))} adc{t}_aclk ]")
        if busif:
            a(f"  set_property CONFIG.ASSOCIATED_BUSIF {{{busif}}} $adc{t}_aclk")
        a(f"  create_bd_port -dir I -type rst adc{t}_aresetn")
    for ad in P["adc_blocks"] + P["filler_adc"]:
        a(f"  set m{ad}_axis [ create_bd_intf_port -mode Master -vlnv xilinx.com:interface:axis_rtl:1.0 m{ad}_axis ]")
        a(f"  set_property CONFIG.FREQ_HZ {{{int(round(R * 1e6))}}} $m{ad}_axis")
        a(f"  create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_analog_io_rtl:1.0 vin{ad}")
    a("  set dac2_clk [ create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_clock_rtl:1.0 dac2_clk ]")
    a(f"  set_property CONFIG.FREQ_HZ {{{int(round(board.REFCLK_MHZ * 1e6))}}} $dac2_clk")
    if P["adc_tiles"]:
        a("  set adc2_clk [ create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_clock_rtl:1.0 adc2_clk ]")
        a(f"  set_property CONFIG.FREQ_HZ {{{int(round(board.REFCLK_MHZ * 1e6))}}} $adc2_clk")
    a("  create_bd_intf_port -mode Slave -vlnv xilinx.com:display_usp_rf_data_converter:diff_pins_rtl:1.0 sysref_in")
    a("  create_bd_port -dir O -from 1 -to 0 CLK104_CLK_SPI_MUX_SEL_LS")
    a("  create_bd_port -dir I -from 31 -to 0 fw_uid_in")
    a("  create_bd_port -dir I -from 0 -to 0 fw_uid_valid_in")
    a("  create_bd_port -dir O -from 1 -to 0 gate_ctrl")
    a("  create_bd_port -dir I -from 3 -to 0 gate_status")
    if rfb:
        for p in RFB_OUT:
            if p == "TWOMHZ_1V8_PWR_SYNC" or p.startswith("SPARE"):
                continue
            if p in RFB_VEC:
                a(f"  create_bd_port -dir O -from 0 -to 0 rfb_{p}")
            else:
                a(f"  create_bd_port -dir O rfb_{p}")
        a("  create_bd_port -dir I rfb_DB_1V8_SDO")
        a("  create_bd_port -dir I rfb_DAC_1V8_BIAS_SDO")
    a("")
    if STR:
        m = re.search(r"(  set ddr4_0 \[ create_bd_cell .*?\] \$ddr4_0\n)", open(STOCK_DDR4).read(), re.S)
        a("  # PL DDR4: the stock design's controller; the PS (HPM1) and the fabric's stream reader share its port")
        a(m.group(1))
        a("""  set_property CONFIG.C0.DDR4_AxiNarrowBurst {false} [get_bd_cells ddr4_0]
  create_bd_intf_port -mode Master -vlnv xilinx.com:interface:ddr4_rtl:1.0 ddr4_sdram_c0
  set ck300 [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_clock_rtl:1.0 default_sysclk_c0_300mhz]
  set_property CONFIG.FREQ_HZ {300000000} $ck300
  create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_ddr4
  # the interconnect's switch runs on aclk, at 32 bytes per cycle: it has to be the memory's clock
  # (on the PS clock, 100 MHz, all streams together get 3.2 GB/s)
  create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect:1.0 ddr_sc
  set_property -dict [list CONFIG.NUM_SI {2} CONFIG.NUM_MI {1} CONFIG.NUM_CLKS {2}] [get_bd_cells ddr_sc]
  create_bd_port -dir O -type clk ddr_ui_clk
  create_bd_port -dir O -type rst ddr_aresetn
  create_bd_port -dir O ddr_calib
  set S_AXI_STR [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI_STR]
  connect_bd_net [get_bd_pins ddr4_0/c0_ddr4_ui_clk] [get_bd_ports ddr_ui_clk] [get_bd_pins rst_ddr4/slowest_sync_clk] [get_bd_pins ddr_sc/aclk]
  set uif [get_property CONFIG.FREQ_HZ [get_bd_pins ddr4_0/c0_ddr4_ui_clk]]
  puts "SHELL ddr4 user clock $uif Hz"
  set_property -dict [list CONFIG.ADDR_WIDTH {32} CONFIG.DATA_WIDTH {256} CONFIG.PROTOCOL {AXI4} CONFIG.READ_WRITE_MODE {READ_ONLY} \\
    CONFIG.ID_WIDTH {0} CONFIG.HAS_BURST {1} CONFIG.HAS_CACHE {1} CONFIG.HAS_LOCK {0} CONFIG.HAS_QOS {0} CONFIG.HAS_REGION {0} CONFIG.HAS_PROT {1} \\
    CONFIG.MAX_BURST_LENGTH {32} CONFIG.NUM_READ_OUTSTANDING {32} CONFIG.SUPPORTS_NARROW_BURST {0} CONFIG.FREQ_HZ $uif] $S_AXI_STR
  set_property CONFIG.ASSOCIATED_BUSIF {S_AXI_STR} [get_bd_ports ddr_ui_clk]
  connect_bd_intf_net [get_bd_intf_ports ddr4_sdram_c0] [get_bd_intf_pins ddr4_0/C0_DDR4]
  connect_bd_intf_net [get_bd_intf_ports default_sysclk_c0_300mhz] [get_bd_intf_pins ddr4_0/C0_SYS_CLK]
  connect_bd_intf_net [get_bd_intf_pins zynq_ultra_ps_e_0/M_AXI_HPM1_FPD] [get_bd_intf_pins ddr_sc/S00_AXI]
  connect_bd_intf_net [get_bd_intf_ports S_AXI_STR] [get_bd_intf_pins ddr_sc/S01_AXI]
  connect_bd_intf_net [get_bd_intf_pins ddr_sc/M00_AXI] [get_bd_intf_pins ddr4_0/C0_DDR4_S_AXI]
  connect_bd_net [get_bd_pins zynq_ultra_ps_e_0/pl_clk0] [get_bd_pins ddr_sc/aclk1] [get_bd_pins zynq_ultra_ps_e_0/maxihpm1_fpd_aclk]
  connect_bd_net [get_bd_pins rst_ps8_0_99M/interconnect_aresetn] [get_bd_pins ddr_sc/aresetn]
  connect_bd_net [get_bd_pins rst_ps8_0_99M/bus_struct_reset] [get_bd_pins ddr4_0/sys_rst]
  connect_bd_net [get_bd_pins ddr4_0/c0_ddr4_ui_clk_sync_rst] [get_bd_pins rst_ddr4/ext_reset_in]
  connect_bd_net [get_bd_pins rst_ddr4/peripheral_aresetn] [get_bd_pins ddr4_0/c0_ddr4_aresetn] [get_bd_ports ddr_aresetn]
  connect_bd_net [get_bd_pins ddr4_0/c0_init_calib_complete] [get_bd_ports ddr_calib]""")
        a("")
    a("  # connections")
    ps_ = "zynq_ultra_ps_e_0"
    ic = "ps8_0_axi_periph"
    a(f"  connect_bd_intf_net [get_bd_intf_pins {ps_}/M_AXI_HPM0_FPD] [get_bd_intf_pins {ic}/S00_AXI]")
    slaves = ["usp_rf_data_converter_0/s_axi"]
    if rfb:
        slaves += ["rfb_control/AXI_SPI_ATTN", "rfb_control/AXI_GPIO_BIAS", "rfb_control/AXI_SPI_BIAS",
                   "rfb_control/AXI_GPIO_BRDSEL", "rfb_control/AXI_SPI_FILTER"]
    slaves += ["clk104_gpio/S_AXI", "fw_uid_gpio/S_AXI", "rfb_gate_gpio/S_AXI"]
    for j, sl in enumerate(slaves):
        a(f"  connect_bd_intf_net [get_bd_intf_pins {ic}/M{j:02d}_AXI] [get_bd_intf_pins {sl}]")
    a(f"  connect_bd_intf_net [get_bd_intf_pins {ic}/M{len(slaves):02d}_AXI] [get_bd_intf_ports M_AXI_Q2]")
    clk_pins = [f"{ps_}/pl_clk0", f"{ps_}/maxihpm0_fpd_aclk", f"{ic}/ACLK", f"{ic}/S00_ACLK",
                "rst_ps8_0_99M/slowest_sync_clk", "usp_rf_data_converter_0/s_axi_aclk",
                "clk104_gpio/s_axi_aclk", "fw_uid_gpio/s_axi_aclk", "rfb_gate_gpio/s_axi_aclk"]
    clk_pins += [f"{ic}/M{j:02d}_ACLK" for j in range(nmi)]
    rst_pins = [f"{ic}/S00_ARESETN", "usp_rf_data_converter_0/s_axi_aresetn", "clk104_gpio/s_axi_aresetn",
                "fw_uid_gpio/s_axi_aresetn", "rfb_gate_gpio/s_axi_aresetn"] + [f"{ic}/M{j:02d}_ARESETN" for j in range(nmi)]
    if rfb:
        clk_pins.append("rfb_control/s_axi_aclk")
        rst_pins.append("rfb_control/s_axi_aresetn")
    a("  connect_bd_net [get_bd_ports pl_clk0] " + " ".join(f"[get_bd_pins {p}]" for p in clk_pins))
    a(f"  connect_bd_net [get_bd_pins {ps_}/pl_resetn0] [get_bd_pins rst_ps8_0_99M/ext_reset_in]")
    a(f"  connect_bd_net [get_bd_pins rst_ps8_0_99M/interconnect_aresetn] [get_bd_pins {ic}/ARESETN]")
    a("  connect_bd_net [get_bd_pins rst_ps8_0_99M/peripheral_aresetn] [get_bd_ports aresetn_100] " +
      " ".join(f"[get_bd_pins {p}]" for p in rst_pins))
    a(f"  connect_bd_net [get_bd_pins {ps_}/pl_clk1] [get_bd_ports pl_clk1]")
    for u in USR:
        a(f"  connect_bd_net [get_bd_ports {u}] [get_bd_pins usp_rf_data_converter_0/{u}]")
    if not USR:
        a(f"  connect_bd_net [get_bd_pins usp_rf_data_converter_0/clk_dac{P['g_tile']}] [get_bd_ports clk_dac{P['g_tile']}]")
    for t in P["dac_tiles"]:
        a(f"  connect_bd_net [get_bd_ports dac{t}_aclk] [get_bd_pins usp_rf_data_converter_0/s{t}_axis_aclk]")
        a(f"  connect_bd_net [get_bd_ports dac{t}_aresetn] [get_bd_pins usp_rf_data_converter_0/s{t}_axis_aresetn]")
    for d in P["dac_blocks"] + P["filler_dac"]:
        a(f"  connect_bd_intf_net [get_bd_intf_ports s{d}_axis] [get_bd_intf_pins usp_rf_data_converter_0/s{d}_axis]")
        a(f"  connect_bd_intf_net [get_bd_intf_ports vout{d}] [get_bd_intf_pins usp_rf_data_converter_0/vout{d}]")
    for t in P["adc_tiles"]:
        a(f"  connect_bd_net [get_bd_ports adc{t}_aclk] [get_bd_pins usp_rf_data_converter_0/m{t}_axis_aclk]")
        a(f"  connect_bd_net [get_bd_ports adc{t}_aresetn] [get_bd_pins usp_rf_data_converter_0/m{t}_axis_aresetn]")
    for ad in P["adc_blocks"] + P["filler_adc"]:
        a(f"  connect_bd_intf_net [get_bd_intf_ports m{ad}_axis] [get_bd_intf_pins usp_rf_data_converter_0/m{ad}_axis]")
        a(f"  connect_bd_intf_net [get_bd_intf_ports vin{ad}] [get_bd_intf_pins usp_rf_data_converter_0/vin{ad}]")
    a("  connect_bd_intf_net [get_bd_intf_ports dac2_clk] [get_bd_intf_pins usp_rf_data_converter_0/dac2_clk]")
    if P["adc_tiles"]:
        a("  connect_bd_intf_net [get_bd_intf_ports adc2_clk] [get_bd_intf_pins usp_rf_data_converter_0/adc2_clk]")
    a("  connect_bd_intf_net [get_bd_intf_ports sysref_in] [get_bd_intf_pins usp_rf_data_converter_0/sysref_in]")
    a("  connect_bd_net [get_bd_pins clk104_gpio/gpio_io_o] [get_bd_ports CLK104_CLK_SPI_MUX_SEL_LS]")
    a("  connect_bd_net [get_bd_ports fw_uid_in] [get_bd_pins fw_uid_gpio/gpio_io_i]")
    a("  connect_bd_net [get_bd_ports fw_uid_valid_in] [get_bd_pins fw_uid_gpio/gpio2_io_i]")
    a("  connect_bd_net [get_bd_pins rfb_gate_gpio/gpio_io_o] [get_bd_ports gate_ctrl]")
    a("  connect_bd_net [get_bd_ports gate_status] [get_bd_pins rfb_gate_gpio/gpio2_io_i]")
    if rfb:
        for p in RFB_OUT:
            if p == "TWOMHZ_1V8_PWR_SYNC" or p.startswith("SPARE"):
                continue
            a(f"  connect_bd_net [get_bd_pins rfb_control/{p}] [get_bd_ports rfb_{p}]")
        a("  connect_bd_net [get_bd_ports rfb_DB_1V8_SDO] [get_bd_pins rfb_control/DB_1V8_SDO]")
        a("  connect_bd_net [get_bd_ports rfb_DAC_1V8_BIAS_SDO] [get_bd_pins rfb_control/DAC_1V8_BIAS_SDO]")
    a("")
    a("  # addresses (the shell IPs at the stock design's addresses; QICK II window above them)")
    seg = [("usp_rf_data_converter_0/s_axi/Reg", 0x4_0028_0000, 0x40000), ("clk104_gpio/S_AXI/Reg", 0x4_0027_0000, 0x10000)]
    if rfb:
        seg += [("rfb_control/attn_spi/AXI_LITE/Reg", 0x4_0032_0000, 0x10000),
                ("rfb_control/bias_gpio/S_AXI/Reg", 0x4_0033_0000, 0x10000),
                ("rfb_control/bias_spi/AXI_LITE/Reg", 0x4_0034_0000, 0x10000),
                ("rfb_control/brd_sel_gpio/S_AXI/Reg", 0x4_0035_0000, 0x10000),
                ("rfb_control/filter_spi/AXI_LITE/Reg", 0x4_0036_0000, 0x10000)]
    seg += [("fw_uid_gpio/S_AXI/Reg", 0x4_0037_0000, 0x10000), ("rfb_gate_gpio/S_AXI/Reg", 0x4_0038_0000, 0x10000),
            ("M_AXI_Q2/Reg", Q2_BASE, Q2_RANGE)]
    for sname, off, rng in seg:
        a(f"  assign_bd_address -offset 0x{off:012X} -range 0x{rng:08X} -target_address_space "
          f"[get_bd_addr_spaces {ps_}/Data] [get_bd_addr_segs {sname}] -force")
    if STR:
        ms = "ddr4_0/C0_DDR4_MEMORY_MAP/C0_DDR4_ADDRESS_BLOCK"
        a(f"  assign_bd_address -offset 0x{STREAM_MEM:012X} -range 0x000100000000 -target_address_space "
          f"[get_bd_addr_spaces {ps_}/Data] [get_bd_addr_segs {ms}] -force")
        a(f"  assign_bd_address -offset 0x00000000 -range 0x000100000000 -target_address_space [get_bd_addr_spaces S_AXI_STR] "
          f"[get_bd_addr_segs {ms}] -force")
    a("  validate_bd_design")
    a("  save_bd_design")
    a("}")
    a("create_q2_shell")
    return "\n".join(o) + "\n", seg


# ------------------------------------------------------------------------------------------------
# constraints
# ------------------------------------------------------------------------------------------------
def gen_xdc(c, P):
    rfb = c["rf_board"]["present"]
    keep = {"CLK104_CLK_SPI_MUX_SEL_LS"}
    if rfb:
        keep |= set(RFB_OUT) | set(RFB_IN)
    out = [f"# {c['name']}: generated by firmware/qick2/q2cfg. Pins: the lab image's ios.xdc (RF board v2,",
           "# stock pins plus the presence inputs), lines for ports this design has.", ""]
    for line in open(IOS_XDC):
        m = re.search(r"get_ports\s+\"?([A-Za-z0-9_]+)", line)
        if m and m.group(1) in keep:
            out.append(line.rstrip())
        elif line.startswith("#") or not line.strip():
            continue
    TS = schema.tile_sync(c)
    BUFS = "u_bufg_g/O u_bufg_r/O" + (" u_clktree/u_bufg_c/O" if TS else "")
    if TS:
        out += ["# [clocks] tile_sync: PL_CLK and SYSREF from the LMK04828 (the n pins follow)"]
        for port, pin in board.SYNC_PINS.items():
            out += [f"set_property PACKAGE_PIN {pin} [get_ports {port}]",
                    f"set_property IOSTANDARD LVDS_25 [get_ports {{{port} {port[:-1]}n}}]"]
    out += ["", "# ---------------------------------------------------------------- timing"] + (sync_clocks() if TS else [
            "# G and R: BUFGCE_DIV /1 and /2 of the RF-DAC tile clock (clocks derived by Vivado), synchronous."]) + [
            "# The AXI clock (PS pl_clk0) is unrelated to them: every crossing is bounded by a datapath-only",
            "# maximum delay (synchronisers, Gray codes, and the quasi-static registers that are held while",
            "# a toggle crosses: their data must arrive well within the toggle's two-flop delay).",
            "set clk_axi [get_clocks -of_objects [get_pins -hier -filter {NAME =~ *zynq_ultra_ps_e_0/pl_clk0}]]",
            "set clk_g [get_clocks -of_objects [get_pins u_bufg_g/O]]",
            "set clk_r [get_clocks -of_objects [get_pins u_bufg_r/O]]",
            "# One clock root for G and R. The CLOCK_DELAY_GROUP attribute on the HDL nets did not survive",
            "# synthesis (step-3 build: no delay group, G rooted at X2Y4 and R at X4Y2, 1.25 ns of skew on",
            "# every G-R path, which made G->R fail at -0.776 ns): set both here, on the buffer outputs.",
            "set_property CLOCK_DELAY_GROUP q2_gr [get_nets -of_objects [get_pins {" + BUFS + "}]]",
            f"set_property USER_CLOCK_ROOT {CLOCK_ROOT} [get_nets -of_objects [get_pins {{{BUFS}}}]]",
            "# (clock to clock: this covers every block's AXI crossing, q2_avg and q2_rawcap included: toggles",
            "# through two-flop synchronisers, configuration and read data held quasi-static)",
            "set_max_delay -datapath_only -from $clk_axi -to $clk_g 5.0",
            "set_max_delay -datapath_only -from $clk_axi -to $clk_r 5.0",
            "set_max_delay -datapath_only -from $clk_g -to $clk_axi 10.0",
            "set_max_delay -datapath_only -from $clk_r -to $clk_axi 10.0",
            ] + (sync_paths(schema.player_stream(c)) if TS else []) + [
            "# the player wrapper's own bus-skew bounds (lab/qick2-player-build), one pair per player: the",
            "# bound is within one wrapper's crossing. A single pattern over every u_playerN made Vivado",
            "# compare player 2's crossing with player 0's (build s4ap: -0.930 ns, a false violation).",
            "# The staged word, SEL and ADDR are written (AXI) before the COMMIT toggle and held until",
            "# the acknowledge; the commit is taken CDLY = 4 G cycles after the toggle's two-flop",
            "# synchroniser (qick2_player_axi.sv). So the bits need only settle within 4 G cycles of one",
            "# another: >= 6.68 ns at the fastest plan (N = 39, 599.04 MHz). 4.0 ns keeps 2.7 ns of that;",
            "# every bit is also bounded absolutely by the 5.0 ns datapath max delay above. (It was 1.6 ns,",
            "# one G period, carried over from the tProc v2 graft without this derivation; s4ap's routed",
            "# design had real within-player skews up to 2.22 ns.)",
            ] + [x for t in P["tones"] for x in (
            f"set_bus_skew -from [get_cells -hier -regexp -filter {{NAME =~ \".*/u_player{t['index']}/(data_r|sel_r|addr_r)_reg.*\" && IS_SEQUENTIAL}}] "
            f"-to [get_cells -hier -regexp -filter {{NAME =~ \".*/u_player{t['index']}/(wd|wa|pt_we|st_we|bt_we|tt_we|sp_we|dp_we)_reg.*\" && IS_SEQUENTIAL}}] 4.0",
            f"set_bus_skew -from [get_cells -hier -regexp -filter {{NAME =~ \".*/u_player{t['index']}/snap_r_reg.*\" && IS_SEQUENTIAL}}] "
            f"-to [get_cells -hier -regexp -filter {{NAME =~ \".*/u_player{t['index']}/s_axi_rdata_reg.*\" && IS_SEQUENTIAL}}] 5.0",
            )] + trigger_xdc(P) + [
            "# PS pl_clk1 (2 MHz) drives only the gated TWOMHZ output: no timed path",
            "set_false_path -to [get_ports TWOMHZ_1V8_PWR_SYNC]" if rfb else "",
            ] + ([
            "# R to G: registers named *_r2g load only at G edges that are R edges (g_redge), so a path into",
            "# them from R has two G periods; nothing else crosses from R to G except the static R phase.",
            "set_multicycle_path 2 -setup -end -from $clk_r -to [get_cells -hier -filter {NAME =~ *_r2g_reg* && IS_SEQUENTIAL}]",
            "set_multicycle_path 1 -hold -end -from $clk_r -to [get_cells -hier -filter {NAME =~ *_r2g_reg* && IS_SEQUENTIAL}]",
            ] if (P["readouts"] or (c.get("conductor") or {}).get("clock") == "G/2") else []) + ([
            "# G to R time copies: tg2 (q2_ro, q2_capture, q2_cond_cdc) loads only at G edges that are R edges",
            "# and holds two G periods, so the step into R has two G periods of setup",
            "set_multicycle_path 2 -setup -start -from [get_cells -hier -filter {NAME =~ *tg2_reg* && IS_SEQUENTIAL}] -to $clk_r",
            "set_multicycle_path 1 -hold -start -from [get_cells -hier -filter {NAME =~ *tg2_reg* && IS_SEQUENTIAL}] -to $clk_r",
            ] if (P["readouts"] or c["captures"] or (c.get("conductor") or {}).get("clock") == "G/2") else []) + [
            "# the R phase seen in R is the same at every R edge (static after start-up): synchronised, untimed",
            "set_false_path -from [get_cells -hier -filter {NAME =~ *r_gph_reg}] -to [get_cells -hier -filter {NAME =~ *gph_s_reg*}]",
            ] + ([
            "# q2_ro: the command word g_w (G) is taken in R one R clock after its toggle was registered there",
            "# (tog_r), and changes only after the take was acknowledged: 2 G cycles of setup are honoured",
            "# (the bench asserts it: q2_ro.sv). The template table is written and read in R: no exception.",
            "set_multicycle_path 2 -setup -start -from [get_cells -hier -filter {NAME =~ *u_ro*/g_w_reg* && IS_SEQUENTIAL}] -to $clk_r",
            "set_multicycle_path 1 -hold -start -from [get_cells -hier -filter {NAME =~ *u_ro*/g_w_reg* && IS_SEQUENTIAL}] -to $clk_r",
            ] if P["readouts"] else []) + ([
            "# streaming: the DDR4 controller's user clock against G and AXI. q2_pp (rings) and q2_stream (table) hold a",
            "# word while its toggle passes two flip-flops: 3.0 ns is under two G periods, the shortest wait. No bus",
            "# skew bound is needed: each bit is bounded absolutely.",
            "set clk_m [get_clocks -of_objects [get_pins -hier -filter {NAME =~ *ddr4_0/c0_ddr4_ui_clk}]]",
            "set_max_delay -datapath_only -from $clk_m -to $clk_g 3.0",
            "set_max_delay -datapath_only -from $clk_g -to $clk_m 3.0",
            "set_max_delay -datapath_only -from $clk_axi -to [get_cells -hier -filter {(NAME =~ u_core/u_stream/mt_s_reg* || NAME =~ u_core/u_stream/mt_base_reg* || NAME =~ u_core/u_stream/mt_len_reg* || NAME =~ u_core/u_stream/mt_addr_reg*) && IS_SEQUENTIAL}] 5.0",
            "set_max_delay -datapath_only -from $clk_m -to [get_cells -hier -filter {(NAME =~ u_core/u_stream/at_s_reg* || NAME =~ u_core/u_stream/nb_a0_reg* || NAME =~ u_core/u_stream/ok_a0_reg* || NAME =~ u_core/u_stream/er_a0_reg*) && IS_SEQUENTIAL}] 3.0",
            ] if schema.player_stream(c) else []) + ([
            "# conductor.stream: the conductor's clock is R; the same rules (its ring and table words are held likewise)",
            "set_max_delay -datapath_only -from $clk_m -to $clk_r 3.0",
            "set_max_delay -datapath_only -from $clk_r -to $clk_m 3.0",
            ] if schema.cond_stream(c) and c["conductor"]["clock"] == "G/2" else []) + floorplan(c, P) + [
            "# asynchronous resets into the clock domains (synchronised in the design)",
            "set_false_path -to [get_pins -hier -filter {NAME =~ */g_rs_reg*/CLR || NAME =~ */r_rs_reg*/CLR || NAME =~ *ag_s_reg*/CLR || NAME =~ *ar_s_reg*/CLR}]",
            ]
    return "\n".join(out) + "\n"


TRIG_PAD_NS = 4.0
TRIG_XDC_NOTE = [
    "# Nothing that shares a clock with this chip reads these pins, so there is no setup or hold time to meet (no output delay).",
    "# What matters is that the time from G to the pin is short and does not change from build to build, and that the pins of an",
    "# output change together: hence a bound on register-to-pad delay instead of a false path, which would let a register sit",
    "# anywhere. The last register drives only its pad, so the placer is free to put it near. It stays in the fabric: the registers",
    "# in the I/O blocks of these banks need a clock period of 8 ns or more. Placed and routed at",
    "# 553 MHz the slowest path was 3.1 ns, 0.2 ns of it between pins (slab/sim/qick2_trig/pads.tcl); 2.0 ns is the pad."]


def trigger_xdc(P):
    """Pins and timing of the trigger outputs ([[triggers]]); nothing without them."""
    if not P["triggers"]:
        return []
    pins = [x for t in P["triggers"] for x in t["pins"]]
    out = ["# trigger outputs ([[triggers]]): PMOD pins, 1.8 V"]
    for x in pins:
        out += [f"set_property PACKAGE_PIN {board.PMOD_PINS[x]} [get_ports {x}]",
                f"set_property -dict {{IOSTANDARD {board.PMOD_IOSTANDARD} SLEW FAST DRIVE 12}} [get_ports {x}]"]
    ports = "[get_ports {" + " ".join(pins) + "}]"
    out += TRIG_XDC_NOTE + [
        f"set_max_delay -datapath_only -from [get_cells -hier -filter {{NAME =~ *u_dig*/pin_q_reg* && IS_SEQUENTIAL}}] -to {ports} {TRIG_PAD_NS}"]
    for t in P["triggers"]:
        i = t["index"]
        out += ["# the bus-skew bounds of its player, as for the tones'",
            f"set_bus_skew -from [get_cells -hier -regexp -filter {{NAME =~ \".*/u_tplayer{i}/(data_r|sel_r|addr_r)_reg.*\" && IS_SEQUENTIAL}}] "
            f"-to [get_cells -hier -regexp -filter {{NAME =~ \".*/u_tplayer{i}/(wd|wa|pt_we|st_we|bt_we|tt_we|sp_we|dp_we)_reg.*\" && IS_SEQUENTIAL}}] 4.0",
            f"set_bus_skew -from [get_cells -hier -regexp -filter {{NAME =~ \".*/u_tplayer{i}/snap_r_reg.*\" && IS_SEQUENTIAL}}] "
            f"-to [get_cells -hier -regexp -filter {{NAME =~ \".*/u_tplayer{i}/s_axi_rdata_reg.*\" && IS_SEQUENTIAL}}] 5.0"]
    return out


def sync_clocks():
    """[clocks] tile_sync: the clocks of q2_clktree, with fixed names (gclk, rclk, sysclk_c), before anything asks for them."""
    m = "u_clktree/u_mmcm/CLKOUT"
    return ["# G and R: /2 and /4 of one MMCM behind PL_CLK / 4 (q2_clktree), synchronous. Vivado derives both; these lines only",
            "# give them their names. Nothing here or in the build scripts may ask for the DAC tile's clock by name: the converter IP",
            "# still defines one, which clocks nothing in this design.",
            f"create_clock -name pl_clk -period {1000 / board.PL_CLK_MHZ:.3f} [get_ports pl_clk_p]",
            f"create_generated_clock -name gclk [get_pins {m}0]",
            f"create_generated_clock -name rclk [get_pins {m}1]",
            f"create_generated_clock -name sysclk_c [get_pins {m}2]",
            "# the pins are far from the clock buffers and the MMCM: no dedicated route",
            "set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -of_objects [get_pins {u_clktree/u_ib_clk/O u_clktree/u_bufg_pl/O}]]"]


def sync_paths(stream):
    out = ["# tile_sync. SYSREF at its pin: the first register is one flip-flop in PL_CLK. Its delay is bounded so that the",
           "# sampling point does not wander from build to build; where the edge lies against PL_CLK is up to the board, and",
           "# STATUS.slip (q2_clkregs) tells when it is sampled at its own edge.",
           "set_max_delay -datapath_only -from [get_ports pl_sysref_p] -to [get_cells {u_clktree/u_div/s_reg[0]}] 4.0",
           "# From there to C (30.72 MHz) it changes 2 PL_CLK cycles before and after C's edge: one cycle of setup is timed,",
           "# hold has two cycles by construction. C to G and to R: ordinary synchronous paths of one MMCM.",
           "set_false_path -hold -from [get_clocks pl_clk] -to [get_clocks sysclk_c]",
           "# status and resets between the AXI clock and PL_CLK: synchronisers",
           "set_max_delay -datapath_only -from [get_clocks pl_clk] -to $clk_axi 8.0",
           "set_max_delay -datapath_only -from $clk_axi -to [get_clocks pl_clk] 8.0",
           "set_false_path -to [get_pins {u_clktree/u_div/rs_reg[*]/PRE}]",
           "set_false_path -to [get_pins {u_clktree/lk_s_reg[0]/D}]"]
    if stream:
        out.append("set_false_path -to [get_pins {am_s_reg[*]/CLR}]")
    return out


# ------------------------------------------------------------------------------------------------
# build script
# ------------------------------------------------------------------------------------------------
CLOCK_ROOT = "X2Y4"   # G and R clock root (ZCU216): where the placer rooted G in the step-1 and step-3 builds


def floorplan(c, P):
    """Placement regions (ZCU216, xczu49dr). UltraRAM is only in the left column (clock
    regions X0Y3..X0Y7, 16 each); the RF-DAC tiles are on the right (X5Y4..X5Y7). The step-1
    build left the players and generators spread across X1..X4 and missed G timing by
    0.111 ns on paths inside them. Each tone's player and generator get one clock-region row
    X0..X3 next to its generator's UltraRAM (row 3 + tone index), so each tone is compact
    and away from the DAC-side logic (sum, readout, capture, shell); the summing stage's
    pipeline registers carry the words across. Only for up to 5 tones (5 rows have
    UltraRAM); larger builds are left to the placer."""
    if c.get("floorplan", "tone-rows") == "pairs":
        return floorplan_pairs(c, P)
    tones = [t for t in P["tones"] if board.tone_env_memory(t, t["env_words"]) == "ultra"]   # only UltraRAM tones
    if not tones or len(tones) > 5 or c.get("floorplan", "tone-rows") == "none":
        return []
    out = ["# placement: one clock-region row per tone, X0 (UltraRAM) to X3 (q2cfg/gen.py floorplan)"]
    for row, t in enumerate(tones):
        i, r = t["index"], 3 + row
        out += [f"create_pblock pb_tone{i}",
                f"resize_pblock pb_tone{i} -add {{CLOCKREGION_X0Y{r}:CLOCKREGION_X3Y{r}}}",
                f"add_cells_to_pblock pb_tone{i} [get_cells [list u_core/u_player{i} u_core/u_gen{i}]]"]
    return out


def pairs_plan(c, P):
    """Regions of the "pairs" floorplan, derived from the device layout (board.CR_ROWS, URAM_ROWS,
    PAIR_COLS, SIDE_COLS), the converter tiles the configuration uses and the clock root.
    Each tone's player and generator share one band of two clock-region rows across the pair
    columns (X0..X3: UltraRAM, DSP and block RAM within reach), the band nearest the tone's DAC
    tile row (ties: nearer the clock-root row); a tone with an UltraRAM envelope only gets a band
    with UltraRAM. Readouts and captures get the side columns (X4..X5) at the ADC tiles' rows, the
    summing stages the side columns at the DAC tiles' rows; each at least two rows, widened toward
    the clock root. Nothing else is constrained; the pblocks are not exclusive.
    Returns (dict(pairs=[(tone index, row0, row1)], adc=(row0, row1) or None, dac=(row0, row1)), problem
    or None)."""
    root = int(CLOCK_ROOT.split("Y")[1])
    bands = [(r, r + 1) for r in range(0, board.CR_ROWS, 2)]
    has_uram = lambda b: any(r in board.URAM_ROWS for r in b)
    free = list(bands)
    pairs = []
    order = sorted(P["tones"], key=lambda t: (int(c["channels"][t["channel"]]["dac"][0]), t["index"]))
    for t in order:
        want = board.dac_row(int(c["channels"][t["channel"]]["dac"][0]))
        ultra = board.tone_env_memory(t, t["env_words"]) == "ultra"
        ok = [b for b in free if has_uram(b) or not ultra]
        if not ok:
            return None, (f"floorplan pairs: no free two-row band{' with UltraRAM' if ultra else ''} for tone "
                          f"{t['name']} ({len(P['tones'])} tones, {len(bands)} bands)")
        b = min(ok, key=lambda b: (abs((b[0] + b[1]) / 2 - want), abs((b[0] + b[1]) / 2 - root)))
        free.remove(b)
        pairs.append((t["index"], b[0], b[1]))

    def side(rows):
        lo, hi = min(rows), max(rows)
        if hi == lo:
            lo, hi = (lo, lo + 1) if lo < root else (lo - 1, lo) if lo > root else (lo, lo + 1)
        return (max(lo, 0), min(hi, board.CR_ROWS - 1))
    adc_tiles = sorted({int(x["adc"][0]) for x in list(c["captures"]) + list(c.get("readouts", []))})
    adc = side([board.adc_row(t) for t in adc_tiles]) if adc_tiles else None
    dac = side([board.dac_row(int(ch["dac"][0])) for ch in c["channels"]])
    if adc and not (adc[1] < dac[0] or dac[1] < adc[0]):
        return None, f"floorplan pairs: the readout rows {adc} and the summing-stage rows {dac} overlap"
    return dict(pairs=sorted(pairs), adc=adc, dac=dac), None


def floorplan_pairs(c, P):
    fp, prob = pairs_plan(c, P)
    if fp is None:
        raise ValueError(prob + ": choose floorplan = \"none\" or \"tone-rows\" for this configuration")
    x0, x1 = board.PAIR_COLS
    s0, s1 = board.SIDE_COLS
    out = ["# placement \"pairs\" (q2cfg/gen.py pairs_plan): each tone's player and generator in two clock-region",
           f"# rows X{x0}..X{x1} near its DAC tile; readouts and captures, and the summing stages, beside the converters"]
    for i, r0, r1 in fp["pairs"]:
        out += [f"create_pblock pb_pair{i}",
                f"resize_pblock pb_pair{i} -add {{CLOCKREGION_X{x0}Y{r0}:CLOCKREGION_X{x1}Y{r1}}}",
                f"add_cells_to_pblock pb_pair{i} [get_cells [list u_core/u_player{i} u_core/u_gen{i}]]"]
    # (a q2_rawcap's UltraRAM is only in column X0: it and the averagers are left to the placer)
    adc_cells = [f"u_core/u_ro{k}" for k in range(len(c.get("readouts", [])))] + \
        [f"u_core/u_cap{k}" for k, cp in enumerate(c["captures"]) if cp.get("type", "q2_capture") == "q2_capture"]
    if fp["adc"] and adc_cells:
        out += ["create_pblock pb_ro",
                f"resize_pblock pb_ro -add {{CLOCKREGION_X{s0}Y{fp['adc'][0]}:CLOCKREGION_X{s1}Y{fp['adc'][1]}}}",
                f"add_cells_to_pblock pb_ro [get_cells [list {' '.join(adc_cells)}]]"]
    out += ["create_pblock pb_sum",
            f"resize_pblock pb_sum -add {{CLOCKREGION_X{s0}Y{fp['dac'][0]}:CLOCKREGION_X{s1}Y{fp['dac'][1]}}}",
            f"add_cells_to_pblock pb_sum [get_cells [list {' '.join(f'u_core/u_sum{ci}' for ci in range(len(c['channels'])))}]]"]
    return out


def gen_build(c, P, outdir):
    n = c["name"].replace("-", "_")
    return f"""# build_{n}.tcl: generated by firmware/qick2/q2cfg.
#   vivado -mode batch -source build_{n}.tcl -tclargs 0x<UID> [jobs] [stop_after] [polish_rounds]
# stop_after: shell (block design and its wrapper only), synth, or all (default).
# Writes q2_{n}.bit / .hwh and reports into the directory of this script.
set here [file normalize [file dirname [info script]]]
set uid [lindex $argv 0]
set jobs 8
if {{ $argc > 1 }} {{ set jobs [lindex $argv 1] }}
set stop all
if {{ $argc > 2 }} {{ set stop [lindex $argv 2] }}
if {{ ![regexp {{^0x[0-9A-Fa-f]{{8}}$}} $uid] }} {{ puts "BUILD usage: -tclargs 0x<8 hex digits> \\[jobs\\] \\[stop\\]"; exit 1 }}
set t0 [clock seconds]
proc stamp {{what}} {{ global t0; puts "STAMP $what [expr {{[clock seconds] - $t0}}] s" }}
set_param general.maxThreads [expr {{min($jobs, 8)}}]

create_project q2 $here/proj -part {board.DEVICE['part']} -force
set_property board_part {board.DEVICE['board_part']} [current_project]
set_property target_language Verilog [current_project]
set_property enable_vhdl_2008 1 [current_project]
# the QICK IP the shell's RF-board control uses (copied into ip/: the directory is self-contained)
set_property ip_repo_paths [list $here/ip] [current_project]
update_ip_catalog
source $here/shell_{n}.tcl
generate_target all [get_files q2_shell.bd]
# streaming: the interconnect's switch must run on its aclk pin, the memory's clock
foreach v [glob -nocomplain $here/proj/q2.gen/sources_1/bd/q2_shell/ip/q2_shell_ddr_sc_0/bd_0/synth/bd_*.v] {{
  set t [read [set fh [open $v]]];  close $fh
  if {{ ![regexp {{assign swbd_aclk = clk_map_aclk_net;}} $t] || ![regexp {{assign clk_map_aclk_net = aclk;}} $t] }} {{
    puts "BUILD_RESULT the DDR interconnect's switch is not on the memory clock ($v)"; exit 1 }}
  puts "SHELL ddr interconnect switch on aclk (memory clock)"
}}
set_property synth_checkpoint_mode Hierarchical [get_files q2_shell.bd]
make_wrapper -files [get_files q2_shell.bd] -top -force
stamp shell
set srcs {{}}
foreach f [split [string trim [read [open $here/sources_{n}.f]]] "\\n"] {{ lappend srcs $here/$f }}
add_files -norecurse $srcs
foreach f [get_files -of_objects [get_filesets sources_1] *.sv] {{ set_property file_type SystemVerilog $f }}
foreach f [get_files -of_objects [get_filesets sources_1] *.vhd] {{ set_property file_type {{VHDL 2008}} $f }}
add_files -fileset constrs_1 -norecurse $here/{c['name']}.xdc
set_property top q2_top_{n} [get_filesets sources_1]
update_compile_order -fileset sources_1
if {{ $stop eq "shell" }} {{
  set w [glob $here/proj/q2.gen/sources_1/bd/q2_shell/synth/q2_shell.v]
  puts "SHELL_RESULT ok $w"
  exit 0
}}
set fp [open $here/usr_access.tcl w]
puts $fp "set_property BITSTREAM.CONFIG.USR_ACCESS $uid \\[current_design\\]"
close $fp
set impl [get_runs impl_1]
set_property STEPS.SYNTH_DESIGN.ARGS.DIRECTIVE PerformanceOptimized [get_runs synth_1]
set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE {c.get('place_directive', 'EarlyBlockPlacement')} $impl
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.WRITE_BITSTREAM.TCL.PRE $here/usr_access.tcl $impl
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
stamp synth
puts "SYNTH_STATUS [get_property STATUS [get_runs synth_1]]"
if {{ [get_property PROGRESS [get_runs synth_1]] ne "100%" }} {{ puts "BUILD_RESULT synth failed"; exit 1 }}
if {{ $stop eq "synth" }} {{ exit 0 }}
launch_runs impl_1 -to_step write_bitstream -jobs $jobs
wait_on_run impl_1
stamp impl
puts "BUILD_STATUS [get_property STATUS $impl] WNS=[get_property STATS.WNS $impl] TNS=[get_property STATS.TNS $impl] WHS=[get_property STATS.WHS $impl]"
open_run impl_1
set bit [glob -nocomplain $here/proj/q2.runs/impl_1/*.bit]
file copy -force $bit $here/q2_{n}.bit
# Polish rounds while setup or hold fails (the lab's closure recipe, lab/qick2-player-build
# polish.tcl): each place_design -post_place_opt is a new draw; judge only after re-routing.
proc wns {{}} {{ return [get_property SLACK [get_timing_paths -max_paths 1 -setup]] }}
proc whs {{}} {{ return [get_property SLACK [get_timing_paths -max_paths 1 -hold]] }}
set rounds 0
if {{ $argc > 3 }} {{ set rounds [lindex $argv 3] }} else {{ set rounds 3 }}
# Polish only a near miss: a re-place round moves a few tens of ps; below -0.25 ns the
# design needs a change, and rounds would hold the Vivado slot for hours.
set polish_floor -0.25
if {{ [wns] < $polish_floor }} {{
  puts "POLISH skipped: WNS=[wns] below $polish_floor ns (a design or floorplan change is needed)"
  set rounds 0
}} elseif {{ [wns] < 0 }} {{ phys_opt_design -directive AggressiveExplore; puts "POLISH physopt WNS=[wns] WHS=[whs]" }}
# keep the best state: a round can end worse than the one before (build J: -0.015, then -0.051)
set best [wns]
set best_at physopt
if {{ $rounds > 0 && ([wns] < 0 || [whs] < 0) }} {{ write_checkpoint -force $here/polish_best.dcp }}
for {{set i 0}} {{$i < $rounds && ([wns] < 0 || [whs] < 0)}} {{incr i}} {{
  place_design -post_place_opt
  phys_opt_design -directive AggressiveExplore
  route_design -directive AggressiveExplore -tns_cleanup
  phys_opt_design -directive AggressiveExplore
  puts "POLISH round$i WNS=[wns] WHS=[whs]"
  stamp polish$i
  if {{ [whs] >= 0 && [wns] > $best }} {{ set best [wns]; set best_at round$i; write_checkpoint -force $here/polish_best.dcp }}
}}
if {{ [file exists $here/polish_best.dcp] && [wns] < $best }} {{
  puts "POLISH keeping $best_at (WNS=$best) over the last round (WNS=[wns])"
  close_design
  open_checkpoint $here/polish_best.dcp
}}
if {{ [get_property STATS.WNS $impl] < 0 || [get_property STATS.WHS $impl] < 0 }} {{
  source $here/usr_access.tcl
  write_bitstream -force $here/q2_{n}.bit
}}
puts "BUILD_TIMING WNS=[wns] WHS=[whs] [expr {{[wns] >= 0 && [whs] >= 0 ? "met" : "NOT_MET"}}]"
report_timing_summary -max_paths 20 -report_unconstrained -file $here/timing_summary.rpt
report_clock_interaction -file $here/clock_interaction.rpt
report_utilization -file $here/utilization.rpt
report_utilization -hierarchical -hierarchical_depth 3 -file $here/utilization_hier.rpt
report_bus_skew -file $here/bus_skew.rpt
report_route_status -file $here/route_status.rpt
report_cdc -details -file $here/cdc.rpt
report_timing -max_paths 100 -nworst 1 -unique_pins -file $here/worst_paths.rpt
foreach pb [get_pblocks -quiet] {{ report_utilization -pblocks $pb -file $here/utilization_$pb.rpt }}
file copy -force [glob $here/proj/q2.gen/sources_1/bd/q2_shell/hw_handoff/q2_shell.hwh] $here/q2_{n}.hwh
write_checkpoint -force $here/routed.dcp
stamp done
puts "BUILD_RESULT ok"
"""


# ------------------------------------------------------------------------------------------------
# description (read by the library) and build record
# ------------------------------------------------------------------------------------------------
def sync_plan(P):
    """What the library's tile sync needs (rfdc.mts; qick.qick2.tilesync). target_latency -1: not measured yet; put the
    numbers from the board into board.SYNC_TARGETS, or into the description of an image that is already built."""
    t = board.SYNC_TARGETS.get(P["clocks"]["N"], {})
    return dict(dac_tiles=P["dac_tiles"], adc_tiles=P["adc_tiles"], ref_tile=dict(dac=board.DAC_CLOCK_TILE, adc=board.ADC_CLOCK_TILE),
                target_latency=dict(dac=t.get("dac", -1), adc=t.get("adc", -1)), sysref_MHz=board.SYSREF_MHZ,
                pl_clk_MHz=board.PL_CLK_MHZ, version=1)


def gen_description(c, P, seg, uid):
    ck = P["clocks"]
    tones = []
    reg = {r["name"]: r for r in P["regions"]}
    for t in P["tones"]:
        ch = c["channels"][t["channel"]]
        tones.append(dict(index=t["index"], name=t["name"], channel=t["channel"], dac=ch["dac"],
                          player=dict(addr=reg[f"player{t['index']}"]["addr"],
                                      params=dict(player_params(t, c), CMDQ=schema.player_start_queue(c)),
                                      # startAt commands it holds before their times (one more: cmd_lost)
                                      start_queue=schema.player_start_queue(c),
                                      # G cycles this player's time runs ahead of the others' (a block's
                                      # latency): the same T gives the same DAC time, its commands need
                                      # this much more notice
                                      lead=t["lead"]),
                          generator=dict(addr=reg[f"gen{t['index']}"]["addr"],
                                         type=gen_type(t),
                                         env_words=t["env_words"], samples_per_word=16, compat_half=0,
                                         time_zero=1,
                                         # frequency and gain ramps ([player] chirp; absent: none). A
                                         # tone plays chirps with this and player.params.CHIRP = 1
                                         **({"ramps": int(t["ramps"])} if schema.player_chirp(c) else {})),
                          kind="multi" if t["multi"] else "single",
                          multi=(dict(count=t["multi"]["count"], sets=t["multi"]["sets"],
                                      # tone table: stream words from sample address table_base (START_ADDR)
                                      table_base=16 * t["env_words"],
                                      table_word="((s << kw) | k) << 2 | f, f: 0 pinc, 1 phase, 2 gain",
                                      kw=max(1, (t["multi"]["count"] - 1).bit_length()),
                                      set_select="pulse frequency word mod sets",
                                      gain_rule="sat16((table gain * pulse gain + 2^14) >> 15)",
                                      phase_rule="table phase + pulse phase", version=1,
                                      band=t["multi"]["band"], block_lat=t["multi"]["lat"],
                                      player_lead=t["lead"],
                                      **(dict(carrier_rule="(min + max) / 2 of the set's frequencies with gain != 0",
                                              passband_mhz=round(0.4 * 2 * ck_g_mhz(c), 2))
                                         if t["multi"]["band"] == "limited" else {}))
                                 if t["multi"] else None),
                          env_port=reg[f"env{t['index']}"]["addr"]))
    chans = []
    for i, ch in enumerate(c["channels"]):
        tt, bb = int(ch["dac"][0]), int(ch["dac"][1])
        slot, port = board.dac_slot(tt, bb)
        chans.append(dict(index=i, name=ch["name"], dac=ch["dac"], kind=ch["kind"],
                          tones=[t["index"] for t in P["tones"] if t["channel"] == i], flag_bit=i,
                          fs_MSps=ck["dac_fs_MSps"], samples_per_clock=16,
                          output_options=(dict(region=reg[f"dacopt{i}"]["region"], addr=reg[f"dacopt{i}"]["addr"],
                                               type="q2_dacopt", dac_bits=14, codes_per_dac_step=4,
                                               dither_k_max=10, regs={k: hex(v) for k, v in
                                                                      dict(ID=0, CTRL=4, OFFSET=8, RAW=0xC, HALF=0x10,
                                                                           SEED=0x14, APPLY=0x18, STATUS=0x1C,
                                                                           STEP=0x20).items()})
                                          if ch.get("output_options") else None),
                          rf_board=dict(slot=slot, card_channel=port, card=c["rf_board"]["dac_slots"][slot],
                                        port=4 * slot + port) if c["rf_board"]["present"] else None))
    caps = []
    for i, cp in enumerate(c["captures"]):
        tt, bb = int(cp["adc"][0]), int(cp["adc"][1])
        slot, port = board.adc_slot(tt, bb)
        caps.append(dict(index=i, name=cp["name"], adc=cp["adc"], words=cp["words"], samples_per_word=8,
                         fs_MSps=ck["adc_fs_MSps"], regs=reg[f"cap{i}"]["addr"], data=reg[f"cap{i}_data"]["addr"],
                         rf_board=dict(slot=slot, card_channel=port, card=c["rf_board"]["adc_slots"][slot],
                                       port=2 * slot + port) if (c["rf_board"]["present"] and slot is not None) else None))
        if cp.get("type") == "q2_rawcap":
            # the data region shows page_words words (PAGE register, 0x20); T0 = the first R clock at or after START
            caps[-1].update(type="q2_rawcap", mem="ultra", RL=schema.AVG_RL, page_words=4096, version=1)
        else:
            caps[-1].update(type="q2_capture", page_words=cp["words"])
    ros = []
    for r in P["readouts"]:
        ro = c["readouts"][r["index"]]
        tt, bb = int(ro["adc"][0]), int(ro["adc"][1])
        slot, port = board.adc_slot(tt, bb)
        ros.append(dict(index=r["index"], name=r["name"], adc=r["adc"], kind=ro["kind"], target=r["target"],
                        regs=reg[f"ro{r['index']}"]["addr"], weight_clocks=ro["weight_clocks"],
                        templates=ro["templates"], results=ro["results"], lanes=8, fs_MSps=ck["adc_fs_MSps"],
                        # windows pushed and not yet started it holds (one more is dropped: flag "dropped")
                        window_queue=r["qd"],
                        flag_bit=len(c["channels"]) + r["index"],
                        rf_board=dict(slot=slot, card_channel=port, card=c["rf_board"]["adc_slots"][slot],
                                      port=2 * slot + port) if (c["rf_board"]["present"] and slot is not None) else None))
    avgs = []
    for r in P["readouts"]:
        av = r.get("avg")
        if av:
            avgs.append(dict(name=f"avg{r['index']}", index=len(avgs), readout=r["index"], readout_name=r["name"],
                             type="q2_avg", region=192 + r["index"], regs=reg[f"avg{r['index']}"]["addr"], AW=av["aw"],
                             RB=av["rb"], mem=av["mem"], RL=schema.AVG_RL, evd=schema.AVG_EVD, version=1,
                             entries=1 << av["aw"], rows_max=1 << av["rb"], presum_max=16, shift_max=15,
                             sum_bits=dict(I=40, Q=40, P=64), r_MHz=ck["R_MHz"]))
    trs = []
    for t in P["triggers"]:
        prm, dly = trigger_params(c)
        trs.append(dict(index=t["index"], name=t["name"], target=t["target"], pins=t["pins"],
                        invert=[x for k, x in enumerate(t["pins"]) if t["inv"] >> k & 1], pattern="pulse gain, bit k = pins[k] high",
                        player=dict(addr=reg[f"tplayer{t['index']}"]["addr"], params=dict(prm, CMDQ=schema.player_start_queue(c)),
                                    start_queue=schema.player_start_queue(c), lead=0),
                        regs=reg[f"dig{t['index']}"]["addr"], delay_clocks=dly,
                        # When the pin moves, seen from the DAC output of a pulse with the same player time. Both leave q2_core in the
                        # same G cycle; the RF-DAC's data path then takes longer than the pad, so the pin is early by this much.
                        dac_minus_pin_ns=dict(value=0.0, measured=False, note="not measured: the pin is earlier than the pulse by the RF-DAC's latency"),
                        version=1))
    flags = {f"clip{i}": f"channel {ch['name']} clipped (sum of its tones beyond full scale)"
             for i, ch in enumerate(c["channels"])}
    for r in ros:
        flags[f"ro{r['index']}"] = f"readout {r['name']}: a window started late, overlapped, was dropped, or its result was lost"
    return dict(
        format="qick2-description", version=DESC_VERSION, regmap_version=REGMAP_VERSION, name=c["name"],
        description=c.get("description", ""), uid="0x%08X" % uid if uid is not None else None,
        cfg_hash="0x%08X" % cfg_hash(c), board=c["board"],
        clocks=dict(refclk_MHz=board.REFCLK_MHZ, plan=ck["plan"], N=ck["N"], B_MHz=ck["B_MHz"],
                    dac_fs_MSps=ck["dac_fs_MSps"], adc_fs_MSps=ck["adc_fs_MSps"], G_MHz=ck["G_MHz"], R_MHz=ck["R_MHz"],
                    time_unit="G cycle", G_source=(f"PL_CLK / 4 on a SYSREF edge, MMCM x {ck['N']} / 2; R: / 4" if schema.tile_sync(c) else
                              f"RF-DAC tile {P['g_tile']} clock, BUFGCE_DIV /1; R: /2")),
        rfdc=dict(dac_tiles=P["dac_tiles"], adc_tiles=P["adc_tiles"], dac_blocks=P["dac_blocks"] + P["filler_dac"],
                  adc_blocks=P["adc_blocks"] + P["filler_adc"], filler=P["filler_dac"] + P["filler_adc"],
                  **({"mts": sync_plan(P)} if schema.tile_sync(c) else {})),
        window=dict(base=Q2_BASE, range=Q2_RANGE, region_size=0x10000),
        regions=[dict(r) for r in P["regions"]],
        shell={s.split("/")[-3] if s.count("/") >= 3 else s.split("/")[0]: dict(addr=o, range=r) for s, o, r in seg},
        sys=reg["sys"]["addr"], cmd=reg["cmd"]["addr"] if (P["tones"] or P["readouts"]) else None,
        tones=tones, channels=chans, captures=caps, readouts=ros, averagers=avgs,
        flags=flags,
        timing=timing(c), result_bits=schema.result_bits(c),
        rf_board=c["rf_board"],
        **({"stream": dict(regs=reg["stream"]["addr"], mem=STREAM_MEM, mem_bytes=1 << 32, ring_bytes=16384, entries=16,
                           version=1)} if schema.player_stream(c) else {}),
        **({"bits": dict(regs=reg["bits"]["addr"], derived=schema.BITS_DERIVED, direct_clocks=4, derived_clocks=9,
                         version=1)} if schema.player_bits(c) else {}),
        **({"triggers": trs} if trs else {}),
        **({"follow": dict(regs=reg["follow"]["addr"], loops=schema.follow_loops(c), log=512, version=1)} if schema.follow_loops(c) else {}),
        conductor=dict(c["conductor"], regs=reg["cond"]["addr"]) if c.get("conductor") else None,
        config=c)


def gen_c_header(c, P):
    """q2_build.h: the build's names and numbers for conductor programs (sw/qick2.h has the registers)."""
    def ident(x):
        return re.sub(r"[^A-Za-z0-9]", "_", x).upper()
    L = [f"/* q2_build.h: generated by firmware/qick2/q2cfg for build '{c['name']}' (configuration hash "
         f"0x{cfg_hash(c):08X}). Do not edit. */",
         "#ifndef Q2_BUILD_H", "#define Q2_BUILD_H",
         f"#define Q2_CFG_HASH 0x{cfg_hash(c):08X}u",
         f"#define Q2_PLAYER_OFFSET {timing(c)['player_time_offset']}  /* player time = system time + this */",
         f"#define Q2_DAC_LATENCY {timing(c)['dac_latency']}     /* player time T leaves q2_core at T + this */",
         f"#define Q2_RES_BITS {schema.result_bits(c)}        /* result word bits: a window's bit index is tag[log2 - 1:0]; bits 31:16 from Q2_RES_HI */",
         f"#define Q2_GEN_PIPE {timing(c)['gen_pipe_clocks']}        /* generator pipeline options: extra G cycles in Q2_DAC_LATENCY */",
         *([f"#define Q2_GEN_RAMPS {timing(c)['gen_ramp_clocks']}       /* [player] chirp: ramped generator cores, extra G cycles in Q2_DAC_LATENCY */"]
           if schema.player_chirp(c) else []),
         f"#define Q2_RO_LEAD_G {2 * TIMING['readout_lead_r']}       /* a window must reach its readout this many G cycles ahead */",
         f"#define Q2_NTONE {len(P['tones'])}", f"#define Q2_NREADOUT {len(P['readouts'])}"]
    if c.get("conductor"):
        if schema.cond_stream(c):
            L.append(f"#define Q2_STREAM {len(P['tones'])}   /* stream client of the conductor itself (q2_stream_set) */")
        L.append(f"#define Q2_RAM_BYTES {c['conductor']['memory_kb'] * 1024}u")
        L.append(f"#define Q2_COND_CLK_DIV {2 if c['conductor']['clock'] == 'G/2' else 1}      /* conductor clock = G / this; its TIME reads stay in G cycles */")
        # the window follows the DAC latency (WOFF = Q2_DAC_LATENCY + 16); a multi-tone block's
        # player leads instead of delaying the others, so the feedback time does not change
        L.append(f"#define Q2_S3_TFB {TIMING_COND[c['conductor']['clock']]['s3_tfb']}       /* s3_reset.c's default feedback time for this conductor clock (G cycles) */")
    for t in P["tones"]:
        ch = c["channels"][t["channel"]]
        nm = t["name"] if t["name"].startswith(ch["name"]) else f"{ch['name']}_{t['name']}"
        L.append(f"#define Q2_TONE_{ident(nm)} {t['index']}   /* channel {ch['name']}, DAC {ch['dac']} */")
        if t["lead"]:
            L.append(f"#define Q2_LEAD_{ident(nm)} {t['lead']}   /* its player runs this many G cycles ahead: "
                     f"its commands need this much more notice (same T, same DAC time) */")
    if schema.player_frames(c) and P["tones"]:
        ns = [schema.frame_count(c, t["channel"]) for t in P["tones"]]
        L += [f"#define Q2_FRAME_COUNTS {{{', '.join(map(str, ns))}}}   /* phase frames of tone 0, 1, .. ([player] frames) */",
              "#include <stdint.h>", "static const uint8_t q2_frame_counts[] __attribute__((unused)) = Q2_FRAME_COUNTS;",
              "/* k: a frame, or Q2_RATE(frame) (qick2.h) */",
              "#define Q2_HAS_FRAME(tone, k) ((k) < 16u && ((k) & 7u) < q2_frame_counts[tone])",
              "/* A frame that a tone does not have is an error when tone and index are constants; the player ignores such a",
              "   command and sets 'unsupported'. */",
              "extern void q2_no_such_frame(void) __attribute__((error(\"no such phase frame: Q2_FRAME_COUNTS (q2_build.h) has the number of each tone\")));",
              "#define Q2_FRAME_CHECK(tone, k) do { if (__builtin_constant_p((tone) + (k)) && !Q2_HAS_FRAME(tone, k)) q2_no_such_frame(); } while (0)",
              "#define q2_frame(tone, k, v) do { Q2_FRAME_CHECK(tone, k); if (__builtin_constant_p(k) && (k) > 7u) q2_no_such_frame(); (q2_frame)(tone, k, v); } while (0)",
              "#define q2_frame_prepare(tone, k, v) do { Q2_FRAME_CHECK(tone, k); (q2_frame_prepare)(tone, k, v); } while (0)"]
    for r in P["readouts"]:
        L.append(f"#define Q2_RO_{ident(r['name'])} {r['target']}   /* command target of readout {r['index']}, ADC {r['adc']} */")
    if P["triggers"]:
        L.append(f"#define Q2_NTRIG {len(P['triggers'])}")
    for t in P["triggers"]:
        L.append(f"#define Q2_TRIG_{ident(t['name'])} {t['target']}   /* command target of trigger output {t['index']}, pins {', '.join(t['pins'])} */")
    # Defaults the conductor programs use, chosen by position as the board-test scripts choose them
    # (channel 0's first and last tones, readout 0, the first averager's readout), not by name: on a
    # build whose readout 0 is not called ro0 a name-chosen default drives a different readout.
    ch0 = [t for t in P["tones"] if t["channel"] == 0]
    if ch0:
        L.append(f"#define Q2_DEF_DRIVE {ch0[0]['index']}   /* channel 0's first tone */")
        L.append(f"#define Q2_DEF_READ {ch0[-1]['index']}   /* channel 0's last tone */")
    if P["readouts"]:
        L.append(f"#define Q2_DEF_RO {P['readouts'][0]['target']}   /* readout 0 */")
        av = [i for i, r in enumerate(c["readouts"]) if r.get("averager")]
        if av:
            L.append(f"#define Q2_DEF_AVG_RO {P['readouts'][av[0]]['target']}   /* the first averager's readout */")
    L.append("#endif")
    return "\n".join(L) + "\n"


def git(*a):
    try:
        return subprocess.run(["git", "-C", REPO] + list(a), capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def generator_tz_flag_option():
    """Whether this tree's generator takes the time-zero flag (option TZ_FLAG, lab/qick2-generator
    c940921d): then each generator gets its own registered copy of t_now == 0 from q2_sys instead
    of comparing the shared 48-bit t_now itself."""
    return "TZ_FLAG" in open(os.path.join(FW, "ip", "axis_sg_b_v1", "src", "sg_b_top.sv")).read()


def generator_memory_option():
    """Whether this tree's generator (axis_sg_b_v1) takes the envelope-memory type as a
    parameter (otherwise its envelope is UltraRAM only)."""
    return "ENV_MEM" in open(os.path.join(FW, "ip", "axis_sg_b_v1", "src", "sg_b_top.sv")).read()


def generate(c, outdir, uid=None, src_at=None):
    """src_at: {source path under firmware/: git commit} for sources taken at a named commit instead
    of the working tree (recorded in build.json and in the UID)."""
    small = [tn["name"] for ch in c["channels"] for tn in ch["tones"]
             if board.tone_env_memory(tn, tn["envelope_words"]) != "ultra" and not board.band_limited(tn)]
    if small and not generator_memory_option():
        raise schema.ConfigErrors([f"tones {', '.join(small)}: envelopes below 1024 words need the generator's "
                                   "memory-type option (block RAM, LUT RAM), which this generator does not have "
                                   "yet; use envelope_words = 4096 to build now."])
    os.makedirs(outdir, exist_ok=True)
    n = c["name"].replace("-", "_")
    P = plan(c)
    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain", "--untracked-files=no", "--", "firmware", "qick_lib")
    idd = dict(config=c, source_commit=commit)
    if src_at:
        idd["source_at"] = dict(src_at)
    ident = json.dumps(idd, sort_keys=True, separators=(",", ":"))
    if uid is None:
        uid = int.from_bytes(hashlib.sha256(ident.encode()).digest()[:4], "big")
    shell, seg = gen_shell(c, P)
    need = set(re.findall(r"-vlnv QICK:QICK:(\w+):", shell))
    assert need <= set(SHELL_IP), f"shell uses QICK IP {sorted(need - set(SHELL_IP))} not in SHELL_IP"
    files = {
        f"q2_core_{n}.sv": gen_core(c, P),
        f"q2_top_{n}.sv": gen_top(c, P),
        f"shell_{n}.tcl": shell,
        f"{c['name']}.xdc": gen_xdc(c, P),
        f"build_{n}.tcl": gen_build(c, P, outdir),
    }
    # the HDL is copied into OUTDIR/src: the build directory is self-contained (Vivado runs in
    # a container that sees only some directories) and records exactly what was built
    os.makedirs(os.path.join(outdir, "src"), exist_ok=True)
    for ip in SHELL_IP:
        dst = os.path.join(outdir, "ip", ip)
        if os.path.exists(dst):
            shutil.rmtree(dst)
        shutil.copytree(os.path.join(FW, "ip", ip), dst)
    srcs = []
    extra = (["qick2/hdl/q2_mtone_top.sv", "qick2/hdl/q2_mtone.sv"] if schema.has_multi(c, "full") else []) + \
            (["qick2/hdl/q2_mtbl_coef.svh", "qick2/hdl/q2_hb2x.sv", "qick2/hdl/q2_mtbl_top.sv", "qick2/hdl/q2_mtbl.sv"]
             if schema.has_multi(c, "limited") else []) + \
            (["qick2/hdl/q2_avg.sv"] if any(ro.get("averager") for ro in c.get("readouts", [])) else []) + \
            (["qick2/hdl/q2_rawcap.sv"] if any(cp.get("type") == "q2_rawcap" for cp in c["captures"]) else []) + \
            (["qick2/hdl/q2_axis_skid.sv"] if schema.cmd_slice_clocks(c) else []) + \
            (SOURCES_STREAM if schema.player_stream(c) else []) + (SOURCES_BITS if schema.player_bits(c) else []) + \
            (SOURCES_TRIG if schema.triggers(c) else []) + \
            (SOURCES_FOLLOW if schema.follow_loops(c) else []) + (SOURCES_SYNC if schema.tile_sync(c) else [])
    pending = dict(src_at or {})
    for s in SOURCES_CORE + extra + (SOURCES_RO if c.get("readouts") else []) + (SOURCES_COND if c.get("conductor") else []) + (SOURCES_TOP if c["rf_board"]["present"] else []):
        dst = os.path.join(outdir, "src", os.path.basename(s))
        if s in pending:
            # a source pinned at a named commit (e.g. the player of an earlier image), not the tree's
            txt = subprocess.run(["git", "-C", REPO, "show", f"{pending.pop(s)}:firmware/{s}"], capture_output=True,
                                 check=True).stdout
            with open(dst, "wb") as f:
                f.write(txt)
        else:
            shutil.copy(os.path.join(FW, s), dst)
        srcs.append("src/" + os.path.basename(s))
    if pending:
        raise ValueError(f"--src-at names files that are not sources of this build: {sorted(pending)}")
    srcs += [f"q2_core_{n}.sv", f"q2_top_{n}.sv"]
    files[f"sources_{n}.f"] = "\n".join(srcs) + "\n"
    files["q2_build.h"] = gen_c_header(c, P)
    desc = gen_description(c, P, seg, uid)
    files[f"{c['name']}.q2.json"] = json.dumps(desc, indent=1, sort_keys=True) + "\n"
    info = dict(name=c["name"], kind="qick2", uid="0x%08X" % uid, uid_from="sha256(config, source_commit)[:4]",
                cfg_hash="0x%08X" % cfg_hash(c), board="ZCU216", source_commit=commit,
                source_dirty=None if status is None else bool(status), date=datetime.date.today().isoformat(),
                vivado=VIVADO, config=c, description=f"{c['name']}.q2.json")
    if src_at:
        info["source_at"] = {k: git("rev-parse", v) or v for k, v in src_at.items()}
    files["build.json"] = json.dumps(info, indent=1, sort_keys=True) + "\n"
    for fn, text in files.items():
        with open(os.path.join(outdir, fn), "w") as f:
            f.write(text)
    return dict(uid=uid, plan=P, files=sorted(files), desc=desc)
