# Constraints for the fixed-latency tProc crossings (axis_cdcsync_v1 with fifo_dc_fixlat, UPSTREAM-LOG
# B29). Implementation only (unmanaged Tcl; the cells exist once the IP netlists are linked).
# The clocks are declared asynchronous in timing.xdc, which leaves the toggle and Gray-pointer routes
# unbounded. The latency stays independent of the pointer value only while the pointer bits arrive no
# later than one read clock after the toggle; set_bus_skew bounds that (it is kept under
# set_clock_groups). set_max_delay -datapath_only is added as well; Vivado ranks it below the clock
# groups, so check report_exceptions -ignored for it rather than relying on it.
foreach t [get_cells -quiet -hier -filter {NAME =~ *cdcsync_i/fifo_i/wtgl_reg}] {
   set p [string range $t 0 end-8]
   set src [get_cells -quiet [list ${p}wtgl_reg ${p}wgray_reg[*]]]
   set dst [get_cells -quiet [list ${p}wtgl_r1_reg ${p}wgray_r1_reg[*]]]
   if {[llength $src] > 1 && [llength $dst] > 1} {
      set_bus_skew -from $src -to $dst 0.800
      set_max_delay -datapath_only -from $src -to $dst 1.600
   }
   set rsrc [get_cells -quiet ${p}rgray_reg[*]]
   set rdst [get_cells -quiet ${p}rgray_w1_reg[*]]
   if {[llength $rsrc] > 0 && [llength $rdst] > 0} {
      set_bus_skew -from $rsrc -to $rdst 1.500
      set_max_delay -datapath_only -from $rsrc -to $rdst 2.300
   }
   puts "cdcsync_fixlat: constrained ${p} ([llength $src] -> [llength $dst], [llength $rsrc] -> [llength $rdst])"
}
