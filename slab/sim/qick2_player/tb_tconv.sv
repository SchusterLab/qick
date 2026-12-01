// qick2_tconv (in qick2_player_axi.sv) against ceil(NUM Tp / DEN) in 64-bit arithmetic:
// random 48-bit times (and the corners) one per cycle, checked after the latency.
//   xvlog -sv qick2_player_axi.sv qick2_player.sv tb_tconv.sv
//   xelab tb_tconv -generic_top NUM=39 -generic_top DEN=28; xsim -R
`timescale 1ns/1ps
module tb_tconv;
parameter int NUM = 39, DEN = 28, N = 200000;
localparam int TW = 48;
logic clk = 0; always #1 clk = ~clk;
logic [TW-1:0] tin = '0, tout; logic [31:0] xin = '0, xout;
qick2_tconv #(.TW(TW), .NUM(NUM), .DEN(DEN), .XW(32)) dut (.clk(clk), .tin(tin), .xin(xin), .tout(tout), .xout(xout));
localparam int LAT = dut.LAT;
longint unsigned hist [int];
int n = 0, bad = 0;
function automatic logic [TW-1:0] ref_f(input logic [TW-1:0] t);
   // ceil(NUM t / DEN) mod 2^TW, exact: t = DEN q + r
   longint unsigned q, r;
   q = t / DEN;  r = t % DEN;
   return TW'(q * NUM + (r * NUM + DEN - 1) / DEN);
endfunction
logic [TW-1:0] sent [$];
always @(posedge clk) begin
   logic [TW-1:0] v;
   case (n)
      0: v = '0;  1: v = 1;  2: v = DEN - 1;  3: v = DEN;  4: v = DEN + 1;
      5: v = '1;  6: v = {TW{1'b1}} - DEN;  7: v = 48'h8000_0000_0000;
      default: v = {$urandom, $urandom} >> (n % 40);
   endcase
   tin <= v;  xin <= n;  sent.push_back(v);
   n <= n + 1;
   if (n > LAT) begin
      logic [TW-1:0] t;  t = sent.pop_front();
      if (xout != n - LAT - 1) begin $display("tb_tconv: side payload %0d, expected %0d", xout, n - LAT - 1); bad++; end
      if (tout !== ref_f(t)) begin
         bad++;
         if (bad < 10) $display("tb_tconv: T %0d -> %0d, expected %0d", t, tout, ref_f(t));
      end
   end
   if (n == N) begin
      $display("tb_tconv NUM %0d DEN %0d latency %0d: %0d times, %0d wrong", NUM, DEN, LAT, N - LAT - 1, bad);
      $finish;
   end
end
endmodule
