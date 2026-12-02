// QICK II top: the sum of K tones on one DAC channel (16 lanes of 16-bit signed samples per
// G clock), saturated to 16 bits, with a sticky "clipped" flag. PIPE plain registers carry
// the generators' words to the sum (the generators sit by the UltraRAM column, the DAC tiles
// on the other side of the device: the registers let the router spread the distance), then
// the registered sum (the adder fed straight from the last plain register) and the saturated
// output. K = 1 has the same registers with no adder, so every channel has the same latency
// whatever its K: PIPE + 2. The clip flag is registered per lane first, so its pulse comes one
// clock after the clipped word (it only feeds the sticky system flag). Build G had the add,
// the saturation and the 16-lane clip OR in one clock (-0.195 ns, 82 paths).
`timescale 1ns/1ps
module q2_sum #(
   parameter int K = 1,
   parameter int L = 16,
   parameter int PIPE = 2
)(
   input  wire              clk,
   input  wire [K*L*16-1:0] din,
   output reg  [L*16-1:0]   dout,
   output reg               clip      // one clock, a clock after each clipped output word
);
localparam int SW = 16 + ((K > 1) ? $clog2(K) : 0);
(* shreg_extract = "no" *) reg [K*L*16-1:0] d_p [PIPE+1];
always_comb d_p[0] = din;
generate for (genvar p = 0; p < PIPE; p++) begin : G_pipe
   always_ff @(posedge clk) d_p[p+1] <= d_p[p];
end endgenerate
logic signed [SW-1:0] s_r [L];
logic [L-1:0] c_r;
always_ff @(posedge clk) begin
   for (int j = 0; j < L; j++) begin
      logic signed [SW-1:0] a;
      a = '0;
      for (int k = 0; k < K; k++) a = a + SW'($signed(d_p[PIPE][(k*L+j)*16 +: 16]));
      s_r[j] <= a;
   end
end
always_ff @(posedge clk) begin
   for (int j = 0; j < L; j++) begin
      dout[16*j +: 16] <= (s_r[j] > 32767) ? 16'sh7FFF : (s_r[j] < -32768) ? 16'sh8000 : s_r[j][15:0];
      c_r[j] <= (s_r[j] > 32767) || (s_r[j] < -32768);
   end
   clip <= |c_r;
end
endmodule
