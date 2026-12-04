// QICK II averager (stage 1 of slab/notes/qick2-avgcap.md): sums the readout's trace output
// into a table addressed by (row p, time bin b), on chip. Rules and bit-exact model:
// slab/sim/qick2_avgcap/avg_model.py (the RTL follows it op for op).
//
// Input (R clock): the trace of qick2_readout (tr_valid, tr_first, tr_last, tr_tag, tr_i,
// tr_q: y(T), one complex sample per R clock, for windows whose template has trace = 1)
// and the readout's decision event ev_dec (0 on time, 1 late, 2 overlap), which leaves the
// readout EVD clocks before the window's first trace sample (EVD = DLO - 1 + LY of
// qick2_ro_tone: 22 for L = 8 real lanes).
//
// Windows. At a first sample: tag[15] = 1 -> ignored (feedback windows); not running
// (disabled, clearing, bad configuration), or the first window after a broken one -> off;
// ev_dec != 0 -> late (a late or overlapping window runs shifted in time: never summed);
// p = tag[14:0] >= NROWS -> row; else accepted. An accepted window adds every M samples
// (one bin) into entry p * NBINS + b, b = 0 .. NBINS - 1; extra or missing bins set LEN.
// Per bin: v = sat18(round(sum >> SHIFT)) for I and Q (SAT_IN), then saturating sums
// I (40 bit), Q (40 bit), P = sum of vI^2 + vQ^2 (64 bit unsigned) (SAT_ACC, first (row, bin)).
// Per row (header): count of complete windows (32 bit, saturating), sequence number
// (32 bit: + 1 at bin 0, + 1 at the last bin, so odd while a window writes the row), ovf
// (an entry of the row saturated), bad (a window wrote only part of the row).
// Consistent read of a row while running: read the header, the entries, the header again;
// equal even sequence numbers mean the entries are the row after `count` windows (the
// header is committed one clock after its data).
//
// Pipeline: one op per bin (at most one per clock); read-modify-write with RL-clock memory
// latency; an op whose address is still in flight takes the newest pending value
// (forwarding over the last RL + 3 ops), so the pipeline never stalls. Host reads use clocks
// with no op at the memory port and no write in flight (at M = 1 with gap-free windows they
// wait for a gap).
//
// Registers (AXI clock):
//   0x00 CTRL    rw [0] enable: the configuration below is taken when enable rises
//   0x04 CMD     w  [0] clear the table, headers, counters and flags (STATUS[1] while busy;
//                   waits for the current window); [1] clear counters and flags only
//   0x08 STATUS  r  [0] running, [1] clear pending/busy, [2] read busy, [3] configuration
//                   valid, [4] SAT_IN, [5] SAT_ACC, [6] LEN, [7] ABORT
//   0x0C INFO    r  [7:0] AW, [15:8] RB, [19:16] RL, [20] UltraRAM, [31:24] version (1)
//   0x10 NBINS   rw bins per row (1 .. 2^AW)
//   0x14 NROWS   rw rows (1 .. 2^RB); NBINS * NROWS <= 2^AW
//   0x18 PRESUM  rw M: trace samples (R clocks) per bin (1 .. 16)
//   0x1C SHIFT   rw right shift before rounding to 18 bits (0 .. 15)
//   0x20 RADDR   rw [AW-1:0] index, [29:28] space: 0 entry, 1 row header, 2 status block;
//                   a write starts the read (RDATA reads wait until it is done)
//   0x24..0x38 RDATA0..5 r
//      entry:  I[31:0], I[39:32] sign-extended, Q[31:0], Q[39:32] s.e., P[31:0], P[63:32]
//      header: count, seq, {30'b0, bad, ovf}, 0, 0, 0
//      status index 0: accepted, late, row, off, ignored, {27'b0, fs_valid, ABORT, LEN,
//                      SAT_ACC, SAT_IN};  index 1: first saturating row, bin, 0, 0, 0, 0
`timescale 1ns/1ps
module q2_avg #(
   parameter int    AW  = 15,         // table entries: 2^AW (144 bit each)
   parameter int    RB  = 12,         // rows: up to 2^RB (66-bit headers)
   parameter string MEM = "ultra",    // table memory: "ultra" or "block"
   parameter string MEMH = "block",   // header memory: "block", "ultra" or "distributed"
   parameter int    RL  = 4,          // memory read latency (both memories)
   parameter int    EVD = 22,         // ev_dec to tr_first, R clocks (>= 1)
   parameter int    AI  = 40,         // I and Q sum width (signed); the bench uses less to reach saturation
   parameter int    AP  = 64          // power sum width (unsigned, <= 64)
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
   // R domain: the readout's trace and decision event
   input  wire            rclk,
   input  wire            rresetn,
   input  wire            tr_valid,
   input  wire            tr_first,
   input  wire            tr_last,
   input  wire [15:0]     tr_tag,
   input  wire [26:0]     tr_i,
   input  wire [26:0]     tr_q,
   input  wire [1:0]      ev_dec
);
assign s_bresp = 2'b00; assign s_rresp = 2'b00;
localparam int IW = (AW > RB) ? AW : RB;       // read index width
localparam int EW = 2 * AI + AP;                // entry: {P, Q, I} (144 bit at the defaults)
localparam int HW = 66;                         // header: {bad, ovf, seq32, cnt32}
localparam int F  = RL + 3;                     // forwarding depth
localparam int CDLY = 4, KS = 2 + CDLY;
// xpm takes the memory kind as a number here: Vivado synthesis rejects a `string` parameter
// in xpm's own comparisons (Synth 8-281); 1 distributed, 2 block, 3 ultra
localparam int MEMP  = (MEM  == "ultra") ? 3 : (MEM  == "distributed") ? 1 : 2;
localparam int MEMHP = (MEMH == "ultra") ? 3 : (MEMH == "distributed") ? 1 : 2;

// ================================================================ AXI side
reg          en_q = 1'b0;
reg  [AW:0]  nb_q = '0;
reg  [RB:0]  nr_q = '0;
reg  [4:0]   m_q = 5'd1;
reg  [3:0]   sh_q = 4'd0;
reg  [IW-1:0] ra_q = '0;
reg  [1:0]   rs_q = 2'd0;
reg          clr_tog = 1'b0, cf_tog = 1'b0, rd_tog = 1'b0;
wire [AW+RB+1:0] cap_prod = nb_q * nr_q;
wire         ok_q = (nb_q != 0) && (nr_q != 0) && (nr_q <= (1 << RB)) && (cap_prod <= (1 << AW))
                    && (m_q >= 1) && (m_q <= 16);
wire [191:0] rd_res;                            // 6 words, quasi-static once done
wire         rd_ack_r;                          // R: toggles when a read is done
(* ASYNC_REG = "TRUE" *) reg [1:0] rk_s = 2'b00;
(* ASYNC_REG = "TRUE" *) reg [7:0] st_s1 = 8'd0, st_s2 = 8'd0;
wire [7:0]   st_r;
wire         rd_busy_a = (rk_s[1] != rd_tog);
reg          rpend = 1'b0;
reg  [2:0]   rsel;
always_ff @(posedge aclk) begin
   rk_s <= {rk_s[0], rd_ack_r};
   st_s1 <= st_r; st_s2 <= st_s1;
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      rpend <= 1'b0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h00: en_q <= s_wdata[0];
            8'h04: begin if (s_wdata[0]) clr_tog <= ~clr_tog; if (s_wdata[1]) cf_tog <= ~cf_tog; end
            8'h10: nb_q <= s_wdata[AW:0];
            8'h14: nr_q <= s_wdata[RB:0];
            8'h18: m_q <= s_wdata[4:0];
            8'h1C: sh_q <= s_wdata[3:0];
            8'h20: if (!rd_busy_a) begin ra_q <= s_wdata[IW-1:0]; rs_q <= s_wdata[29:28]; rd_tog <= ~rd_tog; end
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid && !rpend) begin
         s_arready <= 1'b1;
         case (s_araddr[7:0])
            8'h00: begin s_rdata <= {31'd0, en_q}; s_rvalid <= 1'b1; end
            8'h08: begin s_rdata <= {24'd0, st_s2[7:4], ok_q, rd_busy_a, st_s2[1:0]}; s_rvalid <= 1'b1; end
            8'h0C: begin s_rdata <= {8'd1, 3'd0, (MEM == "ultra") ? 1'b1 : 1'b0, 4'(RL), 8'(RB), 8'(AW)}; s_rvalid <= 1'b1; end
            8'h10: begin s_rdata <= 32'(nb_q); s_rvalid <= 1'b1; end
            8'h14: begin s_rdata <= 32'(nr_q); s_rvalid <= 1'b1; end
            8'h18: begin s_rdata <= 32'(m_q); s_rvalid <= 1'b1; end
            8'h1C: begin s_rdata <= 32'(sh_q); s_rvalid <= 1'b1; end
            8'h20: begin s_rdata <= {2'd0, rs_q, 28'(ra_q)}; s_rvalid <= 1'b1; end
            8'h24, 8'h28, 8'h2C, 8'h30, 8'h34, 8'h38: begin
               rpend <= 1'b1; rsel <= 3'((s_araddr[7:0] - 8'h24) >> 2);
            end
            default: begin s_rdata <= 32'hDEADBEEF; s_rvalid <= 1'b1; end
         endcase
      end
      if (rpend && !rd_busy_a) begin
         rpend <= 1'b0; s_rvalid <= 1'b1;
         s_rdata <= rd_res[32*rsel +: 32];
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ================================================================ R side: control
(* ASYNC_REG = "TRUE" *) reg [1:0] en_s = 2'b00;
reg  [KS:2] en_d = '0;
(* ASYNC_REG = "TRUE" *) reg [2:0] clr_s = 3'b000, cf_s = 3'b000;
(* ASYNC_REG = "TRUE" *) reg [1:0] rd_s = 2'b00;
reg  [KS:2] rd_d = '0;
reg          en_r = 1'b0, ok_r = 1'b0;
reg  [AW:0]  nb_r = '0;
reg  [RB:0]  nr_r = '0;
reg  [3:0]   m1_r = 4'd0, sh_r = 4'd0;
reg          clr_pend = 1'b0, clearing = 1'b0;
reg  [IW:0]  ci = '0;
reg  [4:0]   idle = '0;
wire         clr_req = clr_s[2] ^ clr_s[1];
wire         cf_req  = clr_req || (cf_s[2] ^ cf_s[1]);
wire         run = en_r && ok_r && !clr_pend && !clearing;
always_ff @(posedge rclk) begin
   en_s <= {en_s[0], en_q};
   en_d <= {en_d[KS-1:2], en_s[1]};
   clr_s <= {clr_s[1:0], clr_tog};
   cf_s <= {cf_s[1:0], cf_tog};
   rd_s <= {rd_s[0], rd_tog};
   rd_d <= {rd_d[KS-1:2], rd_s[1]};
   if (!rresetn) begin
      en_r <= 1'b0;
   end else begin
      // the configuration is quasi-static: written before enable, held while it crosses
      if (en_d[KS-1] && !en_d[KS]) begin
         en_r <= 1'b1; ok_r <= ok_q; nb_r <= nb_q; nr_r <= nr_q; m1_r <= 4'(m_q - 5'd1); sh_r <= sh_q;
      end else if (!en_d[KS-1]) en_r <= 1'b0;
   end
end

// ================================================================ S0: inputs, ev_dec delay
reg        v0 = 1'b0, f0 = 1'b0, l0 = 1'b0;
reg [15:0] tag0;
reg signed [26:0] i0, q0;
reg [1:0]  evd [0:EVD];
always_ff @(posedge rclk) begin
   v0 <= tr_valid && rresetn; f0 <= tr_first; l0 <= tr_last; tag0 <= tr_tag; i0 <= tr_i; q0 <= tr_q;
   evd[0] <= ev_dec;
   for (int k = 1; k <= EVD; k++) evd[k] <= evd[k-1];
end
wire [1:0] e0 = evd[EVD];          // the decision event of the window whose first sample is in S0

// ================================================================ S1: windows, bins, ops
reg              in_win = 1'b0, acc = 1'b0;
reg  [14:0]      row;
reg  [AW:0]      b;
reg  [3:0]       s;
reg  signed [30:0] psI = '0, psQ = '0;
// next state and the op of this clock
logic            n_in_win, n_acc;
logic [14:0]     n_row;
logic [AW:0]     n_b;
logic [3:0]      n_s;
logic signed [30:0] n_psI, n_psQ;
logic            o_v, o_den, o_cinc, o_bad;
logic [14:0]     o_row;
logic [AW:0]     o_bin;
logic signed [30:0] o_I, o_Q;
logic [1:0]      o_sinc;
logic            c_acc, c_late, c_row, c_off, c_ign, set_abort, set_len;
always_comb begin
   n_in_win = in_win; n_acc = acc; n_row = row; n_b = b; n_s = s; n_psI = psI; n_psQ = psQ;
   o_v = 1'b0; o_den = 1'b0; o_cinc = 1'b0; o_bad = 1'b0; o_row = row; o_bin = b;
   o_I = '0; o_Q = '0; o_sinc = 2'd0;
   c_acc = 1'b0; c_late = 1'b0; c_row = 1'b0; c_off = 1'b0; c_ign = 1'b0;
   set_abort = 1'b0; set_len = 1'b0;
   if (v0) begin
      if (f0) begin
         if (in_win) begin
            set_abort = 1'b1;
            if (acc && b != 0 && b < nb_r) begin
               o_v = 1'b1; o_row = row; o_sinc = 2'd1; o_bad = 1'b1;
            end
         end
         n_in_win = 1'b1; n_acc = 1'b0; n_row = tag0[14:0]; n_b = '0; n_s = '0; n_psI = '0; n_psQ = '0;
         if (in_win)                                 c_off = 1'b1;
         else if (tag0[15])                          c_ign = 1'b1;
         else if (!run)                              c_off = 1'b1;
         else if (e0 != 2'd0)                        c_late = 1'b1;
         else if ({1'b0, tag0[14:0]} >= 16'(nr_r))  c_row = 1'b1;
         else begin                                  c_acc = 1'b1; n_acc = 1'b1; end
      end else if (!in_win) begin
         set_abort = 1'b1;                           // a sample outside any window
      end
      if (n_acc) begin
         n_psI = n_psI + 31'(i0);
         n_psQ = n_psQ + 31'(q0);
         if (n_s == m1_r) begin
            if (n_b < nb_r) begin
               o_v = 1'b1; o_den = 1'b1; o_row = n_row; o_bin = n_b; o_I = n_psI; o_Q = n_psQ;
               o_sinc = 2'((n_b == 0) ? 1 : 0) + 2'((n_b == nb_r - 1) ? 1 : 0);
               o_cinc = (n_b == nb_r - 1);
               n_b = n_b + 1'b1;
            end else set_len = 1'b1;
            n_s = '0; n_psI = '0; n_psQ = '0;
         end else n_s = n_s + 1'b1;
      end
      if (l0 && (f0 || in_win)) begin
         if (n_acc) begin
            if (n_s != 0 || n_b < nb_r) set_len = 1'b1;
            if (n_b != 0 && n_b < nb_r) begin
               if (o_v && o_den) begin o_sinc = o_sinc + 2'd1; o_bad = 1'b1; end
               else begin o_v = 1'b1; o_den = 1'b0; o_row = n_row; o_sinc = 2'd1; o_bad = 1'b1; o_cinc = 1'b0; end
            end
         end
         n_in_win = 1'b0; n_acc = 1'b0;
      end
   end
end

// counters and flags
reg [31:0] n_accd = 0, n_late = 0, n_rowc = 0, n_offc = 0, n_ign = 0;
reg        f_satin = 1'b0, f_satacc = 1'b0, f_len = 1'b0, f_abort = 1'b0;
reg        fs_v = 1'b0; reg [14:0] fs_row = '0; reg [AW:0] fs_bin = '0;
wire       satin_ev, satacc_ev; wire [14:0] sat_row; wire [AW:0] sat_bin;
always_ff @(posedge rclk) begin
   if (!rresetn) begin
      in_win <= 1'b0; acc <= 1'b0;
   end else begin
      in_win <= n_in_win; acc <= n_acc; row <= n_row; b <= n_b; s <= n_s; psI <= n_psI; psQ <= n_psQ;
   end
   if (!rresetn || cf_req) begin
      n_accd <= 0; n_late <= 0; n_rowc <= 0; n_offc <= 0; n_ign <= 0;
      f_satin <= 1'b0; f_satacc <= 1'b0; f_len <= 1'b0; f_abort <= 1'b0; fs_v <= 1'b0;
   end else begin
      n_accd <= n_accd + c_acc; n_late <= n_late + c_late; n_rowc <= n_rowc + c_row;
      n_offc <= n_offc + c_off; n_ign <= n_ign + c_ign;
      if (set_abort) f_abort <= 1'b1;
      if (set_len) f_len <= 1'b1;
      if (satin_ev) f_satin <= 1'b1;
      if (satacc_ev) begin
         f_satacc <= 1'b1;
         if (!fs_v) begin fs_v <= 1'b1; fs_row <= sat_row; fs_bin <= sat_bin; end
      end
   end
end

// ================================================================ S2..S5: round, squares, address
// op fields carried along: {den, row, bin, sinc, cinc, bad}
localparam int OW = 1 + 15 + (AW + 1) + 2 + 1 + 1;
reg              v1 = 1'b0;
reg  [OW-1:0]    w1;
reg  signed [30:0] I1, Q1;
always_ff @(posedge rclk) begin
   v1 <= o_v && rresetn; w1 <= {o_den, o_row, o_bin, o_sinc, o_cinc, o_bad}; I1 <= o_I; Q1 <= o_Q;
end
// S2: round and saturate to 18 bits
function automatic logic signed [17:0] rsat(input logic signed [30:0] x, input logic [3:0] sh, output logic sat);
   logic signed [31:0] t;
   t = 32'(x) + ((sh == 0) ? 32'sd0 : (32'sd1 <<< (sh - 1)));
   t = t >>> sh;
   if (t > 32'sd131071)       begin rsat = 18'sd131071;  sat = 1'b1; end
   else if (t < -32'sd131072) begin rsat = -18'sd131072; sat = 1'b1; end
   else                       begin rsat = 18'(t);       sat = 1'b0; end
endfunction
reg              v2 = 1'b0, si2 = 1'b0;
reg  [OW-1:0]    w2;
reg  signed [17:0] vI2, vQ2;
always_ff @(posedge rclk) begin
   logic sa, sb;
   v2 <= v1; w2 <= w1;
   vI2 <= rsat(I1, sh_r, sa);
   vQ2 <= rsat(Q1, sh_r, sb);
   si2 <= v1 && w1[OW-1] && (sa || sb);
end
assign satin_ev = si2;
// S3, S4: squares and row * NBINS (DSP, registered in and out)
// S5 is p[0] of the data RMW pipeline below: the address at the memory.
// p[RL]: data out, forward, add (SA); write at SA + 1
reg              v3 = 1'b0, v4 = 1'b0;
reg  [OW-1:0]    w3, w4;
reg  signed [17:0] vI3, vQ3, vI4, vQ4;
reg  [35:0]      sqI4, sqQ4;
reg  [14:0]      ra3;
reg  [AW:0]      rb3;
reg  [AW+15:0]   mul4;
reg              pv  [0:RL];
reg  [OW-1:0]    pw  [0:RL];
reg  [AW-1:0]    pa  [0:RL];
reg  signed [17:0] pI [0:RL], pQ [0:RL];
reg  [35:0]      pP  [0:RL];
always_ff @(posedge rclk) begin
   v3 <= v2; w3 <= w2; vI3 <= vI2; vQ3 <= vQ2; ra3 <= w2[OW-2 -: 15]; rb3 <= nb_r;
   v4 <= v3; w4 <= w3; vI4 <= vI3; vQ4 <= vQ3;
   sqI4 <= vI3 * vI3; sqQ4 <= vQ3 * vQ3; mul4 <= ra3 * rb3;
   pv[0] <= v4 && rresetn; pw[0] <= w4; pI[0] <= vI4; pQ[0] <= vQ4;
   pP[0] <= sqI4 + sqQ4;
   pa[0] <= AW'(mul4 + w4[OW-17 -: AW+1]);
   for (int k = 1; k <= RL; k++) begin
      pv[k] <= pv[k-1] && rresetn; pw[k] <= pw[k-1]; pa[k] <= pa[k-1];
      pI[k] <= pI[k-1]; pQ[k] <= pQ[k-1]; pP[k] <= pP[k-1];
   end
end
wire p_den_sa = pw[RL][OW-1];
// forwarding history: h[1] = the op at SA one clock ago
reg              hv  [1:F];
reg  [AW-1:0]    ha  [1:F];
reg  [EW-1:0]    hd  [1:F];
reg  [F:1]       hit;                          // for the op entering SA next clock
always_ff @(posedge rclk) begin
   // the op now at p[RL-1] meets, one clock later, h[1] = (op now at SA) and h[j] = h[j-1] now
   hit[1] <= pv[RL] && pw[RL][OW-1] && pa[RL] == pa[RL-1];
   for (int j = 2; j <= F; j++) hit[j] <= hv[j-1] && ha[j-1] == pa[RL-1];
end
wire [EW-1:0] dout;
logic [EW-1:0] old;
always_comb begin
   old = dout;
   for (int j = F; j >= 1; j--) if (hit[j]) old = hd[j];
end
// saturating sums: an I or Q sum outside AI bits signed, or P beyond AP bits, clamps
logic signed [AI:0] sI, sQ;
logic [AP:0]        sP;
logic [AI-1:0]      nI, nQ;
logic [AP-1:0]      nP;
logic               sat_any;
localparam logic signed [AI:0] IMAX = {2'b00, {(AI-1){1'b1}}};
localparam logic signed [AI:0] IMIN = {2'b11, {(AI-1){1'b0}}};
always_comb begin
   sI = (AI+1)'($signed(old[AI-1:0])) + (AI+1)'(pI[RL]);
   sQ = (AI+1)'($signed(old[2*AI-1:AI])) + (AI+1)'(pQ[RL]);
   sP = {1'b0, old[EW-1:2*AI]} + (AP+1)'(pP[RL]);
   sat_any = 1'b0;
   if (sI > IMAX)      begin nI = IMAX[AI-1:0]; sat_any = 1'b1; end
   else if (sI < IMIN) begin nI = IMIN[AI-1:0]; sat_any = 1'b1; end
   else nI = sI[AI-1:0];
   if (sQ > IMAX)      begin nQ = IMAX[AI-1:0]; sat_any = 1'b1; end
   else if (sQ < IMIN) begin nQ = IMIN[AI-1:0]; sat_any = 1'b1; end
   else nQ = sQ[AI-1:0];
   if (sP[AP])         begin nP = '1; sat_any = 1'b1; end
   else nP = sP[AP-1:0];
end
reg              we = 1'b0;
reg  [AW-1:0]    wa;
reg  [EW-1:0]    wd;
reg              sat_r = 1'b0, satev_r = 1'b0;
reg  [14:0]      satrow_r;
reg  [AW:0]      satbin_r;
always_ff @(posedge rclk) begin
   hv[1] <= pv[RL] && p_den_sa; ha[1] <= pa[RL]; hd[1] <= {nP, nQ, nI};
   for (int j = 2; j <= F; j++) begin hv[j] <= hv[j-1]; ha[j] <= ha[j-1]; hd[j] <= hd[j-1]; end
   sat_r   <= pv[RL] && p_den_sa && sat_any;     // to the header of this op (next clock)
   satev_r <= pv[RL] && p_den_sa && sat_any;
   satrow_r <= pw[RL][OW-2 -: 15]; satbin_r <= pw[RL][OW-17 -: AW+1];
   if (clearing) begin
      we <= (ci < (1 << AW)); wa <= AW'(ci); wd <= '0;
   end else begin
      we <= pv[RL] && p_den_sa && rresetn; wa <= pa[RL]; wd <= {nP, nQ, nI};
   end
end
assign satacc_ev = satev_r;
assign sat_row = satrow_r;
assign sat_bin = satbin_r;

// ================================================================ header RMW pipeline (one clock behind)
reg              qv  [0:RL];
reg  [14:0]      qr  [0:RL];
reg  [3:0]       qf  [0:RL];                   // {sinc[1:0], cinc, bad}
always_ff @(posedge rclk) begin
   qv[0] <= pv[0] && rresetn; qr[0] <= pw[0][OW-2 -: 15]; qf[0] <= pw[0][3:0];
   for (int k = 1; k <= RL; k++) begin qv[k] <= qv[k-1] && rresetn; qr[k] <= qr[k-1]; qf[k] <= qf[k-1]; end
end
reg              gv  [1:F];
reg  [14:0]      ga  [1:F];
reg  [HW-1:0]    gd  [1:F];
reg  [F:1]       ghit;
always_ff @(posedge rclk) begin
   ghit[1] <= qv[RL] && qr[RL] == qr[RL-1];
   for (int j = 2; j <= F; j++) ghit[j] <= gv[j-1] && ga[j-1] == qr[RL-1];
end
wire [HW-1:0] hdout;
logic [HW-1:0] hold;
always_comb begin
   hold = hdout;
   for (int j = F; j >= 1; j--) if (ghit[j]) hold = gd[j];
end
logic [HW-1:0] hnew;
logic [32:0]   cs;
always_comb begin
   cs = {1'b0, hold[31:0]} + 33'(qf[RL][1]);
   hnew[31:0]  = cs[32] ? 32'hFFFF_FFFF : cs[31:0];
   hnew[63:32] = hold[63:32] + 32'(qf[RL][3:2]);
   hnew[64]    = hold[64] | sat_r;
   hnew[65]    = hold[65] | qf[RL][0];
end
reg              hwe = 1'b0;
reg  [RB-1:0]    hwa;
reg  [HW-1:0]    hwd;
always_ff @(posedge rclk) begin
   gv[1] <= qv[RL]; ga[1] <= qr[RL]; gd[1] <= hnew;
   for (int j = 2; j <= F; j++) begin gv[j] <= gv[j-1]; ga[j] <= ga[j-1]; gd[j] <= gd[j-1]; end
   if (clearing) begin
      hwe <= (ci < (1 << RB)); hwa <= RB'(ci); hwd <= '0;
   end else begin
      hwe <= qv[RL] && rresetn; hwa <= RB'(qr[RL]); hwd <= hnew;
   end
end

// ================================================================ clear engine
logic pipe_busy;
always_comb begin
   pipe_busy = v1 || v2 || v3 || v4 || we || hwe;
   for (int k = 0; k <= RL; k++) pipe_busy = pipe_busy || pv[k] || qv[k];
end
always_ff @(posedge rclk) begin
   if (!rresetn) begin
      clr_pend <= 1'b0; clearing <= 1'b0; idle <= '0;
   end else begin
      idle <= (pipe_busy || o_v) ? '0 : ((idle == 5'd31) ? idle : idle + 1'b1);
      if (clr_req) clr_pend <= 1'b1;
      if (clr_pend && !clearing && !in_win && idle >= 5'(RL + 12)) begin
         clearing <= 1'b1; ci <= '0;
      end
      if (clearing) begin
         if (ci == (IW+1)'((1 << IW) - 1)) begin clearing <= 1'b0; clr_pend <= 1'b0; end
         ci <= ci + 1'b1;
      end
   end
end

// ================================================================ host reads
reg            rq = 1'b0, rdone_t = 1'b0;
reg [RL-1:0]   hrd = '0;                       // host read in flight: data at the memory output with bit RL-1
reg [IW-1:0]   rq_a;
reg [1:0]      rq_s;
reg [191:0]    rres;
wire host_issue = rq && (hrd == 0) && !pv[0] && !qv[0] && !we && !hwe;
always_ff @(posedge rclk) begin
   hrd <= hrd << 1;
   if (!rresetn) begin
      rq <= 1'b0; hrd <= '0;
   end else begin
      if (rd_d[KS] ^ rd_d[KS-1]) begin
         rq_a <= ra_q; rq_s <= rs_q;                 // quasi-static, taken CDLY clocks after the sync
         if (rs_q == 2'd2) begin
            rres <= (ra_q[0] == 1'b0)
                 ? {27'd0, fs_v, f_abort, f_len, f_satacc, f_satin, n_ign, n_offc, n_rowc, n_late, n_accd}
                 : {128'd0, 32'(fs_bin), 32'(fs_row)};
            rdone_t <= ~rdone_t;
         end else rq <= 1'b1;
      end
      if (host_issue) begin rq <= 1'b0; hrd[0] <= 1'b1; end
      if (hrd[RL-1]) begin
         if (rq_s == 2'd0)
            rres <= {64'(dout[EW-1:2*AI]), 64'($signed(dout[2*AI-1:AI])), 64'($signed(dout[AI-1:0]))};
         else
            rres <= {96'd0, 30'd0, hdout[65], hdout[64], hdout[63:32], hdout[31:0]};
         rdone_t <= ~rdone_t;
      end
   end
end
assign rd_res = rres;
assign rd_ack_r = rdone_t;
// STATUS bits leave R from a register: no combinational logic before the AXI-side synchroniser
// (a glitch of clr_pend || clearing at the hand-over could read as "clear done" for one AXI clock).
reg [7:0] st_q = 8'd0;
always_ff @(posedge rclk) st_q <= {f_abort, f_len, f_satacc, f_satin, 1'b0, 1'b0, clr_pend || clearing, en_r && ok_r};
assign st_r = st_q;

// ================================================================ memories
wire [AW-1:0] rda  = host_issue ? AW'(rq_a) : pa[0];
wire [RB-1:0] hrda = host_issue ? RB'(rq_a) : RB'(qr[0]);
xpm_memory_sdpram #(
   .ADDR_WIDTH_A(AW), .ADDR_WIDTH_B(AW), .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(EW),
   .CASCADE_HEIGHT(0), .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
   .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"), .MEMORY_OPTIMIZATION("true"),
   .MEMORY_PRIMITIVE(MEMP), .MEMORY_SIZE((1 << AW) * EW), .MESSAGE_CONTROL(0),
   .READ_DATA_WIDTH_B(EW), .READ_LATENCY_B(RL), .READ_RESET_VALUE_B("0"),
   .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"), .SIM_ASSERT_CHK(0), .USE_EMBEDDED_CONSTRAINT(0),
   .USE_MEM_INIT(0), .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(EW), .WRITE_MODE_B("read_first")
) u_tab (
   .clka(rclk), .ena(we), .wea(we), .addra(wa), .dina(wd), .injectdbiterra(1'b0), .injectsbiterra(1'b0),
   .clkb(rclk), .enb(1'b1), .addrb(rda), .doutb(dout), .regceb(1'b1), .rstb(1'b0),
   .sleep(1'b0), .dbiterrb(), .sbiterrb());
xpm_memory_sdpram #(
   .ADDR_WIDTH_A(RB), .ADDR_WIDTH_B(RB), .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(HW),
   .CASCADE_HEIGHT(0), .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
   .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"), .MEMORY_OPTIMIZATION("true"),
   .MEMORY_PRIMITIVE(MEMHP), .MEMORY_SIZE((1 << RB) * HW), .MESSAGE_CONTROL(0),
   .READ_DATA_WIDTH_B(HW), .READ_LATENCY_B(RL), .READ_RESET_VALUE_B("0"),
   .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"), .SIM_ASSERT_CHK(0), .USE_EMBEDDED_CONSTRAINT(0),
   .USE_MEM_INIT(0), .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(HW), .WRITE_MODE_B("read_first")
) u_hdr (
   .clka(rclk), .ena(hwe), .wea(hwe), .addra(hwa), .dina(hwd), .injectdbiterra(1'b0), .injectsbiterra(1'b0),
   .clkb(rclk), .enb(1'b1), .addrb(hrda), .doutb(hdout), .regceb(1'b1), .rstb(1'b0),
   .sleep(1'b0), .dbiterrb(), .sbiterrb());
endmodule
