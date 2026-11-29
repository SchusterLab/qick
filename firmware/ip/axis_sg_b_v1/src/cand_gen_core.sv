// QICK II generator, candidate B: the per-channel datapath behind the pulse state.
//
// Inputs are the pulse state of the current word (stage s): active, sample time of lane 0,
// envelope address and the pulse parameters. Every output word is a pure function of
// these and of the envelope word: lane j has phase pinc*(t + j) + phase (mod 2^32), with no
// phase accumulator. The front end (cand_gen.sv: pulse table; axis_sg_b_v1.sv: today's
// wave FIFO) decides what is active.
//
// Carrier: quarter-wave sine table (1024 x 17 bits at bin midpoints), one RAMB18 per lane
// read on both ports, first-order Taylor correction in LUTs (four 10x2 partial products,
// two adder levels, rounding add, correction add: one stage each).
// outsel 0 product: x = round(c*I - s*Q, 17)   (18 with COMPAT_HALF: today's half scale)
//        1 dds:     x = round(c*32767, 17)      (full scale, as today)
//        2 input:   x = I                       (envelope alone, as today)
//        3 zero
// y = round(x * g, 15) + dc, saturated. Idle output: zero, or the last active sample of
// lane L-1 on every lane (stdy_last), as axis_signal_gen_v6.
// Output word for state cycle s appears at s+24 (dout, dvalid).
`timescale 1ns/1ps
module cand_gen_core
   import cand_gen_pkg::*;
#(
   parameter L           = 16,
   parameter NE          = 12,
   parameter ENV_LAT     = 3,    // cycles from env_raddr to env_rdata
   parameter COMPAT_HALF = 0
)(
   input  wire               clk,
   // pulse state, stage s
   input  wire               act,
   input  wire [31:0]        tcnt,
   input  wire [NE-1:0]      eaddr,
   input  wire [31:0]        pinc,
   input  wire [31:0]        phase,
   input  wire [15:0]        gain,
   input  wire [15:0]        dc,
   input  wire [1:0]         outsel,
   input  wire               stdy_last,
   // envelope memory read port
   output wire [NE-1:0]      env_raddr,
   input  wire [L*32-1:0]    env_rdata,   // lane j: {Q16, I16} at [32j +: 32]
   // output
   output reg  [L*16-1:0]    dout,
   output reg                dvalid
);

localparam EA = 15 - ENV_LAT;   // envelope data must be valid at stage s+15

reg [31:0] p_pinc [1:3];  reg [31:0] p_ph [1:4];  reg [31:0] p_t;
reg [15:0] p_gain [1:19]; reg [15:0] p_dc [1:22];
reg        p_act  [1:23]; reg        p_sd [1:23];
reg [1:0]  p_os   [1:19];
reg [NE-1:0] p_ea [1:EA];
integer k;
always @(posedge clk) begin
   p_pinc[1] <= pinc;  p_ph[1] <= phase;  p_t <= tcnt;
   p_gain[1] <= gain;  p_dc[1] <= dc;     p_act[1] <= act;  p_sd[1] <= stdy_last;
   p_os[1] <= outsel;  p_ea[1] <= eaddr;
   for (k=2;k<=3;k=k+1)  p_pinc[k] <= p_pinc[k-1];
   for (k=2;k<=4;k=k+1)  p_ph[k]   <= p_ph[k-1];
   for (k=2;k<=19;k=k+1) begin p_gain[k] <= p_gain[k-1]; p_os[k] <= p_os[k-1]; end
   for (k=2;k<=22;k=k+1) p_dc[k] <= p_dc[k-1];
   for (k=2;k<=23;k=k+1) begin p_act[k] <= p_act[k-1]; p_sd[k] <= p_sd[k-1]; end
   for (k=2;k<=EA;k=k+1) p_ea[k] <= p_ea[k-1];
end
assign env_raddr = p_ea[EA];

// ------------------------------------------------------------ Phi = pinc*t + phase (s+5)
// 32x32 -> low 32 bits from three 17x17 partial products (as ctrl_sg_v6.sv:463-491).
reg [33:0] m0; reg [29:0] m1, m2;
reg [33:0] m0r; reg [29:0] m1r, m2r;
reg [31:0] phi_lo;
(* dont_touch = "true" *) reg [31:0] phi_g [0:(L+3)/4-1];   // one copy per 4 lanes
integer gq;
always @(posedge clk) begin
   m0 <= p_pinc[1][16:0]  * p_t[16:0];
   m1 <= p_pinc[1][31:17] * p_t[16:0];
   m2 <= p_pinc[1][16:0]  * p_t[31:17];
   m0r <= m0; m1r <= m1; m2r <= m2;
   phi_lo <= m0r[31:0] + {m1r[14:0], 17'd0} + {m2r[14:0], 17'd0};
   for (gq=0; gq<(L+3)/4; gq=gq+1) phi_g[gq] <= phi_lo + p_ph[4];
end

// lane offsets pinc*j, two adder stages, aligned with phi (s+5)
reg [31:0] pj1 [0:L-1];
reg [31:0] pj2 [0:L-1];
reg [31:0] pj3 [0:L-1];
genvar j;
generate for (j=0;j<L;j=j+1) begin : G_pj
   wire [31:0] p = p_pinc[2];
   wire [31:0] a = (j==0)?0 : (j==1)?p : (j==2)?(p<<1) : (j==3)?(p+(p<<1)) : (j==4)?(p<<2) :
                   (j==5)?(p+(p<<2)) : (j==6)?((p<<1)+(p<<2)) : (j==7)?((p<<3)-p) : (j==8)?(p<<3) :
                   (j==9)?(p+(p<<3)) : (j==10)?((p<<1)+(p<<3)) : (j==11)?(p+(p<<1)) : (j==12)?((p<<2)+(p<<3)) :
                   (j==13)?(p+(p<<2)) : (j==14)?((p<<4)-(p<<1)) : ((p<<4)-p);
   wire [31:0] b = (j==11)?(p_pinc[3]<<3) : (j==13)?(p_pinc[3]<<3) : 0;
   always @(posedge clk) begin
      pj1[j] <= a;
      pj2[j] <= pj1[j] + b;
      pj3[j] <= pj2[j];
   end
end endgenerate

// residual-phase constant: dk[d] = round(d * pi), d = -128..127, in LUTs (one copy per lane)
(* rom_style = "distributed" *) reg signed [9:0] dkr [0:255];
integer ii;
initial for (ii=0; ii<256; ii=ii+1) dkr[ii] = dkrom(ii);

reg [15:0] last_r = 16'd0;

generate for (j=0;j<L;j=j+1) begin : G_lane
   // s+6: lane phase
   reg [31:0] th;
   always @(posedge clk) th <= phi_g[j/4] + pj3[j];
   // s+7: addresses
   reg [9:0] ia, ib; reg [1:0] q7; reg [7:0] fd7;
   always @(posedge clk) begin
      ia <= th[29:20];  ib <= 10'd1023 - th[29:20];  q7 <= th[31:30];  fd7 <= th[19:12];
   end
   // s+8, s+9: table read (two ports of one RAMB18), dk lookup
   (* ram_style = "block" *) reg [16:0] tabl [0:1023];
   integer it;
   initial for (it=0; it<1024; it=it+1) tabl[it] = sintab(it);
   reg [16:0] s0a, c0a, s0, c0; reg [1:0] q8, q9; reg signed [9:0] dk8, dk9;
   always @(posedge clk) begin
      s0a <= tabl[ia];  c0a <= tabl[ib];  s0 <= s0a;  c0 <= c0a;
      q8 <= q7; q9 <= q8;
      dk8 <= dkr[fd7 ^ 8'h80];  dk9 <= dk8;   // fd - 128 as an 8-bit two's-complement index
   end
   // s+10 .. s+12: Taylor products dk * (top 8 bits of the other value)
   (* use_dsp = "no" *) reg signed [12:0] cp0, cp1, cp2, cp3, sp0, sp1, sp2, sp3;
   (* use_dsp = "no" *) reg signed [16:0] csa, csb, cca, ccb;
   (* use_dsp = "no" *) reg signed [18:0] cs, cc;
   reg [16:0] s9b, c9b, s9c, c9c, s10, c10; reg [1:0] q9b, q9c, q10;
   always @(posedge clk) begin
      cp0 <= dk9 * $signed({1'b0, c0[10:9]});   cp1 <= dk9 * $signed({1'b0, c0[12:11]});
      cp2 <= dk9 * $signed({1'b0, c0[14:13]});  cp3 <= dk9 * $signed({1'b0, c0[16:15]});
      sp0 <= dk9 * $signed({1'b0, s0[10:9]});   sp1 <= dk9 * $signed({1'b0, s0[12:11]});
      sp2 <= dk9 * $signed({1'b0, s0[14:13]});  sp3 <= dk9 * $signed({1'b0, s0[16:15]});
      s9b <= s0; c9b <= c0; q9b <= q9;
      csa <= cp0 + (cp1 <<< 2);  csb <= cp2 + (cp3 <<< 2);
      cca <= sp0 + (sp1 <<< 2);  ccb <= sp2 + (sp3 <<< 2);
      s9c <= s9b; c9c <= c9b; q9c <= q9b;
      cs <= csa + (csb <<< 4);   cc <= cca + (ccb <<< 4);
      s10 <= s9c; c10 <= c9c; q10 <= q9c;
   end
   // s+13: round the correction to the 2^-10 scale; s+14: apply it; s+15: quadrant folding
   reg signed [8:0] csr, ccr; reg [16:0] s12, c12; reg [1:0] q12;
   always @(posedge clk) begin
      csr <= (cs + 19'sd512) >>> 10;  ccr <= (cc + 19'sd512) >>> 10;
      s12 <= s10; c12 <= c10; q12 <= q10;
   end
   reg signed [17:0] s11, c11; reg [1:0] q11;
   always @(posedge clk) begin
      s11 <= $signed({1'b0, s12}) + csr;
      c11 <= $signed({1'b0, c12}) - ccr;
      q11 <= q12;
   end
   reg signed [17:0] cosv, sinv;
   always @(posedge clk) begin
      case (q11)
         2'd0: begin cosv <=  c11; sinv <=  s11; end
         2'd1: begin cosv <= -s11; sinv <=  c11; end
         2'd2: begin cosv <= -c11; sinv <= -s11; end
         2'd3: begin cosv <=  s11; sinv <= -c11; end
      endcase
   end
   // s+16 .. s+19: x = c*I - s*Q (two DSPs, cascade), rounded
   wire signed [15:0] ei = env_rdata[32*j +: 16];
   wire signed [15:0] eq = env_rdata[32*j+16 +: 16];
   reg signed [17:0] ca, sa, sa2; reg signed [15:0] ia1, qa1, qa2;
   reg signed [34:0] pm1, pm2, pp1, pp2;
   reg signed [15:0] e1, e2, e3, e4;
   wire half17 = (COMPAT_HALF != 0) && (p_os[17] == 2'd0);
   wire half19 = (COMPAT_HALF != 0) && (p_os[19] == 2'd0);
   always @(posedge clk) begin
      ca <= cosv; sa <= sinv;
      ia1 <= (p_os[15] == 2'd1) ? 16'sd32767 : ei;
      qa1 <= (p_os[15] == 2'd1) ? 16'sd0     : eq;
      pm1 <= ca * ia1;        sa2 <= sa;  qa2 <= qa1;
      pp1 <= pm1 + (half17 ? 35'sd131072 : 35'sd65536);   // rounding constant on DSP1's C port
      pm2 <= sa2 * qa2;
      pp2 <= pp1 - pm2;                                    // DSP2: PCIN - M
      e1 <= ei; e2 <= e1; e3 <= e2; e4 <= e3;
   end
   wire signed [17:0] x = half19 ? (pp2 >>> 18) : (pp2 >>> 17);
   // s+20 .. s+22: y = round(x * g, 15)
   reg signed [17:0] xa; reg signed [15:0] ga; reg signed [33:0] ym, yp;
   always @(posedge clk) begin
      xa <= (p_os[19] == 2'd2) ? e4 : (p_os[19] == 2'd3) ? 18'sd0 : x;
      ga <= p_gain[19];
      ym <= xa * ga;
      yp <= ym + 34'sd16384;
   end
   // s+23: dc offset; s+24: saturation, idle value
   reg signed [19:0] y;
   wire [15:0] ysat = (y > 20'sd32767) ? 16'h7fff : (y < -20'sd32768) ? 16'h8000 : y[15:0];
   always @(posedge clk) begin
      y <= (yp >>> 15) + $signed(p_dc[22]);
      dout[16*j +: 16] <= p_act[23] ? ysat : (p_sd[23] ? last_r : 16'd0);
   end
   if (j == L-1) begin : G_last
      always @(posedge clk) if (p_act[23]) last_r <= ysat;
   end
end endgenerate

always @(posedge clk) dvalid <= p_act[23];

endmodule
