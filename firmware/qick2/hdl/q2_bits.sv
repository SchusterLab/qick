// QICK II top: readout results straight to every tone player, with result logic ([player] bits;
// slab/notes/qick2-bits.md). A block that ends in a decision then branches on a readout without the
// conductor. All in G; the PS sets it up while no feedback window is being played.
//
// Direct bits. A feedback window (tag[15] or tag[14] set) writes its bit (I >= THR of its template) into
// bit tag[3:0] of every player's result bits, if CTRL[tag[3:0]] is set. With CTRL[31] set, a window with
// tag[13] = 1 also writes its second bit (I >= THR2 of the readout) into bit tag[12:9], there and
// in the conductor's result word (q2_core).
// Derived bits. Entry k waits until every bit of its mask has been written by a readout since it last
// fired, then writes its value into bit DER[31:28] of every player and starts again:
//   DER[24] = 1: the parity (XOR) of the masked bits
//   DER[24] = 0: 1 if at least DER[20:16] of them are 1 (majority of n: (n + 1) / 2; AND: n; OR: 1)
// Its inputs are the readouts' bits only (direct ones may be off in CTRL), not derived bits and not the
// conductor's. A bit of the mask that comes again before the others: STATUS[k], and the later value counts.
//
// Latency, from a readout's result bus (rb_*, the cycle q2_core's collector sees it) to the bus
// write in the player (its cycle): direct 4 G, derived 9 G.
//
// Registers (AXI clock):
//   0x00 ID      r   0x51324249
//   0x04 INFO    r   [7:0] players, [15:8] readouts, [23:16] derived entries
//   0x08 CTRL    rw  [15:0] direct bits on, [16 + k] derived entry k on, [31] second bits on. Reset: 0
//   0x0C STATUS  r   [k] entry k saw a bit twice; any write clears
//   0x10 + 4 k DER  rw  entry k: mask [15:0], at least [20:16], parity [24], bit [31:28]. Write it while
//                    CTRL[16 + k] = 0 (that also forgets the bits it has collected)
`timescale 1ns/1ps
module q2_bits #(
   parameter int NT = 2,           // players
   parameter int NR = 1,           // readouts
   parameter int KD = 4            // derived entries (at most 8)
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
   input  wire            gclk,
   input  wire            gresetn,
   // per readout: first and second bit valid, their values and indices (q2_ro)
   input  wire [NR-1:0]   fb_v, fb_b, sb_v, sb_b,
   input  wire [NR*4-1:0] fb_i, sb_i,
   output wire            two,         // CTRL[31] in G
   // per player: result-bit writes, registered here once per player
   output wire [NT*16-1:0] pb_we,
   output wire [NT*16-1:0] pb_wd
);
assign s_bresp = 2'b00; assign s_rresp = 2'b00;
// ------------------------------------------------------------------ registers
reg [31:0] ctrl = '0;
reg [31:0] der [0:KD-1];
initial for (int k = 0; k < KD; k++) der[k] = '0;
reg        clr_tog = 1'b0;
reg [KD-1:0] rep = '0;
(* ASYNC_REG = "TRUE" *) reg [KD-1:0] rep_s0 = '0, rep_s1 = '0;
always_ff @(posedge aclk) begin
   rep_s0 <= rep;  rep_s1 <= rep_s0;
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      ctrl <= '0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         if (s_awaddr[7:0] == 8'h08) ctrl <= s_wdata;
         if (s_awaddr[7:0] == 8'h0C) clr_tog <= ~clr_tog;
         for (int k = 0; k < KD; k++) if (s_awaddr[7:0] == 8'(16 + 4 * k)) der[k] <= s_wdata;
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h00: s_rdata <= 32'h51324249;
            8'h04: s_rdata <= {8'd0, 8'(KD), 8'(NR), 8'(NT)};
            8'h08: s_rdata <= ctrl;
            8'h0C: s_rdata <= 32'(rep_s1);
            default: begin
               s_rdata <= 32'hDEADBEEF;
               for (int k = 0; k < KD; k++) if (s_araddr[7:0] == 8'(16 + 4 * k)) s_rdata <= der[k];
            end
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ------------------------------------------------------------------ G
// CTRL bit by bit through two flops; DER is taken as it is (it stands still while its entry is on)
(* ASYNC_REG = "TRUE" *) reg [31:0] c0 = '0, cg = '0;
(* ASYNC_REG = "TRUE" *) reg [2:0] cl = '0;
always_ff @(posedge gclk) begin c0 <= ctrl;  cg <= c0;  cl <= {cl[1:0], clr_tog}; end
assign two = cg[31];

// stage 1: the readouts' words come over; stage 2: one write per bit
reg [NR-1:0] fv = '0, sv = '0, fb, sb;  reg [NR*4-1:0] fi, si;
reg [15:0] we2 = '0, wd2 = '0;
logic [15:0] w, d;
always_comb begin
   w = '0;  d = '0;
   for (int r = 0; r < NR; r++) begin
      for (int i = 0; i < 16; i++) begin
         if (fv[r] && fi[4*r +: 4] == 4'(i)) begin w[i] = 1'b1;  d[i] = d[i] | fb[r]; end
         if (sv[r] && si[4*r +: 4] == 4'(i)) begin w[i] = 1'b1;  d[i] = d[i] | sb[r]; end
      end
   end
end
always_ff @(posedge gclk) begin
   fv <= fb_v;  sv <= sb_v & {NR{cg[31]}};  fb <= fb_b;  sb <= sb_b;  fi <= fb_i;  si <= sb_i;
   we2 <= w;  wd2 <= d;
end

// derived entries: 1 the masked writes, 2 all there?, 3 and 4 count, 5 the value and its bit
logic [15:0] dwe, dwd;
reg [15:0] ow [KD], ov [KD];
always_comb begin
   dwe = '0;  dwd = '0;
   for (int k = 0; k < KD; k++) begin dwe = dwe | ow[k];  dwd = dwd | ov[k]; end
end
for (genvar k = 0; k < KD; k++) begin : G_der
   wire [15:0] mask = der[k][15:0];
   wire        en = cg[16 + k];
   reg  [15:0] h = '0, hd = '0, f = '1, v = '0;  // f: there already, or not in the mask
   reg         full = 1'b0, p1 = 1'b0, p2 = 1'b0;
   reg  [2:0]  n4 [4];  reg [4:0] n;
   wire [15:0] fn = f | h;
   wire        all = &fn && |h;
   always_ff @(posedge gclk) begin
      h <= we2 & mask;  hd <= wd2;
      for (int i = 0; i < 16; i++) v[i] <= !mask[i] ? 1'b0 : (h[i] ? hd[i] : v[i]);
      f <= (all || !en) ? ~mask : fn;
      full <= all && en;
      for (int j = 0; j < 4; j++) n4[j] <= 3'(v[4*j]) + 3'(v[4*j+1]) + 3'(v[4*j+2]) + 3'(v[4*j+3]);
      p1 <= full;
      n <= 5'(n4[0]) + 5'(n4[1]) + 5'(n4[2]) + 5'(n4[3]);
      p2 <= p1;
      ow[k] <= p2 ? 16'd1 << der[k][31:28] : '0;
      ov[k] <= (p2 && (der[k][24] ? n[0] : n >= der[k][20:16])) ? 16'd1 << der[k][31:28] : '0;
      if (en && |(h & f)) rep[k] <= 1'b1;
      if (cl[2] ^ cl[1]) rep[k] <= 1'b0;
      if (!gresetn) begin f <= ~mask;  h <= '0;  full <= 1'b0;  p1 <= 1'b0;  p2 <= 1'b0;  ow[k] <= '0;  rep[k] <= 1'b0; end
   end
end

// stage 3: one register per player (kept apart: they sit on the way to the players)
for (genvar i = 0; i < NT; i++) begin : G_out
   (* keep = "true", equivalent_register_removal = "no" *) reg [15:0] qe = '0, qd;
   always_ff @(posedge gclk) begin
      qe <= gresetn ? ((we2 & cg[15:0]) | dwe) : '0;
      qd <= (wd2 & ~dwe) | dwd;
   end
   assign pb_we[16*i +: 16] = qe;  assign pb_wd[16*i +: 16] = qd;
end
endmodule
