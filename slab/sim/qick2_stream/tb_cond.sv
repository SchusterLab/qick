// q2_stream with the conductor's port (COND = 1): the conductor and the PS write table entries at the same
// time, tones and the conductor open streams straight after a write, and the conductor reads its words.
// Checks: every open finds the entry last written; every word is the memory's; the table at the end; an access
// always ends. Driven by cond_bench.py (smem.hex: 32-byte words of random data; mclk from stream_mem.sv).
`timescale 1ps/1ps
module tb_cond;
localparam int NT = 2;
logic aclk = 0, gclk = 0, rclk = 0;
always #5000 aclk = ~aclk;
initial forever begin #930 gclk = 1;  rclk = ~rclk;  #930 gclk = 0; end
int CG = 0;                                        // 1: the conductor on G
wire cclk;  assign cclk = CG ? gclk : rclk;
logic aresetn = 0;
logic [15:0] awa = 0, ara = 0;  logic [31:0] wd = 0;  wire [31:0] rdat;  logic av = 0, arv = 0;  wire awr, bv, arr, rv;
logic [NT-1:0] so_v = 0;  logic [NT*4-1:0] so_i = 0;  wire [NT-1:0] rdy;
logic crst = 1, creq = 0, cwe = 0;  logic [2:0] ca;  logic [31:0] cw;  wire crv;  wire [31:0] crd;
wire mclk, mrn, mcal, mav, mar, mrl, mrv;  wire [31:0] maa;  wire [255:0] mrd;  wire [1:0] mrr;
stream_mem sm (.araddr(maa), .arvalid(mav), .arready(mar), .rdata(mrd), .rresp(mrr), .rlast(mrl), .rvalid(mrv), .mclk(mclk), .mresetn(mrn), .calib(mcal));
q2_stream #(.NT(NT), .COND(1)) dut (.aclk(aclk), .aresetn(aresetn), .s_awaddr(awa), .s_awvalid(av), .s_awready(awr), .s_wdata(wd), .s_wstrb(4'hF),
   .s_wvalid(av), .s_wready(), .s_bresp(), .s_bvalid(bv), .s_bready(1'b1), .s_araddr(ara), .s_arvalid(arv), .s_arready(arr), .s_rdata(rdat), .s_rresp(),
   .s_rvalid(rv), .s_rready(1'b1), .gclk(gclk), .st_rst('0), .so_valid(so_v), .so_idx(so_i), .sh_we(), .sh_dat(), .sh_room('1), .sr_we(), .sr_dat(),
   .sr_room('1), .st_rdy(rdy), .st_ferr(), .st_lvl(), .cclk(cclk), .cs_rst(crst), .cs_req(creq), .cs_we(cwe), .cs_addr(ca), .cs_wdata(cw), .cs_rv(crv), .cs_rdata(crd),
   .mclk(mclk), .mresetn(mrn), .mcalib(mcal), .m_araddr(maa), .m_arvalid(mav), .m_arready(mar), .m_rdata(mrd), .m_rresp(mrr), .m_rlast(mrl), .m_rvalid(mrv));

logic [50:0] want [48];  logic known [48];
logic [21:0] b_w;  logic [28:0] l_w;
int bad = 0, nopen = 0, nword = 0, nset = 0, nps = 0, nboth = 0;
task fail(input string s);  bad++;  if (bad < 6) $display("BAD %s at %0t", s, $time);  endtask
// every open of the reader: the entry it took
always @(posedge mclk) if (dut.rd.st == 3) begin
   automatic int e = {dut.rd.ch, dut.c_oidx[4*dut.rd.ch +: 4]};
   nopen++;
   if (!known[e] || dut.rd.tq !== want[e]) fail($sformatf("open of entry %0d: %h, not %h", e, dut.rd.tq, want[e]));
end
always @(posedge mclk) if (dut.mt_s[1] != dut.mt_q && dut.nt_s[1] != dut.nt_q) nboth++;

// an answer only to an access
bit out = 0;
always @(posedge cclk) begin
   if (crv && !out) fail("an answer to nothing");
   if (creq) out = 1;  if (crv || crst) out = 0;
end
task automatic cacc(input logic w, input int a, input logic [31:0] d, output logic [31:0] q);
   int n = 0;
   @(posedge cclk);  creq <= #50 1;  cwe <= #50 w;  ca <= #50 3'(a);  cw <= #50 d;
   @(posedge cclk);  creq <= #50 0;
   forever begin @(posedge cclk);  if (crv) break;  if (++n > 3000) begin fail($sformatf("access %0d has no end", a));  break; end end
   q = crd;
   if (w && a == 2 && d[11:4] <= NT && dut.rd.tab[d[5:0]] !== {l_w, b_w}) fail($sformatf("entry %0d not in the table at the answer", d[5:0]));
   if (w && a == 0) b_w = d[21:0];
   if (w && a == 1) l_w = d[28:0];
   @(posedge cclk);
endtask
task automatic aw(input int a, input logic [31:0] d);
   @(posedge aclk);  awa <= #50 16'(a);  wd <= #50 d;  av <= #50 1;
   do @(posedge aclk); while (!awr);
   av <= #50 0;  @(posedge aclk);
endtask
task automatic ar(input int a, output logic [31:0] q);
   @(posedge aclk);  ara <= #50 16'(a);  arv <= #50 1;
   do @(posedge aclk); while (!arr);
   arv <= #50 0;  while (!rv) @(posedge aclk);  q = rdat;  @(posedge aclk);
endtask
function automatic logic [63:0] mw(input int base, input int k);
   return sm.mem[base*32 + k/4][64*(k%4) +: 64];
endfunction

bit stop = 0;
initial begin : ps
   logic [31:0] q;  int e, b, l;
   wait (!crst);
   while (!stop) begin
      e = $urandom_range(1)*16 + 8 + $urandom_range(7);  b = $urandom_range(400);  l = $urandom_range(9000);
      known[e] = 0;
      aw('h10, b);  aw('h14, l);  aw('h18, (e/16) << 4 | e%16);
      do ar('h08, q); while (q[1]);
      want[e] = {29'(l), 22'(b)};  known[e] = 1;  nps++;
      if (dut.rd.tab[e] !== want[e]) fail($sformatf("PS entry %0d not in the table when BUSY ends", e));
      repeat ($urandom_range(4)) @(posedge aclk);
   end
   stop = 0;
end
initial begin : main
   logic [31:0] q, h;  int c, i, b, l, n;  int unsigned seed;
   void'($value$plusargs("CG=%d", CG));
   if ($value$plusargs("SEED=%d", seed)) process::self().srandom(seed);
   for (int k = 0; k < 48; k++) known[k] = 0;
   repeat (5) @(posedge aclk);  aresetn = 1;
   #4000000;
   @(posedge cclk) crst <= #50 0;
   cacc(0, 6, 0, q);
   if (q !== 32'h40000000) fail($sformatf("STAT %h before the first open", q));
   for (int t = 0; t < 700; t++) begin
      c = $urandom_range(2);  i = $urandom_range(c == 2 ? 15 : 7);  b = $urandom_range(400);  l = 1 + $urandom_range($urandom_range(3) == 0 ? 6000 : 40);
      if (c == 2) begin
         cacc(1, 0, b, q);  cacc(1, 1, l, q);  cacc(1, 2, 2 << 4 | i, q);  want[32 + i] = {29'(l), 22'(b)};  known[32 + i] = 1;  nset++;
         if ($urandom_range(3) != 0) begin
            cacc(1, 3, i, q);
            if ($urandom_range(3) == 0) repeat (700) @(posedge cclk);
            n = $urandom_range(2) == 0 ? l : $urandom_range(l > 300 ? 300 : l);
            for (int k = 0; k < n; k++) begin
               cacc(0, 4, 0, q);  cacc(0, 5, 0, h);  nword++;
               if ({h, q} !== mw(b, k)) fail($sformatf("word %0d of %0d at %0d KB: %h, not %h", k, l, b, {h, q}, mw(b, k)));
               if ($urandom_range(20) == 0) repeat ($urandom_range(60)) @(posedge cclk);
            end
            if (n == l) begin repeat (12) @(posedge cclk);  cacc(0, 6, 0, q);  if (q[31] || q[12:0] != 0) fail($sformatf("STAT %h after the last word", q)); end
         end
      end else begin
         cacc(1, 0, b, q);  cacc(1, 1, l, q);  cacc(1, 2, c << 4 | i, q);  want[16*c + i] = {29'(l), 22'(b)};  known[16*c + i] = 1;  nset++;
         if ($urandom_range(1)) begin
            @(posedge gclk);  so_v[c] <= #50 1;  so_i[4*c +: 4] <= #50 4'(i);  @(posedge gclk);  so_v[c] <= #50 0;
            repeat (60) @(posedge gclk);               // the entry must stay while it is being opened
         end
      end
      if (t % 50 == 7) cacc(1, 2, (NT + 1 + $urandom_range(6)) << 4 | 1, q);      // no such client: no effect, but an answer
      if (t % 50 == 9) begin repeat (20) @(posedge gclk);  cacc(0, 7, 0, q);  if (q !== 32'(rdy)) fail($sformatf("READY %h, not %b", q, rdy)); end
      if (t % 50 == 13) begin                          // the program is stopped in an access
         automatic int w = $urandom_range(1);
         known[32] = 0;
         cacc(1, 0, b, q);  cacc(1, 1, 0, q);  cacc(1, 2, 2 << 4, q);  want[32] = {29'd0, 22'(b)};  known[32] = 1;
         if (!w) cacc(1, 3, 0, q);                     // an empty stream: DATA waits for ever
         @(posedge cclk);  creq <= #50 1;  cwe <= #50 1'(w);  ca <= #50 w ? 3'd2 : 3'd4;  cw <= #50 2 << 4;
         @(posedge cclk);  creq <= #50 0;  repeat ($urandom_range(6)) @(posedge cclk);
         crst <= #50 1;  @(posedge cclk);  crst <= #50 0;
         cacc(1, 2, 2 << 4 | 3, q);  want[35] = {29'd0, 22'(b)};  known[35] = 1;
      end
   end
   stop = 1;  wait (!stop);  repeat (100) @(posedge aclk);
   for (int k = 0; k < 48; k++) if (known[k] && dut.rd.tab[k] !== want[k]) fail($sformatf("table entry %0d at the end", k));
   $display("%s: %0d conductor entries, %0d PS entries (%0d at once), %0d opens, %0d words, %0d wrong", (bad == 0 && nboth > 0 && nword > 1000) ? "PASS" : "FAIL",
            nset, nps, nboth, nopen, nword, bad);
   $finish;
end
initial begin #(64'd60000000000) $display("FAIL: time out"); $finish; end
endmodule
