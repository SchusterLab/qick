// q2_mtbl: the band-limited multi-tone block (q2_mtbl_top.sv) with axis_sg_b_v1's ports: AXI-Lite
// registers of axis_signal_gen_v6 (START_ADDR, WE) for the envelope and tone-table stream (the
// layout of q2_mtone), s1_axis for the player's wave words, one output word of 16 samples per
// clock (the tones already summed).
`timescale 1ns/1ps
module q2_mtbl #(
   parameter N           = 9,
   parameter NT          = 6,
   parameter NS          = 16,
   parameter TIME_ZERO   = 0,
   parameter TZ_LOAD     = 0,
   parameter EXTRA_LAT   = 0,
   parameter PIPE_IN     = 0,
   parameter PIPE_PH     = 0,
   parameter PIPE_DSP    = 0,
   parameter PIPE_OUT    = 0,
   parameter TZ_FLAG     = 0
)(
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
   input  wire          s0_axis_aclk,
   input  wire          s0_axis_aresetn,
   input  wire [31:0]   s0_axis_tdata,
   input  wire          s0_axis_tvalid,
   output wire          s0_axis_tready,
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [159:0]  s1_axis_tdata,
   input  wire          s1_axis_tvalid,
   output wire          s1_axis_tready,
   input  wire          m_axis_tready,
   output wire          m_axis_tvalid,
   output wire [255:0]  m_axis_tdata,
   input  wire          t_clk,
   input  wire [47:0]   t_time_abs,
   input  wire          t_time_zero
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
q2_mtbl_top #(.N(N), .NT(NT), .NS(NS), .TIME_ZERO(TIME_ZERO), .TZ_LOAD(TZ_LOAD),
   .EXTRA_LAT(EXTRA_LAT), .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT),
   .TZ_FLAG(TZ_FLAG)) sg_b_top_i (   // (instance name as axis_sg_b_v1: the core bench probes it)
   .aresetn(aresetn), .aclk(aclk),
   .s0_axis_aresetn(s0_axis_aresetn), .s0_axis_aclk(s0_axis_aclk),
   .s0_axis_tdata_i(s0_axis_tdata), .s0_axis_tvalid_i(s0_axis_tvalid), .s0_axis_tready_o(s0_axis_tready),
   .s1_axis_tdata_i(s1_axis_tdata), .s1_axis_tvalid_i(s1_axis_tvalid), .s1_axis_tready_o(s1_axis_tready),
   .m_axis_tvalid_o(m_axis_tvalid), .m_axis_tdata_o(m_axis_tdata),
   .START_ADDR_REG(START_ADDR_REG), .WE_REG(WE_REG),
   .t_clk(t_clk), .t_time_abs_i(t_time_abs), .t_time_zero_i(t_time_zero));
endmodule
