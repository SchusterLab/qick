// QICK II top: per-channel DAC output options (diagnostics of the RF-DAC at small signals,
// slab/notes/dac-small-gain-floor.md). Host-written registers (AXI clock) applied together in G
// at an APPLY write; the outputs go to the channel's q2_sum (OPT = 1), which adds `od` to every
// sample of the tone sum before its saturation, or plays `raw_w` in place of the sum.
// Default (after reset, or with every register 0 and applied): od = 0 and raw_en = 0, and the
// channel's output is bit for bit that of q2_sum with OPT = 0 (same latency).
//
//   (a) DC offset: OFFSET (signed 16) added to every sample; the sum saturates (clip flag).
//   (b) dither: per lane j (sample 16 c + j of G clock c) a xorshift32 generator x_j, stepped
//       once per G clock from SEED ^ C_j at APPLY (C_j = 0x9E3779B9 (j + 1) mod 2^32; a zero
//       state is replaced by C_j); r = x_j[11:0] & (2A - 1), A = 2^K (K 0..10), uniform on
//       0 .. 2A - 1. Sample value d (n = 16 c + j, r[n - 1] of lane 0 = lane 15's of the clock
//       before; 0 at the first clock after APPLY):
//         SHAPE 0 white      d = r[n] - A                    -A .. A-1, mean -1/2
//         SHAPE 1 high-pass  d = r[n] - r[n-1]               PSD 4 s^2 sin^2(pi f / fs), zero mean
//         SHAPE 2 low-pass   d = r[n] + r[n-1] - (2A - 1)    PSD 4 s^2 cos^2(pi f / fs), zero mean
//       (s^2 = ((2A)^2 - 1) / 12, the variance of r; the white PSD is s^2 per sample).
//   (c) raw codes: MODE 1 plays code A on every sample; MODE 2 a square wave between A (first)
//       and B, half period HALF samples: 1, 2, 4 or 8 (a fixed lane pattern) or a multiple of 16
//       (HALF / 16 G clocks per half, from APPLY); MODE 3 a slow ramp: every sample the value v,
//       v = A at APPLY, and every HALF G clocks (at least 2; 0 and 1 mean 2) v moves STEP codes (0 = 1) toward the
//       target (B first), stopping on it; on the target it holds (BOUNCE 0) or, BOUNCE 1, the
//       target changes to the other end and v moves on (a triangle between A and B). A constant
//       (MODE 1) or a ramp's end holds as long as the settings stay. Tones, offset and dither are
//       not added. Every channel kind (RF or DC card) has the same options.
//   (d) ROUND14: the output rounded to the RF-DAC's 14 bits in the fabric (multiples of 4 codes,
//       ties to even, saturated to +-32764), so that the RF-DAC's own handling of the two
//       low bits (unverified: PG269 gives a 14-bit converter on a 16-bit word) does not matter
//       and the output is odd-symmetric: f(-x) = -f(x). Not applied to raw codes.
//
// Registers (32-bit, byte offsets, AXI clock; every one but APPLY reads back what was written):
//   0x00 ID      r   0x51324F50 ("Q2OP")
//   0x04 CTRL    rw  [1:0] MODE (0 tones, 1 raw constant, 2 raw square, 3 raw ramp), [2] dither on,
//                    [4:3] SHAPE (0 white, 1 high-pass, 2 low-pass; 3 = 0), [5] BOUNCE (ramp),
//                    [6] ROUND14,
//                    [11:8] K (0..10; above: 10)
//   0x08 OFFSET  rw  [15:0] signed offset (DAC LSB)
//   0x0C RAW     rw  [15:0] code A, [31:16] code B (signed)
//   0x10 HALF    rw  [23:0] square wave: half period in DAC samples; ramp: G clocks per step
//   0x14 SEED    rw  dither seed
//   0x18 APPLY   w   any value: the G side takes every register at once (and restarts the dither
//                    and the square wave)
//   0x1C STATUS  r   [0] an APPLY not yet taken in G
//   0x20 STEP    rw  [15:0] ramp step in codes (unsigned; 0 = 1)
// Codes are of the 16-bit DAC word; the RF-DAC converts 14 bits (PG269: N = 14), so one DAC
// step is 4 codes here.
`timescale 1ns/1ps
module q2_dacopt #(
   parameter int L = 16
)(
   input  wire            aclk,
   input  wire            aresetn,
   input  wire [7:0]      s_awaddr,
   input  wire            s_awvalid,
   output reg             s_awready,
   input  wire [31:0]     s_wdata,
   input  wire [3:0]      s_wstrb,
   input  wire            s_wvalid,
   output reg             s_wready,
   output wire [1:0]      s_bresp,
   output reg             s_bvalid,
   input  wire            s_bready,
   input  wire [7:0]      s_araddr,
   input  wire            s_arvalid,
   output reg             s_arready,
   output reg  [31:0]     s_rdata,
   output wire [1:0]      s_rresp,
   output reg             s_rvalid,
   input  wire            s_rready,
   input  wire            gclk,
   output reg  [L*18-1:0] od,        // per lane: offset + dither (signed 18)
   output reg             raw_en,
   output reg             rnd14,     // q2_sum: od carries +2; round the sum to a multiple of 4
   output reg  [L*16-1:0] raw_w
);
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;

// ------------------------------------------------------------ AXI side (shadow registers)
reg [11:0] a_ctrl = '0;
reg [15:0] a_off = '0;
reg [31:0] a_raw = '0;
reg [23:0] a_half = '0;
reg [15:0] a_step = '0;
reg [31:0] a_seed = '0;
reg        a_tog = 1'b0;
(* ASYNC_REG = "TRUE" *) reg [1:0] ack_s = 2'b00;
reg        g_tog = 1'b0;            // G side: the last toggle taken
always_ff @(posedge aclk) begin
   ack_s <= {ack_s[0], g_tog};
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h04: a_ctrl <= s_wdata[11:0];
            8'h08: a_off  <= s_wdata[15:0];
            8'h0C: a_raw  <= s_wdata;
            8'h10: a_half <= s_wdata[23:0];
            8'h14: a_seed <= s_wdata;
            8'h20: a_step <= s_wdata[15:0];
            8'h18: a_tog  <= ~a_tog;
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h00: s_rdata <= 32'h5132_4F50;
            8'h04: s_rdata <= {20'd0, a_ctrl};
            8'h08: s_rdata <= {16'd0, a_off};
            8'h0C: s_rdata <= a_raw;
            8'h10: s_rdata <= {8'd0, a_half};
            8'h14: s_rdata <= a_seed;
            8'h1C: s_rdata <= {31'd0, ack_s[1] != a_tog};
            8'h20: s_rdata <= {16'd0, a_step};
            default: s_rdata <= 32'd0;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ------------------------------------------------------------ G side
// The shadow registers change only at writes before the APPLY that toggles a_tog, which takes
// three G edges to arrive: they are stable when taken (set_max_delay AXI -> G in the XDC).
(* ASYNC_REG = "TRUE" *) reg [2:0] tog_s = 3'b000;
reg [1:0]  mode = 2'd0;
reg        den = 1'b0;
reg [3:0]  k = 4'd0;
reg [15:0] ca = '0, cb = '0;
reg [23:0] half = '0;
reg [31:0] x [L];
reg [23:0] cnt = '0;
reg [15:0] stp = '0;
reg        bounce = 1'b0;
reg        r14 = 1'b0;
reg signed [16:0] v = '0;          // ramp value
reg        tgb = 1'b1;             // ramp target: B (1) or A (0)
wire signed [17:0] ea = $signed({{2{ca[15]}}, ca}), eb = $signed({{2{cb[15]}}, cb});   // the ramp's ends
wire signed [17:0] st = $signed({2'b00, (stp == 16'd0) ? 16'd1 : stp});
// end -/+ step, set at APPLY: "v + st > end" is "v > end - st", so every compare of a ramp step is
// v against a register (timing at 537.6 MHz)
wire signed [17:0] st_n = $signed({2'b00, (a_step == 16'd0) ? 16'd1 : a_step});
wire signed [17:0] ea_n = $signed({{2{a_raw[15]}}, a_raw[15:0]}), eb_n = $signed({{2{a_raw[31]}}, a_raw[31:16]});
reg signed [17:0] am = '0, ap = '0, bm = '0, bp = '0;
// cnt counts down from rl (the clocks per ramp step or square half, minus 1) to 0: the event
reg [23:0] rl = '0;
wire [23:0] rl_n = (a_ctrl[1:0] == 2'd3) ? ((a_half < 24'd2) ? 24'd1 : a_half - 24'd1)
                                         : 24'(a_half[23:4]) - 24'd1;
reg        ph = 1'b0;

function automatic [31:0] xs32(input [31:0] v);
   reg [31:0] t;
   t = v ^ (v << 13);
   t = t ^ (t >> 17);
   xs32 = t ^ (t << 5);
endfunction

wire take = tog_s[2] ^ tog_s[1];
wire [11:0] A = 12'd1 << ((k > 4'd10) ? 4'd10 : k);
wire [11:0] M = (A << 1) - 12'd1;
// r[j] = x[j] & M, registered: computed a clock ahead from the next x (timing at 537.6 MHz)
reg [10:0] r [L];
wire [3:0] kn = (a_ctrl[11:8] > 4'd10) ? 4'd10 : a_ctrl[11:8];      // the settings being taken
wire [11:0] An = 12'd1 << kn;
wire [11:0] Mn = (An << 1) - 12'd1;
wire [1:0] shn = (a_ctrl[4:3] == 2'd3) ? 2'd0 : a_ctrl[4:3];
// od = cst + (r[j] -/+ r[j-1] or r[j]) with dither, cst0 without; both from the settings
reg signed [17:0] cst = '0, cst0 = '0;
reg sh_hp = 1'b0, sh_lp = 1'b0;
// the dither term of each lane, registered a clock ahead from the next r (timing at 537.6 MHz)
reg signed [12:0] dq [L];
function automatic signed [12:0] dterm(input [10:0] rj, input [10:0] rq, input hp, input lp);
   dterm = hp ? $signed({2'b00, rj}) - $signed({2'b00, rq}) : lp ? $signed({2'b00, rj}) + $signed({2'b00, rq})
             : $signed({2'b00, rj});
endfunction
// ramp: the next value toward either end, registered every clock from v; a step (at least two
// clocks apart) takes the one toward the target (timing at 537.6 MHz)
reg signed [17:0] na_r = '0, nb_r = '0;
reg eqa_r = 1'b0, eqb_r = 1'b0;

always @(posedge gclk) begin      // (not always_ff: the initial block below gives power-up values)
   tog_s <= {tog_s[1:0], a_tog};
   if (take) begin
      g_tog <= tog_s[1];
      mode <= a_ctrl[1:0];
      bounce <= a_ctrl[5];
      r14 <= a_ctrl[6];
      stp <= a_step;
      am <= ea_n - st_n; ap <= ea_n + st_n; bm <= eb_n - st_n; bp <= eb_n + st_n;
      v <= $signed({a_raw[15], a_raw[15:0]});
      tgb <= 1'b1;
      den <= a_ctrl[2];
      k <= a_ctrl[11:8];
      ca <= a_raw[15:0]; cb <= a_raw[31:16]; half <= a_half;
      begin
         logic [10:0] rn [L];
         for (int j = 0; j < L; j++) begin
            logic [31:0] s0;
            s0 = a_seed ^ (32'h9E3779B9 * 32'(j + 1));
            s0 = (s0 == 32'd0) ? 32'h9E3779B9 * 32'(j + 1) : s0;
            x[j] <= s0;
            rn[j] = 11'(s0[11:0] & Mn);
            r[j] <= rn[j];
         end
         for (int j = 0; j < L; j++)       // lane 0: r[n - 1] = 0 at the first clock
            dq[j] <= dterm(rn[j], (j == 0) ? 11'd0 : rn[j - 1], shn == 2'd1, shn == 2'd2);
      end
      cst0 <= 18'($signed(a_off)) + (a_ctrl[6] ? 18'sd2 : 18'sd0);
      cst <= 18'($signed(a_off)) + (a_ctrl[6] ? 18'sd2 : 18'sd0)
             - ((shn == 2'd2) ? 18'($signed({1'b0, Mn})) : (shn == 2'd1) ? 18'sd0 : 18'($signed({1'b0, An})));
      sh_hp <= (shn == 2'd1); sh_lp <= (shn == 2'd2);
      cnt <= rl_n; rl <= rl_n; ph <= 1'b0;
   end else begin
      begin
         logic [10:0] rn [L];
         for (int j = 0; j < L; j++) begin
            logic [31:0] xn;
            xn = xs32(x[j]);
            x[j] <= xn;
            rn[j] = 11'(xn[11:0] & M);
            r[j] <= rn[j];
         end
         for (int j = 0; j < L; j++)       // lane 0: r[n - 1] is lane 15 of this clock
            dq[j] <= dterm(rn[j], (j == 0) ? r[L-1] : rn[j - 1], sh_hp, sh_lp);
      end
      if (mode == 2'd3) begin
         if (cnt == 24'd0) begin
            // one step toward the target, clamped at it; at the target with bounce, toward the
            // other end (both prepared the clock before, chosen by v == target)
            logic flip;
            cnt <= rl;
            flip = (tgb ? eqb_r : eqa_r) && bounce;
            v <= 17'((tgb ^ flip) ? nb_r : na_r);
            if (flip) tgb <= ~tgb;
         end else cnt <= cnt - 24'd1;
      end else if (half[23:4] != 20'd0) begin
         if (cnt == 24'd0) begin cnt <= rl; ph <= ~ph; end
         else cnt <= cnt - 24'd1;
      end
   end
   begin
      logic signed [17:0] vx, up, dn;
      vx = 18'(v);
      up = vx + st;
      dn = vx - st;
      na_r <= (vx < ea) ? ((vx > am) ? ea : up) : (vx > ea) ? ((vx < ap) ? ea : dn) : vx;   // toward A
      nb_r <= (vx < eb) ? ((vx > bm) ? eb : up) : (vx > eb) ? ((vx < bp) ? eb : dn) : vx;   // toward B
      eqa_r <= (vx == ea);
      eqb_r <= (vx == eb);
   end
   // offset + dither, one register (from this clock's r): white r - A, high-pass r - r_prev,
   // low-pass r + r_prev - M; the r terms are in dq, the constants (offset, -A or -M,
   // round14's 2) in cst
   for (int j = 0; j < L; j++)
      od[18*j +: 18] <= (!den || take) ? cst0 : cst + 18'(dq[j]);
   raw_en <= (mode != 2'd0);
   rnd14 <= r14 && (mode == 2'd0);
   for (int j = 0; j < L; j++) begin
      logic lv;
      if (mode != 2'd2) lv = 1'b0;
      else if (half[23:4] != 20'd0) lv = ph;
      else case (half[3:0])
         4'd1: lv = j[0];
         4'd2: lv = j[1];
         4'd4: lv = j[2];
         default: lv = j[3];
      endcase
      raw_w[16*j +: 16] <= (mode == 2'd3) ? v[15:0] : lv ? cb : ca;
   end
end
initial begin
   for (int j = 0; j < L; j++) begin
      x[j] = 32'h9E3779B9 * 32'(j + 1);
      r[j] = 11'(x[j][11:0] & 12'd1);
      dq[j] = $signed({2'b00, r[j]});
   end
   od = '0; raw_en = 1'b0; raw_w = '0; rnd14 = 1'b0;
end
endmodule
