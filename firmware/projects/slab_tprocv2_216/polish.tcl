# Further timing passes on a routed checkpoint (NOTEBOOK 2026-11-25/27): each
# place_design -post_place_opt round is a new draw, so run up to <rounds> of them.
#
#   vivado -mode batch -source polish.tcl -tclargs <routed.dcp> <outdir> 0x<uid> [rounds]
set dcp [lindex $argv 0]
set out [lindex $argv 1]
set uid [lindex $argv 2]
set rounds 3
if { $argc > 3 } { set rounds [lindex $argv 3] }
file mkdir $out
open_checkpoint $dcp
proc wns {} { return [get_property SLACK [get_timing_paths -max_paths 1 -setup]] }
proc whs {} { return [get_property SLACK [get_timing_paths -max_paths 1 -hold]] }
puts "POLISH start WNS=[wns] WHS=[whs]"
if {[wns] < 0} { phys_opt_design -directive AggressiveExplore; puts "POLISH physopt WNS=[wns] WHS=[whs]" }
for {set i 0} {$i < $rounds && ([wns] < 0 || [whs] < 0)} {incr i} {
  write_checkpoint -force $out/before_round$i.dcp
  place_design -post_place_opt
  phys_opt_design -directive AggressiveExplore
  route_design -directive AggressiveExplore -tns_cleanup
  phys_opt_design -directive AggressiveExplore
  puts "POLISH round$i WNS=[wns] WHS=[whs]"
}
write_checkpoint -force $out/routed.dcp
report_timing_summary -file $out/timing_summary.rpt
report_utilization -file $out/utilization.rpt
report_route_status -file $out/route_status.rpt
if {[wns] >= 0 && [whs] >= 0} {
  set_property BITSTREAM.CONFIG.USR_ACCESS $uid [current_design]
  write_bitstream -force $out/polished.bit
  puts "POLISH_RESULT met WNS=[wns] WHS=[whs]"
} else { puts "POLISH_RESULT not_met WNS=[wns] WHS=[whs]" }
