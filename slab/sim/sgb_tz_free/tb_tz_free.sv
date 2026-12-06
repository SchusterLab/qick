`timescale 1ns/1ps
// axis_sg_b_v1 TZ_FREE bit (AXI register 2, bit 0). TIME_ZERO = 1, TZ_LOAD = 1000.
// Three tProc starts (t_time_abs held at 0, then counting): TZ_FREE = 0, 1, 0.
// After each start the sample counter must be TZ_LOAD + 16*k (loaded) for TZ_FREE = 0, and keep
// counting from where it was (not loaded) for TZ_FREE = 1.
module tb_tz_free;
   reg sclk = 0, aclk = 0, tclk = 0, rstn = 0;
   always #5    sclk = ~sclk;      // 100 MHz
   always #1.627 aclk = ~aclk;     // 307.2 MHz
   always #1.163 tclk = ~tclk;     // 430.08 MHz
   reg [5:0] awaddr = 0; reg [31:0] wdata = 0; reg awvalid = 0, wvalid = 0;
   wire awready, wready, bvalid;
   reg [47:0] ttime = 0; reg trun = 0;
   always @(posedge tclk) ttime <= trun ? ttime + 1 : 48'd0;
   axis_sg_b_v1 #(.N(12), .TIME_ZERO(1), .TZ_LOAD(1000)) dut (
      .s_axi_aclk(sclk), .s_axi_aresetn(rstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready), .s_axi_wdata(wdata), .s_axi_wstrb(4'hf),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready), .s_axi_bresp(), .s_axi_bvalid(bvalid),
      .s_axi_bready(1'b1), .s_axi_araddr(6'd0), .s_axi_arprot(3'd0), .s_axi_arvalid(1'b0),
      .s_axi_arready(), .s_axi_rdata(), .s_axi_rresp(), .s_axi_rvalid(), .s_axi_rready(1'b1),
      .s0_axis_aclk(sclk), .s0_axis_aresetn(rstn), .s0_axis_tdata(32'd0), .s0_axis_tvalid(1'b0), .s0_axis_tready(),
      .aclk(aclk), .aresetn(rstn), .s1_axis_tdata(160'd0), .s1_axis_tvalid(1'b0), .s1_axis_tready(),
      .m_axis_tready(1'b1), .m_axis_tvalid(), .m_axis_tdata(), .t_clk(tclk), .t_time_abs(ttime));
   task axi_write(input [5:0] a, input [31:0] d);
      @(posedge sclk); #1 awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
      do @(posedge sclk); while (!(awready && wready));
      #1 awvalid = 0; wvalid = 0;
      repeat (4) @(posedge sclk);
   endtask
   integer fails = 0;
   task start(input integer free);
      reg [31:0] c0, c1;
      trun = 0; repeat (20) @(posedge tclk);
      @(posedge aclk); c0 = dut.sg_b_top_i.tcnt;
      trun = 1; repeat (40) @(posedge aclk);
      c1 = dut.sg_b_top_i.tcnt;
      // with the load: 1000 + 16*(clocks since the load) < 1000 + 16*40; without: c0 + 16*40
      if (free == 0 && !(c1 >= 1000 && c1 < 1000 + 16*40)) begin fails++; $display("FAIL load: after=%0d", c1); end
      if (free == 1 && c1 != c0 + 16*40) begin fails++; $display("FAIL free: before=%0d after=%0d", c0, c1); end
      $display("start TZ_FREE=%0d tz_free=%0d: tcnt before %0d, 40 clocks after start %0d", free, dut.tz_free, c0, c1);
   endtask
   initial begin
      repeat (10) @(posedge sclk); rstn = 1; repeat (50) @(posedge sclk);
      start(0);
      axi_write(6'h08, 32'd1); start(1);
      axi_write(6'h08, 32'd0); start(0);
      axi_write(6'h04, 32'd1); start(0);   // a write to register 1 (WE) leaves it alone
      if (fails) $display("RESULT FAIL %0d", fails); else $display("RESULT PASS");
      $finish;
   end
endmodule
