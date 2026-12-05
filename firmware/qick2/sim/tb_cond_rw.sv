// Unit bench of the conductor's result word width (q2_cond RW): results of RW bits are given at
// res_set_g; the program (cond_rw_test.c) marks RES_WAIT's low half and RES_HI for each. With
// RW = 32 the marks must be the word's halves, with RW = 16 the high half must read 0.
`timescale 1ns/1ps
module tb_cond_rw;
parameter RW = 32;
reg aclk = 0, gclk = 0, aresetn = 0, gresetn = 0;
always #5 aclk = ~aclk;
always #0.93 gclk = ~gclk;
reg [15:0] awaddr = 0, araddr = 0; reg awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
reg [31:0] wdata = 0; wire awready, wready, bvalid, arready, rvalid; wire [31:0] rdata;
reg res_set = 0; reg [RW-1:0] res_bits = 0; reg [47:0] t_now = 0;
always @(posedge gclk) t_now <= t_now + 1;
q2_cond #(.AW(14), .NT(1), .HELPER(1), .RW(RW)) dut (.aclk(aclk), .aresetn(aresetn),
   .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready), .s_wdata(wdata), .s_wstrb(4'hf),
   .s_wvalid(wvalid), .s_wready(wready), .s_bresp(), .s_bvalid(bvalid), .s_bready(bready),
   .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready), .s_rdata(rdata), .s_rresp(),
   .s_rvalid(rvalid), .s_rready(rready), .gclk(gclk), .gresetn(gresetn), .t_now(t_now),
   .res_set_g(res_set), .res_bits_g(res_bits), .m_tdata(), .m_target(), .m_sel(), .m_bad(),
   .m_tvalid(), .m_tready(1'b1));
task automatic axi_w(input [15:0] a, input [31:0] d);
   @(posedge aclk); awaddr <= a; awvalid <= 1; wdata <= d; wvalid <= 1;
   fork
      begin wait (awready); @(posedge aclk); awvalid <= 0; end
      begin wait (wready); @(posedge aclk); wvalid <= 0; end
   join
   wait (bvalid); @(posedge aclk);
endtask
reg [31:0] prog [0:4095];
reg [31:0] marks [$];
reg [31:0] words [8];
reg [31:0] pn = 0;
always @(posedge gclk) begin pn <= dut.nmark_g; if (dut.nmark_g != pn) marks.push_back(dut.mark_g); end
integer i, bad = 0;
initial begin
   $readmemh("prog.hex", prog);
   for (i = 0; i < 4096; i++) dut.ram[i] = (prog[i] === 32'bx) ? 32'd0 : prog[i];
   for (i = 0; i < 8; i++) words[i] = {$urandom, $urandom};
   words[0] = 32'h8001_0001; words[1] = 32'hFFFF_0000;
   repeat (10) @(posedge aclk); aresetn = 1; gresetn = 1;
   repeat (10) @(posedge aclk);
   axi_w(16'h00, 1);                                       // run
   for (i = 0; i < 8; i++) begin
      repeat (400) @(posedge gclk);
      @(posedge gclk); res_set <= 1; res_bits <= RW'(words[i]);
      @(posedge gclk); res_set <= 0;
   end
   repeat (2000) @(posedge gclk);
   if (marks.size() != 16) begin $display("BAD marks %0d, want 16", marks.size()); bad++; end
   for (i = 0; i < 8 && 2 * i + 1 < marks.size(); i++) begin
      automatic logic [31:0] w = (RW > 16) ? words[i] : {16'd0, words[i][15:0]};
      if (marks[2*i] !== {16'd0, w[15:0]} || marks[2*i+1] !== {16'd0, w[31:16]}) begin
         $display("BAD result %0d: word %h, marks %h %h", i, w, marks[2*i], marks[2*i+1]); bad++;
      end
   end
   $display("cond RW=%0d: %0d results, %0d marks", RW, 8, marks.size());
   if (bad) $display("RESULT FAIL"); else $display("RESULT ok");
   $finish;
end
endmodule
