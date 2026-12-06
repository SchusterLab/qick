# Constraints for axis_cdcsync_v1 with fifo_dc_fixlat (fixed-latency crossing). Add this file to a
# project that uses the IP, implementation only, processing order LATE (unmanaged Tcl: the cells exist
# once the IP netlists are linked), e.g. as in qick_tprocv2_216_rfbv2_standard/proj.tcl.
# The clocks are declared asynchronous in timing.xdc, which leaves the toggle and Gray-pointer routes
# unbounded. The latency stays independent of the pointer value only while the pointer bits arrive no
# later than one read clock after the toggle; set_bus_skew bounds that (it is kept under
# set_clock_groups). set_max_delay -datapath_only is added as well; Vivado ranks it below the clock
# groups, so check report_exceptions -ignored for it rather than relying on it.
foreach t [get_cells -quiet -hier -filter {NAME =~ *cdcsync_i/fifo_i/wtgl_reg}] {
   set p [string range $t 0 end-8]
   # sources found as the drivers of the first synchroniser stage: synthesis may merge a Gray MSB
   # register with the binary pointer's MSB (same value), which then carries another name
   set dst [get_cells -quiet [list ${p}wtgl_r1_reg ${p}wgray_r1_reg[*]]]
   set src [get_cells -quiet -of_objects [get_pins -quiet -leaf -filter {DIRECTION == OUT} -of_objects [get_nets -quiet -of_objects [get_pins -quiet -filter {REF_PIN_NAME == D} -of_objects $dst]]]]
   if {[llength $src] > 1 && [llength $dst] > 1} {
      set_bus_skew -from $src -to $dst 0.800
      set_max_delay -datapath_only -from $src -to $dst 1.600
   }
   set rdst [get_cells -quiet ${p}rgray_w1_reg[*]]
   set rsrc [get_cells -quiet -of_objects [get_pins -quiet -leaf -filter {DIRECTION == OUT} -of_objects [get_nets -quiet -of_objects [get_pins -quiet -filter {REF_PIN_NAME == D} -of_objects $rdst]]]]
   if {[llength $rsrc] > 0 && [llength $rdst] > 0} {
      set_bus_skew -from $rsrc -to $rdst 1.500
      set_max_delay -datapath_only -from $rsrc -to $rdst 2.300
   }
   puts "cdcsync_fixlat: constrained ${p} ([llength $src] -> [llength $dst], [llength $rsrc] -> [llength $rdst])"
}
