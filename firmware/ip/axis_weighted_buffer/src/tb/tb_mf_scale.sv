`timescale 1ns/1ps
// Bench for the output scaling of axis_weighted_buffer's matched filter (matched_filter.vhd,
// with its data_writer.vhd, fifo/bram_dp.vhd and synchronizer_n.vhd; dsp_macro_0 is either the
// behavioural stand-in tb/dsp_macro_0_model.vhd or Vivado's simulation model of the core).
//
// Part T (trace): random weights at every address, random input with continuous and then
//   strobed valid, a trigger every 37 clocks (window 20). trigger_o, dout_valid_o and dout_o
//   are written to trace_t.txt every clock, so that run_mf_scale.sh can show that the default
//   build is bit-identical to an older matched_filter.vhd.
// Part C (check): for each of several weights w (loaded at every address), 3000 input samples
//   (random, plus full-scale corners), and every output sample is compared with
//     {q(Ahi*Ehi - Alo*Elo), q(Ahi*Elo + Alo*Ehi)} of the input 9 clocks earlier,
//   where A = input {upper, lower}, E = weight {upper, lower}, and
//     q(v) = saturate16(floor((v + R) / 2^S)), S = 15 if FULL_SCALE else 16,
//                                              R = 2^(S-1) if ROUND else 0.
//   The default build (ROUND = FULL_SCALE = 0) forms v in 32 bits, which wraps in one corner
//   (input and weight both -32768 in both halves: v = 2^31); it is checked as such and the
//   wrapped samples are counted. The mean error against the exact value v / 2^S is printed
//   over the samples that are not saturated (-0.5 LSB when truncating).
//
// Defines: UPSTREAM (instantiate without the ROUND/FULL_SCALE generics, for an older
// matched_filter.vhd; checked as ROUND = FULL_SCALE = 0). Parameters MF_ROUND, MF_FULL_SCALE.
module tb;
  parameter integer MF_ROUND = 0, MF_FULL_SCALE = 0;
  localparam integer S = MF_FULL_SCALE ? 15 : 16;
  localparam longint R = MF_ROUND ? (64'sd1 <<< (S-1)) : 0;

  reg clk = 0; always #1.628 clk = ~clk;
  reg rstn = 0;
  integer cyc = 0; always @(posedge clk) cyc <= cyc + 1;

  reg  [31:0] din = 0;
  reg         din_valid = 1;
  reg         trig = 0;
  reg         we_reg = 0, s_tvalid = 0;
  reg  [31:0] s_tdata = 0;
  wire        s_tready, trig_o, dvalid;
  wire [31:0] dout;

`ifdef UPSTREAM
  matched_filter #(.B(16), .N(6)) dut
`else
  matched_filter #(.B(16), .N(6), .ROUND(MF_ROUND), .FULL_SCALE(MF_FULL_SCALE)) dut
`endif
    (.clk(clk), .write_rstn(rstn), .write_clk(clk), .trigger_i(trig), .trigger_o(trig_o),
     .s_axis_tready(s_tready), .s_axis_tdata(s_tdata), .s_axis_tvalid(s_tvalid),
     .din_valid_i(din_valid), .din_i(din), .dout_o(dout), .dout_valid_o(dvalid),
     .LEN_REG(32'd20), .DW_ADDR_REG(32'd0), .WE_REG(we_reg));

  // Input history (index 0 = the sample presented in the current clock).
  reg [31:0] hist [0:15];
  integer h;
  always @(posedge clk) begin
    for (h = 15; h > 0; h = h - 1) hist[h] <= hist[h-1];
    hist[0] <= din;
  end

  function automatic longint q(input longint v);
    longint t;
    begin
      t = (v + R) >>> S;
      if (t > 32767) t = 32767;
      if (t < -32768) t = -32768;
      q = t;
    end
  endfunction

  // Load the same 32-bit weight (or random ones) into all 64 addresses.
  task load_weights(input [31:0] w, input integer rnd);
    integer k;
    begin
      @(negedge clk); we_reg = 1;
      repeat (10) @(negedge clk);
      for (k = 0; k < 64; k = k + 1) begin
        s_tvalid = 1; s_tdata = rnd ? $random : w; @(negedge clk);
      end
      s_tvalid = 0;
      repeat (10) @(negedge clk); we_reg = 0;
      repeat (10) @(negedge clk);
    end
  endtask

  integer ft, i, nchk, nerr = 0, nerr_w, iw, nwrap, nexact;
  real e_hi, e_lo;
  reg [31:0] W;
  reg signed [15:0] ahi, alo, ehi, elo;
  longint vii, vqq, xhi, xlo;
  reg [31:0] wlist [0:7];
  reg checking = 0;

  always @(negedge clk) if (checking) begin
    ahi = hist[8][31:16]; alo = hist[8][15:0];  // the sample 9 clocks before this output
    ehi = W[31:16]; elo = W[15:0];
    vii = longint'(ahi) * ehi - longint'(alo) * elo;
    vqq = longint'(ahi) * elo + longint'(alo) * ehi;
    if (MF_ROUND == 0 && MF_FULL_SCALE == 0) begin
      if (vii != longint'(int'(vii)) || vqq != longint'(int'(vqq))) nwrap = nwrap + 1;
      xhi = q(longint'(int'(vii))); xlo = q(longint'(int'(vqq)));
    end else begin
      xhi = q(vii); xlo = q(vqq);
    end
    nchk = nchk + 1;
    if ($signed(dout[31:16]) != xhi || $signed(dout[15:0]) != xlo) begin
      if (nerr_w < 5) $display("ERROR w=%h x=%h: got %h, expected %h", W, hist[8], dout, {xhi[15:0], xlo[15:0]});
      nerr_w = nerr_w + 1;
    end
    if (vii / (2.0 ** S) < 32767.0 && vii / (2.0 ** S) > -32768.0 &&
        vqq / (2.0 ** S) < 32767.0 && vqq / (2.0 ** S) > -32768.0) begin
      e_hi = e_hi + ($signed(dout[31:16]) - vii / (2.0 ** S));
      e_lo = e_lo + ($signed(dout[15:0])  - vqq / (2.0 ** S));
      nexact = nexact + 1;
    end
  end

  initial begin
    wlist[0] = {16'sd32767, 16'sd0};      wlist[1] = {16'sd0, 16'sd32767};
    wlist[2] = {-16'sd32768, 16'sd0};     wlist[3] = {-16'sd32768, -16'sd32768};
    wlist[4] = {16'sd32767, 16'sd32767};  wlist[5] = {16'sd12345, -16'sd23456};
    wlist[6] = {16'sd1, 16'sd0};          wlist[7] = {16'sd0, 16'sd32766};
    for (h = 0; h < 16; h = h + 1) hist[h] = 0;
    repeat (20) @(negedge clk); rstn = 1;
    repeat (20) @(negedge clk);

    // Part T.
    load_weights(0, 1);
    ft = $fopen("trace_t.txt", "w");
    for (i = 0; i < 4000; i = i + 1) begin
      din = $random;
      din_valid = (i < 2000) ? 1'b1 : $random;
      trig = (i % 37 == 5);
      @(negedge clk);
      $fdisplay(ft, "%0d trig_o %b valid_o %b dout %h", i, trig_o, dvalid, dout);
    end
    trig = 0; din_valid = 1;
    $fclose(ft);

    // Part C.
    $display("ROUND=%0d FULL_SCALE=%0d (output = bits %0d..%0d of the product, %s)", MF_ROUND, MF_FULL_SCALE,
             S + 15, S, MF_ROUND ? "rounded" : "truncated");
    for (iw = 0; iw < 8; iw = iw + 1) begin
      W = wlist[iw];
      load_weights(W, 0);
      repeat (12) @(negedge clk);
      nchk = 0; nerr_w = 0; e_hi = 0; e_lo = 0; nwrap = 0; nexact = 0;
      checking = 1;
      for (i = 0; i < 3000; i = i + 1) begin
        case (i % 50)
          0: din = {-16'sd32768, -16'sd32768};
          1: din = {16'sd32767, 16'sd32767};
          2: din = {-16'sd32768, 16'sd32767};
          3: din = {16'sd32767, -16'sd32768};
          default: din = $random;
        endcase
        @(negedge clk);
      end
      checking = 0;
      $display("CHECK w = (upper %0d, lower %0d): %0d of %0d samples as specified%s; mean error upper %0.3f LSB, lower %0.3f LSB (%0d samples not saturated)",
               $signed(W[31:16]), $signed(W[15:0]), nchk - nerr_w, nchk,
               nwrap ? $sformatf(" (%0d of them wrapped in 32 bits)", nwrap) : "",
               e_hi / nexact, e_lo / nexact, nexact);
      nerr = nerr + nerr_w;
    end
    $display("RESULT errors=%0d", nerr);
    if (nerr == 0) $display("PASS"); else $display("FAIL");
    $finish;
  end
endmodule
