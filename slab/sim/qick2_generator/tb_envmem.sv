`timescale 1ns/1ps
// sg_b_envmem, each memory type: rounds of random byte-enable writes (one lane, all lanes
// or random bytes) followed by a read of every word, checked against a reference array, with
// the data taken exactly 6 clocks after the read address.
module tb_envmem;
   parameter N = 6, MEM = "distributed", ROUNDS = 6;
   localparam L = 16, D = 6;
   reg clk = 0; always #0.8346 clk = ~clk;
   reg we = 0; reg [L*4-1:0] be = 0; reg [N-1:0] waddr = 0, raddr = 0; reg [L*32-1:0] wdata = 0;
   wire [L*32-1:0] rdata;
   sg_b_envmem #(.N(N), .L(L), .MEM(MEM)) dut (.clk(clk), .we(we), .be(be), .waddr(waddr),
      .wdata(wdata), .raddr(raddr), .rdata(rdata));
   reg [L*32-1:0] ref_m [0:(1<<N)-1];
   integer i, r, b, n, errs = 0, checks = 0, seed = 7, early = 0;
   reg [N-1:0] ra [0:D];
   initial begin
      for (i = 0; i < (1<<N); i = i + 1) ref_m[i] = 0;
      for (i = 0; i < (1<<N); i = i + 1) begin                 // clear
         @(posedge clk); #0.1 we = 1; be = {L*4{1'b1}}; waddr = i; wdata = 0;
      end
      for (r = 0; r < ROUNDS; r = r + 1) begin
         for (n = 0; n < 3 * (1 << N); n = n + 1) begin        // writes
            @(posedge clk); #0.1;
            we = 1; waddr = $random(seed);
            for (b = 0; b < L; b = b + 1) wdata[32*b +: 32] = $random(seed);
            case ($unsigned($random(seed)) % 3)
               0: be = {{(L*4-4){1'b0}}, 4'hf} << (4 * ($unsigned($random(seed)) % L));
               1: be = {L*4{1'b1}};
               default: for (b = 0; b < L*4; b = b + 1) be[b] = $random(seed);
            endcase
            for (b = 0; b < L*4; b = b + 1) if (be[b]) ref_m[waddr][8*b +: 8] = wdata[8*b +: 8];
         end
         @(posedge clk); #0.1 we = 0;
         repeat (4) @(posedge clk);
         for (n = 0; n < (1 << N) + D - 1; n = n + 1) begin    // reads
            #0.1 raddr = n;
            @(posedge clk); #0.05;
            // after the D-th clock edge since address k was given, rdata holds word k
            if (n >= D - 1) begin
               checks = checks + 1;
               if (rdata !== ref_m[n - D + 1]) begin
                  errs = errs + 1; if (errs < 4) $display("MISMATCH word %0d", n - D + 1);
               end
            end
         end
      end
      // exact latency: hold address 0, then give 1: word 0 after D-1 edges, word 1 after D
      #0.1 raddr = 0; repeat (10) @(posedge clk);
      #0.1 raddr = 1;
      repeat (D - 1) @(posedge clk);
      #0.05 if (rdata !== ref_m[0]) early = 1;
      @(posedge clk); #0.05 if (rdata !== ref_m[1]) early = 1;
      $display("tb_envmem N=%0d MEM=%s: %0d reads checked, %0d mismatches%s", N, MEM, checks, errs,
               early ? ", LATENCY WRONG" : ", latency 6 exact");
      $finish;
   end
endmodule
