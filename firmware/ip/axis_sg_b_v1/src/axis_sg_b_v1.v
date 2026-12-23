// axis_sg_b_v1: QICK II candidate-B generator with the ports of axis_signal_gen_v6
// (as the block design sees them), plus an optional tProc time input.
// Lab-only, experimental: see slab/notes/qick2-generator.md.
// Register map (AXI-Lite) and envelope/wave formats are those of axis_signal_gen_v6.
`timescale 1ns/1ps
module axis_sg_b_v1 #(
   parameter N           = 12,
   parameter COMPAT_HALF = 1,
   parameter TIME_ZERO   = 0,
   parameter TZ_LOAD     = 0,
   parameter EXTRA_LAT   = 0,
   parameter PIPE_IN     = 0,    // core pipeline options (cand_gen_core.sv), 0 = off
   parameter PIPE_PH     = 0,
   parameter PIPE_DSP    = 0,
   parameter PIPE_OUT    = 0,
   parameter FOLD_NEG    = 0,    // carrier fold negations precomputed (area only, same output)
   parameter TZ_FLAG     = 0,    // 1: time zero from t_time_zero (see sg_b_top.sv)
   parameter RAMPS       = 0,    // 1: frequency and gain ramps, 240-bit wave word (see sg_b_top.sv)
   parameter SLIM        = 0,    // 1: fewer LUTs, player words only (see sg_b_top.sv)
   parameter WW          = (RAMPS != 0) ? 240 : 160   // wave word width (derived; do not set)
)(
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s_axi_aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn" *)
   input  wire          s_axi_aclk,
   input  wire          s_axi_aresetn,
   input  wire [5:0]    s_axi_awaddr,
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
   input  wire [5:0]    s_axi_araddr,
   input  wire [2:0]    s_axi_arprot,
   input  wire          s_axi_arvalid,
   output wire          s_axi_arready,
   output wire [31:0]   s_axi_rdata,
   output wire [1:0]    s_axi_rresp,
   output wire          s_axi_rvalid,
   input  wire          s_axi_rready,

   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s0_axis_aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s0_axis, ASSOCIATED_RESET s0_axis_aresetn" *)
   input  wire          s0_axis_aclk,
   input  wire          s0_axis_aresetn,
   input  wire [31:0]   s0_axis_tdata,
   input  wire          s0_axis_tvalid,
   output wire          s0_axis_tready,

   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s1_axis:m_axis, ASSOCIATED_RESET aresetn" *)
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [WW-1:0] s1_axis_tdata,
   input  wire          s1_axis_tvalid,
   output wire          s1_axis_tready,
   input  wire          m_axis_tready,
   output wire          m_axis_tvalid,
   output wire [255:0]  m_axis_tdata,

   // optional: tProc time base (t_clk domain); leave unconnected when TIME_ZERO = 0
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 t_clk CLK" *)
   input  wire          t_clk,
   input  wire [47:0]   t_time_abs,
   input  wire          t_time_zero     // TZ_FLAG = 1 only: t_time_abs == 0, registered at the source
);

wire [31:0] START_ADDR_REG;
wire        WE_REG;

axi_slv_sg_v6 axi_slv_i (
   .aclk(s_axi_aclk), .aresetn(s_axi_aresetn),
   .awaddr(s_axi_awaddr), .awprot(s_axi_awprot), .awvalid(s_axi_awvalid), .awready(s_axi_awready),
   .wdata(s_axi_wdata), .wstrb(s_axi_wstrb), .wvalid(s_axi_wvalid), .wready(s_axi_wready),
   .bresp(s_axi_bresp), .bvalid(s_axi_bvalid), .bready(s_axi_bready),
   .araddr(s_axi_araddr), .arprot(s_axi_arprot), .arvalid(s_axi_arvalid), .arready(s_axi_arready),
   .rdata(s_axi_rdata), .rresp(s_axi_rresp), .rvalid(s_axi_rvalid), .rready(s_axi_rready),
   .START_ADDR_REG(START_ADDR_REG), .WE_REG(WE_REG));

sg_b_top #(.N(N), .COMPAT_HALF(COMPAT_HALF), .TIME_ZERO(TIME_ZERO), .TZ_LOAD(TZ_LOAD), .EXTRA_LAT(EXTRA_LAT),
   .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT), .FOLD_NEG(FOLD_NEG), .TZ_FLAG(TZ_FLAG), .RAMPS(RAMPS), .SLIM(SLIM)) sg_b_top_i (
   .aresetn(aresetn), .aclk(aclk),
   .s0_axis_aresetn(s0_axis_aresetn), .s0_axis_aclk(s0_axis_aclk),
   .s0_axis_tdata_i(s0_axis_tdata), .s0_axis_tvalid_i(s0_axis_tvalid), .s0_axis_tready_o(s0_axis_tready),
   .s1_axis_tdata_i(s1_axis_tdata), .s1_axis_tvalid_i(s1_axis_tvalid), .s1_axis_tready_o(s1_axis_tready),
   .m_axis_tready_i(m_axis_tready), .m_axis_tvalid_o(m_axis_tvalid), .m_axis_tdata_o(m_axis_tdata),
   .START_ADDR_REG(START_ADDR_REG), .WE_REG(WE_REG),
   .t_clk(t_clk), .t_time_abs_i(t_time_abs), .t_time_zero_i(t_time_zero));

endmodule
