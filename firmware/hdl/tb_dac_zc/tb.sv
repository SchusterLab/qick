`timescale 1ps/1ps
// Full stage (dac_zc_full, feat/dac-zc-stage) and minimal stage (dac_zc, this branch) side by side on the same
// input, seeds and register writes; every output word of all four channels is compared on every clock.
// Phases: bypass after reset; dither on with k = 0..15 (12 is the most), gate on and off; dither bit off with k
// set; reseed on UPDATE mid-stream (new seed, same seed); fields the minimal stage ignores, written with junk to
// it only. Also checks the minimal stage's ID, INFO (feature mask) and read-back.
module tb;
  localparam int L = 16;
  reg aclk = 0, pclk = 0, rstn = 0;
  always #835 aclk = ~aclk;          // ~599 MHz
  always #5000 pclk = ~pclk;         // 100 MHz
  // shared AXI handshake, separate write data
  reg [15:0] awaddr = 0, araddr = 0; reg awvalid = 0, wvalid = 0, arvalid = 0;
  reg [31:0] wdf = 0, wdm = 0;
  wire awr_f, wr_f, bv_f, arr_f, rv_f, awr_m, wr_m, bv_m, arr_m, rv_m;
  wire [31:0] rd_f, rd_m;
  reg [16*L-1:0] din [4]; reg [3:0] vin = 0;
  wire [16*L-1:0] of [4], om [4]; wire [3:0] ovf, ovm, rdyf, rdym;
  dac_zc_full #(.LANES(L), .TILE(0)) F (
    .s_axi_aclk(pclk), .s_axi_aresetn(rstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid),
    .s_axi_awready(awr_f), .s_axi_wdata(wdf), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wr_f),
    .s_axi_bresp(), .s_axi_bvalid(bv_f), .s_axi_bready(1'b1), .s_axi_araddr(araddr), .s_axi_arprot(3'd0),
    .s_axi_arvalid(arvalid), .s_axi_arready(arr_f), .s_axi_rdata(rd_f), .s_axi_rresp(), .s_axi_rvalid(rv_f), .s_axi_rready(1'b1),
    .aclk(aclk), .aresetn(rstn),
    .s0_axis_tdata(din[0]), .s0_axis_tvalid(vin[0]), .s0_axis_tready(rdyf[0]),
    .s1_axis_tdata(din[1]), .s1_axis_tvalid(vin[1]), .s1_axis_tready(rdyf[1]),
    .s2_axis_tdata(din[2]), .s2_axis_tvalid(vin[2]), .s2_axis_tready(rdyf[2]),
    .s3_axis_tdata(din[3]), .s3_axis_tvalid(vin[3]), .s3_axis_tready(rdyf[3]),
    .m0_axis_tdata(of[0]), .m0_axis_tvalid(ovf[0]), .m0_axis_tready(1'b1),
    .m1_axis_tdata(of[1]), .m1_axis_tvalid(ovf[1]), .m1_axis_tready(1'b1),
    .m2_axis_tdata(of[2]), .m2_axis_tvalid(ovf[2]), .m2_axis_tready(1'b1),
    .m3_axis_tdata(of[3]), .m3_axis_tvalid(ovf[3]), .m3_axis_tready(1'b1));
  dac_zc #(.LANES(L), .TILE(0)) M (
    .s_axi_aclk(pclk), .s_axi_aresetn(rstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid),
    .s_axi_awready(awr_m), .s_axi_wdata(wdm), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wr_m),
    .s_axi_bresp(), .s_axi_bvalid(bv_m), .s_axi_bready(1'b1), .s_axi_araddr(araddr), .s_axi_arprot(3'd0),
    .s_axi_arvalid(arvalid), .s_axi_arready(arr_m), .s_axi_rdata(rd_m), .s_axi_rresp(), .s_axi_rvalid(rv_m), .s_axi_rready(1'b1),
    .aclk(aclk), .aresetn(rstn),
    .s0_axis_tdata(din[0]), .s0_axis_tvalid(vin[0]), .s0_axis_tready(rdym[0]),
    .s1_axis_tdata(din[1]), .s1_axis_tvalid(vin[1]), .s1_axis_tready(rdym[1]),
    .s2_axis_tdata(din[2]), .s2_axis_tvalid(vin[2]), .s2_axis_tready(rdym[2]),
    .s3_axis_tdata(din[3]), .s3_axis_tvalid(vin[3]), .s3_axis_tready(rdym[3]),
    .m0_axis_tdata(om[0]), .m0_axis_tvalid(ovm[0]), .m0_axis_tready(1'b1),
    .m1_axis_tdata(om[1]), .m1_axis_tvalid(ovm[1]), .m1_axis_tready(1'b1),
    .m2_axis_tdata(om[2]), .m2_axis_tvalid(ovm[2]), .m2_axis_tready(1'b1),
    .m3_axis_tdata(om[3]), .m3_axis_tvalid(ovm[3]), .m3_axis_tready(1'b1));

  // stimulus: random samples (a few at full scale, to exercise saturation) and pulses on tvalid
  int seed = 12345; int pcnt [4];
  always @(posedge aclk) begin
    for (int c = 0; c < 4; c++) begin
      for (int j = 0; j < L; j++) begin
        int r; r = $urandom(seed) % 16;
        din[c][16*j +: 16] <= (r == 0) ? 16'h7fff : (r == 1) ? 16'h8000 : (r == 2) ? 16'h7ff0 : (r == 3) ? 16'h8010 : $urandom(seed);
      end
      if (pcnt[c] == 0) begin vin[c] <= ~vin[c]; pcnt[c] <= 1 + $urandom(seed) % 40; end else pcnt[c] <= pcnt[c] - 1;
    end
  end
  // comparison
  longint ncmp = 0, nbad = 0, nnz = 0; string phase = "reset";
  always @(posedge aclk) if (rstn) begin
    for (int c = 0; c < 4; c++) begin
      ncmp++;
      if (of[c] !== om[c] || ovf[c] !== ovm[c] || rdyf[c] !== rdym[c]) begin
        nbad++; if (nbad <= 5) $display("MISMATCH phase=%s ch=%0d t=%0t", phase, c, $time);
      end
    end
  end
  // handshakes must match too
  always @(posedge pclk) if (rstn && {awr_f, wr_f, bv_f, arr_f, rv_f} !== {awr_m, wr_m, bv_m, arr_m, rv_m})
    begin nbad++; $display("AXI HANDSHAKE MISMATCH t=%0t", $time); end

  task automatic wr(input [15:0] a, input [31:0] df, input [31:0] dm);
    @(posedge pclk); #1; awaddr = a; wdf = df; wdm = dm; awvalid = 1; wvalid = 1;
    do @(posedge pclk); while (!(awr_f || wr_f)); #1; awvalid = 0; wvalid = 0;
    do @(posedge pclk); while (!bv_f);
  endtask
  task automatic rd(input [15:0] a, output [31:0] df, output [31:0] dm);
    @(posedge pclk); #1; araddr = a; arvalid = 1;
    do @(posedge pclk); while (!arr_f);   // rdata and rvalid are set with arready (rvalid drops a clock later)
    df = rd_f; dm = rd_m; #1; arvalid = 0;
  endtask
  // one channel's registers, then UPDATE; the minimal stage may get junk in the fields it does not have
  task automatic cfg(input int c, input [31:0] ctrl, input [31:0] sd, input bit junk);
    bit [31:0] jctrl; jctrl = junk ? (ctrl | ($urandom(seed) & 32'hFFFF_F0F9)) : ctrl;
    wr(16'h20*c + 16'h00, ctrl, jctrl);
    wr(16'h20*c + 16'h04, 0, junk ? $urandom(seed) : 0);
    wr(16'h20*c + 16'h08, 0, junk ? $urandom(seed) : 0);
    wr(16'h20*c + 16'h0C, 0, junk ? $urandom(seed) : 0);
    wr(16'h20*c + 16'h10, 0, junk ? $urandom(seed) : 0);
    wr(16'h20*c + 16'h14, sd, sd);
    wr(16'h20*c + 16'h18, 0, 0);
  endtask
  task automatic run(input string p, input int n);
    longint b0, c0; b0 = nbad; c0 = ncmp; phase = p;
    repeat (n) @(posedge aclk);
    $display("PHASE %-34s words compared %0d mismatches %0d", p, ncmp - c0, nbad - b0);
  endtask
  // how many output words differ from the input delayed (dither is really on)
  reg [16*L-1:0] dly [4][0:6];
  always @(posedge aclk) for (int c = 0; c < 4; c++) begin
    dly[c][0] <= din[c]; for (int i = 1; i <= 6; i++) dly[c][i] <= dly[c][i-1];
    if (rstn && om[c] !== dly[c][5]) nnz++;
  end
  initial begin
    bit [31:0] a, b; longint z0;
    for (int c = 0; c < 4; c++) begin din[c] = 0; pcnt[c] = 3 + c; end
    #200000; rstn = 1;
    run("bypass after reset", 2000);
    z0 = nnz; run("bypass, changed words (expect 0)", 1); $display("CHANGED %0d", nnz - z0);
    for (int k = 0; k <= 15; k++) for (int g = 0; g <= 1; g++) begin
      for (int c = 0; c < 4; c++) cfg(c, (1 << 1) | (g << 2) | (k << 8), $urandom(seed), 0);
      z0 = nnz; run($sformatf("dither k=%0d gate=%0d", k, g), 600);
      $display("   output words changed by dither: %0d", nnz - z0);
    end
    for (int c = 0; c < 4; c++) cfg(c, (9 << 8) | (1 << 2), 32'hDEADBEEF, 0);
    run("dither bit off, k=9", 600);
    for (int c = 0; c < 4; c++) cfg(c, (1 << 1) | (1 << 2) | (9 << 8), 32'h00000000, 0);
    run("k=9 gate seed 0", 400);
    for (int r = 0; r < 4; r++) begin
      wr(16'h14, r[0] ? 32'h12345678 : 32'h0, r[0] ? 32'h12345678 : 32'h0); wr(16'h18, 0, 0);
      run($sformatf("reseed on UPDATE #%0d (ch0)", r), 300 + 37*r);
    end
    for (int k = 0; k <= 13; k += 3) begin
      for (int c = 0; c < 4; c++) cfg(c, (1 << 1) | ((k & 1) << 2) | (k << 8), $urandom(seed), 1);
      run($sformatf("junk in ignored fields, k=%0d", k), 600);
    end
    for (int c = 0; c < 4; c++) cfg(c, 0, 0, 1);
    run("junk in ignored fields, dither off", 600);
    // read-back of the minimal stage
    rd(16'h100, a, b); $display("ID full %08h minimal %08h", a, b); if (a !== b) nbad++;
    rd(16'h104, a, b); $display("INFO full %08h minimal %08h", a, b); if (b !== {8'h07, a[23:0]} || a[31:24] !== 0) nbad++;
    wr(16'h20, 32'hFFFF_FFFF, 32'hFFFF_FFFF); rd(16'h20, a, b); $display("CTRL read-back after 0xFFFFFFFF: full %08h minimal %08h", a, b); if (b !== 32'h00000F06) nbad++;
    wr(16'h24, 32'h1234, 32'h1234); rd(16'h24, a, b); $display("OFFSET read-back: full %08h minimal %08h", a, b); if (b !== 0) nbad++;
    $display("TOTAL words compared %0d, mismatches %0d", ncmp, nbad);
    if (nbad == 0) $display("RESULT PASS"); else $display("RESULT FAIL");
    $finish;
  end
endmodule
