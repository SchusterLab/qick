// QICK II top: an AXI-Lite write port that turns each 32-bit write into one AXI-stream beat
// (the generator's envelope input, s0_axis of axis_sg_b_v1, in the AXI clock). The write is
// answered once the beat has been taken, so software cannot outrun the stream.
//   0x00 DATA   w  one beat
//   0x04 COUNT  r  beats sent since reset
`timescale 1ns/1ps
module q2_axil_stream (
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [15:0]   s_awaddr,
   input  wire          s_awvalid,
   output reg           s_awready,
   input  wire [31:0]   s_wdata,
   input  wire [3:0]    s_wstrb,
   input  wire          s_wvalid,
   output reg           s_wready,
   output wire [1:0]    s_bresp,
   output reg           s_bvalid,
   input  wire          s_bready,
   input  wire [15:0]   s_araddr,
   input  wire          s_arvalid,
   output reg           s_arready,
   output reg  [31:0]   s_rdata,
   output wire [1:0]    s_rresp,
   output reg           s_rvalid,
   input  wire          s_rready,
   output reg  [31:0]   m_tdata,
   output reg           m_tvalid,
   input  wire          m_tready
);
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;
reg [31:0] count = 32'd0;
reg busy = 1'b0;
always_ff @(posedge aclk) begin
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      m_tvalid <= 1'b0; busy <= 1'b0; count <= 32'd0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !busy && !s_bvalid && !s_awready) begin
         s_awready <= 1'b1; s_wready <= 1'b1;
         if (s_awaddr[7:0] == 8'h00) begin
            m_tdata <= s_wdata; m_tvalid <= 1'b1; busy <= 1'b1;
         end else s_bvalid <= 1'b1;
      end
      if (m_tvalid && m_tready) begin
         m_tvalid <= 1'b0; busy <= 1'b0; s_bvalid <= 1'b1; count <= count + 1;
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         s_rdata <= (s_araddr[7:0] == 8'h04) ? count : 32'd0;
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end
endmodule
