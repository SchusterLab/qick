# Out-of-context implementation of qick2_player alone at 599.04 MHz.
#   vivado -mode batch -source ooc.tcl -tclargs WORKDIR [synth]   (synth: stop after synthesis)
#   (on the lab machine: through /opt/xilinx/vivado-shell, niced, WORKDIR holding qick2_player.sv)
set W [lindex $argv 0]
cd $W
set_param general.maxThreads 1
read_verilog -sv qick2_player.sv
synth_design -top qick2_player -part xczu49dr-ffvf1760-2-e -mode out_of_context
# The two clocks of the player: clk at 599.04 MHz and clk2 at half that rate, rising
# together at 0 (in the system both come from one MMCM, or clk2 from a BUFGCE_DIV by 2
# beside clk's BUFGCE, so Vivado derives the same relation). Vivado times every path
# between them at the tightest edge pair: one fast cycle (1.669 ns). Paths inside clk2
# get the full 3.338 ns: the slow control's two-cycle budget, with no multicycle list.
create_clock -name clk  -period 1.669 [get_ports clk]
create_clock -name clk2 -period 3.338 [get_ports clk2]
# inputs as if from registers next to the player (on clk); outputs are registered
set_input_delay -clock clk 0.2 [get_ports -filter {DIRECTION == IN && NAME != clk && NAME != clk2}]
report_timing_summary -file synth_timing.txt
report_utilization -file synth_util.txt
report_design_analysis -logic_level_distribution -file synth_levels.txt
report_timing -max_paths 300 -nworst 1 -unique_pins -file synth_paths.txt
report_timing -from [get_clocks clk2] -to [get_clocks clk] -max_paths 20 -file synth_ser.txt
report_timing -from [get_clocks clk] -to [get_clocks clk2] -max_paths 20 -file synth_in.txt
report_timing -from [get_clocks clk] -to [get_clocks clk] -max_paths 20 -file synth_fast.txt
write_checkpoint -force synth.dcp
if {[llength $argv] > 1 && [lindex $argv 1] eq "synth"} { exit }
opt_design
place_design
phys_opt_design
route_design
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_utilization -hierarchical -file util_hier.txt
report_ram_utilization -file ram.txt
report_timing -max_paths 30 -nworst 1 -unique_pins -file paths.txt
report_timing -from [get_clocks clk2] -to [get_clocks clk] -max_paths 20 -file ser.txt
report_timing -from [get_clocks clk] -to [get_clocks clk2] -max_paths 20 -file in.txt
report_timing -from [get_clocks clk] -to [get_clocks clk] -max_paths 20 -file fast.txt
report_timing -from [get_clocks clk2] -to [get_clocks clk2] -max_paths 20 -file slow.txt
report_design_analysis -logic_level_distribution -file levels.txt
report_design_analysis -timing -max_paths 30 -file paths_analysis.txt
write_checkpoint -force routed.dcp
