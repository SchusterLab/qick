# Block design of the DDR4 benchmark: PS, status registers, the PL DDR4 controller and the traffic
# generator on its port. ps.tcl (the PS configuration) and ddr4.tcl (the controller settings) are
# cut verbatim from the stock design qick_tprocv2_216_standard by prepare.py.
create_bd_design ddrb
current_bd_design ddrb
set parentObj [get_bd_cells /]
source $here/ps.tcl
set_property -dict [list CONFIG.PSU__USE__M_AXI_GP1 {0} CONFIG.PSU__USE__S_AXI_GP0 {0} \
   CONFIG.PSU__USE__IRQ0 {0} CONFIG.PSU__MAXIGP0__DATA_WIDTH {32}] $zynq_ultra_ps_e_0
source $here/ddr4.tcl

create_bd_intf_port -mode Master -vlnv xilinx.com:interface:ddr4_rtl:1.0 ddr4_sdram_c0
set ck [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_clock_rtl:1.0 default_sysclk_c0_300mhz]
set_property CONFIG.FREQ_HZ {300000000} $ck
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 ps8_0_axi_periph
set_property CONFIG.NUM_MI {3} [get_bd_cells ps8_0_axi_periph]
create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_ps8_0_99M
create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_ddr4
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 fw_uid_gpio
set_property -dict [list CONFIG.C_ALL_INPUTS {1} CONFIG.C_GPIO_WIDTH {32} CONFIG.C_IS_DUAL {1} \
   CONFIG.C_ALL_INPUTS_2 {1} CONFIG.C_GPIO2_WIDTH {1}] [get_bd_cells fw_uid_gpio]
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 ddr_status_gpio
set_property -dict [list CONFIG.C_ALL_INPUTS {1} CONFIG.C_GPIO_WIDTH {32} CONFIG.C_IS_DUAL {1} \
   CONFIG.C_ALL_INPUTS_2 {1} CONFIG.C_GPIO2_WIDTH {32}] [get_bd_cells ddr_status_gpio]
create_bd_cell -type module -reference ddrb_axi ddrb_0
create_bd_cell -type module -reference ddrb_status ddrb_status_0
# no narrow bursts, on both sides: the controller otherwise gets a narrow-burst path the stock images do not have
set_property -dict [list CONFIG.SUPPORTS_NARROW_BURST {0} CONFIG.NUM_READ_OUTSTANDING {8} CONFIG.NUM_WRITE_OUTSTANDING {8}] [get_bd_intf_pins ddrb_0/m_axi]
set_property CONFIG.C0.DDR4_AxiNarrowBurst {false} [get_bd_cells ddr4_0]

proc nets {src args} { eval connect_bd_net [concat [list [get_bd_pins $src]] [lmap p $args {get_bd_pins $p}]] }
connect_bd_intf_net [get_bd_intf_ports ddr4_sdram_c0] [get_bd_intf_pins ddr4_0/C0_DDR4]
connect_bd_intf_net [get_bd_intf_ports default_sysclk_c0_300mhz] [get_bd_intf_pins ddr4_0/C0_SYS_CLK]
connect_bd_intf_net [get_bd_intf_pins ddrb_0/m_axi] [get_bd_intf_pins ddr4_0/C0_DDR4_S_AXI]
connect_bd_intf_net [get_bd_intf_pins zynq_ultra_ps_e_0/M_AXI_HPM0_FPD] [get_bd_intf_pins ps8_0_axi_periph/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins ps8_0_axi_periph/M00_AXI] [get_bd_intf_pins fw_uid_gpio/S_AXI]
connect_bd_intf_net [get_bd_intf_pins ps8_0_axi_periph/M01_AXI] [get_bd_intf_pins ddr_status_gpio/S_AXI]
connect_bd_intf_net [get_bd_intf_pins ps8_0_axi_periph/M02_AXI] [get_bd_intf_pins ddrb_0/s_axi]
foreach p {zynq_ultra_ps_e_0/maxihpm0_fpd_aclk ps8_0_axi_periph/ACLK ps8_0_axi_periph/S00_ACLK ps8_0_axi_periph/M00_ACLK
           ps8_0_axi_periph/M01_ACLK rst_ps8_0_99M/slowest_sync_clk fw_uid_gpio/s_axi_aclk ddr_status_gpio/s_axi_aclk
           ddrb_status_0/clk_100} { connect_bd_net [get_bd_pins zynq_ultra_ps_e_0/pl_clk0] [get_bd_pins $p] }
foreach p {rst_ddr4/slowest_sync_clk ps8_0_axi_periph/M02_ACLK ddrb_0/aclk ddrb_status_0/clk_ui} {
   connect_bd_net [get_bd_pins ddr4_0/c0_ddr4_ui_clk] [get_bd_pins $p] }
connect_bd_net [get_bd_pins zynq_ultra_ps_e_0/pl_resetn0] [get_bd_pins rst_ps8_0_99M/ext_reset_in]
connect_bd_net [get_bd_pins rst_ps8_0_99M/interconnect_aresetn] [get_bd_pins ps8_0_axi_periph/ARESETN]
foreach p {ps8_0_axi_periph/S00_ARESETN ps8_0_axi_periph/M00_ARESETN ps8_0_axi_periph/M01_ARESETN
           fw_uid_gpio/s_axi_aresetn ddr_status_gpio/s_axi_aresetn} {
   connect_bd_net [get_bd_pins rst_ps8_0_99M/peripheral_aresetn] [get_bd_pins $p] }
connect_bd_net [get_bd_pins rst_ps8_0_99M/bus_struct_reset] [get_bd_pins ddr4_0/sys_rst]
connect_bd_net [get_bd_pins ddr4_0/c0_ddr4_ui_clk_sync_rst] [get_bd_pins rst_ddr4/ext_reset_in]
foreach p {ddr4_0/c0_ddr4_aresetn ps8_0_axi_periph/M02_ARESETN ddrb_0/aresetn ddrb_status_0/ui_aresetn} {
   connect_bd_net [get_bd_pins rst_ddr4/peripheral_aresetn] [get_bd_pins $p] }
connect_bd_net [get_bd_pins ddr4_0/c0_init_calib_complete] [get_bd_pins ddrb_0/calib] [get_bd_pins ddrb_status_0/calib]
connect_bd_net [get_bd_pins ddrb_status_0/uid] [get_bd_pins fw_uid_gpio/gpio_io_i]
connect_bd_net [get_bd_pins ddrb_status_0/uid_valid] [get_bd_pins fw_uid_gpio/gpio2_io_i]
connect_bd_net [get_bd_pins ddrb_status_0/flags] [get_bd_pins ddr_status_gpio/gpio_io_i]
connect_bd_net [get_bd_pins ddrb_status_0/ui_count] [get_bd_pins ddr_status_gpio/gpio2_io_i]

set ps [get_bd_addr_spaces zynq_ultra_ps_e_0/Data]
assign_bd_address -offset 0x000400370000 -range 0x00010000 -target_address_space $ps [get_bd_addr_segs fw_uid_gpio/S_AXI/Reg] -force
assign_bd_address -offset 0x000400380000 -range 0x00010000 -target_address_space $ps [get_bd_addr_segs ddr_status_gpio/S_AXI/Reg] -force
assign_bd_address -offset 0x000401000000 -range 0x00010000 -target_address_space $ps [get_bd_addr_segs ddrb_0/s_axi/reg0] -force
assign_bd_address -offset 0x00000000 -range 0x000100000000 -target_address_space [get_bd_addr_spaces ddrb_0/m_axi] \
   [get_bd_addr_segs ddr4_0/C0_DDR4_MEMORY_MAP/C0_DDR4_ADDRESS_BLOCK] -force
validate_bd_design
save_bd_design
