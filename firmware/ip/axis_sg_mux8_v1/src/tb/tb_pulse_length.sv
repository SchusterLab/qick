// Self-checking bench for the pulse length of the control block (ctrl.sv) of axis_sg_mux8_v1
// and axis_sg_mixmux8_v1 (identical files).
//
// Each queued word has mask = word number, so the control outputs show which word is
// playing. With EXACT = 0 (the default of the EXACT_LENGTH parameter, and the behaviour of the
// block without the parameter) a word of nsamp n must give n+2 clocks of en_o = 1 with
// mask_o = its number; with EXACT = 1 exactly n clocks (3 for n < 3). Words are queued back to
// back and with gaps, lengths 1 to 13 (nsamp 0 is not used: it stalls the unmodified block).
// Every clock of en_o and mask_o is written to trace.txt so run_pulse_length.sh can show that
// EXACT = 0 is bit-identical to the unmodified block.
//
// Compile with -d UPSTREAM to instantiate a ctrl.sv without the EXACT_LENGTH parameter.
// EXACT is set with xelab -generic_top EXACT=1.
//
// FIFO stand-in: the IP's fifo.vhd behaviour (block RAM read port enabled by rd_en, so dout
// shows the popped word from the clock after the read and holds it while rd_en is low).
module tb;
   parameter EXACT = 0;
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
`ifdef UPSTREAM
   ctrl dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en), .fifo_empty_i(empty),
      .fifo_dout_i(dout), .mask_o(mask), .en_o(en));
`else
   ctrl #(.EXACT_LENGTH(EXACT)) dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en),
      .fifo_empty_i(empty), .fifo_dout_i(dout), .mask_o(mask), .en_o(en));
`endif

   // Expected mask per enabled clock.
   reg [7:0] expq [0:4095];
   integer qh = 0, qt = 0, nerr = 0, nchk = 0, id = 0, k, nplay;
   integer fb;

   function integer played(input integer n);
      if (EXACT) played = (n < 3) ? 3 : n;
      else       played = n + 2;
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
            $display("ERROR t=%0t %0d expected clocks not played within %0d clocks", $time, qt-qh, maxcyc);
            nerr = nerr + 1; qh = qt;
         end
      end
   endtask

   always @(negedge clk) if (rstn) begin
      $fdisplay(fb, "en %0d mask %0d", en, mask);
      if (en) begin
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

   integer i;
   initial begin
      fb = $fopen("trace.txt", "w");
      repeat (4) @(posedge clk); rstn = 1; repeat (4) @(posedge clk);
      push(3); push(3); push(4); push(1); push(10); push(2); push(5); drain(2000);
      repeat (7) @(posedge clk);
      for (i=0;i<12;i=i+1) push(3 + (i*7) % 11);
      drain(2000);
      push(3); repeat (2) @(posedge clk); push(4); repeat (5) @(posedge clk); push(3); drain(2000);
      push(1); push(2); push(1); push(6); drain(2000);
      repeat (20) @(posedge clk);
      $display("RESULT EXACT=%0d checked_clocks=%0d errors=%0d", EXACT, nchk, nerr);
      if (nerr == 0) $display("PASS"); else $display("FAIL");
      $fclose(fb);
      $finish;
   end
endmodule
