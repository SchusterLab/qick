`timescale 1ps/1ps
// Regression bench, readout chain of the lab image (standard-zc), readout 0:
//   tProc port (emulated) -> axis_tmux (N=4, m1) -> axis_cdcsync_v1 (N=3, B=168, TGL_GAP: the fixed-latency
//   crossing) -> sg_translator (readout) -> axis_dyn_readout_v1 (s0 config, s1 ADC data 8 samples/clk) -> m1
//   -> axis_weighted_buffer v1.3 (accumulated and decimated). DDS and FIR are Xilinx's simulation models.
// Time unit: 1 "ps" = one tick = 1.4905 real ps.  t_clk 430.08 MHz = 1560 ticks, readout 307.2 MHz = 2184 ticks.
// Input: a real tone sampled at 2457.6 MHz, continuous phase across the run (a free-running generator), plus
// +PH0DEG=. For each line "f_MHz freqreg_hex" of freqs.txt (freqs.py: the register the library compiles): NSHOT
// shots of (readout config @CFG_T, trigger @TRIG_T for 10 t_clk), shot period SHOT t_clk, as a library-compiled
// program (config 0.5 us, trigger 2.5 us). The weighted buffer is programmed as the library does with no weights
// declared: weights W<<16 (W = 2**15-2), avg and buf length LEN, start = 3. check.py compares accumulated with
// the decimated samples (I and Q separately) and counts the configuration beats.
module tb;
  parameter integer TGL_GAP = 2;
  parameter integer LEN = 1843;
  parameter integer NSHOT = 2;
  parameter integer ROFF = 13;          // static phase of the readout clock, ticks
  parameter integer AMP = 4000;
  parameter integer CFG_T = 215;        // t_clk ticks into the shot
  parameter integer TRIG_T = 1075;
  parameter integer SHOT = 4301;
  parameter integer USE_BYPASS = 0;     // 1: write the config straight into the readout's s0 (no tmux/cdcsync/translator)
  parameter integer DUMP = 1;           // dump the readout output (m1) to m1.txt
  localparam N_AVG = 13, N_BUF = 14, N_WGT = 13, B = 16;

  reg tclk=0, rclk=0, aclk=0;
  initial forever #780 tclk = ~tclk;
  initial begin #(ROFF); forever #1092 rclk = ~rclk; end
  initial forever #3355 aclk = ~aclk;   // AXI / DMA / read-back, ~100 MHz
  reg rstn = 0;

  // ---------------- tProc side ----------------
  reg wv = 0; reg [167:0] wd = 0;
  reg trigger = 0;
  wire [167:0] mx_d; wire mx_v;
  tmux #(.N(4), .B(168)) r_mux (.aresetn(rstn), .aclk(tclk), .s_axis_tvalid(wv), .s_axis_tdata(wd),
    .m1_axis_tvalid(mx_v), .m1_axis_tdata(mx_d));
  wire [167:0] cdc_d; wire cdc_v;
  cdcsync #(.N(3), .B(168), .TGL_GAP(TGL_GAP)) r_cdc (
    .s_axis_aresetn(rstn), .s_axis_aclk(tclk),
    .s0_axis_tvalid(mx_v), .s0_axis_tdata(mx_d), .s1_axis_tvalid(1'b0), .s1_axis_tdata(168'd0), .s2_axis_tvalid(1'b0), .s2_axis_tdata(168'd0),
    .m_axis_aresetn(rstn), .m_axis_aclk(rclk), .m0_axis_tready(1'b1), .m1_axis_tready(1'b1), .m2_axis_tready(1'b1),
    .m0_axis_tvalid(cdc_v), .m0_axis_tdata(cdc_d));
  wire [87:0] tr_d; wire tr_v;
  sg_translator #(.OUT_TYPE(3)) r_tr (.aresetn(rstn), .aclk(rclk), .s_axis_tdata(cdc_d), .s_axis_tvalid(cdc_v),
    .m_readout_axis_tdata(tr_d), .m_readout_axis_tvalid(tr_v), .m_readout_axis_tready(1'b1));
  reg byp_v = 0; reg [87:0] byp_d = 0;
  wire        cfg_v = USE_BYPASS ? byp_v : tr_v;
  wire [87:0] cfg_d = USE_BYPASS ? byp_d : tr_d;
  integer ncfg = 0;
  always @(posedge rclk) if (cfg_v) begin ncfg = ncfg + 1; $display("CFGBEAT t=%0t d=%h", $time, cfg_d); end

  // ---------------- ADC tone ----------------
  real f_rf = 6804.0, fs = 2457.6, ph = 0.0, ph0 = 0.0;   // ph: phase of sample 0 of this clock, cycles; ph0: extra tone phase (+PH0DEG=)
  reg [127:0] adc = 0;
  integer i;
  always @(posedge rclk) begin
    for (i = 0; i < 8; i = i + 1) begin
      adc[16*i +: 16] <= $rtoi(AMP * $cos(6.283185307179586 * (ph + ph0 + i * f_rf / fs)) + (AMP > 0 ? 0.5 : 0.0) + 32768.0) - 32768;
    end
    ph = ph + 8.0 * f_rf / fs; ph = ph - $floor(ph);
  end

  wire m1_v; wire [31:0] m1_d; wire [255:0] m0_d; wire m0_v;
  axis_dyn_readout_v1 ro (.aresetn(rstn), .aclk(rclk),
    .s0_axis_tready(), .s0_axis_tvalid(cfg_v), .s0_axis_tdata(cfg_d),
    .s1_axis_tdata(adc), .s1_axis_tvalid(1'b1), .s1_axis_tready(),
    .m0_axis_tready(1'b1), .m0_axis_tvalid(m0_v), .m0_axis_tdata(m0_d),
    .m1_axis_tready(1'b1), .m1_axis_tvalid(m1_v), .m1_axis_tdata(m1_d));

  // ---------------- weighted buffer ----------------
  reg  [5:0]  awaddr = 0; reg awvalid = 0; wire awready;
  reg  [31:0] wdata = 0;  reg wvalid = 0;  wire wready;
  wire [1:0]  bresp;      wire bvalid;     reg bready = 0;
  wire arready; wire [31:0] rdata; wire [1:0] rresp; wire rvalid;
  reg s1_tvalid = 0; reg [31:0] s1_tdata = 0; wire s1_tready;
  wire wm0_tvalid, wm0_tlast; wire [63:0] wm0_tdata;
  wire wm1_tvalid, wm1_tlast; wire [31:0] wm1_tdata;
  wire wm2_tvalid; wire [63:0] wm2_tdata;
  // trigger crosses into the buffer through its own resync (as in the BD: trig_10_o in the t_clk domain)
  axis_weighted_buffer #(.N_AVG(N_AVG), .N_BUF(N_BUF), .N_WGT(N_WGT), .B(B)) wb (
    .s_axi_aclk(aclk), .s_axi_aresetn(rstn),
    .s_axi_awaddr(awaddr), .s_axi_awprot(3'b0), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
    .s_axi_wdata(wdata), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
    .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
    .s_axi_araddr(6'd0), .s_axi_arprot(3'b0), .s_axi_arvalid(1'b0), .s_axi_arready(arready),
    .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(1'b0),
    .trigger(trigger),
    .s1_axis_tvalid(s1_tvalid), .s1_axis_tdata(s1_tdata), .s1_axis_tready(s1_tready),
    .s_axis_aclk(rclk), .s_axis_aresetn(rstn),
    .s_axis_tvalid(m1_v), .s_axis_tready(), .s_axis_tdata(m1_d),
    .m_axis_aclk(aclk), .m_axis_aresetn(rstn),
    .m0_axis_tvalid(wm0_tvalid), .m0_axis_tready(1'b1), .m0_axis_tdata(wm0_tdata), .m0_axis_tlast(wm0_tlast),
    .m1_axis_tvalid(wm1_tvalid), .m1_axis_tready(1'b1), .m1_axis_tdata(wm1_tdata), .m1_axis_tlast(wm1_tlast),
    .m2_axis_tvalid(wm2_tvalid), .m2_axis_tready(1'b1), .m2_axis_tdata(wm2_tdata));

  task automatic axi_write(input integer r, input [31:0] v);
    @(posedge aclk);
    awaddr <= r * 4; awvalid <= 1; wdata <= v; wvalid <= 1; bready <= 1;
    fork
      begin @(posedge aclk); while (!awready) @(posedge aclk); awvalid <= 0; end
      begin @(posedge aclk); while (!wready)  @(posedge aclk); wvalid  <= 0; end
    join
    while (!bvalid) @(posedge aclk);
    @(posedge aclk); bready <= 0;
    repeat (4) @(posedge aclk);
  endtask

  task automatic load_weights(input integer n, input [31:0] w);
    integer k;
    axi_write(13, 0);
    axi_write(3, 4);
    repeat (10) @(posedge aclk);
    k = 0;
    @(posedge aclk); s1_tvalid <= 1; s1_tdata <= w;
    while (k < n) begin
      @(posedge aclk);
      if (s1_tready) begin k = k + 1; if (k >= n) s1_tvalid <= 0; end
    end
    repeat (10) @(posedge aclk);
    axi_write(3, 0);
  endtask

  task automatic read_back(input integer sel, input integer len, input integer fd, input string tag);
    integer got, t;
    got = 0; t = 0;
    if (sel == 1) begin axi_write(4, 0); axi_write(5, len); end
    else          begin axi_write(8, 0); axi_write(9, len); end
    fork
      axi_write(3, sel);
      begin
        while (got < len && t < 200000) begin
          @(posedge aclk); t = t + 1;
          if (sel == 1 && wm0_tvalid) begin $fdisplay(fd, "%s %0d %016h", tag, got, wm0_tdata); got = got + 1; end
          if (sel == 2 && wm1_tvalid) begin $fdisplay(fd, "%s %0d %08h",  tag, got, wm1_tdata); got = got + 1; end
        end
      end
    join
    repeat (20) @(posedge aclk);
    axi_write(3, 0);
    if (got != len) $display("ERROR read_back sel=%0d got %0d of %0d", sel, got, len);
  endtask

  // dump m1 (buffer input) for the whole window so the sum can be formed independently of the buffer
  integer fdm1; integer dump_on = 0;
  always @(posedge rclk) if (DUMP && dump_on && m1_v) $fdisplay(fdm1, "M1 %0d %08h", $time, m1_d);

  integer fdf, fdo, s, nf, n;
  reg [31:0] freqreg;
  real fr;
  initial begin
    begin real pd; if ($value$plusargs("PH0DEG=%f", pd)) ph0 = pd / 360.0; end
    fdf = $fopen("freqs.txt", "r");
    fdo = $fopen("out.txt", "w");
    fdm1 = $fopen("m1.txt", "w");
    #(1560*50) rstn = 1;
    repeat (200) @(posedge tclk);
    // library order: config_avg/config_buf (start=0), weights, enable
    axi_write(0, 0);
    axi_write(1, 0); axi_write(2, LEN);
    axi_write(6, 0); axi_write(7, LEN);
    load_weights(LEN, {16'(32766), 16'd0});
    nf = 0;
    while (!$feof(fdf)) begin
      n = $fscanf(fdf, "%f %h\n", fr, freqreg);
      if (n != 2) continue;
      f_rf = fr;
      axi_write(0, 0);
      axi_write(1, 0); axi_write(2, LEN);
      axi_write(6, 0); axi_write(7, LEN);
      axi_write(0, 3);
      repeat (50) @(posedge tclk);
      dump_on = 1;
      $fdisplay(fdm1, "FREQ %f", fr);
      for (s = 0; s < NSHOT; s = s + 1) begin
        $fdisplay(fdm1, "SHOT %0d", s);
        repeat (CFG_T) @(posedge tclk);
        #1;
        wd = 0; wd[167:152] = 16'd264; wd[151:120] = 32'd3; wd[31:0] = freqreg; wv = 1;
        if (USE_BYPASS) begin
          @(posedge rclk); #1; byp_d = {4'd0, 1'b0, 1'b0, 2'd0, 16'd3, 32'd0, freqreg}; byp_v = 1; @(posedge rclk); #1; byp_v = 0;
          @(posedge tclk); #1; wv = 0;
        end else begin
          @(posedge tclk); #1; wv = 0;
        end
        repeat (TRIG_T - CFG_T - 1) @(posedge tclk);
        #1 trigger = 1; repeat (10) @(posedge tclk); #1 trigger = 0;
        repeat (SHOT - TRIG_T - 10) @(posedge tclk);
      end
      dump_on = 0;
      axi_write(0, 0);
      read_back(1, NSHOT, fdo, $sformatf("AVG %f", fr));
      read_back(2, NSHOT*LEN, fdo, $sformatf("BUF %f", fr));
      $fflush(fdo);
      nf = nf + 1;
    end
    $display("DONE %0d freqs, %0d config beats", nf, ncfg);
    $fclose(fdo); $fclose(fdm1);
    $finish;
  end
endmodule
