# Synthesis, placement and routing of pads_top.sv:
#   vivado -mode batch -source pads.tcl -tclargs WORKDIR [iob] [NAME=VALUE ...]
# WORKDIR holds the sources. iob: the output registers in the I/O blocks instead of the fabric (pulse.txt: not allowed at this clock). G 552.96 MHz (N = 36).
set W [lindex $argv 0]
cd $W
set iob [expr {[lsearch $argv iob] >= 0}]
set_param general.maxThreads 4
read_verilog -sv [glob *.sv]
set gen {}
foreach g [lsearch -all -inline $argv *=*] { lappend gen -generic $g }
synth_design -top pads_top -part xczu49dr-ffvf1760-2-e {*}$gen
set P 1.808
create_clock -name g -period $P [get_ports clk_p]
set clk_g [get_clocks g]
set clk_axi [get_clocks -of_objects [get_pins u_ba/O]]
set_max_delay -datapath_only -from $clk_axi -to $clk_g 5.0
set_max_delay -datapath_only -from $clk_g -to $clk_axi 10.0
set_property -dict {PACKAGE_PIN E10 IOSTANDARD LVDS_25} [get_ports clk_p]
set_property IOSTANDARD LVDS_25 [get_ports clk_n]
set_property -dict {PACKAGE_PIN L17 IOSTANDARD LVCMOS18} [get_ports din]
set_property -dict {PACKAGE_PIN M17 IOSTANDARD LVCMOS18} [get_ports dout]
foreach k {0 1 2 3 4 5 6 7} pin {G15 G16 H14 H15 G13 H13 J13 J14} {
   set_property -dict [list PACKAGE_PIN $pin IOSTANDARD LVCMOS18 SLEW FAST DRIVE 12] [get_ports pmod[$k]] }
set_false_path -from [get_ports din]
set_false_path -to [get_ports dout]
set_max_delay -datapath_only -from [get_cells -hier -filter {NAME =~ *u_dig*/pin_q_reg* && IS_SEQUENTIAL}] -to [get_ports pmod*] 6.0
if {$iob} { set_property IOB TRUE [get_cells -hier -filter {NAME =~ *u_dig*/pin_q_reg*}] }
opt_design
place_design
phys_opt_design -directive AggressiveExplore
route_design
phys_opt_design -directive AggressiveExplore
report_timing_summary -file timing.txt
report_timing -to [get_ports pmod*] -max_paths 8 -nworst 1 -file pads.txt
report_pulse_width -all_violators -file pulse.txt
report_utilization -hierarchical -file util_hier.txt
puts "RES iob=$iob WNS=[get_property SLACK [get_timing_paths -from $clk_g -to $clk_g]] WHS=[get_property SLACK [get_timing_paths -hold -from $clk_g -to $clk_g]]"
foreach p [get_timing_paths -to [get_ports pmod*] -max_paths 8 -nworst 1] { puts "RES pad [get_property ENDPOINT_PIN $p] delay [get_property DATAPATH_DELAY $p] slack [get_property SLACK $p]" }
foreach p [get_timing_paths -to [get_ports pmod*] -max_paths 8 -nworst 1 -delay_type min] { puts "RES padmin [get_property ENDPOINT_PIN $p] delay [get_property DATAPATH_DELAY $p]" }
foreach c [get_cells -hier -filter {NAME =~ *u_dig*/pin_q_reg*}] { puts "RES loc $c [get_property LOC $c] [get_property BEL $c]" }
