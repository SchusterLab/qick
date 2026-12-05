// Half-band interpolator by 2 for P complex samples per clock (I at [15:0], Q at [31:16] of each
// 32-bit lane, lane 0 the earliest). Output: 2P samples per clock. Output pair q of input sample
// i: (x[i], sat16(round(sum_j C[j] (x[i-j] + x[i+1+j]) / 2^(CW-1)))), the second the midpoint
// between x[i] and x[i+1]. Symmetric taps with a pre-add, one product per coefficient pair; the
// adder tree registered per level, then the rounding add and the saturation in their own
// stages. Latency 1 + DLY + LAT clocks from din to dout (LAT below); the model is
// slab/sim/qick2_mtbl/mtbl_model.py (hb2x).
// The adder tree stays in the fabric: with use_dsp = "yes" on this module (adders in DSP slices)
// the DSP-to-DSP tree paths missed 1.860 ns by up to 0.087 ns out of context (6 tones); in the
// fabric the block meets it with +0.175 ns, for about 4.5k more LUT.
`timescale 1ns/1ps
module q2_hb2x #(
   parameter int P  = 2,
   parameter int NP = 4,
   parameter int CW = 18,
   parameter logic signed [CW-1:0] C [NP] = '{default: '0}
)(
   input  wire               clk,
   input  wire [P*32-1:0]    din,
   output wire [2*P*32-1:0]  dout
);
localparam int DLY = (NP + P - 1) / P;            // clocks of look-ahead
localparam int M   = P * (2 * DLY + 2);           // samples held
localparam int LV  = $clog2(NP);                  // adder tree levels
localparam int NT  = 1 << LV;
localparam int PW  = CW + 17;                     // product bits
localparam int SWD = PW + LV;                     // sum bits
localparam int LAT = 3 + LV + 2;                  // pre-add, product, product reg, tree, round, saturate
// sample history: xs[M-1] is the newest sample
logic signed [15:0] xi [M], xq [M];
always @(posedge clk) begin
   for (int m = 0; m < M - P; m++) begin xi[m] <= xi[m + P]; xq[m] <= xq[m + P]; end
   for (int l = 0; l < P; l++) begin xi[M - P + l] <= din[32*l +: 16]; xq[M - P + l] <= din[32*l + 16 +: 16]; end
end
initial for (int m = 0; m < M; m++) begin xi[m] = '0; xq[m] = '0; end
genvar q, j, v;
generate for (q = 0; q < P; q++) begin : G_out
   localparam int B = M - P - DLY * P + q;        // position of x[i]
   logic signed [16:0] ai [NP], aq [NP];          // pre-add
   logic signed [PW-1:0] mi [NP], mq [NP], mi2 [NP], mq2 [NP];
   logic signed [SWD-1:0] ti [LV+1][NT], tq [LV+1][NT];
   logic signed [15:0] pi_d [LAT], pq_d [LAT];    // pass-through x[i]
   logic signed [15:0] yi, yq;
   always @(posedge clk) begin
      for (int jj = 0; jj < NP; jj++) begin
         ai[jj] <= xi[B - jj] + xi[B + 1 + jj];
         aq[jj] <= xq[B - jj] + xq[B + 1 + jj];
         mi[jj] <= ai[jj] * C[jj];
         mq[jj] <= aq[jj] * C[jj];
         mi2[jj] <= mi[jj];
         mq2[jj] <= mq[jj];
      end
      pi_d[0] <= xi[B];  pq_d[0] <= xq[B];
      for (int d = 1; d < LAT; d++) begin pi_d[d] <= pi_d[d-1]; pq_d[d] <= pq_d[d-1]; end
   end
   always @* begin
      for (int t = 0; t < NT; t++) begin
         ti[0][t] = (t < NP) ? SWD'(mi2[t]) : '0;
         tq[0][t] = (t < NP) ? SWD'(mq2[t]) : '0;
      end
   end
   for (v = 1; v <= LV; v++) begin : G_lv
      always @(posedge clk)
         for (int t = 0; t < (NT >> v); t++) begin
            ti[v][t] <= ti[v-1][2*t] + ti[v-1][2*t+1];
            tq[v][t] <= tq[v-1][2*t] + tq[v-1][2*t+1];
         end
   end
   function automatic logic signed [15:0] rs(input logic signed [SWD-1:0] s);
      logic signed [SWD-1:0] r;
      r = s >>> (CW - 1);
      rs = (r > 32767) ? 16'sh7FFF : (r < -32768) ? 16'sh8000 : r[15:0];
   endfunction
   logic signed [SWD-1:0] ri, rq;                 // rounded (the constant added), then saturated
   always @(posedge clk) begin
      ri <= ti[LV][0] + (SWD'(1) <<< (CW - 2));  rq <= tq[LV][0] + (SWD'(1) <<< (CW - 2));
      yi <= rs(ri);  yq <= rs(rq);
   end
   assign dout[64*q +: 32]      = {pq_d[LAT-1], pi_d[LAT-1]};
   assign dout[64*q + 32 +: 32] = {yq, yi};
end endgenerate
endmodule
