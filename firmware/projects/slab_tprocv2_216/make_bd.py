#!/usr/bin/env python3
"""Generate this project's block design from the stock ZCU216 tProc v2 design.

Run from this directory:  python3 make_bd.py
Reads ../qick_tprocv2_216_standard/bd_2023-1.tcl and writes bd_2024-1.tcl.
Re-run it after an upstream sync changes the stock design, and review the diff.

Changes relative to stock:
1. Vivado 2024.1 (the version the lab can run).
2. All ten readout buffers are axis_weighted_buffer (integration weights),
   with as many weights as accumulated samples (2**N_AVG).
3. Weights are loaded through a new DMA and switch (axi_dma_wgt,
   axis_switch_wgt): the existing envelope switch has no free ports.
4. qick_processor has TIME_SYNC_PERIOD = 28, so time zero always falls on the
   same point of the 28-cycle pattern of the tProc, generator and readout clocks.

Option --sg-b (experimental, off by default): generator channel 0
(axis_signal_gen_v6_0, DAC tile 0) becomes axis_sg_b_v1_0, the QICK II candidate-B
generator (firmware/ip/axis_sg_b_v1, a module reference) with the same ports,
register map and wave word, plus the tProc time base (t_clk, t_time_abs) so its
sample counter can start at tProc time zero. See slab/notes/qick2-generator.md.

Option --player (experimental, needs --sg-b): the QICK II tone player
(firmware/ip/qick2_player_v1, axis_qick2_player_v1, a module reference) sits between
the tProc and channel 0: the tProc's wave port 0, after its clock crossing
(axis_cdcsync_v1_0/m0_axis), carries player commands into the player, and the
player's wave words go straight to axis_sg_b_v1_0/s1_axis (sg_translator_0 and
axis_register_slice_4 are removed: the player's time offset T_OFF assumes no
register slice). Its AXI-Lite port (tables, flags) is a new ps8_0_axi_periph port.
The tProc is not modified. See slab/notes/qick2-player-integration.md.
"""
import argparse
import re
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--sg-b", action="store_true", help="replace generator channel 0 with axis_sg_b_v1")
ap.add_argument("--player", action="store_true", help="the QICK II player in front of channel 0 (needs --sg-b)")
ap.add_argument("--player-t-off", type=int, default=None,
                help="the player's T_OFF (default: the value measured by slab/sim/qick2_player/integ_check.py)")
ap.add_argument("--out", default="bd_2024-1.tcl", help="output file (default bd_2024-1.tcl)")
args = ap.parse_args()

here = Path(__file__).resolve().parent
src = here.parent / "qick_tprocv2_216_standard" / "bd_2023-1.tcl"
s = src.read_text()
N_BUFFERS = 10
TIME_SYNC_PERIOD = 28

def once(pattern, repl, text, flags=0):
    new, n = re.subn(pattern, repl, text, count=1, flags=flags)
    if n != 1:
        raise SystemExit("pattern not found exactly once: %s" % pattern)
    return new

# 1. Vivado version
s = once(r"set scripts_vivado_version 2023\.1", "set scripts_vivado_version 2024.1", s)

# 2. weighted buffers in place of average buffers
assert len(re.findall(r"create_bd_cell -type ip -vlnv QICK:QICK:axis_avg_buffer:1\.2 axis_avg_buffer_\d+ ", s)) == N_BUFFERS
s = s.replace("QICK:QICK:axis_avg_buffer:1.2", "QICK:QICK:axis_weighted_buffer:1.3")
s = s.replace("axis_avg_buffer_", "axis_weighted_buffer_")
def add_wgt(m):
    return m.group(0) + "  set_property CONFIG.N_WGT {%s} $axis_weighted_buffer_%s\n" % (m.group(2), m.group(1))
# every buffer sets N_AVG in a set_property that ends with "$axis_weighted_buffer_<n>"
pat = re.compile(r"  set axis_weighted_buffer_(\d+) \[ create_bd_cell[^\n]*\n(?:(?!\n\n).)*?CONFIG\.N_AVG \{(\d+)\}(?:(?!\n\n).)*?\$axis_weighted_buffer_\1\n", re.S)
s, n = pat.subn(add_wgt, s)
assert n == N_BUFFERS, n

# 3. DMA and switch for loading weights
s = once(r"(  # Create instance: axi_dma_mr, and set properties\n)", r"""  # Create instance: axi_dma_wgt, and set properties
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


\1""" % N_BUFFERS, s)
m = re.search(r"set_property CONFIG\.NUM_SI \{(\d+)\} \$axi_smc\n", s); smc_port = int(m.group(1))
s = s.replace(m.group(0), "set_property CONFIG.NUM_SI {%d} $axi_smc\n" % (smc_port + 1))
m = re.search(r"set_property CONFIG\.NUM_MI \{(\d+)\} \$ps8_0_axi_periph\n", s); mi = int(m.group(1))
s = s.replace(m.group(0), "set_property CONFIG.NUM_MI {%d} $ps8_0_axi_periph\n" % (mi + 2))

intf = ["  connect_bd_intf_net -intf_net axi_dma_wgt_M_AXIS_MM2S [get_bd_intf_pins axi_dma_wgt/M_AXIS_MM2S] [get_bd_intf_pins axis_switch_wgt/S00_AXIS]",
        "  connect_bd_intf_net -intf_net axi_dma_wgt_M_AXI_MM2S [get_bd_intf_pins axi_dma_wgt/M_AXI_MM2S] [get_bd_intf_pins axi_smc/S%02d_AXI]" % smc_port,
        "  connect_bd_intf_net -intf_net ps8_0_axi_periph_M%02d_AXI [get_bd_intf_pins axi_dma_wgt/S_AXI_LITE] [get_bd_intf_pins ps8_0_axi_periph/M%02d_AXI]" % (mi, mi),
        "  connect_bd_intf_net -intf_net ps8_0_axi_periph_M%02d_AXI [get_bd_intf_pins axis_switch_wgt/S_AXI_CTRL] [get_bd_intf_pins ps8_0_axi_periph/M%02d_AXI]" % (mi + 1, mi + 1)]
for i in range(N_BUFFERS):
    intf.append("  connect_bd_intf_net -intf_net axis_switch_wgt_M%02d_AXIS [get_bd_intf_pins axis_switch_wgt/M%02d_AXIS] [get_bd_intf_pins axis_weighted_buffer_%d/s1_axis_weights]" % (i, i, i))
# the root design's connections are the last "Create port connections" block (the first is inside the ddr4 hierarchy)
marker = "  # Create port connections\n"
k = s.rindex(marker)
s = s[:k] + "\n".join(intf) + "\n\n" + s[k:]

def extend_net(text, net, pins):
    pat = re.compile(r"(  connect_bd_net -net %s [^\n]*)\n" % re.escape(net))
    add = " ".join("[get_bd_pins %s]" % p for p in pins)
    # the root design's net is the last one with this name (hierarchies define their own)
    m = list(pat.finditer(text))[-1]
    return text[:m.end(1)] + " " + add + text[m.end(1):]
s = extend_net(s, "zynq_ultra_ps_e_0_pl_clk0", ["axi_dma_wgt/s_axi_lite_aclk", "axi_dma_wgt/m_axi_mm2s_aclk", "axis_switch_wgt/aclk", "axis_switch_wgt/s_axi_ctrl_aclk",
                                               "ps8_0_axi_periph/M%02d_ACLK" % mi, "ps8_0_axi_periph/M%02d_ACLK" % (mi + 1)])
s = extend_net(s, "rst_ps8_0_99M_peripheral_aresetn", ["axi_dma_wgt/axi_resetn", "axis_switch_wgt/aresetn", "axis_switch_wgt/s_axi_ctrl_aresetn",
                                                      "ps8_0_axi_periph/M%02d_ARESETN" % mi, "ps8_0_axi_periph/M%02d_ARESETN" % (mi + 1)])

# addresses: copy every line that places axi_dma_gen's memory-side address space, and add two register blocks
dma_lines = [l for l in s.split("\n") if "axi_dma_gen/Data_MM2S" in l]
assert len(dma_lines) == 4, len(dma_lines)
used = [int(x, 16) for x in re.findall(r"assign_bd_address -offset (0x0004[0-9A-Fa-f]+) -range 0x[0-9A-Fa-f]+ -target_address_space \[get_bd_addr_spaces zynq_ultra_ps_e_0/Data\]", s)]
rng = {int(a, 16): int(b, 16) for a, b in re.findall(r"assign_bd_address -offset (0x0004[0-9A-Fa-f]+) -range (0x[0-9A-Fa-f]+) -target_address_space \[get_bd_addr_spaces zynq_ultra_ps_e_0/Data\]", s)}
top = max(a + r for a, r in rng.items())
top = (top + 0xFFFF) & ~0xFFFF
new_addr = ["  assign_bd_address -offset 0x%012X -range 0x00010000 -target_address_space [get_bd_addr_spaces zynq_ultra_ps_e_0/Data] [get_bd_addr_segs axi_dma_wgt/S_AXI_LITE/Reg] -force" % top,
            "  assign_bd_address -offset 0x%012X -range 0x00010000 -target_address_space [get_bd_addr_spaces zynq_ultra_ps_e_0/Data] [get_bd_addr_segs axis_switch_wgt/S_AXI_CTRL/Reg] -force" % (top + 0x10000)]
assign = [l.replace("axi_dma_gen", "axi_dma_wgt") for l in dma_lines if "assign_bd_address" in l] + new_addr
exclude = [l.replace("axi_dma_gen", "axi_dma_wgt") for l in dma_lines if "exclude_bd_addr_seg" in l]
first_ex = next(l for l in s.split("\n") if l.strip().startswith("exclude_bd_addr_seg"))
s = s.replace(first_ex, "\n".join(assign) + "\n" + first_ex, 1)
last_ex = [l for l in s.split("\n") if l.strip().startswith("exclude_bd_addr_seg")][-1]
s = s.replace(last_ex, last_ex + "\n" + "\n".join(exclude), 1)

# 4. tProc time reset aligned to the common period of the clocks
s = once(r"(    CONFIG\.OUT_TRIG_QTY \{\d+\} \\\n)", r"\1    CONFIG.TIME_SYNC_PERIOD {%d} \\\n" % TIME_SYNC_PERIOD, s)

# 5. optional: candidate-B generator on channel 0
SG_B_SOURCES = ["ip/axis_sg_b_v1/src/axis_sg_b_v1.v", "ip/axis_sg_b_v1/src/sg_b_top.sv",
                "ip/axis_sg_b_v1/src/cand_gen_core.sv", "ip/axis_sg_b_v1/src/cand_gen_pkg.sv",
                "ip/axis_signal_gen_v6/src/axi_slv_sg_v6.vhd", "ip/axis_signal_gen_v6/src/data_writer.vhd",
                "ip/axis_signal_gen_v6/src/synchronizer_n.vhd", "hdl/fifo_xpm.sv", "hdl/bram_dp_xpm.sv"]
PLAYER_SOURCES = ["ip/qick2_player_v1/src/axis_qick2_player_v1.v", "ip/qick2_player_v1/src/qick2_player_axi.sv",
                  "ip/qick2_player_v1/src/qick2_player.sv"]
# P_OUT + 1 + the issue delay of this tree's axis_sg_b_v1, measured by
# slab/sim/qick2_player/integ_check.py (15 + 1 + 4); re-measure when the generator changes
PLAYER_T_OFF = 20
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
    net = re.search(r"  connect_bd_net -net (\S+) [^\n]*\[get_bd_pins qick_processor_0/t_clk_i\]", s).group(1)
    s = extend_net(s, net, ["%s/t_clk" % new])
    assert "qick_processor_0/t_time_abs_o" not in s
    k = s.rindex(marker) + len(marker)
    s = s[:k] + "  connect_bd_net -net qick_processor_0_t_time_abs_o [get_bd_pins qick_processor_0/t_time_abs_o] [get_bd_pins %s/t_time_abs]\n" % new + s[k:]
    return s
def net_of(text, pin):
    return re.findall(r"  connect_bd_net -net (\S+) [^\n]*\[get_bd_pins %s\]" % re.escape(pin), text)[-1]

def add_player(s, t_off):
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
             "  set_property -dict [list CONFIG.T_OFF {%d} CONFIG.TIME_ZERO {1} CONFIG.CHIRP {0}] $%s\n" % (P, P, t_off, P), s)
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
                  "[get_bd_addr_spaces zynq_ultra_ps_e_0/Data] [get_bd_addr_segs %s/s_axi/reg0] -force\n" % (top + 0x20000, P)
                  + first_ex, 1)
    return s

if args.player and not args.sg_b:
    raise SystemExit("--player needs --sg-b")
if args.sg_b:
    s = add_sg_b(s, PLAYER_SOURCES if args.player else ())
if args.player:
    t_off = args.player_t_off if args.player_t_off is not None else PLAYER_T_OFF
    if t_off is None:
        raise SystemExit("--player: give --player-t-off (integ_check.py measures it)")
    s = add_player(s, t_off)

(here / args.out).write_text(s)
print("wrote %s%s%s: %d weighted buffers, DMA on axi_smc/S%02d_AXI, registers at 0x%X and 0x%X" % (args.out, " (channel 0: axis_sg_b_v1)" if args.sg_b else "",
                                                     " (player at 0x%X)" % (top + 0x20000) if args.player else "", N_BUFFERS, smc_port, top, top + 0x10000))
