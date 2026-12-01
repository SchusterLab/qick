// QICK II top: the sum of K tones on one DAC channel (16 lanes of 16-bit signed samples per
// G clock), saturated to 16 bits, with a sticky "clipped" flag. Two registers: inputs, then
// the saturated sum. K = 1 is the same two registers with no adder, so every channel has
// the same latency whatever its K.
`timescale 1ns/1ps
module q2_sum #(
   parameter int K = 1,
   parameter int L = 16
)(
   input  wire              clk,
   input  wire [K*L*16-1:0] din,
   output reg  [L*16-1:0]   dout,
   output reg               clip      // one clock per clipped output word
);
localparam int SW = 16 + ((K > 1) ? $clog2(K) : 0);
reg [K*L*16-1:0] d_r;
always_ff @(posedge clk) d_r <= din;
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
