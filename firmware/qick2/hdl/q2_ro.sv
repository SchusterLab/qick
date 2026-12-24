// QICK II top: one readout (qick2_readout_v1, full-band kind: L = 8 real lanes on the R
// clock, integration weights) with its window templates, weight memory, result FIFO and
// result-bus output.
//
// Time. The readout runs in R with t_r = t_now / 2 (q2_sys starts time so that every R
// clock samples an even t_now; R = G / 2 from one buffer root). ADC sample n (8 per R
// clock) is taken while t_r = n / 8, i.e. sample n belongs to G time n / 4.
//
// Windows. A window is started by a command word on the common command bus (the 168-bit
// player format; target = this readout's index, after the tone players):
//   word[167] = 1, op = word[166:164] = 1 (WINDOW), idx = word[163:152] (template),
//   T = word[79:32] (G time), data = word[31:0]: [1:0] sub, [31:16] tag.
//   First sample of the window: n0 = 4 T + sub (sub 0..3: sample resolution).
//   The template (written by software) gives the rest: pinc, phase, length - 1 (samples),
//   weights on and first weight address, threshold, trace (not brought out here).
//   A word with another op is dropped and sets BADCMD.
// The window must reach this readout 19 R clocks (38 G clocks) before its first word
// (17 for the readout's queue, 2 for the registered take: toggle into R, then the word); a later one starts late and is flagged (readout rules, qick2-readout.md 5.2).
//
// Results. Every window gives a record {tag, seq, A (start, R clocks), I, Q, bit, late,
// overlap} into a FIFO the PS reads, and its bit with its tag on the result bus (G, one
// pulse per window), which q2_core gathers for the conductor.
//
// Registers (AXI clock):
//   0x00 CTRL     w  [0] pop the result FIFO head, [1] clear LOST and BADCMD
//   0x04 STATUS   r  [0] FIFO not empty, [1] FIFO full, [2] LOST (a result found the FIFO
//                    full), [3] BADCMD, [4] late, [5] overlap, [6] dropped (readout's sticky
//                    flags, cleared with the system flags), [7] first fault valid,
//                    [9:8] its kind (1 late, 2 overlap, 3 dropped), [10] loader busy,
//                    [11] TRACE: a template was written while a window was between its
//                    push and its template read (cleared with BADCMD; write templates
//                    while no window is being issued)
//   0x08 INFO     r  [7:0] L, [15:8] NW, [23:16] templates log2, [31:24] FIFO depth log2
//   0x0C NRES     r  results written to the FIFO since reset
//   0x10 TADDR    rw template index
//   0x14 TPINC    rw frequency word per ADC sample
//   0x18 TPHASE   rw phase
//   0x1C TNM1     rw [23:0] length - 1, samples
//   0x20 TCTL     rw [15:0] first weight address, [16] weights on, [17] trace
//   0x24 TTHR_LO  rw threshold [31:0]
//   0x28 TTHR_HI  rw threshold [47:32]
//   0x2C TWRITE   w  write the staged template to TADDR (wait for STATUS[10] clear)
//   0x30 WADDR    rw weight address (auto-increments after each WDATA)
//   0x34 WDATA    w  weight {wi[15:0], wr[15:0]} (wait for STATUS[10] clear)
//   0x38 FF_TIME  r  first fault: t_r [31:0]
//   0x3C FF_TAG   r  first fault: tag
//   0x40..0x58 RES0..RES6  r  FIFO head: RES0 {bit, late, overlap, 13'b0, tag[15:0]},
//                    RES1 seq, RES2 A[31:0], RES3 {I[15:0], A[47:32]}, RES4 I[47:16],
//                    RES5 Q[31:0], RES6 {16'b0, Q[47:32]}
//   0x5C RMODE    rw [0] the results of windows with tag[15:14] = 00 (averaged windows, whose
//                    bit the result collector ignores) are not written to the FIFO (nor
//                    counted in NRES, nor LOST): an averaging run does not fill it. Default 0.
//                    Change it while no window is being issued (quasi-static into R).
//   0x60 THR2_LO  rw (BITS = 1) second threshold of this readout, bits 31:0; one for all templates
//   0x64 THR2_HI  rw bits 47:32. Change it while no window is being played
//
// BITS = 1 ([player] bits; q2_bits.sv): with the result bus, rb_fb_g (this window has tag[15] or tag[14]:
// feedback), rb_sb_g (feedback and tag[13]: its second bit counts) and rb_bit2_g (I >= THR2).
//
// Trace (R clock, for an averager, q2_avg): the readout's trace of windows whose template has
// trace = 1 (tr_*), and its decision event ev_dec, straight from qick2_readout: ev_dec leaves
// 22 R clocks before the window's first trace sample (EVD of q2_avg; run_core.py measures it).
// A consumer must delay all of them by the same number of clocks.
`timescale 1ns/1ps
module q2_ro #(
   parameter int NW = 10,          // weight memory: 2^NW R clocks
   parameter int TL = 4,           // templates: 2^TL
   parameter int FD = 10,          // result FIFO depth log2
   parameter int QD = 4,           // pending windows (record queue: 2..16, 32, 64, 128); more are dropped
   parameter bit BITS = 1'b0       // 1: second threshold and the outputs for q2_bits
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
   // G: commands in, result bus and fault pulse out
   input  wire            gclk,
   input  wire            g_redge,       // G: the coming G edge is an R edge (q2_core)
   input  wire            gresetn,
   input  wire [47:0]     t_now,
   input  wire            clr_g,         // system flag clear (one G pulse)
   input  wire [167:0]    s_tdata,
   input  wire            s_tvalid,
   output wire            s_tready,
   output reg             rb_valid_g,
   output reg             rb_bit_g,
   output reg  [15:0]     rb_tag_g,
   output wire            rb_fb_g,
   output wire            rb_sb_g,
   output wire            rb_bit2_g,
   output reg             fault_g,       // one pulse when a readout fault flag first sets
   // R: the ADC
   input  wire            rclk,
   input  wire            rresetn,
   input  wire [127:0]    x,
   // R: the readout's trace and decision event (for q2_avg; left open when there is none)
   output wire            tr_valid,
   output wire            tr_first,
   output wire            tr_last,
   output wire [15:0]     tr_tag,
   output wire [26:0]     tr_i,
   output wire [26:0]     tr_q,
   output wire [1:0]      ev_dec
);
assign s_bresp = 2'b00; assign s_rresp = 2'b00;
localparam int L = 8;
localparam int TW = 32 + 32 + 24 + 1 + NW + 48 + 1;    // template width

// ================================================================ AXI side
reg [TL-1:0] taddr = '0;
reg [31:0] tpinc = 0, tphase = 0, tnm1 = 0, tctl = 0, tthr_lo = 0, tthr_hi = 0;
reg [NW-1:0] waddr = '0, w_addr_q = '0;
reg [31:0] w_data_q = 0;
reg [TL-1:0] t_addr_q = '0;
reg [TW-1:0] t_data_q = '0;
reg t_tog = 1'b0, w_tog = 1'b0, pop = 1'b0, clr_a_tog = 1'b0;
reg [31:0] thr2_lo = 0; reg [15:0] thr2_hi = 0;
reg rmode_q = 1'b0;            // RMODE[0]: averaged windows' results skip the FIFO
wire busy_a;
wire        f_empty, f_full;
wire [223:0] f_dout;
reg tw_race = 1'b0;            // R, sticky: a template was written while a window was in flight
(* ASYNC_REG = "TRUE" *) reg [1:0] tw_s = 2'b00;
(* ASYNC_REG = "TRUE" *) reg [1:0] lost_s = 2'b00, bad_s = 2'b00, fl_s0 = 2'b00, fl_s1 = 2'b00, fl_s2 = 2'b00,
                                     ffv_s = 2'b00;
wire lost_r, bad_r, fl_late, fl_ovl, fl_drop, ff_valid;
wire [1:0] ff_kind;
wire [47:0] ff_time;
wire [15:0] ff_tag;
wire [31:0] nres_ax;
always_ff @(posedge aclk) begin
   lost_s <= {lost_s[0], lost_r}; bad_s <= {bad_s[0], bad_r}; tw_s <= {tw_s[0], tw_race};
   fl_s0 <= {fl_s0[0], fl_late}; fl_s1 <= {fl_s1[0], fl_ovl}; fl_s2 <= {fl_s2[0], fl_drop};
   ffv_s <= {ffv_s[0], ff_valid};
   pop <= 1'b0;
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h00: begin if (s_wdata[0] && !f_empty) pop <= 1'b1; if (s_wdata[1]) clr_a_tog <= ~clr_a_tog; end
            8'h10: taddr <= s_wdata[TL-1:0];
            8'h14: tpinc <= s_wdata;
            8'h18: tphase <= s_wdata;
            8'h1C: tnm1 <= s_wdata;
            8'h20: tctl <= s_wdata;
            8'h24: tthr_lo <= s_wdata;
            8'h28: tthr_hi <= s_wdata;
            8'h2C: if (!busy_a) begin
                      t_addr_q <= taddr;
                      t_data_q <= {tctl[17], tthr_hi[15:0], tthr_lo, tctl[NW-1:0], tctl[16], tnm1[23:0], tphase, tpinc};
                      t_tog <= ~t_tog;
                   end
            8'h30: waddr <= s_wdata[NW-1:0];
            8'h34: if (!busy_a) begin w_addr_q <= waddr; w_data_q <= s_wdata; waddr <= waddr + 1'b1; w_tog <= ~w_tog; end
            8'h5C: rmode_q <= s_wdata[0];
            8'h60: if (BITS) thr2_lo <= s_wdata;
            8'h64: if (BITS) thr2_hi <= s_wdata[15:0];
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h04: s_rdata <= {20'd0, tw_s[1], busy_a, (ffv_s[1] ? ff_kind : 2'd0), ffv_s[1], fl_s2[1], fl_s1[1], fl_s0[1],
                               bad_s[1], lost_s[1], f_full, !f_empty};
            8'h08: s_rdata <= {8'(FD), 8'(TL), 8'(NW), 8'(L)};
            8'h0C: s_rdata <= nres_ax;
            8'h10: s_rdata <= 32'(taddr);
            8'h14: s_rdata <= tpinc;
            8'h18: s_rdata <= tphase;
            8'h1C: s_rdata <= tnm1;
            8'h20: s_rdata <= tctl;
            8'h24: s_rdata <= tthr_lo;
            8'h28: s_rdata <= tthr_hi;
            8'h30: s_rdata <= 32'(waddr);
            8'h38: s_rdata <= ffv_s[1] ? ff_time[31:0] : 32'd0;      // quasi-static once valid
            8'h3C: s_rdata <= ffv_s[1] ? {16'd0, ff_tag} : 32'd0;
            8'h40: s_rdata <= f_empty ? 32'd0 : f_dout[31:0];
            8'h44: s_rdata <= f_empty ? 32'd0 : f_dout[63:32];
            8'h48: s_rdata <= f_empty ? 32'd0 : f_dout[95:64];
            8'h4C: s_rdata <= f_empty ? 32'd0 : f_dout[127:96];
            8'h50: s_rdata <= f_empty ? 32'd0 : f_dout[159:128];
            8'h54: s_rdata <= f_empty ? 32'd0 : f_dout[191:160];
            8'h58: s_rdata <= f_empty ? 32'd0 : f_dout[223:192];
            8'h5C: s_rdata <= {31'd0, rmode_q};
            8'h60: s_rdata <= BITS ? thr2_lo : 32'hDEADBEEF;
            8'h64: s_rdata <= BITS ? {16'd0, thr2_hi} : 32'hDEADBEEF;
            default: s_rdata <= 32'hDEADBEEF;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ================================================================ R side: loaders
// The staged words (template, weight) are quasi-static: held while their toggle crosses.
// A load is taken CDLY clocks after the two-flop synchroniser (as the player's commit,
// lab/qick2-player-build): the data routes, bounded by the AXI-to-R maximum delay (5 ns),
// then arrive well before the take even when data and toggle leave in the same cycle (WDATA).
localparam int CDLY = 4, KS = 2 + CDLY;
(* ASYNC_REG = "TRUE" *) reg [1:0] t_s = 2'b00, w_s = 2'b00;
(* ASYNC_REG = "TRUE" *) reg [2:0] ca_s = 3'b000;
reg [KS:2] t_d = '0, w_d = '0;
reg [TW-1:0] tmem [0:(1<<TL)-1];
wire t_we = t_d[KS] ^ t_d[KS-1];
reg w_we = 1'b0;
always_ff @(posedge rclk) begin
   t_s <= {t_s[0], t_tog}; w_s <= {w_s[0], w_tog}; ca_s <= {ca_s[1:0], clr_a_tog};
   t_d <= {t_d[KS-1:2], t_s[1]}; w_d <= {w_d[KS-1:2], w_s[1]};
   if (t_we) tmem[t_addr_q] <= t_data_q;                     // staged data quasi-static
   w_we <= w_d[KS] ^ w_d[KS-1];
end
// busy: a load has not been taken yet (toggle round trip from the take)
(* ASYNC_REG = "TRUE" *) reg [1:0] tb_s = 2'b00, wb_s = 2'b00;
always_ff @(posedge aclk) begin tb_s <= {tb_s[0], t_d[KS]}; wb_s <= {wb_s[0], w_d[KS]}; end
assign busy_a = (tb_s[1] ^ t_tog) | (wb_s[1] ^ w_tog);

// ================================================================ G side: command in
reg [167:0] g_w;
reg g_tog = 1'b0, g_pend = 1'b0;
reg r_ack = 1'b0;                     // R: last toggle taken
reg r_ack_r2g = 1'b0;                 // r_ack in G, loaded at R edges only (see the result bus below)
always_ff @(posedge gclk) if (g_redge) r_ack_r2g <= r_ack;
reg clr_st = 1'b0;
assign s_tready = !g_pend;
always_ff @(posedge gclk) begin
   clr_st <= clr_g;
   if (!gresetn) begin
      g_pend <= 1'b0;
   end else begin
      if (s_tvalid && !g_pend) begin g_w <= s_tdata; g_tog <= ~g_tog; g_pend <= 1'b1; end
      else if (g_pend && (r_ack_r2g == g_tog)) g_pend <= 1'b0;
   end
end


// ================================================================ R side: time, records
reg [47:0] t_r;
reg        t_jump = 1'b1;
// time into R: tg1 = t_now + 5 every G; tg2 takes tg1 only at R edges (g_redge) and holds it
// two G, so the G-to-R step has two G periods (multicycle in the constraints: the blocks sit
// far from the G/R clock root, where the /1 and /2 buffers differ by about 1.2 ns). At an R
// edge (t_now = 2m there, time running) tg2 was taken two G earlier from tg1 = (2m - 3) + 5,
// so tg2 >> 1 = m + 1 = t_now / 2 + 1, as before.
(* shreg_extract = "no" *) reg [47:0] tg1 = 48'd0, tg2 = 48'd0;
always_ff @(posedge gclk) begin tg1 <= t_now + 48'd5; if (g_redge) tg2 <= tg1; end
reg        tog_r = 1'b0;               // g_tog seen in R one clock before the take
reg        g_pend_r = 1'b0;            // g_pend seen in R (a word is between push and take)
reg        c_w_v = 1'b0;               // c_w holds a word taken this clock (template read next)
reg        c_take = 1'b0, c_ok = 1'b0;
reg [167:0] c_w;
reg [TW-1:0] c_t;
reg        rec_valid = 1'b0;
reg [47:0] rec_s; reg [2:0] rec_sub; reg [23:0] rec_nm1; reg [31:0] rec_pinc, rec_phase;
reg rec_wen, rec_trace; reg [NW-1:0] rec_waddr; reg [47:0] rec_thr; reg [15:0] rec_tag;
reg bad_q = 1'b0, fl_clr = 1'b0;
assign bad_r = bad_q;
always_ff @(posedge rclk) begin
   // t_now is even at every R edge (q2_sys). The word on x during the R cycle that ends
   // at an edge where t_now = 2m was sampled with that t_now (as the capture records it),
   // so the readout's time for that cycle is m: t_r = t_now / 2 + 1 one cycle earlier.
   // tg2 carries t_now through two G registers (placed by the readout) and already holds
   // t_now / 2 + 1 at each R edge, so the G-to-R step is a plain register-to-register path.
   t_r <= tg2 >> 1;
   // The readout keeps its own decision time (t_now + DLO, counted from its reset), so a
   // jump of time (a time zero, or time held while it aligns) resets it: windows queued
   // before a time zero are dropped with it.
   t_jump <= (tg2 >> 1) != (t_r + 48'd1);
   fl_clr <= clr_g | clr_st;                            // the G pulse seen at either phase
   c_take <= 1'b0;
   c_w_v  <= 1'b0;
   tog_r <= g_tog;
   g_pend_r <= g_pend;
   if (!rresetn) begin
      r_ack <= 1'b0; rec_valid <= 1'b0; bad_q <= 1'b0; tw_race <= 1'b0;
   end else begin
      // cycle 1: take the word. The toggle is registered in R first (tog_r), so g_w has
      // been stable for at least one R clock (2 G) when it is taken: the constraints give
      // g_w -> R a 2-G multicycle, which this honours (g_w changes only after r_ack has
      // gone back to G; the bench asserts it). c_w is the only register fed from G here.
      if (r_ack != tog_r) begin
         r_ack <= tog_r; c_w_v <= 1'b1; c_w <= g_w;
      end
      // cycle 2: decode, read the template (R to R)
      if (c_w_v) begin
         c_take <= 1'b1;
         c_ok <= c_w[167] && c_w[166:164] == 3'd1;
         c_t <= tmem[c_w[152 +: TL]];
      end
      // A template written while a window is between its push and this read (it may then
      // use either version) is a software error: sticky TRACE, cleared with BADCMD.
      if (t_we && (g_pend_r || c_w_v || (r_ack != tog_r))) tw_race <= 1'b1;
      if (ca_s[2] ^ ca_s[1]) tw_race <= 1'b0;
      // cycle 3: the record
      rec_valid <= c_take && c_ok;
      if (c_take && !c_ok) bad_q <= 1'b1;
      if (ca_s[2] ^ ca_s[1]) bad_q <= 1'b0;
      rec_s     <= {1'b0, c_w[79:33]};                        // n0 = 4 T + sub: R clock = T / 2
      rec_sub   <= {c_w[32], c_w[1:0]};
      rec_tag   <= c_w[31:16];
      {rec_trace, rec_thr, rec_waddr, rec_wen, rec_nm1, rec_phase, rec_pinc} <= c_t;
   end
end

`ifndef SYNTHESIS
// The g_w -> R multicycle (2 G setup) assumes g_w does not change while a word is pending,
// and that it has changed at least 2 G periods before the R edge that takes it.
reg [167:0] g_w_prev; reg g_pend_prev = 1'b0;
realtime t_gw = 0, t_ge = 0, g_per = 0;
always @(g_w) t_gw = $realtime;
always @(posedge gclk) begin
   if (t_ge > 0) g_per = $realtime - t_ge;
   t_ge = $realtime;
   g_w_prev <= g_w; g_pend_prev <= g_pend;
   if (g_pend && g_pend_prev && g_w !== g_w_prev)
      $error("q2_ro: g_w changed while pending at %0t", $time);
end
always @(posedge rclk)
   if (rresetn && r_ack != tog_r && g_per > 0 && $realtime - t_gw < 2 * g_per - 0.001)
      $error("q2_ro: g_w taken %0.3f ns after it changed (G period %0.3f) at %0t", $realtime - t_gw, g_per, $time);
`endif

// ================================================================ the readout
wire res_valid, res_bit, res_late, res_ovl, rb_valid, rb_bit;
wire [15:0] res_tag, rb_tag;
wire [31:0] res_seq;
wire [47:0] res_a, res_i, res_q;
qick2_readout #(.K(1), .L(L), .CPLX(0), .W(1), .NW(NW), .QD(QD)) u_ro (
   .clk(rclk), .rst(!rresetn || t_jump), .t_now(t_r), .x_in(x),
   .rec_valid(rec_valid), .rec_s(rec_s), .rec_sub(rec_sub), .rec_nm1(rec_nm1),
   .rec_pinc(rec_pinc), .rec_phase(rec_phase), .rec_wen(rec_wen), .rec_waddr(rec_waddr), .rec_thr(rec_thr),
   .rec_tag(rec_tag), .rec_trace(rec_trace),
   .w_we(w_we), .w_addr(w_addr_q), .w_data(w_data_q),
   .res_valid(res_valid), .res_tag(res_tag), .res_seq(res_seq), .res_a(res_a), .res_i(res_i), .res_q(res_q),
   .res_bit(res_bit), .res_late(res_late), .res_ovl(res_ovl),
   .rb_valid(rb_valid), .rb_bit(rb_bit), .rb_tag(rb_tag),
   .tr_valid(tr_valid), .tr_first(tr_first), .tr_last(tr_last), .tr_tag(tr_tag), .tr_i(tr_i), .tr_q(tr_q),
   .fl_clr(fl_clr), .fl_late(fl_late), .fl_ovl(fl_ovl), .fl_drop(fl_drop),
   .ff_valid(ff_valid), .ff_kind(ff_kind), .ff_time(ff_time), .ff_tag(ff_tag),
   .ev_dec(ev_dec), .ev_drop(), .ev_time());

// ================================================================ result FIFO (R -> AXI)
wire f_full_r;
reg lost_q = 1'b0;
reg [31:0] nres = 32'd0;
assign lost_r = lost_q;
(* ASYNC_REG = "TRUE" *) reg [1:0] rmode_s = 2'b00;      // static configuration bit
always_ff @(posedge rclk) rmode_s <= {rmode_s[0], rmode_q};
wire res_keep = res_valid && !(rmode_s[1] && res_tag[15:14] == 2'b00);
always_ff @(posedge rclk) begin
   if (!rresetn) begin lost_q <= 1'b0; nres <= 32'd0; end
   else begin
      if (res_keep && f_full_r) lost_q <= 1'b1;
      if (res_keep && !f_full_r) nres <= nres + 1;
      if (ca_s[2] ^ ca_s[1]) lost_q <= 1'b0;
   end
end
wire [223:0] f_din = {16'd0, res_q[47:32], res_q[31:0], res_i[47:16], res_i[15:0], res_a[47:32], res_a[31:0],
                      res_seq, res_bit, res_late, res_ovl, 13'd0, res_tag};
xpm_fifo_async #(
   .CDC_SYNC_STAGES(2), .DOUT_RESET_VALUE("0"), .ECC_MODE("no_ecc"), .FIFO_MEMORY_TYPE("auto"),
   .FIFO_READ_LATENCY(0), .FIFO_WRITE_DEPTH(1 << FD), .FULL_RESET_VALUE(1), .PROG_EMPTY_THRESH(3),
   .PROG_FULL_THRESH(7), .RD_DATA_COUNT_WIDTH(1), .READ_DATA_WIDTH(224), .READ_MODE("fwft"),
   .RELATED_CLOCKS(0), .SIM_ASSERT_CHK(0), .USE_ADV_FEATURES("0000"), .WAKEUP_TIME(0),
   .WRITE_DATA_WIDTH(224), .WR_DATA_COUNT_WIDTH(1)
) u_res (
   .wr_clk(rclk), .rst(!rresetn), .wr_en(res_keep && !f_full_r), .din(f_din), .full(f_full_r),
   .rd_clk(aclk), .rd_en(pop), .dout(f_dout), .empty(f_empty),
   .sleep(1'b0), .injectdbiterr(1'b0), .injectsbiterr(1'b0),
   .almost_empty(), .almost_full(), .data_valid(), .dbiterr(), .overflow(), .prog_empty(), .prog_full(),
   .rd_data_count(), .rd_rst_busy(), .sbiterr(), .underflow(), .wr_ack(), .wr_data_count(), .wr_rst_busy());
(* ASYNC_REG = "TRUE" *) reg [1:0] ff_a = 2'b00;
always_ff @(posedge aclk) ff_a <= {ff_a[0], f_full_r};
assign f_full = ff_a[1];
// NRES: Gray crossing
reg [31:0] nres_gray;
always_ff @(posedge rclk) nres_gray <= nres ^ (nres >> 1);
(* ASYNC_REG = "TRUE" *) reg [31:0] ng1, ng2;
always_ff @(posedge aclk) begin ng1 <= nres_gray; ng2 <= ng1; end
function automatic logic [31:0] g2b(input logic [31:0] g);
   g2b[31] = g[31];
   for (int i = 30; i >= 0; i--) g2b[i] = g2b[i+1] ^ g[i];
endfunction
assign nres_ax = g2b(ng2);

// ================================================================ result bus and faults (R -> G)
reg rb_tog = 1'b0, rb_b; reg [15:0] rb_t;
reg any_fl_d = 1'b0, f_tog = 1'b0;
wire any_fl = fl_late | fl_ovl | fl_drop | lost_q | bad_q;
always_ff @(posedge rclk) begin
   any_fl_d <= any_fl;
   if (rb_valid) begin rb_tog <= ~rb_tog; rb_b <= rb_bit; rb_t <= rb_tag; end
   if (any_fl && !any_fl_d) f_tog <= ~f_tog;
end
// Into G through one register stage each (toggle and data together, R to G register to
// register), then used: the data was launched with its toggle and is held for an R clock.
// R to G: *_r2g registers load only at G edges that are R edges (g_redge), so these paths
// have two G periods (a 2-G multicycle in the constraints): the toggle and the data launched
// together at an R edge are taken together at the next one.
reg rb_seen = 1'b0, f_seen = 1'b0, rb_tog_r2g = 1'b0, f_tog_r2g = 1'b0, rb_b_r2g; reg [15:0] rb_t_r2g;
always_ff @(posedge gclk) begin
   if (g_redge) begin rb_tog_r2g <= rb_tog; rb_b_r2g <= rb_b; rb_t_r2g <= rb_t; f_tog_r2g <= f_tog; end
   rb_valid_g <= 1'b0; fault_g <= 1'b0;
   if (rb_seen != rb_tog_r2g) begin rb_seen <= rb_tog_r2g; rb_valid_g <= 1'b1; rb_bit_g <= rb_b_r2g; rb_tag_g <= rb_t_r2g; end
   if (f_seen != f_tog_r2g) begin f_seen <= f_tog_r2g; fault_g <= 1'b1; end
end
// BITS: the second bit travels beside the first; the tag's kind is decoded where the word arrives
generate if (BITS) begin : G_bits
   reg b2 = 1'b0, b2_r2g = 1'b0, b2_g = 1'b0, fb_g = 1'b0, sb_g = 1'b0;
   always_ff @(posedge rclk) if (rb_valid) b2 <= $signed(res_i) >= $signed({thr2_hi, thr2_lo});
   always_ff @(posedge gclk) begin
      if (g_redge) b2_r2g <= b2;
      fb_g <= 1'b0;  sb_g <= 1'b0;
      if (rb_seen != rb_tog_r2g) begin
         b2_g <= b2_r2g;
         fb_g <= rb_t_r2g[15] || rb_t_r2g[14];
         sb_g <= (rb_t_r2g[15] || rb_t_r2g[14]) && rb_t_r2g[13];
      end
   end
   assign rb_fb_g = fb_g;  assign rb_sb_g = sb_g;  assign rb_bit2_g = b2_g;
end else begin : G_nobits
   assign rb_fb_g = 1'b0;  assign rb_sb_g = 1'b0;  assign rb_bit2_g = 1'b0;
end endgenerate
endmodule
