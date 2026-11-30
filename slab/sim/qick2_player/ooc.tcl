# Out-of-context implementation of qick2_player alone at 599.04 MHz.
#   vivado -mode batch -source ooc.tcl -tclargs WORKDIR [synth|full] [NAME=VALUE ...]
#   (synth: stop after synthesis; NAME=VALUE: generics, e.g. CHIRP=0)
#   (on the lab machine: through /opt/xilinx/vivado-shell, niced, WORKDIR holding qick2_player.sv)
set W [lindex $argv 0]
cd $W
set_param general.maxThreads 1
read_verilog -sv qick2_player.sv
set gen {}
foreach g [lrange $argv 2 end] { lappend gen -generic $g }
synth_design -top qick2_player -part xczu49dr-ffvf1760-2-e -mode out_of_context {*}$gen
# One clock: the generator clock, 599.04 MHz. Inputs as if from registers next to the
# player; outputs are registered.
create_clock -name clk -period 1.669 [get_ports clk]
set_input_delay -clock clk 0.2 [get_ports -filter {DIRECTION == IN && NAME != clk}]
report_timing_summary -file synth_timing.txt
report_utilization -file synth_util.txt
report_design_analysis -logic_level_distribution -file synth_levels.txt
report_timing -max_paths 300 -nworst 1 -unique_pins -file synth_paths.txt
write_checkpoint -force synth.dcp
if {[llength $argv] > 1 && [lindex $argv 1] eq "synth"} { exit }
opt_design
place_design
report_timing_summary -file place_timing.txt
# physical optimisation with replication of high-fanout drivers (and the other passes
# of the aggressive directive), then once more after routing
phys_opt_design -directive AggressiveExplore
report_timing_summary -file physopt_timing.txt
route_design
phys_opt_design -directive AggressiveExplore
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_utilization -hierarchical -file util_hier.txt
report_ram_utilization -file ram.txt
report_timing -max_paths 30 -nworst 1 -unique_pins -file paths.txt
report_design_analysis -logic_level_distribution -file levels.txt
report_design_analysis -timing -max_paths 30 -file paths_analysis.txt
write_checkpoint -force routed.dcp
