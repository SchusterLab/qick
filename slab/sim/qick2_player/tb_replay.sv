// Replay bench for qick2_player: reads table images and per-cycle inputs from a vector
// file written by replay.py, runs the player from reset for each case, and prints every
// record in the model's JSON form, in the model's order (by cycle, then by phase), then
// the flags and first fault as of the case's last cycle. replay.py compares the output
// with the Lean model's log (or the emulator's).
//
//   xsim SNAPSHOT -R -testplusarg VEC=vec.txt -testplusarg OUT=out.txt
`timescale 1ns/1ps
module tb_replay;
parameter int SPC = 16, PW = 32, RF = 16, GW = 16, SW = 32, NF = 2, NS = 4, NL = 3;
parameter bit OVERLAP_OK = 1'b0;
parameter int KE = 16, D_LEAD = 24, CNOTICE = 24, FIFO = 32;
parameter int LW = 4;
parameter bit SLIM = 1'b0;     // QICK2_PLAYER_SLIM in replay.py
parameter bit TS_CMD = 1'b0;   // QICK2_PLAYER_TS_CMD: one time input for commands and timed slot writes (cases without both in one cycle)
parameter bit CHIRP = 1'b1;    // QICK2_PLAYER_CHIRP (0: cases without ramps, noramps.py)
parameter bit FRM = 1'b0;      // the frame ledger (cases with cfg.ledger: frames_cases.py)
parameter int CMDQ = 8;        // start-command queue (QICK2_PLAYER_CMDQ in replay.py)
localparam int TW = 48, PAW = 8, SAW = 12, BAW = 8, TAW = 8, BIW = 4;
localparam int SUBW = (SPC > 1) ? $clog2(SPC) : 1, NBUS = 1 << BIW;
localparam int MAXC = 16384;
localparam int XW = TW + SUBW, EPW = PW + RF;
localparam int PHVW = (PW > SW) ? PW : SW, GVW = (16 > SW) ? 16 : SW, DVW = (16 > SW) ? 16 : SW;
localparam int BUW = ((XW > DVW) ? XW : DVW) + 1;
localparam int QNW = $clog2(CMDQ + 1);

logic clk = 1'b0;
always #1 clk = ~clk;

logic rst = 1'b1;
logic [TW-1:0] t_now = '0;
logic pt_we = 0, st_we = 0, bt_we = 0, tt_we = 0, sp_we = 0, dp_we = 0;
logic [PAW-1:0] pt_addr; logic [SAW-1:0] st_addr; logic [BAW-1:0] bt_addr; logic [TAW-1:0] tt_addr;
logic [1023:0] wdata;
logic [2:0] sp_slot; logic [1:0] sp_lvl; logic [SW-1:0] sp_data;
logic [PAW:0] dp_np; logic [SAW:0] dp_ns; logic [BAW:0] dp_nb;
logic cmd_valid = 0; logic [BAW-1:0] cmd_blk; logic [TW-1:0] cmd_time;
logic [NS-1:0] slot_we = '0; logic [NS*SW-1:0] slot_wdata;
logic tslot_valid = 0; logic [2:0] tslot_idx; logic [SW-1:0] tslot_data; logic [TW-1:0] tslot_time;
wire tr_l_valid; wire [2:0] tr_l_slot;
logic [NF-1:0] frame_we = '0; logic [NF*PW-1:0] frame_wdata;
logic [NBUS-1:0] bus_we = '0, bus_wdata;
logic fp_we = 0;  logic [3:0] fp_idx;  logic [PW-1:0] fp_data;  wire [NF*PW-1:0] frm_q;  wire ps_nofr;  bit nofr;   // nofr: a pulse named a frame that is not there

wire ps_valid; wire [TW-1:0] ps_t, ps_sched; wire [SUBW-1:0] ps_sub;
wire [XW-1:0] ps_tabs; wire [PHVW-1:0] ps_ph0; wire [GVW-1:0] ps_gain; wire [DVW-1:0] ps_dur;
wire [BUW-1:0] ps_prev_end; wire [EPW-1:0] ps_frate;
wire [PW-1:0] ps_freq, ps_phase, ps_frame, ps_q;
wire [15:0] ps_env; wire signed [GW+RF-1:0] ps_grate;
wire [BAW-1:0] ps_blk; wire [SAW+1:0] ps_addr; wire [PAW-1:0] ps_pulse;
wire fl_valid, fl_late, fl_overlap, fl_stale, fl_underrun, fl_cmd_lost, ff_valid, ff_addr_valid;
wire [TW-1:0] fl_t;
wire [1:0] ff_kind; wire [TW-1:0] ff_t; wire [BAW-1:0] ff_blk; wire [SAW+1:0] ff_addr;
wire tr_s_valid, tr_a_valid, tr_b_valid, tr_bm_valid, tr_d_valid, tr_d_ok, tr_g_valid;
wire [BAW-1:0] tr_s_blk, tr_a_blk, tr_am_idx, tr_b_blk, tr_q_blk, tr_d_blk, tr_c_blk, tr_g_blk;
wire [TW-1:0] tr_s_sched, tr_seq_t, tr_q_t, tr_a_sched, tr_b_sched, tr_q_sched, tr_d_t, tr_d_sched, tr_c_t, tr_c_S,
              tr_g_t, tr_g_sched;
wire [1:0] tr_am_kind, tr_c_kind; wire [QNW-1:0] tr_q_n; wire [SAW+1:0] tr_c_idx;

qick2_player #(.SPC(SPC), .PW(PW), .RF(RF), .GW(GW), .SW(SW), .NF(NF), .NS(NS), .NL(NL),
               .OVERLAP_OK(OVERLAP_OK), .LW(LW), .KE(KE), .D_LEAD(D_LEAD), .CNOTICE(CNOTICE), .FIFO(FIFO), .TS_CMD(TS_CMD), .CMDQ(CMDQ), .SLIM(SLIM), .CHIRP(CHIRP),
               .FRM(FRM), .FIW(FRM ? 4 : 2), .TW(TW), .PAW(PAW), .SAW(SAW), .BAW(BAW), .TAW(TAW), .BIW(BIW)) dut (
   .fp_we(fp_we), .fp_idx(fp_idx), .fp_data(fp_data), .frm_q(frm_q), .ps_nofr(ps_nofr),
   .clk(clk), .rst(rst), .t_now(t_now),
   .pt_we(pt_we), .pt_addr(pt_addr), .pt_data(wdata),
   .st_we(st_we), .st_addr(st_addr), .st_data(wdata),
   .bt_we(bt_we), .bt_addr(bt_addr), .bt_data(wdata),
   .tt_we(tt_we), .tt_addr(tt_addr), .tt_data(wdata),
   .sp_we(sp_we), .sp_slot(sp_slot), .sp_lvl(sp_lvl), .sp_data(sp_data),
   .dp_we(dp_we), .dp_np(dp_np), .dp_ns(dp_ns), .dp_nb(dp_nb),
   .cmd_valid(cmd_valid), .cmd_blk(cmd_blk), .cmd_time(cmd_time),
   .slot_we(slot_we), .slot_wdata(slot_wdata),
   .tslot_valid(tslot_valid), .tslot_idx(tslot_idx), .tslot_data(tslot_data), .tslot_time(tslot_time),
   .tr_l_valid(tr_l_valid), .tr_l_slot(tr_l_slot), .frame_we(frame_we), .frame_wdata(frame_wdata),
   .bus_we(bus_we), .bus_wdata(bus_wdata),
   .ps_valid(ps_valid), .ps_t(ps_t), .ps_sub(ps_sub), .ps_tabs(ps_tabs), .ps_freq(ps_freq),
   .ps_phase(ps_phase), .ps_frame(ps_frame), .ps_ph0(ps_ph0), .ps_gain(ps_gain), .ps_env(ps_env),
   .ps_dur(ps_dur), .ps_frate(ps_frate), .ps_grate(ps_grate), .ps_q(ps_q), .ps_sched(ps_sched),
   .ps_blk(ps_blk), .ps_addr(ps_addr), .ps_pulse(ps_pulse), .ps_prev_end(ps_prev_end),
   .fl_valid(fl_valid), .fl_t(fl_t),
   .fl_late(fl_late), .fl_overlap(fl_overlap), .fl_stale(fl_stale), .fl_underrun(fl_underrun),
   .fl_cmd_lost(fl_cmd_lost), .ff_valid(ff_valid), .ff_kind(ff_kind), .ff_t(ff_t), .ff_blk(ff_blk),
   .ff_addr_valid(ff_addr_valid), .ff_addr(ff_addr),
   .st_run(), .st_blk(), .st_pending(),
   .tr_s_valid(tr_s_valid), .tr_s_blk(tr_s_blk), .tr_s_sched(tr_s_sched), .tr_seq_t(tr_seq_t),
   .tr_a_valid(tr_a_valid), .tr_a_blk(tr_a_blk), .tr_a_sched(tr_a_sched),
   .tr_am_kind(tr_am_kind), .tr_am_idx(tr_am_idx),
   .tr_b_valid(tr_b_valid), .tr_b_blk(tr_b_blk), .tr_b_sched(tr_b_sched), .tr_bm_valid(tr_bm_valid),
   .tr_q_n(tr_q_n), .tr_q_blk(tr_q_blk), .tr_q_sched(tr_q_sched), .tr_q_t(tr_q_t),
   .tr_d_valid(tr_d_valid), .tr_d_t(tr_d_t), .tr_d_blk(tr_d_blk), .tr_d_sched(tr_d_sched), .tr_d_ok(tr_d_ok),
   .tr_c_kind(tr_c_kind), .tr_c_t(tr_c_t), .tr_c_blk(tr_c_blk), .tr_c_idx(tr_c_idx), .tr_c_S(tr_c_S),
   .tr_g_valid(tr_g_valid), .tr_g_t(tr_g_t), .tr_g_blk(tr_g_blk), .tr_g_sched(tr_g_sched));

`ifdef LOCK
// ---- replay.py --lock: a second player with SLIM = 1 on the same inputs; every output and
// the read-back state must be equal in every cycle. The cases are disturbed (below), so their
// records are not compared with the model. Table writes and very late starts at run time.
int nlock = 0, nlockrec = 0, nvl = 0, nbw = 0, nmiss = 0;
qick2_player #(.SPC(SPC), .PW(PW), .RF(RF), .GW(GW), .SW(SW), .NF(NF), .NS(NS), .NL(NL),
               .OVERLAP_OK(OVERLAP_OK), .LW(LW), .KE(KE), .D_LEAD(D_LEAD), .CNOTICE(CNOTICE), .FIFO(FIFO), .CMDQ(CMDQ), .SLIM(1'b1), .CHIRP(CHIRP),
               .TW(TW), .PAW(PAW), .SAW(SAW), .BAW(BAW), .TAW(TAW), .BIW(BIW)) dut2 (
   .clk(clk), .rst(rst), .t_now(t_now),
   .pt_we(pt_we), .pt_addr(pt_addr), .pt_data(wdata), .st_we(st_we), .st_addr(st_addr), .st_data(wdata),
   .bt_we(bt_we), .bt_addr(bt_addr), .bt_data(wdata), .tt_we(tt_we), .tt_addr(tt_addr), .tt_data(wdata),
   .sp_we(sp_we), .sp_slot(sp_slot), .sp_lvl(sp_lvl), .sp_data(sp_data),
   .dp_we(dp_we), .dp_np(dp_np), .dp_ns(dp_ns), .dp_nb(dp_nb),
   .cmd_valid(cmd_valid), .cmd_blk(cmd_blk), .cmd_time(cmd_time), .slot_we(slot_we), .slot_wdata(slot_wdata),
   .tslot_valid(tslot_valid), .tslot_idx(tslot_idx), .tslot_data(tslot_data), .tslot_time(tslot_time),
   .frame_we(frame_we), .frame_wdata(frame_wdata), .bus_we(bus_we), .bus_wdata(bus_wdata));
// one line per valid group: LK(valid, fields)
`define LK(v, f, s) if (dut.v !== dut2.v || (dut.v && {f(dut)} !== {f(dut2)})) begin nmiss++; \
      if (nmiss < 20) $display("LOCK differs: %s at t=%0d", s, t_now); end
`define F_PS(d) d.ps_t, d.ps_sub, d.ps_tabs, d.ps_freq, d.ps_phase, d.ps_frame, d.ps_ph0, d.ps_gain, d.ps_env, d.ps_dur, \
      d.ps_frate, d.ps_grate, d.ps_q, d.ps_sched, d.ps_blk, d.ps_addr, d.ps_pulse, d.ps_prev_end
`define F_FL(d) d.fl_t, d.fl_late, d.fl_overlap, d.fl_stale, d.fl_underrun, d.fl_cmd_lost, d.fl_slot_late, d.st_run, d.st_pending
`define F_FF(d) d.ff_kind, d.ff_t, d.ff_blk, d.ff_addr_valid, d.ff_slot, d.ff_addr_valid ? d.ff_addr : '0
`define F_L(d) d.tr_l_slot, d.tr_seq_t
`define F_S(d) d.tr_s_blk, d.tr_s_sched, d.tr_seq_t
`define F_A(d) d.tr_a_blk, d.tr_a_sched, d.tr_am_kind, d.tr_am_idx, d.tr_seq_t
`define F_B(d) d.tr_b_blk, d.tr_b_sched, d.tr_bm_valid, d.tr_seq_t
`define F_D(d) d.tr_d_t, d.tr_d_blk, d.tr_d_sched, d.tr_d_ok
`define F_G(d) d.tr_g_t, d.tr_g_blk, d.tr_g_sched
always @(negedge clk) if (!rst) begin
   nlock++;  nlockrec += ps_valid;
   `LK(ps_valid, `F_PS, "ps_valid")  `LK(fl_valid, `F_FL, "fl_valid")  `LK(ff_valid, `F_FF, "ff_valid")  `LK(tr_l_valid, `F_L, "tr_l_valid")  `LK(tr_s_valid, `F_S, "tr_s_valid")
   `LK(tr_a_valid, `F_A, "tr_a_valid")  `LK(tr_b_valid, `F_B, "tr_b_valid")  `LK(tr_d_valid, `F_D, "tr_d_valid")  `LK(tr_g_valid, `F_G, "tr_g_valid")
   if (dut.tr_c_kind !== dut2.tr_c_kind || dut.tr_q_n !== dut2.tr_q_n) begin nmiss++; $display("LOCK differs: tr_c/tr_q t=%0d", t_now); end
end
// disturbances: block words written at run time (another block's word, half of them aimed at a
// start command's block within two cycles of it), starts very late by 2^k-ish cycles
logic [1023:0] bshadow [1<<BAW];  int nbk = 0;  int nx_blk = -1;
longint T0 = 0;               // the case's first cycle: 0 and 2^31 in turn (the late starts need the room)
`else
localparam longint T0 = 0;
`endif
`ifdef GEN
// ---- step 3: the player's start records drive candidate B's datapath (cand_gen_core).
// Whole-clock adapter: a start record becomes the generator's pulse state for
// ceil(dur/16) clocks from its start clock, replacing whatever was playing; phase input
// = frame + pulse phase (the core adds freq x absolute sample time); the sub-clock
// offset and ramp rates are not passed (the core has neither).
localparam int L = 16, NE = 8;
logic          act_g = 1'b0;
logic [31:0]   tcnt_g, pinc_g, phase_g;
logic [NE-1:0] eaddr_g;
logic [15:0]   gain_g, left_g;
always @(posedge clk) begin
   tcnt_g <= 32'((t_now - dut.P_OUT) * L);           // player time of the record now at ps_*
   if (rst) act_g <= 1'b0;
   else if (ps_valid) begin
      act_g <= (ps_dur != 0);  left_g <= 16'((ps_dur + L - 1) / L - 1);  eaddr_g <= NE'(ps_env);
      pinc_g <= ps_freq;  phase_g <= ps_frame + 32'(ps_ph0);  gain_g <= 16'(ps_gain);
   end else if (act_g) begin
      act_g <= (left_g != 0);  left_g <= left_g - 1'b1;  eaddr_g <= eaddr_g + 1'b1;
   end
end
logic [L*32-1:0] envm [1<<NE];
logic [L*32-1:0] env_q1, env_q2, env_q3;
wire  [NE-1:0]   env_raddr;
wire  [L*16-1:0] dout_g;
string envf;
initial begin if (!$value$plusargs("ENV=%s", envf)) envf = "env.hex"; $readmemh(envf, envm); end
always @(posedge clk) begin env_q1 <= envm[env_raddr]; env_q2 <= env_q1; env_q3 <= env_q2; end
cand_gen_core #(.L(L), .NE(NE), .ENV_LAT(3), .COMPAT_HALF(0)) gen (
   .clk(clk), .act(act_g), .tcnt(tcnt_g), .eaddr(eaddr_g), .pinc(pinc_g), .phase(phase_g),
   .gain(gain_g), .dc(16'd0), .outsel(2'd0), .stdy_last(1'b0),
   .env_raddr(env_raddr), .env_rdata(env_q3), .dout(dout_g), .dvalid());
`endif
`ifdef GENR
// ---- the player's start records drive the generator branch's core with sample-resolution
// starts and ramps (cand_gen_core SR = 1, RAMPS = 1, from lab/qick2-generator): a record
// maps field for field (phase input = frame + pulse phase; the core adds f x t_abs).
localparam int L = 16, NE = 8, ELAT = 6;
logic [31:0]     t_g;
logic            ev_v = 1'b0;
logic [3:0]      ev_sub_g;   logic [20:0] ev_dur_g;
logic [31:0]     ev_pinc_g, ev_phase_g, ev_grate_g;
logic [47:0]     ev_frate_g; logic [15:0] ev_gain_g;  logic [NE-1:0] ev_addr_g;
always @(posedge clk) begin
   t_g <= 32'((t_now - dut.P_OUT) * L);              // player time of the record now at ps_*
   ev_v <= ps_valid && !rst;
   ev_sub_g <= 4'(ps_sub);  ev_dur_g <= 21'(ps_dur);  ev_pinc_g <= ps_freq;
   ev_phase_g <= ps_frame + 32'(ps_ph0);  ev_gain_g <= 16'(ps_gain);
   ev_grate_g <= 32'(ps_grate);  ev_frate_g <= 48'(ps_frate);  ev_addr_g <= NE'(ps_env);
end
logic [L*32-1:0] envm [1<<NE];
string envf;
initial begin if (!$value$plusargs("ENV=%s", envf)) envf = "env.hex"; $readmemh(envf, envm); end
wire  [L*NE-1:0] ra_c, ra_n;
logic [L*32-1:0] rc [ELAT], rn [ELAT];
always @(posedge clk) begin                          // bank b holds sample b of every word
   for (int b = 0; b < L; b++) begin
      rc[0][32*b +: 32] <= envm[ra_c[b*NE +: NE]][32*b +: 32];
      rn[0][32*b +: 32] <= envm[ra_n[b*NE +: NE]][32*b +: 32];
   end
   for (int k = 1; k < ELAT; k++) begin rc[k] <= rc[k-1]; rn[k] <= rn[k-1]; end
end
wire [L*16-1:0] dout_g;
cand_gen_core #(.L(L), .NE(NE), .ENV_LAT(ELAT), .COMPAT_HALF(0), .SR(1), .RAMPS(1), .BB(0)) gen (
   .clk(clk), .t(t_g), .ev_valid(ev_v), .ev_sub(ev_sub_g), .ev_dur(ev_dur_g),
   .ev_pinc(ev_pinc_g), .ev_phase(ev_phase_g), .ev_gain(ev_gain_g), .ev_grate(ev_grate_g),
   .ev_frate(ev_frate_g), .ev_dc(16'd0), .ev_addr(ev_addr_g), .ev_outsel(2'd0), .ev_hold(1'b0),
   .ev_toframe(1'b0), .env_raddr_c(ra_c), .env_rdata_c(rc[ELAT-1]), .env_raddr_n(ra_n),
   .env_rdata_n(rn[ELAT-1]), .dout(dout_g), .dvalid(), .q_valid(), .q());
`endif
`ifdef GEN_ANY
int fg = 0;
logic dump = 1'b0;
always @(posedge clk) if (dump) $fdisplay(fg, "%0d %h", t_now, dout_g);
`endif

// per-cycle inputs of the current case
logic          i_cmd [MAXC];  logic [BAW-1:0] i_cb [MAXC];  logic [TW-1:0] i_ct [MAXC];
logic [NS-1:0] i_swe [MAXC];  logic [SW-1:0]  i_swd [MAXC][NS];
logic          i_tv [MAXC];   logic [2:0] i_ti [MAXC];  logic [SW-1:0] i_td [MAXC];  logic [TW-1:0] i_tt [MAXC];
logic [NF-1:0] i_fwe [MAXC];  logic [PW-1:0]  i_fwd [MAXC][NF];
logic [NBUS-1:0] i_bwe [MAXC], i_bwd [MAXC];
logic          i_pwe [MAXC];  logic [3:0] i_pi [MAXC];  logic [PW-1:0] i_pd [MAXC];

int fd, fo, r, ncyc, a1, a2, a3, maxlate;
string tok, name, vec, out;
longint unsigned v64;

task automatic tick(); @(posedge clk); #0.1; endtask

function automatic string b2s(logic b); return b ? "true" : "false"; endfunction
function automatic string kind_s(logic [1:0] k);
   return k == 0 ? "late" : k == 1 ? "overlap" : k == 2 ? "stale" : "underrun";
endfunction

// records by model cycle and phase (0 short, 1 A, 2 B, 3 D, 4 C, 5 P)
string buck [longint];
task automatic put(longint t, int ph, string l);
   longint k; k = t * 8 + ph;
   if (buck.exists(k)) buck[k] = {buck[k], "\n", l}; else buck[k] = l;
endtask

task automatic collect();
   if (ps_valid && ps_nofr === 1'b1 && ps_t < ncyc) nofr = 1'b1;
   if (tr_s_valid) put(tr_seq_t, 0, $sformatf("[\"short\", %0d, %0d, %0d]", tr_s_blk, tr_s_sched, tr_seq_t));
   if (tr_l_valid) put(tr_seq_t, 0, $sformatf("[\"slotLate\", %0d, %0d]", tr_l_slot, tr_seq_t));
   if (tr_a_valid) put(tr_seq_t, 1, $sformatf("[\"bound\", %0d, %0d, %0d]", tr_a_blk, tr_a_sched, tr_seq_t));
   if (tr_am_kind == 2'd1) put(tr_seq_t, 1, $sformatf("[\"miss\", \"block\", %0d, %0d, %0d]", tr_am_idx, tr_seq_t, tr_am_idx));
   if (tr_am_kind == 2'd2) put(tr_seq_t, 1, $sformatf("[\"miss\", \"target\", %0d, %0d, %0d]", tr_am_idx, tr_seq_t, tr_am_idx));
   if (tr_b_valid) put(tr_seq_t, 2, $sformatf("[\"cmd\", %0d, %0d, %0d]", tr_b_blk, tr_b_sched, tr_seq_t));
   if (tr_bm_valid) put(tr_seq_t, 2, $sformatf("[\"miss\", \"block\", %0d, %0d, %0d]", tr_b_blk, tr_seq_t, tr_b_blk));
   if (tr_q_n != 0) put(tr_q_t, 2, $sformatf("[\"queued\", %0d, %0d, %0d]", tr_q_blk, tr_q_sched, tr_q_t));
   if (tr_q_n > 1) put(tr_q_t, 2, $sformatf("[\"MORE_QUEUED\", %0d]", tr_q_n));
   if (tr_d_valid) put(tr_d_t, 3, $sformatf("[\"decide\", %0d, %0d, %0d, %s]", tr_d_blk, tr_d_sched, tr_d_t, b2s(tr_d_ok)));
   if (tr_c_kind == 2'd1) put(tr_c_t, 4, $sformatf("[\"miss\", \"entry\", %0d, %0d, %0d]", tr_c_idx, tr_c_t, tr_c_blk));
   if (tr_c_kind == 2'd2) put(tr_c_t, 4, $sformatf("[\"miss\", \"pulse\", %0d, %0d, %0d]", tr_c_idx, tr_c_t, tr_c_blk));
   if (tr_c_kind == 2'd3) put(tr_c_t, 4, $sformatf("[\"order\", %0d, %0d, %0d, %0d]", tr_c_blk, tr_c_idx, tr_c_S, tr_c_t));
   if (tr_g_valid) put(tr_g_t, 5, $sformatf("[\"gap\", %0d, %0d, %0d]", tr_g_blk, tr_g_sched, tr_g_t));
   if (ps_valid)
      put(ps_t, 5, $sformatf("[\"pulse\", {\"t\": %0d, \"sched\": %0d, \"sub\": %0d, \"blk\": %0d, \"addr\": %0d, \"pulse\": %0d, \"freq\": %0d, \"phase\": %0d, \"gain\": %0d, \"env\": %0d, \"dur\": %0d, \"frate\": %0d, \"grate\": %0d, \"q\": %0d, \"frame\": %0d, \"ph0\": %0d, \"tAbs\": %0d, \"prevEnd\": %0d}]",
                ps_t, ps_sched, ps_sub, ps_blk, ps_addr, ps_pulse, ps_freq, ps_phase, ps_gain, ps_env,
                ps_dur, ps_frate, ps_grate, ps_q, ps_frame, ps_ph0, ps_tabs, ps_prev_end));
endtask

task automatic run_case();
   int c; longint k;
   buck.delete();
   rst = 1'b1; t_now = TW'(T0) - TW'(8); repeat (8) begin tick(); t_now = t_now + 1; end   // time counts through the reset (SLIM)
`ifdef GEN_ANY
   dump = 1'b1;
`endif
   c = 0;  nofr = 1'b0;
   forever begin
      // inputs of model cycle c (none after the case's last cycle)
      rst = 1'b0; t_now = TW'(T0) + c;
      cmd_valid = (c < ncyc) ? i_cmd[c] : 1'b0;  cmd_blk = i_cb[c % MAXC];  cmd_time = i_ct[c % MAXC] + TW'(T0);
      slot_we = (c < ncyc) ? i_swe[c] : '0;
      tslot_valid = (c < ncyc) ? i_tv[c] : 1'b0;  tslot_idx = i_ti[c % MAXC];
      tslot_data = i_td[c % MAXC];  tslot_time = i_tt[c % MAXC] + TW'(T0);
      if (TS_CMD && tslot_valid) begin
         if (cmd_valid) $fatal(1, "TS_CMD: a command and a timed slot write in one cycle");
         cmd_time = tslot_time;  tslot_time = '0;
      end
      for (int i = 0; i < NS; i++) slot_wdata[i*SW +: SW] = i_swd[c % MAXC][i];
      frame_we = (c < ncyc) ? i_fwe[c] : '0;
      for (int i = 0; i < NF; i++) frame_wdata[i*PW +: PW] = i_fwd[c % MAXC][i];
      bus_we = (c < ncyc) ? i_bwe[c] : '0;  bus_wdata = i_bwd[c % MAXC];
      fp_we = (c < ncyc) ? i_pwe[c] : 1'b0;  fp_idx = i_pi[c % MAXC];  fp_data = i_pd[c % MAXC];
`ifdef LOCK
      if (cmd_valid && $urandom_range(3) == 0) begin
         longint d; int e;
         e = $urandom_range(1) ? $urandom_range(30) : $urandom_range(30, 24);  d = (64'd1 << e) + $signed($urandom_range(64)) - 32;
         if (d > 0 && d < longint'(cmd_time)) begin cmd_time = cmd_time - d;  nvl += e >= 24; end
      end
      bt_we = 0;
      if (nbk > 0 && $urandom_range(7) == 0) begin
         int a;
         a = -1;
         for (int k = 0; k < 3; k++) if (a < 0 && c + k < ncyc && i_cmd[c+k]) a = i_cb[c+k];   // 0..2 cycles before the start
         if (a < 0 && c > 0 && i_cmd[c-1]) a = i_cb[c-1];                                      // or the cycle after it
         if (a < 0 && $urandom_range(3) == 0) a = $urandom_range(nbk - 1);
         if (a >= 0 && a < nbk) begin
            bt_we = 1;  bt_addr = a;  wdata = bshadow[$urandom_range(nbk - 1)];  nbw++;
         end
      end
`endif
      tick();
      c = c + 1;
`ifdef LOCK
      bt_we = 0;
      if (fl_valid && fl_t == TW'(T0) + ncyc - 1) break;
`endif
      collect();
      if (FRM && c >= 5 && c - 5 < ncyc && c % 3 == 0) begin        // the frames of cycle c - 5
         $fwrite(fo, "[\"frm\", %0d", c - 5);
         for (int i = 0; i < NF; i++) $fwrite(fo, ", %0d", frm_q[i*PW +: PW]);
         $fdisplay(fo, "]");
      end
      if (fl_valid && fl_t == ncyc - 1) break;
      if (c > ncyc + 200) begin $fdisplay(fo, "[\"NO_END\"]"); break; end
   end
   if (buck.first(k)) do begin
      if (k / 8 < ncyc) $fdisplay(fo, "%s", buck[k]);
   end while (buck.next(k));
   if (FRM) $fdisplay(fo, "[\"nofr\", %s]", b2s(nofr));
   if (fl_cmd_lost) $fdisplay(fo, "[\"CMD_LOST\"]");
   $fdisplay(fo, "[\"flags\", %s, %s, %s, %s]", b2s(fl_late), b2s(fl_overlap), b2s(fl_stale), b2s(fl_underrun));
   if (ff_valid) begin
      if (ff_addr_valid)
         $fdisplay(fo, "[\"first\", \"%s\", %0d, %0d, %0d]", kind_s(ff_kind), ff_t, ff_blk, ff_addr);
      else
         $fdisplay(fo, "[\"first\", \"%s\", %0d, %0d, null]", kind_s(ff_kind), ff_t, ff_blk);
   end else $fdisplay(fo, "[\"first\", null]");
   $fdisplay(fo, "[\"end\"]");
`ifdef GEN_ANY
   repeat (40) begin t_now = t_now + 1; tick(); end   // let the generator's pipeline drain
   dump = 1'b0;
`endif
   rst = 1'b1;                                         // time stands still while the next case loads
endtask

initial begin
   if (!$value$plusargs("VEC=%s", vec)) vec = "vec.txt";
   if (!$value$plusargs("OUT=%s", out)) out = "out.txt";
   fd = $fopen(vec, "r"); fo = $fopen(out, "w");
`ifdef GEN_ANY
   begin string dacf; if (!$value$plusargs("DAC=%s", dacf)) dacf = "dac.txt"; fg = $fopen(dacf, "w"); end
`endif
   if (fd == 0) $fatal(1, "cannot open %s", vec);
   tick();
   while (1) begin
      r = $fscanf(fd, "%s", tok);
      if (r != 1) break;
      if (tok == "case") begin
         r = $fscanf(fd, "%s %d", name, ncyc);
         if (ncyc > MAXC) $fatal(1, "case too long");
         for (int c = 0; c < ncyc; c++) begin
            i_cmd[c] = 0; i_swe[c] = '0; i_tv[c] = 0; i_fwe[c] = '0; i_bwe[c] = '0; i_bwd[c] = '0; i_pwe[c] = 0;
         end
         $fdisplay(fo, "[\"case\", \"%s\"]", name);
`ifdef LOCK
         nbk = 0;  T0 = (T0 == 0) ? 64'd1 << 31 : 0;
`endif
      end else if (tok == "p") begin
         r = $fscanf(fd, "%d %h", a1, wdata); pt_addr = a1; pt_we = 1; tick(); pt_we = 0;
      end else if (tok == "P") begin
         r = $fscanf(fd, "%d %d", a1, v64); fp_idx = a1; fp_data = v64; fp_we = 1; tick(); fp_we = 0;
      end else if (tok == "q") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, v64); i_pwe[a1] = 1; i_pi[a1] = a2; i_pd[a1] = v64;
      end else if (tok == "s") begin
         r = $fscanf(fd, "%d %h", a1, wdata); st_addr = a1; st_we = 1; tick(); st_we = 0;
      end else if (tok == "b") begin
         r = $fscanf(fd, "%d %h", a1, wdata); bt_addr = a1; bt_we = 1; tick(); bt_we = 0;
`ifdef LOCK
         bshadow[a1] = wdata;  if (a1 + 1 > nbk) nbk = a1 + 1;
`endif
      end else if (tok == "g") begin
         r = $fscanf(fd, "%d %h", a1, wdata); tt_addr = a1; tt_we = 1; tick(); tt_we = 0;
      end else if (tok == "k") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, v64); sp_slot = a1; sp_lvl = a2; sp_data = v64;
         sp_we = 1; tick(); sp_we = 0;
      end else if (tok == "d") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, a3); dp_np = a1; dp_ns = a2; dp_nb = a3;
         dp_we = 1; tick(); dp_we = 0;
      end else if (tok == "c") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, a3); i_cmd[a1] = 1; i_cb[a1] = a2; i_ct[a1] = a3;
      end else if (tok == "w") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, v64); i_swe[a1][a2] = 1; i_swd[a1][a2] = v64;
      end else if (tok == "W") begin
         r = $fscanf(fd, "%d %d %d %d", a1, a2, v64, a3); i_tv[a1] = 1; i_ti[a1] = a2; i_td[a1] = v64; i_tt[a1] = a3;
      end else if (tok == "f") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, v64); i_fwe[a1][a2] = 1; i_fwd[a1][a2] = v64;
      end else if (tok == "r") begin
         r = $fscanf(fd, "%d %d %d", a1, a2, a3); i_bwe[a1][a2] = 1; i_bwd[a1][a2] = a3;
      end else if (tok == "run") begin
         run_case();
      end else $fatal(1, "bad token %s", tok);
   end
`ifdef LOCK
   $display("LOCKSTEP %0d cycles, %0d pulse starts, %0d block writes at run time, %0d starts 2^24 cycles late or more: %0d differences",
            nlock, nlockrec, nbw, nvl, nmiss);
`endif
   $fclose(fo);
   $finish;
end
endmodule
