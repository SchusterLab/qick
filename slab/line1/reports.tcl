# Reports on a routed checkpoint: timing, utilisation, route status, bus skew (crossing fix), ignored exceptions, CDC.
#   vivado -mode batch -source reports.tcl -tclargs <routed.dcp>
set dcp [lindex $argv 0]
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
