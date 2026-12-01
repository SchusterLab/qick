#!/usr/bin/env python3
"""Generate the lab ZCU216 block design from the stock RF-board (QICK box) tProc v2 design.

    python3 make_bd.py                       # the default variant, "standard"
    python3 make_bd.py --variant plain-large
    python3 make_bd.py --list                # the variants and their options

Reads ../qick_tprocv2_216_rfbv2_standard/bd_2023-1.tcl and writes, for variant V,
bd_2024-1_V.tcl (proj.tcl sources it). Build with
    vivado -mode batch -source proj.tcl -tclargs V
Re-run after an upstream sync changes the stock design, and review the diff.

    python3 make_bd.py --variant V --info build.json
also writes the description of the build (variant, options, buffer sizes,
source commit, date, Vivado version, UID). The build sets the UID into the
bitstream (BITSTREAM.CONFIG.USR_ACCESS) and adds timing, utilisation and the
sha256 of the .bit and .hwh to the same file (build.tcl, finish_build.py).

The lab has one ZCU216 firmware, built from the QICK-box (RF board v2) design
and used on QICK boxes and on bare ZCU216 boards. ios.xdc is the RF-board
design's ios.xdc plus the presence inputs.

Variants are entries of VARIANTS below: adding one is adding a dict entry.
Options (defaults in DEFAULTS):
  buffers           "weighted" (axis_weighted_buffer 1.3, weight DMA and switch)
                    or "plain" (stock axis_avg_buffer 1.2)
  n_buf             {buffer: N_BUF}; buffers not listed keep the stock value
  n_wgt             {buffer: N_WGT} (weighted only); not listed: N_WGT = N_AVG
  pmem_aw           tProc program memory, 2**pmem_aw 72-bit words (stock 12)
  time_sync_period  qick_processor TIME_SYNC_PERIOD (0 = stock behaviour)
  rfb_gate          gate the RF-board outputs (rfb_gate, rfb_gate_gpio)
  clocks            "stock" (the RF-board design's clocks) or "integer" (the integer clock plan, below)
  int_n             integer plan: tile PLL feedback divider N, base clock B = 7.68 N MHz
  int_dac_mult      integer plan: {DAC tile: sample rate / B} for tiles 1-3 (16 only, for now)
  sg_b              generator channel 0 is axis_sg_b_v1 (QICK II candidate B), step 8 below.
                    --sg-b sets it on any variant and adds "-sgb" to the variant name.
  player            the QICK II tone player in front of channel 0 (needs sg_b), step 9 below.
                    --player sets it and adds "-player" to the variant name.

Changes relative to stock, for every variant:
1. Vivado 2024.1 (the version the lab can run).
2. Buffers, memory sizes and TIME_SYNC_PERIOD as the variant says. With
   weighted buffers the weights are loaded through a new DMA and switch
   (axi_dma_wgt, axis_switch_wgt): the existing envelope switch has no free port.
3. fw_uid / fw_uid_gpio: the 32-bit USR_ACCESS word of the bitstream
   (USR_ACCESSE2), readable at fw_uid_gpio channel 1; channel 2 bit 0 is
   DATAVALID. UID = first 4 bytes of sha256 of the compact JSON of
   {variant, options, source_commit}; build.json beside the bitstream carries
   the description.
4. rfb_gate: every output to the RF-board connectors (bank 84 and 87 ADCIO /
   DACIO pins) goes through an OBUFT, driven only when the software enable bit
   is set and the RF board is detected (or the bypass bit is set). After
   configuration the outputs are high-impedance. Register map in rfb_gate.v.
5. pmod_trig: tProc triggers 0..4 also drive the ZCU216 PMOD0 header at the
   eval design's positions (trig_n -> PMOD0_n), OR-ed with the software GPIO
   the RF-board design puts there (pmod_led_gpio), not gated. PMOD0_5..7 stay
   GPIO only. Pin table in hdl/pmod_trig.v.
6. clocks = "integer" (variants that ask for it): the integer clock plan of
   slab/notes/clock-plan.md (branch lab/clock-plan), see step 7 below.
8. sg_b (experimental, off by default; from lab/qick2-generator): generator
   channel 0 (axis_signal_gen_v6_0, DAC tile 0) becomes axis_sg_b_v1_0, the
   QICK II candidate-B generator (firmware/ip/axis_sg_b_v1, a module
   reference) with the same ports, register map and wave word, plus the tProc
   time base (t_clk, t_time_abs) so its sample counter can start at tProc time
   zero. See slab/notes/qick2-generator.md.
9. player (experimental, off by default, needs sg_b; from lab/qick2-player): the
   QICK II tone player (firmware/ip/qick2_player_v1, axis_qick2_player_v1, a
   module reference) sits between the tProc and channel 0: the tProc's wave
   port 0, after its clock crossing (axis_cdcsync_v1_0/m0_axis), carries player
   commands into the player, and the player's wave words go straight to
   axis_sg_b_v1_0/s1_axis (sg_translator_0 and axis_register_slice_4 are
   removed: the player's time offset T_OFF assumes no register slice). Its
   AXI-Lite port (tables, flags) is a new ps8_0_axi_periph port. The tProc is
   not modified. See slab/notes/qick2-player-integration.md.
"""
import argparse
import datetime
import hashlib
import json
import re
import subprocess
from pathlib import Path

here = Path(__file__).resolve().parent
STOCK = "qick_tprocv2_216_rfbv2_standard"
N_BUFFERS = 11
VIVADO = "2024.1"

DEFAULTS = dict(buffers="weighted", n_buf={}, n_wgt={}, pmem_aw=12, time_sync_period=28, rfb_gate=True,
                clocks="stock", int_n=39, int_dac_mult={1: 16, 2: 16, 3: 16}, sg_b=False,
                player=False)
VARIANTS = {
    # the lab image (NOTEBOOK 2026-11-28): 8192 program words, 16384-sample decimated buffers on readouts 0 and 1,
    # 8192 weights everywhere. The full weighted-large sizes need 99 % of the Block RAM on the RF-board design.
    "standard":       dict(buffers="weighted", pmem_aw=13, n_buf={0: 14, 1: 14}),
    # smaller fallback: 8192-sample decimated buffers on readouts 0 and 1
    "compact":        dict(buffers="weighted", pmem_aw=13, n_buf={0: 13, 1: 13}),
    # the 2026-11-26 eval-board weighted-large sizes on the RF-board design (Block RAM 99.2 % after synthesis)
    "weighted-large": dict(buffers="weighted", pmem_aw=14, n_buf={0: 14, 1: 14}, n_wgt={0: 14, 1: 14}),
    # the 2026-11-27 eval-board plain-large sizes: stock averaging buffers, no weights
    "plain-large":    dict(buffers="plain", pmem_aw=14, n_buf={0: 15, 1: 15}),
    # stock sizes, weighted buffers (N_WGT = N_AVG)
    "weighted-stock": dict(buffers="weighted"),
    # standard sizes on the integer clock plan (H3/2', N = 39, tiles 1-3 at 16 B). Experimental: not run on a board.
    # The common period of G, I, R and T is 3 tProc time-clock cycles.
    "standard-intclk": dict(buffers="weighted", pmem_aw=13, n_buf={0: 14, 1: 14}, clocks="integer", int_n=39, time_sync_period=3),
    # standard with the QICK II candidate-B generator on channel 0. Experimental: not run on a board.
    "standard-sgb":   dict(buffers="weighted", pmem_aw=13, n_buf={0: 14, 1: 14}, sg_b=True),
}


def variant_options(name):
    opts = dict(DEFAULTS)
    opts.update(VARIANTS[name])
    unknown = set(opts) - set(DEFAULTS)
    assert not unknown, unknown
    return opts


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--variant", default="standard", choices=sorted(VARIANTS))
ap.add_argument("--list", action="store_true", help="print the variants and their options, and exit")
ap.add_argument("--info", metavar="FILE", help="also write the build description (JSON) to FILE")
ap.add_argument("--sg-b", action="store_true", help="generator channel 0 becomes axis_sg_b_v1 (adds -sgb to the variant name)")
ap.add_argument("--player", action="store_true", help="the QICK II player in front of channel 0 (needs sg_b; adds -player)")
ap.add_argument("--player-t-off", type=int, default=None,
                help="the player's T_OFF (default: the value measured by slab/sim/qick2_player/integ_check.py)")
args = ap.parse_args()
if args.list:
    for name in VARIANTS:
        print("%-16s %s" % (name, json.dumps(variant_options(name), sort_keys=True)))
    raise SystemExit
variant = args.variant
opt = variant_options(variant)
if args.sg_b and not opt["sg_b"]:
    variant += "-sgb"
    opt["sg_b"] = True
if args.player and not opt["player"]:
    variant += "-player"
    opt["player"] = True
if opt["player"] and not opt["sg_b"]:
    raise SystemExit("player needs sg_b (--sg-b)")
weighted = opt["buffers"] == "weighted"
assert opt["buffers"] in ("weighted", "plain")
assert weighted or not opt["n_wgt"]

src = here.parent / STOCK / "bd_2023-1.tcl"
s = src.read_text()


def once(pattern, repl, text, flags=0):
    new, n = re.subn(pattern, repl, text, count=1, flags=flags)
    if n != 1:
        raise SystemExit("pattern not found exactly once: %s" % pattern)
    return new


def extend_net(text, net, pins):
    pat = re.compile(r"(  connect_bd_net -net %s [^\n]*)\n" % re.escape(net))
    add = " ".join("[get_bd_pins %s]" % p for p in pins)
    # the root design's net is the last one with this name (hierarchies define their own)
    m = list(pat.finditer(text))[-1]
    return text[:m.end(1)] + " " + add + text[m.end(1):]


new_cells = []      # tcl inserted before "# Create instance: axi_dma_mr"
new_intf = []       # root interface connections
new_nets = []       # root net connections
new_ports = []      # root ports
axi_slaves = []     # (interface pin, clock pin, reset pin, address segment) on new ps8_0_axi_periph ports

# 1. Vivado version
s = once(r"set scripts_vivado_version 2023\.1", "set scripts_vivado_version %s" % VIVADO, s)

# 2. buffers and their sizes
assert len(re.findall(r"create_bd_cell -type ip -vlnv QICK:QICK:axis_avg_buffer:1\.2 axis_avg_buffer_\d+ ", s)) == N_BUFFERS
if weighted:
    s = s.replace("QICK:QICK:axis_avg_buffer:1.2", "QICK:QICK:axis_weighted_buffer:1.3")
    s = s.replace("axis_avg_buffer_", "axis_weighted_buffer_")
buf = "axis_weighted_buffer_" if weighted else "axis_avg_buffer_"
buf_cfg = {}


def set_sizes(m):
    i = int(m.group(1))
    cfg = dict(re.findall(r"CONFIG\.(\w+) \{([^}]*)\}", m.group(2)))
    cfg.setdefault("N_BUF", "12")   # the IP's default, written out so the build information is complete
    if i in opt["n_buf"]:
        cfg["N_BUF"] = str(opt["n_buf"][i])
    if weighted:
        cfg["N_WGT"] = str(opt["n_wgt"].get(i, int(cfg["N_AVG"])))
    buf_cfg[i] = cfg
    body = "".join("    CONFIG.%s {%s} \\\n" % kv for kv in sorted(cfg.items()))
    return "%s  set_property -dict [list \\\n%s  ] $%s%d\n" % (m.group(0)[:m.start(2) - m.start(0)], body, buf, i)


# each buffer: its create_bd_cell line, then one set_property (single or -dict) ending with "$<buffer>"
pat = re.compile(r"  set %s(\d+) \[ create_bd_cell[^\n]*\n((?:(?!\n\n).)*?\$%s\1\n)" % (buf, buf), re.S)
s, n = pat.subn(set_sizes, s)
assert n == N_BUFFERS, n
for d in (opt["n_buf"], opt["n_wgt"]):
    assert set(d) <= set(buf_cfg), d

m = re.search(r"set_property CONFIG\.NUM_SI \{(\d+)\} \$axi_smc\n", s); smc_port = int(m.group(1))
if weighted:
    new_cells.append("""  # Create instance: axi_dma_wgt, and set properties
  set axi_dma_wgt [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_dma:7.1 axi_dma_wgt ]
  set_property -dict [list \\
    CONFIG.c_include_s2mm {0} \\
    CONFIG.c_include_sg {0} \\
    CONFIG.c_sg_length_width {26} \\
  ] $axi_dma_wgt


  # Create instance: axis_switch_wgt, and set properties
  set axis_switch_wgt [ create_bd_cell -type ip -vlnv xilinx.com:ip:axis_switch:1.1 axis_switch_wgt ]
  set_property -dict [list \\
    CONFIG.DECODER_REG {1} \\
    CONFIG.NUM_MI {%d} \\
    CONFIG.NUM_SI {1} \\
    CONFIG.ROUTING_MODE {1} \\
  ] $axis_switch_wgt

""" % N_BUFFERS)
    s = s.replace(m.group(0), "set_property CONFIG.NUM_SI {%d} $axi_smc\n" % (smc_port + 1))
    new_intf += ["  connect_bd_intf_net -intf_net axi_dma_wgt_M_AXIS_MM2S [get_bd_intf_pins axi_dma_wgt/M_AXIS_MM2S] [get_bd_intf_pins axis_switch_wgt/S00_AXIS]",
                 "  connect_bd_intf_net -intf_net axi_dma_wgt_M_AXI_MM2S [get_bd_intf_pins axi_dma_wgt/M_AXI_MM2S] [get_bd_intf_pins axi_smc/S%02d_AXI]" % smc_port]
    new_intf += ["  connect_bd_intf_net -intf_net axis_switch_wgt_M%02d_AXIS [get_bd_intf_pins axis_switch_wgt/M%02d_AXIS] [get_bd_intf_pins axis_weighted_buffer_%d/s1_axis_weights]" % (i, i, i)
                 for i in range(N_BUFFERS)]
    s = extend_net(s, "zynq_ultra_ps_e_0_pl_clk0", ["axi_dma_wgt/m_axi_mm2s_aclk", "axis_switch_wgt/aclk"])
    s = extend_net(s, "rst_ps8_0_99M_peripheral_aresetn", ["axis_switch_wgt/aresetn"])
    axi_slaves += [("axi_dma_wgt/S_AXI_LITE", "axi_dma_wgt/s_axi_lite_aclk", "axi_dma_wgt/axi_resetn", "axi_dma_wgt/S_AXI_LITE/Reg"),
                   ("axis_switch_wgt/S_AXI_CTRL", "axis_switch_wgt/s_axi_ctrl_aclk", "axis_switch_wgt/s_axi_ctrl_aresetn", "axis_switch_wgt/S_AXI_CTRL/Reg")]

# 3. tProc: time reset aligned to the common period of the clocks; program memory
if opt["time_sync_period"]:
    s = once(r"(    CONFIG\.OUT_TRIG_QTY \{\d+\} \\\n)", r"\1    CONFIG.TIME_SYNC_PERIOD {%d} \\\n" % opt["time_sync_period"], s)
s = once(r"    CONFIG\.PMEM_AW \{\d+\} \\\n", "    CONFIG.PMEM_AW {%d} \\\n" % opt["pmem_aw"], s)

# 4. RF-board output gate
GATED = ["DB_1V8_BRD_SEL", "DB_1V8_BRD_SEL_SEL0", "DB_1V8_BRD_SEL_SEL1", "DB_1V8_BRD_SEL_SEL2",
         "DB_1V8_PE_SI", "DB_1V8_PE_CLK", "DB_1V8_PE_LE", "DB_1V8_SDI", "DB_1V8_SER_CLK",
         "DB_1V8_CSn", "DB_1V8_SEL0", "DB_1V8_SEL1", "DB_1V8_SEL2",
         "DAC_1V8_BIAS_SCLK", "DAC_1V8_BIAS_SDIN", "DAC_1V8_BIAS_CLRn", "DAC_1V8_BIAS_SYNCn",
         "DAC_1V8_BIAS_S0", "DAC_1V8_BIAS_S1", "DAC_1V8_BIAS_S2", "DAC_1V8_BIAS_SWEN",
         "TWOMHZ_1V8_PWR_SYNC", "SPARE0_1V8", "SPARE1_1V8", "SPARE2_1V8", "SPARE3_1V8", "SPARE4_1V8"]
if opt["rfb_gate"]:
    # every output port declared in the stock design, except the ZCU216's own PMOD headers and CLK104 mux select
    outs = re.findall(r"  set (\w+) \[ create_bd_port -dir O ", s)
    assert sorted(p for p in outs if not p.startswith(("PMOD_", "CLK104_"))) == sorted(GATED), outs
    s = once(r"create_bd_port -dir O -type clk TWOMHZ_1V8_PWR_SYNC", "create_bd_port -dir O TWOMHZ_1V8_PWR_SYNC", s)
    for p in GATED:
        # the one root connection that ends on this port now ends on the gate's input
        s = once(r"(  connect_bd_net -net \w+ [^\n]*)\[get_bd_ports %s\]" % p, r"\1[get_bd_pins rfb_gate/%s_i]" % p, s)
        new_nets.append("  connect_bd_net -net rfb_gate_%s [get_bd_pins rfb_gate/%s] [get_bd_ports %s]" % (p, p, p))
    new_ports += ["  set FANFAILn_1V8 [ create_bd_port -dir I FANFAILn_1V8 ]",
                  "  set OVERTEMPn_1V8 [ create_bd_port -dir I OVERTEMPn_1V8 ]"]
    new_cells.append("""  # Create instance: rfb_gate (lab: RF-board output gate, hdl/rfb_gate.v)
  set rfb_gate [ create_bd_cell -type module -reference rfb_gate rfb_gate ]

  # Create instance: rfb_gate_gpio (ch 1 out: bit 0 enable, bit 1 bypass presence; ch 2 in: status), and set properties
  set rfb_gate_gpio [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 rfb_gate_gpio ]
  set_property -dict [list \\
    CONFIG.C_ALL_OUTPUTS {1} \\
    CONFIG.C_GPIO_WIDTH {2} \\
    CONFIG.C_DOUT_DEFAULT {0x00000000} \\
    CONFIG.C_IS_DUAL {1} \\
    CONFIG.C_ALL_INPUTS_2 {1} \\
    CONFIG.C_GPIO2_WIDTH {4} \\
  ] $rfb_gate_gpio

""")
    new_nets += ["  connect_bd_net -net FANFAILn_1V8_1 [get_bd_ports FANFAILn_1V8] [get_bd_pins rfb_gate/FANFAILn_1V8]",
                 "  connect_bd_net -net OVERTEMPn_1V8_1 [get_bd_ports OVERTEMPn_1V8] [get_bd_pins rfb_gate/OVERTEMPn_1V8]",
                 "  connect_bd_net -net rfb_gate_gpio_gpio_io_o [get_bd_pins rfb_gate_gpio/gpio_io_o] [get_bd_pins rfb_gate/ctrl]",
                 "  connect_bd_net -net rfb_gate_status [get_bd_pins rfb_gate/status] [get_bd_pins rfb_gate_gpio/gpio2_io_i]"]
    s = extend_net(s, "zynq_ultra_ps_e_0_pl_clk0", ["rfb_gate/clk"])
    axi_slaves.append(("rfb_gate_gpio/S_AXI", "rfb_gate_gpio/s_axi_aclk", "rfb_gate_gpio/s_axi_aresetn", "rfb_gate_gpio/S_AXI/Reg"))

# 5. firmware UID: USR_ACCESSE2 (set at write_bitstream) read through an input-only GPIO
new_cells.append("""  # Create instance: fw_uid (lab: USR_ACCESSE2, hdl/fw_uid.v; value set by BITSTREAM.CONFIG.USR_ACCESS)
  set fw_uid [ create_bd_cell -type module -reference fw_uid fw_uid ]

  # Create instance: fw_uid_gpio (ch 1: UID, ch 2 bit 0: DATAVALID), and set properties
  set fw_uid_gpio [ create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 fw_uid_gpio ]
  set_property -dict [list \\
    CONFIG.C_ALL_INPUTS {1} \\
    CONFIG.C_GPIO_WIDTH {32} \\
    CONFIG.C_IS_DUAL {1} \\
    CONFIG.C_ALL_INPUTS_2 {1} \\
    CONFIG.C_GPIO2_WIDTH {1} \\
  ] $fw_uid_gpio

""")
new_nets += ["  connect_bd_net -net fw_uid_uid [get_bd_pins fw_uid/uid] [get_bd_pins fw_uid_gpio/gpio_io_i]",
             "  connect_bd_net -net fw_uid_valid [get_bd_pins fw_uid/valid] [get_bd_pins fw_uid_gpio/gpio2_io_i]"]
axi_slaves.append(("fw_uid_gpio/S_AXI", "fw_uid_gpio/s_axi_aclk", "fw_uid_gpio/s_axi_aresetn", "fw_uid_gpio/S_AXI/Reg"))

# 5b. tProc triggers 0..4 also on PMOD0 (eval-design pins, trig_n -> PMOD0_n), OR-ed with the existing
# software GPIO there, ungated. ios.xdc: PMOD0_0..4 are PMOD_LED1, LED3, LED5, LED7, LED0.
PMOD0_TRIG = [(0, "PMOD_LED1", 1), (1, "PMOD_LED3", 3), (2, "PMOD_LED5", 5), (3, "PMOD_LED7", 7), (4, "PMOD_LED0", 0)]
new_cells.append("""  # Create instance: pmod_trig (lab: tProc triggers 0-4 OR GPIO on PMOD0, hdl/pmod_trig.v)
  set pmod_trig [ create_bd_cell -type module -reference pmod_trig pmod_trig ]

""")
for n, port, bit in PMOD0_TRIG:
    s = once(r"(  connect_bd_net -net qick_vec2bit_led_dout%d \[get_bd_pins qick_vec2bit_led/dout%d\] )\[get_bd_ports %s\]" % (bit, bit, port),
             r"\1[get_bd_pins pmod_trig/gpio_%d]" % n, s)
    new_nets.append("  connect_bd_net -net pmod_trig_pmod0_%d [get_bd_pins pmod_trig/pmod0_%d] [get_bd_ports %s]" % (n, n, port))
    s = extend_net(s, "qick_processor_0_trig_%d_o" % n, ["pmod_trig/trig_%d" % n])


# 7. integer clock plan (slab/notes/clock-plan.md on lab/clock-plan, family H3/2'): B = 7.68 N MHz,
# DAC tile 0 32 B (G = 2 B), ADC 8 B (R = B), DAC tiles 1-3 16 B x4 (I = B), tProc time T = 1.5 B and core
# C = B/2 from the clk_core MMCM, now fed by the readout clock R (D1, M 4.5, divide 3 and 9). The tProc
# time clock is no longer the tiles 1-3 clock, so its waveform outputs 4-15 cross to I through a new
# axis_cdcsync_v1 (as outputs 0-3 already cross to G); rst_time resets the T domain; mmcm_relock resets
# the MMCM after it loses lock. Crossings stay asynchronous (timing_<variant>.xdc).
def drop_pins(text, net, pins):
    pat = re.compile(r"(  connect_bd_net -net %s [^\n]*)\n" % re.escape(net))
    m = list(pat.finditer(text))[-1]
    line = m.group(1)
    for p in pins:
        tok = " [get_bd_pins %s]" % p
        assert line.count(tok) == 1, (net, p)
        line = line.replace(tok, "")
    return text[:m.start(1)] + line + text[m.end(1):]


extra_xdc = None
if opt["clocks"] == "integer":
    N = opt["int_n"]
    B = 245.76 * N / 32
    assert sorted(opt["int_dac_mult"]) == [1, 2, 3], opt["int_dac_mult"]
    if any(v != 16 for v in opt["int_dac_mult"].values()):
        # 32 B needs x8 interpolation and the DAC IMR mode; its RFDC parameters were not worked out yet
        raise SystemExit("int_dac_mult other than 16 is not implemented")
    assert 800 <= B * 4.5 <= 1600, B   # MMCM VCO
    fmt = lambda x: ("%.6f" % x).rstrip("0").rstrip(".")
    rfdc = {"ADC1_Sampling_Rate": 8 * B / 1000, "ADC2_Sampling_Rate": 8 * B / 1000, "ADC2_Outclk_Freq": B,
            "DAC0_Sampling_Rate": 32 * B / 1000, "DAC0_Outclk_Freq": 2 * B}
    for t in (1, 2, 3):
        rfdc["DAC%d_Sampling_Rate" % t] = opt["int_dac_mult"][t] * B / 1000
        rfdc["DAC%d_Outclk_Freq" % t] = B
    for k, v in rfdc.items():
        s = once(r"    CONFIG\.%s \{[0-9.]+\} \\\n" % k, "    CONFIG.%s {%s} \\\n" % (k, fmt(v) if "Sampling" in k else "%.3f" % v), s)
    s = once(r"(  set clk_core \[ create_bd_cell [^\n]*\n  set_property -dict \[list \\\n)(.*?)(  \] \$clk_core\n)",
             lambda m: m.group(1) + "".join("    CONFIG.%s {%s} \\\n" % kv for kv in [
                 ("PRIM_IN_FREQ", "%.3f" % B), ("NUM_OUT_CLKS", "2"),
                 ("CLKOUT1_REQUESTED_OUT_FREQ", "%.3f" % (B / 2)),
                 ("CLKOUT2_USED", "true"), ("CLKOUT2_REQUESTED_OUT_FREQ", "%.3f" % (1.5 * B)),
                 ("MMCM_DIVCLK_DIVIDE", "1"), ("MMCM_CLKFBOUT_MULT_F", "4.500"),
                 ("MMCM_CLKOUT0_DIVIDE_F", "9.000"), ("MMCM_CLKOUT1_DIVIDE", "3"),
                 ("OPTIMIZE_CLOCKING_STRUCTURE_EN", "true"), ("PRIM_SOURCE", "Global_buffer"),
                 ("RESET_PORT", "reset"), ("RESET_TYPE", "ACTIVE_HIGH")]) + m.group(3), s, re.S)
    # clocks: the MMCM input moves from the tiles 1-3 clock to the readout clock; T leaves the tiles 1-3 clock
    dac2 = "usp_rf_data_converter_0_clk_dac4"     # the stock name of the clk_dac2 net
    s = drop_pins(s, dac2, ["qick_processor_0/t_clk_i", "clk_core/clk_in1", "axis_cdcsync_v1_0/s_axis_aclk"])
    s = extend_net(s, dac2, ["axis_cdcsync_t2i/m_axis_aclk"])
    s = extend_net(s, "usp_rf_data_converter_0_clk_adc2", ["clk_core/clk_in1"])
    s = drop_pins(s, "rst_dac3_peripheral_aresetn", ["qick_processor_0/t_resetn", "axis_cdcsync_v1_0/s_axis_aresetn"])
    s = extend_net(s, "rst_dac3_peripheral_aresetn", ["axis_cdcsync_t2i/m_axis_aresetn"])
    s = once(r"  connect_bd_net -net rst_dac2_peripheral_reset \[get_bd_pins rst_dac2/peripheral_reset\] \[get_bd_pins clk_core/reset\]\n",
             "  connect_bd_net -net rst_adc2_peripheral_reset [get_bd_pins rst_adc2/peripheral_reset] [get_bd_pins mmcm_relock/rst_i]\n", s)
    s = extend_net(s, "clk_core_locked", ["mmcm_relock/locked", "rst_time/dcm_locked"])
    s = extend_net(s, "rst_100_peripheral_reset", ["rst_time/ext_reset_in"])
    s = extend_net(s, "zynq_ultra_ps_e_0_pl_clk0", ["mmcm_relock/clk"])
    new_nets += [
        "  connect_bd_net -net mmcm_relock_rst_o [get_bd_pins mmcm_relock/rst_o] [get_bd_pins clk_core/reset]",
        "  connect_bd_net -net clk_core_clk_out2 [get_bd_pins clk_core/clk_out2] [get_bd_pins rst_time/slowest_sync_clk]"
        " [get_bd_pins qick_processor_0/t_clk_i] [get_bd_pins axis_cdcsync_v1_0/s_axis_aclk] [get_bd_pins axis_cdcsync_t2i/s_axis_aclk]",
        "  connect_bd_net -net rst_time_peripheral_aresetn [get_bd_pins rst_time/peripheral_aresetn] [get_bd_pins qick_processor_0/t_resetn]"
        " [get_bd_pins axis_cdcsync_v1_0/s_axis_aresetn] [get_bd_pins axis_cdcsync_t2i/s_axis_aresetn]"]
    # tProc waveform outputs 4..15 (tiles 1-3 generators and the readout mux) through the new crossing
    for j, k in enumerate(range(4, 16)):
        pat = re.compile(r"  connect_bd_intf_net -intf_net qick_processor_0_m%d_axis (\[get_bd_intf_pins [\w/]+\]) (\[get_bd_intf_pins [\w/]+\])\n" % k)
        m = pat.search(s)
        assert m and len(pat.findall(s)) == 1, k
        dst = [x for x in m.groups() if "qick_processor_0/" not in x]
        assert len(dst) == 1, m.group(0)
        s = s[:m.start()] + s[m.end():]
        new_intf += ["  connect_bd_intf_net -intf_net qick_processor_0_m%d_axis [get_bd_intf_pins qick_processor_0/m%d_axis] [get_bd_intf_pins axis_cdcsync_t2i/s%d_axis]" % (k, k, j),
                     "  connect_bd_intf_net -intf_net axis_cdcsync_t2i_m%d_axis [get_bd_intf_pins axis_cdcsync_t2i/m%d_axis] %s" % (j, j, dst[0])]
    new_cells.append("""  # Create instance: axis_cdcsync_t2i (lab: tProc time clock to tiles 1-3 clock, waveform outputs 4-15), and set properties
  set axis_cdcsync_t2i [ create_bd_cell -type ip -vlnv QICK:QICK:axis_cdcsync_v1:1.0 axis_cdcsync_t2i ]
  set_property -dict [list \\
    CONFIG.B {168} \\
    CONFIG.N {12} \\
  ] $axis_cdcsync_t2i

  # Create instance: rst_time (lab: tProc time-clock reset), and set properties
  set rst_time [ create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_time ]
  set_property -dict [list \\
    CONFIG.RESET_BOARD_INTERFACE {Custom} \\
    CONFIG.USE_BOARD_FLOW {true} \\
  ] $rst_time

  # Create instance: mmcm_relock (lab: reset clk_core after a loss of lock, hdl/mmcm_relock.v)
  set mmcm_relock [ create_bd_cell -type module -reference mmcm_relock mmcm_relock ]

""")
    extra_xdc = """# Integer clock plan (make_bd.py, clocks = integer): the tProc time clock comes from clk_core/clk_out2.
# All its crossings stay asynchronous, as with the stock clocks.
set clk_axi  [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/s_axi_aclk}]]]
set clk_core [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */clk_core/clk_out1}]]]
set clk_time [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */clk_core/clk_out2}]]]
set clk_adc2 [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/clk_adc2}]]]
set clk_dac0 [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/clk_dac0}]]]
set clk_dac2 [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/clk_dac2}]]]
set_clock_groups -name intclk_time_axi  -asynchronous -group $clk_time -group $clk_axi
set_clock_groups -name intclk_time_core -asynchronous -group $clk_time -group $clk_core
set_clock_groups -name intclk_time_adc2 -asynchronous -group $clk_time -group $clk_adc2
set_clock_groups -name intclk_time_dac0 -asynchronous -group $clk_time -group $clk_dac0
set_clock_groups -name intclk_time_dac2 -asynchronous -group $clk_time -group $clk_dac2
set_false_path -through [get_pins -hier -filter {name =~ */rst_time/peripheral_aresetn[0]}]
"""

# 6. wire up: cells, ports, AXI-Lite slaves on new interconnect ports, addresses
s = once(r"(  # Create instance: axi_dma_mr, and set properties\n)", lambda m: "\n".join(new_cells) + "\n" + m.group(1), s)
if new_ports:
    s = once(r"(  # Create ports\n)", lambda m: m.group(1) + "\n".join(new_ports) + "\n", s)
m = re.search(r"set_property CONFIG\.NUM_MI \{(\d+)\} \$ps8_0_axi_periph\n", s); mi = int(m.group(1))
assert mi + len(axi_slaves) <= 64, mi
s = s.replace(m.group(0), "set_property CONFIG.NUM_MI {%d} $ps8_0_axi_periph\n" % (mi + len(axi_slaves)))
for j, (intf, clk, rst, seg) in enumerate(axi_slaves):
    new_intf.append("  connect_bd_intf_net -intf_net ps8_0_axi_periph_M%02d_AXI [get_bd_intf_pins %s] [get_bd_intf_pins ps8_0_axi_periph/M%02d_AXI]" % (mi + j, intf, mi + j))
s = extend_net(s, "zynq_ultra_ps_e_0_pl_clk0", [c for _, c, _, _ in axi_slaves] + ["ps8_0_axi_periph/M%02d_ACLK" % (mi + j) for j in range(len(axi_slaves))])
s = extend_net(s, "rst_ps8_0_99M_peripheral_aresetn", [r for _, _, r, _ in axi_slaves] + ["ps8_0_axi_periph/M%02d_ARESETN" % (mi + j) for j in range(len(axi_slaves))])
# the root design's connections are the last "Create port connections" block (the hierarchies come first)
marker = "  # Create port connections\n"
k = s.rindex(marker)
s = s[:k] + "\n".join(new_intf) + "\n\n" + marker + "\n".join(new_nets) + ("\n" if new_nets else "") + s[k + len(marker):]

rng = {int(a, 16): int(b, 16) for a, b in re.findall(r"assign_bd_address -offset (0x0004[0-9A-Fa-f]+) -range (0x[0-9A-Fa-f]+) -target_address_space \[get_bd_addr_spaces zynq_ultra_ps_e_0/Data\]", s)}
top = max(a + r for a, r in rng.items())
top = (top + 0xFFFF) & ~0xFFFF
addr = {seg.split("/")[0]: top + 0x10000 * j for j, (_, _, _, seg) in enumerate(axi_slaves)}
assign = ["  assign_bd_address -offset 0x%012X -range 0x00010000 -target_address_space [get_bd_addr_spaces zynq_ultra_ps_e_0/Data] [get_bd_addr_segs %s] -force" % (addr[seg.split("/")[0]], seg)
          for _, _, _, seg in axi_slaves]
exclude = []
if weighted:
    # the weight DMA sees memory as axi_dma_gen does
    dma_lines = [l for l in s.split("\n") if "axi_dma_gen/Data_MM2S" in l]
    assert len(dma_lines) == 4, len(dma_lines)
    assign = [l.replace("axi_dma_gen", "axi_dma_wgt") for l in dma_lines if "assign_bd_address" in l] + assign
    exclude = [l.replace("axi_dma_gen", "axi_dma_wgt") for l in dma_lines if "exclude_bd_addr_seg" in l]
first_ex = next(l for l in s.split("\n") if l.strip().startswith("exclude_bd_addr_seg"))
s = s.replace(first_ex, "\n".join(assign) + "\n" + first_ex, 1)
if exclude:
    last_ex = [l for l in s.split("\n") if l.strip().startswith("exclude_bd_addr_seg")][-1]
    s = s.replace(last_ex, last_ex + "\n" + "\n".join(exclude), 1)

# 8. optional: candidate-B generator on channel 0 (lab/qick2-generator)
SG_B_SOURCES = ["ip/axis_sg_b_v1/src/axis_sg_b_v1.v", "ip/axis_sg_b_v1/src/sg_b_top.sv",
                "ip/axis_sg_b_v1/src/cand_gen_core.sv", "ip/axis_sg_b_v1/src/cand_gen_pkg.sv",
                "ip/axis_signal_gen_v6/src/axi_slv_sg_v6.vhd", "ip/axis_signal_gen_v6/src/data_writer.vhd",
                "ip/axis_signal_gen_v6/src/synchronizer_n.vhd", "hdl/fifo_xpm.sv", "hdl/fifo_dc_axi_xpm.sv"]
PLAYER_SOURCES = ["ip/qick2_player_v1/src/axis_qick2_player_v1.v", "ip/qick2_player_v1/src/qick2_player_axi.sv",
                  "ip/qick2_player_v1/src/qick2_player.sv"]
# P_OUT + 1 + the issue delay of this tree's axis_sg_b_v1, measured by
# slab/sim/qick2_player/integ_check.py (15 + 1 + 4); re-measure when the generator changes
PLAYER_T_OFF = 20
# The player's clock crossings (s_axi_aclk / t_clk -> aclk and back) lie between clocks that
# timing.xdc declares asynchronous, so they are not timed; set_bus_skew is not overridden by
# clock groups and bounds the skew of the quasi-static buses (the staged table word, SEL,
# ADDR; the snapshot registers) to one aclk period. The wrapper takes a commit 4 aclk cycles
# after its synchroniser (qick2_player_axi CDLY).
PLAYER_XDC = """# QICK II player (make_bd.py, player option): bus skew of its quasi-static crossings
set_bus_skew -from [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/(data_r|sel_r|addr_r)_reg.*"}] -to [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/(wd|wa|pt_we|st_we|bt_we|tt_we|sp_we|dp_we)_reg.*"}] 1.6
set_bus_skew -from [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/snap_r_reg.*"}] -to [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/s_axi_rdata_reg.*"}] 5.0
"""


def add_sg_b(s, extra=()):
    old, new = "axis_signal_gen_v6_0", "axis_sg_b_v1_0"
    s = once(r"  set %s \[ create_bd_cell -type ip -vlnv QICK:QICK:axis_signal_gen_v6:1\.0 %s \]\n" % (old, old),
             "  set %s [ create_bd_cell -type module -reference axis_sg_b_v1 %s ]\n" % (new, new), s)
    s = once(r"  set_property CONFIG\.N \{12\} \$%s\n" % old,
             "  set_property -dict [list CONFIG.N {12} CONFIG.COMPAT_HALF {1} CONFIG.TIME_ZERO {1}] $%s\n" % new, s)
    s = re.sub(r"%s(?!\d)" % old, new, s)                    # every pin, net and address of the cell
    # its HDL must be in the project before the module reference is created
    files = " \\\n".join('    [file normalize "$sgb_fw/%s"]' % f for f in list(SG_B_SOURCES) + list(extra))
    s = once(r"(proc create_root_design \{ parentCell \} \{\n)", lambda m: (
        "# axis_sg_b_v1 sources (module reference)\n"
        "set sgb_fw [file normalize [file join [file dirname [info script]] ../..]]\n"
        "add_files -norecurse -fileset sources_1 [list \\\n%s \\\n]\n"
        "set_property file_type SystemVerilog [get_files -of_objects [get_filesets sources_1] *.sv]\n"
        "update_compile_order -fileset sources_1\n\n" % files) + m.group(1), s)
    # tProc time base: its time clock (the net that drives qick_processor_0/t_clk_i) and t_time_abs_o
    net = re.findall(r"  connect_bd_net -net (\S+) [^\n]*\[get_bd_pins qick_processor_0/t_clk_i\]", s)[-1]
    s = extend_net(s, net, ["%s/t_clk" % new])
    assert "qick_processor_0/t_time_abs_o" not in s
    # t_time_abs_o is a port of the tProc IP only with OUT_TIME = 1 (or DEBUG > 2); the RTL drives it
    # either way. Without this the net has no source, Vivado grounds it and opt_design stops (Opt 31-67).
    s = once(r"(    CONFIG\.OUT_TRIG_QTY \{\d+\} \\\n)", r"\1    CONFIG.OUT_TIME {1} \\\n", s)
    k = s.rindex(marker) + len(marker)
    s = s[:k] + "  connect_bd_net -net qick_processor_0_t_time_abs_o [get_bd_pins qick_processor_0/t_time_abs_o] [get_bd_pins %s/t_time_abs]\n" % new + s[k:]
    return s


def net_of(text, pin):
    return re.findall(r"  connect_bd_net -net (\S+) [^\n]*\[get_bd_pins %s\]" % re.escape(pin), text)[-1]


def add_player(s, t_off, offset, tp_ratio):
    P, G = "axis_qick2_player_v1_0", "axis_sg_b_v1_0"
    # the tProc word goes to the player, the player's word to the generator: translator 0
    # and register slice 4 go
    s = once(r"\[get_bd_intf_pins sg_translator_0/s_tproc_axis\]", "[get_bd_intf_pins %s/s_cmd_axis]" % P, s)
    s = once(r"  connect_bd_intf_net -intf_net sg_translator_0_m_gen_v6_axis [^\n]*\n", "", s)
    s = once(r"  connect_bd_intf_net -intf_net axis_register_slice_4_M_AXIS [^\n]*\n",
             "  connect_bd_intf_net -intf_net %s_m_wave_axis [get_bd_intf_pins %s/m_wave_axis] [get_bd_intf_pins %s/s1_axis]\n" % (P, P, G), s)
    for cell in ("sg_translator_0", "axis_register_slice_4"):
        s = once(r"  # Create instance: %s, and set properties\n  set %s \[ create_bd_cell [^\n]*\]\n(?:  set_property [^\n]*\$%s\n)?\n"
                 % (cell, cell, cell), "", s)
        s = re.sub(r" \[get_bd_pins %s/[^\]]+\]" % cell, "", s)
        s = re.sub(r"preplace (?:inst|netloc) %s[_ ][^\n]*\n" % cell, "", s)
        assert cell + "/" not in s and "$" + cell not in s, cell
    # the cell
    s = once(r"(  set %s \[ create_bd_cell -type module -reference axis_sg_b_v1 %s \]\n)" % (G, G),
             lambda m: m.group(1) + "  set %s [ create_bd_cell -type module -reference axis_qick2_player_v1 %s ]\n"
             "  set_property -dict [list CONFIG.T_OFF {%d} CONFIG.TIME_ZERO {1} CONFIG.CHIRP {0} CONFIG.TP_NUM {%d} CONFIG.TP_DEN {%d}] $%s\n"
             % (P, P, t_off, tp_ratio[0], tp_ratio[1], P), s)
    # clocks and resets: the generator's, the PS's, the tProc's time clock and time
    s = extend_net(s, net_of(s, "%s/aclk" % G), ["%s/aclk" % P])
    s = extend_net(s, net_of(s, "%s/aresetn" % G), ["%s/aresetn" % P])
    s = extend_net(s, net_of(s, "%s/t_clk" % G), ["%s/t_clk" % P])
    s = extend_net(s, "qick_processor_0_t_time_abs_o", ["%s/t_time_abs" % P])
    # AXI-Lite: one more ps8_0_axi_periph port
    m = re.search(r"set_property CONFIG\.NUM_MI \{(\d+)\} \$ps8_0_axi_periph\n", s); port = int(m.group(1))
    s = s.replace(m.group(0), "set_property CONFIG.NUM_MI {%d} $ps8_0_axi_periph\n" % (port + 1))
    k = s.rindex(marker)
    s = s[:k] + ("  connect_bd_intf_net -intf_net ps8_0_axi_periph_M%02d_AXI [get_bd_intf_pins %s/s_axi] "
                 "[get_bd_intf_pins ps8_0_axi_periph/M%02d_AXI]\n\n" % (port, P, port)) + s[k:]
    s = extend_net(s, "zynq_ultra_ps_e_0_pl_clk0", ["%s/s_axi_aclk" % P, "ps8_0_axi_periph/M%02d_ACLK" % port])
    s = extend_net(s, "rst_ps8_0_99M_peripheral_aresetn", ["%s/s_axi_aresetn" % P, "ps8_0_axi_periph/M%02d_ARESETN" % port])
    first_ex = next(l for l in s.split("\n") if l.strip().startswith("exclude_bd_addr_seg"))
    s = s.replace(first_ex, "  assign_bd_address -offset 0x%012X -range 0x00001000 -target_address_space "
                  "[get_bd_addr_spaces zynq_ultra_ps_e_0/Data] [get_bd_addr_segs %s/s_axi/reg0] -force\n" % (offset, P)
                  + first_ex, 1)
    return s


if opt["sg_b"]:
    s = add_sg_b(s, PLAYER_SOURCES if opt["player"] else ())
if opt["player"]:
    t_off = args.player_t_off if args.player_t_off is not None else PLAYER_T_OFF
    # generator clock (DAC tile 0) / tProc time clock, for tProc-time commands: stock clocks
    # 599.04 / 430.08 MHz = 39 / 28; integer plan 2 B / 1.5 B = 4 / 3
    tp_ratio = (4, 3) if opt["clocks"] == "integer" else (39, 28)
    opt["player_t_off"] = t_off
    opt["player_tp_ratio"] = list(tp_ratio)
    addr["axis_qick2_player_v1_0"] = top + 0x10000 * len(axi_slaves)
    s = add_player(s, t_off, addr["axis_qick2_player_v1_0"], tp_ratio)
    extra_xdc = (extra_xdc or "") + PLAYER_XDC

out = "bd_2024-1_%s.tcl" % variant
(here / out).write_text(s)
xdc = here / ("timing_%s.xdc" % variant)
if extra_xdc:
    xdc.write_text(extra_xdc)
elif xdc.exists():
    xdc.unlink()


def git(*a):
    try:
        return subprocess.run(["git", "-C", str(here)] + list(a), capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


commit = git("rev-parse", "HEAD")
status = git("status", "--porcelain", "--untracked-files=no", "--", str(here.parent.parent))
dirty = None if status is None else bool(status)
ident = json.dumps(dict(variant=variant, options=opt, source_commit=commit), sort_keys=True, separators=(",", ":"))
uid = int.from_bytes(hashlib.sha256(ident.encode()).digest()[:4], "big")
info = dict(variant=variant, options=opt, uid="0x%08X" % uid, uid_from=ident, board="ZCU216", stock_design=STOCK,
            source_commit=commit, source_dirty=dirty, date=datetime.date.today().isoformat(), vivado=VIVADO,
            buffers={str(i): buf_cfg[i] for i in range(N_BUFFERS)},
            registers={k: "0x%X" % v for k, v in addr.items()})
if opt["clocks"] == "integer":
    B = 245.76 * opt["int_n"] / 32
    info["clock_plan"] = dict(
        family="H3/2' (slab/notes/clock-plan.md, branch lab/clock-plan)", refclk_MHz=245.76, N=opt["int_n"], B_MHz=B,
        dac0_fs_MSps=32 * B, adc_fs_MSps=8 * B,
        dac_fs_MSps={str(t): m * B for t, m in sorted(opt["int_dac_mult"].items())},
        full_speed_gen_clock_MHz=2 * B, int_gen_clock_MHz=B, readout_clock_MHz=B,
        tproc_time_clock_MHz=1.5 * B, tproc_core_clock_MHz=B / 2,
        mmcm="clk_core fed by the readout clock: DIVCLK 1, MULT 4.5 (VCO %.2f MHz), CLKOUT0 /9 core, CLKOUT1 /3 time" % (4.5 * B),
        time_sync_period=opt["time_sync_period"])
if args.info:
    Path(args.info).write_text(json.dumps(info, indent=1, sort_keys=True) + "\n")
print("variant %s: wrote %s from %s%s" % (variant, out, STOCK, (" and " + args.info) if args.info else ""))
print("  options %s" % json.dumps(opt, sort_keys=True))
print("  UID 0x%08X (source %s%s)" % (uid, commit, ", uncommitted changes" if dirty else ""))
for i in range(N_BUFFERS):
    print("  %s%d: %s" % (buf, i, " ".join("%s %s" % kv for kv in sorted(buf_cfg[i].items()))))
if weighted:
    print("  weight DMA on axi_smc/S%02d_AXI" % smc_port)
print("  new registers: " + ", ".join("%s 0x%X" % kv for kv in addr.items()))
