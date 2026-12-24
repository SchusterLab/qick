// Bench of ddrb_gen against a memory model with random service gaps, refresh and injected faults.
// Prints "ok"/"BAD" per check and "RESULT ok" when every check passed. Every counter has a case that
// must move it, and an independent scoreboard (this file) for its value.
`timescale 1ns/1ps
module tb_ddrb;
localparam int NR = 17;
logic clk = 0, rstn = 0, calib = 0;
always #1.5 clk = ~clk;

logic [15:0] awa = 0, ara = 0; logic awv = 0, wv = 0, arv = 0; logic [31:0] wd = 0, rdt;
wire awr, wr, bv, arr, rv;
wire [31:0] m_awaddr, m_araddr; wire [7:0] m_awlen, m_arlen; wire m_awvalid, m_arvalid, m_wvalid, m_wlast;
wire [255:0] m_wdata; logic m_awready = 0, m_wready = 0, m_arready = 0;
logic m_bvalid = 0, m_rvalid = 0, m_rlast = 0; logic [1:0] m_bresp = 0, m_rresp = 0; logic [255:0] m_rdata = 0;
wire m_bready, m_rready;
ddrb_gen #(.NR(NR)) dut (.clk, .rstn, .calib, .s_awaddr(awa), .s_awvalid(awv), .s_awready(awr), .s_wdata(wd), .s_wvalid(wv),
   .s_wready(wr), .s_bresp(), .s_bvalid(bv), .s_bready(1'b1), .s_araddr(ara), .s_arvalid(arv), .s_arready(arr),
   .s_rdata(rdt), .s_rresp(), .s_rvalid(rv), .s_rready(1'b1), .*);

// ------------------------------------------------------------------ memory model
typedef struct {logic [31:0] a; int len; longint t;} req_t;
req_t rq[$], wq[$];
logic [255:0] mem[logic [26:0]];
int  LAT = 60, ROW = 4, ROWJ = 8, TREFI = 2600, TRFC = 117;      // cycles
int  hog_at = -1, hog_len = 0;                                    // one long stall, cycle number in the run
int  f_flip = -1, f_rresp = -1, f_bresp = -1, f_last = -1, f_extra = -1, f_lose = -1, f_alias = -1;   // beat / burst number
longint t = 0; int nb = 0, nw = 0, nrb = 0, naw = 0, runs = 0;
longint busy_until = 0, next_ref = 1000;
int  wbeat = 0, rbeat = 0, bq = 0;
int  s_bad = 0;
// scoreboard of the current run
int  sb_beats, sb_runbeats, sb_gapmax, sb_gap, sb_latmax, sb_latmin, sb_latcnt, sb_first, sb_wbeats, sb_lastmax;
longint sb_latsum;
longint art[$]; int rmon[$]; int rbeat_mon = 0;
real lvl[NR], lmin[NR], rate[NR]; bit pac[NR];
int  regl2 = 20; int sbu[NR], sbe[NR]; bit isneg[NR]; int rmaxgap[NR], rgap[NR], rout[NR];
wire run = (dut.st == dut.RUN);

always @(posedge clk) begin
   automatic int r; automatic bit stall;
   t <= t + 1;
   // requests
   m_arready <= ($urandom_range(0, 7) != 0) && rq.size() < 20;
   if (m_arvalid && m_arready) begin rq.push_back('{m_araddr, int'(m_arlen) + 1, t}); rout[m_araddr >> regl2] = rout[m_araddr >> regl2] + 1; end
   m_awready <= ($urandom_range(0, 3) != 0) && wq.size() < 4;
   if (m_awvalid && m_awready) wq.push_back('{m_awaddr, int'(m_awlen) + 1, t});
   if (m_arvalid && m_arready && ((m_araddr & 32'hFFF) + 32 * (m_arlen + 1)) > 4096) begin $display("BAD 4 KB crossing"); s_bad++; end
   if (t >= next_ref) begin if (busy_until < t + TRFC) busy_until = t + TRFC; next_ref = next_ref + TREFI; end
   if (run && hog_at >= 0 && dut.cyc == hog_at) busy_until = t + hog_len;
   stall = (t < busy_until);
   // read data
   m_rvalid <= 0; m_rlast <= 0; m_rresp <= 0;
   if (!stall && rq.size() > 0 && t >= rq[0].t + LAT) begin
      automatic logic [31:0] a = rq[0].a + 32 * rbeat;
      if (f_alias >= 0 && nb == f_alias) a = a ^ 32'h400;
      m_rvalid <= 1; m_rdata <= mem.exists(a[31:5]) ? mem[a[31:5]] : 256'hDEAD;
      if (nb == f_flip) m_rdata[77] <= ~mem[a[31:5]][77];
      if (nb == f_rresp) m_rresp <= 2;
      m_rlast <= (rbeat == rq[0].len - 1) ^ (nb == f_last);
      nb++; rbeat++;
      if (rbeat == rq[0].len) begin void'(rq.pop_front()); rbeat = 0; busy_until = t + ROW + $urandom_range(0, ROWJ); end
   end else if (f_extra == 1 && rq.size() == 0 && run) begin m_rvalid <= 1; m_rlast <= 1; m_rdata <= 0; f_extra = 0; end
   // write data (does not take read bandwidth here except through its own gap)
   m_wready <= ($urandom_range(0, 3) != 0) && !stall;
   if (m_wvalid && m_wready) begin
      if (wq.size() == 0) begin $display("BAD write data without an address"); s_bad++; end
      else begin
         if (naw != f_lose) mem[27'((wq[0].a >> 5) + wbeat)] = m_wdata;
         if (m_wlast != (wbeat == wq[0].len - 1)) begin $display("BAD WLAST"); s_bad++; end
         wbeat++;
         if (wbeat == wq[0].len) begin void'(wq.pop_front()); wbeat = 0; bq++; naw++; end
      end
      if (run) sb_wbeats++;
   end
   m_bvalid <= 0; m_bresp <= 0;
   if (bq > 0 && $urandom_range(0, 3) == 0) begin m_bvalid <= 1; bq--; if (nw == f_bresp) m_bresp <= 2; nw++; end

   // scoreboard: what the generator must have seen, from the bus alone
   if (dut.p2v) art.push_back(t);               // the generator times a burst from its entry in the address queue
   if (run) for (int k = 0; k < NR; k++) if (pac[k]) lvl[k] = lvl[k] - rate[k];
   if (m_rvalid) begin
      sb_beats++;
      if (run) sb_runbeats++;
      if (rbeat_mon == 0 && art.size() > 0) begin
         automatic int la = int'(t - art[0]);
         sb_first = (sb_latcnt == 0 && sb_first == 0) ? la : sb_first;
         if (run) begin sb_latcnt++; sb_latsum += la; if (la > sb_latmax) sb_latmax = la; if (la < sb_latmin) sb_latmin = la; end
      end
      r = rmon.size() > 0 ? rmon[0] : 0;
      lvl[r] = lvl[r] + 32.0;
      if (run) rgap[r] = 0;
      rbeat_mon++;
      if (m_rlast) begin
         if (run && art.size() > 0 && int'(t - art[0]) > sb_lastmax) sb_lastmax = int'(t - art[0]);
         rbeat_mon = 0; if (art.size() > 0) void'(art.pop_front()); if (rmon.size() > 0) void'(rmon.pop_front()); rout[r]--;
      end
   end
   if (m_arvalid && m_arready) rmon.push_back(m_araddr >> regl2);
   if (run) begin
      if (m_rvalid || art.size() == 0) sb_gap = 0; else sb_gap++;
      if (sb_gap > sb_gapmax) sb_gapmax = sb_gap;
      for (int k = 0; k < NR; k++) begin
         if (pac[k] && lvl[k] < lmin[k]) lmin[k] = lvl[k];
         if (pac[k] && lvl[k] < 0) begin sbu[k]++; if (!isneg[k]) sbe[k]++; end
         isneg[k] = lvl[k] < 0;
         if (rout[k] > 0) rgap[k]++; else rgap[k] = 0;
         if (rgap[k] > rmaxgap[k]) rmaxgap[k] = rgap[k];
      end
   end
end

// ------------------------------------------------------------------ access
task w(input int a, input logic [31:0] d);
   @(posedge clk) begin awa <= 16'(a); wd <= d; awv <= 1; wv <= 1; end
   do @(posedge clk); while (!awr);
   awv <= 0; wv <= 0;
   repeat (3) @(posedge clk);
endtask
task r32(input int a, output logic [31:0] d);
   @(posedge clk) begin ara <= 16'(a); arv <= 1; end
   do @(posedge clk); while (!arr);
   arv <= 0;
   while (!rv) @(posedge clk);
   d = rdt; @(posedge clk);
endtask
task chk(input string what, input bit ok, input longint got = 0, input longint want = 0);
   if (ok) $display("ok   %-58s %0d (%0d)", what, got, want);
   else begin $display("BAD  %-58s %0d (%0d)", what, got, want); s_bad++; end
endtask
function bit near(longint a, longint b, longint tol); return (a - b <= tol) && (b - a <= tol); endfunction
task rd(input int k, output longint v); logic [31:0] x; r32(16'h80 + 4 * k, x); v = longint'(x); endtask
task rr(input int r, input int k, output longint v); logic [31:0] x; r32(16'h800 + 64 * r + 4 * k, x); v = longint'(x); endtask

task go(input int maxus = 2000, input bit wait_done = 1);
   logic [31:0] s; int n;
   n = 0;
   sb_beats = 0; sb_runbeats = 0; sb_gapmax = 0; sb_gap = 0; sb_latmax = 0; sb_latmin = 1 << 30; sb_latcnt = 0; sb_first = 0;
   sb_latsum = 0; sb_wbeats = 0; sb_lastmax = 0; nb = 0; nw = 0; naw = 0;
   for (int k = 0; k < NR; k++) begin lvl[k] = 0; lmin[k] = 1e9; sbu[k] = 0; sbe[k] = 0; isneg[k] = 0; rmaxgap[k] = 0; rgap[k] = 0; end
   w(16'h08, 1);
   if (wait_done) begin
      do begin repeat (50) @(posedge clk); r32(16'h0C, s); n++; end while (!s[0] && n < maxus * 5);
      if (!s[0]) begin $display("BAD  run did not finish"); s_bad++; end
   end
endtask
task faults_off; f_flip = -1; f_rresp = -1; f_bresp = -1; f_last = -1; f_extra = -1; f_lose = -1; f_alias = -1; hog_at = -1; endtask
task writer(input logic [31:0] base, input int l2, input int blog, input int chunk, input int period, input int every);
   w(16'h38, base); w(16'h3C, l2); w(16'h40, (chunk << 16) | blog); w(16'h44, period); w(16'h48, every);
endtask
task reader(input int r, input bit en, input real bpc, input int blog, input int outs, input int jump, input int start);
   rate[r] = $rtoi(bpc * 65536.0) / 65536.0; pac[r] = en && (bpc > 0);
   w(16'h800 + 64 * r, r << regl2); w(16'h804 + 64 * r, start); w(16'h808 + 64 * r, $rtoi(bpc * 65536.0));
   w(16'h80C + 64 * r, (jump << 16) | (outs << 8) | (blog << 4) | 32'(en));
endtask
task fillrange(input logic [31:0] base, input int l2, input int bursts, input logic [31:0] seed);
   w(16'h18, seed); w(16'h10, 1); writer(base, l2, 5, 0, 0, 0); w(16'h4C, bursts);
   go(); w(16'h10, 0); w(16'h4C, 0);
endtask
task clean(input string tag);
   longint a, b, c, d, e;
   rd(16, a); rd(17, b); rd(20, c); rd(21, d); rd(22, e);
   chk({tag, ": no data, response or protocol error"}, a == 0 && b == 0 && c == 0 && d == 0 && e == 0, a + b + c + d + e, 0);
   rd(6, a); chk({tag, ": beats checked = beats delivered"}, a == sb_beats && a > 0, a, sb_beats);
   rd(2, a); chk({tag, ": beats in the run"}, near(a, sb_runbeats, 6), a, sb_runbeats);
endtask
task timing(input string tag);                       // counters against the scoreboard
   longint a, b, h, n; logic [31:0] x; int q;
   rd(10, a); chk({tag, ": maximum latency"}, near(a, sb_latmax, 14), a, sb_latmax);
   rd(9, a);  chk({tag, ": minimum latency"}, near(a, sb_latmin, 14), a, sb_latmin);
   rd(11, a); chk({tag, ": maximum latency, last beat"}, near(a, sb_lastmax, 14), a, sb_lastmax);
   rd(14, n); chk({tag, ": bursts timed"}, near(n, sb_latcnt, 3), n, sb_latcnt);
   rd(15, a); chk({tag, ": longest gap"}, near(a, sb_gapmax, 6), a, sb_gapmax);
   h = 0; for (int i = 0; i < 64; i++) begin r32(16'h1000 + 4 * i, x); h += x; end
   chk({tag, ": latency histogram holds every burst"}, h == n, h, n);
   h = 0; for (int i = 0; i < 64; i++) begin r32(16'h1100 + 4 * i, x); h += x; end
   chk({tag, ": gap histogram is not empty"}, h > 0, h, 1);
endtask
task rings(input string tag, input int n);
   longint a, g; int bad = 0; longint worst = 1 << 30;
   for (int r = 0; r < n; r++) begin
      rr(r, 8, a); a = longint'(int'(a)); if (a < worst) worst = a;
      if (!near(a, $rtoi(lmin[r]), 32 + $rtoi(10 * rate[r]) + 1)) begin bad++; $display("     reader %0d minimum level %0d, scoreboard %0d", r, a, $rtoi(lmin[r])); end
      rr(r, 12, g); if (!near(g, rmaxgap[r], 12)) begin bad++; $display("     reader %0d gap %0d, scoreboard %0d", r, g, rmaxgap[r]); end
   end
   chk({tag, ": minimum level and longest wait of every reader"}, bad == 0, worst, 0);
endtask

initial begin
   longint a, b, c, d; logic [31:0] x; int n;
   repeat (20) @(posedge clk); rstn = 1; repeat (20) @(posedge clk);
   r32(0, x); chk("ID", x == 32'h44445242, x, 32'h44445242);
   r32(4, x); chk("VERSION", x == {8'd1, 8'd17, 8'd64, 8'd32}, x, 0);
   w(16'h08, 1); repeat (100) @(posedge clk); r32(16'h0C, x); chk("no start before calibration", x[10:8] == 0 && !x[2] && !x[0] && !x[16], x, 0);
   calib = 1; repeat (5) @(posedge clk);
   w(16'h2C, regl2); w(16'h34, 300); w(16'h30, (2 << 8) | 4);
   // 1. fill 17 regions with seed A (128 KB of each 1 MB region is enough for the runs below)
   for (int r = 0; r < NR; r++) fillrange(r << regl2, 17, 128, 32'hA5A5_0001);
   rd(26, a); chk("fill: bursts", a == 128, a, 128); rd(4, a); chk("fill: beats", a == 128 * 32, a, 4096);
   chk("fill: memory holds every beat", mem.num() == NR * 4096, mem.num(), NR * 4096);
   w(16'h14, 32'hA5A5_0001); w(16'h2C, 17);         // read inside the 128 KB that were written

   // 2. one reader, one burst outstanding: unloaded latency
   for (int r = 0; r < NR; r++) reader(r, 0, 0, 5, 1, 0, 0);
   reader(0, 1, 0, 5, 1, 0, 0); w(16'h24, 20000); go(); clean("single"); timing("single");
   rd(8, a); chk("single: first latency", near(a, sb_first, 14), a, sb_first);
   rd(0, a); chk("single: run length", near(a, 20000, 1), a, 20000);

   // 3. all readers as fast as they go, mixed bursts, random jumps
   for (int r = 0; r < NR; r++) reader(r, 1, 0, r % 8, 4, r % 5, 4096 * r); go(); clean("max"); timing("max");
   a = 0; n = 0; for (int r = 0; r < NR; r++) begin rr(r, 14, b); a += b; if (b == 0) n++; end
   rd(2, c); chk("max: reader beats add up", near(a, c, 8), a, c); chk("max: every reader served", n == 0, n, 0);

   // 4. paced: 16 channels and the conductor, 16 KB rings, with occasional writes in chunks
   w(16'h1C, 16384); w(16'h20, 14336);
   for (int r = 0; r < 16; r++) reader(r, 1, 0.8, 5, 4, (r % 2) ? 3 : 0, 1024 * r);
   reader(16, 1, 0.1, 1, 1, 1, 0); w(16'h24, 60000);
   writer(32'h0180_0000, 17, 5, 4, 5000, 0); w(16'h18, 32'h0BAD_F00D);
   go(); clean("paced"); timing("paced"); rings("paced", 17);
   n = 0; for (int r = 0; r < 17; r++) begin rr(r, 9, a); n += a; end chk("paced: no underrun", n == 0, n, 0);
   rd(26, a); chk("paced: write bursts", a == 48 || a == 44, a, 48); rd(4, b); chk("paced: write beats", near(b, sb_wbeats, 4), b, sb_wbeats);
   rd(27, b); chk("paced: no write dropped", b == 0, b, 0);
   a = 0; for (int r = 0; r < 16; r++) begin rr(r, 14, b); if (!near(b * 32, 48000, 2500)) a++; end
   chk("paced: every channel gets its rate", a == 0, a, 0);
   // the written data, read back with the writer's seed
   for (int r = 0; r < NR; r++) reader(r, 0, 0, 5, 1, 0, 0);
   w(16'h800, 32'h0180_0000); w(16'h80C, (5 << 4) | (2 << 8) | 1); w(16'h14, 32'h0BAD_F00D); w(16'h2C, 15); w(16'h44, 0); w(16'h24, 5000);
   go(); clean("read back the writes");
   w(16'h14, 32'hA5A5_0001); go(); rd(16, a); rd(6, b); chk("wrong seed: every beat is an error", a == b && a > 0, a, b);
   w(16'h2C, 17);

   // 5. writes as a fraction of the reads
   for (int r = 0; r < 4; r++) reader(r, 1, 0, 5, 4, 0, 0);
   writer(32'h0180_0000, 17, 5, 0, 0, 10); w(16'h24, 30000); go(); clean("fraction");
   rd(26, a); rd(2, b); chk("fraction: one write per ten reads", near(a * 320, b, 1400), a * 320, b);
   writer(32'h0180_0000, 17, 7, 60000, 40, 0); go(); rd(27, a); chk("writes beyond the memory are counted as dropped", a > 0, a, 1);
   writer(0, 17, 5, 0, 0, 0);

   // 6. one injected stall: latency, gap, level
   for (int r = 0; r < 16; r++) reader(r, 1, 0.8, 5, 4, 0, 1024 * r);
   w(16'h24, 60000); hog_at = 30000; hog_len = 9000; go(); faults_off; clean("stall 9000"); timing("stall 9000"); rings("stall 9000", 16);
   rd(15, a); chk("stall 9000: gap", near(a, 9000, 150), a, 9000);
   r32(16'h1000 + 4 * 63, x); chk("stall 9000: last latency bin", x > 0, x, 1); r32(16'h1100 + 4 * 63, x); chk("stall 9000: last gap bin", x == 1, x, 1);
   rr(3, 9, a); chk("stall 9000: ring of 16 KB covers it", a == 0, a, 0);
   w(16'h1C, 4096); w(16'h20, 3072); hog_at = 30000; go(); faults_off; clean("small ring"); rings("small ring", 16);
   n = 0; for (int r = 0; r < 16; r++) begin rr(r, 9, a); rr(r, 10, b); if (a < 1 || !near(a, sbe[r], 2) || !near(b, sbu[r], 12 * sbe[r])) begin n++; $display("     reader %0d underruns %0d of %0d cycles, scoreboard %0d of %0d", r, a, b, sbe[r], sbu[r]); end end
   chk("small ring: underruns and underrun cycles of every reader", n == 0, n, 0);
   rr(3, 11, a); chk("small ring: first underrun time", a > 32500 && a < 39500, a, 35000);
   rr(3, 10, a); chk("small ring: underrun cycles", a > 3000 && near(a, sbu[3], 12 * sbe[3]), a, sbu[3]);

   // 7. too fast for the memory
   w(16'h1C, 16384); w(16'h20, 14336); for (int r = 0; r < 16; r++) reader(r, 1, 2.2, 5, 4, 0, 1024 * r);
   go(); clean("overload"); n = 0; for (int r = 0; r < 16; r++) begin rr(r, 9, a); if (a == 0) n++; end
   chk("overload: every reader underruns", n == 0, n, 0);

   // 8. injected faults, one counter each
   for (int r = 0; r < NR; r++) reader(r, r < 4, 0, 5, 4, 0, 0); w(16'h24, 10000);
   f_flip = 1000; go(); faults_off; rd(16, a); rd(17, b); chk("flipped bit: one beat, one lane", a == 1 && b == 1, a, b);
   rd(19, a); chk("flipped bit: which bit", a == 32'h2000, a, 32'h2000);
   rd(18, a); chk("flipped bit: an address of the region", a[31:20] < 4 && a[4:0] == 0, a, 0);
   f_alias = 1000; go(); faults_off; rd(16, a); chk("wrong address: one beat", a == 1, a, 1);
   f_rresp = 50; go(); faults_off; rd(20, a); chk("read error response", a == 1, a, 1);
   writer(32'h0180_0000, 17, 5, 1, 500, 0); w(16'h18, 32'h77); f_bresp = 3; go(); faults_off; rd(21, a); chk("write error response", a == 1, a, 1);
   // a lost write shows on read back
   w(16'h18, 32'h78); f_lose = 5; go(); faults_off; rd(26, b); writer(0, 17, 5, 0, 0, 0);
   for (int r = 0; r < 4; r++) reader(r, 0, 0, 5, 1, 0, 0);
   w(16'h800, 32'h0180_0000); w(16'h80C, (5 << 4) | (1 << 8) | 1); w(16'h14, 32'h78); w(16'h2C, 14); go();
   rd(16, a); chk("lost write burst: errors on read back", a > 0 && a % 32 == 0, a, 32);
   w(16'h2C, 17); w(16'h14, 32'hA5A5_0001); reader(0, 1, 0, 5, 1, 0, 0);
   // stop command, endless run
   w(16'h24, 0); go(.wait_done(0)); repeat (5000) @(posedge clk); r32(16'h0C, x); chk("endless run is running", x[2] && !x[0], x, 0);
   w(16'h08, 2); repeat (800) @(posedge clk); r32(16'h0C, x); chk("stop command ends it", x[0], x, 1);
   w(16'h24, 5000);
   f_extra = 1; go(.wait_done(0)); repeat (6000) @(posedge clk); f_extra = -1; rd(22, a); chk("unrequested beat: protocol error", a >= 1, a, 1);
   // either protocol fault derails the matching of beats to bursts until a reset
   rstn = 0; repeat (20) @(posedge clk); rstn = 1; repeat (20) @(posedge clk);
   w(16'h2C, 17); w(16'h34, 300); w(16'h14, 32'hA5A5_0001); reader(0, 1, 0, 5, 1, 0, 0);
   w(16'h24, 5000); go(); clean("after a reset");
   // RLAST in the wrong place: last, it derails the matching until the image is reset
   w(16'h24, 5000); f_last = 40; go(.wait_done(0)); repeat (6000) @(posedge clk); rd(22, a); chk("misplaced RLAST: protocol error", a >= 1, a, 1);
   $display("RESULT %s (%0d bad)", s_bad == 0 ? "ok" : "FAILED", s_bad);
   $finish;
end
endmodule
