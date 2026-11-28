# Lab build recipe (2026-11-25 onwards): create the project, synthesise, implement with
# EarlyBlockPlacement / AggressiveExplore / post-route phys_opt, and write the bitstream
# with the firmware UID in USR_ACCESS.
#
#   python3 make_bd.py --variant V --info build.json      (in the git checkout)
#   vivado -mode batch -source build.tcl -tclargs V 0x<uid> [jobs]
#
# If the routed design misses timing, polish.tcl runs further passes on the checkpoint.
set variant [lindex $argv 0]
set uid [lindex $argv 1]
set jobs 32
if { $argc > 2 } { set jobs [lindex $argv 2] }
if { ![regexp {^0x[0-9A-Fa-f]{8}$} $uid] } { puts "BUILD usage: -tclargs <variant> 0x<8 hex digits> \[jobs\]"; exit 1 }

set argv [list $variant]
set argc 1
if {[catch {source ./proj.tcl} err]} { puts "CREATE_RESULT FAIL: $err"; exit 1 }
puts "CREATE_RESULT ok variant $variant FIFO_GUARD [get_property CONFIG.FIFO_GUARD [get_bd_cells qick_processor_0]] TIME_SYNC_PERIOD [get_property CONFIG.TIME_SYNC_PERIOD [get_bd_cells qick_processor_0]] PMEM_AW [get_property CONFIG.PMEM_AW [get_bd_cells qick_processor_0]]"

# the UID goes into the bitstream only: set just before write_bitstream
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
