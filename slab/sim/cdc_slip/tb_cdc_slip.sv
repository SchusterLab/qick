// B29 bench: the tProc -> tile-0 generator crossing of the lab/stock block design (axis_cdcsync_v1:
// xpm_fifo_async, FWFT, 2 sync stages, written at the tProc timing clock, read at the DAC fabric
// clock), with the real clock ratio 430.08 : 599.04 MHz = 28 : 39 and a swept phase between them.
// One write every WR_EVERY tProc ticks (a multiple of 28, as a pulse grid of whole generator clocks);
// for each write: the number of read clocks from the write to the read side seeing the word (tvalid).
`timescale 1fs/1fs
module tb_cdc_slip;
   localparam integer U = 59620;            // fs; 28 * TW = 39 * TR exactly
   localparam integer TW = 39 * U;           // 2.32518 ns  (430.08 MHz)
   localparam integer TR = 28 * U;           // 1.66936 ns  (599.04 MHz)
   localparam integer WR_EVERY = 112;
   localparam integer NWR = 40;
   integer phase_fs;
   reg wr_clk = 0, rd_clk = 0, wr_rstn = 0, rd_rstn = 0, wr_en = 0;
   reg [7:0] din = 0;
   wire [7:0] dout; wire full, empty;
   fifo_dc_axi_xpm #(.B(8), .N(16)) dut (.wr_rstn(wr_rstn), .wr_clk(wr_clk), .rd_rstn(rd_rstn), .rd_clk(rd_clk),
      .wr_en(wr_en), .din(din), .rd_en(1'b1), .dout(dout), .full(full), .empty(empty));
   initial begin
      if (!$value$plusargs("phase=%d", phase_fs)) phase_fs = 0;
      forever #(TW/2) wr_clk = ~wr_clk;
   end
   initial begin
      #(phase_fs);
      forever #(TR/2) rd_clk = ~rd_clk;
   end
   // read-clock edge counter and the time of each edge
   integer rd_edges = 0; realtime t_wr [0:NWR-1]; integer seen = 0;
   always @(posedge rd_clk) begin
      rd_edges <= rd_edges + 1;
      if (rd_rstn && !empty) begin
         // word number dout arrives at this edge (FWFT: dout valid while !empty, consumed now)
         $display("W %0d %0d %.0f", phase_fs, dout, ($realtime - t_wr[dout]) );
         seen = seen + 1;
      end
   end
   integer i, k;
   initial begin
      repeat (40) @(posedge wr_clk);
      wr_rstn = 1; rd_rstn = 1;
      repeat (300) @(posedge wr_clk);
      // align to the 28-tick grid of the write clock (count from time 0)
      for (i = 0; i < NWR; i = i + 1) begin
         repeat (WR_EVERY - 2) @(posedge wr_clk);
         @(posedge wr_clk); #1; wr_en = 1; din = i; t_wr[i] = $realtime - 1;
         @(posedge wr_clk); #1; wr_en = 0;
      end
      repeat (200) @(posedge wr_clk);
      $finish;
   end
endmodule
