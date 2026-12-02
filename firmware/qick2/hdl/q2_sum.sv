// QICK II top: the sum of K tones on one DAC channel (16 lanes of 16-bit signed samples per
// G clock), saturated to 16 bits, with a sticky "clipped" flag. PIPE plain registers carry
// the generators' words to the sum (the generators sit by the UltraRAM column, the DAC tiles
// on the other side of the device: the registers let the router spread the distance), then
// the input register and the saturated sum. K = 1 has the same registers with no adder, so
// every channel has the same latency whatever its K: PIPE + 2.
`timescale 1ns/1ps
module q2_sum #(
   parameter int K = 1,
   parameter int L = 16,
   parameter int PIPE = 2
)(
   input  wire              clk,
   input  wire [K*L*16-1:0] din,
   output reg  [L*16-1:0]   dout,
   output reg               clip      // one clock per clipped output word
);
localparam int SW = 16 + ((K > 1) ? $clog2(K) : 0);
reg [K*L*16-1:0] d_r;
(* shreg_extract = "no" *) reg [K*L*16-1:0] d_p [PIPE+1];
always_comb d_p[0] = din;
generate for (genvar p = 0; p < PIPE; p++) begin : G_pipe
   always_ff @(posedge clk) d_p[p+1] <= d_p[p];
end endgenerate
always_ff @(posedge clk) d_r <= d_p[PIPE];
logic signed [SW-1:0] s [L];
logic [L-1:0] c;
always_comb begin
   for (int j = 0; j < L; j++) begin
      s[j] = '0;
      for (int k = 0; k < K; k++) s[j] = s[j] + SW'($signed(d_r[(k*L+j)*16 +: 16]));
      c[j] = (s[j] > 32767) || (s[j] < -32768);
   end
end
always_ff @(posedge clk) begin
   for (int j = 0; j < L; j++)
      dout[16*j +: 16] <= (s[j] > 32767) ? 16'sh7FFF : (s[j] < -32768) ? 16'sh8000 : s[j][15:0];
   clip <= |c;
end
endmodule
