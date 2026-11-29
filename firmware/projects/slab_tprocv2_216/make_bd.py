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

DEFAULTS = dict(buffers="weighted", n_buf={}, n_wgt={}, pmem_aw=12, time_sync_period=28, rfb_gate=True)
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
args = ap.parse_args()
if args.list:
    for name in VARIANTS:
        print("%-16s %s" % (name, json.dumps(variant_options(name), sort_keys=True)))
    raise SystemExit
variant = args.variant
opt = variant_options(variant)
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

out = "bd_2024-1_%s.tcl" % variant
(here / out).write_text(s)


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
