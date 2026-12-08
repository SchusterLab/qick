`timescale 1ps/1ps
`include "_qproc_defines.svh"
// Self-checking bench for qproc_dispatcher alone: a push held when the core
// stops must not reach the queues of the next program.
//
// A port write registers its push strobe (c_fifo_{trig,data,wave}_push_r) while
// core_en is high; the strobe is written into the queue when core_en is high
// (c_fifo_*_push_s). If core_en falls in the cycle after the write (the core is
// paused on a full queue or stopped), the strobe is held. The queues are flushed
// by core_rst, but if core_rst does not also clear the held strobe, it is written
// into the freshly flushed queue as soon as the next program runs, with the old
// program's entry and time stamp. Every later entry on that port then waits
// behind it.
//
// Ports: 2 trigger, 2 data (4 bit), 2 wave; port 0 of each kind is used.
// Clocks: t_clk 430.08 MHz, c_clk 215.04 MHz (unrelated phase). The core is
// replaced by direct writes (port_we / out_port_data on c_clk); time is a
// counter that advances while time_en is high.
//
// Program B (the program under observation): data port 0 values 1..6 at
// 400 + 100*k, trigger port 0 values 1,0,1,0... at 410 + 100*j (12 entries),
// wave port 0 words 1..6 at 405 + 100*k. Each scenario starts from a full
// reset with time at 0:
//   "first"      program B only
//   "held_data"  program A writes one entry (time 60000) on data, trigger or
//   "held_trig"  wave port 0 in the last core_en cycle before the core stops
//   "held_wave"  (core_en low); the core is then restarted as qproc_ctrl does
//                for PROC_START (core_rst until the queues report full, then
//                wait until they do not, then core_en; time reset to 0), and
//                program B runs
//   "flushed"    the same with a trigger entry, but core_en stays high for 4
//                cycles after program A's write, so its entry is in the queue
//                and the flush drops it
// Check (every scenario): the queues receive exactly the 24 writes of program
// B after the restart (no other push), and every entry of program B leaves
// once and in order: 6 data beats 1..6; 12 trigger pops 1,0,..., 6 rising
// edges on the trigger pin; 6 wave beats 1..6.
// The queue pushes are read from the FIFO instances' push_i and the trigger
// pops from DUT.trig_pop.
//
// Output: a STALE line for any queue push after the restart that program B did
// not write, one RESULT line per scenario, then "PASS" or "FAIL". events.txt: the
// output events of the "first" and "flushed" scenarios as
// "<scenario> <t_clk cycle since time started> <event>", for comparison of two builds.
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

  always @(posedge tclk) if (time_rst) time_abs <= 0; else if (time_en) time_abs <= time_abs + 1;

  string  scen;
  bit     logging, active = 0, b_started = 0, count_pushes = 0;
  integer fd, cyc, n_push;
  integer n_data, n_tpop, n_trise, n_wave, errs;
  reg     trig_q;

  // ---------------- queue pushes (c_clk) ----------------
  wire t_push = DUT.TRIG_PORT[0].trig_fifo_inst.push_i;
  wire d_push = DUT.DATA_PORT[0].data_fifo_inst.push_i;
  wire w_push = DUT.WAVE_PORT[0].wave_fifo_inst.push_i;
  always @(posedge cclk) if (rstn && count_pushes) begin
    if (!b_started && (t_push || d_push || w_push))
      $display("STALE %s: push into the %s queue before program B wrote anything, entry time %0d",
               scen, t_push ? "trigger" : d_push ? "data" : "wave", DUT.c_fifo_time_in_r);
    n_push += t_push + d_push + w_push;
  end

  // ---------------- output monitors (t_clk) ----------------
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

  // ---------------- stimulus ----------------
  // Present one port write in the next c_clk cycle.
  task automatic write_port(input int kind, input [31:0] t, input [167:0] v);  // 0 data, 1 trig, 2 wave
    @(posedge cclk); #1;
    port_we   = 1;
    pd        = '0;
    pd.p_time = t;
    pd.p_type = (kind != 2);
    pd.p_addr = (kind == 1) ? 6'b100000 : 6'b000000;
    pd.p_data = v;
  endtask
  task automatic push(input int kind, input [31:0] t, input [167:0] v);
    write_port(kind, t, v);
    @(posedge cclk); #1;
    port_we = 0;
  endtask

  // held: 0 none ("first"); 1..3 program A writes on data/trig/wave and the core stops
  // in the next cycle; 4 program A writes a trigger entry and the core runs 4 more cycles
  task automatic run_scenario(input string name, input int held, input bit log_it, output bit ok);
    int k;
    scen = name; logging = log_it;
    n_data = 0; n_tpop = 0; n_trise = 0; n_wave = 0; errs = 0; cyc = 0; n_push = 0;
    active = 0; b_started = 0; count_pushes = 0;
    time_en = 0; core_en = 0; core_rst = 0; port_we = 0;
    // full reset, time at 0
    @(posedge cclk); #1 rstn = 0;
    time_abs = 0;
    repeat (8) @(posedge cclk);
    #1 rstn = 1;
    repeat (20) @(posedge cclk);
    while (some_full) @(posedge cclk);      // XPM FIFOs out of reset
    repeat (100) @(posedge tclk);
    if (held != 0) begin
      // program A: one entry far in the future, written in the last core_en cycle
      @(posedge cclk); #1 core_en = 1;
      write_port(held == 4 ? 1 : held - 1, 60000, held == 3 ? 168'hAA : 168'd15);
      @(posedge cclk); #1 port_we = 0;      // the write is registered at this edge
      if (held == 4) begin repeat (4) @(posedge cclk); #1; end
      core_en = 0;                          // core paused or stopped
      repeat (20) @(posedge cclk);
      // PROC_START as qproc_ctrl does it: C_RST_RUN (core_rst until the queues
      // report full), C_RST_RUN_WAIT (until they do not), C_RUN (core_en); time reset
      #1 core_rst = 1;
      @(posedge tclk); #1 time_rst = 1;
      @(posedge tclk); #1 time_rst = 0;
      k = 0;
      while (!all_full && k < 64) begin @(posedge cclk); k++; end
      @(posedge cclk); #1 core_rst = 0;
      while (all_full) @(posedge cclk);
    end
    count_pushes = 1;
    @(posedge cclk); #1 core_en = 1;        // C_RUN
    repeat (4) @(posedge cclk);
    // program B
    b_started = 1;
    for (int j = 0; j < 12; j++) begin
      if (j < 6) push(0, 400 + 100*j, j + 1);
      push(1, 410 + 100*j, (j % 2) == 0);
      if (j < 6) push(2, 405 + 100*j, j + 1);
    end
    repeat (20) @(posedge cclk);
    trig_q = trig[0];
    @(posedge tclk); #1;
    active = 1; time_en = 1;
    repeat (2000) @(posedge tclk);
    #1 active = 0; time_en = 0;
    ok = (n_push == 24 && n_data == ND && n_tpop == NT && n_trise == NT/2 && n_wave == NW && errs == 0);
    $display("RESULT %s queue_pushes=%0d (24) data_beats=%0d (6) trigger_pops=%0d (12) trigger_rising_edges=%0d (6) wave_beats=%0d (6) order_errors=%0d -> %s",
             name, n_push, n_data, n_tpop, n_trise, n_wave, errs, ok ? "ok" : "FAIL");
  endtask

  initial begin
    bit ok;
    int nfail = 0;
    string names[5];
    names = '{"first", "held_data", "held_trig", "held_wave", "flushed"};
    fd = $fopen("events.txt", "w");
    pd = '0;
    #100000;
    for (int h = 0; h < 5; h++) begin
      run_scenario(names[h], h, h == 0 || h == 4, ok);
      if (!ok) nfail++;
    end
    $fclose(fd);
    if (nfail == 0) $display("PASS: no push held at a core stop reaches the next program (5 of 5 scenarios)");
    else            $display("FAIL: %0d of 5 scenarios: a push held at the core stop entered the next program's queue", nfail);
    $finish;
  end
endmodule
