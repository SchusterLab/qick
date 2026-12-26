// QICK II generator, candidate B: one full-speed channel for the feasibility check
// (resources, timing at 599.04 MHz, and bit-exactness against gen_model.py).
//
// Per cycle one command (cmd_valid, cmd_idx, cmd_sub) may start pulse-table entry cmd_idx
// at sample cmd_sub of the clock (SR) and ends whatever is playing from that sample on.
// Lane j of the word of clock n has absolute sample time 16 n + j (tcnt).
// Datapath and build options: firmware/ip/axis_sg_b_v1/src/cand_gen_core.sv.
//
// Pulse-table word (256 bits):
//   [31:0] pinc  [63:32] phase  [79:64] gain  [95:80] envelope word  [116:96] dur (samples)
//   [143:128] dc  [145:144] outsel  [146] hold  [147] toFrame  [195:148] frate  [227:196] grate
//   [250:228] gacc mantissa gm (signed)  [255:251] gacc exponent ge   (GORD = 2: d2 = gm 2^ge)
//   free: [127:117]
// Envelope: 2^NE words of 16 samples {Q16, I16}; SR = 0: one UltraRAM word per address;
// SR = 1: 16 banks (one per sample position), each read at two addresses per clock.
`timescale 1ns/1ps
module cand_gen #(
   parameter L   = 16,
   parameter NE  = 12,
   parameter NT  = 9,
   parameter SR  = 0,
   parameter RAMPS = 0,
   parameter BB  = 0,
   parameter COMPAT_HALF = 0,
   parameter GORD = 2,
   parameter [31:0] T_START = 32'd0,   // sample time after reset (a multiple of 16)
   parameter MOD = 0,
   parameter PIPE_IN = 0, PIPE_PH = 0, PIPE_DSP = 0, PIPE_OUT = 0, FOLD_NEG = 0, TAY_DSP = 0, FOLD_DSP = 0, TH_DSP = 0, OS_ENV = 1, OS_DDS = 1, HOLD = 1
)(
   input  wire               clk,
   input  wire               rst,
   input  wire               cmd_valid,
   input  wire [NT-1:0]      cmd_idx,
   input  wire [3:0]         cmd_sub,
   input  wire               tab_we,
   input  wire [NT-1:0]      tab_addr,
   input  wire [255:0]       tab_din,
   input  wire               env_we,
   input  wire [NE-1:0]      env_waddr,
   input  wire [L*32-1:0]    env_din,
   input  wire [31:0]        mod_freq,     // streaming modulation (MOD = 1), every clock
   input  wire [31:0]        mod_phase,
   input  wire [15:0]        mod_amp,
   output wire [L*16-1:0]    dout,
   output wire               q_valid,
   output wire [31:0]        q
);

// ------------------------------------------------------------------ command and pulse table
reg cv_r, cv_1, cv_2; reg [NT-1:0] ci_r; reg [3:0] cs_r, cs_1, cs_2;
(* ram_style = "block" *) reg [255:0] tab [0:(1<<NT)-1];
reg [255:0] tab_q1, tab_q2;
reg [31:0] tcnt;
always @(posedge clk) begin
   cv_r <= cmd_valid & ~rst;  ci_r <= cmd_idx;  cs_r <= cmd_sub;
   if (tab_we) tab[tab_addr] <= tab_din;
   tab_q1 <= tab[ci_r];  tab_q2 <= tab_q1;
   cv_1 <= cv_r;  cv_2 <= cv_1;  cs_1 <= cs_r;  cs_2 <= cs_1;
   tcnt <= rst ? T_START : tcnt + L;
end

// ------------------------------------------------------------------ envelope
wire [L*NE-1:0] ra_c, ra_n;
wire [L*32-1:0] rd_c, rd_n;
generate if (SR == 0) begin : G_env1
   (* ram_style = "ultra" *) reg [L*32-1:0] env [0:(1<<NE)-1];
   reg [L*32-1:0] q1, q2, q3, q4; reg [NE-1:0] ar1, ar2;
   always @(posedge clk) begin                    // as axis_sg_b_v1: 2 address registers,
      if (env_we) env[env_waddr] <= env_din;      // 3 URAM stages, 1 fabric register
      ar1 <= ra_c[NE-1:0];  ar2 <= ar1;
      q1 <= env[ar2];  q2 <= q1;  q3 <= q2;  q4 <= q3;
   end
   assign rd_c = q4;  assign rd_n = q4;
end else begin : G_env16
   genvar b;
   for (b = 0; b < L; b = b + 1) begin : G_bank
      (* ram_style = "ultra" *) reg [31:0] bk [0:(1<<NE)-1];
      reg [NE-1:0] ac1, ac2, an1, an2;
      always @(posedge clk) begin ac1 <= ra_c[b*NE +: NE]; ac2 <= ac1; an1 <= ra_n[b*NE +: NE]; an2 <= an1; end
      wire [NE-1:0] aa = env_we ? env_waddr : ac2;
      reg [31:0] qa1, qa2, qa3, qa4, qb1, qb2, qb3, qb4;
      always @(posedge clk) begin                    // port A: write, or read for the current pulse
         if (env_we) bk[aa] <= env_din[32*b +: 32];     // no-change mode (UltraRAM needs it)
         else        qa1 <= bk[aa];
         qa2 <= qa1;  qa3 <= qa2;  qa4 <= qa3;
      end
      always @(posedge clk) begin                    // port B: read for the new pulse
         qb1 <= bk[an2];  qb2 <= qb1;  qb3 <= qb2;  qb4 <= qb3;
      end
      assign rd_c[32*b +: 32] = qa4;  assign rd_n[32*b +: 32] = qb4;
   end
end endgenerate

cand_gen_core #(.L(L), .NE(NE), .ENV_LAT(6), .COMPAT_HALF(COMPAT_HALF), .SR(SR), .RAMPS(RAMPS), .BB(BB), .GORD(GORD), .MOD(MOD),
   .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT), .FOLD_NEG(FOLD_NEG), .TAY_DSP(TAY_DSP), .FOLD_DSP(FOLD_DSP), .TH_DSP(TH_DSP), .OS_ENV(OS_ENV), .OS_DDS(OS_DDS), .HOLD(HOLD)) core (
   .clk(clk), .t(tcnt), .ev_valid(cv_2), .ev_sub(cs_2), .ev_dur(tab_q2[116:96]),
   .ev_pinc(tab_q2[31:0]), .ev_phase(tab_q2[63:32]), .ev_gain(tab_q2[79:64]),
   .ev_grate(tab_q2[227:196]), .ev_gacc(tab_q2[255:228]), .ev_frate(tab_q2[195:148]), .ev_dc(tab_q2[143:128]),
   .ev_addr(tab_q2[80 +: NE]), .ev_outsel(tab_q2[145:144]), .ev_hold(tab_q2[146]),
   .ev_toframe(tab_q2[147]), .mod_freq(mod_freq), .mod_phase(mod_phase), .mod_amp(mod_amp),
   .env_raddr_c(ra_c), .env_rdata_c(rd_c), .env_raddr_n(ra_n), .env_rdata_n(rd_n),
   .dout(dout), .dvalid(), .q_valid(q_valid), .q(q));

endmodule
