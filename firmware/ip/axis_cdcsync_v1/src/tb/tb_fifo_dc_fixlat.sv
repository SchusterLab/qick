// Testbench for fifo_dc_fixlat.
//
// MODE 0: latency against the write phase.  The two clocks are locked with the ratio of the ZCU216 standard firmware
//   (tProc timing clock 430.08 MHz, generator clock 599.04 MHz: 39 read clocks in 28 write clocks).  For each of the
//   28 phases of the write edge within the read clock, words are written 140 write clocks apart, so every word is
//   written at the same phase and must come out with the same latency.  Each crossing wire gets its own delay.  A plain
//   Gray-pointer read side (two-stage synchroniser on the same delayed pointer bits) is watched next to the FIFO: its
//   latency depends on the word index wherever the write edge falls between the arrival times of two pointer bits.
// MODE 1: random traffic (bursts of back-to-back writes, random read enable), any pair of clock periods.  Every word
//   must come out once, in order.
`timescale 1fs/1fs

module tb_fifo_dc_fixlat;

parameter MODE  = 0;
parameter TW    = 39*59620;       // write clock period, fs (430.08 MHz); even
parameter TR    = 28*59620;       // read clock period, fs (599.04 MHz); even
parameter SEED  = 1;
parameter SKEW  = 600000;         // largest delay difference between crossing wires, fs
parameter NWORD = 20000;          // MODE 1: words

localparam B = 32, N = 16, AW = 4;

reg wr_clk = 0, rd_clk = 0, wr_rstn = 0, rd_rstn = 0;
reg wr_en = 0, rd_en = 0;
reg  [B-1:0] din = 0;
wire [B-1:0] dout;
wire full, empty;

always #(TW/2) wr_clk = ~wr_clk;
initial begin #(TR/4); forever #(TR/2) rd_clk = ~rd_clk; end

fifo_dc_fixlat #(.B(B), .N(N)) dut
   (.wr_rstn(wr_rstn), .wr_clk(wr_clk), .rd_rstn(rd_rstn), .rd_clk(rd_clk),
    .wr_en(wr_en), .din(din), .rd_en(rd_en), .dout(dout), .full(full), .empty(empty));

// Delay on each crossing wire.
integer dly_g [0:AW];
integer dly_t;
reg [AW:0] gd = 0;
reg        td = 0;
genvar gi;
generate
   for (gi = 0; gi <= AW; gi = gi + 1) begin : GEN_dly
      always @(dut.wgray[gi]) gd[gi] <= #(dly_g[gi]) dut.wgray[gi];
   end
endgenerate
always @(dut.wtgl) td <= #(dly_t) dut.wtgl;
initial begin
   force dut.wgray_cdc = gd;
   force dut.wtgl_cdc  = td;
end

// Plain Gray-pointer read side on the same wires.
reg [AW:0] g1 = 0, g2 = 0, g3 = 0;
always @(posedge rd_clk) begin g1 <= gd; g2 <= g1; g3 <= g2; end

// Records.
longint t_wr [$], t_out [$], t_ref [$];
reg [B-1:0] exp_q [$];
integer n_out = 0, n_err = 0, n_wr = 0;

always @(posedge wr_clk) if (wr_en & ~full) begin
   t_wr.push_back($time); exp_q.push_back(din); n_wr = n_wr + 1;
end
always @(posedge rd_clk) begin
   if (g2 != g3) t_ref.push_back($time);
   if (~empty & rd_en) begin
      t_out.push_back($time);
      if (exp_q.size() == 0) begin n_err = n_err + 1; $display("ERROR: word with nothing written, %h", dout); end
      else if (exp_q[0] !== dout) begin n_err = n_err + 1; if (n_err < 10) $display("ERROR: got %h expected %h", dout, exp_q[0]); end
      if (exp_q.size() != 0) void'(exp_q.pop_front());
      n_out = n_out + 1;
   end
end

integer seed, i, ph, nbad_dut, nbad_ref, set;
longint l0, l, lmin, lmax, rmin, rmax;
integer lat_dut [0:27], spread_ref [0:27];

task automatic reset_all;
   begin
      wr_en = 0; rd_en = 0; wr_rstn = 0; rd_rstn = 0;
      repeat (20) @(posedge wr_clk);
      t_wr.delete(); t_out.delete(); t_ref.delete(); exp_q.delete();
      wr_rstn = 1; rd_rstn = 1;
      repeat (20) @(posedge wr_clk);
   end
endtask

task automatic set_delays (input integer how);
   integer k;
   begin
      // 137 fs keeps delayed edges off the read clock edges.
      for (k = 0; k <= AW; k = k + 1)
         dly_g[k] = 100137 + ((how == 0) ? 0 : (how == 1) ? ((k == 0) ? 420000 : 0) : ($unsigned($random(seed)) % SKEW));
      dly_t = 100137 + ((how < 2) ? 0 : ($unsigned($random(seed)) % SKEW));
   end
endtask

initial begin
   seed = SEED;
   if (MODE == 0) begin
      for (set = 0; set < 6; set = set + 1) begin
         set_delays(set);
         nbad_dut = 0; nbad_ref = 0;
         for (ph = 0; ph < 28; ph = ph + 1) begin
            reset_all();
            rd_en = 1;
            repeat (ph + 1) @(posedge wr_clk);
            for (i = 0; i < 80; i = i + 1) begin
               @(negedge wr_clk); wr_en = 1; din = {ph[7:0], i[23:0]};
               @(negedge wr_clk); wr_en = 0;
               repeat (139) @(posedge wr_clk);
            end
            repeat (40) @(posedge wr_clk);
            if (t_out.size() != 80 || t_ref.size() != 80) begin n_err = n_err + 1; $display("ERROR: phase %0d: %0d out, %0d ref", ph, t_out.size(), t_ref.size()); end
            else begin
               lmin = t_out[0] - t_wr[0]; lmax = lmin; rmin = t_ref[0] - t_wr[0]; rmax = rmin;
               for (i = 1; i < 80; i = i + 1) begin
                  l = t_out[i] - t_wr[i]; if (l < lmin) lmin = l; if (l > lmax) lmax = l;
                  l = t_ref[i] - t_wr[i]; if (l < rmin) rmin = l; if (l > rmax) rmax = l;
               end
               if (lmax != lmin) nbad_dut = nbad_dut + 1;
               if (rmax != rmin) nbad_ref = nbad_ref + 1;
               lat_dut[ph] = lmin; spread_ref[ph] = rmax - rmin;
            end
         end
         $display("delays [fs] gray %0d %0d %0d %0d %0d toggle %0d: phases (of 28) with a latency that depends on the word: fifo_dc_fixlat %0d, Gray pointer %0d",
                  dly_g[0], dly_g[1], dly_g[2], dly_g[3], dly_g[4], dly_t, nbad_dut, nbad_ref);
         if (nbad_dut != 0) n_err = n_err + 1;
      end
      $display("latency of the last set, write edge to the read clock edge that takes the word, per phase [ps]:");
      for (ph = 0; ph < 28; ph = ph + 1) $write(" %0d", lat_dut[ph] / 1000);
      $display("");
   end
   else begin
      set_delays(2);
      reset_all();
      fork
         begin : writer
            integer burst, gap, sent;
            sent = 0;
            while (sent < NWORD) begin
               burst = 1 + ($unsigned($random(seed)) % 6);
               while (burst > 0 && sent < NWORD) begin
                  @(negedge wr_clk);
                  if (~full) begin wr_en = 1; din = $unsigned($random(seed)); sent = sent + 1; burst = burst - 1; end
                  else wr_en = 0;
               end
               @(negedge wr_clk); wr_en = 0;
               gap = $unsigned($random(seed)) % 12;
               repeat (gap) @(posedge wr_clk);
            end
            @(negedge wr_clk); wr_en = 0;
         end
         begin : reader
            forever begin @(negedge rd_clk); rd_en = ($unsigned($random(seed)) % 4) != 0; end
         end
      join_any
      repeat (400) @(posedge rd_clk);
      disable reader;
      $display("random traffic TW %0d fs TR %0d fs: written %0d, read %0d, left %0d", TW, TR, n_wr, n_out, exp_q.size());
      if (n_out != NWORD || exp_q.size() != 0) n_err = n_err + 1;
   end
   if (n_err == 0) $display("TEST PASSED"); else $display("TEST FAILED: %0d errors", n_err);
   $finish;
end

endmodule
