# Out-of-context implementation of qick2_player_axi (the player with its wrapper: AXI-Lite,
# command path with the tProc-time conversion, wave words) at 599.04 MHz.
#   vivado -mode batch -source ooc_axi.tcl -tclargs WORKDIR [synth|full] [NAME=VALUE ...]
#   (WORKDIR holding qick2_player.sv and qick2_player_axi.sv; NAME=VALUE: generics)
# Clocks as in the ZCU216 standard design, asynchronous to each other (the project declares
# them so): aclk 599.04 MHz (DAC tile 0), t_clk 430.08 MHz (tProc time), s_axi_aclk 100 MHz.
set W [lindex $argv 0]
cd $W
set_param general.maxThreads 4
read_verilog -sv qick2_player.sv qick2_player_axi.sv
set gen {}
foreach g [lrange $argv 2 end] { lappend gen -generic $g }
synth_design -top qick2_player_axi -part xczu49dr-ffvf1760-2-e -mode out_of_context {*}$gen
create_clock -name aclk -period 1.669 [get_ports aclk]
create_clock -name t_clk -period 2.325 [get_ports t_clk]
create_clock -name s_axi_aclk -period 10.0 [get_ports s_axi_aclk]
set_clock_groups -asynchronous -group aclk -group t_clk -group s_axi_aclk
set_input_delay -clock aclk 0.2 [get_ports {s_cmd_axis_* m_wave_axis_tready aresetn}]
set_input_delay -clock t_clk 0.2 [get_ports t_time_abs*]
set_input_delay -clock s_axi_aclk 1.0 [get_ports {s_axi_a* s_axi_w* s_axi_b* s_axi_r*} -filter {DIRECTION == IN && NAME != s_axi_aclk}]
report_timing_summary -file synth_timing.txt
report_utilization -file synth_util.txt
write_checkpoint -force synth.dcp
if {[llength $argv] > 1 && [lindex $argv 1] eq "synth"} { exit }
opt_design
place_design
report_timing_summary -file place_timing.txt
phys_opt_design -directive AggressiveExplore
report_timing_summary -file physopt_timing.txt
route_design
phys_opt_design -directive AggressiveExplore
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_utilization -hierarchical -file util_hier.txt
report_timing -max_paths 40 -nworst 1 -unique_pins -file paths.txt
report_timing -max_paths 20 -nworst 1 -unique_pins -to [get_cells -hierarchical -filter {NAME =~ player/* && IS_SEQUENTIAL}] -file paths_player.txt
report_timing -max_paths 20 -nworst 1 -unique_pins -to [get_cells -hierarchical -filter {NAME =~ tconv/* && IS_SEQUENTIAL}] -file paths_tconv.txt
report_cdc -details -file cdc.txt
report_design_analysis -logic_level_distribution -file levels.txt
write_checkpoint -force routed.dcp
