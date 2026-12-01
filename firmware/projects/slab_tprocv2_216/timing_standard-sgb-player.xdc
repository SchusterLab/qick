# QICK II player (make_bd.py, player option): bus skew of its quasi-static crossings
set_bus_skew -from [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/(data_r|sel_r|addr_r)_reg.*"}] -to [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/(wd|wa|pt_we|st_we|bt_we|tt_we|sp_we|dp_we)_reg.*"}] 1.6
set_bus_skew -from [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/snap_r_reg.*"}] -to [get_cells -hier -regexp -filter {NAME =~ ".*axis_qick2_player_v1_0.*/u/s_axi_rdata_reg.*"}] 5.0
