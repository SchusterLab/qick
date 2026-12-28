// QICK II top: feedback during a measurement ([follow]; slab/notes/qick2-follow.md). A loop follows the trace of one
// readout (one demodulated I + jQ per R clock while a window with trace = 1 is open), filters it, and every D samples
//   steers   writes a value into one slot of one player: U0 + (KP e + KI sum e) >> SH, held between LO and HI, e = y - SP;
//   answers  writes two result bits: "fired" (y crossed a threshold since the last update) and the state with
//            hysteresis (y >= TH_H: 1, y <= TH_L: 0). The bits enter q2_bits like those of one more readout.
// The window is the gate: the loop starts at its first sample and ends with its last.
//
// All arithmetic is in R (G / 2) and equals qick_lib/qick/qick2/follow.py bit for bit. Per sample of the trace:
//   x = I or Q (27 bits);  m = x cos(2 pi p) (MIX: the phase p starts at P0 and steps by PINC per sample) or x
//   a <- a + m - (a >> K);  y = a >> K                    one pole, time constant 2^K R clocks; a starts at Y0 << K
// A fire happens only with the fired bit on (CTRL [2]): the state alone tracks a level. After one a restarts at Y0 << K and stands still for HOLD samples: the answer needs that long to reach the record.
//
// Registers (AXI clock), loop k at 0x80 k. Write them while the loop's window is closed. Signed unless noted.
//   0x00 ID    r  0x51324657          0x04 INFO  r  [7:0] loops, [15:8] readouts, [23:16] log2 of the log's depth   (loop 0 only)
//   0x08 CTRL  rw [0] on, [1] slot writes, [2] fired bit, [3] state bit, [4] MIX, [5] use Q, [6] fire when y <= TH_L (else y >= TH_H),
//                 [11:8] K, [15:12] fired bit's index, [19:16] state bit's index, [23:20] readout, [28:24] SH
//   0x0C DEST  rw [7:0] player, [10:8] slot
//   0x10 TAG   rw [15:0] value, [31:16] mask: the loop follows windows with (tag & mask) == value
//   0x14 D     rw samples per update, minus 1 (at least 15)
//   0x18 PINC  rw   0x1C P0 rw   (unsigned, 2^32 = one turn)
//   0x20 Y0    rw   0x24 SP rw   0x28 TH_H rw   0x2C TH_L rw         28 bits
//   0x30 KP    rw   0x34 KI rw                                       18 bits
//   0x38 U0    rw   0x3C LO rw   0x40 HI rw                          32 bits
//   0x44 HOLD  rw samples, 24 bits
//   0x48 LADDR rw log address;  0x4C LOGY r {fired, state, 2'b0, y};  0x50 LOGU r the slot value;  0x54 LOGN r entries
//                 The log takes the updates of a window from its start until it is full.
//   0x58 FIRES r  fires since the window's start
`timescale 1ns/1ps
module q2_follow_loop #(
   parameter int LL = 9            // log depth, log2
)(
   input  wire               rclk,
   input  wire               rresetn,
   input  wire               on, mix, useq, low, fe,        // fe: crossings count (and restart the filter)
   input  wire [3:0]         k,
   input  wire [4:0]         sh,
   input  wire [15:0]        d,
   input  wire [31:0]        pinc, p0,
   input  wire signed [27:0] y0, sp, thh, thl,
   input  wire signed [17:0] kp, ki,
   input  wire signed [31:0] u0, lo, hi,
   input  wire [23:0]        hold,
   input  wire               tv, tf,         // a sample of a window the loop follows; its first
   input  wire signed [26:0] ti, tq,
   output wire               bv, bf, bs,     // one update's bits: fired, state (10 clocks before its value)
   output reg                uv = 1'b0,      // one update: value, fired, state
   output reg  signed [31:0] uu,
   output reg                uf, us,
   output reg  signed [27:0] uy,
   output reg  [31:0]        fires = '0
);
// ---- 1: the sample and the phase; 2, 3: cosine; 4, 5: product
reg v1 = 1'b0, f1, v2 = 1'b0, f2, v3 = 1'b0, f3, v4 = 1'b0, f4, v5 = 1'b0, f5;
reg signed [26:0] x1, x2, x3;  reg [31:0] ph;
wire [31:0] phn = tf ? p0 : ph + pinc;
// round(65536 cos(2 pi (i + 1/2) / 1024)), the first quarter; the rest by symmetry (follow.cosine)
localparam logic [16:0] QW [0:255] = '{
   17'h10000, 17'h0FFFD, 17'h0FFF8, 17'h0FFF1, 17'h0FFE7, 17'h0FFDB, 17'h0FFCC, 17'h0FFBB,
   17'h0FFA7, 17'h0FF91, 17'h0FF78, 17'h0FF5D, 17'h0FF3F, 17'h0FF1F, 17'h0FEFD, 17'h0FED8,
   17'h0FEB0, 17'h0FE87, 17'h0FE5A, 17'h0FE2B, 17'h0FDFA, 17'h0FDC7, 17'h0FD90, 17'h0FD58,
   17'h0FD1D, 17'h0FCDF, 17'h0FCA0, 17'h0FC5D, 17'h0FC18, 17'h0FBD1, 17'h0FB88, 17'h0FB3C,
   17'h0FAED, 17'h0FA9C, 17'h0FA49, 17'h0F9F3, 17'h0F99B, 17'h0F941, 17'h0F8E4, 17'h0F885,
   17'h0F823, 17'h0F7BF, 17'h0F758, 17'h0F6EF, 17'h0F684, 17'h0F616, 17'h0F5A6, 17'h0F534,
   17'h0F4BF, 17'h0F448, 17'h0F3CF, 17'h0F353, 17'h0F2D5, 17'h0F254, 17'h0F1D2, 17'h0F14C,
   17'h0F0C5, 17'h0F03B, 17'h0EFAF, 17'h0EF21, 17'h0EE90, 17'h0EDFD, 17'h0ED68, 17'h0ECD0,
   17'h0EC36, 17'h0EB9A, 17'h0EAFC, 17'h0EA5B, 17'h0E9B8, 17'h0E913, 17'h0E86B, 17'h0E7C2,
   17'h0E716, 17'h0E667, 17'h0E5B7, 17'h0E504, 17'h0E450, 17'h0E399, 17'h0E2DF, 17'h0E224,
   17'h0E167, 17'h0E0A7, 17'h0DFE5, 17'h0DF21, 17'h0DE5B, 17'h0DD92, 17'h0DCC8, 17'h0DBFB,
   17'h0DB2C, 17'h0DA5C, 17'h0D989, 17'h0D8B4, 17'h0D7DC, 17'h0D703, 17'h0D628, 17'h0D54B,
   17'h0D46B, 17'h0D38A, 17'h0D2A6, 17'h0D1C1, 17'h0D0D9, 17'h0CFF0, 17'h0CF04, 17'h0CE17,
   17'h0CD27, 17'h0CC35, 17'h0CB42, 17'h0CA4D, 17'h0C955, 17'h0C85C, 17'h0C761, 17'h0C663,
   17'h0C564, 17'h0C463, 17'h0C360, 17'h0C25C, 17'h0C155, 17'h0C04C, 17'h0BF42, 17'h0BE36,
   17'h0BD28, 17'h0BC18, 17'h0BB06, 17'h0B9F3, 17'h0B8DD, 17'h0B7C6, 17'h0B6AD, 17'h0B593,
   17'h0B477, 17'h0B358, 17'h0B239, 17'h0B117, 17'h0AFF4, 17'h0AECF, 17'h0ADA8, 17'h0AC80,
   17'h0AB56, 17'h0AA2A, 17'h0A8FD, 17'h0A7CE, 17'h0A69E, 17'h0A56C, 17'h0A438, 17'h0A303,
   17'h0A1CC, 17'h0A094, 17'h09F5A, 17'h09E1E, 17'h09CE1, 17'h09BA3, 17'h09A63, 17'h09921,
   17'h097DE, 17'h0969A, 17'h09554, 17'h0940C, 17'h092C4, 17'h09179, 17'h0902E, 17'h08EE1,
   17'h08D93, 17'h08C43, 17'h08AF2, 17'h0899F, 17'h0884C, 17'h086F7, 17'h085A0, 17'h08449,
   17'h082F0, 17'h08195, 17'h0803A, 17'h07EDD, 17'h07D7F, 17'h07C20, 17'h07AC0, 17'h0795F,
   17'h077FC, 17'h07698, 17'h07533, 17'h073CD, 17'h07266, 17'h070FE, 17'h06F94, 17'h06E2A,
   17'h06CBE, 17'h06B52, 17'h069E4, 17'h06876, 17'h06706, 17'h06595, 17'h06424, 17'h062B1,
   17'h0613E, 17'h05FC9, 17'h05E54, 17'h05CDE, 17'h05B66, 17'h059EE, 17'h05875, 17'h056FC,
   17'h05581, 17'h05406, 17'h05289, 17'h0510C, 17'h04F8E, 17'h04E10, 17'h04C90, 17'h04B10,
   17'h04990, 17'h0480E, 17'h0468C, 17'h04509, 17'h04385, 17'h04201, 17'h0407C, 17'h03EF7,
   17'h03D71, 17'h03BEA, 17'h03A63, 17'h038DB, 17'h03753, 17'h035CA, 17'h03440, 17'h032B7,
   17'h0312C, 17'h02FA1, 17'h02E16, 17'h02C8A, 17'h02AFE, 17'h02971, 17'h027E4, 17'h02657,
   17'h024C9, 17'h0233B, 17'h021AD, 17'h0201E, 17'h01E8F, 17'h01CFF, 17'h01B70, 17'h019E0,
   17'h01850, 17'h016BF, 17'h0152E, 17'h0139E, 17'h0120D, 17'h0107B, 17'h00EEA, 17'h00D59,
   17'h00BC7, 17'h00A35, 17'h008A3, 17'h00711, 17'h0057F, 17'h003ED, 17'h0025B, 17'h000C9};
reg [16:0] c2;  reg n2;  reg signed [17:0] c3;
wire [7:0] qa = ph[30] ? ~ph[29:22] : ph[29:22];
reg signed [44:0] pr4;
reg signed [27:0] m5;
always_ff @(posedge rclk) begin
   v1 <= tv && on && rresetn;  f1 <= tf;  x1 <= useq ? tq : ti;
   if (tv) ph <= phn;
   v2 <= v1;  f2 <= f1;  x2 <= x1;  c2 <= QW[qa];  n2 <= ph[31] ^ ph[30];
   v3 <= v2;  f3 <= f2;  x3 <= x2;  c3 <= !mix ? 18'sd65536 : n2 ? -$signed({1'b0, c2}) : $signed({1'b0, c2});
   v4 <= v3;  f4 <= f3;  pr4 <= x3 * c3;              // cosine 1 = 65536: 27 + 17 bits
   v5 <= v4;  f5 <= f4;  m5 <= 28'(pr4 >>> 16);
end
// ---- 6: the filter, one step per sample
reg signed [43:0] a, a0k;
reg signed [27:0] y6;
wire signed [43:0] ak = a >>> k;
reg v6 = 1'b0;                                        // y6 comes from a filter step of this window
reg [23:0] hc = '0;                                   // samples left to stand still
wire fire = fe && v6 && hc == 0 && (low ? y6 <= thl : y6 >= thh);
// y6 >= threshold is seen one sample after the filter step that made it; that sample's step is replaced
reg [15:0] n = '0;  reg [3:0] st = '0;  reg state = 1'b0, pend = 1'b0;
reg upd = 1'b0;  reg signed [27:0] yu;  reg fu, su;
assign bv = upd;  assign bf = fu;  assign bs = su;
always_ff @(posedge rclk) begin
   a0k <= 44'(y0) <<< k;
   upd <= 1'b0;
   if (v5) begin
      if (f5) begin a <= a0k;  hc <= '0;  n <= '0;  pend <= 1'b0;  state <= 1'b0;  fires <= '0;  y6 <= y0;  v6 <= 1'b0; end
      else begin
         v6 <= 1'b1;
         if (fire) begin a <= a0k;  y6 <= y0;  hc <= hold;  pend <= 1'b1;  fires <= fires + 1; end
         else if (hc != 0) hc <= hc - 1;
         else begin a <= a + 44'(m5) - ak;  y6 <= 28'(ak); end
         if (y6 >= thh) state <= 1'b1; else if (y6 <= thl) state <= 1'b0;
         n <= (n == d) ? '0 : n + 1;
         if (n == d) begin upd <= 1'b1;  yu <= y6;  fu <= pend | fire;  su <= y6 >= thh ? 1'b1 : y6 <= thl ? 1'b0 : state;  pend <= 1'b0; end
      end
   end
   if (!rresetn) begin v6 <= 1'b0;  upd <= 1'b0; end
end
// ---- 7..15: the control law, once per update (at least 16 samples apart)
reg [8:0] q = '0;
reg signed [28:0] e7;  reg signed [26:0] e8;
reg signed [44:0] pp, pi, pp1, pi1;
reg signed [47:0] z;  reg signed [48:0] zs;  reg signed [47:0] zc;
reg signed [48:0] w;  reg signed [48:0] ws;  reg signed [49:0] us0;
reg fl, sl;  reg signed [27:0] yl;
localparam signed [48:0] ZM = 49'sd1 <<< 46;
always_ff @(posedge rclk) begin
   q <= {q[7:0], upd};  uv <= 1'b0;
   if (upd) begin e7 <= 29'(yu) - 29'(sp);  fl <= fu;  sl <= su;  yl <= yu; end
   if (q[0]) e8 <= 27'(e7 >>> 2);
   if (q[1]) begin pp <= e8 * kp;  pi <= e8 * ki; end
   if (q[2]) begin pp1 <= pp;  pi1 <= pi; end
   if (q[3]) zs <= 49'(z) + 49'(pi1);
   if (q[4]) zc <= zs > ZM ? 48'(ZM) : zs < -ZM ? 48'(-ZM) : 48'(zs);
   if (q[5]) w <= 49'(pp1) + 49'(zc);
   if (q[6]) ws <= w >>> sh;
   if (q[7]) us0 <= 50'(u0) + 50'(ws);
   if (q[8]) begin
      uv <= 1'b1;  uf <= fl;  us <= sl;  uy <= yl;
      uu <= us0 > 50'(hi) ? hi : us0 < 50'(lo) ? lo : 32'(us0);
      // the sum stands still while the value is held and the error pushes it further out
      if (!((us0 > 50'(hi) && pi1 > 0) || (us0 < 50'(lo) && pi1 < 0))) z <= zc;
   end
   if (v5 && f5) begin z <= '0;  q <= '0;  end
   if (!rresetn) begin q <= '0;  uv <= 1'b0; end
end
endmodule

// The block: registers, logs, the loops, and the way from R to G. Bits leave as those of NK more readouts for q2_bits; values as
// one slot write per cycle on a bus to all players (loop 0 in the first G cycle of an R clock, loop 1 in the second: never both at once).
module q2_follow #(
   parameter int NK = 2,           // loops: 1 or 2
   parameter int NR = 1,           // readouts
   parameter int NT = 1,           // players
   parameter int LL = 9            // log depth, log2
)(
   input  wire            aclk,
   input  wire            aresetn,
   input  wire [15:0]     s_awaddr,
   input  wire            s_awvalid,
   output reg             s_awready,
   input  wire [31:0]     s_wdata,
   input  wire [3:0]      s_wstrb,
   input  wire            s_wvalid,
   output reg             s_wready,
   output wire [1:0]      s_bresp,
   output reg             s_bvalid,
   input  wire            s_bready,
   input  wire [15:0]     s_araddr,
   input  wire            s_arvalid,
   output reg             s_arready,
   output reg  [31:0]     s_rdata,
   output wire [1:0]      s_rresp,
   output reg             s_rvalid,
   input  wire            s_rready,
   input  wire            rclk,
   input  wire            rresetn,
   input  wire [NR-1:0]   tr_v, tr_f,
   input  wire [NR*16-1:0] tr_t,
   input  wire [NR*27-1:0] tr_i, tr_q,
   input  wire            gclk,
   input  wire            g_redge,
   input  wire            gresetn,
   output wire [NK-1:0]   fb_v, fb_b, sb_v, sb_b,
   output wire [NK*4-1:0] fb_i, sb_i,
   output reg  [NT-1:0]   fo_v = '0,        // slot write: player, slot, value
   output reg  [2:0]      fo_i,
   output reg  [31:0]     fo_d
);
assign s_bresp = 2'b00; assign s_rresp = 2'b00;
initial if (NK < 1 || NK > 2) $fatal(1, "q2_follow: 1 or 2 loops");
// ------------------------------------------------------------------ registers
reg [31:0] rg [0:NK-1][0:18];
initial for (int k = 0; k < NK; k++) for (int j = 0; j < 19; j++) rg[k][j] = '0;
wire [71:0] lq [NK];  wire [LL:0] ln [NK];  wire [31:0] nf [NK];
wire [31:0] rd [NK];
for (genvar k = 0; k < NK; k++) begin : G_rd
   wire [4:0] a = s_araddr[6:2];
   assign rd[k] = a == 0 ? 32'h51324657 : a == 1 ? {8'd0, 8'(LL), 8'(NR), 8'(NK)} : a <= 18 ? rg[k][a] :
                  a == 19 ? {lq[k][61:60], 2'b0, lq[k][59:32]} : a == 20 ? lq[k][31:0] : a == 21 ? 32'(ln[k]) : a == 22 ? nf[k] : 32'hDEADBEEF;
end
wire ai = NK > 1 ? s_araddr[7] : 1'b0;
always_ff @(posedge aclk) begin
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      for (int k = 0; k < NK; k++) rg[k][2] <= '0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         for (int k = 0; k < NK; k++) for (int j = 2; j < 19; j++)
            if (s_awaddr[15:8] == 0 && s_awaddr[7:0] == 8'(128 * k + 4 * j)) rg[k][j] <= s_wdata;
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         s_rdata <= rd[32'(ai)];
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ------------------------------------------------------------------ the loops
wire [NK-1:0] vb_r, vu_r;
for (genvar k = 0; k < NK; k++) begin : G_loop
   wire [31:0] ct = rg[k][2];
   (* ASYNC_REG = "TRUE" *) reg [1:0] ons = 2'b00;
   // stage 1: the readout the loop follows, if the window's tag is its own
   reg tv = 1'b0, tf;  reg signed [26:0] ti, tq;
   wire [3:0] rs = ct[23:20];
   logic v, f;  logic [15:0] t;  logic [26:0] i, q;
   always_comb begin
      v = 1'b0;  f = 1'b0;  t = '0;  i = '0;  q = '0;
      for (int r = 0; r < NR; r++) if (rs == 4'(r)) begin v = tr_v[r];  f = tr_f[r];  t = tr_t[16*r +: 16];  i = tr_i[27*r +: 27];  q = tr_q[27*r +: 27]; end
   end
   always_ff @(posedge rclk) begin
      ons <= {ons[0], ct[0]};
      tv <= v && (t & rg[k][4][31:16]) == rg[k][4][15:0];  tf <= f;  ti <= i;  tq <= q;
   end
   wire bv, bf, bs, uv, uf, us;  wire signed [31:0] uu;  wire signed [27:0] uy;  wire [31:0] fires;
   q2_follow_loop #(.LL(LL)) u (.rclk(rclk), .rresetn(rresetn), .on(ons[1]), .mix(ct[4]), .useq(ct[5]), .low(ct[6]), .fe(ct[2]), .k(ct[11:8]), .sh(ct[28:24]),
      .d(rg[k][5][15:0]), .pinc(rg[k][6]), .p0(rg[k][7]), .y0(rg[k][8][27:0]), .sp(rg[k][9][27:0]), .thh(rg[k][10][27:0]), .thl(rg[k][11][27:0]),
      .kp(rg[k][12][17:0]), .ki(rg[k][13][17:0]), .u0(rg[k][14]), .lo(rg[k][15]), .hi(rg[k][16]), .hold(rg[k][17][23:0]),
      .tv(tv), .tf(tf), .ti(ti), .tq(tq), .bv(bv), .bf(bf), .bs(bs), .uv(uv), .uu(uu), .uf(uf), .us(us), .uy(uy), .fires(fires));
   // the log: updates of a window from its start until it is full
   (* ram_style = "block" *) reg [71:0] mem [0:(1<<LL)-1];
   reg [71:0] lr;  reg [LL:0] wp = '0;
   always_ff @(posedge rclk) begin
      if (uv && !wp[LL]) mem[wp[LL-1:0]] <= {10'd0, uf, us, uy, uu};
      if (tv && tf && ons[1]) wp <= '0; else if (uv && !wp[LL]) wp <= wp + 1;
   end
   always_ff @(posedge aclk) lr <= mem[rg[k][18][LL-1:0]];
   assign lq[k] = lr;
   // the counts are read while the window is closed (they stand still)
   (* ASYNC_REG = "TRUE" *) reg [LL:0] n0, n1;  (* ASYNC_REG = "TRUE" *) reg [31:0] f0, f1;
   always_ff @(posedge aclk) begin n0 <= wp;  n1 <= n0;  f0 <= fires;  f1 <= f0; end
   assign ln[k] = n1;  assign nf[k] = f1;

   // R to G as in q2_ro: toggle and data held, registers *_r2g load at G edges that are R edges
   reg tb = 1'b0, tu = 1'b0, hf, hs;  reg [31:0] hu;
   always_ff @(posedge rclk) begin
      if (bv) begin tb <= ~tb;  hf <= bf;  hs <= bs; end
      if (uv) begin tu <= ~tu;  hu <= uu; end
   end
   reg tb_r2g = 1'b0, tu_r2g = 1'b0, hf_r2g, hs_r2g, sb0 = 1'b0, su0 = 1'b0;  reg [31:0] hu_r2g;
   reg bvg = 1'b0, bfg, bsg;
   always_ff @(posedge gclk) begin
      if (g_redge) begin tb_r2g <= tb;  tu_r2g <= tu;  hf_r2g <= hf;  hs_r2g <= hs;  hu_r2g <= hu; end
      sb0 <= tb_r2g;  su0 <= tu_r2g;
      bvg <= gresetn && (sb0 != tb_r2g);  bfg <= hf_r2g;  bsg <= hs_r2g;
   end
   assign vu_r[k] = su0 != tu_r2g;
   assign fb_v[k] = bvg && ct[2];  assign fb_b[k] = bfg;  assign fb_i[4*k +: 4] = ct[15:12];
   assign sb_v[k] = bvg && ct[3];  assign sb_b[k] = bsg;  assign sb_i[4*k +: 4] = ct[19:16];
end
// slot writes: loop 0 at once, loop 1 a cycle later
reg v1d = 1'b0;
always_ff @(posedge gclk) begin
   v1d <= NK > 1 && vu_r[NK-1];
   fo_v <= '0;
   if (vu_r[0] && rg[0][2][1]) begin fo_v <= NT'(1) << rg[0][3][7:0];  fo_i <= rg[0][3][10:8];  fo_d <= G_loop[0].hu_r2g; end
   else if (v1d && rg[NK-1][2][1]) begin fo_v <= NT'(1) << rg[NK-1][3][7:0];  fo_i <= rg[NK-1][3][10:8];  fo_d <= G_loop[NK-1].hu_r2g; end
   if (!gresetn) begin fo_v <= '0;  v1d <= 1'b0; end
end
endmodule
