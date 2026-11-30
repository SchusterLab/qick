// Bench for the conductor candidates: one core (cond_core, chosen at compile time by
// the wrapper file) on cond_sys. The program image is +img=FILE (hex words). Result
// bits come from +stim=FILE: one line per result, "DELAY VALUE" (hex value); the
// result is set DELAY clocks after the program writes RES_ACK. Every accepted data
// access, result, command, mark and the end go to +log=FILE with the clock count.
`timescale 1ns/1ps
module tb_cond;
  logic clk = 0, rst = 1;
  always #1 clk = ~clk;

  logic i_req, i_gnt, i_rvalid, d_req, d_we, d_gnt, d_rvalid;
  logic [31:0] i_addr, i_rdata, d_addr, d_wdata, d_rdata;
  logic [3:0] d_be;
  logic res_set, res_valid, cmd_valid, mark_valid, done;
  logic [15:0] res_bits;
  logic [31:0] cmd_word, cmd_time, mark_word, time_now;

  cond_core dut (.*);
  cond_sys #(.AW(22)) sys (.*);

  string img, stim, logf, sigf;
  logic [31:0] sig_b, sig_e;
  int fd_log, fd_stim;
  longint cyc = 0;
  int maxcyc, itrace;
  logic [31:0] mode;
  initial begin
    if (!$value$plusargs("img=%s", img)) $fatal(1, "+img");
    if (!$value$plusargs("stim=%s", stim)) stim = "";
    if (!$value$plusargs("log=%s", logf)) logf = "sim.log";
    if (!$value$plusargs("maxcyc=%d", maxcyc)) maxcyc = 2000000;
    if (!$value$plusargs("mode=%d", mode)) mode = 0;
    if (!$value$plusargs("sig=%s", sigf)) sigf = "";
    itrace = $test$plusargs("itrace");
    if (!$value$plusargs("sig_begin=%h", sig_b)) sig_b = 0;
    if (!$value$plusargs("sig_end=%h", sig_e)) sig_e = 0;
    $readmemh(img, sys.ram);
    fd_log = $fopen(logf, "w");
    fd_stim = (stim != "") ? $fopen(stim, "r") : 0;
    repeat (5) @(posedge clk);
    rst <= 0;
  end

  // result sequencing
  int armed = 0, wait_n = 0, have_next = 0;
  int nd; logic [15:0] nv;
  task automatic load_next();
    have_next = 0;
    if (fd_stim != 0 && !$feof(fd_stim)) begin
      if ($fscanf(fd_stim, "%d %h\n", nd, nv) == 2) have_next = 1;
    end
  endtask

  always @(posedge clk) begin
    cyc <= cyc + 1;
    res_set <= 1'b0;
    if (!rst) begin
      if (d_req && d_gnt)
        $fwrite(fd_log, "D %0d %0d %h %h %h\n", cyc, d_we, d_addr, d_wdata, d_be);
      if (itrace && i_req && i_gnt) $fwrite(fd_log, "I %0d %h\n", cyc, i_addr);
`ifdef RQ_MOD
      // RISC-Q: an instruction leaving the execute stage (for the timing model check)
`ifdef RQ_SHORT
      if (itrace && dut.core.pipeline_ctrl3_down_isFiring)
        $fwrite(fd_log, "X %0d %h\n", cyc, dut.core.pipeline_ctrl3_down_PC);
`else
      if (itrace && dut.core.pipeline_ctrl4_down_isFiring)
        $fwrite(fd_log, "X %0d %h\n", cyc, dut.core.pipeline_ctrl4_down_PC);
`endif
`endif
      if (d_rvalid) $fwrite(fd_log, "R %0d %h\n", cyc, d_rdata);
      if (cmd_valid) $fwrite(fd_log, "C %0d %h %h\n", cyc, cmd_word, cmd_time);
      if (mark_valid) $fwrite(fd_log, "M %0d %h\n", cyc, mark_word);
      if (res_set) $fwrite(fd_log, "S %0d %h\n", cyc, res_bits);
      // RES_ACK write arms the next result
      if (d_req && d_gnt && d_we && d_addr == 32'h1000_0014) begin
        load_next();
        if (have_next) begin armed = 1; wait_n = nd; end
      end else if (armed) begin
        if (wait_n <= 0) begin res_set <= 1'b1; res_bits <= nv; armed = 0; end
        else wait_n--;
      end
      if (done) begin
        $fwrite(fd_log, "E %0d\n", cyc);
        if (sigf != "") begin   // signature dump (architecture tests): one word per line
          int fs;
          fs = $fopen(sigf, "w");
          for (logic [31:0] a = sig_b; a < sig_e; a += 4) $fwrite(fs, "%h\n", sys.ram[a[21:2]]);
          $fclose(fs);
        end
        $fclose(fd_log);
        $finish;
      end
      if (cyc > maxcyc) begin
        $fwrite(fd_log, "T %0d\n", cyc);
        $fclose(fd_log);
        $finish;
      end
    end
  end
endmodule
