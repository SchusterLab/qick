`timescale 1ns/1ps
// The same envelope load (AXI-Lite + s0_axis) and the same wave words (s1_axis, pushed at
// scheduled cycles) into axis_signal_gen_v6 and axis_sg_b_v1; both outputs dumped per cycle.
module tb_v6_vs_b;
   parameter COMPAT_HALF = 1;
   parameter TZ = 0;               // 1: B's counter also restarts at tProc time zero
   parameter PIPE_IN = 0, PIPE_PH = 0, PIPE_DSP = 0, PIPE_OUT = 0, FOLD_NEG = 0;   // B's pipeline options
   localparam NENV = 4096, NWMAX = 64, NCYC = 700;
   reg aclk = 0, sclk = 0, rstn = 0;
   always #0.8347 aclk = ~aclk;   // 599.04 MHz
   always #5 sclk = ~sclk;        // 100 MHz AXI and envelope load
   // tProc time base: 430.08 MHz, held at 0 until tstart is set, then +1 per cycle
   reg tclk = 0; always #1.16257 tclk = ~tclk;
   reg tstart = 0; reg [47:0] ttime = 0; real t_leave = 0;
   always @(posedge tclk) if (tstart) begin ttime <= ttime + 1; if (ttime == 0) t_leave = $realtime; end
   // AXI-Lite master (single writes)
   reg [5:0] awaddr = 0; reg awvalid = 0; reg [31:0] wdata = 0; reg wvalid = 0;
   wire awready_a, wready_a, bvalid_a, awready_b, wready_b, bvalid_b;
   task axi_write(input [5:0] a, input [31:0] d);
      begin
         @(posedge sclk); awaddr <= a; awvalid <= 1; wdata <= d; wvalid <= 1;
         @(posedge sclk); while (!(awready_a && awready_b)) @(posedge sclk);
         awvalid <= 0; wvalid <= 0;
         repeat (4) @(posedge sclk);
      end
   endtask
   // envelope stream
   reg [31:0] env [0:NENV-1]; integer nenv;
   reg [31:0] s0_tdata = 0; reg s0_tvalid = 0;
   // waves: cycle and 160-bit word
   reg [31:0]  wcyc [0:NWMAX-1]; reg [159:0] wword [0:NWMAX-1]; integer nw;
   reg [159:0] s1_tdata = 0; reg s1_tvalid = 0;
   wire [255:0] dout_a, dout_b; wire tv_a, tv_b;
   wire s0r_a, s0r_b, s1r_a, s1r_b;

   axis_signal_gen_v6 #(.N(12), .N_DDS(16), .GEN_DDS("TRUE"), .ENVELOPE_TYPE("COMPLEX")) v6 (
      .s_axi_aclk(sclk), .s_axi_aresetn(rstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready_a), .s_axi_wdata(wdata), .s_axi_wstrb(4'hf),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready_a), .s_axi_bresp(), .s_axi_bvalid(bvalid_a),
      .s_axi_bready(1'b1), .s_axi_araddr(6'd0), .s_axi_arprot(3'd0), .s_axi_arvalid(1'b0),
      .s_axi_arready(), .s_axi_rdata(), .s_axi_rresp(), .s_axi_rvalid(), .s_axi_rready(1'b1),
      .s0_axis_aclk(sclk), .s0_axis_aresetn(rstn), .s0_axis_tdata(s0_tdata), .s0_axis_tvalid(s0_tvalid),
      .s0_axis_tready(s0r_a), .aclk(aclk), .aresetn(rstn), .s1_axis_tdata(s1_tdata),
      .s1_axis_tvalid(s1_tvalid), .s1_axis_tready(s1r_a), .m_axis_tready(1'b1),
      .m_axis_tvalid(tv_a), .m_axis_tdata(dout_a));

   axis_sg_b_v1 #(.N(12), .COMPAT_HALF(COMPAT_HALF), .TIME_ZERO(TZ),
      .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT), .FOLD_NEG(FOLD_NEG)) b (
      .s_axi_aclk(sclk), .s_axi_aresetn(rstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready_b), .s_axi_wdata(wdata), .s_axi_wstrb(4'hf),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready_b), .s_axi_bresp(), .s_axi_bvalid(bvalid_b),
      .s_axi_bready(1'b1), .s_axi_araddr(6'd0), .s_axi_arprot(3'd0), .s_axi_arvalid(1'b0),
      .s_axi_arready(), .s_axi_rdata(), .s_axi_rresp(), .s_axi_rvalid(), .s_axi_rready(1'b1),
      .s0_axis_aclk(sclk), .s0_axis_aresetn(rstn), .s0_axis_tdata(s0_tdata), .s0_axis_tvalid(s0_tvalid),
      .s0_axis_tready(s0r_b), .aclk(aclk), .aresetn(rstn), .s1_axis_tdata(s1_tdata),
      .s1_axis_tvalid(s1_tvalid), .s1_axis_tready(s1r_b), .m_axis_tready(1'b1),
      .m_axis_tvalid(tv_b), .m_axis_tdata(dout_b), .t_clk(tclk), .t_time_abs(ttime), .t_time_zero(ttime == 48'd0));

   integer f, n, i, r;
   initial begin
      f = $fopen("env.hex", "r"); nenv = 0;
      while (!$feof(f) && nenv < NENV) begin r = $fscanf(f, "%h\n", env[nenv]); nenv = nenv + 1; end
      $fclose(f);
      f = $fopen("waves.hex", "r"); nw = 0;
      while (!$feof(f) && nw < NWMAX) begin r = $fscanf(f, "%h %h\n", wcyc[nw], wword[nw]); nw = nw + 1; end
      $fclose(f);
      repeat (20) @(posedge sclk); rstn = 1; repeat (20) @(posedge sclk);
      axi_write(6'd0, 32'd0);     // START_ADDR_REG
      axi_write(6'd4, 32'd1);     // WE_REG
      for (i=0;i<nenv;i=i+1) begin @(posedge sclk); s0_tdata <= env[i]; s0_tvalid <= 1; end
      @(posedge sclk); s0_tvalid <= 0;
      repeat (10) @(posedge sclk);
      axi_write(6'd4, 32'd0);
      repeat (20) @(posedge sclk);
      // play: cycle counter on aclk
      f = $fopen("dout.hex", "w");
      i = 0;
      for (n=0;n<NCYC;n=n+1) begin
         @(posedge aclk); #0.1;
         if (n == 100) tstart = 1;
         if (TZ && b.sg_b_top_i.tzero) $display("TZ: tProc time left zero at %0.3f ns; B counter loaded at the aclk edge %0.3f ns later", t_leave, $realtime - 0.1 - t_leave);
         if (i < nw && wcyc[i] == n) begin s1_tdata = wword[i]; s1_tvalid = 1; i = i + 1; end
         else s1_tvalid = 0;
         $fwrite(f, "%0d %h %0d %h %0d\n", n, dout_a, tv_a, dout_b, tv_b);
      end
      $fclose(f);
      $finish;
   end
endmodule
