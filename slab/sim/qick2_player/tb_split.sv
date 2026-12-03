// Directed check of the split command counter (qick2_player, cq_lo / cq_hi): start commands
// far ahead, so that the high part steps and x crosses satx's limits. The player's own
// simulation checks compare the split counter, its flags and satx with an exact 49-bit
// countdown every cycle. LENW = 14 puts satx's limit at 2^16 (reachable in simulation);
// LENW = 24 (the build's) at 2^26 (only the high-part steps are reached).
//   xvlog -sv qick2_player.sv tb_split.sv; xelab tb_split -generic_top LENW=14; xsim -R
`timescale 1ns/1ps
module tb_split;
parameter int LENW = 14;
parameter int PIPE = 12;   // the player's PIPE: 12 (default) or 13
logic clk = 0; always #1 clk = ~clk;
logic rst = 1;
logic [47:0] t_now = 0;
logic cmd_valid = 0; logic [47:0] cmd_time = 0;
logic dp_we = 1;   // depths 0: every block is missing (a miss record per start)
qick2_player #(.LENW(LENW), .PIPE(PIPE)) dut (.clk(clk), .rst(rst), .t_now(t_now),
   .pt_we(1'b0), .pt_addr('0), .pt_data('0), .st_we(1'b0), .st_addr('0), .st_data('0),
   .bt_we(1'b0), .bt_addr('0), .bt_data('0), .tt_we(1'b0), .tt_addr('0), .tt_data('0),
   .sp_we(1'b0), .sp_slot('0), .sp_lvl('0), .sp_data('0), .dp_we(dp_we), .dp_np('0), .dp_ns('0), .dp_nb('0),
   .cmd_valid(cmd_valid), .cmd_blk('0), .cmd_time(cmd_time), .slot_we('0), .slot_wdata('0),
   .tslot_valid(1'b0), .tslot_idx('0), .tslot_data('0), .tslot_time('0), .frame_we('0), .frame_wdata('0),
   .bus_we('0), .bus_wdata('0),
   .ps_valid(), .ps_t(), .ps_sub(), .ps_tabs(), .ps_freq(), .ps_phase(), .ps_frame(), .ps_ph0(), .ps_gain(),
   .ps_env(), .ps_dur(), .ps_frate(), .ps_grate(), .ps_q(), .ps_sched(), .ps_blk(), .ps_addr(), .ps_pulse(),
   .ps_prev_end(), .fl_valid(), .fl_t(), .fl_late(), .fl_overlap(), .fl_stale(), .fl_underrun(), .fl_cmd_lost(),
   .fl_slot_late(), .ff_valid(), .ff_kind(), .ff_t(), .ff_blk(), .ff_addr_valid(), .ff_slot(), .ff_addr(),
   .st_run(), .st_blk(), .st_pending(), .tr_l_valid(), .tr_l_slot(), .tr_s_valid(), .tr_s_blk(), .tr_s_sched(),
   .tr_seq_t(), .tr_a_valid(), .tr_a_blk(), .tr_a_sched(), .tr_am_kind(), .tr_am_idx(), .tr_b_valid(), .tr_b_blk(),
   .tr_b_sched(), .tr_bm_valid(), .tr_q_n(), .tr_q_blk(), .tr_q_sched(), .tr_q_t(), .tr_d_valid(), .tr_d_t(),
   .tr_d_blk(), .tr_d_sched(), .tr_d_ok(), .tr_c_kind(), .tr_c_t(), .tr_c_blk(), .tr_c_idx(), .tr_c_S(),
   .tr_g_valid(), .tr_g_t(), .tr_g_blk(), .tr_g_sched());
always @(posedge clk) t_now <= t_now + 1;
// times ahead of the arrival (in order): around the high-part steps (x = T - KE - t crossing
// multiples of 2^16; the second arrives with x one cycle before a step: x = 2^16) and satx's limit 2^(LENW+2); a ninth command, sent while the eight
// fill the queue (CMDQ = 8), must be dropped and flagged (fl_cmd_lost)
longint unsigned ahead [8];
int nb = 0, k;
logic lost = 0;
always @(posedge clk) if (dut.fl_cmd_lost) lost <= 1;
always @(posedge clk) if (dut.tr_b_valid) nb <= nb + 1;
initial begin
   ahead = '{40, 65551, 65553, 65554, 131089, 131090, 196626, 262200};
   repeat (4) @(posedge clk);
   dp_we = 0;  rst = 0;
   repeat (3) @(posedge clk);
   for (k = 0; k < 8; k++) begin
      @(negedge clk); cmd_valid = 1; cmd_time = t_now + 1 + ahead[k] + k;
   end
   if (lost) $fatal(1, "tb_split: a command dropped with room in the queue");
   @(negedge clk); cmd_valid = 1; cmd_time = t_now + 1 + 50;
   @(negedge clk); cmd_valid = 0;
   repeat (4) @(posedge clk);
   if (!lost) $fatal(1, "tb_split: a ninth command not dropped (queue of 8 full)");
   while (nb < 8 && t_now < 300000) @(posedge clk);
   if (nb != 8) $fatal(1, "tb_split: %0d of 8 commands taken", nb);
   $display("tb_split LENW %0d: 8 commands taken at their times, the ninth dropped, split counter checks passed (t = %0d)", LENW, t_now);
   $finish;
end
// each command is taken (a block miss here: no tables) the same number of cycles before its time
longint d0 = -1;
always @(posedge clk) if (dut.tr_b_valid) begin
   if (d0 < 0) d0 = dut.tr_b_sched - dut.tr_seq_t;
   else if (dut.tr_b_sched - dut.tr_seq_t != d0)
      $fatal(1, "tb_split: command for %0d taken at %0d (lead %0d, first %0d)", dut.tr_b_sched, dut.tr_seq_t,
             dut.tr_b_sched - dut.tr_seq_t, d0);
end
endmodule
