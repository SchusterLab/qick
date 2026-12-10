// Self-checking bench for axi_mst_write (axis_buffer_ddr): is every input beat written to memory?
//
// Source: a counter stream produced at RATE_NUM/RATE_DEN beats per writer clock, held in a
// source fifo of SRC_DEPTH beats that honours s_axis_tready (it stands in for the
// axis_clock_converter in front of the buffer). Beats produced while that fifo is full are
// lost there (the stream further upstream has no tready) and counted as SRC_OVF.
// Memory: an AXI write slave (awready=1, wready stalled for WSTALL cycles every WSTALL_PERIOD
// cycles when WSTALL > 0, bvalid BLAT (+ a random 0..BJIT-1) cycles after wlast).
// Check: the words written, in address order, must be consecutive counter values.
// A missing value with SRC_OVF = 0 was accepted by the writer (tvalid & tready) and dropped.
`timescale 1ns/1ps
module tb;
   localparam DW = 64, BURST_SIZE = 15, NB = 64, SRC_DEPTH = 16;

   integer fails = 0, oks = 0;
   reg clk = 0, rstn = 0, trigger = 0, start = 0;
   always #1.667 clk = ~clk;

   // AXI.
   wire [31:0] awaddr; wire [7:0] awlen; wire awvalid, wvalid, wlast, bready;
   wire [DW-1:0] wdata; reg awready = 1, wready = 1, bvalid = 0;
   // AXIS.
   wire tready; reg tvalid = 0; reg [DW-1:0] tdata = 0;

   axi_mst_write #(.TARGET_SLAVE_BASE_ADDR(0), .ID_WIDTH(1), .DATA_WIDTH(DW), .BURST_SIZE(BURST_SIZE)) dut (
      .clk(clk), .rstn(rstn), .trigger(trigger),
      .m_axi_awid(), .m_axi_awaddr(awaddr), .m_axi_awlen(awlen), .m_axi_awsize(), .m_axi_awburst(),
      .m_axi_awlock(), .m_axi_awcache(), .m_axi_awprot(), .m_axi_awregion(), .m_axi_awqos(),
      .m_axi_awvalid(awvalid), .m_axi_awready(awready),
      .m_axi_wdata(wdata), .m_axi_wstrb(), .m_axi_wlast(wlast), .m_axi_wvalid(wvalid), .m_axi_wready(wready),
      .m_axi_bid(1'b0), .m_axi_bresp(2'b00), .m_axi_bvalid(bvalid), .m_axi_bready(bready),
      .s_axis_tready(tready), .s_axis_tdata(tdata), .s_axis_tstrb('1), .s_axis_tlast(1'b0), .s_axis_tvalid(tvalid),
      .START_REG(start), .ADDR_REG(32'd0), .NBURST_REG(NB), .mst_write_probe_dbg1());

   // Source.
   integer rate_num, rate_den, acc, cnt, ovf, src_max;
   reg [DW-1:0] q [$];
   // Memory model.
   reg [DW-1:0] mem [0:NB*(BURST_SIZE+1)-1];
   integer wptr, blat_cnt, nb_done, wstall, wstall_period, blat, bjit, cyc;
   reg pend_b;

   always @(posedge clk) begin
      cyc <= cyc + 1;
      // Source: consume, then produce (all on sampled values).
      if (tvalid && tready) void'(q.pop_front());
      acc = acc + rate_num;
      if (acc >= rate_den) begin
         acc = acc - rate_den;
         if (q.size() >= SRC_DEPTH + ((tvalid && tready) ? 0 : 0)) ovf = ovf + 1;
         else q.push_back(cnt);
         cnt = cnt + 1;
      end
      if (q.size() > src_max) src_max = q.size();
      tvalid <= #0.1 (q.size() > 0);
      tdata  <= #0.1 (q.size() > 0) ? q[0] : 'x;
      // Memory.
      if (awvalid && awready) wptr = awaddr / (DW/8);
      if (wvalid && wready) begin mem[wptr] = wdata; wptr = wptr + 1; if (wlast) begin pend_b = 1; blat_cnt = blat + ((bjit > 0) ? ($urandom % bjit) : 0); end end
      if (bvalid && bready) begin bvalid <= #0.1 0; nb_done = nb_done + 1; end
      else if (pend_b) begin if (blat_cnt == 0) begin bvalid <= #0.1 1; pend_b = 0; end else blat_cnt = blat_cnt - 1; end
      wready <= #0.1 (wstall == 0) || ((cyc % wstall_period) >= wstall);
   end

   task automatic run(input string name, input integer rn, input integer rd, input integer ws, input integer wp, input integer bl, input integer bj = 0);
      integer i, gaps, missing, first;
      rstn = 0; start = 0; trigger = 0;
      rate_num = rn; rate_den = rd; acc = 0; cnt = 0; ovf = 0; src_max = 0; q.delete();
      wstall = ws; wstall_period = (wp > 0) ? wp : 1; blat = bl; bjit = bj; nb_done = 0; pend_b = 0; cyc = 0; wptr = 0;
      for (i = 0; i < NB*(BURST_SIZE+1); i++) mem[i] = 'x;
      repeat (20) @(posedge clk); rstn = 1;
      repeat (10) @(posedge clk); start = 1;
      repeat (20) @(posedge clk); trigger = 1;
      wait (nb_done == NB);
      repeat (50) @(posedge clk); start = 0; trigger = 0;
      repeat (50) @(posedge clk);
      gaps = 0; missing = 0; first = mem[0];
      for (i = 1; i < NB*(BURST_SIZE+1); i++)
         if (mem[i] !== mem[i-1] + 1) begin gaps++; missing += (mem[i] - mem[i-1] - 1); end
      $display("%s rate=%0d/%0d wstall=%0d/%0d blat=%0d+rand%0d : words=%0d gaps=%0d missing=%0d src_ovf=%0d src_max=%0d -> %s",
         name, rn, rd, ws, wp, bl, bj, NB*(BURST_SIZE+1), gaps, missing, ovf, src_max,
         (gaps == 0) ? "ok" : ((ovf == 0) ? "LOST_INSIDE_WRITER" : "LOST_AT_SOURCE"));
      if (ovf == 0 && gaps != 0) fails++;
      if (ovf == 0 && gaps == 0) oks++;
   endtask

   initial begin
      // Rates the memory side sustains (no source overflow expected).
      run("r1_8",  1, 8, 0, 1, 4);
      run("r1_4",  1, 4, 0, 1, 4);
      run("r1_2",  1, 2, 0, 1, 4);
      run("r2_3",  2, 3, 0, 1, 4);
      run("r1_2_stall", 1, 2, 8, 40, 4);
      run("r1_4_lat20", 1, 4, 0, 1, 20);
      // One decimated readout (32-bit IQ per 307.2 MHz cycle, widened to 256 bits = 38.4 Mbeat/s)
      // against a 300 MHz writer clock is 0.128 beat/cycle; write-response latency swept.
      run("r0128_lat4",  16, 125, 0, 1, 4);
      run("r0128_lat12", 16, 125, 0, 1, 12);
      run("r0128_lat24", 16, 125, 0, 1, 24);
      run("r0128_lat40", 16, 125, 0, 1, 40);
      run("r0128_lat40_stall", 16, 125, 8, 40, 40);
      // Same, with a write-response latency that varies from burst to burst.
      run("r0128_lat20j16", 16, 125, 0, 1, 20, 16);
      run("r0128_lat40j32", 16, 125, 0, 1, 40, 32);
      run("r1_8_lat20j16",  1, 8, 0, 1, 20, 16);
      run("r1_4_lat20j16",  1, 4, 0, 1, 20, 16);
      // Rate above what the memory side sustains with this latency: back-pressure, source overflow.
      run("r1_1", 1, 1, 0, 1, 4);
      $display("RESULT fails=%0d ok=%0d", fails, oks);
      if (fails == 0) $display("PASS"); else $display("FAIL");
      $finish;
   end
endmodule
