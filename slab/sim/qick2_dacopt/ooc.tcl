# Out-of-context implementation of one sum stage with / without the output options.
#   vivado -mode batch -source ooc.tcl -tclargs WORKDIR PERIOD_NS K OPT
set W [lindex $argv 0]; set per [lindex $argv 1]; set K [lindex $argv 2]; set OPT [lindex $argv 3]
cd $W
set_param general.maxThreads 4
read_verilog -sv {q2_dacopt.sv q2_sum.sv ooc_top.sv}
synth_design -top ooc_dacopt -part xczu49dr-ffvf1760-2-e -mode out_of_context -generic K=$K -generic OPT=$OPT
create_clock -name g -period $per [get_ports gclk]
create_clock -name axi -period 10.0 [get_ports aclk]
set_clock_groups -asynchronous -group g -group axi
set_max_delay -datapath_only -from [get_clocks axi] -to [get_clocks g] 5.0
set_max_delay -datapath_only -from [get_clocks g] -to [get_clocks axi] 10.0
set_input_delay -clock g 0.2 [get_ports din*]
set_output_delay -clock g 0.2 [get_ports {dout* clip}]
set_input_delay -clock axi 0.5 [get_ports -filter {DIRECTION == IN && NAME =~ "s_*"}]
set_input_delay -clock axi 0.5 [get_ports aresetn]
set_output_delay -clock axi 0.5 [get_ports -filter {DIRECTION == OUT && NAME =~ "s_*"}]
report_utilization -file synth_util.txt
opt_design
place_design -directive ExtraTimingOpt
phys_opt_design -directive AggressiveExplore
route_design
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_timing -max_paths 20 -nworst 1 -unique_pins -file paths.txt
puts "OOC_DONE WNS=[get_property SLACK [get_timing_paths -max_paths 1 -setup]] WHS=[get_property SLACK [get_timing_paths -max_paths 1 -hold]]"
