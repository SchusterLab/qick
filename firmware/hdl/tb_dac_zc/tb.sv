`timescale 1ps/1ps
// Three stages side by side on the same input, seeds and register writes; every output word of all four channels is
// compared on every clock:
//   F  dac_zc_full  the full stage (feat/dac-zc-stage)
//   M  dac_zc       the minimal stage (this branch)
//   O  dac_zc_old   the minimal stage before the dither fix (odd-only RPDF dither 2u - (D-1))
// and a reference model of the minimal stage written here from the specification: per-lane xorshift32 seeded as
// documented, dither 2u + b - D (u = state[k-1:0], b = state[31], D = 2^k), the 6-register pipeline, the gate and
// the saturation. The model also predicts O (dither 2u - (D-1) from the same state), so the generators and the
// seeding are shown unchanged by the fix.
// Checks: M == model and O == old-dither model on every word; F == M on every word; M == O wherever the dither is
// off (bypass, k = 0, dither bit off, outside pulses with the gate on).
// Phases: bypass after reset; dither on with k = 0..15 (12 is the most), gate on and off; dither bit off with k set;
// reseed on UPDATE mid-stream (new seed, same seed); fields the minimal stage ignores, written with junk to it only.
// Also checks the minimal stage's ID, INFO (feature mask) and read-back.
// Dither statistics from M's output (samples with the dither on and |x| < 28672, where nothing saturates):
//   value set: d = y - x within [-D, D-1]; for k <= 6 both ends reached; for k <= 3 every integer of [-D, D-1] seen,
//              each within 15 % of its uniform share, and mean within 0.1 of -1/2
//   parity:    mean of the 14-bit quantisation error Q(y) - y, separately for even and odd x, for truncation
//              (expect -1.5 for both), round half up (+0.5) and, k >= 2, round half even (0); within 0.1. With the
//              odd-only dither (O, printed for comparison) truncation gives -2 for even x and -1 for odd x.
//   for k <= 3 also the mean of Q(y) - x per parity under truncation: -2 for both (the constant offset).
// $random(seed) advances seed (an inout); $urandom(seed) would reseed with the same value on every call and return
// one constant (which the first version of this bench did, so its input was a single repeated value).
`define RND $unsigned($random(seed))
module tb;
  localparam int L = 16;
  reg aclk = 0, pclk = 0, rstn = 0;
  always #835 aclk = ~aclk;          // ~599 MHz
  always #5000 pclk = ~pclk;         // 100 MHz
  // shared AXI handshake, separate write data (F gets wdf, M and O get wdm)
  reg [15:0] awaddr = 0, araddr = 0; reg awvalid = 0, wvalid = 0, arvalid = 0;
  reg [31:0] wdf = 0, wdm = 0;
  wire awr_f, wr_f, bv_f, arr_f, rv_f, awr_m, wr_m, bv_m, arr_m, rv_m, awr_o, wr_o, bv_o, arr_o, rv_o;
  wire [31:0] rd_f, rd_m, rd_o;
  reg [16*L-1:0] din [4]; reg [3:0] vin = 0;
  wire [16*L-1:0] of [4], om [4], oo [4]; wire [3:0] ovf, ovm, ovo, rdyf, rdym, rdyo;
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
  dac_zc_old #(.LANES(L), .TILE(0)) O (
    .s_axi_aclk(pclk), .s_axi_aresetn(rstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid),
    .s_axi_awready(awr_o), .s_axi_wdata(wdm), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wr_o),
    .s_axi_bresp(), .s_axi_bvalid(bv_o), .s_axi_bready(1'b1), .s_axi_araddr(araddr), .s_axi_arprot(3'd0),
    .s_axi_arvalid(arvalid), .s_axi_arready(arr_o), .s_axi_rdata(rd_o), .s_axi_rresp(), .s_axi_rvalid(rv_o), .s_axi_rready(1'b1),
    .aclk(aclk), .aresetn(rstn),
    .s0_axis_tdata(din[0]), .s0_axis_tvalid(vin[0]), .s0_axis_tready(rdyo[0]),
    .s1_axis_tdata(din[1]), .s1_axis_tvalid(vin[1]), .s1_axis_tready(rdyo[1]),
    .s2_axis_tdata(din[2]), .s2_axis_tvalid(vin[2]), .s2_axis_tready(rdyo[2]),
    .s3_axis_tdata(din[3]), .s3_axis_tvalid(vin[3]), .s3_axis_tready(rdyo[3]),
    .m0_axis_tdata(oo[0]), .m0_axis_tvalid(ovo[0]), .m0_axis_tready(1'b1),
    .m1_axis_tdata(oo[1]), .m1_axis_tvalid(ovo[1]), .m1_axis_tready(1'b1),
    .m2_axis_tdata(oo[2]), .m2_axis_tvalid(ovo[2]), .m2_axis_tready(1'b1),
    .m3_axis_tdata(oo[3]), .m3_axis_tvalid(ovo[3]), .m3_axis_tready(1'b1));

  // stimulus: random samples (a few at full scale, to exercise saturation) and pulses on tvalid
  int seed = 12345; int pcnt [4];
  always @(posedge aclk) begin
    for (int c = 0; c < 4; c++) begin
      for (int j = 0; j < L; j++) begin
        int r; r = `RND % 16;
        din[c][16*j +: 16] <= (r == 0) ? 16'h7fff : (r == 1) ? 16'h8000 : (r == 2) ? 16'h7ff0 : (r == 3) ? 16'h8010 : `RND;
      end
      if (pcnt[c] == 0) begin vin[c] <= ~vin[c]; pcnt[c] <= 1 + `RND % 40; end else pcnt[c] <= pcnt[c] - 1;
    end
  end

  // ------------------------------------------------------------------ reference model (minimal stage, new and old dither)
  function automatic [31:0] xs32(input [31:0] x);
    bit [31:0] a, b; a = x ^ (x << 13); b = a ^ (a >> 17); return b ^ (b << 5);
  endfunction
  function automatic [31:0] seed_of(input [31:0] s, input int lane, input int ch);
    bit [31:0] t; t = s ^ (32'h9E3779B9 * (lane + 1)) ^ (32'h85EBCA6B * (ch + 1));
    return (t == 32'd0) ? 32'h6A09E667 : t;
  endfunction
  function automatic [15:0] sat16(input int v);
    return (v > 32767) ? 16'h7fff : (v < -32768) ? 16'h8000 : v[15:0];
  endfunction
  // model outputs per channel: predicted words (new, old), dither-on flag and k of the sample (-1 at a k change)
  reg [16*L-1:0] ref_n [4], ref_o [4]; reg [3:0] ref_on; int ref_k [4];
  wire [3:0] m_load;
  wire [31:0] m_ctrl [4], m_seed [4];
  genvar gc;
  generate for (gc = 0; gc < 4; gc++) begin : G_ref
    assign m_load[gc] = M.G_ch[gc].ch_i.load;      // the update pulse after the clock-domain crossing
    assign m_ctrl[gc] = M.sh_ctrl[gc];             // shadow registers (checked by read-back)
    assign m_seed[gc] = M.sh_seed[gc];
    bit en, gate; int k, kd1, kd2, kon2, k3, k4, k5;
    bit [31:0] st [L]; int u [L]; bit b [L]; int dd;
    bit [16*L-1:0] x1; bit v1;
    int x2 [L], dn2 [L], do2 [L]; bit on2;
    int x3 [L], dn3 [L], do3 [L]; bit on3;
    int yn4 [L], yo4 [L]; bit on4;
    bit [16*L-1:0] yn5, yo5; bit on5;
    always @(posedge aclk) begin
      if (!rstn) begin
        en <= 0; gate <= 0; k <= 0;
      end else if (m_load[gc]) begin
        en <= m_ctrl[gc][1]; gate <= m_ctrl[gc][2]; k <= (m_ctrl[gc][11:8] > 12) ? 12 : m_ctrl[gc][11:8];
      end
      for (int j = 0; j < L; j++) begin
        st[j] <= (!rstn || m_load[gc]) ? seed_of(rstn ? m_seed[gc] : 0, j, gc) : xs32(st[j]);
        u[j]  <= st[j] & ((1 << k) - 1);
        b[j]  <= st[j][31];
      end
      dd <= 1 << k; kd1 <= k;
      if (!rstn) begin
        x1 <= 0; v1 <= 0; on2 <= 0; on3 <= 0; on4 <= 0; on5 <= 0; ref_on[gc] <= 0; yn5 <= 0; yo5 <= 0;
        ref_n[gc] <= 0; ref_o[gc] <= 0;
        for (int j = 0; j < L; j++) begin x2[j] <= 0; dn2[j] <= 0; do2[j] <= 0; x3[j] <= 0; dn3[j] <= 0; do3[j] <= 0;
          yn4[j] <= 0; yo4[j] <= 0; end
      end else begin
        x1 <= din[gc]; v1 <= vin[gc];
        on2 <= en & (k != 0) & (~gate | v1); kd2 <= kd1; kon2 <= k;
        for (int j = 0; j < L; j++) begin
          x2[j]  <= $signed(x1[16*j +: 16]);
          dn2[j] <= 2 * u[j] + b[j] - dd;          // the fix: every integer in [-D, D-1]
          do2[j] <= 2 * u[j] - (dd - 1);           // before: odd values in [-(D-1), D-1]
          x3[j]  <= x2[j];
          dn3[j] <= on2 ? dn2[j] : 0;
          do3[j] <= on2 ? do2[j] : 0;
          yn4[j] <= x3[j] + dn3[j];
          yo4[j] <= x3[j] + do3[j];
          yn5[16*j +: 16] <= sat16(yn4[j]);
          yo5[16*j +: 16] <= sat16(yo4[j]);
        end
        on3 <= on2; k3 <= (kd2 == kon2) ? kd2 : -1; on4 <= on3; k4 <= k3; on5 <= on4; k5 <= k4;
        ref_n[gc] <= yn5; ref_o[gc] <= yo5; ref_on[gc] <= on5; ref_k[gc] <= k5;
      end
    end
  end endgenerate

  // ------------------------------------------------------------------ comparison
  longint ncmp = 0, nbad = 0, nnz = 0;
  longint n_fm = 0, n_mref = 0, n_oref = 0, n_bypass_words = 0, n_bypass_bad = 0;
  string phase = "reset";
  always @(posedge aclk) if (rstn) begin
    for (int c = 0; c < 4; c++) begin
      ncmp++;
      if (of[c] !== om[c] || ovf[c] !== ovm[c] || rdyf[c] !== rdym[c]) begin
        n_fm++; nbad++; if (n_fm <= 5) $display("MISMATCH full/minimal phase=%s ch=%0d t=%0t", phase, c, $time);
      end
      if (om[c] !== ref_n[c]) begin
        n_mref++; nbad++; if (n_mref <= 5) $display("MISMATCH minimal/model phase=%s ch=%0d t=%0t", phase, c, $time);
      end
      if (oo[c] !== ref_o[c]) begin
        n_oref++; nbad++; if (n_oref <= 5) $display("MISMATCH old stage/old model phase=%s ch=%0d t=%0t", phase, c, $time);
      end
      if (!ref_on[c]) begin
        n_bypass_words++;
        if (om[c] !== oo[c] || ovm[c] !== ovo[c]) begin
          n_bypass_bad++; nbad++; if (n_bypass_bad <= 5) $display("MISMATCH dither off, new/old stage phase=%s ch=%0d t=%0t", phase, c, $time);
        end
      end
    end
  end
  // handshakes must match too
  always @(posedge pclk) if (rstn && ({awr_f, wr_f, bv_f, arr_f, rv_f} !== {awr_m, wr_m, bv_m, arr_m, rv_m}
                                   || {awr_o, wr_o, bv_o, arr_o, rv_o} !== {awr_m, wr_m, bv_m, arr_m, rv_m}))
    begin nbad++; $display("AXI HANDSHAKE MISMATCH t=%0t", $time); end

  // ------------------------------------------------------------------ dither statistics (from the stages' outputs)
  reg [16*L-1:0] dly [4][0:6];
  longint s_n [13], s_sum [13], s_hist [13][-8:7]; int s_min [13], s_max [13];
  longint q_n [13][2], q_t [13][2], q_u [13][2], q_e [13][2], q_to [13][2], q_xt [13][2];   // [k][parity of x]
  function automatic int qt(input int y); return 4 * $floor(y / 4.0) - y; endfunction                 // truncate
  function automatic int qu(input int y); return 4 * $floor((y + 2) / 4.0) - y; endfunction           // round half up
  function automatic int qe(input int y);                                                              // round half even
    int q, r; q = $floor(y / 4.0); r = y - 4 * q;
    return 4 * (q + ((r > 2) || (r == 2 && (q % 2 != 0)))) - y;
  endfunction
  always @(posedge aclk) for (int c = 0; c < 4; c++) begin
    dly[c][0] <= din[c]; for (int i = 1; i <= 6; i++) dly[c][i] <= dly[c][i-1];
    if (rstn && om[c] !== dly[c][5]) nnz++;
    if (rstn && ref_on[c] && ref_k[c] >= 1) for (int j = 0; j < L; j++) begin
      int x, y, yo, d, k, p; k = ref_k[c];
      x = $signed(dly[c][5][16*j +: 16]); y = $signed(om[c][16*j +: 16]); yo = $signed(oo[c][16*j +: 16]);
      if (x > -28672 && x < 28672) begin
        d = y - x; p = x & 1;
        s_n[k]++; s_sum[k] += d; if (d < s_min[k]) s_min[k] = d; if (d > s_max[k]) s_max[k] = d;
        if (k <= 3) s_hist[k][d]++;
        q_n[k][p]++; q_t[k][p] += qt(y); q_u[k][p] += qu(y); q_e[k][p] += qe(y); q_to[k][p] += qt(yo); q_xt[k][p] += qt(y) + d;
      end
    end
  end
  task automatic stats;
    $display("DITHER STATISTICS (minimal stage output, dither on, |x| < 28672)");
    $display("  k  samples    min    max  mean d | mean Q(y)-y, x even / x odd: trunc        rhu          rhe        | old stage trunc");
    for (int k = 1; k <= 12; k++) begin
      real me, te, to_, ue, uo, ee, eo, ote, oto; int D; bit bad; D = 1 << k; bad = 0;
      if (q_n[k][0] == 0 || q_n[k][1] == 0) begin $display("  k=%0d no samples", k); nbad++; continue; end
      me = real'(s_sum[k]) / s_n[k];
      te = real'(q_t[k][0]) / q_n[k][0]; to_ = real'(q_t[k][1]) / q_n[k][1];
      ue = real'(q_u[k][0]) / q_n[k][0]; uo = real'(q_u[k][1]) / q_n[k][1];
      ee = real'(q_e[k][0]) / q_n[k][0]; eo = real'(q_e[k][1]) / q_n[k][1];
      ote = real'(q_to[k][0]) / q_n[k][0]; oto = real'(q_to[k][1]) / q_n[k][1];
      $display("  %2d %8d %6d %6d %7.3f | %6.3f %6.3f   %6.3f %6.3f   %6.3f %6.3f | %6.3f %6.3f", k, s_n[k], s_min[k], s_max[k], me,
               te, to_, ue, uo, ee, eo, ote, oto);
      if (s_min[k] < -D || s_max[k] > D - 1) bad = 1;
      if (k <= 6 && (s_min[k] != -D || s_max[k] != D - 1)) bad = 1;
      if (te < -1.6 || te > -1.4 || to_ < -1.6 || to_ > -1.4) bad = 1;
      if (ue < 0.4 || ue > 0.6 || uo < 0.4 || uo > 0.6) bad = 1;
      if (k >= 2 && (ee < -0.1 || ee > 0.1 || eo < -0.1 || eo > 0.1)) bad = 1;
      if (k <= 3) begin
        real xe, xo; string h; h = "";
        xe = real'(q_xt[k][0]) / q_n[k][0]; xo = real'(q_xt[k][1]) / q_n[k][1];
        for (int v = -8; v <= 7; v++) begin
          if (v >= -D && v <= D - 1) begin
            real share; share = real'(s_hist[k][v]) * 2 * D / s_n[k];
            h = {h, $sformatf(" %0d:%0d", v, s_hist[k][v])};
            if (share < 0.85 || share > 1.15) bad = 1;
          end else if (s_hist[k][v] != 0) bad = 1;
        end
        $display("      values%s; mean Q(y)-x (trunc) x even %.3f, x odd %.3f", h, xe, xo);
        if (me < -0.6 || me > -0.4 || xe < -2.1 || xe > -1.9 || xo < -2.1 || xo > -1.9) bad = 1;
      end
      if (bad) begin $display("  DITHER CHECK FAILED k=%0d", k); nbad++; end
    end
  endtask

  task automatic wr(input [15:0] a, input [31:0] df, input [31:0] dm);
    @(posedge pclk); #1; awaddr = a; wdf = df; wdm = dm; awvalid = 1; wvalid = 1;
    do @(posedge pclk); while (!(awr_f || wr_f)); #1; awvalid = 0; wvalid = 0;
    do @(posedge pclk); while (!bv_f);
  endtask
  task automatic rd(input [15:0] a, output [31:0] df, output [31:0] dm, output [31:0] dold);
    @(posedge pclk); #1; araddr = a; arvalid = 1;
    do @(posedge pclk); while (!arr_f);   // rdata and rvalid are set with arready (rvalid drops a clock later)
    df = rd_f; dm = rd_m; dold = rd_o; #1; arvalid = 0;
  endtask
  // one channel's registers, then UPDATE; the minimal stages may get junk in the fields they do not have
  task automatic cfg(input int c, input [31:0] ctrl, input [31:0] sd, input bit junk);
    bit [31:0] jctrl; jctrl = junk ? (ctrl | (`RND & 32'hFFFF_F0F9)) : ctrl;
    wr(16'h20*c + 16'h00, ctrl, jctrl);
    wr(16'h20*c + 16'h04, 0, junk ? `RND : 0);
    wr(16'h20*c + 16'h08, 0, junk ? `RND : 0);
    wr(16'h20*c + 16'h0C, 0, junk ? `RND : 0);
    wr(16'h20*c + 16'h10, 0, junk ? `RND : 0);
    wr(16'h20*c + 16'h14, sd, sd);
    wr(16'h20*c + 16'h18, 0, 0);
  endtask
  task automatic run(input string p, input int n);
    longint b0, c0; b0 = nbad; c0 = ncmp; phase = p;
    repeat (n) @(posedge aclk);
    $display("PHASE %-34s words compared %0d mismatches %0d", p, ncmp - c0, nbad - b0);
  endtask
  initial begin
    bit [31:0] a, b, o; longint z0;
    for (int k = 0; k <= 12; k++) begin s_min[k] = 1 << 20; s_max[k] = -(1 << 20); end
    for (int c = 0; c < 4; c++) begin din[c] = 0; pcnt[c] = 3 + c; end
    #200000; rstn = 1;
    run("bypass after reset", 2000);
    z0 = nnz; run("bypass, changed words (expect 0)", 1); $display("CHANGED %0d", nnz - z0);
    for (int k = 0; k <= 15; k++) for (int g = 0; g <= 1; g++) begin
      for (int c = 0; c < 4; c++) cfg(c, (1 << 1) | (g << 2) | (k << 8), `RND, 0);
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
      for (int c = 0; c < 4; c++) cfg(c, (1 << 1) | ((k & 1) << 2) | (k << 8), `RND, 1);
      run($sformatf("junk in ignored fields, k=%0d", k), 600);
    end
    for (int c = 0; c < 4; c++) cfg(c, 0, 0, 1);
    run("junk in ignored fields, dither off", 600);
    // read-back of the minimal stage
    rd(16'h100, a, b, o); $display("ID full %08h minimal %08h", a, b); if (a !== b || o !== b) nbad++;
    rd(16'h104, a, b, o); $display("INFO full %08h minimal %08h", a, b); if (b !== {8'h07, a[23:0]} || a[31:24] !== 0 || o !== b) nbad++;
    wr(16'h20, 32'hFFFF_FFFF, 32'hFFFF_FFFF); rd(16'h20, a, b, o); $display("CTRL read-back after 0xFFFFFFFF: full %08h minimal %08h", a, b); if (b !== 32'h00000F06 || o !== b) nbad++;
    wr(16'h24, 32'h1234, 32'h1234); rd(16'h24, a, b, o); $display("OFFSET read-back: full %08h minimal %08h", a, b); if (b !== 0 || o !== b) nbad++;
    stats();
    $display("COUNTS full/minimal mismatches %0d; minimal/model mismatches %0d; old stage/old-dither model mismatches %0d", n_fm, n_mref, n_oref);
    $display("BYPASS words with the dither off %0d, new/old stage mismatches %0d", n_bypass_words, n_bypass_bad);
    $display("TOTAL words compared %0d, mismatches %0d", ncmp, nbad);
    if (nbad == 0) $display("RESULT PASS"); else $display("RESULT FAIL");
    $finish;
  end
endmodule
