# vivado -mode batch -source build.tcl -tclargs 0x<UID> [jobs]
# Writes q2_ddr_bench.bit / .hwh and reports beside this script. Run through build.sh.
set here [file normalize [file dirname [info script]]]
set uid [lindex $argv 0]
set jobs 8
if { $argc > 1 } { set jobs [lindex $argv 1] }
set n q2_ddr_bench
set t0 [clock seconds]
proc stamp {what} { global t0; puts "STAMP $what [expr {[clock seconds] - $t0}] s" }
set_param general.maxThreads [expr {min($jobs, 8)}]
create_project ddrb $here/proj -part xczu49dr-ffvf1760-2-e -force
set_property board_part xilinx.com:zcu216:part0:2.0 [current_project]
set_property target_language Verilog [current_project]
add_files -norecurse [glob $here/hdl/*]
foreach f [get_files *.sv] { set_property file_type SystemVerilog $f }
set_property file_type {Verilog Header} [get_files *.svh]
add_files -fileset constrs_1 -norecurse $here/ddrb.xdc
set_property used_in_synthesis false [get_files ddrb.xdc]
update_compile_order -fileset sources_1
source $here/shell.tcl
generate_target all [get_files ddrb.bd]
make_wrapper -files [get_files ddrb.bd] -top -import -force
set_property top ddrb_wrapper [get_filesets sources_1]
update_compile_order -fileset sources_1
stamp shell
puts "SHELL narrow bursts: generator [get_property CONFIG.SUPPORTS_NARROW_BURST [get_bd_intf_pins ddrb_0/m_axi]], controller [get_property CONFIG.C0.DDR4_AxiNarrowBurst [get_bd_cells ddr4_0]]"
if { [get_property CONFIG.C0.DDR4_AxiNarrowBurst [get_bd_cells ddr4_0]] ne "false" } { puts "BUILD_RESULT controller differs from the stock one"; exit 1 }
# UID in USR_ACCESS; unused pins left floating, as the lab images leave the RF-board lines until
# software opens their gate (the default would pull them down)
set fp [open $here/bitopts.tcl w]
puts $fp "set_property BITSTREAM.CONFIG.USR_ACCESS $uid \[current_design\]"
puts $fp "set_property BITSTREAM.CONFIG.UNUSEDPIN PULLNONE \[current_design\]"
close $fp
set impl [get_runs impl_1]
set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE Explore $impl
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE Explore $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.WRITE_BITSTREAM.TCL.PRE $here/bitopts.tcl $impl
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
stamp synth
if { [get_property PROGRESS [get_runs synth_1]] ne "100%" } { puts "BUILD_RESULT synth failed"; exit 1 }
launch_runs impl_1 -to_step write_bitstream -jobs $jobs
wait_on_run impl_1
stamp impl
puts "BUILD_STATUS [get_property STATUS $impl]"
open_run impl_1
report_timing_summary -max_paths 20 -report_unconstrained -file $here/timing_summary.rpt
report_bus_skew -file $here/bus_skew.rpt
report_clock_interaction -file $here/clock_interaction.rpt
report_utilization -file $here/utilization.rpt
report_utilization -hierarchical -hierarchical_depth 4 -file $here/utilization_hier.rpt
report_route_status -file $here/route_status.rpt
report_cdc -details -file $here/cdc.rpt
report_io -file $here/io.rpt
report_drc -file $here/drc.rpt
set wns [get_property SLACK [get_timing_paths -max_paths 1 -setup]]
set whs [get_property SLACK [get_timing_paths -max_paths 1 -hold]]
puts "BUILD_TIMING WNS=$wns WHS=$whs [expr {$wns >= 0 && $whs >= 0 ? "met" : "NOT_MET"}]"
file copy -force [glob $here/proj/ddrb.runs/impl_1/*.bit] $here/$n.bit
file copy -force [glob $here/proj/ddrb.gen/sources_1/bd/ddrb/hw_handoff/ddrb.hwh] $here/$n.hwh
stamp done
puts "BUILD_RESULT ok"
