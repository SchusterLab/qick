`timescale 1ps/1ps
// Self-checking bench for mmcm_relock with the vendor MMCME4_ADV simulation model,
// configured like clk_core in the ZCU216 tProc v2 designs (clk_wiz: input clk_dac2 at
// 430.08 MHz, DIVCLK 2, M 5.625, O0 5.625 -> 215.04 MHz). clk is a free-running
// 100 MHz clock (pl_clk0). WAIT_LOG2 is 12 here (41 us) to keep the run short.
// +define+UPSTREAM: the MMCM reset is rst_i only, as in the upstream block designs.
//
// Scenarios, each from a fresh lock:
//   steady   no input change for 600 us: LOCKED stays high, no extra reset pulse,
//            clk_out1 at 215 MHz.
//   same     input stops for 20 us (a tile restart), returns at the same rate:
//            LOCKED must be back within 300 us.
//   slower   the same, input returns at 0.75x (322.56 MHz): LOCKED back within
//            300 us and clk_out1 at 0.75x (161 MHz).
// Output: one RESULT line per scenario, then PASS or FAIL.
module tb;
  real half = 1162.6;              // 430.08 MHz
  reg  clkin = 0, run = 1;
  always begin #(half); if (run) clkin = ~clkin; end
  reg  pclk = 0;
  always #5000 pclk = ~pclk;       // 100 MHz

  reg  rst_i = 1;
  wire rst_mmcm, clkfb, clkout, locked;
`ifdef UPSTREAM
  assign rst_mmcm = rst_i;
`else
  mmcm_relock #(.WAIT_LOG2(12)) DUT (.clk(pclk), .rst_i(rst_i), .locked(locked), .rst_o(rst_mmcm));
`endif

  MMCME4_ADV #(
    .BANDWIDTH("OPTIMIZED"), .CLKIN1_PERIOD(2.325), .DIVCLK_DIVIDE(2),
    .CLKFBOUT_MULT_F(5.625), .CLKOUT0_DIVIDE_F(5.625), .COMPENSATION("AUTO")
  ) mmcm (
    .CLKIN1(clkin), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(clkfb), .CLKFBOUT(clkfb),
    .CLKOUT0(clkout), .LOCKED(locked), .RST(rst_mmcm), .PWRDWN(1'b0),
    .DADDR(7'd0), .DCLK(1'b0), .DEN(1'b0), .DI(16'd0), .DWE(1'b0),
    .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0), .CDDCREQ(1'b0)
  );

  integer n_out = 0, n_rst = 0;
  reg rst_q = 0;
  always @(posedge clkout) n_out++;
  always @(posedge pclk) begin rst_q <= rst_mmcm; if (rst_mmcm && !rst_q && !rst_i) n_rst++; end

  integer n_bad = 0;
  task automatic check(input string name, input bit ok, input integer f_exp);
    integer f;
    n_out = 0; #1000000; f = n_out;            // clk_out1 edges in 1 us = MHz
    ok = ok && locked && (f >= f_exp - 1) && (f <= f_exp + 1);
    $display("RESULT %-7s LOCKED=%0d clk_out1=%0d MHz (expect %0d) extra MMCM resets=%0d -> %s",
             name, locked, f, f_exp, n_rst, ok ? "ok" : "FAIL");
    if (!ok) n_bad++;
  endtask

  task automatic fresh_lock();
    half = 1162.6; run = 1;
    rst_i = 1; #200000; rst_i = 0;
    wait (locked); #10000000;
    n_rst = 0;
  endtask

  initial begin
    fresh_lock();
    #600000000;
    check("steady", n_rst == 0, 215);

    fresh_lock();
    run = 0; #20000000; run = 1;               // input stopped for 20 us
    #300000000;
    check("same", 1, 215);

    fresh_lock();
    run = 0; #20000000; half = 1162.6 * 4.0 / 3.0; run = 1;
    #300000000;
    check("slower", 1, 161);

    if (n_bad == 0) $display("PASS: all 3 scenarios");
    else            $display("FAIL: %0d of 3 scenarios", n_bad);
    $finish;
  end
endmodule
