#!/usr/bin/env bash
# Today's generator control blocks with short pulses: ctrl_sg_v6 (axis_signal_gen_v6) and
# ctrl (axis_sg_int4_v2), each fed by a behavioural copy of fifo_xpm (FWFT + hold register).
# Run inside the Vivado container:  /opt/xilinx/vivado-shell bash slab/sim/qick2_generator/run_ctrl.sh WORKDIR
# Writes ctrl_v6.txt and ctrl_int4.txt: per cycle, en_o, gain_o (= pulse id) and mem_addr_o (= 100*id + offset).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../../../firmware/ip"
W="${1:?work dir}"; mkdir -p "$W"; cd "$W"
cp "$FW/axis_signal_gen_v6/src/ctrl_sg_v6.sv" "$FW/axis_sg_int4_v2/src/ctrl.sv" "$HERE/tb_ctrl.sv" .
xvlog -sv -d NDDS=16 -d CTRL=ctrl_sg_v6 -d 'LENS=lens[0]=3;lens[1]=2;lens[2]=2;lens[3]=2;lens[4]=4;lens[5]=2;lens[6]=1;lens[7]=3;lens[8]=3;' ctrl_sg_v6.sv tb_ctrl.sv > /dev/null
xelab -debug off tb -s v6 > /dev/null && xsim v6 -R | grep "^cyc" > ctrl_v6.txt
xvlog -sv -d NDDS=4 -d CTRL=ctrl -d 'LENS=lens[0]=3;lens[1]=4;lens[2]=3;lens[3]=3;lens[4]=2;lens[5]=3;lens[6]=3;lens[7]=3;lens[8]=3;' ctrl.sv tb_ctrl.sv > /dev/null
xelab -debug off tb -s i4 > /dev/null && xsim i4 -R | grep "^cyc" > ctrl_int4.txt
