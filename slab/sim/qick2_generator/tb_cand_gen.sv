`timescale 1ns/1ps
// Plays sched.hex (one command per line: {valid, idx}) into cand_gen and dumps dout per cycle.
module tb_cand_gen;
   localparam L=16, NE=12, NT=9, NC=600;
   reg clk=0, rst=1;
   always #0.8346 clk = ~clk;     // 599.04 MHz
   reg [NT:0] sched [0:NC-1];
   reg cmd_valid=0; reg [NT-1:0] cmd_idx=0;
   wire [L*16-1:0] dout;
   cand_gen #(.L(L), .NE(NE), .NT(NT)) dut (.clk(clk), .rst(rst), .cmd_valid(cmd_valid), .cmd_idx(cmd_idx),
      .tab_we(1'b0), .tab_addr({NT{1'b0}}), .tab_din(128'd0), .env_we(1'b0), .env_waddr({NE{1'b0}}),
      .env_din({L*32{1'b0}}), .dout(dout));
   integer f, n;
   initial begin
      $readmemh("sched.hex", sched);
      $readmemh("tab.hex", dut.tab);
      $readmemh("env.hex", dut.env);
      f = $fopen("dout.hex", "w");
      repeat (4) @(posedge clk);
      #0.1 rst = 0;
      for (n=0; n<NC; n=n+1) begin
         cmd_valid = sched[n][NT]; cmd_idx = sched[n][NT-1:0];
         @(posedge clk); #0.1;
         $fwrite(f, "%h\n", dout);
      end
      for (n=0; n<40; n=n+1) begin cmd_valid = 0; @(posedge clk); #0.1; $fwrite(f, "%h\n", dout); end
      $fclose(f);
      $finish;
   end
endmodule
