// Bench for q2_avg (firmware/qick2/hdl/q2_avg.sv), driven by check_rtl.py.
//   r.txt: one line per R clock: tv tf tl tag ti tq ev (decimal; ev is the raw ev_dec input)
//   a.txt: AXI commands, each started once the R clock count reaches its first field:
//          <cyc> W <addr> <data>          write
//          <cyc> R <addr>                 read, logged
//          <cyc> CLR                      write CMD = 1, then poll STATUS[1] until clear
//          <cyc> ROW <row> <nb>           header, nb entries, header (logged; a read while running)
//          <cyc> DUMP <nent> <nrow>       every entry, header, status block (logged)
//          <cyc> MARK <k>                 lets the R stream pass its line "-1 k ..."
//          <cyc> END
//   out.txt: the log.
`timescale 1ns/1ps
module tb_avg;
parameter int    AW = 8, RB = 4, RL = 2, EVD = 5, AI = 22, AP = 40;
parameter string MEM = "block";
reg rclk = 0, aclk = 0;
always #1.6695 rclk = ~rclk;     // 299.52 MHz
always #5.0    aclk = ~aclk;     // 100 MHz (unrelated)
reg rresetn = 0, aresetn = 0;
reg [15:0] awaddr = 0, araddr = 0; reg awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
reg [31:0] wdata = 0;
wire awready, wready, bvalid, arready, rvalid; wire [1:0] bresp, rresp; wire [31:0] rdata;
reg tv = 0, tf = 0, tl = 0; reg [15:0] tag = 0; reg [26:0] ti = 0, tq = 0; reg [1:0] ev = 0;
q2_avg #(.AW(AW), .RB(RB), .MEM(MEM), .RL(RL), .EVD(EVD), .AI(AI), .AP(AP)) dut (
   .aclk(aclk), .aresetn(aresetn),
   .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready), .s_wdata(wdata), .s_wstrb(4'hF),
   .s_wvalid(wvalid), .s_wready(wready), .s_bresp(bresp), .s_bvalid(bvalid), .s_bready(bready),
   .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready), .s_rdata(rdata), .s_rresp(rresp),
   .s_rvalid(rvalid), .s_rready(rready),
   .rclk(rclk), .rresetn(rresetn), .tr_valid(tv), .tr_first(tf), .tr_last(tl), .tr_tag(tag),
   .tr_i(ti), .tr_q(tq), .ev_dec(ev));

integer fo, fr, fa, rc;
longint rcyc = 0;
reg rdone = 0;
integer mark = 0;
// ---------------------------------------------------------------- R stream
initial begin
   integer a1, a2, a3, a4, a5, a6, a7;
   fr = $fopen("r.txt", "r");
   repeat (20) @(posedge rclk);
   rresetn = 1;
   while (!$feof(fr)) begin
      rc = $fscanf(fr, "%d %d %d %d %d %d %d\n", a1, a2, a3, a4, a5, a6, a7);
      if (rc == 7 && a1 == -1) begin
         while (mark < a2) @(posedge rclk);
      end else if (rc == 7) begin
         @(posedge rclk); #0.1;
         tv = a1; tf = a2; tl = a3; tag = a4; ti = a5; tq = a6; ev = a7;
         rcyc = rcyc + 1;
      end
   end
   @(posedge rclk); #0.1; tv = 0; tf = 0; tl = 0; ev = 0;
   rdone = 1;
   forever begin @(posedge rclk); rcyc = rcyc + 1; end
end
// ---------------------------------------------------------------- AXI
task automatic axw(input [15:0] a, input [31:0] d);
   // signals sampled 0.1 ns after each edge (the DUT's ready and response are one-clock pulses)
   @(posedge aclk); #0.1; awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
   do begin @(posedge aclk); #0.1; end while (!awready);
   awvalid = 0; wvalid = 0;
   while (!bvalid) begin @(posedge aclk); #0.1; end
endtask
task automatic axr(input [15:0] a, output [31:0] d);
   @(posedge aclk); #0.1; araddr = a; arvalid = 1;
   do begin @(posedge aclk); #0.1; end while (!arready);
   arvalid = 0;
   while (!rvalid) begin @(posedge aclk); #0.1; end
   d = rdata;
endtask
task automatic rd6(input [31:0] ra, output [31:0] w [0:5]);
   axw(16'h20, ra);
   for (int k = 0; k < 6; k++) axr(16'h24 + 4 * k, w[k]);
endtask
task automatic logw(input string tagname, input [31:0] w [0:5]);
   $fwrite(fo, "%s %0d %0d %0d %0d %0d %0d\n", tagname, w[0], w[1], w[2], w[3], w[4], w[5]);
endtask
initial begin
   string op; longint cyc; integer x, y; reg [31:0] d; reg [31:0] w [0:5];
   fo = $fopen("out.txt", "w");
   fa = $fopen("a.txt", "r");
   repeat (10) @(posedge aclk);
   aresetn = 1;
   while (!$feof(fa)) begin
      rc = $fscanf(fa, "%d %s", cyc, op);
      if (rc != 2) continue;
      while (rcyc < cyc) @(posedge aclk);
      if (op != "ROW") $display("AXI %s at rcyc %0d (asked %0d) t=%0t", op, rcyc, cyc, $time);
      if (op == "W") begin
         rc = $fscanf(fa, "%d %d\n", x, y); axw(x, y);
      end else if (op == "R") begin
         rc = $fscanf(fa, "%d\n", x); axr(x, d); $fwrite(fo, "R %0d %0d\n", x, d);
      end else if (op == "CLR") begin
         rc = $fscanf(fa, "\n");
         axw(16'h04, 1);
         repeat (40) @(posedge aclk);
         do axr(16'h08, d); while (d[1]);
         $fwrite(fo, "CLRDONE %0d\n", rcyc);
      end else if (op == "ROW") begin
         rc = $fscanf(fa, "%d %d\n", x, y);
         $fwrite(fo, "ROW %0d %0d %0d\n", x, y, rcyc);
         rd6(32'h1000_0000 | x, w); logw("H", w);
         for (int e = 0; e < y; e++) begin
            // entry index = row * nb + e
            rd6(x * y + e, w); logw("E", w);
         end
         rd6(32'h1000_0000 | x, w); logw("H", w);
      end else if (op == "DUMP") begin
         rc = $fscanf(fa, "%d %d\n", x, y);
         $fwrite(fo, "DUMP %0d\n", rcyc);
         for (int e = 0; e < x; e++) begin rd6(e, w); logw("DE", w); end
         for (int e = 0; e < y; e++) begin rd6(32'h1000_0000 | e, w); logw("DH", w); end
         rd6(32'h2000_0000, w); logw("DS", w);
         rd6(32'h2000_0001, w); logw("DF", w);
         axr(16'h08, d); $fwrite(fo, "STATUS %0d\n", d);
      end else if (op == "MARK") begin
         rc = $fscanf(fa, "%d\n", x); mark = x;
      end else if (op == "END") begin
         $fwrite(fo, "END %0d\n", rcyc);
         $fclose(fo);
         $finish;
      end
   end
   $fwrite(fo, "EOF\n");
   $fclose(fo);
   $finish;
end
initial begin #20ms; $display("TIMEOUT"); $finish; end
endmodule
