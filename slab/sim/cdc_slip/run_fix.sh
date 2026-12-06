#!/bin/bash
# B29 before/after bench. Run inside the Vivado 2024.1 environment, from the repository:
#   /opt/xilinx/vivado-shell bash -c "slab/sim/cdc_slip/run_fix.sh WORKDIR MODEL [RO] [D] [DLY0 DLYN [DLYT]]"
#   MODEL  xpm    stock crossing, real xpm_fifo_async (firmware/hdl/fifo_dc_axi_xpm.sv); no route skew in RTL
#          skew   stock crossing, fifo_skew_model.sv: Gray bit 0 reaches its synchroniser after DLY0 fs,
#                 the other bits after DLYN fs (defaults 200000 and 700000: 0.5 ns of skew)
#          fixlat the crossing as fixed in this tree (fifo_dc_fixlat, TGL_GAP 2 with RO), with delays
#                 DLY0 / DLYN on the Gray bits and DLYT on the toggle
#   RO     read clock 307.2 MHz (readout configuration path) instead of 599.04 MHz (generators)
#   (EXTRA="-testplusarg dummy" in the environment: block 1 with the stock-image workaround)
#   D      axis_cdcsync_det release delay in read clocks (make_bd.py uses 9 for generators, 6 for readouts)
# Then: python3 slab/sim/cdc_slip/check.py WORKDIR/out.txt [--ro]
# 28 phases of the read clock against the write clock, one simulation each.
set -e
W=$1; M=$2; RO=$3; DD=${4:-9}
[ -n "$5" ] && EXTRA="$EXTRA -testplusarg dly0=$5 -testplusarg dlyn=$6"
[ -n "$7" ] && EXTRA="$EXTRA -testplusarg dlyt=$7"
S=$(cd "$(dirname "$0")/../../.." && pwd)
mkdir -p $W; cd $W; rm -f out.txt
DEF="--define DD=$DD"; [ "$RO" = "RO" ] && DEF="$DEF --define RO"
python3 $S/slab/sim/cdc_slip/prep.py $S $W
XPM="$S/slab/sim/cdc_slip/ts.svh $S/firmware/hdl/fifo_dc_axi_xpm.sv"
case $M in
  skew)   DUT="$S/slab/sim/cdc_slip/fifo_skew_model.sv cdcsync_stock.sv" ;;
  fixlat) DUT="fixlat_delays.sv cdcsync_fixed.sv"; DEF="$DEF --define FIXED" ;;
  *)      DUT="cdcsync_stock.sv" ;;
esac
# axis_cdcsync_det (new column) always uses the real XPM FIFO, unless the skew model takes its name
[ "$M" = "skew" ] && XPM=""
xvlog -sv $DEF $S/slab/sim/cdc_slip/ts.svh $XPM $DUT \
   $S/firmware/projects/slab_tprocv2_216/hdl/axis_cdcsync_det.v $S/slab/sim/cdc_slip/tb_cdc_fix.sv > xvlog.log
xvlog $XILINX_VIVADO/data/verilog/src/glbl.v >> xvlog.log
xelab -L xpm -debug off tb_cdc_fix glbl -s snap > xelab.log
if [ "$RO" = "RO" ]; then TRF=3255252; else TRF=1669360; fi
for k in $(seq 0 27); do
  ph=$(( k * TRF / 28 ))
  xsim snap -R -testplusarg phase=$ph $EXTRA 2>&1 | grep -E "^(R|L) " >> out.txt || true
done
echo done
