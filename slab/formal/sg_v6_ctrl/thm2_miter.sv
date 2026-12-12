// Theorem 2 ("the fix equals the original outside the bug condition") for ctrl_sg_v6.
//
// Miter: ctrl_sg_v6_orig (b2abda7b) and ctrl_sg_v6_fix (84d0fd661) driven by the same clock,
// reset and FIFO inputs (fifo_empty_i and all 160 bits of fifo_dout_i free on every clock).
// Assumption (RESTRICT defined): every word the block starts to play has nsamp >= 2, i.e. on
// each clock where the block leaves READ_ST (fifo_rd_en_o = 1 and the FIFO is not empty, or
// the last loaded word is periodic) the nsamp field fifo_dout_i[143:128] is >= 2.
// Claim: every output port (fifo_rd_en_o, dds_ctrl_o, mem_addr_o, gain_o, src_o, stdy_o,
// en_o) is identical on every clock after reset.
// Without RESTRICT the claim must fail (nsamp 0 or 1).
module thm2 #(parameter N = 16, parameter N_DDS = 16) (
   input          clk,
   input          rstn,
   input          fifo_empty_i,
   input [159:0]  fifo_dout_i
);
   wire               rd_a, rd_b;
   wire [N_DDS*72-1:0] dds_a, dds_b;
   wire [N-1:0]       addr_a, addr_b;
   wire [15:0]        gain_a, gain_b;
   wire [1:0]         src_a, src_b;
   wire               stdy_a, stdy_b, en_a, en_b;

   ctrl_sg_v6_orig #(.N(N), .N_DDS(N_DDS)) a (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_a),
      .fifo_empty_i(fifo_empty_i), .fifo_dout_i(fifo_dout_i), .dds_ctrl_o(dds_a),
      .mem_addr_o(addr_a), .gain_o(gain_a), .src_o(src_a), .stdy_o(stdy_a), .en_o(en_a));
   ctrl_sg_v6_fix  #(.N(N), .N_DDS(N_DDS)) b (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_b),
      .fifo_empty_i(fifo_empty_i), .fifo_dout_i(fifo_dout_i), .dds_ctrl_o(dds_b),
      .mem_addr_o(addr_b), .gain_o(gain_b), .src_o(src_b), .stdy_o(stdy_b), .en_o(en_b));

   // Environment: reset on the first clock only.
   reg init = 1'b1;
   always @(posedge clk) init <= 1'b0;
   always @(*) assume (rstn == !init);

   // Mode bit of the last word loaded (the block loads fifo_dout_i one clock after a pop),
   // reconstructed from the ports so the assumption needs no internal signal.
   reg load_sh = 1'b0, mode_sh = 1'b0;
   always @(posedge clk)
      if (!rstn) begin
         load_sh <= 1'b0;
         mode_sh <= 1'b0;
      end else begin
         load_sh <= rd_b & ~fifo_empty_i;
         if (load_sh) mode_sh <= fifo_dout_i[146];
      end
   wire starts = rd_b && (mode_sh || !fifo_empty_i);

`ifdef RESTRICT
   always @(*) if (rstn && starts) assume (fifo_dout_i[143:128] >= 16'd2);
`endif

   always @(*) if (!init) begin
      assert (rd_a   == rd_b);
      assert (dds_a  == dds_b);
      assert (addr_a == addr_b);
      assert (gain_a == gain_b);
      assert (src_a  == src_b);
      assert (stdy_a == stdy_b);
      assert (en_a   == en_b);
   end

`ifdef STRENGTHEN
   // Induction strengthening (extra proof obligations, also proved, not assumptions):
   // every register of the original equals the same register of the fix, the state is
   // READ_ST or CNT_ST, and the fix's counter never goes below 2 while counting. Generic
   // except the last two lines; the register list is every reg/logic flop in ctrl_sg_v6.sv.
   // Checked on every clock including the power-up clock (all flops start at 0 in both copies),
   // so that induction cannot start from a pre-reset state with unequal copies.
`define EQ(x) assert (a.x == b.x);
   always @(*) begin
      `EQ(state) assert (b.state == 0 || b.state == 1);
      if (b.state == 1) assert (b.cnt_nsamp_r >= 16'd2);
      assert (load_sh == b.load_r && mode_sh == b.mode_int);
      `EQ(fifo_dout_r) `EQ(cnt_n) `EQ(cnt_n_reg) `EQ(pinc_r1) `EQ(pinc_r2) `EQ(pinc_N_r1) `EQ(pinc_N_r2) `EQ(pinc_N_r3) `EQ(pinc_N_r4) `EQ(pinc_N_r5)
      `EQ(phase_r1) `EQ(phase_r2) `EQ(phase_r3) `EQ(phase_r4) `EQ(phase_r5) `EQ(phase_0_r1)
      `EQ(sync_reg) `EQ(sync_reg_r1) `EQ(sync_reg_r2) `EQ(sync_reg_r3) `EQ(sync_reg_r4) `EQ(sync_reg_r5) `EQ(sync_reg_r6) `EQ(sync_reg_r7)
      `EQ(addr_cnt) `EQ(addr_cnt_r1) `EQ(addr_cnt_r2) `EQ(addr_cnt_r3) `EQ(addr_cnt_r4) `EQ(addr_cnt_r5) `EQ(addr_cnt_r6)
      `EQ(gain_r1) `EQ(gain_r2) `EQ(gain_r3) `EQ(gain_r4) `EQ(gain_r5) `EQ(gain_r6) `EQ(gain_r7)
      `EQ(outsel_r1) `EQ(outsel_r2) `EQ(outsel_r3) `EQ(outsel_r4) `EQ(outsel_r5) `EQ(outsel_r6) `EQ(outsel_r7)
      `EQ(stdysel_r1) `EQ(stdysel_r2) `EQ(stdysel_r3) `EQ(stdysel_r4) `EQ(stdysel_r5) `EQ(stdysel_r6) `EQ(stdysel_r7)
      `EQ(load_r) `EQ(rd_en_r1) `EQ(rd_en_r2) `EQ(cnt_nsamp_r)
      `EQ(en_reg) `EQ(en_reg_r1) `EQ(en_reg_r2) `EQ(en_reg_r3) `EQ(en_reg_r4) `EQ(en_reg_r5) `EQ(en_reg_r6) `EQ(en_reg_r7) `EQ(en_reg_r8)
      `EQ(pinc_Nm_dsp_p0_r1_3) `EQ(pinc_Nm_dsp_p0_r2_3) `EQ(pinc_Nm_dsp_p1_r1_3) `EQ(pinc_Nm_dsp_p1_r2_3)
      `EQ(pinc_Nm_dsp_p2_r1_3) `EQ(pinc_Nm_dsp_p2_r2_3) `EQ(pinc_Nm_dsp_r3_3)
   end
   for (genvar g = 0; g < N_DDS; g = g + 1) begin : eq_lane
      always @(*) begin
         `EQ(phase_v0_r1[g]) `EQ(phase_v0_r2[g]) `EQ(phase_v0_r3[g]) `EQ(phase_v0_r4[g])
         `EQ(phase_v1_r1[g])
      end
   end
`endif

   // Non-vacuity: a word plays and a periodic word restarts, in both copies together.
   always @(*) if (!init) begin
      cover (en_a && en_b && gain_a == 16'h1234);
      cover (starts && mode_sh);
   end
endmodule
