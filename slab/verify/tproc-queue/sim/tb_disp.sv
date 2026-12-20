`timescale 1ps/1ps
`include "_qproc_defines.svh"
// Vector replay of the tProc v2 dispatcher (qproc_dispatcher alone, lab
// sources with LATE_FLAG) against the Lean model (slab/verify/tproc-queue,
// TprocQueue/Late.lean, exported by `lake exe vectors`).
//
// t_clk 430.08 MHz, c_clk = t_clk/2 with aligned rising edges (as in
// slab/sim/fifo_overflow/tb.sv). FIFO_DEPTH 4, FIFO_GUARD 5, 2 trigger ports,
// 1 data port, 1 wave port. The core is replaced by the vector: core_en is
// held at 1 and the vector says when port_we is presented.
//
// vectors.txt: for each run a line "RUN <k> <ncycles>", then one line per
// t_clk cycle:  ten dt rdy we cls time crst
//   ten   time_en in this cycle
//   dt    time_abs_i of the next cycle minus that of this one
//   rdy   m_axis_tready of wave port 0 in this cycle
//   we    present a push (port_we) in the c_clk cycle starting here (even cycles only)
//   cls   0 trigger port 0, 1 data port 0, 2 wave port 0
//   time  entry time (out_port_data.p_time; c_time_ref_dt is 0)
//   crst  core_rst in the c_clk cycle starting here
// Every run starts from a full reset (both clock domains), time_abs_i = 0.
// out.txt: per run "RUN k", then "P <cycle> <cls> <time_abs_i>" for each pop
// (trig_pop/data_pop/wave_pop of port 0), "O <cycle> <cls> <time_abs_i>" for
// the cycle the port output register changes, and at the end
// "END <late flags {wave,data,trig}> <first late>".
module tb;
  localparam integer T_HALF = 1163;   // integer ps, so that c_clk does not drift against t_clk
  reg tclk = 0, cclk = 0;
  always #(T_HALF) tclk = ~tclk;
  // c_clk rises together with every other t_clk rising edge
  initial begin #(T_HALF); forever begin cclk = ~cclk; #(2*T_HALF); end end
  reg rstn = 0;

  localparam NT = 2, ND = 1, NW = 1;
  reg          core_en = 0, core_rst = 0, time_en = 0, time_rst = 0;
  reg  [47:0]  time_abs = 0;
  reg          port_we = 0;
  PORT_DT      pdt;
  wire         trig  [NT];
  wire         dvalid[ND];
  wire [7:0]   ddata [ND];
  wire [167:0] wdata [NW];
  wire         wvalid[NW];
  reg          wready[NW];
  wire         all_full, some_full, stall;
  wire [2:0]   ovf, late;
  wire [7:0]   late_first;

  qproc_dispatcher #(
    .FIFO_DEPTH(4), .IN_PORT_QTY(1), .OUT_TRIG_QTY(NT), .OUT_DPORT_QTY(ND),
    .OUT_DPORT_DW(8), .OUT_WPORT_QTY(NW), .FIFO_GUARD(5)
  ) DUT (
    .c_clk_i(cclk), .c_rst_ni(rstn), .t_clk_i(tclk), .t_rst_ni(rstn),
    .core_en(core_en), .core_rst(core_rst), .time_en(time_en), .time_rst(time_rst),
    .c_time_ref_dt(48'd0), .time_abs_i(time_abs),
    .port_we(port_we), .out_port_data(pdt),
    .all_fifo_full(all_full), .some_fifo_full(some_full), .fifo_stall(stall),
    .fifo_ovf(ovf), .t_late(late), .t_late_first(late_first),
    .port_trig_o(trig), .port_tvalid_o(dvalid), .port_tdata_o(ddata),
    .m_axis_tdata(wdata), .m_axis_tvalid(wvalid), .m_axis_tready(wready),
    .fifo_dt_do(), .axi_fifo_do(), .c_fifo_do(), .t_fifo_do()
  );

  integer fin, fout, k, ncyc, n, r;
  integer ten, rdy, we, cls, crst;
  longint dt, tm;
  string tag;
  reg trig_q, dval_q, wval_q;
  reg [47:0] t_now;

  // sample at the end of each t_clk cycle (just before the next rising edge)
  task automatic sample(input integer cyc);
    if (DUT.trig_pop[0]) $fdisplay(fout, "P %0d 0 %0d", cyc, time_abs);
    if (DUT.data_pop[0]) $fdisplay(fout, "P %0d 1 %0d", cyc, time_abs);
    if (DUT.wave_pop[0]) $fdisplay(fout, "P %0d 2 %0d", cyc, time_abs);
  endtask
  task automatic outputs(input integer cyc);   // after the rising edge that ends cyc-1
    if (trig[0] !== trig_q)  $fdisplay(fout, "O %0d 0 %0d", cyc, time_abs);
    if (dvalid[0] && !dval_q) $fdisplay(fout, "O %0d 1 %0d", cyc, time_abs);
    if (wvalid[0] && !wval_q) $fdisplay(fout, "O %0d 2 %0d", cyc, time_abs);
    trig_q = trig[0]; dval_q = dvalid[0]; wval_q = wvalid[0];
  endtask

  initial begin
    wready[0] = 1;
    pdt = '0;
    fin  = $fopen("vectors.txt", "r");
    fout = $fopen("out.txt", "w");
    while ($fscanf(fin, "%s %d %d", tag, k, ncyc) == 3) begin
      // full reset, time stopped at 0
      @(posedge tclk); #1;
      rstn = 0; core_en = 0; time_en = 0; time_abs = 0; port_we = 0; core_rst = 0;
      repeat (8) @(posedge tclk);
      #1 rstn = 1;
      repeat (200) @(posedge tclk);           // XPM FIFOs leave reset
      @(posedge cclk); #1;                    // cycle 0 starts on a c_clk edge
      core_en = 1;
      trig_q = trig[0]; dval_q = dvalid[0]; wval_q = wvalid[0];
      $fdisplay(fout, "RUN %0d", k);
      for (n = 0; n < ncyc; n++) begin
        r = $fscanf(fin, "%d %d %d %d %d %d %d", ten, dt, rdy, we, cls, tm, crst);
        time_en = ten;
        wready[0] = rdy;
        if (n % 2 == 0) begin
          port_we = we;
          core_rst = crst;
          pdt = '0;
          pdt.p_time = tm[31:0];
          pdt.p_data = 168'd1;
          case (cls)
            0: begin pdt.p_type = 1; pdt.p_addr = 6'b100000; end
            1: begin pdt.p_type = 1; pdt.p_addr = 6'b000000; end
            default: begin pdt.p_type = 0; pdt.p_addr = 6'd0; end
          endcase
        end
        @(negedge tclk);
        sample(n);
        @(posedge tclk); #1;
        time_abs = time_abs + dt;
        outputs(n + 1);
      end
      port_we = 0; time_en = 0;
      repeat (4) @(posedge tclk);
      #1 $fdisplay(fout, "END %03b %08b", late, late_first);
    end
    $fclose(fout);
    $finish;
  end
endmodule
