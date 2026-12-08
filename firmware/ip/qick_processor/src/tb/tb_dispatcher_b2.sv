`timescale 1ps/1ps
`include "_qproc_defines.svh"
// Self-checking bench for qproc_dispatcher alone: time stopped in the cycle in
// which the dispatcher pops an entry.
//
// The trigger and data FIFOs are read with rd_en_i & pop_i (BRAM_FIFO_DC_2). The
// pop is decided from time_en_r and reaches the FIFO one t_clk later as *_pop_r,
// while the output port takes the entry in the cycle of the decision. If the read
// enable is time_en_r and time_en falls in the cycle of the decision, the read is
// suppressed: the entry stays at the head of the queue and leaves a second time
// when time runs again.
//
// Ports: 2 trigger, 2 data (4 bit), 2 wave; port 0 of each kind is used.
// Clocks: t_clk 430.08 MHz, c_clk 215.04 MHz (unrelated phase). The core is
// replaced by direct writes (port_we / out_port_data on c_clk, core_en high); time
// is a counter that advances while time_en is high.
//
// Each scenario starts from a full reset with time at 0, writes the program and
// then lets time run:
//   data port 0     6 entries, values 1..6, at 400 + G*k        (k = 0..5)
//   trigger port 0 12 entries, values 1,0,1,0..., at 410 + G*j  (j = 0..11)
//   wave port 0     6 entries, words 1..6, at 405 + G*k
// with entry spacing G. Scenarios:
//   "nostop G"            time runs without a stop, G = 100, 7, 3, 2, 1
//   "stop P k L G"        time stops for L t_clk cycles in the cycle in which the
//                         k-th pop of port P (data, trig, wave) is decided;
//                         k over every entry, L = 1, 2, 16, G = 100, 3
// Check (every scenario): every entry leaves exactly once and in order: 6 data
// beats with values 1..6; 12 trigger pops with values 1,0,... and increasing time
// stamps, 6 rising edges on the trigger pin; 6 wave beats with words 1..6.
// The trigger pops are read from DUT.trig_pop (a pop that does not change the pin
// level is not visible on the port).
//
// Output: one RESULT line per failing scenario, a summary per scenario kind,
// then "PASS" or "FAIL". events.txt: every output event of the "nostop" and wave
// "stop" scenarios as "<scenario> <t_clk cycle since time started> <event>", for
// comparison of two builds.
module tb;
  localparam real T_HALF = 1162.6;   // 430.08 MHz time clock
  localparam real C_HALF = 2325.2;   // 215.04 MHz core clock
  localparam int  ND = 6, NT = 12, NW = 6;

  reg tclk = 0, cclk = 0;
  always #(T_HALF) tclk = ~tclk;
  always #(C_HALF) cclk = ~cclk;

  reg          rstn = 0;
  reg          core_en = 0, core_rst = 0, time_rst = 0, time_en = 0;
  reg  [47:0]  time_abs = 0;
  reg          port_we = 0;
  PORT_DT      pd;
  wire         all_full, some_full;
  wire         trig   [2];
  wire         dvalid [2];
  wire [3:0]   ddata  [2];
  wire [167:0] wdata  [2];
  wire         wvalid [2];
  wire         wready [2];
  assign wready[0] = 1'b1;
  assign wready[1] = 1'b1;

  qproc_dispatcher #(
    .FIFO_DEPTH(8), .IN_PORT_QTY(1), .OUT_TRIG_QTY(2), .OUT_DPORT_QTY(2),
    .OUT_DPORT_DW(4), .OUT_WPORT_QTY(2)
  ) DUT (
    .c_clk_i(cclk), .c_rst_ni(rstn), .t_clk_i(tclk), .t_rst_ni(rstn),
    .core_en(core_en), .core_rst(core_rst), .time_en(time_en), .time_rst(time_rst),
    .c_time_ref_dt(48'd0), .time_abs_i(time_abs),
    .port_we(port_we), .out_port_data(pd),
    .all_fifo_full(all_full), .some_fifo_full(some_full),
    .port_trig_o(trig), .port_tvalid_o(dvalid), .port_tdata_o(ddata),
    .m_axis_tdata(wdata), .m_axis_tvalid(wvalid), .m_axis_tready(wready),
    .fifo_dt_do(), .axi_fifo_do(), .c_fifo_do(), .t_fifo_do()
  );

  always @(posedge tclk) if (time_en) time_abs <= time_abs + 1;

  // ---------------- monitors ----------------
  string  scen;                      // name of the running scenario
  bit     logging;                   // write this scenario's events to events.txt
  bit     active = 0;                // time has been started in this scenario
  integer fd, cyc;
  integer n_data, n_tpop, n_trise, n_wave, errs;
  reg     trig_q;
  reg [47:0] last_tpop_time;
  always @(posedge tclk) if (rstn && active) begin
    trig_q <= trig[0];
    if (dvalid[0]) begin
      n_data++;
      if (logging) $fdisplay(fd, "%s %0d DATA %0d", scen, cyc, ddata[0]);
      if (ddata[0] != n_data) errs++;
    end
    if (DUT.trig_pop[0]) begin
      if (logging) $fdisplay(fd, "%s %0d TRIGPOP %0d %0d", scen, cyc, DUT.t_fifo_trig_dt[0], DUT.t_fifo_trig_time[0]);
      if (DUT.t_fifo_trig_dt[0] != ((n_tpop % 2) == 0)) errs++;
      if (n_tpop > 0 && DUT.t_fifo_trig_time[0] <= last_tpop_time) errs++;
      last_tpop_time = DUT.t_fifo_trig_time[0];
      n_tpop++;
    end
    if (trig[0] && !trig_q) begin
      n_trise++;
      if (logging) $fdisplay(fd, "%s %0d TRIGRISE", scen, cyc);
    end
    if (wvalid[0] && wready[0]) begin
      n_wave++;
      if (logging) $fdisplay(fd, "%s %0d WAVE %0d", scen, cyc, wdata[0][7:0]);
      if (wdata[0][7:0] != n_wave) errs++;
    end
    cyc++;
  end

  // ---------------- time stop at a pop ----------------
  // Just after a t_clk edge, if the selected pop is being decided in this cycle,
  // time_en goes low for stop_len cycles (what a time STOP, P_FREEZE, time STEP or
  // the external proc_stop does). At the next edge the pop reaches the FIFO
  // (*_pop_r) with time_en_r low.
  integer stop_port = 0, stop_k = 0, stop_len = 0, stop_left = 0, stops_done = 0;
  integer seen_d, seen_t, seen_w;
  always @(posedge tclk) if (rstn && active) begin
    #1;
    if (stop_left > 0) begin
      stop_left = stop_left - 1;
      if (stop_left == 0) time_en = 1;
    end else if (stops_done == 0 &&
                 ((stop_port == 1 && DUT.data_pop[0] && seen_d == stop_k - 1) ||
                  (stop_port == 2 && DUT.trig_pop[0] && seen_t == stop_k - 1) ||
                  (stop_port == 3 && DUT.wave_pop[0] && seen_w == stop_k - 1))) begin
      time_en = 0;
      stop_left = stop_len;
      stops_done = 1;
    end
    if (DUT.data_pop[0]) seen_d++;
    if (DUT.trig_pop[0]) seen_t++;
    if (DUT.wave_pop[0]) seen_w++;
  end

  // ---------------- stimulus ----------------
  task automatic push(input int kind, input [31:0] t, input [167:0] v);  // 0 data, 1 trig, 2 wave
    @(posedge cclk); #1;
    port_we   = 1;
    pd        = '0;
    pd.p_time = t;
    pd.p_type = (kind != 2);
    pd.p_addr = (kind == 1) ? 6'b100000 : 6'b000000;
    pd.p_data = v;
    @(posedge cclk); #1;
    port_we = 0;
  endtask

  task automatic run_scenario(input string name, input int port, input int k, input int len,
                              input int gap, input bit log_it, output bit ok);
    scen = name; logging = log_it;
    stop_port = port; stop_k = k; stop_len = len; stop_left = 0; stops_done = 0;
    seen_d = 0; seen_t = 0; seen_w = 0;
    n_data = 0; n_tpop = 0; n_trise = 0; n_wave = 0; errs = 0; cyc = 0;
    active = 0; time_en = 0; core_en = 0; port_we = 0;
    // full reset, time at 0
    @(posedge cclk); #1 rstn = 0;
    time_abs = 0;
    repeat (8) @(posedge cclk);
    #1 rstn = 1;
    repeat (20) @(posedge cclk);
    while (some_full) @(posedge cclk);      // XPM FIFOs out of reset
    repeat (100) @(posedge tclk);
    @(posedge cclk); #1 core_en = 1;
    for (int j = 0; j < 12; j++) begin
      if (j < 6) push(0, 400 + gap*j, j + 1);
      push(1, 410 + gap*j, (j % 2) == 0);
      if (j < 6) push(2, 405 + gap*j, j + 1);
    end
    repeat (20) @(posedge cclk);
    trig_q = trig[0];
    @(posedge tclk); #1;
    active = 1; time_en = 1;
    repeat (600 + 14*gap + 2*len) @(posedge tclk);
    #1 active = 0; time_en = 0;
    ok = (n_data == ND && n_tpop == NT && n_trise == NT/2 && n_wave == NW && errs == 0 &&
          (port == 0 || stops_done == 1));
    if (!ok)
      $display("RESULT %s: data_beats=%0d (6) trigger_pops=%0d (12) trigger_rising_edges=%0d (6) wave_beats=%0d (6) order_errors=%0d stop_applied=%0d -> FAIL",
               name, n_data, n_tpop, n_trise, n_wave, errs, stops_done);
  endtask

  initial begin
    int nrun[4], nfail[4];
    bit ok;
    string pname[4];
    int gaps_ns[5], gaps_st[2], lens[3], npop[4];
    gaps_ns = '{100, 7, 3, 2, 1};
    gaps_st = '{100, 3};
    lens    = '{1, 2, 16};
    pname   = '{"nostop", "data", "trig", "wave"};
    npop    = '{0, ND, NT, NW};
    for (int p = 0; p < 4; p++) begin nrun[p] = 0; nfail[p] = 0; end
    fd = $fopen("events.txt", "w");
    pd = '0;
    #100000;
    foreach (gaps_ns[g]) begin
      run_scenario($sformatf("nostop_G%0d", gaps_ns[g]), 0, 0, 0, gaps_ns[g], 1, ok);
      nrun[0]++; if (!ok) nfail[0]++;
    end
    for (int p = 1; p <= 3; p++)
      foreach (gaps_st[g])
        foreach (lens[l])
          for (int k = 1; k <= npop[p]; k++) begin
            run_scenario($sformatf("stop_%s_k%0d_L%0d_G%0d", pname[p], k, lens[l], gaps_st[g]),
                         p, k, lens[l], gaps_st[g], p == 3, ok);
            nrun[p]++; if (!ok) nfail[p]++;
          end
    $fclose(fd);
    for (int p = 0; p < 4; p++)
      $display("SUMMARY %-6s scenarios=%0d failed=%0d", pname[p], nrun[p], nfail[p]);
    if (nfail[0] + nfail[1] + nfail[2] + nfail[3] == 0)
      $display("PASS: every entry dispatched exactly once, in order, in all %0d scenarios",
               nrun[0] + nrun[1] + nrun[2] + nrun[3]);
    else
      $display("FAIL: %0d of %0d scenarios dispatched an entry twice, lost one or reordered",
               nfail[0] + nfail[1] + nfail[2] + nfail[3], nrun[0] + nrun[1] + nrun[2] + nrun[3]);
    $finish;
  end
endmodule
