// QICK II top: feedback during a measurement ([follow]; slab/notes/qick2-follow.md). A loop follows the trace of one
// readout (one demodulated I + jQ per R clock while a window with trace = 1 is open), filters it, and every D samples
//   steers   writes a value into one slot of one player: U0 + (KP e + KI sum e) >> SH, held between LO and HI, e = y - SP;
//   answers  writes two result bits: "fired" (y crossed a threshold since the last update) and the state with
//            hysteresis (y >= TH_H: 1, y <= TH_L: 0). The bits enter q2_bits like those of one more readout.
// The window is the gate: the loop starts at its first sample and ends with its last.
//
// All arithmetic is in R (G / 2) and equals slab/sim/qick2_follow/follow_model.py bit for bit. Per sample of the trace:
//   x = I or Q (27 bits);  m = x cos(2 pi p) (MIX: the phase p starts at P0 and steps by PINC per sample) or x
//   a <- a + m - (a >> K);  y = a >> K                    one pole, time constant 2^K R clocks; a starts at Y0 << K
// After a fire a restarts at Y0 << K and stands still for HOLD samples: the answer needs that long to reach the record.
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
   input  wire               on, mix, useq, low,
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
reg signed [17:0] c2, c3;
(* ram_style = "block" *) reg signed [17:0] rom [0:1023];
initial $readmemh("q2_follow_cos.mem", rom);
reg signed [44:0] pr4;
reg signed [27:0] m5;
always_ff @(posedge rclk) begin
   v1 <= tv && on && rresetn;  f1 <= tf;  x1 <= useq ? tq : ti;
   if (tv) ph <= phn;
   v2 <= v1;  f2 <= f1;  x2 <= x1;  c2 <= rom[ph[31:22]];
   v3 <= v2;  f3 <= f2;  x3 <= x2;  c3 <= mix ? c2 : 18'sd65536;
   v4 <= v3;  f4 <= f3;  pr4 <= x3 * c3;              // cosine 1 = 65536: 27 + 17 bits
   v5 <= v4;  f5 <= f4;  m5 <= 28'(pr4 >>> 16);
end
// ---- 6: the filter, one step per sample
reg signed [43:0] a, a0k;
reg signed [27:0] y6;
wire signed [43:0] ak = a >>> k;
reg v6 = 1'b0;                                        // y6 comes from a filter step of this window
reg [23:0] hc = '0;                                   // samples left to stand still
wire fire = v6 && hc == 0 && (low ? y6 <= thl : y6 >= thh);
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
