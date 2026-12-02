`timescale 1ns/1ps
// axis_mt_v1 bench: registers through AXI-Lite (regs.hex: address, data pairs), COMMIT,
// INFO and STATUS read back, then the wave words of words.hex pushed into s1_axis before
// the generator starts, one output line per clock to out.txt ({clip, tvalid, tdata}) and the
// register reads to axi.txt. TIME_ZERO = 0; the first word has phrst, so the sample count is 0 at its start.
module tb_axis_mt;
   parameter NT = 6, NS = 4, NREG = 64, NW = 8, K = 1200;
   reg aclk = 0;  always #0.8346 aclk = ~aclk;
   reg sclk = 0;  always #5 sclk = ~sclk;
   reg aresetn = 0, sresetn = 0;
   reg [9:0] awaddr = 0, araddr = 0; reg awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
   reg [31:0] wdata = 0;
   wire awready, wready, bvalid, arready, rvalid; wire [1:0] bresp, rresp; wire [31:0] rdata;
   reg [159:0] s1_tdata = 0; reg s1_tvalid = 0; wire s1_tready;
   wire [255:0] m_tdata; wire m_tvalid, clip;
   axis_mt_v1 #(.NT(NT), .NS(NS), .TIME_ZERO(0)) dut (
      .s_axi_aclk(sclk), .s_axi_aresetn(sresetn),
      .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
      .s_axi_wdata(wdata), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
      .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
      .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
      .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready),
      .aclk(aclk), .aresetn(aresetn), .s1_axis_tdata(s1_tdata), .s1_axis_tvalid(s1_tvalid),
      .s1_axis_tready(s1_tready), .m_axis_tready(1'b1), .m_axis_tvalid(m_tvalid), .m_axis_tdata(m_tdata),
      .clip(clip), .t_clk(aclk), .t_time_abs(48'd0));
   task axw(input [9:0] a, input [31:0] d);
      begin
         @(posedge sclk); #0.1 awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
         @(posedge sclk); while (!awready) @(posedge sclk);
         #0.1 awvalid = 0; wvalid = 0;          // the slave raises bvalid with awready
         repeat (2) @(posedge sclk);
      end
   endtask
   task axr(input [9:0] a, output [31:0] d);
      begin
         @(posedge sclk); #0.1 araddr = a; arvalid = 1;
         @(posedge sclk); while (!arready) @(posedge sclk);
         d = rdata;                              // valid with arready
         #0.1 arvalid = 0;
         repeat (2) @(posedge sclk);
      end
   endtask
   reg [31:0] regs [0:2*NREG-1];
   reg [159:0] words [0:NW-1];
   reg [31:0] d;
   integer i, c, fo, fa, nreg;
   initial begin
      $readmemh("regs.hex", regs);
      $readmemh("words.hex", words);
      fa = $fopen("axi.txt", "w");
      repeat (20) @(posedge sclk); sresetn = 1; aresetn = 1;
      for (i = 0; i < NREG && regs[2*i] !== 32'hFFFFFFFF; i = i + 1) axw(regs[2*i][9:0], regs[2*i+1]);
      for (i = 0; i < NREG && regs[2*i] !== 32'hFFFFFFFF; i = i + 1) begin
         axr(regs[2*i][9:0], d);  $fwrite(fa, "R %03h %08h\n", regs[2*i][9:0], d);
      end
      $display("writes and read-back done at %t", $time);
      axr(10'h008, d);  $fwrite(fa, "INFO %08h\n", d);
      axw(10'h000, 32'd1);                                    // COMMIT
      axr(10'h004, d);  $fwrite(fa, "STATUS_AFTER_COMMIT %08h\n", d);
      i = 0; while (d[0]) begin axr(10'h004, d); i = i + 1; end
      $fwrite(fa, "STATUS_SETTLED %08h polls %0d\n", d, i);
      $display("commit settled at %t", $time); $fflush(fa);
      repeat (20) @(posedge aclk);
      // record from here; the words go into the FIFO one per clock (the first one, with
      // phrst, starts at once and is long enough for the rest to queue behind it)
      fo = $fopen("out.txt", "w");
      fork
         for (i = 0; i < NW; i = i + 1) begin
            #0.1 s1_tdata = words[i]; s1_tvalid = 1; @(posedge aclk);
            if (i == NW - 1) #0.1 s1_tvalid = 0;
         end
      join_none
      for (c = 0; c < K; c = c + 1) begin
         @(posedge aclk); #0.05;
         $fwrite(fo, "%0d %0d %064h\n", clip, m_tvalid, m_tdata);
      end
      $fclose(fo);
      axr(10'h004, d);  $fwrite(fa, "STATUS_END %08h\n", d);
      axw(10'h000, 32'd2);                                    // clear CLIP
      repeat (10) @(posedge sclk);
      axr(10'h004, d);  $fwrite(fa, "STATUS_CLEARED %08h\n", d);
      $fclose(fa);
      $finish;
   end
endmodule
