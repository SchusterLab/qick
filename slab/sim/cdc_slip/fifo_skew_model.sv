// Behavioural stand-in for fifo_dc_axi_xpm (xpm_fifo_async, FWFT) with the one thing RTL simulation
// of the real macro leaves out: each bit of the Gray write pointer reaches its read-side synchroniser
// after its own route delay (DLY0 for bit 0, DLYN for the other bits, fs). Same ports.
`timescale 1fs/1fs
module fifo_dc_axi_xpm #(parameter B = 16, parameter N = 4) (
   input wire wr_rstn, input wire wr_clk, input wire rd_rstn, input wire rd_clk,
   input wire wr_en, input wire [B-1:0] din, input wire rd_en,
   output reg [B-1:0] dout, output wire full, output wire empty);
   localparam A = $clog2(N);
   integer DLY0, DLYN;
   initial begin
      if (!$value$plusargs("dly0=%d", DLY0)) DLY0 = 200000;
      if (!$value$plusargs("dlyn=%d", DLYN)) DLYN = 700000;
   end
   reg [B-1:0] mem [0:N-1];
   reg [A:0] wb = 0, wg = 0, rb = 0, rg = 0;
   reg [A:0] wg_d = 0;
   (* ASYNC_REG = "TRUE" *) reg [A:0] ws1 = 0, ws2 = 0, rs1 = 0, rs2 = 0;
   function [A:0] b2g(input [A:0] b); b2g = b ^ (b >> 1); endfunction
   function [A:0] g2b(input [A:0] g); integer i; begin g2b[A] = g[A]; for (i = A-1; i >= 0; i = i-1) g2b[i] = g2b[i+1] ^ g[i]; end endfunction
   assign full = (b2g(wb) == {~rs2[A:A-1], rs2[A-2:0]});
   always @(posedge wr_clk)
      if (!wr_rstn) begin wb <= 0; wg <= 0; end
      else if (wr_en && !full) begin mem[wb[A-1:0]] <= din; wb <= wb + 1; wg <= b2g(wb + 1); end
   genvar k;
   generate for (k = 0; k <= A; k = k + 1) begin : D
      always @(wg[k]) wg_d[k] <= #((k == 0) ? DLY0 : DLYN) wg[k];
   end endgenerate
   reg ov = 0;
   assign empty = ~ov;
   always @(posedge rd_clk) begin
      ws1 <= wg_d; ws2 <= ws1;
      if (!rd_rstn) begin rb <= 0; rg <= 0; ov <= 0; end
      else if ((!ov || rd_en) && (g2b(ws2) != rb)) begin dout <= mem[rb[A-1:0]]; rb <= rb + 1; rg <= b2g(rb + 1); ov <= 1; end
      else if (rd_en) ov <= 0;
   end
   always @(posedge wr_clk) begin rs1 <= rg; rs2 <= rs1; end
endmodule
