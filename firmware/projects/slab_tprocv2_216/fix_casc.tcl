# Repair DRC CASC-31 on a routed checkpoint: a RAMB36 depth cascade whose two
# halves sit on either side of a clock-region boundary (seen once at 96 % block
# RAM, NOTEBOOK 2026-11-28). Each offending pair is moved to the nearest free pair
# of vertically adjacent RAMB36 sites inside one clock region, then the design is
# re-routed incrementally. Writes routed.dcp and, if DRC and timing are clean, a
# bitstream with the USR_ACCESS word.
#
#   vivado -mode batch -source fix_casc.tcl -tclargs <routed.dcp> <outdir> 0x<uid>
set dcp [lindex $argv 0]
set out [lindex $argv 1]
set uid [lindex $argv 2]
file mkdir $out
open_checkpoint $dcp
proc wns {} { return [get_property SLACK [get_timing_paths -max_paths 1 -setup]] }
proc whs {} { return [get_property SLACK [get_timing_paths -max_paths 1 -hold]] }
proc casc {} { report_drc -checks {CASC-31} -name casc; return [get_drc_violations -quiet -name casc] }
proc site_xy {s} { regexp {RAMB36_X(\d+)Y(\d+)} $s -> x y; return [list $x $y] }

# A RAMB36 site is free when nothing (RAMB36 or either RAMB18 half) is placed in its tile.
proc free_sites {} {
  set used [get_tiles -of [get_sites -of [get_cells -hier -filter {PRIMITIVE_GROUP == BLOCKRAM}]]]
  set free {}
  foreach s [get_sites RAMB36_X*Y*] {
    if {[lsearch -exact $used [get_tiles -of $s]] < 0} { lappend free $s }
  }
  return $free
}
set fixed {}
foreach v [casc] {
  set upper [get_cells -of $v]
  if {[lsearch $fixed $upper] >= 0} continue
  lassign [site_xy [get_property LOC $upper]] x y
  set lower [get_cells -of [get_sites RAMB36_X${x}Y[expr {$y-1}]]]
  puts "FIX pair $lower ([get_property LOC $lower]) / $upper ([get_property LOC $upper])"
  set free [free_sites]
  puts "FIX [llength $free] free RAMB36 sites"
  set best {}; set bestd 1e9
  foreach s $free {
    lassign [site_xy $s] sx sy
    set above RAMB36_X${sx}Y[expr {$sy+1}]
    if {[lsearch -exact $free $above] < 0} continue
    set above [get_sites $above]
    if {[get_property CLOCK_REGION $s] ne [get_property CLOCK_REGION $above]} continue
    set d [expr {abs($sx-$x)*6 + abs($sy-$y)}]
    if {$d < $bestd} { set bestd $d; set best [list $s $above] }
  }
  if {$best eq ""} { puts "FIX no free pair"; exit 1 }
  puts "FIX move to $best"
  unplace_cell [list $lower $upper]
  place_cell [list $lower [lindex $best 0] $upper [lindex $best 1]]
  lappend fixed $upper
}
route_design -directive AggressiveExplore
puts "FIX routed WNS=[wns] WHS=[whs]"
if {[wns] < 0 || [whs] < 0} { phys_opt_design -directive AggressiveExplore; puts "FIX physopt WNS=[wns] WHS=[whs]" }
set left [llength [casc]]
write_checkpoint -force $out/routed.dcp
report_timing_summary -file $out/timing_summary.rpt
report_utilization -file $out/utilization.rpt
report_route_status -file $out/route_status.rpt
report_drc -file $out/drc.rpt
if {$left == 0 && [wns] >= 0 && [whs] >= 0} {
  set_property BITSTREAM.CONFIG.USR_ACCESS $uid [current_design]
  write_bitstream -force $out/fixed.bit
  puts "FIX_RESULT met WNS=[wns] WHS=[whs]"
} else { puts "FIX_RESULT not_met CASC=$left WNS=[wns] WHS=[whs]" }
