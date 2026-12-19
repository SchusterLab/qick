# Vivado half of the RISC-Q checkpoint checker. Run by check_dcp.sh:
#   vivado -mode batch -source check_dcp.tcl -tclargs OUT_DIR
# Reads OUT_DIR/input/checkpoint.dcp and OUT_DIR/work/policy.tcl (written by checklib.py prep).
# Writes OUT_DIR/work/checks_dcp.tsv (name TAB PASS|FAIL TAB detail), work/facts.tsv,
# work/design.hwdef, reports under OUT_DIR/reports/, and work/top.bit only when every check
# here and every config check passed. Never modifies the checkpoint.

set O [file normalize [lindex $argv 0]]
source $O/work/policy.tcl
file mkdir $O/reports
set CK [open $O/work/checks_dcp.tsv w]
set FA [open $O/work/facts.tsv w]
set ALLOK 1

proc chk {name ok detail} {
  global CK ALLOK
  if {!$ok} { set ALLOK 0 }
  puts $CK "$name\t[expr {$ok ? "PASS" : "FAIL"}]\t[string map [list \t " " \n " | "] $detail]"
  flush $CK
}
proc fact {k v} { global FA; puts $FA "$k\t$v"; flush $FA }
proc netkind {pin} {
  set n [get_nets -quiet -of_objects $pin]
  if {$n eq ""} { return nc }
  return [get_property TYPE $n]
}

# ---- tool and checkpoint
set ver [version -short]
fact vivado_version $ver
chk vivado_version [expr {[lsearch -exact $P(vivado_version) $ver] >= 0}] "Vivado $ver, policy $P(vivado_version)"
if {[catch {open_checkpoint $O/input/checkpoint.dcp} e]} {
  chk open_checkpoint 0 "open_checkpoint failed: $e"
  close $CK; close $FA; exit 3
}
chk open_checkpoint 1 "top [get_property TOP [current_design]]"

# ---- part
set part [get_property PART [current_design]]
fact part $part
chk part [expr {$part eq $P(part)}] "part $part, policy $P(part)"

# ---- routing complete
set rs [report_route_status -return_string]
report_route_status -file $O/reports/route_status.rpt
set routable -1; set full -2; set errs -1
regexp {# of routable nets\.*\s*:\s*(\d+)} $rs -> routable
regexp {# of fully routed nets\.*\s*:\s*(\d+)} $rs -> full
regexp {# of nets with routing errors\.*\s*:\s*(\d+)} $rs -> errs
chk route_status [expr {$routable > 0 && $full == $routable && $errs == 0}] \
  "routable nets $routable, fully routed $full, with routing errors $errs"

# ---- timing
report_timing_summary -max_paths 10 -report_unconstrained -warn_on_violation -file $O/reports/timing_summary.rpt
set ts [report_timing_summary -max_paths 1 -return_string]
set row {}
set lines [split $ts \n]
for {set i 0} {$i < [llength $lines]} {incr i} {
  if {[string match "*WNS(ns)*TNS(ns)*WHS(ns)*WPWS(ns)*" [lindex $lines $i]]} {
    set row [regexp -all -inline {\S+} [lindex $lines [expr {$i + 2}]]]
    break
  }
}
proc num {x} { if {[string is double -strict $x]} { return $x } ; return -1e9 }
if {[llength $row] >= 12} {
  lassign $row wns tns tnsf tnst whs ths thsf thst wpws tpws tpwsf tpwst
  fact wns $wns; fact whs $whs; fact wpws $wpws
  chk timing_setup [expr {[num $wns] >= $P(wns_min) && $tnsf == 0}] "WNS $wns ns, TNS $tns ns, $tnsf of $tnst endpoints failing (policy WNS >= $P(wns_min))"
  chk timing_hold [expr {[num $whs] >= $P(whs_min) && $thsf == 0}] "WHS $whs ns, THS $ths ns, $thsf of $thst endpoints failing (policy WHS >= $P(whs_min))"
  chk timing_pulse_width [expr {[num $wpws] >= $P(wpws_min) && $tpwsf == 0}] "WPWS $wpws ns, $tpwsf of $tpwst failing"
} else {
  chk timing_setup 0 "could not read the Design Timing Summary row"
}

# ---- check_timing
set ct [check_timing -verbose -return_string]
check_timing -verbose -file $O/reports/check_timing.rpt
set bad {}; set seen {}; set counts {}
foreach {- cat n} [regexp -all -inline {\d+\. checking (\w+) \((\d+)\)} $ct] {
  if {[lsearch $seen $cat] >= 0} { continue }
  lappend seen "$cat"
  lappend counts "$cat=$n"
  if {[lsearch -exact $P(check_timing_zero) $cat] >= 0 && $n != 0} { lappend bad "$cat=$n" }
}
foreach cat $P(check_timing_zero) { if {[lsearch -exact $seen $cat] < 0} { lappend bad "$cat not reported" } }
chk check_timing [expr {[llength $bad] == 0}] "[expr {[llength $bad] ? "BAD: [join $bad {, }] || " : ""}][join $counts {, }]"

# ---- required clock periods (timing cannot be met by relaxing a clock)
report_clocks -file $O/reports/clocks.rpt
set bad {}; set got {}
foreach c $P(clocks) {
  lassign $c port per
  set p [get_ports -quiet $port]
  set clk [expr {[llength $p] ? [get_clocks -quiet -of_objects $p] : ""}]
  if {[llength $clk] != 1} { lappend bad "$port: [llength $clk] clocks"; continue }
  set cp [get_property PERIOD $clk]
  lappend got "$port $cp ns"
  if {abs($cp - $per) > 0.0005} { lappend bad "$port period $cp, policy $per" }
}
chk clock_periods [expr {[llength $bad] == 0}] "[expr {[llength $bad] ? "BAD: [join $bad {, }] || " : ""}][join $got {, }]"

# ---- RF-DAC data at the converter primitive: forbidden DACs all bits on GND
set fh [open $O/reports/dac_drive.rpt w]
puts $fh "RFDAC DATA_DAC pins per box DAC n = tile n/4 (RFDAC_X0Y<n/4>), block n%4: signal / GND / VCC / unconnected"
set driven {}; set bad {}; set tiles {}; set fsbad {}
foreach c [lsort [get_cells -hier -quiet -filter {IS_PRIMITIVE && REF_NAME == RFDAC}]] {
  set loc [get_property LOC $c]
  if {![regexp {^RFDAC_X0Y(\d)$} $loc -> t]} { lappend bad "RFDAC $c at unexpected site '$loc'"; continue }
  lappend tiles $t
  set fs [get_property XPA_SAMPLE_RATE_MSPS $c]
  puts $fh "tile $t ($loc) XPA_SAMPLE_RATE_MSPS $fs XPA_PLL_USED [get_property XPA_PLL_USED $c] $c"
  if {$fs != $P(dac_fs_msps)} { lappend fsbad "DAC tile $t at $fs MS/s" }
  for {set b 0} {$b < 4} {incr b} {
    set n [expr {4 * $t + $b}]
    array set k {SIGNAL 0 GROUND 0 POWER 0 nc 0}
    set pins [get_pins -quiet $c/DATA_DAC${b}[*]]
    foreach p $pins { set kk [netkind $p]; if {![info exists k($kk)]} { set kk SIGNAL }; incr k($kk) }
    puts $fh [format "DAC %2d: %3d pins  signal %3d  GND %3d  VCC %3d  nc %3d" $n [llength $pins] $k(SIGNAL) $k(GROUND) $k(POWER) $k(nc)]
    if {$k(SIGNAL) > 0 || $k(POWER) > 0} { lappend driven $n }
    if {[lsearch -exact $P(dac_forbidden) $n] >= 0} {
      if {[llength $pins] == 0 || $k(GROUND) != [llength $pins]} {
        lappend bad "DAC $n: signal $k(SIGNAL) VCC $k(POWER) nc $k(nc) of [llength $pins] bits"
      }
    }
  }
}
close $fh
set driven [lsort -integer $driven]
fact dac_driven $driven
foreach n $P(dac_forbidden) { if {[lsearch -exact $tiles [expr {$n / 4}]] < 0} { lappend bad "DAC $n: tile [expr {$n / 4}] not found" } }
chk dac_forbidden_zero [expr {[llength $bad] == 0}] \
  "[expr {[llength $bad] ? "FORBIDDEN DAC NOT TIED TO ZERO: [join $bad {; }] || " : ""}]forbidden DACs $P(dac_forbidden) must have every DATA_DAC bit on GND; DACs driven by logic: $driven"

# ---- ADC data read by the fabric, at the RFDC IP boundary
set rf [get_cells -hier -quiet -filter {IS_PRIMITIVE == 0 && X_CORE_INFO =~ "usp_rf_data_converter*"}]
set atiles {}
foreach c [get_cells -hier -quiet -filter {IS_PRIMITIVE && REF_NAME == RFADC}] {
  set loc [get_property LOC $c]
  if {[regexp {^RFADC_X0Y(\d)$} $loc -> t]} {
    lappend atiles $t
    set fs [get_property XPA_SAMPLE_RATE_MSPS $c]
    if {$fs != $P(adc_fs_msps)} { lappend fsbad "ADC tile $t at $fs MS/s" }
  } else { lappend fsbad "RFADC $c at unexpected site '$loc'" }
}
if {[llength $rf] != 1} {
  chk adc_inputs 0 "expected one usp_rf_data_converter instance, found [llength $rf]"
} else {
  fact rfdc_core [get_property X_CORE_INFO $rf]
  set used {}; set bad {}
  for {set t 0} {$t < 4} {incr t} { for {set b 0} {$b < 4} {incr b} {
    set loads 0
    foreach p [get_pins -quiet $rf/m${t}${b}_axis_tdata[*]] {
      set n [get_nets -quiet -of_objects $p]
      if {$n eq ""} { continue }
      foreach l [get_pins -quiet -leaf -filter {DIRECTION == IN} -of_objects [get_nets -segments $n]] {
        if {[string first "$rf/" $l] != 0} { incr loads }
      }
    }
    if {$loads > 0} {
      set a [expr {4 * $t + $b}]
      lappend used $a
      if {[lsearch -exact $P(adc_allowed_tiles) [expr {$P(adc_tile_base) + $t}]] < 0} { lappend bad "ADC $a (tile [expr {$P(adc_tile_base) + $t}]) has $loads loads" }
    }
  } }
  fact adc_used $used
  chk adc_inputs [expr {[llength $bad] == 0}] "[expr {[llength $bad] ? "NOT ALLOWED: [join $bad {; }] || " : ""}]ADCs read by the fabric: $used; allowed tiles $P(adc_allowed_tiles)"
}

# ---- converter tiles present at the policy's rates (primitive attributes)
set tiles [lsort -integer $tiles]; set atiles [lsort -integer $atiles]
fact dac_tiles $tiles; fact adc_tiles $atiles
set ok [expr {$tiles eq [lsort -integer $P(dac_tiles)] && $atiles eq [lsort -integer $P(adc_tiles)] && [llength $fsbad] == 0}]
chk rfdc_primitives $ok "DAC tiles $tiles (policy $P(dac_tiles)) at $P(dac_fs_msps) MS/s, ADC tiles $atiles (policy $P(adc_tiles)) at $P(adc_fs_msps) MS/s[expr {[llength $fsbad] ? "; BAD: [join $fsbad {, }]" : ""}]"

# ---- RF-board pins: site, standard, pull, never driven
set fh [open $O/reports/rfb_pins.rpt w]
puts $fh [format "%-22s %-5s %-9s %-9s %s" port site iostd pull buffers]
set bad {}
foreach e $P(rfb_pins) {
  lassign $e name site pull
  set p [get_ports -quiet $name]
  if {[llength $p] != 1} { lappend bad "$name missing"; puts $fh "$name MISSING"; continue }
  set psite [get_property PACKAGE_PIN $p]; set iostd [get_property IOSTANDARD $p]; set ppull [get_property PULLTYPE $p]
  set desc {}; set drive {}
  set cells [get_cells -quiet -of_objects [get_pins -quiet -leaf -of_objects [get_nets -quiet -segments -of_objects $p]]]
  foreach b $cells {
    set r [get_property REF_NAME $b]
    switch -glob -- $r {
      INBUF - IBUF - IBUFCTRL { lappend desc $r }
      OBUFT - OBUFT_DCIEN - IOBUF* {
        set tp [get_pins -quiet $b/T]
        set tk [expr {[llength $tp] ? [netkind $tp] : "noT"}]
        lappend desc "$r:T=$tk"
        if {$tk ne "POWER"} { lappend drive "$r T=$tk" }
      }
      default { lappend desc $r; lappend drive "$r" }
    }
  }
  puts $fh [format "%-22s %-5s %-9s %-9s %s" $name $psite $iostd $ppull [join $desc " "]]
  set why {}
  if {$psite ne $site} { lappend why "site $psite (want $site)" }
  if {$iostd ne $P(rfb_iostd)} { lappend why "IOSTANDARD $iostd" }
  if {$ppull ne $pull} { lappend why "pull '$ppull' (want $pull)" }
  if {[llength $drive]} { lappend why "can drive: [join $drive ,]" }
  if {[llength $why]} { lappend bad "$name: [join $why {, }]" }
}
close $fh
chk rfb_pins [expr {[llength $bad] == 0}] "[llength $P(rfb_pins)] RF-board pins[expr {[llength $bad] ? ", BAD: [join $bad {; }]" : " all at site, $P(rfb_iostd), with their pull, output buffers disabled (T on VCC)"}]"

# ---- hardware handoff from the checkpoint (carries the block design's hwh)
if {[catch {write_hwdef -force $O/work/design.hwdef} e]} { fact hwdef_error $e }

# ---- bitstream, only if everything so far passed
if {$ALLOK && $GO_CONFIG} {
  if {[catch {write_bitstream -force $O/work/top.bit} e]} {
    chk bitstream_written 0 "write_bitstream failed: $e"
  } else {
    chk bitstream_written 1 "written from the checked checkpoint"
  }
} else {
  fact bitstream "not written: [expr {$ALLOK ? "" : "checkpoint checks failed "}][expr {$GO_CONFIG ? "" : "config checks failed"}]"
}
close $CK; close $FA
puts "check_dcp.tcl done"
