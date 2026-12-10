// Self-checking bench for the control block (ctrl.sv) of axis_sg_mux4_v1, v2 and v3 (identical files) with short pulses.
//
// Each queued word has mask = word number, so the control outputs show which word is
// playing: a word of nsamp n must give max(n,2) clocks of en_o = 1 with mask_o = its number, in
// order, and the queue must drain.
//
// Part A: pulses of 2, 1 and 0 clocks among longer ones. Before the fix a 2-clock pulse after
//         a pulse of another length plays until the 32-bit counter wraps (the first CNT_ST
//         clock compares with the previous word's length), and so do 1- and 0-clock pulses.
//         With the fix 2-clock pulses play 2 clocks, and 0 and 1 are played as 2.
// Part B: pulses of 3 or more clocks only (what the library sends), back to back and with
//         gaps. Every clock of part B is written to trace_b.txt, so run_short_pulse.sh can show
//         it is bit-identical between two versions of ctrl.sv (it runs part B alone, +ONLY_B,
//         for that comparison, since the old RTL stalls in part A).
//
// FIFO stand-in: the IP's fifo.vhd behaviour (block RAM read port enabled by rd_en, so dout
// shows the popped word from the clock after the read and holds it while rd_en is low).
module tb;
   reg clk = 0, rstn = 0;
   always #1 clk = ~clk;

   reg  [39:0] mem [0:255];
   integer rd = 0, wr = 0;
   wire empty = (rd == wr);
   wire rd_en;
   reg  [39:0] dout = 0;
   always @(posedge clk) begin
      if (rd_en) dout <= mem[rd[7:0]];
      if (rd_en & ~empty) rd <= rd + 1;
   end

   wire [7:0] mask; wire en;
   ctrl dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en), .fifo_empty_i(empty),
      .fifo_dout_i(dout), .mask_o(mask), .en_o(en));

   // Expected mask per enabled clock.
   reg [7:0] expq [0:4095];
   integer qh = 0, qt = 0, nerr = 0, nchk = 0, id = 0, k, nplay;
   reg checking = 1, part_b = 0;
   integer fb;

   function integer played(input integer n);
      played = (n < 2) ? 2 : n;
   endfunction

   task push(input integer n);
      begin
         id = id + 1;
         mem[wr[7:0]] = {id[7:0], n[31:0]};
         nplay = played(n);
         for (k=0;k<nplay;k=k+1) begin expq[qt] = id[7:0]; qt = qt + 1; end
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
      if (part_b) $fdisplay(fb, "en %0d mask %0d", en, mask);
      if (en && checking) begin
         if (qh >= qt) begin
            if (nerr < 10) $display("ERROR t=%0t extra clock: mask %0d", $time, mask);
            nerr = nerr + 1;
         end else begin
            nchk = nchk + 1;
            if (mask !== expq[qh]) begin
               if (nerr < 10) $display("ERROR t=%0t got mask %0d, expected %0d", $time, mask, expq[qh]);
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

      // Part A (skipped with +ONLY_B).
      if (!$test$plusargs("ONLY_B")) begin
      push(3); push(2); push(2); push(4); push(2); push(3); push(2); push(5); push(3);
      drain(2000);
      push(6); push(2); drain(2000);       // a 2 after a gap, after a long one
      push(2); push(7); drain(2000);       // a long one after a 2
      push(3); push(1); push(4); push(0); push(2); push(1); push(5); drain(2000);
      end
      na = nerr;
      $display("PART A: %0d errors", na);

      // Part B: 3 clocks or more only.
      part_b = 1;
      push(3); push(3); push(4); push(3); push(10); push(3); push(5); drain(2000);
      repeat (7) @(posedge clk);
      for (i=0;i<12;i=i+1) push(3 + (i*7) % 11);
      drain(2000);
      push(3); repeat (2) @(posedge clk); push(4); repeat (5) @(posedge clk); push(3); drain(2000);
      push(4); push(3); drain(2000);
      repeat (20) @(posedge clk);
      $display("PART B (3 clocks or more): %0d errors", nerr - na);
      $display("RESULT checked_clocks=%0d errors=%0d", nchk, nerr);
      if (nerr == 0) $display("PASS"); else $display("FAIL");
      $fclose(fb);
      $finish;
   end
endmodule
