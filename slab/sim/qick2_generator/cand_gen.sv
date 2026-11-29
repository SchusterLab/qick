// QICK II generator, candidate B datapath: one full-speed channel, feasibility sketch only.
//
// Not a design: no host interface, no flags, no slots, no interpolation, no flat-top hold.
// It exists to measure resources and timing at 599.04 MHz and to check the arithmetic
// against numerics.py (cand_rtl_*), bit for bit.
//
// Per cycle the player may issue one command (cmd_valid, cmd_idx). The pulse-table entry
// becomes the active pulse for len cycles, replacing whatever was playing: a pulse can
// start on every clock. Lane j of the word decided at cycle n has absolute sample time
// 16*n + j; its phase is pinc*(16*n + j) + phase (mod 2^32), computed afresh each cycle,
// so there is no phase accumulator and no history.
//
// Carrier: quarter-wave sine table (1024 x 17 bits, sampled at bin midpoints) in one
// RAMB18 per lane, read on both ports (sin and cos), first-order Taylor correction in
// LUTs. Output: round(round(c*I - s*Q, 17) * g, 15) + dc, saturated, 16 bits per lane.
// Latency: a command presented in cycle 0 gives its first output word in cycle 27 (45 ns).
`timescale 1ns/1ps
module cand_gen #(
   parameter L   = 16,   // lanes (samples per clock)
   parameter NE  = 12,   // envelope words: 2^NE, each L complex samples
   parameter NT  = 9     // pulse-table entries: 2^NT
)(
   input  wire               clk,
   input  wire               rst,
   // player command: start pulse cmd_idx now
   input  wire               cmd_valid,
   input  wire [NT-1:0]      cmd_idx,
   // table load port (host, same clock here)
   input  wire               tab_we,
   input  wire [NT-1:0]      tab_addr,
   input  wire [127:0]       tab_din,     // {dc16, len16, addr16, gain16, phase32, pinc32}
   input  wire               env_we,
   input  wire [NE-1:0]      env_waddr,
   input  wire [L*32-1:0]    env_din,     // lane j: {Q16, I16} at [32j +: 32]
   // output
   output reg  [L*16-1:0]    dout
);

// ------------------------------------------------------------------ command input
reg            cv_r;  reg [NT-1:0] ci_r;
always @(posedge clk) begin cv_r <= cmd_valid & ~rst; ci_r <= cmd_idx; end

// pulse table (BRAM, 2-cycle read)
(* ram_style = "block" *) reg [127:0] tab [0:(1<<NT)-1];
reg [127:0] tab_q1, tab_q2;
reg cv_1, cv_2;
always @(posedge clk) begin
   if (tab_we) tab[tab_addr] <= tab_din;
   tab_q1 <= tab[ci_r];   tab_q2 <= tab_q1;
   cv_1 <= cv_r;          cv_2 <= cv_1;
end

// ------------------------------------------------------------------ pulse state (1 cycle)
reg [31:0] tcnt;                    // absolute sample time of lane 0 at this stage
reg        act;
reg [15:0] left;
reg [NE-1:0] eaddr;
reg [31:0] pinc_a, phase_a;
reg [15:0] gain_a, dc_a;
always @(posedge clk) begin
   if (rst) begin
      tcnt <= 0; act <= 0; left <= 0;
   end else begin
      tcnt <= tcnt + L;
      if (cv_2) begin
         act <= (tab_q2[111:96] != 0);
         left <= tab_q2[111:96] - 1;
         eaddr <= tab_q2[80 +: NE];
         pinc_a <= tab_q2[31:0];  phase_a <= tab_q2[63:32];
         gain_a <= tab_q2[79:64]; dc_a <= tab_q2[127:112];
      end else if (act) begin
         act <= (left != 0);
         left <= left - 1;
         eaddr <= eaddr + 1;
      end
   end
end

// ------------------------------------------------------------------ phase: Phi = pinc*t + phase
// 32x32 -> low 32 bits from three 17x17 partial products (as ctrl_sg_v6.sv:463-491).
reg [31:0] p_pinc [1:8];  reg [31:0] p_ph [1:4];  reg [31:0] p_t;
reg [15:0] p_gain [1:18]; reg [15:0] p_dc [1:21]; reg p_act [1:22];
reg [NE-1:0] p_ea [1:11];
integer k;
always @(posedge clk) begin
   p_pinc[1] <= pinc_a;  p_ph[1] <= phase_a;  p_t <= tcnt;
   p_gain[1] <= gain_a;  p_dc[1] <= dc_a;     p_act[1] <= act;  p_ea[1] <= eaddr;
   for (k=2;k<=8;k=k+1)  p_pinc[k] <= p_pinc[k-1];
   for (k=2;k<=4;k=k+1)  p_ph[k]   <= p_ph[k-1];
   for (k=2;k<=18;k=k+1) p_gain[k] <= p_gain[k-1];
   for (k=2;k<=21;k=k+1) p_dc[k] <= p_dc[k-1];
   for (k=2;k<=22;k=k+1) p_act[k] <= p_act[k-1];
   for (k=2;k<=11;k=k+1) p_ea[k] <= p_ea[k-1];
end
reg [33:0] m0; reg [29:0] m1, m2;          // stage 2 (M)
reg [33:0] m0r; reg [29:0] m1r, m2r;       // stage 3 (P)
reg [31:0] phi_lo;                         // stage 4
reg [31:0] phi;                            // stage 5
always @(posedge clk) begin
   m0 <= p_pinc[1][16:0]  * p_t[16:0];
   m1 <= p_pinc[1][31:17] * p_t[16:0];
   m2 <= p_pinc[1][16:0]  * p_t[31:17];
   m0r <= m0; m1r <= m1; m2r <= m2;
   phi_lo <= m0r[31:0] + {m1r[14:0], 17'd0} + {m2r[14:0], 17'd0};
   phi <= phi_lo + p_ph[4];
end

// lane offsets pinc*j, two adder stages, aligned with phi (stage 5)
reg [31:0] pj1 [0:L-1];
reg [31:0] pj2 [0:L-1];
reg [31:0] pj3 [0:L-1];
genvar j;
generate for (j=0;j<L;j=j+1) begin : G_pj
   // stage a: one add (or a shift); stage b: second add where needed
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

// ------------------------------------------------------------------ per lane carrier and output
// sine table (per lane, below): T[i] = round((2^17-2) * sin((i+1/2) * (pi/2) / 1024)).
// 2^17-2, not -1, so that the corrected value cannot pass 2^17-1.
// residual-phase constant: dk[d] = round(d * pi), d = -128..127 (10-bit signed)
(* rom_style = "distributed" *) reg signed [9:0] dkrom [0:255];
initial $readmemh("dkrom.hex", dkrom);

// envelope memory: URAM, read issued so that data meets the carrier at the multiplier
(* ram_style = "ultra" *) reg [L*32-1:0] env [0:(1<<NE)-1];
reg [L*32-1:0] env_q1, env_q2, env_q3;
always @(posedge clk) begin
   if (env_we) env[env_waddr] <= env_din;
   env_q1 <= env[p_ea[11]];  env_q2 <= env_q1;  env_q3 <= env_q2;
end

generate for (j=0;j<L;j=j+1) begin : G_lane
   // stage 6: lane phase
   reg [31:0] th;
   always @(posedge clk) th <= phi + pj3[j];
   // stage 7: addresses
   reg [9:0] ia, ib; reg [1:0] q7; reg [7:0] fd7;
   always @(posedge clk) begin
      ia <= th[29:20];  ib <= 10'd1023 - th[29:20];  q7 <= th[31:30];  fd7 <= th[19:12];
   end
   // stages 8-9: table read (two ports of one RAMB18), dk lookup
   (* ram_style = "block" *) reg [16:0] tabl [0:1023];
   initial $readmemh("sintab.hex", tabl);
   reg [16:0] s0a, c0a, s0, c0; reg [1:0] q8, q9; reg signed [9:0] dk8, dk9;
   always @(posedge clk) begin
      s0a <= tabl[ia];  c0a <= tabl[ib];  s0 <= s0a;  c0 <= c0a;
      q8 <= q7; q9 <= q8;
      dk8 <= dkrom[fd7 ^ 8'h80];  dk9 <= dk8;   // fd - 128 as an 8-bit two's-complement index
   end
   // stages 10-12: Taylor products in LUTs: dk * top 8 bits of the other value,
   // as four 10x2 partial products (stage 10), two adds (11), one add (12)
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
   // stage 12: corrected values (round the 2^-10 scale), stage 13: quadrant folding
   reg signed [17:0] s11, c11; reg [1:0] q11;
   always @(posedge clk) begin
      s11 <= $signed({1'b0, s10}) + ((cs + 19'sd512) >>> 10);
      c11 <= $signed({1'b0, c10}) - ((cc + 19'sd512) >>> 10);
      q11 <= q10;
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
   // stages 14-17: x = c*I - s*Q (two DSPs, cascade), round to 2^-17
   wire signed [15:0] ei = env_q3[32*j +: 16];
   wire signed [15:0] eq = env_q3[32*j+16 +: 16];
   reg signed [17:0] ca, sa, sa2; reg signed [15:0] ia1, qa1, qa2;
   reg signed [34:0] pm1, pm2, pp1, pp2;
   always @(posedge clk) begin
      ca <= cosv; ia1 <= ei;  sa <= sinv; qa1 <= eq;
      pm1 <= ca * ia1;        sa2 <= sa;  qa2 <= qa1;
      pp1 <= pm1 + 35'sd65536; pm2 <= sa2 * qa2;   // rounding constant on DSP1's C port
      pp2 <= pp1 - pm2;                            // DSP2: PCIN - M
   end
   wire signed [17:0] x = pp2 >>> 17;
   // stages 18-20: y = round(x * g, 15)
   reg signed [17:0] xa; reg signed [15:0] ga; reg signed [33:0] ym, yp;
   always @(posedge clk) begin
      xa <= x;  ga <= p_gain[18];
      ym <= xa * ga;
      yp <= ym + 34'sd16384;
   end
   // stages 21-22: dc offset, then saturation
   reg signed [19:0] y;
   always @(posedge clk) begin
      y <= (yp >>> 15) + $signed(p_dc[21]);
      dout[16*j +: 16] <= (!p_act[22]) ? 16'd0 :
                          (y > 20'sd32767) ? 16'h7fff : (y < -20'sd32768) ? 16'h8000 : y[15:0];
   end
end endgenerate

endmodule
