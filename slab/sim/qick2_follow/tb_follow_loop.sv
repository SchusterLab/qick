// q2_follow_loop alone: windows from stim.txt, every update to out.txt. Driven by follow_bench.py.
`timescale 1ps/1ps
module tb_follow_loop;
logic clk = 0;  always #1860 clk = ~clk;
logic rst = 0, on = 1, mix, useq, low, fe, tv = 0, tf = 0;
logic [3:0] k;  logic [4:0] sh;  logic [15:0] d;  logic [31:0] pinc, p0;  logic [23:0] hold;
logic signed [27:0] y0, sp, thh, thl;  logic signed [17:0] kp, ki;  logic signed [31:0] u0, lo, hi;  logic signed [26:0] ti = 0, tq = 0;
wire uv, uf, us, bv, bf, bs;  wire signed [31:0] uu;  wire signed [27:0] uy;  wire [31:0] fires;
q2_follow_loop dut (.rclk(clk), .rresetn(rst), .*);
int fo, t = 0;
always @(posedge clk) begin t <= t + 1;  if (bv) $fdisplay(fo, "b %0d %0d %0d", t, bf, bs);  if (uv) $fdisplay(fo, "u %0d %0d %0d %0d %0d", t, uy, uu, uf, us); end
initial begin
   int f, r, n, x, y, gap;
   f = $fopen("stim.txt", "r");  fo = $fopen("out.txt", "w");
   repeat (4) @(posedge clk);  #1 rst = 1;
   while ($fscanf(f, "%d %d %d %d %d %d %d %d %d %d", n, gap, mix, useq, low, fe, k, sh, d, hold) == 10) begin
      r = $fscanf(f, "%d %d %d %d %d %d %d %d %d %d %d", pinc, p0, y0, sp, thh, thl, kp, ki, u0, lo, hi);
      repeat (4) @(posedge clk);
      $fdisplay(fo, "w %0d", t);
      for (int i = 0; i < n; i++) begin
         r = $fscanf(f, "%d %d", x, y);  #1 tv = 1;  tf = i == 0;  ti = x;  tq = y;  @(posedge clk);
      end
      #1 tv = 0;  tf = 0;  ti = 27'h2AAAAAA;  repeat (gap) @(posedge clk);
      $fdisplay(fo, "f %0d", fires);
   end
   $fclose(fo);  $display("DONE");  $finish;
end
endmodule
