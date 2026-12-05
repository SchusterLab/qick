// Bench of q2_mtbl_top (band-limited multi-tone block): stream writes (envelope and tone table)
// and wave words from vec.txt; logs every clock of the run: the block's output word and, for
// diagnosis, its baseband word (xbb). check_mtbl.py compares with mtbl_model.py.
//   vec.txt lines:  S <start_addr hex> <n> <word hex> ...   (stream write, s0 clock)
//                   W <cycle> <word160 hex>                 (push at that aclk cycle of the run)
//                   R <cycles>                              (run: log that many cycles)
//                   Z                                       (new run: restart the clock count)
`timescale 1ns/1ps
module tb_mtbl;
parameter N = 8, NT = 3, NS = 4, PI = 0, PP = 0;
reg aclk = 0, sclk = 0, aresetn = 0, sresetn = 0;
always #1 aclk = ~aclk;
always #5 sclk = ~sclk;
reg [31:0] sdata = 0; reg svalid = 0; wire sready_m;
reg [31:0] start_addr = 0; reg we = 0;
reg [159:0] w = 0; reg wv = 0;
wire [255:0] mo; wire mv;
q2_mtbl_top #(.N(N), .NT(NT), .NS(NS), .PIPE_IN(PI), .PIPE_PH(PP)) dut (
   .aresetn(aresetn), .aclk(aclk), .s0_axis_aresetn(sresetn), .s0_axis_aclk(sclk),
   .s0_axis_tdata_i(sdata), .s0_axis_tvalid_i(svalid), .s0_axis_tready_o(sready_m),
   .s1_axis_tdata_i(w), .s1_axis_tvalid_i(wv), .s1_axis_tready_o(),
   .m_axis_tvalid_o(mv), .m_axis_tdata_o(mo), .START_ADDR_REG(start_addr), .WE_REG(we),
   .t_clk(aclk), .t_time_abs_i(48'd1), .t_time_zero_i(1'b0));

integer fv, fo, r, n, i, cyc, ncyc, wc;
reg [8*2-1:0] op;
reg [31:0] sa, d;
reg [159:0] wd;
initial begin
   string vec, out;
   if (!$value$plusargs("VEC=%s", vec)) vec = "vec.txt";
   if (!$value$plusargs("OUT=%s", out)) out = "out.txt";
   fv = $fopen(vec, "r"); fo = $fopen(out, "w");
   $fwrite(fo, "P %0d %0d %0d\n", dut.DMAX, dut.A_OFF, dut.LX);
   repeat (20) @(posedge sclk);
   aresetn = 1; sresetn = 1;
   repeat (20) @(posedge sclk);
   cyc = 0;
   while (!$feof(fv)) begin
      r = $fscanf(fv, " %s", op);
      if (r != 1) break;
      if (op == "S") begin
         r = $fscanf(fv, " %h %d", sa, n);
         @(posedge sclk); start_addr <= sa; we <= 1;
         repeat (8) @(posedge sclk);
         for (i = 0; i < n; i++) begin
            r = $fscanf(fv, " %h", d);
            @(posedge sclk); sdata <= d; svalid <= 1;
         end
         @(posedge sclk); svalid <= 0;
         repeat (8) @(posedge sclk); we <= 0;
         repeat (40) @(posedge sclk);
      end else if (op == "W") begin
         r = $fscanf(fv, " %d %h", wc, wd);
         while (cyc < wc) begin
            @(posedge aclk); #0.1; wv = 0; cyc = cyc + 1; log_clock();
         end
         w = wd; wv = 1;
         @(posedge aclk); #0.1; wv = 0; cyc = cyc + 1; log_clock();
      end else if (op == "R") begin
         r = $fscanf(fv, " %d", ncyc);
         repeat (ncyc) begin @(posedge aclk); #0.1; wv = 0; cyc = cyc + 1; log_clock(); end
      end else if (op == "Z") begin
         cyc = 0;
         $fwrite(fo, "Z\n");
      end
   end
   $fclose(fo);
   $finish;
end
task log_clock;
   $fwrite(fo, "%0d %0d %h %h\n", cyc, dut.tcnt, mo, dut.xbb);
endtask
endmodule
