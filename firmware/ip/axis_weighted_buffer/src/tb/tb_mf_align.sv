`timescale 1ns/1ps
// Bench for the window and weight alignment of axis_weighted_buffer. Weighted path as wired in
// its avg_buffer.v: synchronizer_n -> matched_filter -> buffer.sv; plain path as in
// axis_avg_buffer's avg_buffer.v: synchronizer_n -> buffer.sv (the two IPs' buffer.sv have the
// same logic; this IP's copy is used for both). dsp_macro_0: the behavioural stand-in
// tb/dsp_macro_0_model.vhd or Vivado's model of the core.
//
// Part W (window start): input sample n has upper = 4n+2, lower = 0; every weight is
//   (upper 32767, lower 0), so the weighted buffer stores 2n in its upper half and the sample
//   number is recoverable. Same trigger into both paths, several trigger times; the first stored
//   sample of each is compared (aligned: equal).
// Part K (weight index): constant input (upper 16384, lower 0); weight k is (upper 0,
//   lower 256*(k+1)), so a stored sample's lower half is 64*(k+1) and tells which weight
//   multiplied it (aligned: the j-th stored sample used weight j). Continuous valid, and valid
//   every other clock.
// Part T (trace): random weights, random input, continuous then strobed valid, a trigger every
//   37 clocks; trigger_o, dout_valid_o and dout_o of the matched filter every clock to
//   trace_t.txt, so run_mf_align.sh can show that ALIGN = 0 is bit-identical to an older
//   matched_filter.vhd.
//
// Define UPSTREAM to instantiate matched_filter without the ALIGN generic. Parameter MF_ALIGN.
module tb;
  parameter integer MF_ALIGN = 0;
  localparam integer B = 16, NW = 6, NB = 8, L = 8;

  reg clk = 0; always #1.628 clk = ~clk;
  reg rstn = 0;

  reg  [31:0] din = 0;
  reg         din_valid = 1;
  reg         trig = 0;
  reg         we_reg = 0, s_tvalid = 0;
  reg  [31:0] s_tdata = 0;
  wire        s_tready;

  // weighted path
  wire trig_w_sync, trig_w_comp, fvalid; wire [31:0] fdata;
  synchronizer_n #(.N(2)) sync_w (.rstn(rstn), .clk(clk), .data_in(trig), .data_out(trig_w_sync));
`ifdef UPSTREAM
  matched_filter #(.B(B), .N(NW)) mf
`else
  matched_filter #(.B(B), .N(NW), .ALIGN(MF_ALIGN)) mf
`endif
    (.clk(clk), .write_rstn(rstn), .write_clk(clk),
     .trigger_i(trig_w_sync), .trigger_o(trig_w_comp),
     .s_axis_tready(s_tready), .s_axis_tdata(s_tdata), .s_axis_tvalid(s_tvalid),
     .din_valid_i(din_valid), .din_i(din), .dout_o(fdata), .dout_valid_o(fvalid),
     .LEN_REG(L), .DW_ADDR_REG(32'd0), .WE_REG(we_reg));
  wire wwe; wire [NB-1:0] waddr; wire [31:0] wdi;
  buffer #(.N(NB), .B(B)) buf_w (.rstn(rstn), .clk(clk), .trigger_i(trig_w_comp), .din_valid_i(fvalid),
     .din_i(fdata), .mem_we_o(wwe), .mem_addr_o(waddr), .mem_di_o(wdi),
     .START_REG(1'b1), .ADDR_REG({NB{1'b0}}), .LEN_REG(L[NB-1:0]));

  // plain path
  wire trig_p_sync;
  synchronizer_n #(.N(2)) sync_p (.rstn(rstn), .clk(clk), .data_in(trig), .data_out(trig_p_sync));
  wire pwe; wire [NB-1:0] paddr; wire [31:0] pdi;
  buffer #(.N(NB), .B(B)) buf_p (.rstn(rstn), .clk(clk), .trigger_i(trig_p_sync), .din_valid_i(din_valid),
     .din_i(din), .mem_we_o(pwe), .mem_addr_o(paddr), .mem_di_o(pdi),
     .START_REG(1'b1), .ADDR_REG({NB{1'b0}}), .LEN_REG(L[NB-1:0]));

  // stored samples of the current window
  integer nw, np;
  reg [31:0] wst [0:L-1];
  reg [31:0] pst [0:L-1];
  always @(posedge clk) if (rstn) begin
    if (wwe) begin if (nw < L) wst[nw] = wdi; nw = nw + 1; end
    if (pwe) begin if (np < L) pst[np] = pdi; np = np + 1; end
  end

  task load_weights(input integer kind);   // 0: all (32767, 0); 1: (0, 256*(k+1)); 2: random
    integer k;
    begin
      @(negedge clk); we_reg = 1;
      repeat (10) @(negedge clk);
      for (k = 0; k < 64; k = k + 1) begin
        s_tvalid = 1;
        s_tdata = (kind == 0) ? {16'sd32767, 16'sd0} : (kind == 1) ? {16'd0, 16'(256*(k+1))} : $random;
        @(negedge clk);
      end
      s_tvalid = 0;
      repeat (10) @(negedge clk); we_reg = 0;
      repeat (10) @(negedge clk);
    end
  endtask

  integer n = 0;          // sample number of the input presented in this clock
  integer i, k, j, ft, nerr = 0, first_w, first_p, kmode, ok;
  integer strobe = 0;
  always @(negedge clk) begin
    if (kmode == 0) din = {16'(4*n+2), 16'd0};
    else if (kmode == 1) din = {16'd16384, 16'd0};
    din_valid = strobe ? n[0] : 1'b1;
    n = n + 1;
  end

  task window(input integer gap);
    begin
      nw = 0; np = 0;
      repeat (gap) @(negedge clk);
      trig = 1; repeat (4) @(negedge clk); trig = 0;
      repeat (60) @(negedge clk);
    end
  endtask

  initial begin
    kmode = 0;
    repeat (20) @(negedge clk); rstn = 1;
    repeat (20) @(negedge clk);

    // Part W.
    load_weights(0);
    for (i = 0; i < 6; i = i + 1) begin
      window(i + 3);
      first_p = (pst[0][31:16] - 2) / 4;
      first_w = $signed(wst[0][31:16]) / 2;
      ok = (nw == L && np == L && first_w == first_p);
      if (!ok) nerr = nerr + 1;
      $display("W window %0d: plain buffer first sample %0d, weighted buffer first sample %0d, weighted - plain = %0d %s",
               i, first_p, first_w, first_w - first_p, ok ? "" : "(not aligned)");
    end

    // Part K.
    kmode = 1;
    load_weights(1);
    for (j = 0; j < 2; j = j + 1) begin
      strobe = j;
      for (i = 0; i < 3; i = i + 1) begin
        window(i + 5);
        ok = (nw == L);
        $write("K %s valid, window %0d: weight index of stored samples:", strobe ? "strobed" : "continuous", i);
        for (k = 0; k < L; k = k + 1) begin
          $write(" %0d", $signed(wst[k][15:0]) / 64 - 1);
          if ($signed(wst[k][15:0]) != 64 * (k + 1)) ok = 0;
        end
        $display(" %s", ok ? "" : "(not aligned)");
        if (!ok) nerr = nerr + 1;
      end
    end
    strobe = 0;

    // Part T.
    kmode = 2;
    load_weights(2);
    ft = $fopen("trace_t.txt", "w");
    for (i = 0; i < 4000; i = i + 1) begin
      @(negedge clk);
      din = $random;
      if (i >= 2000) din_valid = $random;
      trig = (i % 37 < 3);
      $fdisplay(ft, "%0d trig_o %b valid_o %b dout %h", i, trig_w_comp, fvalid, fdata);
    end
    $fclose(ft);

    $display("RESULT not_aligned=%0d", nerr);
    if (nerr == 0) $display("PASS"); else $display("FAIL");
    $finish;
  end
endmodule
