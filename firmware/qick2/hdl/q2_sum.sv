// QICK II top: the sum of K tones on one DAC channel (16 lanes of 16-bit signed samples per
// G clock), saturated to 16 bits, with a sticky "clipped" flag. PIPE plain registers carry
// the generators' words to the sum (the generators sit by the UltraRAM column, the DAC tiles
// on the other side of the device: the registers let the router spread the distance), then
// the registered sum (the adder fed straight from the last plain register) and the saturated
// output. K = 1 has the same registers with no adder, so every channel has the same latency
// whatever its K: PIPE + 2. The clip flag is registered per lane first, so its pulse comes one
// clock after the clipped word (it only feeds the sticky system flag). Build G had the add,
// the saturation and the 16-lane clip OR in one clock (-0.195 ns, 82 paths).
// OPT = 1 (channels[].output_options, q2_dacopt): `od` (per lane, signed 18: offset + dither) is
// one more term of the sum before the saturation, and raw_en puts raw_w on the output in place of
// the saturated sum (no clip). With od = 0 and raw_en = 0 the output is that of OPT = 0, bit for
// bit and with the same latency. OPT = 0 leaves the inputs unconnected. rnd14 (with od carrying
// +2): the output is the sum rounded to a multiple of 4, ties to an even multiple (to 8k), within
// +-32764: s = sum + 2; q = floor(s / 4), less 1 when s is a multiple of 4 (a tie) and q is odd;
// out = 4 q. Odd-symmetric and without the amplitude bias that ties away from zero would add.
`timescale 1ns/1ps
module q2_sum #(
   parameter int K = 1,
   parameter int L = 16,
   parameter int PIPE = 2,
   parameter int OPT = 0
)(
   input  wire              clk,
   input  wire [K*L*16-1:0] din,
   output reg  [L*16-1:0]   dout,
   output reg               clip,     // one clock, a clock after each clipped output word
   input  wire [L*18-1:0]   od,       // OPT = 1 only
   input  wire              raw_en,
   input  wire              rnd14,
   input  wire [L*16-1:0]   raw_w
);
localparam int SW0 = 16 + ((K > 1) ? $clog2(K) : 0);
localparam int SW = OPT ? (((SW0 > 18) ? SW0 : 18) + 1) : SW0;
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
      if (OPT) a = a + SW'($signed(od[18*j +: 18]));
      s_r[j] <= a;
   end
end
reg raw_r = 1'b0, r14_r = 1'b0;
reg [L*16-1:0] raw_wr;
always_ff @(posedge clk) begin
   raw_r <= OPT ? raw_en : 1'b0;
   r14_r <= OPT ? rnd14 : 1'b0;
   raw_wr <= OPT ? raw_w : '0;
end
always_ff @(posedge clk) begin
   for (int j = 0; j < L; j++) begin
      if (OPT && raw_r) begin
         dout[16*j +: 16] <= raw_wr[16*j +: 16];
         c_r[j] <= 1'b0;
      end else if (OPT && r14_r) begin
         // q = floor(s / 4) - tie (tie: s mod 4 = 0 and q odd) only clears q's odd bit, so
         // 4 q = {s[15:3], s[2] & |s[1:0], 00}; q > 8191 is s >= 32768, q < -8191 is s <= -32764
         // (no subtraction or compare after one: timing at 537.6 MHz)
         logic hi, lo;
         hi = (s_r[j] > 32767);
         lo = (s_r[j] <= -32764);
         dout[16*j +: 16] <= hi ? 16'sh7FFC : lo ? 16'sh8004 : {s_r[j][15:3], s_r[j][2] & |s_r[j][1:0], 2'b00};
         c_r[j] <= hi || lo;
      end else begin
         dout[16*j +: 16] <= (s_r[j] > 32767) ? 16'sh7FFF : (s_r[j] < -32768) ? 16'sh8000 : s_r[j][15:0];
         c_r[j] <= (s_r[j] > 32767) || (s_r[j] < -32768);
      end
   end
   clip <= |c_r;
end
endmodule
