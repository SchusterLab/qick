// ddrb_gen with the port names and attributes the block design needs (Verilog: module reference).
`timescale 1ns/1ps
module ddrb_axi (
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi:m_axi, ASSOCIATED_RESET aresetn" *)
   input  wire          aclk,
   (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
   (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
   input  wire          aresetn,
   input  wire          calib,
   input  wire [15:0]   s_axi_awaddr,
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
   input  wire [15:0]   s_axi_araddr,
   input  wire [2:0]    s_axi_arprot,
   input  wire          s_axi_arvalid,
   output wire          s_axi_arready,
   output wire [31:0]   s_axi_rdata,
   output wire [1:0]    s_axi_rresp,
   output wire          s_axi_rvalid,
   input  wire          s_axi_rready,
   // no narrow bursts: else the controller is generated with an extra narrow-burst path the stock
   // images do not have (deliver.py compares)
   (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 m_axi AWID" *)
   (* X_INTERFACE_PARAMETER = "XIL_INTERFACENAME m_axi, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 8, NUM_WRITE_OUTSTANDING 8" *)
   output wire [0:0]    m_axi_awid,
   output wire [31:0]   m_axi_awaddr,
   output wire [7:0]    m_axi_awlen,
   output wire [2:0]    m_axi_awsize,
   output wire [1:0]    m_axi_awburst,
   output wire [0:0]    m_axi_awlock,
   output wire [3:0]    m_axi_awcache,
   output wire [2:0]    m_axi_awprot,
   output wire [3:0]    m_axi_awqos,
   output wire          m_axi_awvalid,
   input  wire          m_axi_awready,
   output wire [255:0]  m_axi_wdata,
   output wire [31:0]   m_axi_wstrb,
   output wire          m_axi_wlast,
   output wire          m_axi_wvalid,
   input  wire          m_axi_wready,
   input  wire [0:0]    m_axi_bid,
   input  wire [1:0]    m_axi_bresp,
   input  wire          m_axi_bvalid,
   output wire          m_axi_bready,
   output wire [0:0]    m_axi_arid,
   output wire [31:0]   m_axi_araddr,
   output wire [7:0]    m_axi_arlen,
   output wire [2:0]    m_axi_arsize,
   output wire [1:0]    m_axi_arburst,
   output wire [0:0]    m_axi_arlock,
   output wire [3:0]    m_axi_arcache,
   output wire [2:0]    m_axi_arprot,
   output wire [3:0]    m_axi_arqos,
   output wire          m_axi_arvalid,
   input  wire          m_axi_arready,
   input  wire [0:0]    m_axi_rid,
   input  wire [255:0]  m_axi_rdata,
   input  wire [1:0]    m_axi_rresp,
   input  wire          m_axi_rlast,
   input  wire          m_axi_rvalid,
   output wire          m_axi_rready
);
assign m_axi_awid = 1'b0;    assign m_axi_arid = 1'b0;
assign m_axi_awsize = 3'd5;  assign m_axi_arsize = 3'd5;      // 32 bytes per beat
assign m_axi_awburst = 2'b01; assign m_axi_arburst = 2'b01;   // incrementing
assign m_axi_awlock = 1'b0;  assign m_axi_arlock = 1'b0;
assign m_axi_awcache = 4'b0011; assign m_axi_arcache = 4'b0011;
assign m_axi_awprot = 3'b000; assign m_axi_arprot = 3'b000;
assign m_axi_awqos = 4'd0;   assign m_axi_arqos = 4'd0;
assign m_axi_wstrb = 32'hFFFFFFFF;
ddrb_gen #(.NR(17)) u_gen (
   .clk(aclk), .rstn(aresetn), .calib(calib),
   .s_awaddr(s_axi_awaddr), .s_awvalid(s_axi_awvalid), .s_awready(s_axi_awready),
   .s_wdata(s_axi_wdata), .s_wvalid(s_axi_wvalid), .s_wready(s_axi_wready),
   .s_bresp(s_axi_bresp), .s_bvalid(s_axi_bvalid), .s_bready(s_axi_bready),
   .s_araddr(s_axi_araddr), .s_arvalid(s_axi_arvalid), .s_arready(s_axi_arready),
   .s_rdata(s_axi_rdata), .s_rresp(s_axi_rresp), .s_rvalid(s_axi_rvalid), .s_rready(s_axi_rready),
   .m_awaddr(m_axi_awaddr), .m_awlen(m_axi_awlen), .m_awvalid(m_axi_awvalid), .m_awready(m_axi_awready),
   .m_wdata(m_axi_wdata), .m_wlast(m_axi_wlast), .m_wvalid(m_axi_wvalid), .m_wready(m_axi_wready),
   .m_bresp(m_axi_bresp), .m_bvalid(m_axi_bvalid), .m_bready(m_axi_bready),
   .m_araddr(m_axi_araddr), .m_arlen(m_axi_arlen), .m_arvalid(m_axi_arvalid), .m_arready(m_axi_arready),
   .m_rdata(m_axi_rdata), .m_rresp(m_axi_rresp), .m_rlast(m_axi_rlast), .m_rvalid(m_axi_rvalid), .m_rready(m_axi_rready));
endmodule
