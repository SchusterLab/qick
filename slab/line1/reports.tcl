# Reports on the checkpoint the bitstream is written from: timing, utilisation, route status, bus skew
# (crossing fix), ignored exceptions, CDC.
#   vivado -mode batch -source reports.tcl [-tclargs <checkpoint>]
# With no argument, or with the impl run's *_routed.dcp, the reports come from the run's last checkpoint:
# build.tcl enables post-route phys_opt, so impl_1 writes the bitstream from *_postroute_physopt.dcp, not
# from *_routed.dcp. A polish.tcl result (polish/routed.dcp) is the polished design itself.
set dcp [expr {$argc > 0 ? [lindex $argv 0] : "top/top.runs/impl_1/d_1_wrapper_routed.dcp"}]
set pr [string map {_routed.dcp _postroute_physopt.dcp} $dcp]
if {$pr ne $dcp && [file exists $pr]} { set dcp $pr }
puts "REPORTS_DCP [file normalize $dcp]"
open_checkpoint $dcp
report_timing_summary -file timing_summary.rpt
report_utilization -file utilization.rpt
report_route_status -file route_status.rpt
puts "FINAL WNS=[get_property SLACK [get_timing_paths -max_paths 1 -setup]] WHS=[get_property SLACK [get_timing_paths -max_paths 1 -hold]]"
report_bus_skew -file bus_skew.rpt
report_exceptions -ignored -file exceptions_ignored.rpt
report_cdc -details -file cdc.rpt
set bs [report_bus_skew -return_string]
puts "BUS_SKEW_SUMMARY"
puts $bs
