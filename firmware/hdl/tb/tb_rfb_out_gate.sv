`timescale 1ns/1ps
// Self-checking bench for rfb_out_gate (unisim OBUFT model): with en = 0 every
// output is high-impedance; with en = 1 every output equals its input, at once
// (no register), for 1000 random input patterns and for each input toggled alone.
module tb;
  localparam N = 22;
  reg  [N-1:0] d = 0;
  reg          en = 0;
  wire [N-1:0] o;
  rfb_out_gate DUT (
    .en(en),
    .DB_1V8_BRD_SEL_i(d[0]), .DB_1V8_BRD_SEL_SEL0_i(d[1]), .DB_1V8_BRD_SEL_SEL1_i(d[2]), .DB_1V8_BRD_SEL_SEL2_i(d[3]),
    .DB_1V8_PE_SI_i(d[4]), .DB_1V8_PE_CLK_i(d[5]), .DB_1V8_PE_LE_i(d[6]), .DB_1V8_SDI_i(d[7]), .DB_1V8_SER_CLK_i(d[8]),
    .DB_1V8_CSn_i(d[9]), .DB_1V8_SEL0_i(d[10]), .DB_1V8_SEL1_i(d[11]), .DB_1V8_SEL2_i(d[12]),
    .DAC_1V8_BIAS_SCLK_i(d[13]), .DAC_1V8_BIAS_SDIN_i(d[14]), .DAC_1V8_BIAS_CLRn_i(d[15]), .DAC_1V8_BIAS_SYNCn_i(d[16]),
    .DAC_1V8_BIAS_S0_i(d[17]), .DAC_1V8_BIAS_S1_i(d[18]), .DAC_1V8_BIAS_S2_i(d[19]), .DAC_1V8_BIAS_SWEN_i(d[20]),
    .TWOMHZ_1V8_PWR_SYNC_i(d[21]),
    .DB_1V8_BRD_SEL(o[0]), .DB_1V8_BRD_SEL_SEL0(o[1]), .DB_1V8_BRD_SEL_SEL1(o[2]), .DB_1V8_BRD_SEL_SEL2(o[3]),
    .DB_1V8_PE_SI(o[4]), .DB_1V8_PE_CLK(o[5]), .DB_1V8_PE_LE(o[6]), .DB_1V8_SDI(o[7]), .DB_1V8_SER_CLK(o[8]),
    .DB_1V8_CSn(o[9]), .DB_1V8_SEL0(o[10]), .DB_1V8_SEL1(o[11]), .DB_1V8_SEL2(o[12]),
    .DAC_1V8_BIAS_SCLK(o[13]), .DAC_1V8_BIAS_SDIN(o[14]), .DAC_1V8_BIAS_CLRn(o[15]), .DAC_1V8_BIAS_SYNCn(o[16]),
    .DAC_1V8_BIAS_S0(o[17]), .DAC_1V8_BIAS_S1(o[18]), .DAC_1V8_BIAS_S2(o[19]), .DAC_1V8_BIAS_SWEN(o[20]),
    .TWOMHZ_1V8_PWR_SYNC(o[21])
  );

  integer bad_off = 0, bad_on = 0, n_off = 0, n_on = 0;
  task automatic apply(input [N-1:0] v);
    d = v; #1;
    if (en) begin n_on++;  if (o !== d) bad_on++; end
    else    begin n_off++; if (o !== {N{1'bz}}) bad_off++; end
  endtask

  initial begin
    for (int pass = 0; pass < 2; pass++) begin
      en = pass; #1;
      for (int i = 0; i < 1000; i++) apply({$urandom, $urandom});
      for (int k = 0; k < N; k++) begin apply(1 << k); apply(~(1 << k)); end
    end
    $display("RESULT en=0: %0d patterns, %0d with an output not high-impedance", n_off, bad_off);
    $display("RESULT en=1: %0d patterns, %0d with an output different from its input", n_on, bad_on);
    if (bad_off == 0 && bad_on == 0 && n_off > 0 && n_on > 0) $display("PASS"); else $display("FAIL");
    $finish;
  end
endmodule
