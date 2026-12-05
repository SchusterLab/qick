# Out-of-context implementation of q2_mtbl_top (one configuration).
#   vivado -mode batch -source ooc.tcl -tclargs WORKDIR PERIOD_NS NT NS N PIPE_IN PIPE_PH PIPE_DSP PIPE_OUT
#   (on the lab machine: through /opt/xilinx/vivado-shell, niced, under the shared lock; WORKDIR holds
#   the sources listed below, copied by run_ooc.sh)
set W   [lindex $argv 0]
set per [lindex $argv 1]
set NT  [lindex $argv 2]
set NS  [lindex $argv 3]
set N   [lindex $argv 4]
set PI  [lindex $argv 5]
set PP  [lindex $argv 6]
set PD  [lindex $argv 7]
set PO  [lindex $argv 8]
cd $W
set_param general.maxThreads 4
read_vhdl {synchronizer_n.vhd data_writer.vhd}
read_verilog -sv {cand_gen_pkg.sv cand_gen_core.sv q2_hb2x.sv q2_mtbl_top.sv fifo_xpm.sv fifo_dc_axi_xpm.sv}
set_property include_dirs [list $W] [current_fileset]
synth_design -top q2_mtbl_top -part xczu49dr-ffvf1760-2-e -mode out_of_context \
   -generic N=$N -generic NT=$NT -generic NS=$NS -generic TIME_ZERO=1 -generic TZ_FLAG=1 \
   -generic PIPE_IN=$PI -generic PIPE_PH=$PP -generic PIPE_DSP=$PD -generic PIPE_OUT=$PO
# aclk: the G clock; s0_axis_aclk (envelope and table writes) and t_clk asynchronous, as in the image
create_clock -name g -period $per [get_ports aclk]
create_clock -name axi -period 10.0 [get_ports s0_axis_aclk]
create_clock -name tc -period 3.72 [get_ports t_clk]
set_clock_groups -asynchronous -group g -group axi -group tc
set_max_delay -datapath_only -from [get_clocks axi] -to [get_clocks g] 5.0
set_max_delay -datapath_only -from [get_clocks tc] -to [get_clocks g] 3.0
set_input_delay -clock g 0.2 [get_ports -filter {DIRECTION == IN && NAME =~ "s1_axis*"}]
set_input_delay -clock g 0.2 [get_ports aresetn]
set_input_delay -clock axi 0.5 [get_ports -filter {DIRECTION == IN && (NAME =~ "s0_axis_t*" || NAME =~ "START*" || NAME =~ "WE*" || NAME == s0_axis_aresetn)}]
set_input_delay -clock tc 0.2 [get_ports -filter {DIRECTION == IN && NAME =~ "t_time*"}]
set_output_delay -clock g 0.2 [get_ports -filter {DIRECTION == OUT && NAME =~ "m_axis*"}]
set_output_delay -clock g 0.2 [get_ports s1_axis_tready_o]
set_output_delay -clock axi 0.5 [get_ports s0_axis_tready_o]
report_timing_summary -file synth_timing.txt
report_utilization -file synth_util.txt
write_checkpoint -force synth.dcp
opt_design
place_design -directive ExtraTimingOpt
report_timing_summary -file place_timing.txt
phys_opt_design -directive AggressiveExplore
route_design
phys_opt_design -directive AggressiveExplore
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_utilization -hierarchical -hierarchical_depth 3 -file util_hier.txt
report_timing -max_paths 30 -nworst 1 -unique_pins -file paths.txt
puts "OOC_DONE WNS=[get_property SLACK [get_timing_paths -max_paths 1 -setup]] WHS=[get_property SLACK [get_timing_paths -max_paths 1 -hold]]"
