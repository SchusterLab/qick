`timescale 1ps/1ps
`include "_qproc_defines.svh"
// Self-checking bench for the sticky status flags of qproc_dispatcher:
//   time_late_o {wave, data, trigger}: an entry was popped in a cycle other than
//      the first one in which it was due (it left its port late);
//   fifo_lost_o {wave, data, trigger}: a push into a full FIFO was ignored.
// Compiled with +define+NO_FLAGS the bench reads both as 0, so it can run on a
// dispatcher without the flags (every scenario that expects a flag then fails).
//
// The expected flags come from what the bench sees, not from the flag logic:
//   late: an entry with time stamp E popped while time runs is on time when the
//         pop is decided with time_abs = E + 3 (time_abs_r = E + 2, comparator
//         registered from time_abs_r = E + 1, the first value greater than E).
//         The "nominal" scenarios check that every pop meets this.
//   lost: fewer entries came out of a port than were pushed into it.
//
// Ports: 2 trigger, 2 data (4 bit), 2 wave, FIFO_DEPTH 5 (32 entries); port 0 of
// each kind is used. t_clk 430.08 MHz, c_clk 215.04 MHz. The core is replaced
// by direct writes (port_we / out_port_data on c_clk); time is a counter that
// advances while time_en is high. Each scenario starts from a full reset.
//
// Scenarios:
//   nominal_G<g>   6 data, 12 trigger, 6 wave entries G apart, pushed before
//                  time starts (G = 100, 7, 3): no flag.
//   close_G<g>     the same with G = 2, 1 (closer than the 3 cycles a port
//                  needs between pops): late flags of all three kinds.
//   past           entries pushed after their time: late flags of all kinds.
//   lead_D<d>      time running; one entry of each kind pushed with time stamp
//                  time_abs + d, d = 0..24: late flags exactly when the bench
//                  sees a late pop (checks the boundary in both directions).
//   wave_hold      wave port 0 not ready when its entry is due: wave late only.
//   fill_<k>_<n>   n entries pushed into one port of kind k before time starts
//                  (n = 31 fits, n = 40 does not): lost flag of that kind only
//                  when entries are missing at the output.
//   clear          after "close_G1", a core reset clears both flag sets.
//
// Output: one RESULT line per scenario, then PASS or FAIL. events.txt: every
// output event of every scenario as "<scenario> <t_clk cycle> <event>", for a
// cycle-for-cycle comparison of two builds.
module tb;
  localparam real T_HALF = 1162.6;   // 430.08 MHz time clock
  localparam real C_HALF = 2325.2;   // 215.04 MHz core clock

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
  reg          wready0 = 1;
  assign wready[0] = wready0;
  assign wready[1] = 1'b1;

  qproc_dispatcher #(
    .FIFO_DEPTH(5), .IN_PORT_QTY(1), .OUT_TRIG_QTY(2), .OUT_DPORT_QTY(2),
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

  wire [2:0] late_flags, lost_flags;   // {wave, data, trigger}
`ifdef NO_FLAGS
  assign late_flags = 3'b000;
  assign lost_flags = 3'b000;
`else
  assign late_flags = DUT.time_late_o;
  assign lost_flags = DUT.fifo_lost_o;
`endif

  always @(posedge tclk) if (time_en) time_abs <= time_abs + 1;

  // ---------------- monitors ----------------
  string  scen;
  bit     active = 0;
  integer fd, cyc;
  integer n_data, n_tpop, n_wave, n_ontime;
  reg [2:0] late_seen;               // {wave, data, trigger}: a late pop was seen
  always @(posedge tclk) if (rstn && active) begin
    if (dvalid[0]) $fdisplay(fd, "%s %0d DATA %0d", scen, cyc, ddata[0]);
    if (DUT.data_pop[0]) begin
      n_data++;
      if (time_en && time_abs == DUT.t_fifo_data_time[0] + 3) n_ontime++; else late_seen[1] = 1;
    end
    if (DUT.trig_pop[0]) begin
      n_tpop++;
      $fdisplay(fd, "%s %0d TRIGPOP %0d %0d", scen, cyc, DUT.t_fifo_trig_dt[0], DUT.t_fifo_trig_time[0]);
      if (time_en && time_abs == DUT.t_fifo_trig_time[0] + 3) n_ontime++; else late_seen[0] = 1;
    end
    if (DUT.wave_pop[0]) begin
      n_wave++;
      if (time_en && time_abs == DUT.t_fifo_wave_time[0] + 3) n_ontime++; else late_seen[2] = 1;
    end
    if (trig[0] !== 1'bx) $fdisplay(fd, "%s %0d TRIG %0d", scen, cyc, trig[0]);
    if (wvalid[0] && wready[0]) $fdisplay(fd, "%s %0d WAVE %0d", scen, cyc, wdata[0][7:0]);
    cyc++;
  end

  // ---------------- stimulus ----------------
  integer n_push_d, n_push_t, n_push_w;
  task automatic push(input int kind, input [31:0] t, input [167:0] v);  // 0 data, 1 trig, 2 wave
    @(posedge cclk); #1;
    port_we   = 1;
    pd        = '0;
    pd.p_time = t;
    pd.p_type = (kind != 2);
    pd.p_addr = (kind == 1) ? 6'b100000 : 6'b000000;
    pd.p_data = v;
    if (kind == 0) n_push_d++; else if (kind == 1) n_push_t++; else n_push_w++;
    @(posedge cclk); #1;
    port_we = 0;
  endtask

  task automatic start_scenario(input string name);
    scen = name;
    n_data = 0; n_tpop = 0; n_wave = 0; n_ontime = 0; late_seen = 0; cyc = 0;
    n_push_d = 0; n_push_t = 0; n_push_w = 0;
    active = 0; time_en = 0; core_en = 0; port_we = 0; wready0 = 1;
    @(posedge cclk); #1 rstn = 0;
    time_abs = 0;
    repeat (8) @(posedge cclk);
    #1 rstn = 1;
    repeat (20) @(posedge cclk);
    while (some_full) @(posedge cclk);      // XPM FIFOs out of reset
    repeat (100) @(posedge tclk);
    @(posedge cclk); #1 core_en = 1;
    @(posedge tclk); #1 active = 1;
  endtask

  task automatic run_time(input int cycles);
    @(posedge tclk); #1 time_en = 1;
    repeat (cycles) @(posedge tclk);
    #1 time_en = 0;
    repeat (40) @(posedge tclk);           // flags through the 2-stage reset sync
  endtask

  integer n_ok = 0, n_bad = 0;
  task automatic check(input [2:0] exp_late, input [2:0] exp_lost, input bit extra_ok, input string extra);
    bit ok;
    ok = (late_flags == exp_late) && (lost_flags == exp_lost) && extra_ok;
    $display("RESULT %-14s late{w,d,t}=%03b (expect %03b) lost{w,d,t}=%03b (expect %03b) pops d/t/w=%0d/%0d/%0d pushes=%0d/%0d/%0d on_time=%0d %s-> %s",
             scen, late_flags, exp_late, lost_flags, exp_lost, n_data, n_tpop, n_wave,
             n_push_d, n_push_t, n_push_w, n_ontime, extra, ok ? "ok" : "FAIL");
    if (ok) n_ok++; else n_bad++;
    active = 0;
  endtask

  task automatic program_queues(input int gap, input int t0);
    for (int j = 0; j < 12; j++) begin
      if (j < 6) push(0, t0 + gap*j, j + 1);
      push(1, t0 + 10 + gap*j, (j % 2) == 0);
      if (j < 6) push(2, t0 + 5 + gap*j, j + 1);
    end
  endtask

  initial begin
    int gaps_ok[3], gaps_close[2];
    reg [2:0] exp;
    gaps_ok    = '{100, 7, 3};
    gaps_close = '{2, 1};
    fd = $fopen("events.txt", "w");
    pd = '0;
    #100000;

    // nominal: nothing late, nothing lost, every pop exactly on time
    foreach (gaps_ok[g]) begin
      start_scenario($sformatf("nominal_G%0d", gaps_ok[g]));
      program_queues(gaps_ok[g], 400);
      repeat (20) @(posedge cclk);
      run_time(600 + 14*gaps_ok[g]);
      check(late_seen, 3'b000, (late_seen == 0) && n_data == 6 && n_tpop == 12 && n_wave == 6 && n_ontime == 24,
            "(all 24 pops on time) ");
    end

    // entries closer than a port can dispatch
    foreach (gaps_close[g]) begin
      start_scenario($sformatf("close_G%0d", gaps_close[g]));
      program_queues(gaps_close[g], 400);
      repeat (20) @(posedge cclk);
      run_time(800);
      check(late_seen, 3'b000, late_seen == 3'b111 && n_data == 6 && n_tpop == 12 && n_wave == 6, "");
    end

    // core reset clears the flags (continues from close_G1)
    scen = "clear"; active = 1;
    @(posedge cclk); #1 core_rst = 1;
    repeat (2) @(posedge cclk); #1 core_rst = 0;
    repeat (40) @(posedge tclk);
    while (some_full) @(posedge cclk);
    repeat (40) @(posedge tclk);
    check(3'b000, 3'b000, 1, "(after core reset) ");

    // entries pushed after their time
    start_scenario("past");
    @(posedge tclk); #1 time_en = 1;
    repeat (1500) @(posedge tclk);
    program_queues(100, 400);
    repeat (600) @(posedge tclk);
    #1 time_en = 0;
    repeat (40) @(posedge tclk);
    check(late_seen, 3'b000, late_seen == 3'b111 && n_data == 6 && n_tpop == 12 && n_wave == 6, "");

    // lead sweep with time running
    for (int d = 0; d <= 24; d++) begin
      start_scenario($sformatf("lead_D%0d", d));
      @(posedge tclk); #1 time_en = 1;
      repeat (200) @(posedge tclk);
      push(0, time_abs + d, 1);
      push(1, time_abs + d, 1);
      push(2, time_abs + d, 1);
      repeat (100) @(posedge tclk);
      #1 time_en = 0;
      repeat (40) @(posedge tclk);
      check(late_seen, 3'b000, n_data == 1 && n_tpop == 1 && n_wave == 1, "");
    end

    // wave port not ready when its entry is due
    start_scenario("wave_hold");
    program_queues(100, 400);
    repeat (20) @(posedge cclk);
    fork
      run_time(2000);
      begin
        wait (time_abs == 600);
        #1 wready0 = 0;
        wait (time_abs == 620);
        #1 wready0 = 1;
      end
    join
    check(late_seen, 3'b000, late_seen == 3'b100 && n_data == 6 && n_tpop == 12 && n_wave == 6, "");

    // one queue filled beyond its depth before time starts (the core would
    // only do this with TPROC_CFG[11] = 1)
    for (int k = 0; k < 3; k++)
      for (int n = 31; n <= 40; n += 9) begin
        start_scenario($sformatf("fill_%s_%0d", k == 0 ? "data" : k == 1 ? "trig" : "wave", n));
        for (int j = 0; j < n; j++) push(k, 400 + 10*j, (k == 1) ? 1 : (j % 15) + 1);
        repeat (20) @(posedge cclk);
        run_time(400 + 10*n + 100);
        exp = { n_wave < n_push_w, n_data < n_push_d, n_tpop < n_push_t };
        check(late_seen, exp, (n == 31) == (exp == 0), "");
      end

    $fclose(fd);
    if (n_bad == 0) $display("PASS: all %0d scenarios", n_ok);
    else            $display("FAIL: %0d of %0d scenarios", n_bad, n_ok + n_bad);
    $finish;
  end
endmodule
