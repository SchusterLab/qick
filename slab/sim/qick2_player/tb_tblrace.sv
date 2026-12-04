// Directed check of the boundary between a block-table write and a start command for the
// same block (qick2_player: the arrival's block word is read from bmemC addressed by the
// cmd_blk port, in the cycle the command is at the port).
//
// Block 0 holds word A (first schedule address 5), then word B (address 9) is written in
// cycle w; a start command for block 0 is at the port in cycle w + d. The schedule is
// empty (depth 0), so the block's first entry is a missing-entry record whose index is the
// word's schedule address: it shows which word the command took.
//   d <= -1: A (the command came first)
//   d >=  0: B (the write came first, or in the same cycle). At d = 0 the read and the
//            write meet on the same RAM edge, where a block RAM gives no defined word; the
//            player takes the written word from its own register (bwy/bwd), as it did when
//            the read was a cycle later.
// A last trial writes word B to block 1 in the command's cycle (d = 0): the command for
// block 0 must take A. Each trial resets the player.
// Run at CN = 24 and CN = 20: the word store is written a cycle later when CNOTICE - KE >= 5,
// its len - 4 (wlm_r) a cycle after that when CNOTICE - KE >= 6. NT is the command's notice
// (cmd_time - t_now at the port): 41 by default; NT = CN starts the command as soon as its word
// is read, where the player's check of the entry's end count (c_cmd_r against the stored
// length) sees a len - 4 written too late (run at CN = 21 and 22, KE = 16).
//   xvlog -sv qick2_player.sv tb_tblrace.sv; xelab tb_tblrace -generic_top CN=24; xsim -R
`timescale 1ns/1ps
module tb_tblrace;
parameter int CN = 24;   // CNOTICE: 24 (the build's; CNOTICE - KE = 8), 20 (4, the least)
parameter int PIPE = 12;   // the player's PIPE: 12 (default) or 13
parameter int NT = 41;     // the command's notice
localparam int SAW = 12, LENW = 24, CNTW = 16;
logic clk = 0; always #1 clk = ~clk;
logic rst = 1;
logic [47:0] t_now = 0;
logic cmd_valid = 0; logic [47:0] cmd_time = 0;
logic dp_we = 0;  logic bt_we = 0;  logic [7:0] bt_addr = 0;  logic [511:0] bt_data = '0;   // (wider than the word; the port takes the low bits)
qick2_player #(.SAW(SAW), .LENW(LENW), .CNTW(CNTW), .CNOTICE(CN), .PIPE(PIPE)) dut (.clk(clk), .rst(rst), .t_now(t_now),
   .pt_we(1'b0), .pt_addr('0), .pt_data('0), .st_we(1'b0), .st_addr('0), .st_data('0),
   .bt_we(bt_we), .bt_addr(bt_addr), .bt_data(bt_data[dut.BWW-1:0]), .tt_we(1'b0), .tt_addr('0), .tt_data('0),
   .sp_we(1'b0), .sp_slot('0), .sp_lvl('0), .sp_data('0), .dp_we(dp_we), .dp_np('0), .dp_ns('0), .dp_nb(9'd2),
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

// a stop block (next = 0) of one repeat, length 20 + a (A and B differ in length too), one
// entry at schedule address a
// (fields from the least significant: start, n, len, reps)
function automatic logic [511:0] word(int a);
   word = '0;
   word[SAW-1:0] = a;
   word[2*SAW:SAW] = 1;
   word[2*SAW+1 +: LENW] = 20 + a;
   word[2*SAW+1+LENW +: CNTW] = 1;
endfunction

int idx;  bit seen;
always @(posedge clk) if (dut.tr_c_kind == 2'd1 && !seen) begin idx = dut.tr_c_idx; seen = 1; end

int d, fails = 0;  bit other;  string o;
initial begin
   for (int k = -3; k <= 4; k++) begin
      d = (k == 4) ? 0 : k;  other = k == 4;  o = "";  if (other) o = " (block 1 written)";
      // reset, depths (one block), word A
      @(negedge clk); rst = 1; dp_we = 1; bt_we = 1; bt_addr = 0; bt_data = word(5);
      @(negedge clk); bt_we = 0;
      repeat (3) @(negedge clk);
      rst = 0; dp_we = 0; seen = 0;
      repeat (4) @(negedge clk);
      // cycle w: write B; cycle w + d: the command (notice 40 cycles)
      fork
         begin repeat (3) @(negedge clk); bt_we = 1; bt_addr = other; bt_data = word(9); @(negedge clk); bt_we = 0; end
         begin repeat (3 + d) @(negedge clk); cmd_valid = 1; cmd_time = t_now + NT; @(negedge clk); cmd_valid = 0; end
      join
      repeat (80) @(negedge clk);
      if (!seen) begin $display("tb_tblrace: d = %0d: no record", d); fails++; end
      else if (idx != ((d >= 0 && !other) ? 9 : 5)) begin
         $display("tb_tblrace: d = %0d%s: word %s taken, expected %s", d, o,
                  idx == 9 ? "B" : "A", (d >= 0 && !other) ? "B" : "A");
         fails++;
      end
      else $display("tb_tblrace: d = %0d%s: word %s", d, o, idx == 9 ? "B" : "A");
   end
   if (fails) $fatal(1, "tb_tblrace: %0d trials failed", fails);
   $display("tb_tblrace CNOTICE %0d notice %0d: passed (a write in cycle w is seen by a command at the port in cycle w or later)", CN, NT);
   $finish;
end
endmodule
