// QICK II sequence streaming, one channel (slab/notes/qick2-stream-rtl.md; the format and the rules
// are those of qick_lib/qick/qick2/stream.py): the ring between the memory clock (mclk) and the
// player clock (gclk), and the unpacker that turns segments into headers and pulse records.
//
//   q2_stream_rd --beats of 32 B--> ring (4 block RAMs, 16 KB) --8 B words--> unpacker --> player
//
// OPENING. so_valid (from the player, or the conductor for its own client) drops everything read so
// far and asks the reader for stream so_idx. The reader answers with the ring position where the new
// stream begins (behind the bursts still on their way for the old one, which land in front of it and
// are never read). Nothing is reset in either clock, so nothing can be lost between them.
//
// CROSSING (q2_pp). One word each way, forever: a side changes its word only when the other has taken
// the last one. The read position may be old when it arrives (the reader then sees less room than
// there is) and so may the write position (the unpacker then sees less data): both are safe.
//
// UNPACKER. Stage A takes one 8-byte word per cycle and separates headers from data; stage B makes one
// record per cycle from the data words, of any format, without a gap between segments of GRID8 and
// SHORT32 records (a header takes one of A's cycles; an 8-byte record fills a word, so FULL64
// segments have one gap per header, as the memory itself would).
// A word that should be a header and is not stops the channel until the next open (ferr).
`timescale 1ns/1ps

// ------------------------------------------------------------------------------- the crossing
module q2_pp #(
   parameter int AW = 8,       // bits a -> b
   parameter int BW = 8        // bits b -> a
)(
   input  wire           aclk,
   input  wire  [AW-1:0] a_in,
   output logic [BW-1:0] a_out = '0,
   input  wire           bclk,
   input  wire  [BW-1:0] b_in,
   output logic [AW-1:0] b_out = '0
);
(* keep = "true" *) logic [AW-1:0] a_hold = '0;    // constrained: *_hold_reg to *_out_reg (stream.xdc)
(* keep = "true" *) logic [BW-1:0] b_hold = '0;
logic a_tog = 1'b0, b_tog = 1'b0;
(* ASYNC_REG = "TRUE" *) logic [1:0] a_s = '0, b_s = '0;
always_ff @(posedge aclk) begin
   a_s <= {a_s[0], b_tog};
   if (a_s[1] == a_tog) begin a_out <= b_hold;  a_hold <= a_in;  a_tog <= ~a_tog; end
end
always_ff @(posedge bclk) begin
   b_s <= {b_s[0], a_tog};
   if (b_s[1] != b_tog) begin b_out <= a_hold;  b_hold <= b_in;  b_tog <= ~b_tog; end
end
endmodule

// ------------------------------------------------------------------------------- the channel
module q2_stream_ch #(
   parameter int RBW = 4,        // log2 of the ring's bursts (4: 16 KB)
   parameter int RDY = 256,      // words in the ring to be "ready" (2 KB), or the whole stream
   parameter bit RAW = 1'b0      // 1: the conductor's client: plain words, no unpacker
)(
   // memory clock: beats from q2_stream_rd, already registered
   input  wire           mclk,
   input  wire           m_we,
   input  wire  [RBW+4:0] m_waddr,
   input  wire  [255:0]  m_wdata,
   output logic          m_oseq,        // open request: differs from the last one served
   output logic [3:0]    m_oidx,
   output logic [5:0]    m_rdb,         // bursts read, modulo 64
   input  wire           m_seq,         // the last request served,
   input  wire  [5:0]    m_start,       // where its stream begins (bursts),
   input  wire  [12:0]   m_vis,         // the end of the data in the ring (words)
   input  wire           m_eos,         // ... which is the end of the stream
   // player clock
   input  wire           gclk,
   input  wire           grst,          // closes the stream
   input  wire           so_valid,
   input  wire  [3:0]    so_idx,
   output logic          sh_we,         // a header: {n, len}
   output logic [39:0]   sh_dat,
   input  wire           sh_room,
   output logic          sr_we,         // a record: {value, ovr, sub, dt, pulse}
   output logic [61:0]   sr_dat,
   input  wire           sr_room,
   output logic          w_valid,       // RAW: words
   output logic [63:0]   w_data,
   input  wire           w_ready,
   output logic          rdy,           // enough is there to start
   output logic          ferr,          // sticky until the next open: not a header
   output logic [12:0]   lvl            // words in the ring, a few cycles old
);
localparam logic [13:0] MAGIC = 14'h2A5C;
localparam int PT = 13;

// ---- the open request and the ring's positions
logic gseq = 1'b0, opening = 1'b0;      // (never reset: the reader's side is not either)
logic want = 1'b0, act = 1'b0, keepo = 1'b0;
logic [3:0]  oidx = '0;
logic        g_seq;  logic [5:0] g_start;  logic [PT-1:0] g_vis;  logic g_eos;
logic [PT-1:0] rp = '0, rp1 = PT'(1);
q2_pp #(.AW(11), .BW(21)) pp (
   .aclk(gclk), .a_in({gseq, oidx, rp[PT-1:7]}), .a_out({g_seq, g_start, g_vis, g_eos}),
   .bclk(mclk), .b_in({m_seq, m_start, m_vis, m_eos}), .b_out({m_oseq, m_oidx, m_rdb}));

logic ne, stall, issue, dead;
(* keep = "true", dont_touch = "true" *) logic [3:0] ren = '1;     // !stall again, one for each of the ring's RAMs: they can be far away
logic flush;
assign flush = so_valid || grst;
assign issue = ne && !stall;
function automatic logic more(input logic [PT-1:0] v, input logic [PT-1:0] r);   // v > r, modulo
   logic [PT-1:0] d;
   d = v + ~r;                                // v - r - 1
   return !d[PT-1];
endfunction
always_ff @(posedge gclk) begin
   if (issue) begin rp <= rp1;  rp1 <= rp1 + 1'b1; end
   ne <= act && !dead && more(g_vis, issue ? rp1 : rp);
   if (so_valid) begin want <= 1'b1;  act <= 1'b0; end
   // the request goes out once the one before it has been served
   if (want && !opening && !so_valid) begin gseq <= ~gseq;  opening <= 1'b1;  keepo <= 1'b1;  want <= 1'b0; end
   if (opening && g_seq == gseq) begin
      opening <= 1'b0;
      rp <= {g_start, 7'd0};  rp1 <= {g_start, 7'd1};
      if (keepo && !so_valid) act <= 1'b1;
      ne <= 1'b0;
   end
   if (flush) begin keepo <= 1'b0;  ne <= 1'b0; end
   if (grst) begin act <= 1'b0;  want <= 1'b0; end
   lvl <= g_vis - rp;
end
// the index is held while the request is on its way
logic [3:0] oidx_w;
always_ff @(posedge gclk) begin
   if (so_valid) oidx_w <= so_idx;
   if (want && !opening) oidx <= oidx_w;
end

// ---- ring: write 32 B, read 8 B (each RAM gives 16 bits of every word)
logic [63:0] q;
generate for (genvar r = 0; r < 4; r++) begin : G_ring
xpm_memory_sdpram #(
   .MEMORY_SIZE(1 << (RBW + 11)), .MEMORY_PRIMITIVE("block"), .CLOCKING_MODE("independent_clock"),
   .WRITE_DATA_WIDTH_A(64), .BYTE_WRITE_WIDTH_A(64), .ADDR_WIDTH_A(RBW + 5),
   .READ_DATA_WIDTH_B(16), .ADDR_WIDTH_B(RBW + 7), .READ_LATENCY_B(2), .WRITE_MODE_B("no_change"),
   .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"), .USE_MEM_INIT(0), .MESSAGE_CONTROL(0),
   .ECC_MODE("no_ecc"), .AUTO_SLEEP_TIME(0), .WAKEUP_TIME("disable_sleep"), .USE_EMBEDDED_CONSTRAINT(0),
   .MEMORY_OPTIMIZATION("true")
) ring (
   .clka(mclk), .ena(1'b1), .wea(m_we), .addra(m_waddr), .dina({m_wdata[192+16*r +: 16], m_wdata[128+16*r +: 16], m_wdata[64+16*r +: 16], m_wdata[16*r +: 16]}),
   .clkb(gclk), .enb(ren[r]), .regceb(ren[r]), .rstb(1'b0), .addrb(rp[RBW+6:0]), .doutb(q[16*r +: 16]),
   .sleep(1'b0), .injectsbiterra(1'b0), .injectdbiterra(1'b0), .sbiterrb(), .dbiterrb());
end endgenerate
logic v1, v2;
always_ff @(posedge gclk) begin
   if (!stall) begin v1 <= issue;  v2 <= v1; end
   if (flush) begin v1 <= 1'b0;  v2 <= 1'b0; end
end

generate if (RAW) begin : G_raw
   // words into a small queue
   (* ram_style = "distributed" *) logic [63:0] m [32];
   logic [4:0] wp, rq;  logic [5:0] n;  logic pop, push;
   assign push = v2 && !stall;  assign pop = w_ready && w_valid;
   always_ff @(posedge gclk) begin
      if (push) m[wp] <= q;
      wp <= wp + push;  rq <= rq + pop;  n <= n + push - pop;
      stall <= n >= 6'd27;  ren <= {4{n < 6'd27}};
      w_valid <= push || (n > 6'(pop));
      if (flush) begin wp <= '0;  rq <= '0;  n <= '0;  w_valid <= 1'b0;  stall <= 1'b0;  ren <= '1; end
   end
   assign w_data = m[rq];
   assign sh_we = 1'b0;  assign sh_dat = '0;  assign sr_we = 1'b0;  assign sr_dat = '0;
   assign dead = 1'b0;  assign ferr = 1'b0;
   always_ff @(posedge gclk) rdy <= act && (g_eos || (lvl >= PT'(RDY) && !lvl[PT-1])) && w_valid;
end else begin : G_unp
   assign w_valid = 1'b0;  assign w_data = '0;

   // ---- P: the word, and what it says if it is a header
   logic pv;  logic [63:0] pw;
   logic [16:0] p_init;  logic [10:0] p_wdec;  logic [7:0] p_dec;  logic p_zero, p_ok;
   wire [1:0] q_f = q[41:40];  wire [7:0] q_st = q[49:42];
   always_ff @(posedge gclk) begin
      if (!stall) begin
         pv <= v2;  pw <= q;
         p_init <= (q_f == 2'd0) ? q[32:16] : {1'b0, q[15:0]};         // cycles, or records
         p_dec  <= (q_f == 2'd0) ? q_st : 8'd1;                        // ... per record slot
         p_wdec <= (q_f == 2'd0) ? {q_st, 3'd0} : (q_f == 2'd1) ? 11'd2 : 11'd1;   // ... per word
         p_zero <= (q_f == 2'd0) ? q[32:16] == 0 : q[15:0] == 0;
         p_ok   <= q[63:50] == MAGIC && q_f != 2'd3 && !(q_f == 2'd0 && (q_st == 0 || q[39:33] != 0));
      end
      if (flush) pv <= 1'b0;
   end

   // ---- A: header or data
   typedef struct packed {
      logic first, lastw, lone; logic [1:0] fmt; logic [7:0] dec; logic [10:0] rem; logic [63:0] w;
   } bw_t;
   logic exph;  logic [16:0] left;  logic [10:0] wdec;  logic [7:0] dec;  logic [1:0] fmt;  logic first;
   logic lw, takeA;
   logic bwe;  bw_t bd;
   assign takeA = pv && !stall && !dead;
   assign lw = left <= 17'(wdec);
   always_ff @(posedge gclk) begin
      sh_we <= takeA && exph && p_ok;
      sh_dat <= {pw[15:0], pw[39:16]};
      bwe <= takeA && !exph;
      bd <= '{first: first, lastw: lw, lone: left <= 17'(dec), fmt: fmt, dec: dec, rem: left[10:0], w: pw};
      if (takeA) begin
         if (exph) begin
            left <= p_init;  wdec <= p_wdec;  dec <= p_dec;  fmt <= pw[41:40];  first <= 1'b1;
            exph <= p_zero;
            if (!p_ok) begin dead <= 1'b1;  ferr <= 1'b1; end
         end else begin
            left <= left - 17'(wdec);  first <= 1'b0;  exph <= lw;
         end
      end
      if (flush) begin exph <= 1'b1;  dead <= 1'b0;  ferr <= 1'b0;  sh_we <= 1'b0;  bwe <= 1'b0; end
   end

   // ---- the words' queue
   (* ram_style = "distributed" *) bw_t bm [32];
   logic [4:0] bwp, brp;  logic [5:0] bn;  logic bne, bpop;
   bw_t bo;  assign bo = bm[brp];
   always_ff @(posedge gclk) begin
      if (bwe) bm[bwp] <= bd;
      bwp <= bwp + bwe;  brp <= brp + bpop;  bn <= bn + bwe - bpop;
      bne <= bwe || (bn > 6'(bpop));
      stall <= bn >= 6'd26 || !sh_room;  ren <= {4{bn < 6'd26 && sh_room}};
      if (flush) begin bwp <= '0;  brp <= '0;  bn <= '0;  bne <= 1'b0;  stall <= 1'b0;  ren <= '1; end
   end

   // ---- B: one record per cycle
   logic wv, ll, lastw;  logic [1:0] wf;  logic [7:0] wd;  logic [10:0] rem;  logic [63:0] w;
   logic [2:0] lane;  logic [15:0] tt, ts;  logic [7:0] pb;
   logic go;
   logic ov, og;  logic [61:0] od;
   assign go = wv && sr_room;
   assign bpop = bne && (!wv || (go && ll));
   assign pb = w[8*lane +: 8];
   assign ts = tt + 16'((wf == 2'd0) ? wd : (lane[2] ? w[47:40] : w[15:8]));
   always_ff @(posedge gclk) begin
      if (go) begin
         lane <= lane + ((wf == 2'd0) ? 3'd1 : 3'd4);
         rem <= rem - 11'(wd);
         ll <= ((wf == 2'd0) ? lane == 3'd6 : 1'b1) || (lastw && 12'(rem) <= {3'd0, wd, 1'b0});
         tt <= ts;
      end
      if (go && ll) wv <= 1'b0;
      if (bpop) begin
         wv <= 1'b1;  w <= bo.w;  wf <= bo.fmt;  wd <= bo.dec;  rem <= bo.rem;  lastw <= bo.lastw;
         lane <= '0;  ll <= bo.fmt == 2'd2 || (bo.lastw && bo.lone);
         if (bo.first) tt <= '0;
      end
      ov <= go;  og <= wf == 2'd0;
      od[7:0]   <= pb;
      od[23:8]  <= (wf == 2'd2) ? w[23:8] : (wf == 2'd0) ? tt : ts;
      od[27:24] <= (wf == 2'd2) ? w[27:24] : 4'd0;
      od[29:28] <= (wf == 2'd2) ? w[29:28] : {1'b0, wf[0]};
      od[61:30] <= (wf == 2'd2) ? w[63:32] : {lane[2] ? w[63:48] : w[31:16], 16'd0};
      if (flush) begin wv <= 1'b0;  ov <= 1'b0; end
   end
   assign sr_we = ov && !(og && &od[7:0]);       // 255 on a grid: no pulse
   assign sr_dat = od;

   logic hseen;
   always_ff @(posedge gclk) begin
      if (sh_we) hseen <= 1'b1;
      rdy <= act && hseen && !dead && (g_eos || (lvl >= PT'(RDY) && !lvl[PT-1]));
      if (flush) begin hseen <= 1'b0;  rdy <= 1'b0; end
   end
end endgenerate
endmodule
