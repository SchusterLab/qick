# Line 1 build (slab/line1/prep.py writes this beside proj_2024.tcl). Same recipe as the lab images:
# EarlyBlockPlacement / AggressiveExplore / post-route phys_opt; UID in USR_ACCESS.
#   vivado -mode batch -source build.tcl -tclargs 0x<uid> [jobs]
set uid [lindex $argv 0]
set jobs 16
if { $argc > 1 } { set jobs [lindex $argv 1] }
if { ![regexp {^0x[0-9A-Fa-f]{8}$} $uid] } { puts "BUILD usage: -tclargs 0x<8 hex digits> \[jobs\]"; exit 1 }
set argv [list]
set argc 0
if {[catch {source ./proj_2024.tcl} err]} { puts "CREATE_RESULT FAIL: $err"; exit 1 }
set stage [get_bd_cells -quiet dac_zc_0]
puts "CREATE_RESULT ok line 1 tProc [get_property VLNV [get_bd_cells qick_processor_0]] stage [expr {$stage eq "" ? "none" : [get_property VLNV $stage]}]"
set fp [open usr_access.tcl w]
puts $fp "set_property BITSTREAM.CONFIG.USR_ACCESS $uid \[current_design\]"
close $fp
set impl [get_runs impl_1]
set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE EarlyBlockPlacement $impl
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
set_property STEPS.WRITE_BITSTREAM.TCL.PRE [file normalize usr_access.tcl] $impl
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
puts "SYNTH_STATUS [get_property STATUS [get_runs synth_1]]"
launch_runs impl_1 -to_step write_bitstream -jobs 8
wait_on_run impl_1
puts "BUILD_STATUS [get_property STATUS $impl] WNS=[get_property STATS.WNS $impl] TNS=[get_property STATS.TNS $impl] WHS=[get_property STATS.WHS $impl]"
