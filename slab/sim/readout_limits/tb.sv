`timescale 1ps/1ps
// Timing limits of the averaging buffer's two capture FSMs (axis_avg_buffer/src/avg.sv,
// the accumulated buffer, and buffer.sv, the decimated buffer; the lab's
// axis_weighted_buffer uses the same two files). Pure RTL, no IP cores.
//
// Clocks as in the standard ZCU216 tProc v2 design: tProc time clock 430.08 MHz,
// readout clock 307.2 MHz (28 tProc cycles = 20 readout cycles; ideal, zero skew,
// tProc edges offset by OFFS ps). The trigger is a tProc-clock register (as
// qproc_dispatcher.sv port_trig_r) going through the 2-flop synchronizer of
// avg_buffer.v into the readout clock. The readout's samples are a counter
// (I = sample number mod 2**15, Q = 1), so a window's accumulated I and Q give its
// first sample and its length; the decimated buffer stores the sample numbers.
//
// Memories are tiny (accumulated 2**NA = 16 entries, decimated 2**NB = 64 samples)
// so that wrap-around shows up in a short run.
//
// Cases (each prints CASE lines, then one line per memory write):
//   a  second trigger while a window is open: pairs of triggers at spacing s
//   b  back-to-back windows: 12 triggers at fixed spacing
//   c  more windows than the accumulated memory holds (20 into 16)
//   d  a trigger held high longer than the window
//   e  latency and start quantisation: one trigger at each tProc phase 0..27
//   f  decimated buffer: spacing sweep and more samples than its memory
module tb;
  localparam integer TT = 2325;   // tProc time clock period (ps), 430.08 MHz
  localparam integer TR = 3255;   // readout clock period (ps), 307.2 MHz; 28*TT == 20*TR
  localparam integer NA = 4, NB = 6;
  parameter integer OFFS = 1000;  // tProc clock edge offset against the readout clock (ps)

  reg tclk = 0, rclk = 0;
  initial begin #OFFS; forever #(TT/2.0) tclk = ~tclk; end
  initial forever #(TR/2.0) rclk = ~rclk;

  reg rstn = 0;
  // tProc side: trigger register driven at tProc cycle numbers
  integer tcyc = 0; always @(posedge tclk) tcyc <= tcyc + 1;
  reg trig_t = 0;
  // readout side: 2-flop synchroniser as synchronizer_n (N=2)
  reg [1:0] sync = 0; always @(posedge rclk) sync <= {sync[0], trig_t};
  wire trig_r = sync[1];
  integer rcyc = 0; always @(posedge rclk) rcyc <= rcyc + 1;
  wire [31:0] din = {16'd1, 1'b0, rcyc[14:0]};

  reg astart = 0, bstart = 0;
  reg [31:0] alen = 10; reg [NB-1:0] blen = 10;
  wire awe, bwe; wire [NA-1:0] aaddr; wire [NB-1:0] baddr; wire [63:0] adi; wire [31:0] bdi;
  avg #(.N(NA), .B(16)) acc (.rstn(rstn), .clk(rclk), .trigger_i(trig_r), .din_valid_i(1'b1),
    .din_i(din), .mem_we_o(awe), .mem_addr_o(aaddr), .mem_di_o(adi), .START_REG(astart),
    .ADDR_REG({NA{1'b0}}), .LEN_REG(alen), .PHOTON_MODE_REG(1'b0), .H_THRSH_REG(16'd0), .L_THRSH_REG(16'd0));
  buffer #(.N(NB), .B(16)) dec (.rstn(rstn), .clk(rclk), .trigger_i(trig_r), .din_valid_i(1'b1),
    .din_i(din), .mem_we_o(bwe), .mem_addr_o(baddr), .mem_di_o(bdi), .START_REG(bstart),
    .ADDR_REG({NB{1'b0}}), .LEN_REG(blen));

  // log
  integer nwa = 0, nwb = 0;
  reg verbose_b = 0;
  integer t_rise;  // ps of the last trigger rising edge at the tProc register
  always @(posedge rclk) if (awe) begin
    integer L, first;
    L = adi[63:32];
    first = (adi[31:0] - L*(L-1)/2) / L;
    nwa = nwa + 1;
    $display("  AVG write %0d addr %0d len %0d first_sample %0d", nwa, aaddr, L, first);
  end
  always @(posedge rclk) if (bwe) begin
    nwb = nwb + 1;
    if (verbose_b) $display("  BUF write %0d addr %0d sample %0d", nwb, baddr, bdi[14:0]);
  end

  // fire a trigger at tProc cycle n for w tProc cycles; report its readout-clock sample number
  task automatic trig_at(input integer n, input integer w);
    wait (tcyc == n); @(posedge tclk); #1; trig_t = 1; t_rise = $time;
    $display("  trigger at tProc cycle %0d (sample %0d at the edge)", n, rcyc);
    repeat (w) @(posedge tclk); #1; trig_t = 0;
  endtask
  task automatic arm(input integer la, input integer lb);
    astart = 0; bstart = 0; alen = la; blen = lb; repeat (6) @(posedge rclk);
    astart = 1; bstart = 1; repeat (6) @(posedge rclk);
  endtask

  integer s, k, n0, pos;
  initial begin
    repeat (4) @(posedge rclk); rstn = 1;

    // (a) pairs of triggers: window L=10 readout cycles (14 tProc cycles = 32.6 ns),
    // width 10 tProc cycles (library default), second trigger s tProc cycles after the first
    $display("CASE a: L=10 readout cycles, width 10 tProc cycles, pairs at spacing s (tProc cycles)");
    for (s = 8; s <= 24; s = s + 1) begin
      arm(10, 10); nwa = 0;
      n0 = tcyc + 40;
      $display("CASE a s=%0d (%0.1f readout cycles)", s, s*TT*1.0/TR);
      fork trig_at(n0, 10); begin wait (tcyc == n0 + s - 1); trig_at(n0 + s, 10); end join
      repeat (60) @(posedge tclk);
      $display("RESULT a s=%0d writes=%0d", s, nwa);
    end

    // (b) back-to-back: 12 triggers every s tProc cycles, L=10 readout cycles, width 4
    $display("CASE b: 12 triggers, L=10, width 4 tProc cycles");
    for (s = 18; s <= 21; s = s + 1) begin
      arm(10, 10); nwa = 0; n0 = tcyc + 40;
      $display("CASE b s=%0d (%0.2f readout cycles)", s, s*TT*1.0/TR);
      for (k = 0; k < 12; k = k + 1) trig_at(n0 + k*s, 4);
      repeat (60) @(posedge tclk);
      $display("RESULT b s=%0d writes=%0d", s, nwa);
    end

    // (c) more windows than the 16-entry accumulated memory
    $display("CASE c: 20 windows into a 16-entry memory");
    arm(10, 10); nwa = 0; n0 = tcyc + 40;
    for (k = 0; k < 20; k = k + 1) trig_at(n0 + k*40, 10);
    repeat (60) @(posedge tclk);
    $display("RESULT c writes=%0d", nwa);

    // (d) trigger held high for 100 tProc cycles, window 10 readout cycles
    $display("CASE d: trigger high 100 tProc cycles, L=10");
    arm(10, 10); nwa = 0; n0 = tcyc + 40;
    trig_at(n0, 100); repeat (60) @(posedge tclk);
    $display("RESULT d writes=%0d", nwa);

    // (e) latency: one trigger at every phase of the 28-cycle common period
    $display("CASE e: first sample against trigger time, tProc phase 0..27, OFFS=%0d ps", OFFS);
    arm(4, 4); nwa = 0;
    n0 = ((tcyc + 100) / 28) * 28;
    for (k = 0; k < 28; k = k + 1) trig_at(n0 + k*29, 4);
    repeat (60) @(posedge tclk);

    // (f) decimated buffer: spacing sweep with L=10, then 5 windows of 20 into 64 samples
    $display("CASE f: decimated buffer");
    for (s = 14; s <= 20; s = s + 1) begin
      arm(10, 10); nwb = 0; n0 = tcyc + 40;
      fork trig_at(n0, 4); begin wait (tcyc == n0 + s - 1); trig_at(n0 + s, 4); end join
      repeat (60) @(posedge tclk);
      $display("RESULT f s=%0d (%0.2f readout cycles) samples_written=%0d", s, s*TT*1.0/TR, nwb);
    end
    arm(20, 20); nwb = 0; verbose_b = 1; n0 = tcyc + 40;
    for (k = 0; k < 5; k = k + 1) trig_at(n0 + k*60, 4);
    repeat (60) @(posedge tclk);
    $display("RESULT f wrap: samples_written=%0d into %0d", nwb, 2**NB);
    $finish;
  end
endmodule
