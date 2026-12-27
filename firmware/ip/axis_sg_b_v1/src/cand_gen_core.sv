// QICK II generator, candidate B: the per-channel datapath (16 samples per clock).
//
// Input: at most one pulse start (event) per clock, with t = the absolute sample time of
// lane 0 of that clock. The core holds the pulse being played ("current") and the one
// starting in this clock ("new"). Every sample is a function of its own pulse's start
// record and its absolute time (gen_model.py states the rules; the RTL is bit-exact to it):
//   phase(n) = floor(((phase0 R + f R n + frate tri(n)) mod 2^48) / R),  R = 2^16,
//   phase0   = f t_abs + phase,   gain(n) = sat16(floor((g R + grate n) / R)).
// The per-clock form is additions of constants (as the player model proves):
//   Phi48 += K, K += 256 frate, F48 += 16 frate (lane 0, per clock);
//   lane j:  Phi48 + j F48 + tri(j) frate  (shift-adds, no multiplier).
// Initial values at the start clock (lane 0 is sample n = -sub):
//   Phi48 = R (f t + phase) + tri(sub+1) frate,  F48 = R f - sub frate,
//   K = 16 F48 + 120 frate,  G = g R - sub grate.
//
// Build options (each can be switched off; off reproduces the earlier core):
//   SR     sample-resolution start (ev_sub) and duration (ev_dur in samples), a second
//          pulse state so that a pulse can end and the next begin inside one clock,
//          envelope aligned to the start sample (per-bank read addresses, one read per
//          bank and state, and a 16-lane rotate per state), hold of the last sample.
//          Off: pulses start on lane 0 and play ceil(dur/16) whole clocks.
//   RAMPS  frequency and gain ramps (above), ramp-end report q (toFrame pulses).
//   GORD   order of the gain ramp (RAMPS only): 1 as above; 2 (default) piecewise-quadratic
//          gain, 32 fractional bits, wrapped to GA = 56 bits:
//            v(n) = (g 2^32 + grate 2^16 n + d2 tri(n)) mod 2^56 (signed),  gain(n) = sat16(v >> 32)
//          d2 = gm 2^ge from ev_gacc = {ge[4:0], gm[22:0] signed}. With d2 = 0 this is the
//          order-1 ramp (no wrap while |grate n| < 2^38). Per clock, as the phase:
//            V += KG, KG += 256 d2, D1 += 16 d2;  lane j: V + j D1 + tri(j) d2;
//            at the start clock (n = -sub): V = g 2^32 - sub grate 2^16 + tri(sub+1) d2,
//            D1 = grate 2^16 - sub d2, KG = 16 D1 + 120 d2.
//   MOD    streaming modulation input on clk (lock blocks: one tone nudged continuously,
//          independent of the pulse table), one value per clock:
//            mod_freq  signed, pinc units (fs / 2^32 per sample): integrated per sample by a
//                      free-running 32-bit accumulator, so a step is phase-continuous;
//            mod_phase signed, 2^-32 turn;   mod_amp signed, gain LSB.
//          Sample j of the output word that a value reaches: phase += A + j mod_freq +
//          mod_phase (mod 2^32), A = 16 x the sum of mod_freq over all earlier clocks;
//          gain = sat16(gain + mod_amp) (clips, does not wrap). Pulse latency unchanged;
//          input to DAC word: gen_model.MOD_LATENCY. Off: no logic, output as before.
//   BB     baseband: no carrier hardware; x = I, or 1.0 (outsel 1: output = gain), or 0;
//          idle samples hold the last sample.
// Pipeline options for in-design timing (each adds clocks of latency and changes nothing
// else; 0 reproduces the earlier core bit for bit; gen_model.latency() adds them up):
//   PIPE_IN   1: a register per lane after the lane's input select (the lane-group copies
//             feed 4 lanes each): +1
//   PIPE_PH   1: the lane phase add split in two, low half and carry registered: +1
//   PIPE_DSP  bit 0: a second input register on the gain product (x * gain); bit 1: on the
//             carrier products (c I, s Q): +1 each
//   PIPE_OUT  1: the saturated sample registered before the output select: +1
// Carrier (BB = 0): quarter-wave sine table (1024 x 17 bits at bin midpoints), one RAMB18
// per lane read on both ports, first-order Taylor correction in LUTs.
// outsel 0 product: x = round(c*I - s*Q, 17)   (18 with COMPAT_HALF: today's half scale)
//        1 dds:     x = round(c*32767, 17)
//        2 input:   x = I
//        3 zero
// y = round(x * gain, 15) + dc, saturated.
`timescale 1ns/1ps
module cand_gen_core
   import cand_gen_pkg::*;
#(
   parameter L           = 16,   // fixed at 16 (lane masks and rotate assume it)
   parameter NE          = 12,
   parameter ENV_LAT     = 3,    // cycles from env_raddr_* to env_rdata_*
   parameter COMPAT_HALF = 0,
   parameter SR          = 0,
   parameter RAMPS       = 0,
   parameter BB          = 0,
   parameter GORD        = 2,    // gain ramp order (RAMPS only): 1 or 2
   parameter MOD         = 0,    // streaming modulation input (mod_*)
   parameter PIPE_IN     = 0,    // pipeline options (above)
   parameter PIPE_PH     = 0,
   parameter PIPE_DSP    = 0,
   parameter PIPE_OUT    = 0,
   parameter FOLD_NEG    = 0,    // 1: the carrier fold's negations precomputed (area only, same output)
   parameter TAY_DSP     = 0,    // 1: the carrier table's correction (both products and their rounding) in
                                 // one DSP per lane instead of LUTs, and the quadrant fold's negation in the
                                 // fold's own adder, short delays in flip-flops. Same output, same latency.
   parameter FOLD_DSP    = 0,    // 1 (needs TAY_DSP = 1, FOLD_NEG = 0): the quadrant fold without LUT adders. Odd quadrants
                                 // read the table with swapped addresses, dk comes with its sign from a block RAM
                                 // (one RAMB18 per two lanes), the correction is added in the carrier DSPs'
                                 // pre-adders and the sign is applied in their ALUs. Same output, same latency.
   parameter TH_DSP      = 0,    // 1 (RAMPS = MOD = PIPE_PH = 0): the lane phase ph + j f in one DSP per lane (lanes 1..15).
                                 // Same output, same latency.
   parameter OS_DDS      = 1,    // 0: outsel 1 (output = carrier, no envelope) not built: it plays as outsel 0
   parameter OS_ENV      = 1,    // 0: outsel 2 (envelope only) and 3 (zero) not built: they play as outsel 0
   parameter HOLD        = 1,    // 0: no hold of the last sample (idle output is 0 whatever ev_hold; SR = BB = 0)
   parameter DURW        = 21
)(
   input  wire               clk,
   input  wire [31:0]        t,           // sample time of lane 0 of this clock
   input  wire               ev_valid,
   input  wire [3:0]         ev_sub,
   input  wire [DURW-1:0]    ev_dur,      // samples, >= 1
   input  wire [31:0]        ev_pinc,
   input  wire [31:0]        ev_phase,
   input  wire [15:0]        ev_gain,
   input  wire [31:0]        ev_grate,
   input  wire [27:0]        ev_gacc,     // order 2: {ge[4:0], gm[22:0]}, d2 = gm 2^ge
   input  wire [47:0]        ev_frate,
   input  wire [15:0]        ev_dc,
   input  wire [NE-1:0]      ev_addr,     // envelope word
   input  wire [1:0]         ev_outsel,
   input  wire               ev_hold,     // idle after this pulse: last sample (1) or 0
   input  wire               ev_toframe,
   // streaming modulation (MOD = 1), every clock
   input  wire [31:0]        mod_freq,
   input  wire [31:0]        mod_phase,
   input  wire [15:0]        mod_amp,
   // envelope memory: bank b holds sample b of every word, {Q16, I16} at [32b +: 32]
   output reg  [L*NE-1:0]    env_raddr_c,
   input  wire [L*32-1:0]    env_rdata_c,
   output reg  [L*NE-1:0]    env_raddr_n,  // second read port (SR only)
   input  wire [L*32-1:0]    env_rdata_n,
   // output
   output reg  [L*16-1:0]    dout,
   output reg                dvalid,
   output reg                q_valid,
   output reg  [31:0]        q
);

localparam FW  = RAMPS ? 48 : 32;            // phase and frequency words (R units with ramps)
localparam G2  = (RAMPS != 0) && (GORD == 2); // piecewise-quadratic gain
localparam GA  = G2 ? 56 : 54;               // gain accumulator: order 1 |g R + grate n| < 2^53 for n < 2^21;
                                             // order 2 wraps mod 2^56 (32 fractional bits)
localparam GRW = G2 ? GA : 32;               // per-clock gain slope word: order 1 grate, order 2 D1
localparam PD  = RAMPS ? 7 : 6;              // prepared values valid in cycle PD after the event
localparam TH  = (RAMPS ? 4 : 3) + PIPE_IN + PIPE_PH;   // lane stage of the lane phase
localparam CA  = TH + 12;                    // lane stage of the carrier (10 + 2 table pipeline stages)
localparam XD  = (PIPE_DSP >> 1) & 1;        // extra carrier-product stage
localparam YD  = PIPE_DSP & 1;               // extra gain-product stage
localparam XS  = CA + 3 + XD;                // lane stage of x
localparam OY  = XS + 4 + YD;                // lane stage of y (CA + 7 without the options)
localparam GT  = G2 ? TH + 1 : TH;           // lane stage of the gain (order 2: one more add)
localparam SC  = (SR != 0) || (BB != 0);     // hold scan at the output
localparam RT  = (SR != 0) ? 3 : 0;          // envelope rotate and select stages
localparam SRX = (TAY_DSP != 0) ? "no" : "yes"; // area option: short delays in flip-flops, not SRLs (a LUT per bit)
localparam EA  = CA - 1 - ENV_LAT - RT;      // lane stage of the envelope address

// ------------------------------------------------------------------ helpers
function automatic integer csd_d(input integer c, input integer pos);   // CSD digit
   integer x, i, d;
   begin
      x = c; d = 0;
      for (i = 0; i <= pos; i = i + 1) begin
         if (x % 2 != 0) begin d = ((x % 4) == 1) ? 1 : -1; x = (x - d) / 2; end
         else begin d = 0; x = x / 2; end
      end
      csd_d = d;
   end
endfunction
function automatic integer csd_pos(input integer c, input integer k);  // k-th non-zero digit
   integer p, n;
   begin
      csd_pos = -1; n = 0;
      for (p = 0; p < 12; p = p + 1)
         if (csd_d(c, p) != 0) begin if (n == k) csd_pos = p; n = n + 1; end
   end
endfunction
function automatic integer csd_sgn(input integer c, input integer k);
   integer p;
   begin p = csd_pos(c, k); csd_sgn = (p < 0) ? 0 : csd_d(c, p); end
endfunction

// constant multiply by shift-adds in two levels without double negation: c = A + sB*B,
// A = 2^top + sa 2^d0 (top is the highest CSD digit, always +), B = 2^b1 + sb 2^b2.
function automatic integer csd_n(input integer c);
   integer p; begin csd_n = 0; for (p = 0; p < 12; p = p + 1) if (csd_d(c, p) != 0) csd_n = csd_n + 1; end
endfunction
function automatic integer pa1(input integer c); begin pa1 = (csd_n(c) >= 1) ? csd_pos(c, csd_n(c) - 1) : -1; end endfunction
function automatic integer pa2(input integer c); begin pa2 = (csd_n(c) >= 2) ? csd_pos(c, 0) : -1; end endfunction
function automatic integer sa2(input integer c); begin sa2 = (csd_n(c) >= 2) ? csd_sgn(c, 0) : 1; end endfunction
function automatic integer pb1(input integer c);
   begin
      if (csd_n(c) == 3) pb1 = csd_pos(c, 1);
      else if (csd_n(c) == 4) pb1 = (csd_sgn(c, 1) == csd_sgn(c, 2) || csd_sgn(c, 1) > 0) ? csd_pos(c, 1) : csd_pos(c, 2);
      else pb1 = -1;
   end
endfunction
function automatic integer pb2(input integer c);
   begin
      if (csd_n(c) == 4) pb2 = (csd_sgn(c, 1) == csd_sgn(c, 2) || csd_sgn(c, 1) > 0) ? csd_pos(c, 2) : csd_pos(c, 1);
      else pb2 = -1;
   end
endfunction
function automatic integer sb2(input integer c);
   begin sb2 = (csd_n(c) == 4 && csd_sgn(c, 1) != csd_sgn(c, 2)) ? -1 : 1; end
endfunction
function automatic integer sbb(input integer c);   // sign with which B is combined
   begin
      if (csd_n(c) == 3) sbb = csd_sgn(c, 1);
      else if (csd_n(c) == 4) sbb = (csd_sgn(c, 1) == csd_sgn(c, 2)) ? csd_sgn(c, 1) : 1;
      else sbb = 1;
   end
endfunction
function automatic [GA-1:0] sh(input [GA-1:0] v, input integer p);   // v * 2^p, 0 if p < 0
   sh = (p < 0) ? {GA{1'b0}} : (v << ((p < 0) ? 0 : p));
endfunction

// ------------------------------------------------------------------ prepare (event -> PD)
// P1: inputs registered
reg            p1_v; reg [3:0] p1_s; reg [DURW-1:0] p1_dur; reg [31:0] p1_pinc, p1_phase, p1_t;
reg [15:0]     p1_g, p1_dc; reg [31:0] p1_gr; reg [47:0] p1_fr; reg [NE-1:0] p1_w;
reg [1:0]      p1_os; reg p1_hold, p1_tf; reg [27:0] p1_ga;
always @(posedge clk) begin
   p1_v <= ev_valid;  p1_s <= (SR != 0) ? ev_sub : 4'd0;  p1_dur <= ev_dur;
   p1_pinc <= ev_pinc;  p1_phase <= ev_phase;  p1_t <= t;
   p1_g <= ev_gain;  p1_dc <= ev_dc;  p1_gr <= (RAMPS != 0) ? ev_grate : 32'd0;
   p1_fr <= (RAMPS != 0) ? ev_frate : 48'd0;  p1_w <= ev_addr;
   p1_os <= ev_outsel;  p1_hold <= (BB != 0) ? 1'b1 : ev_hold;  p1_tf <= ev_toframe;
   p1_ga <= G2 ? ev_gacc : 28'd0;
end
// pass-through fields, delayed P1 -> PD
localparam PW = 1 + 4 + (DURW + 1) + 32 + 48 + 32 + 16 + 16 + NE + 2 + 1;
wire [DURW:0] p1_end = {1'b0, p1_dur} + p1_s;
wire [PW-1:0] p1_pack = {p1_v, p1_s, p1_end, p1_pinc, p1_fr, p1_gr, p1_g, p1_dc, p1_w, p1_os, p1_hold};
(* srl_style = "reg_srl_reg" *) reg  [PW-1:0] pk [2:PD];   // (an SRL's data input has a long setup)
integer k;
always @(posedge clk) begin
   pk[2] <= p1_pack;
   for (k = 3; k <= PD; k = k + 1) pk[k] <= pk[k-1];
end
wire           n_v; wire [3:0] n_s; wire [DURW:0] n_end; wire [31:0] n_pinc; wire [47:0] n_fr;
wire [31:0]    n_gr; wire [15:0] n_g, n_dc; wire [NE-1:0] n_w; wire [1:0] n_os; wire n_hold;
assign {n_v, n_s, n_end, n_pinc, n_fr, n_gr, n_g, n_dc, n_w, n_os, n_hold} = pk[PD];
// The same in cycle PD, computed from pk[PD-1] (no added latency): n_end != 0 and
// n_end > 16, and copies of the valid bit for the groups of registers it selects
// (one register fanned out to every lane-stage-0 select was a long route in the full
// design). keep and dont_touch stop synthesis and opt_design from merging the copies.
wire [DURW:0] p_end = pk[PD-1][PW-1-1-4 -: (DURW+1)];
// n_vr: [0..3] the lane-group registers zc_* (group g) other than [9..12]; [4] the pulse
// state c_phi, c_f, c_k, c_fr, c_gn, c_dc, c_os, c_hold; [5] z_act and zc_w; [6] c_g;
// [7] c_kg, c_gr, c_d2; [8] c_w, c_s, c_rem, c_act; [9..12] zc_g, zc_gr, zc_d2, zc_phi of
// group g. (No initial values, like pk.) n_w1 = n_w + 1, from pk[PD-1].
localparam NG_V = 13;
reg n_nz, n_gt16;
reg [NE-1:0] n_w1;
(* keep = "true", dont_touch = "true" *) reg [NG_V-1:0] n_vr;
always @(posedge clk) begin
   n_nz <= (p_end != 0);  n_gt16 <= (p_end > 16);
   n_vr <= {NG_V{pk[PD-1][PW-1]}};
   n_w1 <= pk[PD-1][2+1 +: NE] + 1'b1;
end

// f t + phase (32x32 -> low 32 bits from three 17x17 partial products), P2..P5.
// Every stage after the products is one two-input add: P3 registers the three products
// (m0r, m1r, m2r); P4 adds one cross term to the low product (ft_a) and the other to the
// phase (ft_b); P5 adds the two. (Summing the cross terms in P3 let synthesis chain the
// m1 DSP's ALU into the m12r DSP's ALU through the cascade, two ALUs in one clock, the
// worst generator path in the full design.) Same value mod 2^32.
reg [33:0] m0, m0r; reg [29:0] m1, m2; reg [14:0] m1r, m2r; reg [31:0] ft_a, ft_b, phi_n5;
reg [31:0] phd2, phd3;
always @(posedge clk) begin
   m0 <= p1_pinc[16:0]  * p1_t[16:0];
   m1 <= p1_pinc[31:17] * p1_t[16:0];
   m2 <= p1_pinc[16:0]  * p1_t[31:17];
   m0r <= m0;  m1r <= m1[14:0];  m2r <= m2[14:0];
   ft_a <= m0r[31:0] + {m1r, 17'd0};
   ft_b <= phd3 + {m2r, 17'd0};
   phi_n5 <= ft_a + ft_b;
   phd2 <= p1_phase;  phd3 <= phd2;
end

reg [FW-1:0] n_phi0, n_phi1, n_f0, n_f1, n_k0, n_k1;
reg [GA-1:0] n_g0, n_g1;
reg [GA-1:0] n_d10, n_d11, n_kg1, n_d2;      // order 2 only
generate if (RAMPS != 0) begin : G_prep_r
   // P2: partial products of sub*frate, tri(sub+1), sub*grate, 120 frate
   reg [47:0] sf_a, sf_b, f120; reg [GA-1:0] sg_a, sg_b; reg [7:0] c8;
   wire [GA-1:0] gr_x = {{(GA-32){p1_gr[31]}}, p1_gr};
   always @(posedge clk) begin
      sf_a <= (p1_s[0] ? p1_fr : 48'd0) + (p1_s[1] ? (p1_fr << 1) : 48'd0);
      sf_b <= (p1_s[2] ? (p1_fr << 2) : 48'd0) + (p1_s[3] ? (p1_fr << 3) : 48'd0);
      sg_a <= (p1_s[0] ? gr_x : {GA{1'b0}}) + (p1_s[1] ? (gr_x << 1) : {GA{1'b0}});
      sg_b <= (p1_s[2] ? (gr_x << 2) : {GA{1'b0}}) + (p1_s[3] ? (gr_x << 3) : {GA{1'b0}});
      c8   <= ({4'd0, p1_s} * ({4'd0, p1_s} + 8'd1)) >> 1;
      f120 <= (p1_fr << 7) - (p1_fr << 3);
   end
   // P3
   wire [47:0] fr2 = pk[2][PW-1-1-4-(DURW+1)-32 -: 48];
   wire [31:0] gr2 = pk[2][PW-1-1-4-(DURW+1)-32-48 -: 32];
   reg [47:0] sf, tp_a, tp_b, tp_c, tp_d, f120_3; reg [GA-1:0] sg;
   always @(posedge clk) begin
      sf <= sf_a + sf_b;  sg <= sg_a + sg_b;  f120_3 <= f120;
      tp_a <= (c8[0] ? fr2 : 48'd0)        + (c8[1] ? (fr2 << 1) : 48'd0);
      tp_b <= (c8[2] ? (fr2 << 2) : 48'd0) + (c8[3] ? (fr2 << 3) : 48'd0);
      tp_c <= (c8[4] ? (fr2 << 4) : 48'd0) + (c8[5] ? (fr2 << 5) : 48'd0);
      tp_d <= (c8[6] ? (fr2 << 6) : 48'd0) + (c8[7] ? (fr2 << 7) : 48'd0);
   end
   // P4
   wire [31:0] pinc3 = pk[3][PW-1-1-4-(DURW+1) -: 32];
   wire [15:0] g3    = pk[3][PW-1-1-4-(DURW+1)-32-48-32 -: 16];
   reg [47:0] f0, tp_ab, tp_cd, f120_4; reg [GA-1:0] g0;
   always @(posedge clk) begin
      f0 <= {pinc3, 16'd0} - sf;
      g0 <= ({{(GA-16){g3[15]}}, g3} << 16) - sg;
      tp_ab <= tp_a + tp_b;  tp_cd <= tp_c + tp_d;  f120_4 <= f120_3;
   end
   // P5
   wire [47:0] fr4 = pk[4][PW-1-1-4-(DURW+1)-32 -: 48];
   wire [31:0] gr4 = pk[4][PW-1-1-4-(DURW+1)-32-48 -: 32];
   reg [47:0] tt, k0, f1, f0_5; reg [GA-1:0] g0_5, g1;
   always @(posedge clk) begin
      tt <= tp_ab + tp_cd;
      k0 <= (f0 << 4) + f120_4;
      f1 <= f0 + (fr4 << 4);  f0_5 <= f0;
      g1 <= g0 + ({{(GA-32){gr4[31]}}, gr4} << 4);  g0_5 <= g0;
   end
   // P6
   wire [47:0] fr5 = pk[5][PW-1-1-4-(DURW+1)-32 -: 48];
   reg [47:0] phi0, k1, k0_6, f1_6, f0_6; reg [GA-1:0] g0_6, g1_6;
   always @(posedge clk) begin
      phi0 <= {phi_n5, 16'd0} + tt;
      k1 <= k0 + (fr5 << 8);  k0_6 <= k0;  f1_6 <= f1;  f0_6 <= f0_5;  g0_6 <= g0_5;  g1_6 <= g1;
   end
   // P7
   always @(posedge clk) begin
      n_phi1 <= phi0 + k0_6;  n_phi0 <= phi0;
      n_k1 <= k1;  n_k0 <= k0_6;  n_f1 <= f1_6;  n_f0 <= f0_6;
   end
   if (!G2) begin : G_pg1
      always @(posedge clk) begin n_g0 <= g0_6;  n_g1 <= g1_6; end
   end else begin : G_pg2
      // order-2 gain start values (stage k = valid with pk[k]); the sub*grate terms above are
      // recomputed here at 56 bits
      wire [3:0]  s2  = pk[2][PW-1-1 -: 4];
      wire [15:0] g3  = pk[3][PW-1-1-4-(DURW+1)-32-48-32 -: 16];
      wire [31:0] gr4 = pk[4][PW-1-1-4-(DURW+1)-32-48 -: 32];
      wire [GA-1:0] gr1x = {{(GA-32){p1_gr[31]}}, p1_gr};
      reg [GA-1:0] d2_2, sd1a, sd1b, sd1, sd2a, sd2b, sd2, tda, tdb, tdc, tdd, tdab, tdcd, td;
      reg [GA-1:0] d2_3, d2_4, d2_5, d2_6, d120, d120_4, d120_5, va, va5, d1s, d1s6, v0, kg0;
      reg [7:0] c8g;
      always @(posedge clk) begin
         // stage 2: d2 = gm 2^ge; partial products of sub*grate; tri(sub+1)
         d2_2 <= {{(GA-23){p1_ga[22]}}, p1_ga[22:0]} << p1_ga[27:23];
         sd1a <= (p1_s[0] ? gr1x : {GA{1'b0}}) + (p1_s[1] ? (gr1x << 1) : {GA{1'b0}});
         sd1b <= (p1_s[2] ? (gr1x << 2) : {GA{1'b0}}) + (p1_s[3] ? (gr1x << 3) : {GA{1'b0}});
         c8g  <= ({4'd0, p1_s} * ({4'd0, p1_s} + 8'd1)) >> 1;
         // stage 3: sub*grate; partial products of sub*d2 and tri(sub+1)*d2; 120 d2
         sd1  <= sd1a + sd1b;
         sd2a <= (s2[0] ? d2_2 : {GA{1'b0}}) + (s2[1] ? (d2_2 << 1) : {GA{1'b0}});
         sd2b <= (s2[2] ? (d2_2 << 2) : {GA{1'b0}}) + (s2[3] ? (d2_2 << 3) : {GA{1'b0}});
         tda  <= (c8g[0] ? d2_2 : {GA{1'b0}})        + (c8g[1] ? (d2_2 << 1) : {GA{1'b0}});
         tdb  <= (c8g[2] ? (d2_2 << 2) : {GA{1'b0}}) + (c8g[3] ? (d2_2 << 3) : {GA{1'b0}});
         tdc  <= (c8g[4] ? (d2_2 << 4) : {GA{1'b0}}) + (c8g[5] ? (d2_2 << 5) : {GA{1'b0}});
         tdd  <= (c8g[6] ? (d2_2 << 6) : {GA{1'b0}}) + (c8g[7] ? (d2_2 << 7) : {GA{1'b0}});
         d120 <= (d2_2 << 7) - (d2_2 << 3);  d2_3 <= d2_2;
         // stage 4: g 2^32 - sub grate 2^16
         va   <= ({{(GA-16){g3[15]}}, g3} << 32) - (sd1 << 16);
         sd2  <= sd2a + sd2b;  tdab <= tda + tdb;  tdcd <= tdc + tdd;  d120_4 <= d120;  d2_4 <= d2_3;
         // stage 5: D1 = grate 2^16 - sub d2; tri(sub+1) d2
         d1s  <= ({{(GA-32){gr4[31]}}, gr4} << 16) - sd2;
         td   <= tdab + tdcd;  va5 <= va;  d120_5 <= d120_4;  d2_5 <= d2_4;
         // stage 6: V, KG of the start clock
         v0   <= va5 + td;  kg0 <= (d1s << 4) + d120_5;  d1s6 <= d1s;  d2_6 <= d2_5;
         // stage 7 (PD): start-clock and next-clock values
         n_g0 <= v0;  n_g1 <= v0 + kg0;  n_kg1 <= kg0 + (d2_6 << 8);
         n_d10 <= d1s6;  n_d11 <= d1s6 + (d2_6 << 4);  n_d2 <= d2_6;
      end
   end
end else begin : G_prep_n
   // P6
   wire [31:0] pinc5 = pk[5][PW-1-1-4-(DURW+1) -: 32];
   wire [31:0] pinc2 = pk[2][PW-1-1-4-(DURW+1) -: 32];
   // n_phi1 = phi_n5 + 16 pinc, summed as phase + 16 pinc (stage 3), + the second cross
   // term (stage 4), + ft_a (stage 5), so stage 6 is a register (phi_n5 -> n_phi1 was a
   // 32-bit add in the full design). Same value mod 2^32.
   reg [31:0] ppd3, ppd4, pp5;
   always @(posedge clk) begin
      ppd3 <= phd2 + (pinc2 << 4);  ppd4 <= ppd3 + {m2r, 17'd0};  pp5 <= ft_a + ppd4;
   end
   always @(posedge clk) begin
      n_phi0 <= phi_n5;  n_phi1 <= pp5;
      n_f0 <= pinc5;  n_f1 <= pinc5;  n_k0 <= 0;  n_k1 <= 0;  n_g0 <= 0;  n_g1 <= 0;
   end
end endgenerate

// ramp-end report: q = floor((frate tri(dur) mod 2^48) / R), fixed latency after the event
generate if (RAMPS != 0) begin : G_q
   reg [DURW-1:0] dd, dmo; reg [41:0] dm, dm2, dm3; reg [40:0] tr; reg [47:0] fq [2:6]; reg [10:0] qv;
   reg [33:0] p00, p00r, p00s; reg [33:0] p01, p10, p01r, p10r;
   reg [33:0] p02, p11, p20, p02r, p11r, p20r;
   reg [30:0] u1; reg [13:0] u2; reg [47:0] vv; reg [13:0] u2r;
   integer kq;
   always @(posedge clk) begin
      dd <= p1_dur;  dmo <= p1_dur - 1'b1;                   // P2
      dm <= dd * dmo;  dm2 <= dm;  dm3 <= dm2;                // P3..P5
      tr <= dm3[41:1];                                        // P6
      fq[2] <= p1_fr;  for (kq = 3; kq <= 6; kq = kq + 1) fq[kq] <= fq[kq-1];
      qv  <= {qv[9:0], p1_v & p1_tf};                         // qv[k] valid in P(2+k)
      p00 <= fq[6][16:0] * tr[16:0];          p01 <= fq[6][16:0] * tr[33:17];     // P7
      p10 <= fq[6][33:17] * tr[16:0];         p02 <= fq[6][16:0] * {10'd0, tr[40:34]};
      p11 <= fq[6][33:17] * tr[33:17];        p20 <= {3'd0, fq[6][47:34]} * tr[16:0];
      p00r <= p00; p01r <= p01; p10r <= p10; p02r <= p02; p11r <= p11; p20r <= p20;   // P8
      u1 <= p01r[30:0] + p10r[30:0];  u2 <= p02r[13:0] + p11r[13:0] + p20r[13:0];  p00s <= p00r;  // P9
      vv <= {14'd0, p00s} + {u1, 17'd0};  u2r <= u2;          // P10
      q  <= (vv + {u2r, 34'd0}) >> 16;                        // P11
      q_valid <= qv[8];
   end
end else begin : G_noq
   always @(posedge clk) begin q_valid <= 1'b0; q <= 32'd0; end
end endgenerate

// ------------------------------------------------------------------ pulse states (cycle PD)
reg            c_act = 1'b0;
reg signed [DURW+1:0] c_rem = 0;
reg [FW-1:0]   c_phi, c_f, c_k; reg [47:0] c_fr; reg [GA-1:0] c_g; reg [GRW-1:0] c_gr;
reg [GA-1:0]   c_kg, c_d2;                    // order 2 only
reg [15:0]     c_gn, c_dc; reg [NE-1:0] c_w; reg [3:0] c_s; reg [1:0] c_os; reg c_hold = 1'b0;

// lane-stage 0 registers, one copy per group of four lanes (fan-out)
localparam NG = 4;
reg [FW-1:0]   zc_phi [0:NG-1], zc_f [0:NG-1], zn_phi [0:NG-1], zn_f [0:NG-1];
reg [47:0]     zc_fr [0:NG-1], zn_fr [0:NG-1];
reg [GA-1:0]   zc_g [0:NG-1], zn_g [0:NG-1];
reg [GRW-1:0]  zc_gr [0:NG-1], zn_gr [0:NG-1];
reg [GA-1:0]   zc_d2 [0:NG-1], zn_d2 [0:NG-1];   // order 2 only
reg [15:0]     zc_gn [0:NG-1], zn_gn [0:NG-1], zc_dc [0:NG-1], zn_dc [0:NG-1];
reg [1:0]      zc_os [0:NG-1], zn_os [0:NG-1];
reg            zc_hold [0:NG-1], zn_hold [0:NG-1];
reg [NE-1:0]   zc_w, zn_w; reg [3:0] zc_s, zn_s;
reg [L-1:0]    z_own, z_act;

// streaming modulation: input register, phase accumulator, one copy per lane group
localparam MDA = GT + 3;                     // delay of mod_amp to the gain stage GT+1 (see the lane)
reg [31:0] m1_f = 0, m1_p = 0, macc = 0; reg [15:0] m1_a = 0;
reg [31:0] zm_ap [0:NG-1], zm_f [0:NG-1]; reg [15:0] zm_a [0:NG-1];
reg [15:0] zm_ad [0:NG-1][1:MDA];
generate if (MOD != 0) begin : G_mod
   integer gm, km;
   always @(posedge clk) begin
      m1_f <= mod_freq;  m1_p <= mod_phase;  m1_a <= mod_amp;
      macc <= macc + (m1_f << 4);                     // A of the next clock
      for (gm = 0; gm < NG; gm = gm + 1) begin
         zm_ap[gm] <= macc + m1_p;  zm_f[gm] <= m1_f;  zm_a[gm] <= m1_a;
         zm_ad[gm][1] <= zm_a[gm];
         for (km = 2; km <= MDA; km = km + 1) zm_ad[gm][km] <= zm_ad[gm][km-1];
      end
   end
end endgenerate

integer gq, jj;
always @(posedge clk) begin
   // lane ownership and activity of this clock
   for (jj = 0; jj < L; jj = jj + 1) begin
      if (SR != 0) begin
         z_own[jj] <= n_v && (jj >= n_s);
         z_act[jj] <= (n_v && (jj >= n_s)) ? (jj < n_end) : (c_act && (c_rem > jj));
      end else begin
         z_own[jj] <= 1'b0;
         z_act[jj] <= n_vr[5] ? n_nz : c_act;
      end
   end
   // values of both states for this clock (SR = 0: one state, new if it starts)
   for (gq = 0; gq < NG; gq = gq + 1) begin
      if (SR == 0 && n_vr[gq]) begin
         zc_f[gq] <= n_f0; zc_fr[gq] <= n_fr;
         zc_gn[gq] <= n_g; zc_dc[gq] <= n_dc; zc_os[gq] <= n_os; zc_hold[gq] <= n_hold;
      end else begin
         zc_f[gq] <= c_f; zc_fr[gq] <= c_fr;
         zc_gn[gq] <= c_gn; zc_dc[gq] <= c_dc; zc_os[gq] <= c_os; zc_hold[gq] <= c_hold;
      end
      if (SR == 0 && n_vr[9+gq]) begin
         zc_phi[gq] <= n_phi0; zc_g[gq] <= n_g0; zc_gr[gq] <= G2 ? n_d10 : n_gr; zc_d2[gq] <= n_d2;
      end else begin
         zc_phi[gq] <= c_phi; zc_g[gq] <= c_g; zc_gr[gq] <= c_gr; zc_d2[gq] <= c_d2;
      end
      zn_phi[gq] <= n_phi0; zn_f[gq] <= n_f0; zn_fr[gq] <= n_fr; zn_g[gq] <= n_g0;
      zn_gr[gq] <= G2 ? n_d10 : n_gr; zn_gn[gq] <= n_g; zn_dc[gq] <= n_dc; zn_os[gq] <= n_os; zn_hold[gq] <= n_hold;
      zn_d2[gq] <= n_d2;
   end
   if (SR == 0 && n_vr[5]) begin zc_w <= n_w; zc_s <= 4'd0; end
   else begin zc_w <= c_w; zc_s <= c_s; end
   zn_w <= n_w;  zn_s <= n_s;
   // advance the current state by one clock, or take the new one (advanced past its start clock)
   // (one copy of the valid bit per group of state registers, see n_vr)
   if (n_vr[4]) begin
      c_phi <= n_phi1; c_f <= n_f1; c_k <= n_k1; c_fr <= n_fr;
      c_gn <= n_g; c_dc <= n_dc; c_os <= n_os; c_hold <= n_hold;
   end else begin
      c_phi <= (RAMPS != 0) ? (c_phi + c_k) : (c_phi + (c_f << 4));
      c_f <= c_f + (c_fr << 4);  c_k <= c_k + (c_fr << 8);
   end
   if (n_vr[6]) c_g <= n_g1;
   else if (G2) c_g <= c_g + c_kg;
   else c_g <= c_g + ({{(GA-32){c_gr[GRW-1]}}, c_gr} << 4);
   if (n_vr[7]) begin
      c_gr <= G2 ? n_d11 : n_gr;  c_kg <= n_kg1;  c_d2 <= n_d2;
   end else if (G2) begin
      c_kg <= c_kg + (c_d2 << 8);  c_gr <= c_gr + (c_d2 << 4);
   end
   if (n_vr[8]) begin
      c_w <= n_w1; c_s <= n_s;
      c_rem <= $signed({1'b0, n_end}) - 16;  c_act <= n_gt16;
   end else begin
      c_w <= c_w + 1'b1;
      c_rem <= c_rem - 16;  c_act <= c_act && (c_rem > 16);
   end
end

// ------------------------------------------------------------------ per-lane delay of z
// lane stage numbering: z_* valid in stage 0
reg [NE-1:0] dcw [1:EA]; reg [3:0] dcs [1:EA]; reg [NE-1:0] dnw [1:EA]; reg [3:0] dns [1:EA];
always @(posedge clk) begin
   dcw[1] <= zc_w; dcs[1] <= zc_s; dnw[1] <= zn_w; dns[1] <= zn_s;
   for (k = 2; k <= EA; k = k + 1) begin dcw[k] <= dcw[k-1]; dcs[k] <= dcs[k-1]; dnw[k] <= dnw[k-1]; dns[k] <= dns[k-1]; end
end
// envelope read addresses (stage EA): bank b of state X is read at w_X - [b >= 16 - s_X]
integer bb;
always @(posedge clk) begin
   for (bb = 0; bb < L; bb = bb + 1) begin
      env_raddr_c[bb*NE +: NE] <= ((SR != 0) && (bb + dcs[EA-1] >= L)) ? dcw[EA-1] - 1'b1 : dcw[EA-1];
      env_raddr_n[bb*NE +: NE] <= ((SR != 0) && (bb + dns[EA-1] >= L)) ? dnw[EA-1] - 1'b1 : dnw[EA-1];
   end
end
// rotate (lane j <- bank (j - s) mod 16) and select by owner: valid in stage CA-1
reg [3:0] rcs [EA:CA]; reg [3:0] rns [EA:CA];
reg [L-1:0] down [1:CA+12], dact [1:CA+12];
always @(posedge clk) begin
   rcs[EA] <= dcs[EA-1]; rns[EA] <= dns[EA-1];
   for (k = EA+1; k <= CA; k = k + 1) begin rcs[k] <= rcs[k-1]; rns[k] <= rns[k-1]; end
   down[1] <= z_own; dact[1] <= z_act;
   for (k = 2; k <= CA+12; k = k + 1) begin down[k] <= down[k-1]; dact[k] <= dact[k-1]; end
end
wire [L*32-1:0] env_lane;
generate if (SR != 0) begin : G_rot
   reg [L*32-1:0] rc1, rn1, rc2, rn2, sel;
   // rotate amounts, one copy per output lane (one copy fanned out to all 512 select bits
   // was a long route); keep and dont_touch stop synthesis and opt from merging the copies.
   // They exist only with SR != 0.
   (* keep = "true", dont_touch = "true" *) reg [1:0] rcl [0:L-1], rnl [0:L-1], rch [0:L-1], rnh [0:L-1];
   integer jr;
   always @(posedge clk) begin
      for (jr = 0; jr < L; jr = jr + 1) begin
         rcl[jr] <= rcs[EA+ENV_LAT-1][1:0];  rnl[jr] <= rns[EA+ENV_LAT-1][1:0];   // = r?s[EA+ENV_LAT]
         rch[jr] <= rcs[EA+ENV_LAT][3:2];    rnh[jr] <= rns[EA+ENV_LAT][3:2];     // = r?s[EA+ENV_LAT+1]
      end
      for (jr = 0; jr < L; jr = jr + 1) begin
         rc1[32*jr +: 32] <= env_rdata_c[32*((jr - rcl[jr] + L) % L) +: 32];
         rn1[32*jr +: 32] <= env_rdata_n[32*((jr - rnl[jr] + L) % L) +: 32];
      end
      for (jr = 0; jr < L; jr = jr + 1) begin
         rc2[32*jr +: 32] <= rc1[32*((jr - 4*rch[jr] + L) % L) +: 32];
         rn2[32*jr +: 32] <= rn1[32*((jr - 4*rnh[jr] + L) % L) +: 32];
      end
      for (jr = 0; jr < L; jr = jr + 1)
         sel[32*jr +: 32] <= down[CA-2][jr] ? rn2[32*jr +: 32] : rc2[32*jr +: 32];
   end
   assign env_lane = sel;
end else begin : G_norot
   assign env_lane = env_rdata_c;
end endgenerate

// residual-phase constant: dk[d] = round(d * pi), d = -128..127, in LUTs
// dk * d for a 2-bit digit d, from dk and 3 dk (a select, no multiply)
function automatic signed [12:0] dsel(input signed [9:0] dk, input signed [11:0] dk3, input [1:0] d);
   case (d)
      2'd0: dsel = 13'sd0;
      2'd1: dsel = dk;
      2'd2: dsel = dk <<< 1;
      default: dsel = dk3;
   endcase
endfunction
(* rom_style = "distributed" *) reg signed [9:0] dkr [0:255];
integer ii;
initial for (ii = 0; ii < 256; ii = ii + 1) dkr[ii] = dkrom(ii);

wire [L*16-1:0] ysat_all; wire [L-1:0] hold_all;

// FOLD_DSP: dk with the sign of the lane's quadrant, {q[0], d} -> q[0] ? dk[d] : -dk[d], two lanes per block RAM
// (address register in the lane, two cycles)
wire [L*9-1:0] kaddr;  wire [L*10-1:0] kdata;
genvar jk;
generate if (FOLD_DSP != 0) begin : G_dkr
   for (jk = 0; jk < L; jk = jk + 2) begin : G_p
      (* ram_style = "block" *) reg [9:0] rom [0:511];
      reg [9:0] a3, b3, a4, b4;
      integer ik;
      initial for (ik = 0; ik < 512; ik = ik + 1) rom[ik] = (ik >= 256) ? dkrom(ik[7:0]) : -dkrom(ik[7:0]);
      always @(posedge clk) begin
         a3 <= rom[kaddr[9*jk +: 9]];  b3 <= rom[kaddr[9*jk+9 +: 9]];  a4 <= a3;  b4 <= b3;
      end
      assign kdata[10*jk +: 20] = {b4, a4};
   end
end else begin : G_nodkr
   assign kaddr = '0;  assign kdata = '0;
end endgenerate
initial begin
   if (FOLD_DSP != 0 && (TAY_DSP == 0 || FOLD_NEG != 0 || PIPE_DSP[1])) $fatal(1, "cand_gen_core: FOLD_DSP needs TAY_DSP = 1, FOLD_NEG = 0, PIPE_DSP bit 1 = 0");
   if (TH_DSP != 0 && (RAMPS != 0 || MOD != 0 || PIPE_PH != 0)) $fatal(1, "cand_gen_core: TH_DSP needs RAMPS = MOD = PIPE_PH = 0");
end

genvar j;
generate for (j = 0; j < L; j = j + 1) begin : G_lane
   localparam integer G = j / 4;
   // shift-add constants: j (frequency, gain) and tri(j) (ramp)
   localparam integer TJ = j * (j - 1) / 2;
   localparam integer JA1 = pa1(j), JA2 = pa2(j), JSA = sa2(j), JB1 = pb1(j), JB2 = pb2(j), JSB2 = sb2(j), JSB = sbb(j);
   localparam integer TA1 = pa1(TJ), TA2 = pa2(TJ), TSA = sa2(TJ), TB1 = pb1(TJ), TB2 = pb2(TJ), TSB2 = sb2(TJ), TSB = sbb(TJ);
   // stage 1: owner select, first partial sums (PIPE_IN: the selected values registered
   // first, one copy per lane, and everything below one stage later)
   wire own = z_own[j];
   wire [FW-1:0] fx_s  = own ? zn_f[G]   : zc_f[G];
   wire [FW-1:0] phx_s = own ? zn_phi[G] : zc_phi[G];
   wire [47:0]   frx_s = own ? zn_fr[G]  : zc_fr[G];
   wire [GA-1:0] gx_s  = own ? zn_g[G]   : zc_g[G];
   wire [GRW-1:0] grx_s = own ? zn_gr[G] : zc_gr[G];
   wire [GA-1:0] d2x_s = own ? zn_d2[G] : zc_d2[G];
   wire [1:0]    osx_s = own ? zn_os[G] : zc_os[G];
   wire [15:0]   dcx_s = own ? zn_dc[G] : zc_dc[G];
   wire          hdx_s = own ? zn_hold[G] : zc_hold[G];
   wire [15:0]   gnx_s = own ? zn_gn[G] : zc_gn[G];
   wire [FW-1:0] fx, phx; wire [47:0] frx; wire [GA-1:0] gx, d2x; wire [GRW-1:0] grx_w;
   wire [1:0] osx; wire [15:0] dcx, gnx; wire hdx;
   if (PIPE_IN != 0) begin : G_pin
      // per-lane copies: lanes of one group read the same zc_* registers, so these are
      // equal across lanes and would be merged without dont_touch
      (* keep = "true", dont_touch = "true" *) reg [FW-1:0] fx_r, phx_r;
      (* keep = "true", dont_touch = "true" *) reg [47:0] frx_r;
      (* keep = "true", dont_touch = "true" *) reg [GA-1:0] gx_r, d2x_r;
      (* keep = "true", dont_touch = "true" *) reg [GRW-1:0] grx_r;
      (* keep = "true", dont_touch = "true" *) reg [1:0] osx_r;
      (* keep = "true", dont_touch = "true" *) reg [15:0] dcx_r, gnx_r;
      (* keep = "true", dont_touch = "true" *) reg hdx_r;
      always @(posedge clk) begin
         fx_r <= fx_s; phx_r <= phx_s; frx_r <= frx_s; gx_r <= gx_s; grx_r <= grx_s; d2x_r <= d2x_s;
         osx_r <= osx_s; dcx_r <= dcx_s; hdx_r <= hdx_s; gnx_r <= gnx_s;
      end
      assign fx = fx_r; assign phx = phx_r; assign frx = frx_r; assign gx = gx_r; assign grx_w = grx_r;
      assign d2x = d2x_r; assign osx = osx_r; assign dcx = dcx_r; assign hdx = hdx_r; assign gnx = gnx_r;
   end else begin : G_npin
      assign fx = fx_s; assign phx = phx_s; assign frx = frx_s; assign gx = gx_s; assign grx_w = grx_s;
      assign d2x = d2x_s; assign osx = osx_s; assign dcx = dcx_s; assign hdx = hdx_s; assign gnx = gnx_s;
   end
   wire signed [GA-1:0] grx = $signed(grx_w);   // sign-extended (order 1)
   reg [FW-1:0] f1, f3, f2;
   (* shreg_extract = SRX *) reg [FW-1:0] ph1, ph2;
   // modulation phase of this lane, A + p + j m, ready one stage after the zm values
   // (three stages: j m in two, then the add); added where ph2 is only a register
   wire [FW-1:0] mphx;
   if (MOD != 0) begin : G_lmod
      reg [31:0] mf1, mf3, mf2, ma1, ma2, mph;
      always @(posedge clk) begin
         mf1 <= (JSA > 0) ? sh(zm_f[G], JA1) + sh(zm_f[G], JA2) : sh(zm_f[G], JA1) - sh(zm_f[G], JA2);
         mf3 <= sh(zm_f[G], JB1);  ma1 <= zm_ap[G];
         mf2 <= (JSB > 0) ? mf1 + mf3 : mf1 - mf3;  ma2 <= ma1;
         mph <= ma2 + mf2;
      end
      reg [31:0] mphd;               // PIPE_IN: one stage later, as ph1
      always @(posedge clk) mphd <= mph;
      wire [31:0] mphs = (PIPE_IN != 0) ? mphd : mph;
      assign mphx = (FW == 48) ? {mphs, 16'd0} : mphs;
   end else begin : G_lnomod
      assign mphx = {FW{1'b0}};
   end
   reg [15:0] os_dc1; reg [1:0] os1; reg hold1; reg [15:0] gn1;
   always @(posedge clk) begin
      f1  <= (JSA > 0) ? sh(fx, JA1) + sh(fx, JA2) : sh(fx, JA1) - sh(fx, JA2);
      f3  <= sh(fx, JB1);
      ph1 <= phx;
      os1 <= osx;
      os_dc1 <= dcx;
      hold1 <= hdx;
      gn1 <= gnx;
      // stage 2
      f2 <= (JSB > 0) ? f1 + f3 : f1 - f3;  ph2 <= (MOD != 0) ? ph1 + mphx : ph1;
   end
   reg [31:0] th;
   reg [15:0] gain_th;            // gain of this lane, valid in stage GT
   if (RAMPS != 0) begin : G_r
      reg [47:0] ta, tb, ts, ts3, u;  reg [GA-1:0] g1, g3, gg1, g2, gg2, gj;
      always @(posedge clk) begin
         ta <= (TSA > 0) ? sh(frx, TA1) + sh(frx, TA2) : sh(frx, TA1) - sh(frx, TA2);
         tb <= (TSB2 > 0) ? sh(frx, TB1) + sh(frx, TB2) : sh(frx, TB1) - sh(frx, TB2);
         g1 <= (JSA > 0) ? sh(grx, JA1) + sh(grx, JA2) : sh(grx, JA1) - sh(grx, JA2);
         g3 <= sh(grx, JB1);  gg1 <= gx;
         // stage 2
         ts <= (TSB > 0) ? ta + tb : ta - tb;  g2 <= (JSB > 0) ? g1 + g3 : g1 - g3;  gg2 <= gg1;
         // stage 3
         u  <= ph2 + f2;  ts3 <= ts;
      end
      if (PIPE_PH == 0) begin : G_ph0
         always @(posedge clk) th <= (u + ts3) >> 16;            // stage 4
      end else begin : G_ph1
         // stage 4: low 24 bits and their carry; stage 5: high 24 bits plus the carry
         reg [24:0] lo; reg [23:0] hu, ht;
         always @(posedge clk) begin
            lo <= {1'b0, u[23:0]} + {1'b0, ts3[23:0]};  hu <= u[47:24];  ht <= ts3[47:24];
            th <= {hu + ht + lo[24], lo[23:16]};
         end
      end
      if (!G2) begin : G_g1
         always @(posedge clk) gj <= gg2 + g2;                  // stage 3
         wire signed [GA-17:0] gsh = $signed(gj) >>> 16;
         reg [15:0] gsat;                                       // stage 4 (+ PIPE_PH)
         always @(posedge clk) gsat <= (gsh > 32767) ? 16'h7fff : (gsh < -32768) ? 16'h8000 : gsh[15:0];
         if (PIPE_PH != 0) begin : G_gd always @(posedge clk) gain_th <= gsat; end
         else begin : G_gn always @(*) gain_th = gsat; end
      end else begin : G_g2
         // tri(j) d2 by shift-adds, as tri(j) frate above
         reg [GA-1:0] tga, tgb, tgs, tgs3, gu;
         always @(posedge clk) begin
            tga <= (TSA > 0) ? sh(d2x, TA1) + sh(d2x, TA2) : sh(d2x, TA1) - sh(d2x, TA2);   // stage 1
            tgb <= (TSB2 > 0) ? sh(d2x, TB1) + sh(d2x, TB2) : sh(d2x, TB1) - sh(d2x, TB2);
            tgs <= (TSB > 0) ? tga + tgb : tga - tgb;                                         // stage 2
            gu <= gg2 + g2;  tgs3 <= tgs;                                                     // stage 3
            gj <= gu + tgs3;                                                                  // stage 4
         end
         wire signed [GA-33:0] gsh = $signed(gj) >>> 32;
         reg [15:0] gsat;                                       // stage 5 (+ PIPE_PH)
         always @(posedge clk) gsat <= (gsh > 32767) ? 16'h7fff : (gsh < -32768) ? 16'h8000 : gsh[15:0];
         if (PIPE_PH != 0) begin : G_gd always @(posedge clk) gain_th <= gsat; end
         else begin : G_gn always @(*) gain_th = gsat; end
      end
   end else begin : G_nr
      reg [15:0] gn2;
      always @(posedge clk) gn2 <= gn1;
      if (TH_DSP != 0 && j != 0) begin : G_phd
         // ph + j f mod 2^32 = (ph + 2^26 (j f[31:26] mod 64)) + j f[25:0]: the first sum is six bits
         // of adder behind six LUTs, the rest one DSP (A, C, M and P registers: stages 1..3)
         function automatic [5:0] jhi(input [5:0] h); jhi = h * j; endfunction
         reg [31:0] pc1;  wire [47:0] pth;
         always @(posedge clk) pc1 <= {phx[31:26] + jhi(fx[31:26]), phx[25:0]};
         cand_gen_dsp #(.AREG(1), .PRE(0), .CASC(0)) u_th (.clk(clk), .a({1'b0, fx[25:0]}), .d(27'd0), .b(18'(j)), .c({16'd0, pc1}),
                                                           .neg(1'b0), .pcin(48'd0), .p(pth), .pcout());
         always @(*) th = pth[31:0];
         always @(posedge clk) gain_th <= gn2;
      end else if (PIPE_PH == 0) begin : G_ph0
         always @(posedge clk) begin
            th <= ph2 + f2;        // stage 3
            gain_th <= gn2;
         end
      end else begin : G_ph1
         // stage 3: low 16 bits and their carry; stage 4: high 16 bits plus the carry
         reg [16:0] lo; reg [15:0] hp, hf, gn3;
         always @(posedge clk) begin
            lo <= {1'b0, ph2[15:0]} + {1'b0, f2[15:0]};  hp <= ph2[31:16];  hf <= f2[31:16];  gn3 <= gn2;
            th <= {hp + hf + lo[16], lo[15:0]};
            gain_th <= gn3;
         end
      end
   end
   // delays to the stages that use them
   localparam S2 = 2 + PIPE_IN;              // stage of osd/dcd/hd's first element (os1 + 1)
   reg [1:0]  osd  [S2:XS];
   reg [15:0] dcd  [S2:OY-1];
   reg        hd   [S2:OY];
   reg [15:0] gd   [GT+1:XS];
   // MOD: gain + mod_amp in two stages (a per-lane copy of the offset, the 17-bit sum at
   // GT+2, the clip into gd[GT+3]); the shared delay line may become an SRL, whose slow
   // output then feeds only this register
   reg signed [15:0] mal; reg signed [16:0] gms;
   always @(posedge clk) begin mal <= zm_ad[G][MDA-1]; gms <= $signed(gd[GT+1]) + mal; end
   always @(posedge clk) begin
      osd[S2] <= (OS_DDS != 0) ? os1 : (os1 & 2'd2); dcd[S2] <= os_dc1; hd[S2] <= hold1;
      for (k = S2+1; k <= XS; k = k + 1) osd[k] <= osd[k-1];
      for (k = S2+1; k <= OY-1; k = k + 1) dcd[k] <= dcd[k-1];
      for (k = S2+1; k <= OY; k = k + 1) hd[k] <= hd[k-1];
      gd[GT+1] <= gain_th;
      for (k = GT+2; k <= XS; k = k + 1) gd[k] <= gd[k-1];
      if (MOD != 0)                              // gain + mod_amp, clipped
         gd[GT+3] <= (gms > 17'sd32767) ? 16'h7fff : (gms < -17'sd32768) ? 16'h8000 : gms[15:0];
   end
   wire signed [15:0] ei = env_lane[32*j +: 16];
   wire signed [15:0] eq = env_lane[32*j+16 +: 16];
   reg signed [15:0] e1, e2, e3, e4, e5;
   always @(posedge clk) begin e1 <= ei; e2 <= e1; e3 <= e2; e4 <= e3; e5 <= e4; end
   wire signed [15:0] ex = (XD != 0) ? e5 : e4;         // I at stage XS
   wire signed [17:0] x;
   if (BB == 0 && FOLD_DSP != 0) begin : G_carf
      // The carrier of G_car below, with the fold's adders inside the DSPs. With q the quadrant, s and c the table
      // at the address a and at its complement, r(v) = floor((v + 512) / 1024):
      //   s' = s + r(dk c), c' = c - r(dk s); cos = c', -s', -c', s' and sin = s', c', -s', -c' for q = 0..3.
      // u = (q[0] ? s : c) and v the other one, by address. dkq = q[0] ? dk : -dk, f(w) = floor((dkq w + 511 + q[0]) / 1024):
      // f = r(dk w) for odd q and -r(dk w) for even q (-floor((x + 512) / 1024) = floor((-x + 511) / 1024)), so
      //   cos = (q[1] ^ q[0] ? -1 : 1) (u + f(v)),  sin = (q[1] ? -1 : 1) (v - f(u)).
      reg [9:0] iu, iv, iur, ivr; reg [1:0] qd [TH+1:CA]; reg [7:0] fd7; reg [8:0] kad;
      (* ram_style = "block" *) reg [16:0] tabl [0:1023];
      integer it;
      initial for (it = 0; it < 1024; it = it + 1) tabl[it] = sintab(it);
      reg [16:0] u3, v3, u4, v4;
      (* shreg_extract = "yes", srl_style = "reg_srl_reg" *) reg [16:0] ud [TH+5:TH+9], vd [TH+5:CA-1];     // long enough for SRLs
      wire signed [9:0] dk4;                               // stage TH+4 (G_dkr)
      assign kaddr[9*j +: 9] = kad;  assign dk4 = kdata[10*j +: 10];
      reg signed [9:0] dkd, dkb;
      (* use_dsp = "yes" *) reg signed [26:0] ta;
      (* use_dsp = "yes" *) reg signed [36:0] tm;
      (* use_dsp = "yes" *) reg signed [37:0] tp;
      reg signed [8:0] fv9, fv10, fu9, fu10;               // f(v), f(u) from stage TH+9
      always @(posedge clk) begin
         iu <= th[29:20] ^ {10{~th[30]}};  iv <= th[29:20] ^ {10{th[30]}};  fd7 <= th[19:12];      // TH+1
         iur <= iu;  ivr <= iv;  kad <= {qd[TH+1][0], ~fd7[7], fd7[6:0]};                          // TH+2
         u3 <= tabl[iur];  v3 <= tabl[ivr];  u4 <= u3;  v4 <= v3;                                  // TH+3, TH+4
         qd[TH+1] <= th[31:30];
         for (k = TH+2; k <= CA; k = k + 1) qd[k] <= qd[k-1];
         ud[TH+5] <= u4;  vd[TH+5] <= v4;
         for (k = TH+6; k <= TH+9; k = k + 1) ud[k] <= ud[k-1];
         for (k = TH+6; k <= CA-1; k = k + 1) vd[k] <= vd[k-1];
         dkd <= dk4;                                                                               // TH+5
         dkb <= dkd;  ta <= {1'b0, ud[TH+5][16:9], 10'd0, vd[TH+5][16:9]};                         // TH+6
         tm <= ta * dkb;                                                                           // TH+7
         // in each 18-bit field the rounding term 511 + q[0] and 2^17, which keeps the low field positive
         tp <= tm + $signed({2'b00, {2{1'b1, 7'd0, qd[TH+7][0], {9{~qd[TH+7][0]}}}}});             // TH+8
         fv9 <= $signed({~tp[17], tp[16:10]});  fu9 <= $signed({~tp[35], tp[34:28]});              // TH+9
         fv10 <= fv9;  fu10 <= fu9;
      end
      // CA .. XS: x = c I - s Q, both DSPs with pre-adder and the sign in the ALU, cascaded. Their registers, stage by stage:
      //   TH+10  A1 = u              TH+11  A2 = u, D = f(v), A1 = f(u)
      //   CA     AD = u + f(v), B = I, A2 = f(u), D = v, B1 = Q      CA+1  M, C = rounding, sign; AD = v - f(u), B2 = Q
      //   CA+2   P = C +- M, second M, its sign                      XS    P = PCIN -+ M
      wire signed [15:0] iw = (osd[CA-1] == 2'd1) ? 16'sd32767 : ei, qw = (osd[CA-1] == 2'd1) ? 16'sd0 : eq;
      reg cn, snn;  always @(posedge clk) begin cn <= qd[CA-1][1] ^ qd[CA-1][0];  snn <= ~qd[CA][1]; end
      wire half1 = (COMPAT_HALF != 0) && (osd[CA] == 2'd0), half19 = (COMPAT_HALF != 0) && (osd[XS] == 2'd0);
      wire [47:0] pcas, pp2;
      cand_gen_dsp #(.AREG(2), .PRE(1), .CASC(0)) u_c (.clk(clk), .a({10'd0, ud[TH+9]}), .d(27'(fv10)), .b(18'(iw)), .c(half1 ? 48'd131072 : 48'd65536),
                                                       .neg(cn), .pcin(48'd0), .p(), .pcout(pcas));
      cand_gen_dsp #(.AREG(2), .BREG(2), .PRE(2), .CASC(1)) u_s (.clk(clk), .a(27'(fu10)), .d({10'd0, vd[CA-1]}), .b(18'(qw)), .c(48'd0),
                                                       .neg(snn), .pcin(pcas), .p(pp2), .pcout());
      assign x = (OS_ENV != 0 && osd[XS] == 2'd2) ? $signed({{2{ex[15]}}, ex}) : (OS_ENV != 0 && osd[XS] == 2'd3) ? 18'sd0 :
                 half19 ? pp2[35:18] : pp2[34:17];
   end else if (BB == 0) begin : G_car
      // TH+1: addresses (fabric); TH+2: address register at the RAM (no logic in front of
      // the RAM, so the route to a distant RAMB18 has the whole cycle)
      reg [9:0] ia, ib, iar, ibr; reg [1:0] q7, q7b; reg [7:0] fd7, fd7b;
      always @(posedge clk) begin
         ia <= th[29:20];  ib <= ~th[29:20];  q7 <= th[31:30];  fd7 <= th[19:12];
         iar <= ia;  ibr <= ib;  q7b <= q7;  fd7b <= fd7;
      end
      // TH+3, TH+4: table read (two ports of one RAMB18, with its output register);
      // TH+5: fabric register after the RAM; dk lookup alongside
      (* ram_style = "block" *) reg [16:0] tabl [0:1023];
      integer it;
      initial for (it = 0; it < 1024; it = it + 1) tabl[it] = sintab(it);
      reg [16:0] s0a, c0a, s0b, c0b, s0, c0; reg [1:0] q8, q8b, q9; reg signed [9:0] dk8, dk8b;
      // dk and 3 dk, one copy for the cos-side products (cp) and one for the sin side (sp):
      // each product dk * (2-bit digit) is then a 4-way select (dk9 into eight 10 x 2
      // multiplies was a near-critical path in the full design). Same values.
      always @(posedge clk) begin
         s0a <= tabl[iar];  c0a <= tabl[ibr];  s0b <= s0a;  c0b <= c0a;  s0 <= s0b;  c0 <= c0b;
         q8 <= q7b; q8b <= q8; q9 <= q8b;
         dk8 <= dkr[fd7b ^ 8'h80];  dk8b <= dk8;
      end
      // TH+6 .. TH+8: Taylor products dk * (top 8 bits of the other value)
      reg signed [8:0] csr, ccr; (* shreg_extract = SRX *) reg [16:0] s12, c12; reg [1:0] q12;
      (* shreg_extract = SRX *) reg [16:0] s9b, c9b, s9c, c9c, s10, c10; reg [1:0] q9b, q9c, q10;
      if (TAY_DSP != 0) begin : G_tdsp
         // TH+6 .. TH+8: both products share dk, so one DSP forms dk * (c + s 2^18), c and s the
         // top 8 bits of the tables' values. The added constant holds, in each 18-bit field, the
         // rounding half (512) and 2^17, which keeps the low field positive (|dk c| + 512 < 2^17):
         // no borrow into the high field. Bits [17:10] of a field, the top one inverted, are the
         // rounded correction (csr, ccr) exactly.
         localparam signed [37:0] TPC = {2'b00, 18'd131584, 18'd131584};   // 2^17 + 512 in each field
         reg signed [9:0] dkd, dkb;
         (* use_dsp = "yes" *) reg signed [26:0] ta;
         (* use_dsp = "yes" *) reg signed [36:0] tm;
         (* use_dsp = "yes" *) reg signed [37:0] tp;
         always @(posedge clk) begin
            dkd <= dk8b;                                      // TH+5
            dkb <= dkd;  ta <= {1'b0, s0[16:9], 10'd0, c0[16:9]};   // TH+6 (A, B registers)
            tm <= ta * dkb;                                   // TH+7
            tp <= tm + TPC;                                 // TH+8
            csr <= $signed({~tp[17], tp[16:10]});             // TH+9
            ccr <= $signed({~tp[35], tp[34:28]});
         end
      end else begin : G_tlut
      (* keep = "true", dont_touch = "true" *) reg signed [9:0]  dk9c, dk9s;
      (* keep = "true", dont_touch = "true" *) reg signed [11:0] dk3c, dk3s;
      (* use_dsp = "no" *) reg signed [12:0] cp0, cp1, cp2, cp3, sp0, sp1, sp2, sp3;
      (* use_dsp = "no" *) reg signed [16:0] csa, csb, cca, ccb;
      (* use_dsp = "no" *) reg signed [18:0] cs, cc;
      always @(posedge clk) begin
         dk9c <= dk8b;  dk9s <= dk8b;
         dk3c <= 12'sd3 * dk8b;  dk3s <= 12'sd3 * dk8b;
         cp0 <= dsel(dk9c, dk3c, c0[10:9]);   cp1 <= dsel(dk9c, dk3c, c0[12:11]);
         cp2 <= dsel(dk9c, dk3c, c0[14:13]);  cp3 <= dsel(dk9c, dk3c, c0[16:15]);
         sp0 <= dsel(dk9s, dk3s, s0[10:9]);   sp1 <= dsel(dk9s, dk3s, s0[12:11]);
         sp2 <= dsel(dk9s, dk3s, s0[14:13]);  sp3 <= dsel(dk9s, dk3s, s0[16:15]);
         csa <= cp0 + (cp1 <<< 2);  csb <= cp2 + (cp3 <<< 2);
         cca <= sp0 + (sp1 <<< 2);  ccb <= sp2 + (sp3 <<< 2);
         cs <= csa + (csb <<< 4);   cc <= cca + (ccb <<< 4);
         csr <= (cs + 19'sd512) >>> 10;  ccr <= (cc + 19'sd512) >>> 10;   // TH+9
      end
      end
      // TH+9: round the correction; TH+10: apply it; TH+11: quadrant folding
      always @(posedge clk) begin
         s9b <= s0; c9b <= c0; q9b <= q9;
         s9c <= s9b; c9c <= c9b; q9c <= q9b;
         s10 <= s9c; c10 <= c9c; q10 <= q9c;
         s12 <= s10; c12 <= c10; q12 <= q10;
      end
      reg signed [17:0] s11, c11;
      // quadrant: one copy for cosv, one for sinv (each drives 18 select bits)
      (* keep = "true", dont_touch = "true" *) reg [1:0] q11c, q11s;
      always @(posedge clk) begin
         s11 <= $signed({1'b0, s12}) + csr;
         c11 <= $signed({1'b0, c12}) - ccr;
         q11c <= q12;  q11s <= q12;
      end
      // FOLD_NEG: -s11 and -c11 formed beside s11 and c11 (from -s12 and -c12, registered a
      // stage earlier), so the fold below is a select only
      wire signed [17:0] ns11w, nc11w;
      if (FOLD_NEG != 0) begin : G_fneg
         reg signed [17:0] ns12, nc12, ns11, nc11;
         always @(posedge clk) begin
            ns12 <= -$signed({1'b0, s10});  nc12 <= -$signed({1'b0, c10});
            ns11 <= ns12 - csr;             nc11 <= nc12 + ccr;
         end
         assign ns11w = ns11;  assign nc11w = nc11;
      end else begin : G_fnn
         assign ns11w = -s11;  assign nc11w = -c11;
      end
      // fold result kept in fabric: otherwise synthesis pulls cosv/sinv and ca/sa into the
      // DSP's A1/A2 registers and the fold's negation (3 CARRY8) feeds the DSP A port
      (* dont_touch = "true" *) reg signed [17:0] cosv, sinv;
      if (TAY_DSP != 0) begin : G_fold1
         // cosv = c, -s, -c, s and sinv = s, c, -s, -c for q = 0..3: select, invert and carry in
         wire cn = q11c[1] ^ q11c[0], sn = q11s[1];
         always @(posedge clk) begin
            cosv <= ((q11c[0] ? s11 : c11) ^ {18{cn}}) + {17'd0, cn};
            sinv <= ((q11s[0] ? c11 : s11) ^ {18{sn}}) + {17'd0, sn};
         end
      end else begin : G_fold2
      always @(posedge clk) begin
         case (q11c)
            2'd0: cosv <=  c11;
            2'd1: cosv <= ns11w;
            2'd2: cosv <= nc11w;
            2'd3: cosv <=  s11;
         endcase
         case (q11s)
            2'd0: sinv <=  s11;
            2'd1: sinv <=  c11;
            2'd2: sinv <= ns11w;
            2'd3: sinv <= nc11w;
         endcase
      end
      end
      // CA .. XS: x = c*I - s*Q (two DSPs, cascade), rounded (XD: a second input register)
      reg signed [17:0] ca, sa, sa2; reg signed [15:0] ia1, qa1, qa2;
      reg signed [34:0] pm1, pm2, pp1, pp2, rk1;
      wire signed [17:0] cam, sam; wire signed [15:0] iam, qam;
      if (XD != 0) begin : G_xd
         reg signed [17:0] cab, sab; reg signed [15:0] iab, qab;
         always @(posedge clk) begin cab <= ca; sab <= sa; iab <= ia1; qab <= qa1; end
         assign cam = cab; assign sam = sab; assign iam = iab; assign qam = qab;
      end else begin : G_nxd
         assign cam = ca; assign sam = sa; assign iam = ia1; assign qam = qa1;
      end
      wire half19 = (COMPAT_HALF != 0) && (osd[XS] == 2'd0);
      always @(posedge clk) begin
         ca <= cosv; sa <= sinv;
         ia1 <= (osd[CA-1] == 2'd1) ? 16'sd32767 : ei;
         qa1 <= (osd[CA-1] == 2'd1) ? 16'sd0     : eq;
         // rounding constant registered (DSP C register): no LUT in front of the C port
         rk1 <= ((COMPAT_HALF != 0) && (osd[CA+XD] == 2'd0)) ? 35'sd131072 : 35'sd65536;
         pm1 <= cam * iam;       sa2 <= sam;  qa2 <= qam;
         pp1 <= pm1 + rk1;
         pm2 <= sa2 * qa2;
         pp2 <= pp1 - pm2;
      end
      assign x = (OS_ENV != 0 && osd[XS] == 2'd2) ? $signed({{2{ex[15]}}, ex}) : (OS_ENV != 0 && osd[XS] == 2'd3) ? 18'sd0 :
                 half19 ? (pp2 >>> 18) : (pp2 >>> 17);
   end else begin : G_bb
      assign x = (osd[XS] == 2'd1) ? 18'sd32768 : (osd[XS] == 2'd3) ? 18'sd0 : $signed({{2{ex[15]}}, ex});
   end
   // XS+1 .. OY-1: y = round(x * gain, 15) (YD: a second input register)
   reg signed [17:0] xa; reg signed [15:0] ga; reg signed [33:0] ym, yp;
   wire signed [17:0] xam; wire signed [15:0] gam;
   if (YD != 0) begin : G_yd
      reg signed [17:0] xab; reg signed [15:0] gab;
      always @(posedge clk) begin xab <= xa; gab <= ga; end
      assign xam = xab; assign gam = gab;
   end else begin : G_nyd
      assign xam = xa; assign gam = ga;
   end
   always @(posedge clk) begin
      xa <= x;
      ga <= gd[XS];
      ym <= xam * gam;
      yp <= ym + 34'sd16384;
   end
   // OY: dc offset; saturation (PIPE_OUT: the saturated sample and the hold bit registered)
   reg signed [19:0] y;
   always @(posedge clk) y <= (yp >>> 15) + $signed(dcd[OY-1]);
   wire yov = (y[19:15] != {5{y[19]}});       // outside 16 bits: 7fff or 8000 by the sign
   wire [15:0] ysat = yov ? {y[19], {15{~y[19]}}} : y[15:0];
   if (PIPE_OUT != 0) begin : G_pout
      reg [15:0] ysr; reg hr;
      always @(posedge clk) begin ysr <= ysat; hr <= hd[OY]; end
      assign ysat_all[16*j +: 16] = ysr;  assign hold_all[j] = hr;
   end else begin : G_npout
      assign ysat_all[16*j +: 16] = ysat;  assign hold_all[j] = hd[OY];
   end
end endgenerate

// ------------------------------------------------------------------ output (CA+8, or CA+11 with scan)
generate if (!SC && HOLD == 0) begin : G_outz
   (* keep = "true", dont_touch = "true" *) reg [L-1:0] dact_o;
   integer jo;
   always @(posedge clk) begin
      dact_o <= dact[OY-1+PIPE_OUT];
      for (jo = 0; jo < L; jo = jo + 1) dout[16*jo +: 16] <= dact_o[jo] ? ysat_all[16*jo +: 16] : 16'd0;
      dvalid <= |dact_o;
   end
end else if (!SC) begin : G_out
   // One copy per lane of the held sample (last_r, last_h) and of the lane-active bit
   // (with SR = 0 all 16 bits of dact are equal and synthesis would keep one register for
   // all 256 output bits); keep and dont_touch stop synthesis and opt from merging the copies.
   (* keep = "true", dont_touch = "true" *) reg [15:0] last_rl [0:L-1];
   (* keep = "true", dont_touch = "true" *) reg [L-1:0] last_hl = 0;
   (* keep = "true", dont_touch = "true" *) reg [L-1:0] dact_o;
   integer jo;
   initial for (jo = 0; jo < L; jo = jo + 1) last_rl[jo] = 16'd0;
   always @(posedge clk) begin
      dact_o <= dact[OY-1+PIPE_OUT];
      for (jo = 0; jo < L; jo = jo + 1) begin
         dout[16*jo +: 16] <= dact_o[jo] ? ysat_all[16*jo +: 16] : (last_hl[jo] ? last_rl[jo] : 16'd0);
         if (dact_o[L-1]) begin last_rl[jo] <= ysat_all[16*(L-1) +: 16]; last_hl[jo] <= hold_all[L-1]; end
      end
      dvalid <= |dact_o;
   end
end else begin : G_scan
   // idle lane = the sample of the nearest active lane below it (if its pulse holds), else
   // the carry from earlier clocks; prefix scan over the 16 lanes in two stages
   reg [L*16-1:0] ys8, ys9, ys10; reg [L-1:0] a8, a9, a10;
   reg [L*16-1:0] v9, v10; reg [L-1:0] h9, h10;
   reg [15:0] carry = 16'd0;
   integer js;
   always @(posedge clk) begin
      ys8 <= ysat_all;  a8 <= dact[OY+PIPE_OUT];
   end
   // stage CA+9: distances 1 and 2 (combine with earlier lanes, later wins)
   reg [L*16-1:0] vz8; reg [L-1:0] hz8;
   always @(posedge clk) begin
      for (js = 0; js < L; js = js + 1) begin
         vz8[16*js +: 16] <= hold_all[js] ? ysat_all[16*js +: 16] : 16'd0;
         hz8[js] <= dact[OY+PIPE_OUT][js];
      end
   end
   always @(posedge clk) begin : S9
      reg [L*16-1:0] v1; reg [L-1:0] h1;
      for (js = 0; js < L; js = js + 1) begin
         if (js >= 1 && !hz8[js]) begin v1[16*js +: 16] = vz8[16*(js-1) +: 16]; h1[js] = hz8[js-1]; end
         else begin v1[16*js +: 16] = vz8[16*js +: 16]; h1[js] = hz8[js]; end
      end
      for (js = 0; js < L; js = js + 1) begin
         if (js >= 2 && !h1[js]) begin v9[16*js +: 16] <= v1[16*(js-2) +: 16]; h9[js] <= h1[js-2]; end
         else begin v9[16*js +: 16] <= v1[16*js +: 16]; h9[js] <= h1[js]; end
      end
      ys9 <= ys8; a9 <= a8;
   end
   // stage CA+10: distances 4 and 8 -> inclusive prefix (value of the last active lane <= j)
   always @(posedge clk) begin : S10
      reg [L*16-1:0] v2; reg [L-1:0] h2;
      for (js = 0; js < L; js = js + 1) begin
         if (js >= 4 && !h9[js]) begin v2[16*js +: 16] = v9[16*(js-4) +: 16]; h2[js] = h9[js-4]; end
         else begin v2[16*js +: 16] = v9[16*js +: 16]; h2[js] = h9[js]; end
      end
      for (js = 0; js < L; js = js + 1) begin
         if (js >= 8 && !h2[js]) begin v10[16*js +: 16] <= v2[16*(js-8) +: 16]; h10[js] <= h2[js-8]; end
         else begin v10[16*js +: 16] <= v2[16*js +: 16]; h10[js] <= h2[js]; end
      end
      ys10 <= ys9; a10 <= a9;
   end
   // stage CA+11: output; the carry is the inclusive prefix at lane 15
   always @(posedge clk) begin
      for (js = 0; js < L; js = js + 1)
         dout[16*js +: 16] <= a10[js] ? ys10[16*js +: 16] :
                              (js >= 1 && h10[js-1]) ? v10[16*(js-1) +: 16] : carry;
      if (h10[L-1]) carry <= v10[16*(L-1) +: 16];
      dvalid <= |a10;
   end
end endgenerate

endmodule

// One DSP48E2, every register on: p = c + a b, or with the pre-adder c +- (d + a) b (PRE = 1), c +- (d - a) b (PRE = 2);
// CASC = 1: pcin in place of c. Written as the primitive because synthesis does not map the
// add-or-subtract form with a pre-adder and a cascade onto the registers.
// Cycles to p: a AREG + PRE's one + 2, d and b (BREG = 1, no pre-adder) 3 resp. BREG + 2, c and neg 2, pcin 1.
module cand_gen_dsp #(parameter AREG = 1, BREG = 1, PRE = 0, CASC = 0)(
   input  wire        clk,
   input  wire [26:0] a, d,
   input  wire [17:0] b,
   input  wire [47:0] c,
   input  wire        neg,        // 1: subtract the product
   input  wire [47:0] pcin,
   output wire [47:0] p, pcout
);
DSP48E2 #(.AMULTSEL(PRE != 0 ? "AD" : "A"), .AREG(AREG), .ACASCREG(AREG), .BREG(BREG), .BCASCREG(BREG), .CREG(CASC ? 0 : 1), .DREG(PRE != 0), .ADREG(PRE != 0),
          .MREG(1), .PREG(1), .ALUMODEREG(1), .OPMODEREG(0), .INMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0), .USE_MULT("MULTIPLY")) dsp (
   .CLK(clk), .A({{3{a[26]}}, a}), .B(b), .C(c), .D(d), .P(p), .PCIN(pcin), .PCOUT(pcout),
   .OPMODE(CASC ? 9'b00_001_01_01 : 9'b00_011_01_01), .ALUMODE({2'b00, neg, neg}), .INMODE(PRE == 2 ? 5'b01100 : PRE == 1 ? 5'b00100 : 5'b00000),
   .CARRYIN(1'b0), .CARRYINSEL(3'd0), .ACIN(30'd0), .BCIN(18'd0), .CARRYCASCIN(1'b0), .MULTSIGNIN(1'b0),
   .CEA1(1'b1), .CEA2(1'b1), .CEAD(1'b1), .CEALUMODE(1'b1), .CEB1(1'b1), .CEB2(1'b1), .CEC(1'b1), .CECARRYIN(1'b1), .CECTRL(1'b1), .CED(1'b1),
   .CEINMODE(1'b1), .CEM(1'b1), .CEP(1'b1),
   .RSTA(1'b0), .RSTALLCARRYIN(1'b0), .RSTALUMODE(1'b0), .RSTB(1'b0), .RSTC(1'b0), .RSTCTRL(1'b0), .RSTD(1'b0), .RSTINMODE(1'b0), .RSTM(1'b0), .RSTP(1'b0),
   .ACOUT(), .BCOUT(), .CARRYCASCOUT(), .MULTSIGNOUT(), .CARRYOUT(), .OVERFLOW(), .PATTERNBDETECT(), .PATTERNDETECT(), .UNDERFLOW(), .XOROUT());
endmodule
