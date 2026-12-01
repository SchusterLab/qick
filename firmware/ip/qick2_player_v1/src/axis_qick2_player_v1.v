// axis_qick2_player_v1: Verilog top of qick2_player_axi for the block design (a module
// reference needs a Verilog top; the player is SystemVerilog). Lab-only, experimental:
// see slab/notes/qick2-player-integration.md.
`timescale 1ns/1ps
module axis_qick2_player_v1 #(
   parameter CHIRP     = 0,
   parameter T_OFF     = 0,
   parameter TIME_ZERO = 1,
   parameter TP_NUM    = 1,     // generator clock / tProc time clock = TP_NUM / TP_DEN
   parameter TP_DEN    = 1      //   (tProc-time commands; ZCU216 standard clocks: 39 / 28)
)(
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s_axi_aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn" *)
   input  wire          s_axi_aclk,
   input  wire          s_axi_aresetn,
   input  wire [7:0]    s_axi_awaddr,
   input  wire [2:0]    s_axi_awprot,
   input  wire          s_axi_awvalid,
   output wire          s_axi_awready,
   input  wire [31:0]   s_axi_wdata,
   input  wire [3:0]    s_axi_wstrb,
   input  wire          s_axi_wvalid,
   output wire          s_axi_wready,
   output wire [1:0]    s_axi_bresp,
   output wire          s_axi_bvalid,
   input  wire          s_axi_bready,
   input  wire [7:0]    s_axi_araddr,
   input  wire [2:0]    s_axi_arprot,
   input  wire          s_axi_arvalid,
   output wire          s_axi_arready,
   output wire [31:0]   s_axi_rdata,
   output wire [1:0]    s_axi_rresp,
   output wire          s_axi_rvalid,
   input  wire          s_axi_rready,

   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_cmd_axis:m_wave_axis, ASSOCIATED_RESET aresetn" *)
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [167:0]  s_cmd_axis_tdata,
   input  wire          s_cmd_axis_tvalid,
   output wire          s_cmd_axis_tready,
   output wire [159:0]  m_wave_axis_tdata,
   output wire          m_wave_axis_tvalid,
   input  wire          m_wave_axis_tready,

   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 t_clk CLK" *)
   input  wire          t_clk,
   input  wire [47:0]   t_time_abs
);
qick2_player_axi #(.CHIRP(CHIRP), .T_OFF(T_OFF), .TIME_ZERO(TIME_ZERO), .TP_NUM(TP_NUM), .TP_DEN(TP_DEN)) u (
   .s_axi_aclk(s_axi_aclk), .s_axi_aresetn(s_axi_aresetn),
   .s_axi_awaddr(s_axi_awaddr), .s_axi_awprot(s_axi_awprot), .s_axi_awvalid(s_axi_awvalid), .s_axi_awready(s_axi_awready),
   .s_axi_wdata(s_axi_wdata), .s_axi_wstrb(s_axi_wstrb), .s_axi_wvalid(s_axi_wvalid), .s_axi_wready(s_axi_wready),
   .s_axi_bresp(s_axi_bresp), .s_axi_bvalid(s_axi_bvalid), .s_axi_bready(s_axi_bready),
   .s_axi_araddr(s_axi_araddr), .s_axi_arprot(s_axi_arprot), .s_axi_arvalid(s_axi_arvalid), .s_axi_arready(s_axi_arready),
   .s_axi_rdata(s_axi_rdata), .s_axi_rresp(s_axi_rresp), .s_axi_rvalid(s_axi_rvalid), .s_axi_rready(s_axi_rready),
   .aclk(aclk), .aresetn(aresetn),
   .s_cmd_axis_tdata(s_cmd_axis_tdata), .s_cmd_axis_tvalid(s_cmd_axis_tvalid), .s_cmd_axis_tready(s_cmd_axis_tready),
   .m_wave_axis_tdata(m_wave_axis_tdata), .m_wave_axis_tvalid(m_wave_axis_tvalid), .m_wave_axis_tready(m_wave_axis_tready),
   .t_clk(t_clk), .t_time_abs(t_time_abs));
endmodule
