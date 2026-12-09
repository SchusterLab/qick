// Self-checking bench for the control block (ctrl.sv) of axis_signal_gen_v4 and
// axis_signal_gen_v5 (same ports and state machine) with short pulses.
//
// Each queued word has gain = word number and addr = 100 * word number, so the control
// outputs show which word is playing: a word of nsamp n must give max(n,2) clocks of en_o = 1
// with gain_o = id and mem_addr_o = 100*id, 100*id+1, ... in order, and the queue must drain.
//
// Part A: pulses of 2, 1 and 0 clocks among longer ones. Before the fix a 2-clock pulse after
//         a pulse of another length plays until the 32-bit counter wraps (the first CNT_ST
//         clock compares with the previous word's length), and so do 1- and 0-clock pulses.
//         With the fix 2-clock pulses play 2 clocks, and 0 and 1 are played as 2.
// Part B: pulses of 3 or more clocks only (what the library sends), back to back and with
//         gaps, ending with a periodic word. Every clock of part B is written to trace_b.txt,
//         so run_short_pulse.sh can show it is bit-identical between two versions of ctrl.sv
//         (it runs part B alone, +ONLY_B, for that comparison, since the old RTL stalls in A).
//
// FIFO stand-in: the IP's fifo.vhd behaviour (block RAM read port enabled by rd_en, so dout
// shows the popped word from the clock after the read and holds it while rd_en is low).
module tb;
   localparam N_DDS = 16;
   reg clk = 0, rstn = 0;
   always #1 clk = ~clk;

   reg  [159:0] mem [0:255];
   integer rd = 0, wr = 0;
   wire empty = (rd == wr);
   wire rd_en;
   reg  [159:0] dout = 0;
   always @(posedge clk) begin
      if (rd_en) dout <= mem[rd[7:0]];
      if (rd_en & ~empty) rd <= rd + 1;
   end

   wire [N_DDS*72-1:0] dds_ctrl; wire [15:0] addr, gain; wire [1:0] src; wire stdy, en;
   ctrl #(.N(16), .N_DDS(N_DDS)) dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en),
      .fifo_empty_i(empty), .fifo_dout_i(dout), .dds_ctrl_o(dds_ctrl), .mem_addr_o(addr),
      .gain_o(gain), .src_o(src), .stdy_o(stdy), .en_o(en));

   // Expected (gain, addr) per enabled clock.
   reg [31:0] expq [0:4095];
   integer qh = 0, qt = 0, nerr = 0, nchk = 0, id = 0, k, nplay;
   reg checking = 1, part_b = 0;
   integer fb;

   task push(input integer n, input integer periodic);
      begin
         id = id + 1;
         mem[wr[7:0]] = 0;
         mem[wr[7:0]][31:0]    = 32'h01000000 * id;   // pinc
         mem[wr[7:0]][63:32]   = 32'h00100000 * id;   // phase
         mem[wr[7:0]][79:64]   = 100*id;              // addr
         mem[wr[7:0]][111:96]  = id;                  // gain
         mem[wr[7:0]][143:128] = n;                   // nsamp
         mem[wr[7:0]][145:144] = id % 3;              // outsel
         mem[wr[7:0]][146]     = periodic;            // mode
         mem[wr[7:0]][147]     = id % 2;              // stdysel
         nplay = (n < 2) ? 2 : n;
         if (!periodic) for (k=0;k<nplay;k=k+1) begin expq[qt] = {id[15:0], 16'(100*id+k)}; qt = qt + 1; end
         @(negedge clk); wr = wr + 1;
      end
   endtask

   task drain(input integer maxcyc);   // wait until all expected clocks are seen, or timeout
      integer c;
      begin
         c = 0;
         while (qh < qt && c < maxcyc) begin @(posedge clk); c = c + 1; end
         repeat (20) @(posedge clk);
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
      repeat (4) @(posedge clk); rstn = 1; repeat (4) @(posedge clk);

      // Part A: short pulses, back to back (skipped with +ONLY_B).
      if (!$test$plusargs("ONLY_B")) begin
      push(3,0); push(2,0); push(2,0); push(4,0); push(2,0); push(3,0); push(2,0); push(5,0); push(3,0);
      drain(2000);
      push(6,0); push(2,0); drain(2000);       // a 2 after a gap, after a long one
      push(2,0); push(7,0); drain(2000);       // a long one after a 2
      push(3,0); push(1,0); push(4,0); push(0,0); push(2,0); push(1,0); push(5,0); drain(2000);
      end
      na = nerr;
      $display("PART A (pulses of 2, 1, 0 clocks): %0d errors", na);

      // Part B: 3 clocks or more only.
      part_b = 1;
      push(3,0); push(3,0); push(4,0); push(3,0); push(10,0); push(3,0); push(5,0); drain(2000);
      repeat (7) @(posedge clk);
      for (i=0;i<12;i=i+1) push(3 + (i*7) % 11, 0);
      drain(2000);
      push(3,0); repeat (2) @(posedge clk); push(4,0); repeat (5) @(posedge clk); push(3,0); drain(2000);
      push(4,0); push(3,0); drain(2000);
      checking = 0;
      push(5,1);                                // periodic: replays until the end
      repeat (60) @(posedge clk);
      $display("PART B (3 clocks or more): %0d errors", nerr - na);
      $display("RESULT checked_clocks=%0d errors=%0d", nchk, nerr);
      if (nerr == 0) $display("PASS"); else $display("FAIL");
      $fclose(fb);
      $finish;
   end
endmodule
