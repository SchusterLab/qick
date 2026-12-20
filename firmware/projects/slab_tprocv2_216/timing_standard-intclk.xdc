# Integer clock plan (make_bd.py, clocks = integer): the tProc time clock comes from clk_core/clk_out2.
# All its crossings stay asynchronous, as with the stock clocks.
set clk_axi  [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/s_axi_aclk}]]]
set clk_core [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */clk_core/clk_out1}]]]
set clk_time [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */clk_core/clk_out2}]]]
set clk_adc2 [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/clk_adc2}]]]
set clk_dac0 [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/clk_dac0}]]]
set clk_dac2 [get_clocks -of_objects [get_nets -of_objects [get_pins -hier -filter {name =~ */usp_rf_data_converter_0/clk_dac2}]]]
set_clock_groups -name intclk_time_axi  -asynchronous -group $clk_time -group $clk_axi
set_clock_groups -name intclk_time_core -asynchronous -group $clk_time -group $clk_core
set_clock_groups -name intclk_time_adc2 -asynchronous -group $clk_time -group $clk_adc2
set_clock_groups -name intclk_time_dac0 -asynchronous -group $clk_time -group $clk_dac0
set_clock_groups -name intclk_time_dac2 -asynchronous -group $clk_time -group $clk_dac2
set_false_path -through [get_pins -hier -filter {name =~ */rst_time/peripheral_aresetn[0]}]
