#!/usr/bin/env bash
# Regression: readout chain of the lab image through the fixed-latency crossing (tb.sv header).
# Accumulated = mean of the decimated samples, I and Q separately, one configuration beat per word.
# Usage: run.sh WORK_DIR [FREQS_MHZ] [PH0DEG]       e.g. run.sh /tmp/rochain 6803.0,6803.5 0
#        STOCK=1 run.sh ...   the same with the stock crossing (upstream cdcsync.sv, no TGL_GAP)
#        FULL=1 run.sh ...    the library recipe's window (6 us, LEN 1843, shot 4301 t_clk); default 1.2 us
# On the lab machine the Vivado container sees only /home/slab, /opt/xilinx and /tmp: use a WORK_DIR there.
# Runtime: about 10 minutes per frequency with the short window on an idle machine (estimate); the DDS
# and FIR simulation models dominate.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
W="$(mkdir -p "$1" && cd "$1" && pwd)"
FREQS="${2:-6803.0}"
PH0="${3:-0}"
VSH="${VIVADO_SHELL:-/opt/xilinx/vivado-shell}"
PY="${PYTHON:-$REPO/.venv/bin/python}"   # needs numpy
F="$REPO/firmware"
if [ "${FULL:-0}" = 1 ]; then LEN=1843; SHOT=4301; else LEN=368; SHOT=1700; fi
NSHOT=2
mkdir -p "$W/src" "$W/wb" "$W/ip"
cp "$F"/ip/axis_dyn_readout_v1/src/{axis_dyn_readout_v1.v,readout_top.v,down_conversion_fir.v,down_conversion.v,ctrl_dyn_ro_v1.sv} \
   "$F"/ip/axis_dyn_readout_v1/src/fifo/{fifo.vhd,bram_simple_dp.vhd} \
   "$F"/ip/axis_cdcsync_v1/src/{cdcsync.sv,fifo_dc_fixlat.sv} "$F"/hdl/fifo_dc_axi_xpm.sv "$F"/hdl/fifo_xpm.sv \
   "$F"/ip/axis_tmux_v1/src/tmux.sv "$F"/ip/qick_sg_translator/src/sg_translator.v "$W/src/"
CDC_GAP="-generic_top TGL_GAP=2"
if [ "${STOCK:-0}" = 1 ]; then
    git -C "$REPO" show upstream/main:firmware/ip/axis_cdcsync_v1/src/cdcsync.sv > "$W/src/cdcsync.sv"
    sed 's/cdcsync #(.N(3), .B(168), .TGL_GAP(TGL_GAP)) r_cdc/cdcsync #(.N(3), .B(168)) r_cdc/' "$HERE/tb.sv" > "$W/tb.sv"
    CDC_GAP=""
else
    cp "$HERE/tb.sv" "$W/tb.sv"
fi
WB="$F/ip/axis_weighted_buffer/src"
cp "$WB"/*.v "$WB"/*.sv "$WB"/*.vhd "$WB"/fifo/*.vhd "$W/wb/"
# as in slab/sim/weighted_buffer/run.sh: zero-extend the weight start address for xsim's mixed-language ports
sed -i 's/\.DW_ADDR_REG(WGT_DW_ADDR_REG),/.DW_ADDR_REG({{(32-N_WGT){1'"'"'b0}}, WGT_DW_ADDR_REG}),   \/\/ sim only/' "$W/wb/avg_buffer.v"
grep -q "sim only" "$W/wb/avg_buffer.v" || { echo "avg_buffer.v changed: address patch not applied"; exit 1; }

# 1. simulation models of the DDS, the FIR and the DSP macro, from the IPs' own .xci. The FIR's .xci does
#    not upgrade cleanly to Vivado 2024.1 (its coefficient file path), so it is created afresh with the
#    .xci's user parameters and an absolute path to fir.coe.
if [ ! -f "$W/ip/done" ]; then
    cp "$F/ip/axis_dyn_readout_v1/src/dds_compiler_0/dds_compiler_0.xci" "$WB/dsp_macro_0/dsp_macro_0.xci" "$W/ip/"
    cp "$F/ip/axis_dyn_readout_v1/src/fir.coe" "$W/ip/"
    "$PY" - "$F/ip/axis_dyn_readout_v1/src/fir_compiler_0/fir_compiler_0.xci" "$W/ip/fir.coe" > "$W/ip/fir_props.tcl" <<'EOP'
import json, sys
p = json.load(open(sys.argv[1]))['ip_inst']['parameters']['component_parameters']
kv = ['CONFIG.%s {%s}' % (k, sys.argv[2] if k == 'Coefficient_File' else v[0]['value'])
      for k, v in p.items() if not k.startswith('C_') and k != 'Component_Name']
print('set_property -dict [list %s] [get_ips fir_compiler_0]' % ' '.join(kv))
EOP
    cat > "$W/ip/gen.tcl" <<'EOS'
create_project -force -part xczu49dr-ffvf1760-2-e ipgen ipgen
import_ip dds_compiler_0.xci
import_ip dsp_macro_0.xci
upgrade_ip [get_ips]
create_ip -name fir_compiler -vendor xilinx.com -library ip -version 7.2 -module_name fir_compiler_0
source fir_props.tcl
foreach p {C_S_DATA_TDATA_WIDTH C_M_DATA_TDATA_WIDTH C_LATENCY C_NUM_TAPS} { puts "FIRCFG $p = [get_property CONFIG.$p [get_ips fir_compiler_0]]" }
foreach x {dds_compiler_0 fir_compiler_0 dsp_macro_0} { generate_target simulation [get_ips $x] }
EOS
    "$VSH" bash -c "cd '$W/ip' && vivado -mode batch -nojournal -nolog -source gen.tcl > gen.log 2>&1" \
        || { grep -E "ERROR" "$W/ip/gen.log"; exit 1; }
    # the .xci's derived values: S 256, M 32, latency 67, 120 taps
    grep -q "FIRCFG C_S_DATA_TDATA_WIDTH = 256" "$W/ip/gen.log" && grep -q "FIRCFG C_LATENCY = 67" "$W/ip/gen.log" \
        || { grep FIRCFG "$W/ip/gen.log"; echo "FIR configuration differs from the .xci"; exit 1; }
    touch "$W/ip/done"
fi
G=ip/ipgen/ipgen.gen/sources_1/ip

# 2. compile
cat > "$W/compile.sh" <<EOS
set -e
cd "\$(dirname "\$0")"
cp $G/fir_compiler_0/fir_compiler_0.mif .
LIBS="-L dds_compiler_v6_0_25 -L fir_compiler_v7_2_22 -L dsp_macro_v1_0_6 -L xbip_dsp48_wrapper_v3_0_6 -L xbip_pipe_v3_0_9 -L xbip_utils_v3_0_13 -L axi_utils_v2_0_9 -L xbip_bram18k_v3_0_9 -L mult_gen_v12_0_21 -L xbip_dsp48_addsub_v3_0_9 -L xbip_dsp48_multadd_v3_0_9 -L xpm -L unisims_ver -L unisim"
xvhdl $G/dds_compiler_0/sim/dds_compiler_0.vhd $G/fir_compiler_0/sim/fir_compiler_0.vhd $G/dsp_macro_0/sim/dsp_macro_0.vhd > xvhdl_ip.log 2>&1 || { grep ERROR xvhdl_ip.log | head; exit 1; }
xvhdl --2008 wb/synchronizer_n.vhd wb/bram_dp.vhd wb/bram_simple_dp.vhd wb/fifo.vhd wb/fifo_axi.vhd \
    wb/rd2axi.vhd wb/data_writer.vhd wb/data_reader.vhd wb/axi_slv.vhd wb/matched_filter.vhd > xvhdl.log 2>&1 || { grep ERROR xvhdl.log | head; exit 1; }
xvlog -sv src/fifo_dc_axi_xpm.sv src/fifo_xpm.sv $([ "${STOCK:-0}" = 1 ] || echo src/fifo_dc_fixlat.sv) src/cdcsync.sv src/tmux.sv src/ctrl_dyn_ro_v1.sv \
    wb/avg.sv wb/buffer.sv wb/avg_top.v wb/buffer_top.v wb/avg_buffer.v wb/axis_weighted_buffer.v tb.sv > xvlog.log 2>&1 || { grep ERROR xvlog.log | head; exit 1; }
xvlog src/sg_translator.v src/axis_dyn_readout_v1.v src/readout_top.v src/down_conversion_fir.v src/down_conversion.v \
    "\$XILINX_VIVADO/data/verilog/src/glbl.v" > xvlog2.log 2>&1 || { grep ERROR xvlog2.log | head; exit 1; }
xelab --relax tb glbl \$LIBS $CDC_GAP -generic_top LEN=$LEN -generic_top SHOT=$SHOT -generic_top NSHOT=$NSHOT -generic_top DUMP=0 \
    -timescale 1ps/1ps -override_timeunit -override_timeprecision -s snap > xelab.log 2>&1 || { grep ERROR xelab.log | head; exit 1; }
EOS
nice "$VSH" bash "$W/compile.sh"

# 3. frequencies (the readout frequency register the library compiles for a generator-matched readout), run, check
"$PY" "$HERE/freqs.py" "$REPO/qick_lib" "$REPO/slab/board-tests/mock/soccfg_l2zc.json" "$FREQS" > "$W/freqs.txt"
rm -f "$W/out.txt"
nice "$VSH" bash -c "cd '$W' && xsim snap -R -testplusarg PH0DEG=$PH0 > sim.log 2>&1"
grep -E "^ERROR|Fatal" "$W/sim.log" && exit 1
"$PY" "$HERE/check.py" "$W" "$LEN" "$NSHOT"
