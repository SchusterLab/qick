// QICK II multi-tone readout generator: NT tones summed on one real output, 16 samples per
// clock (599.04 MHz, 9.58 GS/s), one pulse stream, a shared envelope with order-2 edges.
// The sample rule is slab/sim/qick2_mtone/mt_model.py (the RTL is bit-exact to it):
//
//   pulse: start (ev_valid, at most one per clock), nclk whole clocks, tone mask, gain G,
//          common phase php; a start ends the pulse that is playing; idle output 0.
//   tone k (registers tf, tph, tg): theta_k = f_k (t + j) + phi_k + php  (mod 2^32), where t
//          is the sample time of lane 0 of the input clock (16 x clocks since time zero in
//          the wrapper): phase-coherent from time zero, independent of when pulses start.
//          cos_k = candidate-B carrier (quarter-wave RAMB18 table + Taylor correction),
//          x = (sum over the mask of cos_k a_k + 2^16) >> 17.
//   envelope: order-2 gain segments played by a cand_gen_core (BB, RAMPS, GORD 2, outsel 1:
//          its output is the gain itself): rise slots, a flat at ETOP, fall slots. Slot
//          lengths in clocks (0: unused). The fall starts at clock max(nclk - Lf, Lr).
//          eg = (e G + 2^14) >> 15.
//   y = sat16((x eg + 2^14) >> 15), clip = a sample of the word saturated (one clock per
//          word, aligned with dout; the wrapper keeps a sticky flag).
//
// Datapath per tone and lane: one 32-bit add (lane phase from the tone's phase and j f_k,
// the j f_k kept in registers and refreshed every 16 clocks), two ports of one RAMB18,
// one Taylor correction (the half the cosine needs), one DSP (cos x a_k) in a systolic
// cascade (the sum costs no fabric). Per tone: f_k t in 3 DSPs (registered partial products). Shared per lane: e G and
// x eg (2 DSPs).
// Registers tf/tph/tg/sg_*/etop are static: change them only between pulses (j f_k takes
// 16 clocks to follow tf; the slot tables 3 clocks).
`timescale 1ns/1ps
module mt_core
   import cand_gen_pkg::*;
#(
   parameter NT = 6,          // tones (1..8)
   parameter NS = 4           // envelope slots per edge (rise and fall)
)(
   input  wire               clk,
   input  wire [31:0]        t,           // sample time of lane 0 of this clock
   input  wire               ev_valid,
   input  wire [16:0]        ev_nclk,     // 1 .. 65536 clocks
   input  wire [NT-1:0]      ev_mask,
   input  wire [15:0]        ev_gain,
   input  wire [31:0]        ev_phase,
   input  wire [NT*32-1:0]   tf,
   input  wire [NT*32-1:0]   tph,
   input  wire [NT*16-1:0]   tg,
   input  wire [2*NS*16-1:0] sg_g,        // slots 0..NS-1 rise, NS..2NS-1 fall
   input  wire [2*NS*32-1:0] sg_grate,
   input  wire [2*NS*28-1:0] sg_gacc,
   input  wire [2*NS*16-1:0] sg_len,      // clocks, 0 = unused
   input  wire [15:0]        etop,
   output reg  [255:0]       dout,
   output reg                dvalid,
   output reg                clip
);
localparam L   = 16;
localparam NSL = 2 * NS + 1;              // schedule slots: rise 0..NS-1, flat NS, fall NS+1..2NS
localparam SW  = $clog2(NSL + 1);
localparam [SW-1:0] SEND = NSL;           // no slot
localparam PL  = 35;                      // cand_gen_core (BB, RAMPS, SR 0): ev in -> dout (measured)
localparam TH  = 10;                      // lane phase stage (relative to the tone's own time)
localparam CA  = TH + 13;                 // product stage
localparam XS  = CA + 2 + NT - 1;         // x (cascade end) stage
localparam ES  = 2 + PL;                  // envelope word stage
localparam AS  = ((ES > XS) ? ES : XS) + 1;
localparam OUT = AS + 5;

integer i, k;

// ------------------------------------------------------------------ static slot tables
// slot s: length, and the next used slot after s with and without the flat
reg [16:0] slen [0:NSL-1];
reg [SW-1:0] nx_f [0:NSL], nx_n [0:NSL];  // index NSL: before the first slot
reg [17:0] Lr, Lf, sumL;
reg [16:0] ln_f [0:NSL], ln_n [0:NSL];     // length of nx_f[s] / nx_n[s] (0: none or flat)
always @(posedge clk) begin : TAB2
   for (i = 0; i <= NSL; i = i + 1) begin
      ln_f[i] <= (nx_f[i] == SEND || nx_f[i] == NS) ? 17'd0 : slen[nx_f[i]];
      ln_n[i] <= (nx_n[i] == SEND) ? 17'd0 : slen[nx_n[i]];
   end
   sumL <= Lr + Lf;
end
always @(posedge clk) begin : TAB
   reg [17:0] a, b;
   reg [SW-1:0] nf, nn;
   a = 0; b = 0;
   for (i = 0; i < NS; i = i + 1) begin
      a = a + sg_len[16*i +: 16];
      b = b + sg_len[16*(NS+i) +: 16];
   end
   Lr <= a; Lf <= b;
   for (i = 0; i < NSL; i = i + 1)
      slen[i] <= (i < NS) ? {1'b0, sg_len[16*i +: 16]} : (i == NS) ? 17'd0 : {1'b0, sg_len[16*(i-1) +: 16]};
   // next used slot, scanning down from the end
   nf = SEND; nn = SEND;
   for (i = NSL - 1; i >= -1; i = i - 1) begin
      nx_f[(i < 0) ? NSL : i] <= nf;  nx_n[(i < 0) ? NSL : i] <= nn;
      if (i >= 0) begin
         if (i == NS) nf = i;
         else if (((i < NS) ? sg_len[16*i +: 16] : sg_len[16*((i > NS) ? i-1 : 0) +: 16]) != 16'd0) begin
            nf = i; nn = i;
         end
      end
   end
end

// ------------------------------------------------------------------ pulse state (stage 1)
reg         act = 1'b0;                   // this clock is in a pulse
reg  [16:0] rem;                          // clocks of the pulse after this one
reg  [NT-1:0] mask1 = 0;
reg  [15:0] g1 = 0;
reg  [31:0] php1, t1;
reg  [16:0] flen;                         // flat length of the current pulse (clocks)
reg         hasf;                         // flat used
reg  [SW-1:0] sl = SEND;                  // current slot
reg  [16:0] left;                         // clocks left in the slot, this one included
reg         emit = 1'b0;                  // a slot starts in this clock
wire        cont = act && (rem != 17'd0);   // the next clock is in the same pulse
always @(posedge clk) begin : SEQ
   reg [SW-1:0] s0;
   reg [16:0] fl;
   reg hf;
   t1 <= t;
   emit <= 1'b0;
   if (ev_valid) begin
      act <= 1'b1;  rem <= ev_nclk - 1'b1;  mask1 <= ev_mask;  g1 <= ev_gain;  php1 <= ev_phase;
      // the flat is used when nclk > Lr + Lf (one compare, one subtract, in parallel)
      hf = ({1'b0, ev_nclk} > sumL);
      fl = ev_nclk - sumL[16:0];
      flen <= hf ? fl : 17'd0;  hasf <= hf;
      s0 = hf ? nx_f[NSL] : nx_n[NSL];
      sl <= s0;  emit <= (s0 != SEND);
      left <= hf ? ((nx_f[NSL] == NS) ? fl : ln_f[NSL]) : ln_n[NSL];
   end else begin
      act <= cont;  rem <= rem - 1'b1;
      if (!cont) mask1 <= 0;
      if (cont && left == 17'd1 && sl != SEND) begin
         s0 = hasf ? nx_f[sl] : nx_n[sl];
         sl <= s0;  emit <= (s0 != SEND);
         left <= hasf ? ((nx_f[sl] == NS) ? flen : ln_f[sl]) : ln_n[sl];
      end else
         left <= left - 1'b1;
   end
end

// ------------------------------------------------------------------ envelope engine (stage 2 in)
reg         e_v = 1'b0;
reg  [20:0] e_dur;
reg  [15:0] e_g;
reg  [31:0] e_gr;
reg  [27:0] e_ga;
always @(posedge clk) begin : EV
   integer r;
   e_v <= emit;
   r = (sl < NS) ? sl : (sl > NS) ? sl - 1 : 0;
   e_dur <= {((sl == NS) ? flen : slen[sl]), 4'd0};
   e_g  <= (sl == NS) ? etop  : sg_g[16*r +: 16];
   e_gr <= (sl == NS) ? 32'd0 : sg_grate[32*r +: 32];
   e_ga <= (sl == NS) ? 28'd0 : sg_gacc[28*r +: 28];
end
wire [255:0] e_out;
cand_gen_core #(.L(L), .NE(1), .ENV_LAT(3), .COMPAT_HALF(0), .SR(0), .RAMPS(1), .BB(1), .GORD(2),
                .MOD(0), .DURW(21)) env_i (
   .clk(clk), .t(32'd0), .ev_valid(e_v), .ev_sub(4'd0), .ev_dur(e_dur), .ev_pinc(32'd0),
   .ev_phase(32'd0), .ev_gain(e_g), .ev_grate(e_gr), .ev_gacc(e_ga), .ev_frate(48'd0),
   .ev_dc(16'd0), .ev_addr(1'b0), .ev_outsel(2'd1), .ev_hold(1'b0), .ev_toframe(1'b0),
   .mod_freq(32'd0), .mod_phase(32'd0), .mod_amp(16'd0),
   .env_raddr_c(), .env_rdata_c({L*32{1'b0}}), .env_raddr_n(), .env_rdata_n({L*32{1'b0}}),
   .dout(e_out), .dvalid(), .q_valid(), .q());

// ------------------------------------------------------------------ per-tone inputs, delayed by the tone index
// (the systolic sum: tone k works k clocks behind tone 0)
reg [31:0] td [0:NT-1];  reg [31:0] pd [0:NT-1];  reg [NT-1:0] md [0:NT-1];
always @(posedge clk) begin
   td[0] <= t;  pd[0] <= ev_valid ? ev_phase : php1;
   md[0] <= ev_valid ? ev_mask : (cont ? mask1 : {NT{1'b0}});
   for (k = 1; k < NT; k = k + 1) begin td[k] <= td[k-1]; pd[k] <= pd[k-1]; md[k] <= md[k-1]; end
end
// td[k], pd[k], md[k] hold clock c's values in stage 1 + k

(* rom_style = "distributed" *) reg signed [9:0] dkr [0:255];
initial for (i = 0; i < 256; i = i + 1) dkr[i] = dkrom(i);

wire [L*40-1:0] pv [0:NT-1];               // cascade sums, per tone, all lanes

genvar gk, gj;
generate for (gk = 0; gk < NT; gk = gk + 1) begin : G_tone
   // j f_k in registers, refreshed in turn (one lane per clock)
   reg [31:0] jf [0:L-1];
   reg [31:0] facc = 0;  reg [3:0] jc = 0;
   always @(posedge clk) begin
      jf[jc] <= facc;
      facc <= (jc == 4'd15) ? 32'd0 : facc + tf[32*gk +: 32];
      jc <= jc + 1'b1;
   end
   // tone phase at lane 0: f t + phi + php (relative stages; + gk absolute)
   // f t mod 2^32 = fl tl + ((fh tl + fl th) mod 2^15) 2^17  (f = fh 2^17 + fl, t likewise):
   // three registered DSP products, no DSP-to-DSP cascade
   reg [31:0] fr, tr, pa, pp3, pp4, pp5, pp6, pp7;
   reg [16:0] al, bl; reg [14:0] ah, bh;
   reg [33:0] q0, q0r; reg [31:0] q1, q2; reg [14:0] q1r, q2r, s12; reg [31:0] q0s, m7, m8;
   always @(posedge clk) begin
      fr <= tf[32*gk +: 32];  tr <= td[gk];                         // 2
      pa <= tph[32*gk +: 32] + pd[gk];
      al <= fr[16:0];  bl <= tr[16:0];  ah <= fr[31:17];  bh <= tr[31:17];  pp3 <= pa;   // 3
      q0 <= al * bl;  q1 <= ah * bl;  q2 <= al * bh;  pp4 <= pp3;   // 4
      q0r <= q0;  q1r <= q1[14:0];  q2r <= q2[14:0];  pp5 <= pp4;   // 5
      q0s <= q0r[31:0];  s12 <= q1r + q2r;  pp6 <= pp5;             // 6
      m7 <= q0s + {s12, 17'd0};  pp7 <= pp6;                        // 7
      m8 <= m7 + pp7;                                               // 8
   end
   // mask bit to the product stage (CA)
   reg mk [2:CA-1];
   always @(posedge clk) begin
      mk[2] <= md[gk][gk];
      for (i = 3; i <= CA - 1; i = i + 1) mk[i] <= mk[i-1];
   end
   wire signed [15:0] ag = tg[16*gk +: 16];
   for (gj = 0; gj < L; gj = gj + 1) begin : G_lane
      // stage 9: a copy of the tone phase in each lane (one fanout-1 add per copy; the
      // shared register fanned out to 32 loads was the worst routed path at NT 6)
      (* keep = "true" *) reg [31:0] pb;
      reg [31:0] th;
      always @(posedge clk) pb <= m8;                               // 9
      always @(posedge clk) th <= pb + jf[gj];                      // TH = 10
      // TH+1: addresses; TH+2: address register at the RAM
      reg [9:0] ia, ib, iar, ibr; reg [1:0] q7, q7b; reg [7:0] fd7, fd7b;
      always @(posedge clk) begin
         ia <= th[29:20];  ib <= ~th[29:20];  q7 <= th[31:30];  fd7 <= th[19:12];
         iar <= ia;  ibr <= ib;  q7b <= q7;  fd7b <= fd7;
      end
      // TH+3, TH+4: table (both ports, output register); TH+5: fabric register
      (* ram_style = "block" *) reg [16:0] tabl [0:1023];
      integer it;
      initial for (it = 0; it < 1024; it = it + 1) tabl[it] = sintab(it);
      reg [16:0] s0a, c0a, s0b, c0b, s0, c0; reg [1:0] q8, q8b, q9; reg signed [9:0] dk8, dk8b, dk9;
      always @(posedge clk) begin
         s0a <= tabl[iar];  c0a <= tabl[ibr];  s0b <= s0a;  c0b <= c0a;  s0 <= s0b;  c0 <= c0b;
         q8 <= q7b; q8b <= q8; q9 <= q8b;
         dk8 <= dkr[fd7b ^ 8'h80];  dk8b <= dk8;  dk9 <= dk8b;
      end
      // TH+6: the cosine's half: odd quadrant: s0 + r(dk c0top), even: c0 - r(dk s0top)
      reg [16:0] mn6; reg [7:0] ot6; reg signed [9:0] dk6; reg [1:0] q6;
      always @(posedge clk) begin
         mn6 <= q9[0] ? s0 : c0;  ot6 <= q9[0] ? c0[16:9] : s0[16:9];  dk6 <= dk9;  q6 <= q9;
      end
      // TH+7 .. TH+9: dk * ot in LUTs
      (* use_dsp = "no" *) reg signed [12:0] p0, p1, p2, p3;
      (* use_dsp = "no" *) reg signed [16:0] pa8, pb8;
      (* use_dsp = "no" *) reg signed [18:0] z9;
      reg [16:0] mn7, mn8, mn9; reg [1:0] q7c, q8c, q9c;
      always @(posedge clk) begin
         p0 <= dk6 * $signed({1'b0, ot6[1:0]});  p1 <= dk6 * $signed({1'b0, ot6[3:2]});
         p2 <= dk6 * $signed({1'b0, ot6[5:4]});  p3 <= dk6 * $signed({1'b0, ot6[7:6]});
         mn7 <= mn6;  q7c <= q6;
         pa8 <= p0 + (p1 <<< 2);  pb8 <= p2 + (p3 <<< 2);  mn8 <= mn7;  q8c <= q7c;
         z9 <= pa8 + (pb8 <<< 4);  mn9 <= mn8;  q9c <= q8c;
      end
      // TH+10: round; TH+11: apply; TH+12: sign
      reg signed [8:0] cr; reg [16:0] mn10; reg [1:0] q10;
      reg signed [17:0] v11; reg [1:0] q11;
      (* dont_touch = "true" *) reg signed [17:0] cosv;
      always @(posedge clk) begin
         cr <= (z9 + 19'sd512) >>> 10;  mn10 <= mn9;  q10 <= q9c;
         v11 <= q10[0] ? $signed({1'b0, mn10}) + cr : $signed({1'b0, mn10}) - cr;  q11 <= q10;
         cosv <= (q11 == 2'd1 || q11 == 2'd2) ? -v11 : v11;
      end
      // CA: operands; CA+1: product; CA+2: cascade sum
      reg signed [17:0] ca; reg signed [15:0] ak; reg signed [33:0] m; reg signed [39:0] p;
      always @(posedge clk) begin
         ca <= cosv;  ak <= mk[CA-1] ? ag : 16'sd0;
         m <= ca * ak;
      end
      if (gk == 0) begin : G_first
         always @(posedge clk) p <= m + 40'sd65536;            // rounding constant
      end else begin : G_next
         always @(posedge clk) p <= $signed(pv[gk-1][40*gj +: 40]) + m;
      end
      assign pv[gk][40*gj +: 40] = p;
   end
end endgenerate

// ------------------------------------------------------------------ envelope x gain x sum (stage AS ..)
// per-clock pulse gain and activity, from stage 1 to AS
reg [15:0] gd [1:AS]; reg ad [1:AS];
always @(posedge clk) begin
   gd[1] <= ev_valid ? ev_gain : g1;  ad[1] <= ev_valid || cont;
   for (i = 2; i <= AS; i = i + 1) begin gd[i] <= gd[i-1]; ad[i] <= ad[i-1]; end
end
// e (stage ES) and x (stage XS) delayed to stage AS - 1
wire [255:0]  e_a;
wire [L*20-1:0] x_in, x_a;
generate for (gj = 0; gj < L; gj = gj + 1) begin : G_x
   wire signed [39:0] pl = pv[NT-1][40*gj +: 40];
   assign x_in[20*gj +: 20] = pl >>> 17;
end endgenerate
mt_delay #(.W(256),  .D(AS - 1 - ES)) e_dly (.clk(clk), .d(e_out), .q(e_a));
mt_delay #(.W(L*20), .D(AS - 1 - XS)) x_dly (.clk(clk), .d(x_in), .q(x_a));

reg [L-1:0] cl;
generate for (gj = 0; gj < L; gj = gj + 1) begin : G_out
   reg signed [15:0] ea, ga; reg signed [19:0] xa, xb, xc;
   reg signed [31:0] egm; reg signed [16:0] eg; reg signed [36:0] ym, yp;
   reg ac1, ac2;
   always @(posedge clk) begin
      ea <= e_a[16*gj +: 16];  ga <= gd[AS-1];  xa <= x_a[20*gj +: 20];  ac1 <= ad[AS-1];  // AS
      egm <= ea * ga + 32'sd16384;  xb <= xa;  ac2 <= ac1;                                   // AS+1
      eg <= ac2 ? (egm >>> 15) : 17'sd0;  xc <= xb;                                          // AS+2
      ym <= xc * eg;                                                                         // AS+3
      yp <= ym + 37'sd16384;                                                                 // AS+4
   end
   wire signed [21:0] yv = yp >>> 15;
   always @(posedge clk) begin                                                               // AS+5
      dout[16*gj +: 16] <= (yv > 22'sd32767) ? 16'h7fff : (yv < -22'sd32768) ? 16'h8000 : yv[15:0];
      cl[gj] <= (yv > 22'sd32767) || (yv < -22'sd32768);
   end
end endgenerate
reg [AS+5:AS+1] av;
always @(posedge clk) begin
   av[AS+1] <= ad[AS];
   for (i = AS + 2; i <= AS + 5; i = i + 1) av[i] <= av[i-1];
   dvalid <= av[AS+4];
end
always @* clip = |cl;

endmodule

// D-clock delay (D = 0: wire)
module mt_delay #(parameter W = 1, parameter D = 1) (
   input  wire         clk,
   input  wire [W-1:0] d,
   output wire [W-1:0] q
);
generate if (D == 0) begin : G0
   assign q = d;
end else begin : GD
   reg [W-1:0] r [1:D];
   integer i;
   always @(posedge clk) begin
      r[1] <= d;
      for (i = 2; i <= D; i = i + 1) r[i] <= r[i-1];
   end
   assign q = r[D];
end endgenerate
endmodule
