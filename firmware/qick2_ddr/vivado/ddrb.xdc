# The DDR4 and 300 MHz clock pins come from the board files through the controller, as in the stock
# design; no other pin is used. The bus crossing (axi_interconnect clock converter) carries its own
# constraints. Only ddrb_status crosses by itself: single bits into two-flop synchronisers.
set_max_delay -datapath_only -from [get_cells -hier -regexp {.*ddrb_status_0/.*/(calib_q|rst_q|div_q)_reg}] -to [get_cells -hier -regexp {.*ddrb_status_0/.*/(cal|rst|div)_s_reg\[0\]}] 5.0
