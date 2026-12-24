// DDR4 benchmark traffic generator (slab/notes/qick2-ddr-bench.md has the register map).
//
// NR virtual readers and one writer share one AXI4 port of the memory controller, all in the
// controller's user clock. A reader is what a QICK II stream channel is to the memory: an address
// sequence, a ring of a chosen depth and a constant drain. The ring is counted, not stored: read
// data is checked against the pattern as it arrives and dropped.
//
// Ring model: level = delivered - needed bytes. The drain never waits, so the level goes negative
// when data is late (an underrun) and its minimum says by how many bytes.
`timescale 1ns/1ps
module ddrb_gen #(
   parameter int NR = 17
)(
   input  wire          clk,
   input  wire          rstn,
   input  wire          calib,
   // AXI-Lite slave, 16-bit offsets
   input  wire [15:0]   s_awaddr,
   input  wire          s_awvalid,
   output logic         s_awready,
   input  wire [31:0]   s_wdata,
   input  wire          s_wvalid,
   output logic         s_wready,
   output wire [1:0]    s_bresp,
   output logic         s_bvalid,
   input  wire          s_bready,
   input  wire [15:0]   s_araddr,
   input  wire          s_arvalid,
   output logic         s_arready,
   output logic [31:0]  s_rdata,
   output wire [1:0]    s_rresp,
   output logic         s_rvalid,
   input  wire          s_rready,
   // AXI4 master, 256 bits, one ID
   output logic [31:0]  m_awaddr,
   output logic [7:0]   m_awlen,
   output logic         m_awvalid,
   input  wire          m_awready,
   output logic [255:0] m_wdata,
   output logic         m_wlast,
   output logic         m_wvalid,
   input  wire          m_wready,
   input  wire [1:0]    m_bresp,
   input  wire          m_bvalid,
   output wire          m_bready,
   output logic [31:0]  m_araddr,
   output logic [7:0]   m_arlen,
   output logic         m_arvalid,
   input  wire          m_arready,
   input  wire [255:0]  m_rdata,
   input  wire [1:0]    m_rresp,
   input  wire          m_rlast,
   input  wire          m_rvalid,
   output wire          m_rready
);
`include "ddrb_pat.svh"
localparam logic [31:0] ID = 32'h44445242;           // "DDRB"
localparam logic [31:0] VERSION = {8'd1, 8'(NR), 8'd64, 8'd32};  // version, readers, histogram bins, bytes per beat
localparam int RW = $clog2(NR);

logic rst;
always_ff @(posedge clk) rst <= !rstn;
assign m_bready = 1'b1;
assign m_rready = 1'b1;
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;

// ------------------------------------------------------------------ AXI-Lite and configuration
logic        cw;                                     // configuration write
logic [15:0] ca, ra;
logic [31:0] cd, rdmux;
logic [3:0]  rwait;
always_ff @(posedge clk) begin
   s_awready <= 1'b0; s_wready <= 1'b0; cw <= 1'b0;
   if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
      s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
      cw <= 1'b1; ca <= s_awaddr; cd <= s_wdata;
   end else if (s_bvalid && s_bready) s_bvalid <= 1'b0;
   s_arready <= 1'b0;
   if (s_arvalid && !s_arready && !s_rvalid && rwait == 0) begin
      s_arready <= 1'b1; ra <= s_araddr; rwait <= 4'd8;     // the read multiplexer is pipelined
   end else if (rwait != 0) begin
      rwait <= rwait - 1'b1;
      if (rwait == 1) begin s_rvalid <= 1'b1; s_rdata <= rdmux; end
   end else if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   if (rst) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; cw <= 1'b0;
      s_arready <= 1'b0; s_rvalid <= 1'b0; rwait <= '0;
   end
end

logic        start, stop;
logic [31:0] g[32];                                  // global configuration words
always_ff @(posedge clk) begin
   start <= 1'b0; stop <= 1'b0;
   if (cw && ca[15:7] == '0) begin
      g[ca[6:2]] <= cd;
      if (ca[6:2] == 5'd2) begin start <= cd[0]; stop <= cd[1]; end
   end
   if (rst) begin start <= 1'b0; stop <= 1'b0; for (int i = 0; i < 32; i++) g[i] <= '0; end
end
wire         fill    = g[4][0];
wire [31:0]  seed_r  = g[5];
wire [31:0]  seed_w  = g[6];
wire [23:0]  ring    = g[7][23:0];
wire [23:0]  prime   = g[8][23:0];
wire [47:0]  dur     = {g[10][15:0], g[9]};          // RUN cycles, 0 = until stopped
wire [4:0]   lshift  = g[12][4:0];
wire [4:0]   gshift  = g[12][12:8];
wire [8:0]   maxtot  = g[13][8:0];
wire [31:0]  wbase   = g[14];
wire [2:0]   wblog   = g[16][2:0];
wire [15:0]  wchunk  = g[16][31:16];
wire [31:0]  wperiod = g[17];
wire [31:0]  wevery  = g[18];
wire [31:0]  fillb   = g[19];
logic [31:0] rmask, wmask;
always_ff @(posedge clk) begin
   rmask <= (32'd1 << g[11][4:0]) - 1'b1;            // region 2^n bytes; n = 0 means the whole 4 GiB
   wmask <= (32'd1 << g[15][4:0]) - 1'b1;
   if (g[11][4:0] == 0) rmask <= '1;
   if (g[15][4:0] == 0) wmask <= '1;
end

// ------------------------------------------------------------------ run control
typedef enum logic [2:0] {IDLE, CLR, PRIME, RUN, DRAIN, DONE} st_t;
st_t         st;
logic [5:0]  tick;
logic        clr, rdgo, meas, all_primed, idle_bus, filled, durhit;
logic [47:0] cyc;
logic [31:0] now, prefill;
always_ff @(posedge clk) begin
   now  <= now + 1'b1;
   clr  <= (st == CLR);
   rdgo <= (st == PRIME || st == RUN) && !fill;
   meas <= (st == RUN);
   durhit <= (dur != 0) && (cyc >= dur - 48'd2);     // two cycles of pipeline: RUN lasts dur cycles
   if (st == RUN) cyc <= cyc + 1'b1;
   if (st == PRIME) prefill <= prefill + 1'b1;
   tick <= tick + 1'b1;
   case (st)
      IDLE, DONE: if (start && calib) begin st <= CLR; tick <= '0; end
      CLR:   begin cyc <= '0; prefill <= '0; if (&tick[4:0]) begin st <= PRIME; tick <= '0; end end
      PRIME: if (stop) begin st <= DRAIN; tick <= '0; end
             else if (tick[5] && (all_primed || fill)) st <= RUN;
             else if (tick[5]) tick <= 6'd32;
      RUN:   if (stop || (fill ? filled : durhit)) begin st <= DRAIN; tick <= '0; end
      DRAIN: if (!idle_bus) tick <= '0; else if (&tick) st <= DONE;
      default: st <= IDLE;
   endcase
   if (rst) begin st <= IDLE; now <= '0; end
end

// ------------------------------------------------------------------ readers: configuration, state
logic [31:0] c_base[NR], c_start[NR], c_cfg[NR];
logic [21:0] c_rate[NR];                             // bytes per cycle, 6.16
always_ff @(posedge clk)
   if (rst) for (int r = 0; r < NR; r++) c_cfg[r] <= '0;
   else if (cw && ca[15:11] == 5'd1 && !ca[5])            // 0x800 + 0x40 r
      for (int r = 0; r < NR; r++) if (ca[10:6] == 5'(r)) case (ca[4:2])
         3'd0: c_base[r]  <= cd;
         3'd1: c_start[r] <= cd;
         3'd2: c_rate[r]  <= cd[21:0];
         3'd3: c_cfg[r]   <= cd;                     // [0] enable, [6:4] log2 beats, [12:8] outstanding, [31:16] bursts per jump
         default: ;
      endcase

logic [31:0]     rnd;                                // xorshift32, one step per cycle
always_ff @(posedge clk) begin
   automatic logic [31:0] x = rnd;
   x = x ^ (x << 13); x = x ^ (x >> 17); x = x ^ (x << 5);
   rnd <= clr ? (g[20] | 32'd1) : x;
end

logic [NR-1:0]   elig, g1, g2, g3, g4, above, primed, arr, lastr, playr, latv;
logic            g1v;
logic [RW-1:0]   g1i;
logic [31:0]     cur[NR];
logic [4:0]      outst[NR];
logic            room;
logic [23:0]     lat5;
logic [31:0]     rr_min[NR], rr_ev[NR], rr_uc[NR], rr_fu[NR], rr_gap[NR], rr_lat[NR];
logic [39:0]     rr_beats[NR];

for (genvar r = 0; r < NR; r++) begin : rd
   wire         en    = c_cfg[r][0];
   wire [2:0]   blog  = c_cfg[r][6:4];
   wire [4:0]   maxo  = c_cfg[r][12:8];
   wire [15:0]  jlen  = c_cfg[r][31:16];
   logic        paced, sok, ook, sat, neg, negq, zero;
   logic [12:0] bb;
   logic [31:0] off, offn, offr;
   logic [15:0] jcnt;
   logic        jump;
   logic signed [39:0] lvl, spc;                     // 24.16 bytes
   logic signed [25:0] dl;
   logic signed [30:0] ds;
   logic signed [23:0] lmin;
   logic [23:0] gc;
   always_ff @(posedge clk) begin
      bb    <= 13'd32 << blog;
      paced <= (c_rate[r] != 0);
      // address: sequential inside the region, a random burst-aligned jump every jlen bursts
      offn  <= off + bb;
      offr  <= rnd & ~(32'(bb) - 1'b1);
      jump  <= (jlen != 0) && (jcnt == jlen - 1'b1);
      cur[r] <= c_base[r] | (off & rmask);
      if (clr) begin off <= c_start[r]; jcnt <= '0; end
      else if (g1[r]) begin off <= jump ? offr : offn; jcnt <= jump ? '0 : jcnt + 1'b1; end
      // outstanding bursts
      outst[r] <= clr ? '0 : outst[r] + 5'(g1[r]) - 5'(lastr[r]);
      ook   <= (outst[r] < maxo);
      // ring: free space (reserved at the grant) and level
      playr[r] <= (st == RUN) && paced && en && !sat;
      ds    <= (g1[r] ? -31'(signed'({1'b0, bb, 16'd0})) : 31'sd0) + (playr[r] ? 31'(signed'({1'b0, c_rate[r]})) : 31'sd0);
      dl    <= ((arr[r] && paced) ? 26'sd2097152 : 26'sd0) - (playr[r] ? 26'(signed'({1'b0, c_rate[r]})) : 26'sd0);
      spc   <= spc + ds;                             // (signed: no unsigned operand in these sums)
      lvl   <= lvl + dl;
      if (clr) begin spc <= {ring, 16'd0}; lvl <= '0; end
      sat   <= (lvl[39:38] == 2'b10);                // 4 MiB behind: stop counting further down
      sok   <= !paced || (!spc[39] && (spc[38:21] >> blog) != 0);
      elig[r] <= en && sok && ook;
      primed[r] <= !clr && !rst && (primed[r] || !en || !paced || (!lvl[39] && lvl[39:16] >= prime));
      // ring results, RUN only
      neg   <= lvl[39] && paced && en;
      negq  <= neg && meas;
      if (clr) begin lmin <= 24'sh7FFFFF; rr_ev[r] <= '0; rr_uc[r] <= '0; rr_fu[r] <= '1; end
      else if (meas) begin
         if (paced && en && signed'(lvl[39:16]) < lmin) lmin <= lvl[39:16];
         if (neg && !negq) begin rr_ev[r] <= rr_ev[r] + 1'b1; if (rr_ev[r] == 0) rr_fu[r] <= cyc[31:0]; end
         if (neg) rr_uc[r] <= rr_uc[r] + 1'b1;
      end
      // longest wait for a beat while bursts are outstanding
      zero  <= (outst[r] == 0);
      gc    <= (clr || arr[r] || zero || !meas) ? '0 : gc + 1'b1;
      if (clr) begin rr_gap[r] <= '0; rr_lat[r] <= '0; rr_beats[r] <= '0; end
      else begin
         if (gc > rr_gap[r][23:0]) rr_gap[r][23:0] <= gc;
         if (latv[r] && lat5 > rr_lat[r][23:0]) rr_lat[r][23:0] <= lat5;
         if (arr[r] && meas) rr_beats[r] <= rr_beats[r] + 1'b1;
      end
   end
   assign rr_min[r] = 32'(lmin);
end
always_ff @(posedge clk) all_primed <= &primed && !clr;

// round-robin grant, one per cycle; a reader sits out four cycles while its state catches up
wire  [NR-1:0] req = elig & ~(g1 | g2 | g3 | g4) & {NR{room}};
logic [NR-1:0] sel;
logic [RW-1:0] seli;
always_comb begin
   automatic logic [NR-1:0] hi = req & above;
   automatic logic [NR-1:0] pick = (hi != 0) ? hi : req;
   sel = pick & (~pick + 1'b1);
   seli = '0;
   for (int r = 0; r < NR; r++) if (sel[r]) seli |= RW'(r);
end
always_ff @(posedge clk) begin
   g1 <= sel; g1v <= |sel; g1i <= seli;
   g2 <= g1; g3 <= g2; g4 <= g3;
   if (|sel) above <= ~(sel | (sel - 1'b1));         // readers after the one granted
   if (clr || rst) begin g1 <= '0; g1v <= 1'b0; g2 <= '0; g3 <= '0; g4 <= '0; above <= '1; end
end

// ------------------------------------------------------------------ address queue, pending bursts
typedef struct packed {logic [RW-1:0] r; logic [31:0] ts; logic [26:0] a; logic [2:0] b;} pend_t;
logic          p2v;
logic [26:0]   p2a;
logic [2:0]    p2b;
logic [RW-1:0] p2r;
pend_t         pmem[512];
pend_t         q2, q3;
logic [8:0]    wp, rp;
logic [9:0]    npend;
(* ram_style = "distributed" *) logic [29:0] amem[16];
logic [3:0]    awp, arp;
logic [4:0]    acnt;
wire           apop = (acnt != 0) && (!m_arvalid || m_arready);
logic [31:0]   arstall;
always_ff @(posedge clk) begin
   p2v <= g1v; p2a <= cur[g1i][31:5]; p2b <= c_cfg[g1i][6:4]; p2r <= g1i;
   if (p2v) begin
      amem[awp] <= {p2a, p2b};
      pmem[wp]  <= '{r: p2r, ts: now, a: p2a, b: p2b};
      awp <= awp + 1'b1; wp <= wp + 1'b1;
   end
   acnt <= acnt + 5'(p2v) - 5'(apop);
   if (apop) begin
      {m_araddr[31:5], m_arlen} <= {amem[arp][29:3], 8'((9'd1 << amem[arp][2:0]) - 1'b1)};
      m_arvalid <= 1'b1; arp <= arp + 1'b1;
   end else if (m_arready) m_arvalid <= 1'b0;
   room <= rdgo && (st == PRIME || st == RUN) && (acnt < 5'd8) && (npend + 10'd6 <= 10'(maxtot) + 10'd5);
   if (clr) arstall <= '0; else if (meas && m_arvalid && !m_arready) arstall <= arstall + 1'b1;
   if (rst) begin p2v <= 1'b0; awp <= '0; arp <= '0; acnt <= '0; wp <= '0; m_arvalid <= 1'b0; room <= 1'b0; end
end
assign m_araddr[4:0] = '0;

// ------------------------------------------------------------------ read data: match, check
logic [255:0] d1, dd[7];                             // dd[k]: stage k + 2
logic         v1, l1, e1, un1;
logic [6:0]   b1, b2, b3;
logic [8:0]   v, l;                                  // valid and last at stages 2..10
logic [31:0]  t2, t3, a4, a5, a6, a7, a8, a9, x5;
logic         pr4, fst4, fst5;
logic [31:0]  lat4;
logic [NR-1:0] r4;
logic [255:0] ex6, df7;
logic [31:0]  or8;                                   // one bit per byte
logic [255:0] df8, df9;
logic [7:0]   ln9;
logic         bad10;
logic [3:0]   n10;
logic [31:0]  e_lanes, e_beats, e_addr, e_xor, e_rresp, e_bresp, e_proto;
logic [47:0]  checked, beats;
always_ff @(posedge clk) begin
   // stage 1: registered inputs, beat number, entry pointer
   v1 <= m_rvalid; d1 <= m_rdata; l1 <= m_rlast; e1 <= m_rvalid && (m_rresp != 2'b00);
   if (v1) b1 <= l1 ? '0 : b1 + 1'b1;
   if (v1 && l1) rp <= rp + 1'b1;
   npend <= npend + 10'(p2v) - 10'(v1 && l1);
   un1 <= v1 && (npend == 0);                        // data nobody asked for
   // stages 2, 3: the burst this beat belongs to (block RAM)
   q2 <= pmem[rp]; q3 <= q2;
   b2 <= b1; b3 <= b2; t2 <= now; t3 <= t2;
   v <= {v[7:0], v1}; l <= {l[7:0], l1};
   dd[0] <= d1;
   for (int i = 1; i < 7; i++) dd[i] <= dd[i-1];
   // stage 4
   a4   <= {q3.a[26:7], q3.a[6:0] | b3, 5'd0};
   lat4 <= t3 - q3.ts;
   fst4 <= v[1] && (b3 == 0);
   pr4  <= v[1] && (l[1] != (8'(b3) == (8'd1 << q3.b) - 8'd1));   // RLAST in the wrong place
   for (int r = 0; r < NR; r++) begin
      r4[r]    <= (q3.r == RW'(r));
      arr[r]   <= v[2] && r4[r];
      lastr[r] <= v[2] && l[2] && r4[r];
      latv[r]  <= fst4 && r4[r] && meas;
   end
   // stages 5..10: pattern, difference, count
   x5  <= pat_mix(a4, seed_r); a5 <= a4;
   ex6 <= pat_lanes(x5);       a6 <= a5;
   df7 <= ex6 ^ dd[4];         a7 <= a6;
   for (int i = 0; i < 32; i++) or8[i] <= |df7[8*i +: 8];
   df8 <= df7; a8 <= a7;
   for (int i = 0; i < 8; i++) ln9[i] <= |or8[4*i +: 4] && v[6];
   df9 <= df8; a9 <= a8;
   bad10 <= |ln9;
   n10 <= 4'($countones(ln9));
   if (bad10) begin e_beats <= e_beats + 1'b1; e_lanes <= e_lanes + n10; end
   if (|ln9 && !bad10 && e_beats == 0) begin
      e_addr <= a9;
      for (int i = 0; i < 8; i++) if (ln9[i]) e_xor <= df9[32*i +: 32];
   end
   if (e1) e_rresp <= e_rresp + 1'b1;
   if (m_bvalid && m_bresp != 2'b00) e_bresp <= e_bresp + 1'b1;
   if (pr4 || un1) e_proto <= e_proto + 1'b1;
   if (v1) checked <= checked + 1'b1;
   if (v1 && meas) beats <= beats + 1'b1;
   if (clr) begin
      e_lanes <= '0; e_beats <= '0; e_addr <= '0; e_xor <= '0; e_rresp <= '0; e_bresp <= '0; e_proto <= '0;
      checked <= '0; beats <= '0;
   end
   if (rst) begin b1 <= '0; rp <= '0; npend <= '0; v1 <= 1'b0; v <= '0; end
end

// ------------------------------------------------------------------ latency and gaps, all readers
logic [31:0] lat_first, lat_max, latl_max, lat_min, lat_cnt, gap, gap_max;
logic [47:0] lat_sum;
logic        fseen, lst4, lst5, m5, gv, hlv, hgv;
logic [31:0] latl5, gapv, hl6, hg2;
logic [5:0]  hli, hgi;
always_ff @(posedge clk) begin
   lst4 <= v[1] && l[1];
   fst5 <= fst4; lst5 <= lst4; m5 <= meas;
   lat5 <= (|lat4[31:24]) ? '1 : lat4[23:0]; latl5 <= lat4;
   if (fst5 && !fseen) begin fseen <= 1'b1; lat_first <= 32'(lat5); end
   if (fst5 && m5) begin
      if (32'(lat5) > lat_max) lat_max <= 32'(lat5);
      if (32'(lat5) < lat_min) lat_min <= 32'(lat5);
      lat_sum <= lat_sum + lat5; lat_cnt <= lat_cnt + 1'b1;
   end
   if (lst5 && m5 && latl5 > latl_max) latl_max <= latl5;
   // gap: cycles without a beat while at least one burst is pending
   gap <= (v1 || npend == 0 || !meas) ? '0 : gap + 1'b1;
   gv  <= v1 && meas && (gap != 0); gapv <= gap;
   if (gap > gap_max) gap_max <= gap;
   // histogram bins, the last one open-ended
   hl6 <= 32'(lat5) >> lshift; hlv <= fst5 && m5;
   hg2 <= gapv >> gshift;      hgv <= gv;
   if (clr) begin
      fseen <= 1'b0; lat_first <= '0; lat_max <= '0; latl_max <= '0; lat_min <= '1; lat_sum <= '0;
      lat_cnt <= '0; gap_max <= '0;
   end
end
logic        hlv2, hgv2;
logic [31:0] hist[128];                              // 0..63 latency, 64..127 gaps
logic [127:0] hinc;
always_ff @(posedge clk) begin
   hlv2 <= hlv; hli <= (|hl6[31:6]) ? '1 : hl6[5:0];
   hgv2 <= hgv; hgi <= (|hg2[31:6]) ? '1 : hg2[5:0];
   for (int i = 0; i < 64; i++) begin
      hinc[i]    <= hlv2 && hli == 6'(i);
      hinc[64+i] <= hgv2 && hgi == 6'(i);
   end
   for (int i = 0; i < 128; i++) if (clr) hist[i] <= '0; else if (hinc[i]) hist[i] <= hist[i] + 1'b1;
end

// ------------------------------------------------------------------ writer
logic [16:0] wpend, wadd;
logic [31:0] pcnt, ecnt, fleft, wbursts, wdrop, wa_off, wd_off, wtot;
logic        ptick, etick, wwant, awhs, bhs;
logic [4:0]  winfl;
logic [2:0]  wst;
logic [12:0] wbb;
logic [47:0] wbeats;
always_ff @(posedge clk) begin
   wbb   <= 13'd32 << wblog;
   // demand: wchunk bursts every wperiod cycles, and one burst per wevery read bursts
   ptick <= 1'b0; etick <= 1'b0;
   if (st == RUN && wperiod != 0) begin
      if (pcnt == wperiod - 1'b1) begin pcnt <= '0; ptick <= 1'b1; end else pcnt <= pcnt + 1'b1;
   end
   if (st == RUN && wevery != 0 && g1v) begin
      if (ecnt == wevery - 1'b1) begin ecnt <= '0; etick <= 1'b1; end else ecnt <= ecnt + 1'b1;
   end
   wadd <= ((ptick && !wpend[16]) ? 17'(wchunk) : 17'd0) + 17'(etick && !wpend[16]);
   if (wpend[16] && (ptick || etick)) wdrop <= wdrop + 1'b1;   // the memory does not take the writes asked for
   wwant <= (st == RUN) && (winfl < 5'd12) && (fill ? (fleft != 0) : (wpend != 0));
   awhs  <= m_awvalid && m_awready;
   bhs   <= m_bvalid;
   wpend <= wpend + wadd;
   case (wst)
      3'd0: if (wwant && st == RUN) begin
         m_awvalid <= 1'b1; m_awaddr <= wbase | (wa_off & wmask); m_awlen <= 8'((9'd1 << wblog) - 1'b1);
         wa_off <= wa_off + wbb; wbursts <= wbursts + 1'b1; fleft <= fleft - 1'b1;
         if (!fill) wpend <= wpend + wadd - 1'b1;
         wst <= 3'd1;
      end
      3'd1: if (m_awready) begin m_awvalid <= 1'b0; wst <= 3'd2; end
      3'd5: wst <= 3'd0;
      default: wst <= wst + 1'b1;                    // demand and in-flight counts catch up
   endcase
   winfl <= winfl + 5'(awhs) - 5'(bhs);
   filled <= (fleft == 0) && (winfl == 0) && (wst == 0) && (st == RUN);
   idle_bus <= (npend == 0) && (winfl == 0) && (wst == 0) && (acnt == 0) && !m_arvalid && !p2v && !g1v;
   if (m_wvalid && m_wready && (meas || fill)) wbeats <= wbeats + 1'b1;
   if (clr) begin
      wpend <= '0; pcnt <= '0; ecnt <= '0; fleft <= fillb; wbursts <= '0; wdrop <= '0; wa_off <= '0; wbeats <= '0;
   end
   if (rst) begin wst <= '0; m_awvalid <= 1'b0; winfl <= '0; end
end
// write data: beats follow the accepted addresses in order, through a small queue
(* ram_style = "distributed" *) logic [256:0] wmem[32];
logic [4:0]   wwp, wrp;
logic [5:0]   wcnt;
logic [5:0]   wcred;                                 // bursts accepted, data not generated
logic [7:0]   wb;
logic         w0v, w0l, w1v, w1l, w2v, w2l;
logic [31:0]  w0a, w1x;
logic [255:0] w2d;
wire          wgen = (wcred != 0) && (wcnt < 6'd24);
wire          wend = (wb == (8'd1 << wblog) - 8'd1);
wire          wpop = (wcnt != 0) && (!m_wvalid || m_wready);
always_ff @(posedge clk) begin
   w0v <= wgen; w0l <= wend; w0a <= wbase | (wd_off & wmask);
   if (wgen) begin wd_off <= wd_off + 32'd32; wb <= wend ? '0 : wb + 1'b1; end
   wcred <= wcred + 6'(awhs) - 6'(wgen && wend);
   w1v <= w0v; w1l <= w0l; w1x <= pat_mix(w0a, seed_w);
   w2v <= w1v; w2l <= w1l; w2d <= pat_lanes(w1x);
   if (w2v) begin wmem[wwp] <= {w2l, w2d}; wwp <= wwp + 1'b1; end
   wcnt <= wcnt + 6'(w2v) - 6'(wpop);
   if (wpop) begin {m_wlast, m_wdata} <= wmem[wrp]; wrp <= wrp + 1'b1; m_wvalid <= 1'b1; end
   else if (m_wready) m_wvalid <= 1'b0;
   if (clr) begin wd_off <= '0; wb <= '0; end
   if (rst) begin
      w0v <= 1'b0; w1v <= 1'b0; w2v <= 1'b0; wcred <= '0; wwp <= '0; wrp <= '0; wcnt <= '0; m_wvalid <= 1'b0; wb <= '0;
   end
end

// ------------------------------------------------------------------ read multiplexer (four stages)
logic [31:0] m_g, m_s, m_r[NR], m_r2, m_h[16], m_h2;
always_ff @(posedge clk) begin
   case (ra[6:2])
      5'd0: m_g <= ID;
      5'd1: m_g <= VERSION;
      5'd3: m_g <= {15'd0, calib, 5'd0, st, 5'd0, (st == PRIME || st == RUN || st == DRAIN || st == CLR), all_primed, st == DONE};
      default: m_g <= g[ra[6:2]];
   endcase
   case (ra[6:2])                                    // 0x080 + 4 k
      5'd0:  m_s <= cyc[31:0];      5'd1:  m_s <= 32'(cyc[47:32]);
      5'd2:  m_s <= beats[31:0];    5'd3:  m_s <= 32'(beats[47:32]);
      5'd4:  m_s <= wbeats[31:0];   5'd5:  m_s <= 32'(wbeats[47:32]);
      5'd6:  m_s <= checked[31:0];  5'd7:  m_s <= 32'(checked[47:32]);
      5'd8:  m_s <= lat_first;      5'd9:  m_s <= lat_min;
      5'd10: m_s <= lat_max;        5'd11: m_s <= latl_max;
      5'd12: m_s <= lat_sum[31:0];  5'd13: m_s <= 32'(lat_sum[47:32]);
      5'd14: m_s <= lat_cnt;        5'd15: m_s <= gap_max;
      5'd16: m_s <= e_beats;        5'd17: m_s <= e_lanes;
      5'd18: m_s <= e_addr;         5'd19: m_s <= e_xor;
      5'd20: m_s <= e_rresp;        5'd21: m_s <= e_bresp;
      5'd22: m_s <= e_proto;        5'd23: m_s <= prefill;
      5'd24: m_s <= 32'(primed);    5'd25: m_s <= {11'd0, winfl, 6'd0, npend};
      5'd26: m_s <= wbursts;        5'd27: m_s <= wdrop;
      5'd28: m_s <= arstall;        5'd29: m_s <= now;
      default: m_s <= '0;
   endcase
   for (int r = 0; r < NR; r++) case (ra[5:2])
      4'd0: m_r[r] <= c_base[r];    4'd1: m_r[r] <= c_start[r];
      4'd2: m_r[r] <= 32'(c_rate[r]); 4'd3: m_r[r] <= c_cfg[r];
      4'd8: m_r[r] <= rr_min[r];    4'd9: m_r[r] <= rr_ev[r];
      4'd10: m_r[r] <= rr_uc[r];    4'd11: m_r[r] <= rr_fu[r];
      4'd12: m_r[r] <= rr_gap[r];   4'd13: m_r[r] <= rr_lat[r];
      4'd14: m_r[r] <= rr_beats[r][31:0]; 4'd15: m_r[r] <= 32'(rr_beats[r][39:32]);
      default: m_r[r] <= '0;
   endcase
   m_r2 <= (ra[10:6] < 5'(NR)) ? m_r[ra[10:6]] : '0;
   for (int i = 0; i < 16; i++) m_h[i] <= hist[8*i + ra[4:2]];
   m_h2 <= m_h[ra[8:5]];
   if (ra[15:12] == 4'd1) rdmux <= m_h2;
   else if (ra[11])       rdmux <= m_r2;
   else if (ra[7])        rdmux <= m_s;
   else                   rdmux <= m_g;
end
endmodule
