// Bench of q2_mtone_top: stream writes (envelope and tone table) and wave words from vec.txt,
// and beside it NT generators (sg_b_top, EXTRA_LAT = 4) given each word with the tone's
// parameters substituted (check_mtone.py computes them from its copy of the table). Logs every
// clock of the run: the multi-tone outputs and the reference generators' outputs.
// The references see only the envelope writes: v6's data_writer writes every stream word at its
// current address whether WE_REG is set or not (mem_we = tvalid, 3 clocks late).
//   vec.txt lines:  S <start_addr hex> <n> <word hex> ... (stream write, s0 clock, ref gens too
//                                                          when start_addr < 2^(N+4))
//                   W <cycle> <word160 hex> <ref word160 hex> x NT   (push at that aclk cycle
//                                                          counted from the start of the run)
//                   R <cycles>                            (run: log that many cycles)
`timescale 1ns/1ps
module tb_mtone;
parameter N = 8, NT = 3, NS = 4, HALF = 0;
localparam L = 16;
reg aclk = 0, sclk = 0, aresetn = 0, sresetn = 0;
always #1 aclk = ~aclk;
always #5 sclk = ~sclk;
reg [31:0] sdata = 0; reg svalid = 0; wire sready_m;
wire [NT-1:0] sready_r;
reg [31:0] start_addr = 0; reg we = 0, we_ref = 0;
reg [159:0] w = 0; reg wv = 0;
reg [159:0] wr [NT];
wire [NT*256-1:0] mo; wire mv;
wire [255:0] ro [NT];
q2_mtone_top #(.N(N), .NT(NT), .NS(NS), .COMPAT_HALF(HALF), .ENV_MEM("block")) dut (
   .aresetn(aresetn), .aclk(aclk), .s0_axis_aresetn(sresetn), .s0_axis_aclk(sclk),
   .s0_axis_tdata_i(sdata), .s0_axis_tvalid_i(svalid), .s0_axis_tready_o(sready_m),
   .s1_axis_tdata_i(w), .s1_axis_tvalid_i(wv), .s1_axis_tready_o(),
   .m_axis_tvalid_o(mv), .m_axis_tdata_o(mo), .START_ADDR_REG(start_addr), .WE_REG(we),
   .t_clk(aclk), .t_time_abs_i(48'd1), .t_time_zero_i(1'b0));
generate for (genvar k = 0; k < NT; k++) begin : G_ref
   sg_b_top #(.N(N), .COMPAT_HALF(HALF), .EXTRA_LAT(4), .ENV_MEM("block")) ref_i (
      .aresetn(aresetn), .aclk(aclk), .s0_axis_aresetn(sresetn), .s0_axis_aclk(sclk),
      .s0_axis_tdata_i(sdata), .s0_axis_tvalid_i(svalid && we_ref), .s0_axis_tready_o(sready_r[k]),
      .s1_axis_tdata_i(wr[k]), .s1_axis_tvalid_i(wv), .s1_axis_tready_o(),
      .m_axis_tready_i(1'b1), .m_axis_tvalid_o(), .m_axis_tdata_o(ro[k]),
      .START_ADDR_REG(start_addr), .WE_REG(we_ref),
      .t_clk(aclk), .t_time_abs_i(48'd1), .t_time_zero_i(1'b0));
end endgenerate

integer fv, fo, r, n, i, k, cyc, ncyc, wc;
reg [8*2-1:0] op;
reg [31:0] sa, d;
reg [159:0] wd;
reg [159:0] wrd [NT];
initial begin
   string vec, out;
   if (!$value$plusargs("VEC=%s", vec)) vec = "vec.txt";
   if (!$value$plusargs("OUT=%s", out)) out = "out.txt";
   fv = $fopen(vec, "r"); fo = $fopen(out, "w");
   for (k = 0; k < NT; k++) wr[k] = 0;
   repeat (20) @(posedge sclk);
   aresetn = 1; sresetn = 1;
   repeat (20) @(posedge sclk);
   cyc = 0;
   while (!$feof(fv)) begin
      r = $fscanf(fv, " %s", op);
      if (r != 1) break;
      if (op == "S") begin
         r = $fscanf(fv, " %h %d", sa, n);
         @(posedge sclk); start_addr <= sa; we <= 1; we_ref <= (sa < (1 << (N + 4)));
         repeat (8) @(posedge sclk);
         for (i = 0; i < n; i++) begin
            r = $fscanf(fv, " %h", d);
            @(posedge sclk); sdata <= d; svalid <= 1;
         end
         @(posedge sclk); svalid <= 0;
         repeat (8) @(posedge sclk); we <= 0; we_ref <= 0;
         repeat (40) @(posedge sclk);          // the write FIFO drains into aclk
      end else if (op == "W") begin
         r = $fscanf(fv, " %d %h", wc, wd);
         for (k = 0; k < NT; k++) r = $fscanf(fv, " %h", wrd[k]);
         while (cyc < wc) begin
            @(posedge aclk); #0.1; wv = 0; cyc = cyc + 1; log_clock();
         end
         w = wd; wv = 1; for (k = 0; k < NT; k++) wr[k] = wrd[k];
         @(posedge aclk); #0.1; wv = 0; cyc = cyc + 1; log_clock();
      end else if (op == "R") begin
         r = $fscanf(fv, " %d", ncyc);
         repeat (ncyc) begin @(posedge aclk); #0.1; wv = 0; cyc = cyc + 1; log_clock(); end
      end else if (op == "Z") begin             // new run: restart the clock count
         cyc = 0;
         $fwrite(fo, "Z\n");
      end
   end
   $fclose(fo);
   $finish;
end
task log_clock;
   integer kk;
   begin
      $fwrite(fo, "%0d %0d", cyc, dut.tcnt);
      for (kk = 0; kk < NT; kk++) $fwrite(fo, " %h", mo[256*kk +: 256]);
      for (kk = 0; kk < NT; kk++) $fwrite(fo, " %h", ro[kk]);
      $fwrite(fo, "\n");
   end
endtask
endmodule
