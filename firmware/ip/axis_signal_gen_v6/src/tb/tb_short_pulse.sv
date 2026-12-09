// Self-checking bench for the control block of axis_signal_gen_v6 (ctrl_sg_v6.sv) with short
// pulses, using the IP's own FIFO (firmware/hdl/fifo_xpm.sv, as in signal_gen_top.v).
//
// Each queued word has gain = word number and addr = 100 * word number, so the control
// outputs show which word is playing: a word of nsamp n must give max(n,2) clocks of en_o = 1
// with gain_o = id and mem_addr_o = 100*id, 100*id+1, ... in order, and the queue must drain.
//
// Part A: words of nsamp 1 and 0 among longer ones (before the fix they play until the 16-bit
//         counter wraps, 65536/65537 clocks, and hold up the queue; with the fix they play for
//         2 clocks, the shortest pulse this block produces).
// Part B: words of 2 clocks or more only (the library sends 3 or more), back to back and with
//         gaps, ending with a periodic word. Every clock of part B (en, gain, addr, src, stdy
//         and the DDS control word of lane 0) is written to trace_b.txt, so run_short_pulse.sh
//         can show that it is bit-identical between two versions of ctrl_sg_v6.sv (part B is
//         run alone, +ONLY_B, for that, since the old RTL stalls in part A).
module tb;
   localparam N_DDS = 4;
   reg clk = 0, rstn = 0;
   always #1 clk = ~clk;

   reg          wr_en = 0;
   reg  [159:0] din = 0;
   wire         rd_en, empty, full;
   wire [159:0] dout;
   fifo_xpm #(.B(160), .N(256)) fifo_i (.rstn(rstn), .clk(clk), .wr_en(wr_en), .din(din),
      .rd_en(rd_en), .dout(dout), .full(full), .empty(empty));

   wire [N_DDS*72-1:0] dds_ctrl; wire [15:0] addr, gain; wire [1:0] src; wire stdy, en;
   ctrl_sg_v6 #(.N(16), .N_DDS(N_DDS)) dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en),
      .fifo_empty_i(empty), .fifo_dout_i(dout), .dds_ctrl_o(dds_ctrl), .mem_addr_o(addr),
      .gain_o(gain), .src_o(src), .stdy_o(stdy), .en_o(en));

   // Expected (gain, addr) per enabled clock.
   reg [31:0] expq [0:8191];
   integer qh = 0, qt = 0, nerr = 0, nchk = 0, id = 0, k, nplay;
   reg checking = 1, part_b = 0;
   integer fb;

   // All stimulus is applied at negedges; consecutive push calls write on consecutive clocks.
   task push(input integer n, input integer periodic);
      begin
         id = id + 1;
         din = 0;
         din[31:0]    = 32'h01000000 * id;   // pinc
         din[63:32]   = 32'h00100000 * id;   // phase
         din[79:64]   = 100*id;              // addr
         din[111:96]  = id;                  // gain
         din[143:128] = n;                   // nsamp
         din[145:144] = id % 3;              // outsel
         din[146]     = periodic;            // mode
         din[147]     = id % 2;              // stdysel
         nplay = (n < 2) ? 2 : n;
         if (!periodic) for (k=0;k<nplay;k=k+1) begin expq[qt] = {id[15:0], 16'(100*id+k)}; qt = qt + 1; end
         wr_en = 1; @(negedge clk); wr_en = 0;
      end
   endtask

   task drain(input integer maxcyc);   // wait until all expected clocks are seen, or timeout
      integer c;
      begin
         c = 0;
         while (qh < qt && c < maxcyc) begin @(negedge clk); c = c + 1; end
         repeat (20) @(negedge clk);
         if (qh < qt) begin
            $display("ERROR t=%0t %0d expected clocks not played within %0d clocks (stalled)", $time, qt-qh, maxcyc);
            nerr = nerr + 1; qh = qt;
         end
      end
   endtask

   always @(negedge clk) if (rstn) begin
      if (part_b) $fdisplay(fb, "en %0d gain %0d addr %0d src %0d stdy %0d dds0 %h", en, gain, addr, src, stdy, dds_ctrl[71:0]);
      if (en && checking) begin
         if (qh >= qt) begin
            if (nerr < 10) $display("ERROR t=%0t extra clock: gain %0d addr %0d", $time, gain, addr);
            nerr = nerr + 1;
         end else begin
            nchk = nchk + 1;
            if ({gain, addr} !== expq[qh]) begin
               if (nerr < 10) $display("ERROR t=%0t got gain %0d addr %0d, expected gain %0d addr %0d",
                                       $time, gain, addr, expq[qh][31:16], expq[qh][15:0]);
               nerr = nerr + 1;
            end
            qh = qh + 1;
         end
      end
   end

   integer i, na;
   initial begin
      fb = $fopen("trace_b.txt", "w");
      repeat (4) @(negedge clk); rstn = 1; repeat (20) @(negedge clk);

      // Part A: nsamp 1 and 0 (skipped with +ONLY_B).
      if (!$test$plusargs("ONLY_B")) begin
      push(3,0); push(1,0); push(4,0); push(0,0); push(2,0); push(1,0); push(1,0); push(5,0);
      drain(2000);
      push(6,0); push(0,0); drain(2000);       // after a gap
      push(1,0); push(7,0); drain(2000);
      end
      na = nerr;
      $display("PART A (nsamp 0 and 1): %0d errors", na);

      // Part B: 2 clocks or more only.
      part_b = 1;
      push(3,0); push(3,0); push(4,0); push(2,0); push(10,0); push(3,0); push(5,0); push(2,0); push(2,0);
      drain(2000);
      repeat (7) @(negedge clk);
      for (i=0;i<12;i=i+1) push(3 + (i*7) % 11, 0);
      drain(2000);
      push(3,0); repeat (2) @(negedge clk); push(4,0); repeat (5) @(negedge clk); push(3,0); drain(2000);
      push(4,0); push(3,0); drain(2000);
      checking = 0;
      push(5,1);                                // periodic: replays until the end
      repeat (60) @(negedge clk);
      $display("PART B (2 clocks or more): %0d errors", nerr - na);
      $display("RESULT checked_clocks=%0d errors=%0d", nchk, nerr);
      if (nerr == 0) $display("PASS"); else $display("FAIL");
      $fclose(fb);
      $finish;
   end
endmodule
