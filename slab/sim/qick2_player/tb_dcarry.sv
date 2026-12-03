// Directed check of the successor end across a carry out of its low LENW bits
// (qick2_player: D_succ = D_r + Slen in two parts, the high part's increment formed a cycle
// ahead). Block 0, length 20, no entries, links to itself (fixed); its runs start near
// 2^LENW, so a successor's end crosses 2^LENW. Each iteration's end ("bound" record, D_r)
// must be 20 after the previous one, for 40 iterations.
//   xvlog -sv qick2_player.sv tb_dcarry.sv; xelab tb_dcarry; xsim -R
`timescale 1ns/1ps
module tb_dcarry;
parameter int PIPE = 12;   // the player's PIPE: 12 (default) or 13
localparam int SAW = 12, LENW = 24, CNTW = 16, BAW = 8, LIW = 2;
logic clk = 0; always #1 clk = ~clk;
logic rst = 1;
logic [47:0] t_now = (48'd1 << LENW) - 300;
logic cmd_valid = 0; logic [47:0] cmd_time = 0;
logic dp_we = 0;  logic bt_we = 0;  logic [511:0] bt_data = '0;   // (wider than the word; the port takes the low bits)
qick2_player #(.SAW(SAW), .LENW(LENW), .CNTW(CNTW), .PIPE(PIPE)) dut (.clk(clk), .rst(rst), .t_now(t_now),
   .pt_we(1'b0), .pt_addr('0), .pt_data('0), .st_we(1'b0), .st_addr('0), .st_data('0),
   .bt_we(bt_we), .bt_addr('0), .bt_data(bt_data[dut.BWW-1:0]), .tt_we(1'b0), .tt_addr('0), .tt_data('0),
   .sp_we(1'b0), .sp_slot('0), .sp_lvl('0), .sp_data('0), .dp_we(dp_we), .dp_np('0), .dp_ns('0), .dp_nb(9'd1),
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

// fields from the least significant: start, n, len, reps, lvl, lvl_en, next (1: fixed), fixed_b
function automatic logic [511:0] word();
   int o;
   word = '0;
   o = 2*SAW + 1;  word[o +: LENW] = 20;  o += LENW;  word[o +: CNTW] = 1;  o += CNTW + LIW + 1;
   word[o +: 2] = 2'd1;  o += 2;  word[o +: BAW] = 0;
endfunction

longint last = -1;  int nb = 0, bad = 0;  bit crossed = 0;
always @(posedge clk) if (dut.tr_a_valid) begin
   if (last >= 0 && dut.tr_a_sched != last + 20) begin
      $display("tb_dcarry: end %0d after %0d (expected %0d)", dut.tr_a_sched, last, last + 20);  bad++;
   end
   if (last >= 0 && (dut.tr_a_sched >> LENW) != (last >> LENW)) crossed = 1;
   last = dut.tr_a_sched;  nb++;
end

initial begin
   @(negedge clk); dp_we = 1; bt_we = 1; bt_data = word();
   @(negedge clk); bt_we = 0;
   repeat (3) @(negedge clk);
   rst = 0; dp_we = 0;
   repeat (4) @(negedge clk);
   cmd_valid = 1; cmd_time = t_now + 1 + 40; @(negedge clk); cmd_valid = 0;
   repeat (900) @(negedge clk);
   if (nb < 40 || !crossed || bad) $fatal(1, "tb_dcarry: %0d iterations, %0d wrong ends, carry %s", nb, bad, crossed ? "crossed" : "not reached");
   $display("tb_dcarry: passed (%0d iterations 20 cycles apart, across 2^%0d)", nb, LENW);
   $finish;
end
endmodule
