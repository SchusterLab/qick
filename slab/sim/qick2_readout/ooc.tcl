# Out-of-context implementation of qick2_readout (one configuration).
#   vivado -mode batch -source ooc.tcl -tclargs WORKDIR PERIOD_NS K L CPLX W [synth]
#   (on the lab machine: through /opt/xilinx/vivado-shell, niced, WORKDIR holding the
#   three .sv files of firmware/ip/qick2_readout_v1/src; synth: stop after synthesis)
set W     [lindex $argv 0]
set per   [lindex $argv 1]
set K     [lindex $argv 2]
set L     [lindex $argv 3]
set CPLX  [lindex $argv 4]
set WGT   [lindex $argv 5]
cd $W
set_param general.maxThreads 1
read_verilog -sv {qick2_ro_pkg.sv qick2_ro_tone.sv qick2_readout.sv}
synth_design -top qick2_readout -part xczu49dr-ffvf1760-2-e -mode out_of_context \
   -generic K=$K -generic L=$L -generic CPLX=$CPLX -generic W=$WGT
# One clock: the ADC fabric clock. Inputs as if from registers next to the block.
create_clock -name clk -period $per [get_ports clk]
set_input_delay -clock clk 0.2 [get_ports -filter {DIRECTION == IN && NAME != clk}]
set_output_delay -clock clk 0.2 [get_ports -filter {DIRECTION == OUT}]
report_timing_summary -file synth_timing.txt
report_utilization -file synth_util.txt
report_utilization -hierarchical -hierarchical_depth 4 -file synth_util_hier.txt
report_design_analysis -logic_level_distribution -file synth_levels.txt
report_timing -max_paths 100 -nworst 1 -unique_pins -file synth_paths.txt
write_checkpoint -force synth.dcp
if {[llength $argv] > 6 && [lindex $argv 6] eq "synth"} { exit }
opt_design
place_design
report_timing_summary -file place_timing.txt
phys_opt_design -directive AggressiveExplore
report_timing_summary -file physopt_timing.txt
route_design
phys_opt_design -directive AggressiveExplore
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_utilization -hierarchical -hierarchical_depth 4 -file util_hier.txt
report_ram_utilization -file ram.txt
report_timing -max_paths 30 -nworst 1 -unique_pins -file paths.txt
report_design_analysis -logic_level_distribution -file levels.txt
write_checkpoint -force routed.dcp
