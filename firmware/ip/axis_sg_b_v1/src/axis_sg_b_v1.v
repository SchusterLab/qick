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
   parameter TZ_FREE_BIT = 1     // marks images with the TZ_FREE register bit (read by the driver; no logic)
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
   input  wire [159:0]  s1_axis_tdata,
   input  wire          s1_axis_tvalid,
   output wire          s1_axis_tready,
   input  wire          m_axis_tready,
   output wire          m_axis_tvalid,
   output wire [255:0]  m_axis_tdata,

   // optional: tProc time base (t_clk domain); leave unconnected when TIME_ZERO = 0
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 t_clk CLK" *)
   input  wire          t_clk,
   input  wire [47:0]   t_time_abs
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

// TZ_FREE (register 2, bit 0; 0 after reset): 1 = ignore tProc time zero, so the phase counts from
// power-up or the last phrst only ('free'); 0 = load TZ_LOAD at time zero (TIME_ZERO builds).
// The v6 register file stores register 2 (and reads it back); this latches the same write here.
reg tz_free = 1'b0;
always @(posedge s_axi_aclk) begin
   if (!s_axi_aresetn) tz_free <= 1'b0;
   else if (s_axi_awvalid && s_axi_awready && s_axi_wvalid && s_axi_wready && s_axi_awaddr[5:2] == 4'd2 && s_axi_wstrb[0])
      tz_free <= s_axi_wdata[0];
end

sg_b_top #(.N(N), .COMPAT_HALF(COMPAT_HALF), .TIME_ZERO(TIME_ZERO), .TZ_LOAD(TZ_LOAD), .EXTRA_LAT(EXTRA_LAT)) sg_b_top_i (
   .aresetn(aresetn), .aclk(aclk),
   .s0_axis_aresetn(s0_axis_aresetn), .s0_axis_aclk(s0_axis_aclk),
   .s0_axis_tdata_i(s0_axis_tdata), .s0_axis_tvalid_i(s0_axis_tvalid), .s0_axis_tready_o(s0_axis_tready),
   .s1_axis_tdata_i(s1_axis_tdata), .s1_axis_tvalid_i(s1_axis_tvalid), .s1_axis_tready_o(s1_axis_tready),
   .m_axis_tready_i(m_axis_tready), .m_axis_tvalid_o(m_axis_tvalid), .m_axis_tdata_o(m_axis_tdata),
   .START_ADDR_REG(START_ADDR_REG), .WE_REG(WE_REG), .TZ_FREE_REG(tz_free),
   .t_clk(t_clk), .t_time_abs_i(t_time_abs));

endmodule
