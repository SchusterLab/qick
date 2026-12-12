// Theorem 1 ("never hangs") for ctrl_sg_v6, stated on the block's ports only.
//
// The block is accepting while fifo_rd_en_o = 1 (READ_ST). Let n be the nsamp field
// (fifo_dout_i[143:128]) on the last clock the block was accepting. Then, from any
// reachable state after reset, for every input sequence (fifo_empty_i and all 160 bits
// of fifo_dout_i free on every clock, any mode / outsel / stdysel / phrst):
//   (a) fifo_rd_en_o is never low for more than max(n,2)-1 consecutive clocks, and
//   (b) every low run lasts exactly max(n,2)-1 clocks,
// i.e. a word of nsamp n occupies the block for exactly max(n,2) clocks and then the block
// accepts again. The bound does not depend on later inputs: CNT_ST ignores its inputs.
// DUT is ctrl_sg_v6_fix or ctrl_sg_v6_orig (set with -D DUT=...).
module thm1 #(parameter N = 16, parameter N_DDS = 16) (
   input          clk,
   input          rstn,
   input          fifo_empty_i,
   input [159:0]  fifo_dout_i
);
   wire               rd_en;
   wire [N_DDS*72-1:0] dds_ctrl;
   wire [N-1:0]       addr;
   wire [15:0]        gain;
   wire [1:0]         src;
   wire               stdy, en;

   `DUT #(.N(N), .N_DDS(N_DDS)) dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en),
      .fifo_empty_i(fifo_empty_i), .fifo_dout_i(fifo_dout_i), .dds_ctrl_o(dds_ctrl),
      .mem_addr_o(addr), .gain_o(gain), .src_o(src), .stdy_o(stdy), .en_o(en));

   // Environment: reset on the first clock only, then never again.
   reg init = 1'b1;
   always @(posedge clk) init <= 1'b0;
   always @(*) assume (rstn == !init);

   // Observer: nsamp of the last accepting clock, and the length of the current low run.
   reg [15:0] n_last = 16'd0;
   reg [16:0] low = 17'd0;            // low clocks before this one (saturates)
   always @(posedge clk) begin
      if (!rstn) begin
         n_last <= 16'd0;
         low    <= 17'd0;
      end else begin
         if (rd_en) n_last <= fifo_dout_i[143:128];
         low <= rd_en ? 17'd0 : (&low ? low : low + 17'd1);
      end
   end
   wire [16:0] limit = (n_last < 16'd2) ? 17'd1 : {1'b0, n_last} - 17'd1;

   always @(*) if (!init && rstn) begin
      if (!rd_en)          assert (low + 17'd1 <= limit);   // (a) bounded
      if (rd_en && low != 0) assert (low == limit);         // (b) exact
   end

`ifdef STRENGTHEN
   // Induction strengthening for k-induction (smtbmc). Refers to the DUT's internal state and
   // counter by hierarchical name (needs the slang front end); PDR does not need it. These are
   // extra proof obligations, also proved, not assumptions. Holds for the fixed block only.
   always @(*) if (!init && rstn) begin
      assert (dut.state == 0 || dut.state == 1);                        // READ_ST or CNT_ST
      if (dut.state == 1) begin
         if (n_last >= 16'd2) assert (dut.cnt_nsamp_r >= 16'd2 &&
                                       {1'b0, dut.cnt_nsamp_r} + low == {1'b0, n_last});
         else                 assert (low == 0 && dut.cnt_nsamp_r == n_last);
      end
   end
`endif

   // Non-vacuity: a word of nsamp 0, 1 and 2 each completes, and a long one starts.
   always @(*) if (!init && rstn) begin
      cover (rd_en && low == limit && n_last == 16'd0);
      cover (rd_en && low == limit && n_last == 16'd1);
      cover (rd_en && low == limit && n_last == 16'd2);
      cover (!rd_en && n_last == 16'hffff);
   end
endmodule
