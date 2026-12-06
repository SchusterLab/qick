// B29 bench: the tProc -> generator crossing axis_cdcsync_v1 ("old" column: stock FIFO, or with +define+FIXED
// the fixed-latency FIFO fifo_dc_fixlat) and the alternative axis_cdcsync_det ("new" column), fed with the
// same writes, real clock ratio, swept phase.
// Block 1: 40 writes at one slot of the common period (a pulse grid of whole periods, as BF1's
// programs): the old crossing alternates for some phases when the Gray-bit routes differ; the new
// one must give one latency. Block 2: 56 writes stepping through every slot: the new crossing's
// latency must equal a constant plus the tick-to-clock rounding. Block 3: pairs of writes on
// consecutive ticks (two generators): order and spacing. Block 4: back-pressure (no word lost).
`timescale 1fs/1fs
module tb_cdc_fix;
   localparam integer U  = 59620;
   localparam integer TW = 39 * U;                 // 430.08 MHz
`ifdef RO
   localparam integer TR = 54 * U + 35772;         // 307.2 MHz: 28 TW = 20 TR (54.6 U)
   localparam integer PR = 20;
   localparam integer DD = `DD;
`else
   localparam integer TR = 28 * U;                 // 599.04 MHz: 28 TW = 39 TR
   localparam integer PR = 39;
   localparam integer DD = `DD;
`endif
   integer phase_fs, dummy;
   reg wr_clk = 0, rd_clk = 0, wr_rstn = 0, rd_rstn = 0;
   reg v0 = 0, v1 = 0, rdy = 1; reg [7:0] d0 = 0, d1 = 0;
   wire ov0, ov1, nv0, nv1; wire [7:0] od0, od1, nd0, nd1; wire late, aligned;
`ifdef FIXED
   cdcsync_fixed #(.N(4), .B(8)`ifdef RO , .TGL_GAP(2)`endif ) old_i (
`else
   cdcsync #(.N(4), .B(8)) old_i (
`endif
      .s_axis_aresetn(wr_rstn), .s_axis_aclk(wr_clk),
      .s0_axis_tvalid(v0), .s0_axis_tdata(d0), .s1_axis_tvalid(v1), .s1_axis_tdata(d1),
      .s2_axis_tvalid(1'b0), .s2_axis_tdata(8'd0), .s3_axis_tvalid(1'b0), .s3_axis_tdata(8'd0),
      .s4_axis_tvalid(1'b0), .s5_axis_tvalid(1'b0), .s6_axis_tvalid(1'b0), .s7_axis_tvalid(1'b0),
      .s8_axis_tvalid(1'b0), .s9_axis_tvalid(1'b0), .s10_axis_tvalid(1'b0), .s11_axis_tvalid(1'b0),
      .s12_axis_tvalid(1'b0), .s13_axis_tvalid(1'b0), .s14_axis_tvalid(1'b0), .s15_axis_tvalid(1'b0),
      .m_axis_aresetn(rd_rstn), .m_axis_aclk(rd_clk),
      .m0_axis_tready(rdy), .m0_axis_tvalid(ov0), .m0_axis_tdata(od0),
      .m1_axis_tready(rdy), .m1_axis_tvalid(ov1), .m1_axis_tdata(od1),
      .m2_axis_tready(1'b1), .m3_axis_tready(1'b1));
   axis_cdcsync_det #(.N(4), .B(8), .PW(28), .PR(PR), .D(DD)) new_i (
      .s_axis_aresetn(wr_rstn), .s_axis_aclk(wr_clk),
      .s0_axis_tvalid(v0), .s0_axis_tdata(d0), .s1_axis_tvalid(v1), .s1_axis_tdata(d1),
      .s2_axis_tvalid(1'b0), .s2_axis_tdata(8'd0), .s3_axis_tvalid(1'b0), .s3_axis_tdata(8'd0),
      .m_axis_aresetn(rd_rstn), .m_axis_aclk(rd_clk),
      .m0_axis_tready(rdy), .m0_axis_tvalid(nv0), .m0_axis_tdata(nd0),
      .m1_axis_tready(rdy), .m1_axis_tvalid(nv1), .m1_axis_tdata(nd1),
      .m2_axis_tready(1'b1), .m3_axis_tready(1'b1), .late_o(late), .aligned_o(aligned));
   initial begin
      if (!$value$plusargs("phase=%d", phase_fs)) phase_fs = 0;
      dummy = $test$plusargs("dummy");
      forever #(TW/2) wr_clk = ~wr_clk;
   end
   initial begin #(phase_fs); forever #(TR/2) rd_clk = ~rd_clk; end
   integer tick = 0;
   always @(posedge wr_clk) if (wr_rstn) tick <= tick + 1;
   realtime tw0 [0:255], tw1 [0:255]; integer kw0 [0:255], kw1 [0:255];
   always @(posedge rd_clk) begin
      if (ov0) $display("R old 0 %0d %0d %0d %.0f %.0f", phase_fs, od0, kw0[od0], tw0[od0], $realtime);
      if (ov1) $display("R old 1 %0d %0d %0d %.0f %.0f", phase_fs, od1, kw1[od1], tw1[od1], $realtime);
      if (nv0) $display("R new 0 %0d %0d %0d %.0f %.0f", phase_fs, nd0, kw0[nd0], tw0[nd0], $realtime);
      if (nv1) $display("R new 1 %0d %0d %0d %.0f %.0f", phase_fs, nd1, kw1[nd1], tw1[nd1], $realtime);
   end
   task wr0(input integer i); begin @(posedge wr_clk); #1; v0 = 1; d0 = i; tw0[i] = $realtime - 1; kw0[i] = tick; @(posedge wr_clk); #1; v0 = 0; end endtask
   integer i;
   initial begin
      repeat (40) @(posedge wr_clk);
      wr_rstn = 1; rd_rstn = 1;
      repeat (600) @(posedge wr_clk);
      // block 1: 40 writes 112 ticks apart (one slot)
      // (+dummy: the stock-image workaround, a write to port 1 halfway between, so that every port-0
      // write finds the pointer at the same parity)
      for (i = 0; i < 40; i = i + 1) begin
         if (dummy) begin
            repeat (54) @(posedge wr_clk);
            @(posedge wr_clk); #1; v1 = 1; d1 = 200 + i; tw1[200 + i] = $realtime - 1; kw1[200 + i] = tick;
            @(posedge wr_clk); #1; v1 = 0;
            repeat (54) @(posedge wr_clk);
         end else repeat (110) @(posedge wr_clk);
         wr0(i);
      end
      // block 2: 56 writes 113 ticks apart (every slot twice)
      for (i = 40; i < 96; i = i + 1) begin repeat (111) @(posedge wr_clk); wr0(i); end
      // block 3: 20 pairs: port 0 then port 1 on the next tick
      for (i = 96; i < 116; i = i + 1) begin
         repeat (110 + (i % 7)) @(posedge wr_clk);
         @(posedge wr_clk); #1; v0 = 1; d0 = i; tw0[i] = $realtime - 1; kw0[i] = tick;
         @(posedge wr_clk); #1; v0 = 0; v1 = 1; d1 = i; tw1[i] = $realtime - 1; kw1[i] = tick;
         @(posedge wr_clk); #1; v1 = 0;
      end
      repeat (100) @(posedge wr_clk);
      $display("L %0d late %0d aligned %0d", phase_fs, late, aligned);   // before block 4 (which is late on purpose)
      // block 4: back-pressure: outputs not ready while 4 words are written; all must come out, in order
      repeat (200) @(posedge wr_clk);
      rdy = 0;
      for (i = 116; i < 120; i = i + 1) begin repeat (3) @(posedge wr_clk); wr0(i); end
      repeat (60) @(posedge wr_clk);
      rdy = 1;
      repeat (300) @(posedge wr_clk);
      $finish;
   end
endmodule
