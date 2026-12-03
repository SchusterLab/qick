`timescale 1ns/1ps
// Differential bench: sg_b_top (new) against sg_b_top_old (an earlier commit), same stimulus, every
// output word compared in every clock. Dense tProc time-zero edges, wave words issued in the
// same clocks (phase resets among them), periodic words, empty-FIFO gaps and resets (some in
// the clock after a time-zero edge). TZ_LOAD is large, so the count's high bits are exercised.
module tb_tzdiff;
parameter int NCYC = 200000;
parameter int SEED = 1;
parameter int TZF = 0;            // the new sg_b_top's TZ_FLAG (its zero flag driven from ttime)
reg aclk = 0, tclk = 0, aresetn = 0;
always #0.8347 aclk = ~aclk;          // 599.04 MHz
always #1.3021 tclk = ~tclk;          // 384 MHz
reg  [47:0]  ttime = 0;
reg  [159:0] wd = 0; reg wv = 0;
wire [255:0] d_new, d_old; wire v_new, v_old; wire rdy_new, rdy_old;
sg_b_top #(.N(12), .COMPAT_HALF(1), .TIME_ZERO(1), .TZ_LOAD(32'h7B3C_9A12), .TZ_FLAG(TZF)) dut (
  .aresetn(aresetn), .aclk(aclk), .s0_axis_aresetn(1'b1), .s0_axis_aclk(aclk),
  .s0_axis_tdata_i(32'd0), .s0_axis_tvalid_i(1'b0), .s0_axis_tready_o(),
  .s1_axis_tdata_i(wd), .s1_axis_tvalid_i(wv), .s1_axis_tready_o(rdy_new),
  .m_axis_tready_i(1'b1), .m_axis_tvalid_o(v_new), .m_axis_tdata_o(d_new),
  .START_ADDR_REG(32'd0), .WE_REG(1'b0), .t_clk(tclk), .t_time_abs_i(ttime), .t_time_zero_i(TZF != 0 ? (ttime == 48'd0) : 1'b1));   // TZF 0: the port must be ignored
sg_b_top_old #(.N(12), .COMPAT_HALF(1), .TIME_ZERO(1), .TZ_LOAD(32'h7B3C_9A12)) ref_i (
  .aresetn(aresetn), .aclk(aclk), .s0_axis_aresetn(1'b1), .s0_axis_aclk(aclk),
  .s0_axis_tdata_i(32'd0), .s0_axis_tvalid_i(1'b0), .s0_axis_tready_o(),
  .s1_axis_tdata_i(wd), .s1_axis_tvalid_i(wv), .s1_axis_tready_o(rdy_old),
  .m_axis_tready_i(1'b1), .m_axis_tvalid_o(v_old), .m_axis_tdata_o(d_old),
  .START_ADDR_REG(32'd0), .WE_REG(1'b0), .t_clk(tclk), .t_time_abs_i(ttime));
// tProc time: zero for 1..8 cycles, then counting for 1..60 cycles, again and again
integer zl = 3, cl = 0, seed = SEED;
always @(posedge tclk) begin
  // leaving zero: mostly to 1, sometimes to 2^32 (a time whose low 32 bits are zero)
  if (ttime == 0) begin if (zl == 0) begin ttime <= (($random(seed) & 7) == 0) ? 48'h1_0000_0000 : 48'd1; cl = 1 + ($urandom(seed) % 60); end else zl = zl - 1; end
  else if (cl == 0) begin ttime <= 0; zl = 1 + ($urandom % 8); end
  else begin ttime <= ttime + 1; cl = cl - 1; end
end
integer tzr = 0;
integer cyc = 0, mism = 0, words = 0, nz = 0, tzc = 0, tzw = 0, tzp = 0, rsts = 0, gap = 0;
function [159:0] word(input [31:0] f, input [31:0] ph, input [15:0] g, input [15:0] ns, input [1:0] os, input md, input sd, input pr);
  word = 0; word[31:0] = f; word[63:32] = ph; word[111:96] = g; word[143:128] = ns;
  word[145:144] = os; word[146] = md; word[147] = sd; word[148] = pr;
endfunction
always @(posedge aclk) begin
  cyc <= cyc + 1;
  // resets: rare, a few clocks long
  if (cyc == 20) aresetn <= 1;
  else if (aresetn && ($urandom % 4000) == 0) begin aresetn <= 0; rsts = rsts + 1; end
  else if (aresetn && dut.tzero && ($urandom % 40) == 0) begin aresetn <= 0; rsts = rsts + 1; tzr = tzr + 1; end
  else if (!aresetn && cyc > 20 && ($urandom % 4) == 0) aresetn <= 1;
  // words: bursts and gaps
  wv <= 0;
  if (gap > 0) gap = gap - 1;
  else if (rdy_new && aresetn) begin
    wv <= 1; words = words + 1;
    wd <= word($urandom, $urandom, $urandom, 1 + ($urandom % 4), ($urandom % 4 == 0) ? 0 : 1,
               ($urandom % 50) == 0, $urandom % 2, ($urandom % 3) == 0);
    gap = ($urandom % 3 == 0) ? ($urandom % 12) : 0;
  end
  if (cyc > 30) begin
    if (v_new !== v_old || d_new !== d_old) begin
      mism = mism + 1;
      if (mism <= 5) $display("MISMATCH cycle %0d: v %b/%b", cyc, v_new, v_old);
    end
    if (|d_new) nz = nz + 1;
  end
  if (dut.tzero) begin tzc = tzc + 1; if (dut.fifo_rd_en) tzw = tzw + 1; if (dut.fifo_rd_en && dut.fifo_dout[148]) tzp = tzp + 1; end
  if (cyc == NCYC) begin
    $display("TZDIFF cycles %0d words %0d nonzero %0d tzero %0d (with an issue %0d, with a phase reset %0d) resets %0d (right after a time-zero edge %0d) mismatches %0d",
             cyc, words, nz, tzc, tzw, tzp, rsts, tzr, mism);
    $finish;
  end
end
endmodule
