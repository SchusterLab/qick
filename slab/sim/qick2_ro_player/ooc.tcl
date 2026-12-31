# rop_ooc.sv out of context (run.py ooc): vivado -mode batch -source ooc.tcl -tclargs MODE, in the work directory
set mode [lindex $argv 0]
set_param general.maxThreads 4
read_verilog -sv [glob *.sv]
synth_design -top rop_ooc -part xczu49dr-ffvf1760-2-e -mode out_of_context -generic MODE=$mode {*}[expr {$mode > 1 ? {-verilog_define PP=1} : {}}]
create_clock -name a -period 10.0 [get_ports aclk]
create_clock -name g -period 1.808 [get_ports gclk]
create_clock -name r -period 3.616 [get_ports rclk]
set_property HD.CLK_SRC BUFGCE_X0Y50 [get_ports gclk]
set_property HD.CLK_SRC BUFGCE_X0Y51 [get_ports rclk]
set_clock_groups -asynchronous -group a -group {g r}
# as in q2cfg's constraints: what crosses between G and R is held for two G cycles
set to_g [get_cells -hier -filter {NAME =~ *_r2g_reg* && IS_SEQUENTIAL}]
set_multicycle_path 2 -setup -end -from [get_clocks r] -to $to_g
set_multicycle_path 1 -hold -end -from [get_clocks r] -to $to_g
foreach n {*tg2_reg* *u_ro*/g_w_reg* *p_w_r2_reg*} {
   set f [get_cells -hier -quiet -filter "NAME =~ $n && IS_SEQUENTIAL"]
   if {[llength $f]} { set_multicycle_path 2 -setup -start -from $f -to [get_clocks r]; set_multicycle_path 1 -hold -start -from $f -to [get_clocks r] } }
opt_design
place_design
phys_opt_design -directive AggressiveExplore
route_design
report_utilization -hierarchical -hierarchical_depth 3 -file util_hier.txt
report_timing_summary -file timing.txt
foreach {a b} {g g r r g r r g} {
   set p [get_timing_paths -quiet -from [get_clocks $a] -to [get_clocks $b]]
   if {[llength $p]} { puts "RES mode=$mode $a to $b WNS [get_property SLACK $p] from [get_property STARTPOINT_PIN $p] to [get_property ENDPOINT_PIN $p]" } }
