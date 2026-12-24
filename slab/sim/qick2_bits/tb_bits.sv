// q2_bits alone: random feedback windows from four readouts, one word of stimulus per G cycle (stim.txt);
// every write to every player is logged, and STATUS at the end of each segment. Driven by bits_bench.py.
`timescale 1ps/1ps
module tb_bits;
localparam int NT = 3, NR = 4, KD = 4;
logic aclk = 0, gclk = 0;
always #5000 aclk = ~aclk;
always #930 gclk = ~gclk;
logic aresetn = 0, gresetn = 0;
logic [15:0] awa = 0, ara = 0;  logic [31:0] wd = 0;  wire [31:0] rdat;  logic av = 0, arv = 0;  wire awr, bv, arr, rv;
logic [NR-1:0] fv = 0, fb = 0, sv = 0, sb = 0;  logic [4*NR-1:0] fi = 0, si = 0;
wire two;  wire [16*NT-1:0] we, wv;
q2_bits #(.NT(NT), .NR(NR), .KD(KD)) dut (.aclk(aclk), .aresetn(aresetn), .s_awaddr(awa), .s_awvalid(av), .s_awready(awr), .s_wdata(wd), .s_wstrb(4'hF),
   .s_wvalid(av), .s_wready(), .s_bresp(), .s_bvalid(bv), .s_bready(1'b1), .s_araddr(ara), .s_arvalid(arv), .s_arready(arr), .s_rdata(rdat), .s_rresp(),
   .s_rvalid(rv), .s_rready(1'b1), .gclk(gclk), .gresetn(gresetn), .fb_v(fv), .fb_b(fb), .sb_v(sv), .sb_b(sb), .fb_i(fi), .sb_i(si),
   .two(two), .pb_we(we), .pb_wd(wv));
longint t = 0;
int fo;
always @(posedge gclk) begin
   t <= t + 1;
   for (int i = 0; i < NT; i++) if (we[16*i +: 16] != 0) $fdisplay(fo, "w %0d %0d %h %h", t, i, we[16*i +: 16], wv[16*i +: 16] & we[16*i +: 16]);
end
task w(input logic [15:0] a, input logic [31:0] d);
   @(posedge aclk); #1;  awa = a;  wd = d;  av = 1;
   do @(posedge aclk); while (!awr);
   #1 av = 0;  repeat (3) @(posedge aclk);
endtask
task r(input logic [15:0] a, output logic [31:0] d);
   @(posedge aclk); #1;  ara = a;  arv = 1;
   do @(posedge aclk); while (!arr);
   d = rdat;  #1 arv = 0;  repeat (3) @(posedge aclk);
endtask
initial begin
   int f, n, k;  string tok;  logic [31:0] a, d;  logic [47:0] x;
   f = $fopen("stim.txt", "r");  fo = $fopen("out.txt", "w");
   repeat (5) @(posedge aclk);  aresetn = 1;  repeat (3) @(posedge gclk);  #1 gresetn = 1;
   while ($fscanf(f, "%s", tok) == 1) begin
      if (tok == "w") begin n = $fscanf(f, "%h %h", a, d);  w(a, d); end
      else if (tok == "r") begin n = $fscanf(f, "%h", a);  r(a, d);  $fdisplay(fo, "r %h %h", a, d); end
      else if (tok == "s") begin                              // a segment of k cycles
         n = $fscanf(f, "%d", k);  @(posedge gclk);  $fdisplay(fo, "s %0d %0d", t + 1, two);
         for (int i = 0; i < k; i++) begin
            n = $fscanf(f, "%h", x);  #1 {si, fi, sb, sv, fb, fv} = x;  @(posedge gclk);
         end
         #1 fv = 0;  sv = 0;  repeat (20) @(posedge gclk);
      end else $fatal(1, "token %s", tok);
   end
   $fclose(fo);  $display("DONE");  $finish;
end
endmodule
