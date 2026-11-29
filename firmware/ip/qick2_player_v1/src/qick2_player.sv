// qick2_player: QICK II tone player, one tone (lab prototype).
//
// Implements the rules of the Lean model slab/verify/qick2-player/QickPlayer/Model.lean
// (written up in slab/notes/qick2-player-model.md) cycle for cycle; the design, the
// pipeline and what was checked are in slab/notes/qick2-player-rtl.md.
//
// TIME. t_now is the player's time in clock cycles (the absolute time base shared by all
// players). The control stage handles model cycle t in the clock cycle in which
// t_now == t: it takes that cycle's inputs (result-bus writes, slot writes, start
// commands that are due) and does the model's phases A (block boundary), B (command),
// D (lookup decision) and C (one schedule read) in that cycle. Frame writes are taken
// with the same cycle number and applied in the frame stage. The pulse-start record of
// model cycle t, every other record of that cycle, the flags and the first-fault latch
// appear at the outputs in cycle t + P_OUT.
//
// CONTROL STAGE. Its loop (state -> next state) is kept to a few logic levels: every
// decision of a cycle is an AND of registered flags, and every next state is a choice
// among candidates computed from registers only. Times are kept as down-counters
// relative to t_now (cycles to the iteration's scheduled end, to the current entry's
// start, from the iteration's start), whose signs are the "due" flags; the absolute
// times needed for the records are computed in the record pipeline. The slot snapshot
// of an iteration is summed in the 3 cycles after it is entered; the model's rule that
// an entry with a time-offset slot starts no earlier than TL = 4 cycles after its
// iteration is entered (Cfg.tlead) gives that time.
//
// MEMORIES. Every table is read into a register before use, its address from registers.
// The schedule and the pulse values are block RAM (or UltraRAM) with output registers,
// read in 2 cycles: a block word carries copies of its first four schedule entries, the
// rest are streamed ahead into a 4-entry queue from the cycle after the iteration is
// entered. Each schedule entry carries a copy of its pulse's time-offset field.
// The block table and the lookup-target table are distributed RAM read in 1 cycle: a
// chain of one-cycle blocks needs its successor's word one cycle after it is entered.
//  * the successors of the current block (fixed or loop body, and loop exit) are read
//    in the cycle the block is entered, from the word just entered (two read ports for
//    phase A's successor, two for the head of the command queue);
//  * the words of the first two queued commands are read while they wait (a command
//    must reach the player at least 2 cycles before its time, else it starts late);
//  * a lookup is decided D_LEAD cycles before the block's scheduled end: result bits
//    (cycle 1), target table (cycle 2), block table (cycle 3); the target is entered at
//    the block's end.
//
// WRITE PORTS are simple synchronous writes of packed words (layouts: the typedefs
// below; slab/sim/qick2_player/layout.py packs the same words). Tables must not be
// written while a block that uses them is running (the model's tables are fixed).
`timescale 1ns/1ps
module qick2_player #(
   // rules (the model's Cfg)
   parameter int SPC  = 16,     // DAC samples per clock
   parameter int PW   = 32,     // frequency / phase / frame width
   parameter int RF   = 16,     // fractional bits of the ramp rates
   parameter int GW   = 16,     // gain width (gain rate: signed GW+RF bits)
   parameter int SW   = 32,     // slot width
   parameter int NF   = 2,      // frame registers
   parameter int NS   = 4,      // parameter slots
   parameter int NL   = 3,      // loop levels
   parameter bit OVERLAP_OK = 1'b0,
   parameter int LW   = 4,      // lookup width: result bits per lookup, 0 (no lookups), 2 or 4
   // widths and depths
   parameter int TW   = 48,     // time
   parameter int PAW  = 8,      // pulse table: 2^PAW entries
   parameter int SAW  = 12,     // schedule: 2^SAW entries
   parameter int BAW  = 8,      // block table: 2^BAW entries
   parameter int TAW  = 8,      // lookup-target table: 2^TAW entries
   parameter int BIW  = 4,      // result bus: 2^BIW bits
   parameter int DTW  = 16,     // schedule entry time (cycles from the iteration start)
   parameter int LENW = 24,     // block length (cycles)
   parameter int CNTW = 16,     // repeat counts and loop counters
   parameter int GIMW = 16,     // immediate gain
   parameter int DIMW = 16,     // immediate duration (samples)
   parameter int EW   = 16,     // envelope address
   parameter int SIW  = 3,      // slot index field (taken mod NS)
   parameter int FIW  = 2,      // frame index field (taken mod NF)
   parameter int LIW  = 2,      // loop level field (taken mod NL)
   parameter int CMDQ = 8,      // start-command queue depth
   parameter int D_LEAD = 3,    // decision lead (cycles, >= 3): the model's Cfg.dlead
   localparam int TL   = 4,     // time-offset lead: the model's Cfg.tlead
   localparam int SUBW = (SPC > 1) ? $clog2(SPC) : 1,
   localparam int NBUS = 1 << BIW,
   localparam int EPW  = PW + RF,
   localparam int GRW  = GW + RF,
   localparam int GVW  = (GIMW > SW) ? GIMW : SW,
   localparam int DVW  = (DIMW > SW) ? DIMW : SW,
   localparam int PHVW = (PW > SW) ? PW : SW,
   localparam int XW   = TW + SUBW,                       // t_abs (samples)
   localparam int BUW  = ((XW > DVW) ? XW : DVW) + 1,     // end of pulses (samples)
   localparam int QNW  = $clog2(CMDQ + 1),
   localparam int LWX  = (LW > 0) ? LW : 1,
   localparam int NBW  = (LW > 2) ? 3 : ((LW > 0) ? 2 : 1),   // lookup bit count 0..LW
   localparam int TLW  = LW + 1,                          // lookup target count 0..2^LW
   localparam int TAWX = (LW > 0) ? TAW : 1,
   localparam int PWW  = 1+GRW + 1+EPW + 1+SIW + 2 + 1+PW + FIW + 1+DIMW + EW + 1+GIMW + 1+PW + 1+PW + 1,
   localparam int SEW  = PAW + 1+SIW + DTW + SUBW,
   localparam int BWW  = 4*SEW + TLW+TAWX+LWX*BIW+NBW + BAW+1+BAW+CNTW+LIW + BAW + 2 + 1+LIW + CNTW + LENW + SAW+1 + SAW,
   localparam int TGW  = 1 + BAW,
   localparam int FS   = 15,                              // frame stage
   localparam int P_OUT = FS + 1
)(
   input  logic                 clk,
   input  logic                 rst,          // synchronous; clears the player, not the tables
   input  logic [TW-1:0]        t_now,
   // ---- table write ports
   input  logic                 pt_we,
   input  logic [PAW-1:0]       pt_addr,
   input  logic [PWW-1:0]       pt_data,
   input  logic                 st_we,
   input  logic [SAW-1:0]       st_addr,
   input  logic [SEW-1:0]       st_data,
   input  logic                 bt_we,
   input  logic [BAW-1:0]       bt_addr,
   input  logic [BWW-1:0]       bt_data,
   input  logic                 tt_we,
   input  logic [TAW-1:0]       tt_addr,
   input  logic [TGW-1:0]       tt_data,
   input  logic                 sp_we,        // slot step for (slot, level)
   input  logic [SIW-1:0]       sp_slot,
   input  logic [LIW-1:0]       sp_lvl,
   input  logic [SW-1:0]        sp_data,
   input  logic                 dp_we,        // loaded depths
   input  logic [PAW:0]         dp_np,
   input  logic [SAW:0]         dp_ns,
   input  logic [BAW:0]         dp_nb,
   // ---- run-time inputs of cycle t_now
   input  logic                 cmd_valid,    // start block cmd_blk at player time cmd_time
   input  logic [BAW-1:0]       cmd_blk,
   input  logic [TW-1:0]        cmd_time,
   input  logic [NS-1:0]        slot_we,      // slot base writes
   input  logic [NS*SW-1:0]     slot_wdata,
   input  logic [NF-1:0]        frame_we,     // frame register writes
   input  logic [NF*PW-1:0]     frame_wdata,
   input  logic [NBUS-1:0]      bus_we,       // result-bus writes (valid from this cycle)
   input  logic [NBUS-1:0]      bus_wdata,
   // ---- pulse-start record (model cycle ps_t, output in cycle ps_t + P_OUT)
   output logic                 ps_valid,
   output logic [TW-1:0]        ps_t,
   output logic [SUBW-1:0]      ps_sub,       // sub-clock start offset (samples)
   output logic [XW-1:0]        ps_tabs,      // ps_t*SPC + ps_sub
   output logic [PW-1:0]        ps_freq,
   output logic [PW-1:0]        ps_phase,     // start phase: freq*t_abs + frame + pulse phase
   output logic [PW-1:0]        ps_frame,     // frame value used
   output logic [PHVW-1:0]      ps_ph0,       // pulse phase
   output logic [GVW-1:0]       ps_gain,
   output logic [EW-1:0]        ps_env,
   output logic [DVW-1:0]       ps_dur,       // samples
   output logic [EPW-1:0]       ps_frate,
   output logic signed [GRW-1:0] ps_grate,
   output logic [PW-1:0]        ps_q,         // phase given to the frame at the ramp's end
   output logic [TW-1:0]        ps_sched,
   output logic [BAW-1:0]       ps_blk,
   output logic [SAW+1:0]       ps_addr,
   output logic [PAW-1:0]       ps_pulse,
   output logic [BUW-1:0]       ps_prev_end,
   // ---- sticky flags and first fault (as of model cycle tr_t)
   output logic                 fl_late, fl_overlap, fl_stale, fl_underrun,
   output logic                 fl_cmd_lost,  // start command dropped: queue full (not in the model)
   output logic                 ff_valid,
   output logic [1:0]           ff_kind,      // 0 late, 1 overlap, 2 stale, 3 underrun
   output logic [TW-1:0]        ff_t,
   output logic [BAW-1:0]       ff_blk,
   output logic                 ff_addr_valid,
   output logic [SAW+1:0]       ff_addr,
   // ---- readable state (control stage, current cycle)
   output logic                 st_run,
   output logic [BAW-1:0]       st_blk,
   output logic [CNTW-1:0]      st_iter,
   output logic [SAW:0]         st_k,
   output logic [TW-1:0]        st_base,
   output logic [QNW-1:0]       st_pending,
   // ---- every record of model cycle tr_t (for replay against the model)
   output logic                 tr_valid,
   output logic [TW-1:0]        tr_t,
   output logic [1:0]           tr_a_kind,    // 0 none, 1 bound, 2 overrun
   output logic [BAW-1:0]       tr_a_blk,
   output logic [TW-1:0]        tr_a_sched,
   output logic                 tr_d_valid,   // lookup decision
   output logic [BAW-1:0]       tr_d_blk,
   output logic [TW-1:0]        tr_d_sched,   // ... the block's scheduled end
   output logic                 tr_d_ok,
   output logic                 tr_am_valid,  // miss in phase A
   output logic                 tr_am_target, // 1 target, 0 block
   output logic [BAW-1:0]       tr_am_idx,
   output logic                 tr_b_valid,   // command start
   output logic [BAW-1:0]       tr_b_blk,
   output logic [TW-1:0]        tr_b_sched,
   output logic                 tr_bm_valid,  // miss (block) in phase B
   output logic [BAW-1:0]       tr_bm_idx,
   output logic [QNW-1:0]       tr_q_n,       // commands due now and still queued
   output logic [BAW-1:0]       tr_q_blk,     // ... the first of them
   output logic [TW-1:0]        tr_q_sched,
   output logic [1:0]           tr_c_kind,    // 0 none, 1 pulse (ps_*), 2 miss entry, 3 miss pulse
   output logic [SAW+1:0]       tr_c_idx,
   output logic [BAW-1:0]       tr_c_blk
);

// ===================================================================== table formats
// Packed words, most significant field first. A "source" field is an immediate or,
// with its _s bit set, the slot whose index is the field's low SIW bits.
typedef struct packed {
   logic             ramp_end;            // 0 coherent, 1 toFrame
   logic             grate_s;  logic [GRW-1:0]  grate;
   logic             frate_s;  logic [EPW-1:0]  frate;
   logic             toff_en;  logic [SIW-1:0]  toff;
   logic [1:0]       when_;               // frame increment: 0 none, 1 before, 2 after
   logic             inc_s;    logic [PW-1:0]   inc;
   logic [FIW-1:0]   frame;
   logic             dur_s;    logic [DIMW-1:0] dur;
   logic [EW-1:0]    env;
   logic             gain_s;   logic [GIMW-1:0] gain;
   logic             phase_s;  logic [PW-1:0]   phase;
   logic             freq_s;   logic [PW-1:0]   freq;
} pulse_t;

typedef struct packed {
   logic [PAW-1:0]   pulse;
   logic             toff_en;             // copy of the pulse's time-offset field
   logic [SIW-1:0]   toff;                //   (written by the loader)
   logic [DTW-1:0]   dt;
   logic [SUBW-1:0]  sub;
} entry_t;

typedef struct packed {
   entry_t           head3;               // copies of sched[start + 3] ... sched[start]
   entry_t           head2;               //   (written by the loader)
   entry_t           head1;
   entry_t           head0;
   logic [TLW-1:0]   tlen;                // lookup: number of targets loaded (0..2^LW)
   logic [TAWX-1:0]  tbase;               //         first target
   logic [LWX*BIW-1:0] bits;              //         bus bits, bits[0] = index bit 0
   logic [NBW-1:0]   nbits;               //         0..LW
   logic [BAW-1:0]   l_exit;              // loop: exit block, or stop
   logic             l_exit_stop;
   logic [BAW-1:0]   l_body;
   logic [CNTW-1:0]  l_count;
   logic [LIW-1:0]   l_lvl;
   logic [BAW-1:0]   fixed_b;             // fixed: next block
   logic [1:0]       next;                // 0 stop, 1 fixed, 2 lookup, 3 loop
   logic             lvl_en;              // level stepped by the repeats
   logic [LIW-1:0]   lvl;
   logic [CNTW-1:0]  reps;                // 0 behaves as 1
   logic [LENW-1:0]  len;
   logic [SAW:0]     n;
   logic [SAW-1:0]   start;
} block_t;

typedef struct packed {
   logic             stop;
   logic [BAW-1:0]   blk;
} target_t;

localparam int HN  = 4;                   // schedule entries copied into a block word
localparam int QD  = 4;                   // schedule stream queue
localparam int RW0 = (LENW > DTW) ? LENW : DTW;
localparam int RW  = ((RW0 > SW) ? RW0 : SW) + 3;    // relative times (signed)
localparam int IDW = $clog2(CMDQ) + 2;    // command ids (match a read-ahead word to its command)
localparam int MP  = 5;                   // register stages after each wide product
localparam logic signed [RW-1:0] DLm2 = RW'(D_LEAD - 2), DLm1 = RW'(D_LEAD - 1), DL0 = RW'(D_LEAD);

initial begin
   if (D_LEAD < 3) $fatal(1, "qick2_player: D_LEAD must be at least 3 (lookup pipeline)");
   if (!(LW == 0 || LW == 2 || LW == 4)) $fatal(1, "qick2_player: LW must be 0, 2 or 4");
   if (NL > 4) $fatal(1, "qick2_player: at most 4 loop levels (slot snapshot adder)");
   if (FS != 5 + 2*MP) $fatal(1, "qick2_player: FS must be 5 + 2*MP");
   if ($bits(pulse_t) != PWW || $bits(entry_t) != SEW || $bits(block_t) != BWW || $bits(target_t) != TGW)
      $fatal(1, "qick2_player: word layout and port widths disagree");
end

localparam logic [1:0] NX_STOP = 2'd0, NX_FIXED = 2'd1, NX_LOOKUP = 2'd2, NX_LOOP = 2'd3;
localparam logic [1:0] W_BEFORE = 2'd1, W_AFTER = 2'd2;

// ===================================================================== memories
(* ram_style = "block" *)       pulse_t  pmem [1<<PAW];   // pulse values: 2-cycle read
(* ram_style = "block" *)       entry_t  smem [1<<SAW];   // schedule: 2-cycle read
(* ram_style = "distributed" *) block_t  bmem [1<<BAW];   // block table: read ports below
(* ram_style = "distributed" *) target_t tmem [1<<TAWX];  // lookup targets
logic [SW-1:0] step_r [NS][NL];
logic [PAW:0] np_r;  logic [SAW:0] ns_r;  logic [BAW:0] nb_r;

always_ff @(posedge clk) begin
   if (pt_we) pmem[pt_addr] <= pulse_t'(pt_data);
   if (st_we) smem[st_addr] <= entry_t'(st_data);
   if (bt_we) bmem[bt_addr] <= block_t'(bt_data);
   if (tt_we && LW > 0) tmem[TAWX'(tt_addr)] <= target_t'(tt_data);
   if (sp_we) step_r[sp_slot % NS][sp_lvl % NL] <= sp_data;
   if (dp_we) begin np_r <= dp_np; ns_r <= dp_ns; nb_r <= dp_nb; end
end

// ===================================================================== control state
// Relative times (cycles, signed RW bits; they wrap after 2^(RW-1) cycles of one stall):
//   r_r   = D - t - 1, D the iteration's scheduled end: its sign is "the end is due"
//   el_r  = t - base (cycles since the iteration's scheduled start)
//   elB_r = t - T of the first queued command
//   rel_r = el - snap[i] (valid from TL cycles after the iteration was entered)
logic             run_r;
logic [BAW-1:0]   cb_r;
block_t           cd_r;
logic [TW-1:0]    base_r, D_r;
logic signed [RW-1:0] r_r, el_r, elB_r;
logic signed [RW-1:0] rel_r [NS];
logic [SAW:0]     k_r;
logic [CNTW-1:0]  it_r;
logic             ov_r, last_r, more_r;   // overrun recorded; last iteration; k < n
entry_t           ec_r;                   // entry k
logic             ecam_r, ecpm_r;         //   its address / its pulse is not loaded
logic [2:0]       wc_r;                   // cycles since the iteration was entered (to TL)
logic             f1_r, f2_r, f3_r;       // entered 1, 2, 3 cycles ago
logic [SW-1:0]    p1_r [NS], p2_r [NS], snap_r [NS];
logic [SW-1:0]    sbase_r [NS];
logic [CNTW-1:0]  cnt_r   [NL];
logic [SW-1:0]    acc_r   [NS][NL];
logic [NBUS-1:0]  bv_r, ws_r;             // result bus: value; written since entered
logic [TW-1:0]    qT_r [CMDQ];
logic [BAW-1:0]   qb_r [CMDQ];
logic [IDW-1:0]   qi_r [CMDQ];
logic             qle_r [CMDQ], qeq_r [CMDQ];   // time <= t, time == t
logic [IDW-1:0]   nid_r;
logic [QNW-1:0]   qn_r;
logic             lost_r;
// read ahead
block_t           SA_r, SB_r;             // successors: fixed / loop body, loop exit
logic [BAW-1:0]   SAi_r, SBi_r;
logic             SAm_r, SBm_r;           //   index not loaded
logic             condC_r;                // the current block's loop test at its end
block_t           QW0, QW1;               // words of the first two queued commands
logic [IDW-1:0]   QW0id, QW1id;
logic             QW0v, QW1v;
// schedule stream (entries HN.. of the current iteration)
logic [SAW:0]     pf_r;                   // next entry to read
logic             v1_r, v2_r;             // reads in flight (s_q1, s_q2)
entry_t           s_q1, s_q2;
entry_t           sq_r [QD];
logic [2:0]       sqn_r;
// lookup pipeline (decision at td; target word in TW_r from td + 3)
logic             dec_r, drdy_r, dnear_r;
logic [7:0]       dlc_r;
logic [TAWX-1:0]  taddr_r;  logic tmiss1_r;
target_t          tq_r;     logic tmiss2_r;
block_t           TW_r;     logic [BAW-1:0] TWi_r;  logic TWstop_r, TWmiss_r, TWm_r;

// next state
logic             run_n;
logic [BAW-1:0]   cb_n;
block_t           cd_n;
logic [TW-1:0]    base_n, D_n;
logic signed [RW-1:0] r_n, el_n, elB_n;
logic signed [RW-1:0] rel_n [NS];
logic [SAW:0]     k_n;
logic [CNTW-1:0]  it_n;
logic             ov_n, last_n, more_n;
entry_t           ec_n;
logic             ecam_n, ecpm_n;
logic [2:0]       wc_n;
logic [SW-1:0]    sbase_n [NS];
logic [CNTW-1:0]  cnt_n   [NL];
logic [SW-1:0]    acc_n   [NS][NL];
logic [NBUS-1:0]  bv_n, ws_n;
logic [TW-1:0]    qT_n [CMDQ];
logic [BAW-1:0]   qb_n [CMDQ];
logic [IDW-1:0]   qi_n [CMDQ];
logic             qle_n [CMDQ], qeq_n [CMDQ];
logic [IDW-1:0]   nid_n;
logic [QNW-1:0]   qn_n;
logic             lost_n;
logic             ent, entA, entB, condC_n, dec_n, drdy_n, dnear_n;
logic [7:0]       dlc_n;
logic [TAWX-1:0]  taddr_n;  logic tmiss_n;
logic [SAW:0]     pf_n;  logic v1_n, v2_n;  entry_t sq_n [QD];  logic [2:0] sqn_n;
logic [SAW-1:0]   saddr;
logic             pred_bad, stream_bad;   // checks (simulation)
// read addresses (from registers)
block_t           Asrc, headW;
logic [BAW-1:0]   pa1, pa2, pb1, pb2;
logic             hrdy;

// records of this cycle (control stage)
typedef struct packed {
   logic             v;
   logic [TW-1:0]    t;
   logic [1:0]       a_kind;  logic [BAW-1:0] a_blk;  logic [TW-1:0] a_sched;
   logic             d_valid; logic [BAW-1:0] d_blk;  logic [TW-1:0] d_sched; logic d_ok;
   logic             am_valid; logic am_target; logic [BAW-1:0] am_idx; logic [BAW-1:0] am_blk;
   logic             b_valid; logic [BAW-1:0] b_blk;  logic [TW-1:0] b_sched;
   logic             bm_valid; logic [BAW-1:0] bm_idx;
   logic [QNW-1:0]   q_n;     logic [BAW-1:0] q_blk;  logic [TW-1:0] q_sched;
   logic [1:0]       c_kind;  logic [SAW+1:0] c_idx;  logic [BAW-1:0] c_blk;
} crec_t;
crec_t cr;

// pulse token of this cycle (its start time S = base + dt + toffv is summed in stage 1)
logic             tk_v;
logic [TW-1:0]    tk_base;
logic [DTW-1:0]   tk_dt;
logic [SW-1:0]    tk_toff;
logic [SUBW-1:0]  tk_sub;
logic [PAW-1:0]   tk_pulse;

// a block about to be entered: the start of its first iteration, from registers
typedef struct packed {
   logic go;                              // entry 0 is read now (start, or underrun)
   logic am0, pm0, am1, pm1, nz, n1;      // entry 0/1 address / pulse not loaded; n > 0; n > 1
   logic dnow, dnext;                     // lookup due now / due by the next cycle
   logic ok, tmiss;                       // bits read now (written in this cycle only)
   logic [TAWX-1:0] taddr;
} cand_t;

function automatic cand_t cand(input block_t w, input logic signed [RW-1:0] el0,
      input logic signed [RW-1:0] r1, input logic last, input logic [SAW:0] ns,
      input logic [PAW:0] np, input logic [NBUS-1:0] vm, input logic [NBUS-1:0] vv);
   // el0: t - base of the new iteration; r1: its r for the next cycle; vm/vv: valid / value
   cand_t c;
   logic signed [RW-1:0] sl;
   logic [LWX-1:0] x;
   logic ok;
   logic [BIW-1:0] b;
   c.am0 = {1'b0, w.start} >= ns;
   c.am1 = ({1'b0, w.start} + 1'b1) >= ns;
   c.pm0 = {1'b0, w.head0.pulse} >= np;
   c.pm1 = {1'b0, w.head1.pulse} >= np;
   c.nz  = (w.n != 0);
   c.n1  = (w.n > 1);
   sl = el0 - RW'(w.head0.dt);
   c.go = c.nz && (c.am0 || c.pm0 || (!w.head0.toff_en && !sl[RW-1]));
   c.dnow  = (LW > 0) && (w.next == NX_LOOKUP) && last && (r1 <= DLm2);
   c.dnext = (r1 <= DLm1);
   x = '0; ok = 1'b1;
   for (int j = 0; j < LW; j++)
      if (j < w.nbits) begin
         b = w.bits[j*BIW +: BIW];
         ok = ok & vm[b];
         x[j] = vm[b] & vv[b];
      end
   c.ok = ok;
   c.taddr = TAWX'(w.tbase + x);
   c.tmiss = !(TLW'(x) < w.tlen);
   return c;
endfunction

// words read ahead, chosen from registers only
always_comb begin
   case (cd_r.next)
      NX_LOOP:   Asrc = condC_r ? SA_r : SB_r;
      NX_LOOKUP: Asrc = (LW > 0) ? TW_r : SA_r;
      default:   Asrc = SA_r;
   endcase
   hrdy  = (qn_r != 0) && ((QW0v && QW0id == qi_r[0]) || (QW1v && QW1id == qi_r[0]));
   headW = (QW0v && QW0id == qi_r[0]) ? QW0 : QW1;
   pa1 = (Asrc.next == NX_FIXED) ? Asrc.fixed_b : Asrc.l_body;   pa2 = Asrc.l_exit;
   pb1 = (headW.next == NX_FIXED) ? headW.fixed_b : headW.l_body; pb2 = headW.l_exit;
   saddr = SAW'(cd_r.start + pf_r);
end

always_comb begin : control
   logic [TW-1:0]   t, tp1;
   logic            edue, fireA, repA, lastA, A_stop, A_tmiss, A_bm, runA, popped, hbm, goC, dC, dfire;
   logic [BAW-1:0]  ebA;
   cand_t           cR, cA, cB, cX, cC;
   logic            lastR, lastAw, lastBw;
   logic signed [RW-1:0] rR, rA, rB, nel;
   logic signed [RW-1:0] relsel, sl;
   logic [NBUS-1:0] vmC, vvC;
   logic            dueC, take, kp1_lt_n, amk1, cX_ok;
   entry_t          nx;
   logic [SAW:0]    kp1;
   logic [CNTW-1:0] cntL [NL];
   int              li, la, nv, qc, f0i, f1i;
   logic [TW-1:0]   vT [CMDQ+1];
   logic [BAW-1:0]  vb_ [CMDQ+1];
   logic [IDW-1:0]  vi [CMDQ+1];
   logic            vle [CMDQ+1], veq [CMDQ+1], vm [CMDQ+1];
   logic signed [RW-1:0] dd0, dd1;
   logic            condCA, lcond;
   t = t_now;  tp1 = t_now + 1'b1;

   run_n = run_r; cb_n = cb_r; cd_n = cd_r; base_n = base_r; D_n = D_r; k_n = k_r; it_n = it_r;
   ov_n = ov_r; last_n = last_r; more_n = more_r; ec_n = ec_r; ecam_n = ecam_r; ecpm_n = ecpm_r;
   r_n = r_r - 1'b1; el_n = el_r + 1'b1;
   cnt_n = cnt_r; acc_n = acc_r; lost_n = lost_r; nid_n = nid_r;
   ent = 1'b0; entA = 1'b0; entB = 1'b0; condC_n = condC_r;
   dec_n = dec_r; dlc_n = (dec_r && dlc_r != 0) ? dlc_r - 1'b1 : dlc_r;
   taddr_n = taddr_r; tmiss_n = tmiss1_r; pred_bad = 1'b0; stream_bad = 1'b0;
   cr = '0; cr.v = 1'b1; cr.t = t;
   tk_v = 1'b0; tk_base = base_r; tk_dt = ec_r.dt; tk_sub = SUBW'(ec_r.sub % SPC); tk_pulse = ec_r.pulse;
   tk_toff = '0;

   // ---- phase 0: inputs of this cycle (bus, slot bases; commands below)
   for (int j = 0; j < NBUS; j++) bv_n[j] = bus_we[j] ? bus_wdata[j] : bv_r[j];
   sbase_n = sbase_r;
   for (int i = 0; i < NS; i++)
      if (slot_we[i]) sbase_n[i] = slot_wdata[i*SW +: SW];

   // ---- candidates, from registers: a repeat (R), phase A's successor (A), the head
   // of the command queue (B)
   lastR  = !({1'b0, it_r} + 2'd2 < {1'b0, cd_r.reps});
   lastAw = !(Asrc.reps > 1);
   lastBw = !(headW.reps > 1);
   rR = r_r + RW'(cd_r.len) - 1'b1;
   rA = r_r + RW'(Asrc.len) - 1'b1;
   rB = RW'(headW.len) - 2'd2 - elB_r;
   cR = cand(cd_r,  ~r_r,  rR, lastR,  ns_r, np_r, bus_we, bus_wdata);
   cA = cand(Asrc,  ~r_r,  rA, lastAw, ns_r, np_r, bus_we, bus_wdata);
   cB = cand(headW, elB_r, rB, lastBw, ns_r, np_r, bus_we, bus_wdata);
   vmC = ws_r | bus_we;  vvC = bv_n;
   cC = cand(cd_r, '0, '0, 1'b1, ns_r, np_r, vmC, vvC);   // bits of the current iteration

   // the counters after the current block's last iteration (lvlReset, then its loop)
   for (int j = 0; j < NL; j++) cntL[j] = (cd_r.lvl_en && (cd_r.lvl % NL) == j) ? '0 : cnt_r[j];
   la = cd_r.l_lvl % NL;
   lcond = {1'b0, cntL[la]} + 1'b1 < {1'b0, cd_r.l_count};
   if (cd_r.next == NX_LOOP) cntL[la] = condC_r ? cntL[la] + 1'b1 : '0;
   li = Asrc.l_lvl % NL;
   condCA = ((Asrc.lvl_en && (Asrc.lvl % NL) == li) ? (CNTW+1)'(1) : {1'b0, cntL[li]} + 1'b1)
            < {1'b0, Asrc.l_count};

   // ---- phase A: boundary
   edue  = r_r[RW-1];                                   // D <= t
   fireA = run_r && !more_r && edue &&
           (!last_r || cd_r.next != NX_LOOKUP || LW == 0 || drdy_r);
   repA  = fireA && !last_r;
   lastA = fireA && last_r;
   A_stop = 1'b0; A_tmiss = 1'b0; A_bm = 1'b0; ebA = SAi_r;
   case (cd_r.next)
      NX_STOP:   A_stop = 1'b1;
      NX_FIXED:  begin ebA = SAi_r; A_bm = SAm_r; end
      NX_LOOKUP: if (LW == 0 || TWmiss_r || TWstop_r) begin A_stop = 1'b1; A_tmiss = (LW > 0) && TWmiss_r; end
                 else begin ebA = TWi_r; A_bm = TWm_r; end
      NX_LOOP:   if (condC_r) begin ebA = SAi_r; A_bm = SAm_r; end
                 else if (cd_r.l_exit_stop) A_stop = 1'b1;
                 else begin ebA = SBi_r; A_bm = SBm_r; end
   endcase
   entA = lastA && !A_stop && !A_bm;
   runA = run_r && !(lastA && !entA);
   if (fireA) begin
      cr.a_kind = 2'd1; cr.a_blk = cb_r; cr.a_sched = D_r;
      if (repA) begin
         if (cd_r.lvl_en) begin                          // lvlStep
            li = cd_r.lvl % NL;
            cnt_n[li] = cnt_r[li] + 1'b1;
            for (int i = 0; i < NS; i++) acc_n[i][li] = acc_r[i][li] + step_r[i][li];
         end
      end else begin
         cnt_n = cntL;
         if (cd_r.lvl_en) begin                          // lvlReset
            li = cd_r.lvl % NL;
            for (int i = 0; i < NS; i++) acc_n[i][li] = '0;
         end
         if (cd_r.next == NX_LOOP) begin
            for (int i = 0; i < NS; i++) acc_n[i][la] = condC_r ? acc_n[i][la] + step_r[i][la] : '0;
            pred_bad = (lcond != condC_r) ||
                       (condC_r ? (SAi_r != cd_r.l_body) : (!cd_r.l_exit_stop && SBi_r != cd_r.l_exit));
         end
         if (cd_r.next == NX_FIXED) pred_bad = (SAi_r != cd_r.fixed_b);
         if (A_tmiss || (!A_stop && A_bm)) begin
            cr.am_valid = 1'b1; cr.am_target = A_tmiss;
            cr.am_idx = A_tmiss ? cb_r : ebA; cr.am_blk = A_tmiss ? cb_r : ebA;
         end
      end
   end else if (run_r && more_r && edue && !ov_r) begin
      // the iteration's end is due and entries remain: late now (flag when due)
      cr.a_kind = 2'd2; cr.a_blk = cb_r; cr.a_sched = D_r; ov_n = 1'b1;
   end

   // ---- phase B: start command (the queue's head, once due and its word is read)
   hbm = {1'b0, qb_r[0]} >= nb_r;
   popped = !runA && qle_r[0] && hrdy;
   entB = popped && !hbm;
   if (popped) begin
      for (int j = 0; j < NL; j++) cnt_n[j] = '0;          // a start resets every counter
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) acc_n[i][j] = '0;
      cr.b_valid = 1'b1; cr.b_blk = qb_r[0]; cr.b_sched = qT_r[0];
      if (hbm) begin cr.bm_valid = 1'b1; cr.bm_idx = qb_r[0]; end
   end
   run_n = runA || entB;

   // command queue: append this cycle's command, remove the head if started
   nv = qn_r;
   for (int i = 0; i < CMDQ; i++) begin
      vT[i] = qT_r[i]; vb_[i] = qb_r[i]; vi[i] = qi_r[i]; vle[i] = 1'b0; veq[i] = 1'b0;
      vm[i] = (i < qn_r) && qeq_r[i];                     // due now (a late one was recorded)
   end
   vT[CMDQ] = '0; vb_[CMDQ] = '0; vi[CMDQ] = '0; vm[CMDQ] = 1'b0;
   if (cmd_valid) begin
      vT[nv] = cmd_time; vb_[nv] = cmd_blk; vi[nv] = nid_r; vm[nv] = (cmd_time <= t);
      nv = nv + 1; nid_n = nid_r + 1'b1;
   end
   for (int i = 0; i <= CMDQ; i++) begin vle[i] = (vT[i] <= tp1); veq[i] = (vT[i] == tp1); end
   dd0 = RW'(tp1 - vT[0]);  dd1 = RW'(tp1 - vT[1]);
   elB_n = popped ? dd1 : dd0;
   // still queued and due now: late now
   qc = 0; f0i = -1; f1i = -1;
   for (int i = 0; i <= CMDQ; i++)
      if (vm[i]) begin
         qc = qc + 1;
         if (f0i < 0) f0i = i;
         if (i > 0 && f1i < 0) f1i = i;
      end
   if (popped && vm[0]) qc = qc - 1;
   cr.q_n = QNW'(qc);
   if (popped ? (f1i >= 0) : (f0i >= 0)) begin
      cr.q_blk = vb_[popped ? f1i : f0i]; cr.q_sched = vT[popped ? f1i : f0i];
   end
   if (popped) begin
      for (int i = 0; i < CMDQ; i++) begin
         vT[i] = vT[i+1]; vb_[i] = vb_[i+1]; vi[i] = vi[i+1]; vle[i] = vle[i+1]; veq[i] = veq[i+1];
      end
      nv = nv - 1;
   end
   if (nv > CMDQ) begin lost_n = 1'b1; nv = CMDQ; end     // queue full: the newest is dropped
   for (int i = 0; i < CMDQ; i++) begin
      qT_n[i] = vT[i]; qb_n[i] = vb_[i]; qi_n[i] = vi[i]; qle_n[i] = vle[i]; qeq_n[i] = veq[i];
   end
   qn_n = QNW'(nv);

   // ---- entering an iteration: R, A or B
   ent = repA || entA || entB;
   cX = repA ? cR : (entA ? cA : cB);
   if (repA) begin
      base_n = D_r; D_n = D_r + TW'(cd_r.len); r_n = rR; el_n = -r_r;
      it_n = it_r + 1'b1; last_n = lastR;
   end else if (entA) begin
      cb_n = ebA; cd_n = Asrc; base_n = D_r; D_n = D_r + TW'(Asrc.len); r_n = rA; el_n = -r_r;
      it_n = '0; last_n = lastAw; condC_n = condCA;
   end else if (entB) begin
      cb_n = qb_r[0]; cd_n = headW; base_n = qT_r[0]; D_n = qT_r[0] + TW'(headW.len); r_n = rB;
      el_n = elB_r + 1'b1; it_n = '0; last_n = lastBw; condC_n = (headW.l_count > 1);
   end
   if (ent) begin
      ov_n = 1'b0; dec_n = 1'b0;
      k_n = cX.go ? (SAW+1)'(1) : '0;
      more_n = cX.go ? cX.n1 : cX.nz;
      ec_n   = cX.go ? cd_n.head1 : cd_n.head0;
      ecam_n = cX.go ? cX.am1 : cX.am0;
      ecpm_n = cX.go ? cX.pm1 : cX.pm0;
   end
   wc_n = ent ? 3'd1 : ((wc_r >= 3'(TL)) ? wc_r : wc_r + 1'b1);
   for (int j = 0; j < NBUS; j++) ws_n[j] = (ent ? 1'b0 : ws_r[j]) | bus_we[j];
   dnear_n = ent ? cX.dnext : (r_r <= DL0);
   for (int i = 0; i < NS; i++)
      rel_n[i] = f3_r ? el_r + 1'b1 - RW'(snap_r[i]) : rel_r[i] + 1'b1;

   // ---- phase D: the lookup decision, D_LEAD cycles before the last iteration's end
   dC = (LW > 0) && runA && !ent && cd_r.next == NX_LOOKUP && last_r && !dec_r && dnear_r;
   dfire = ent ? cX.dnow : dC;
   cX_ok = ent ? cX.ok : cC.ok;
   if (dfire) begin
      cr.d_valid = 1'b1; cr.d_blk = cb_n; cr.d_sched = D_n; cr.d_ok = cX_ok;
      dec_n = 1'b1; dlc_n = 8'(D_LEAD - 1);
      taddr_n = ent ? cX.taddr : cC.taddr;  tmiss_n = ent ? cX.tmiss : cC.tmiss;
   end
   drdy_n = !ent && !dfire && dec_r && (dlc_r <= 8'd1);

   // ---- phase C: one schedule read
   // entry 0 of an iteration entered now: from its block word (candidate flags)
   if (ent && cX.go) begin
      cr.c_blk = cb_n;
      if (cX.am0)      begin cr.c_kind = 2'd2; cr.c_idx = (SAW+2)'(cd_n.start); end
      else if (cX.pm0) begin cr.c_kind = 2'd3; cr.c_idx = (SAW+2)'(cd_n.head0.pulse); end
      else begin
         cr.c_kind = 2'd1; cr.c_idx = (SAW+2)'(cd_n.start);
         tk_v = 1'b1; tk_base = base_n; tk_dt = cd_n.head0.dt; tk_toff = '0;
         tk_sub = SUBW'(cd_n.head0.sub % SPC); tk_pulse = cd_n.head0.pulse;
      end
   end
   // entry k of a running iteration: ec_r, due when el >= dt (+ its time offset)
   relsel = ec_r.toff_en ? rel_r[ec_r.toff % NS] : el_r;
   sl = relsel - RW'(ec_r.dt);
   dueC = !sl[RW-1] && (!ec_r.toff_en || wc_r >= 3'(TL));
   goC = runA && !ent && more_r && (ecam_r || ecpm_r || dueC);
   kp1 = k_r + 1'b1;
   kp1_lt_n = kp1 < cd_r.n;
   amk1 = ({1'b0, cd_r.start} + {1'b0, kp1}) >= {1'b0, ns_r};
   take = goC && kp1_lt_n && (kp1 >= HN);                 // entry k+1 from the stream
   case (kp1[1:0])
      2'd1: nx = cd_r.head1;
      2'd2: nx = cd_r.head2;
      2'd3: nx = cd_r.head3;
      default: nx = cd_r.head0;
   endcase
   if (kp1 >= HN) nx = (sqn_r != 0) ? sq_r[0] : s_q2;
   if (goC) begin
      cr.c_blk = cb_r;
      if (ecam_r)      begin cr.c_kind = 2'd2; cr.c_idx = (SAW+2)'(cd_r.start) + (SAW+2)'(k_r); end
      else if (ecpm_r) begin cr.c_kind = 2'd3; cr.c_idx = (SAW+2)'(ec_r.pulse); end
      else begin
         cr.c_kind = 2'd1; cr.c_idx = (SAW+2)'(cd_r.start) + (SAW+2)'(k_r);
         tk_v = 1'b1; tk_toff = ec_r.toff_en ? snap_r[ec_r.toff % NS] : '0;
      end
      k_n = kp1; more_n = kp1_lt_n; ec_n = nx; ecam_n = amk1; ecpm_n = {1'b0, nx.pulse} >= np_r;
      stream_bad = take && (sqn_r == 0) && !v2_r;
   end

   // ---- schedule stream: read entries HN.. ahead into a QD-entry queue
   v1_n = !ent && (pf_r < cd_r.n) && ({1'b0, sqn_r} + v1_r + v2_r < QD);
   pf_n = ent ? (SAW+1)'(HN) : pf_r + v1_n;
   v2_n = v1_r && !ent;
   sq_n = sq_r; sqn_n = sqn_r;
   if (ent) sqn_n = '0;
   else begin
      if (take && sqn_r != 0) begin
         for (int i = 0; i < QD - 1; i++) sq_n[i] = sq_r[i+1];
         sqn_n = sqn_r - 1'b1;
      end
      if (v2_r && !(take && sqn_r == 0)) begin
         if (sqn_n < QD) sq_n[sqn_n] = s_q2;
         stream_bad = stream_bad || (sqn_n >= QD);
         sqn_n = sqn_n + 1'b1;
      end
   end
end

always_ff @(posedge clk) begin
   // reads, addresses from registers
   s_q1 <= smem[saddr];  s_q2 <= s_q1;
   QW0 <= bmem[qb_r[0]];  QW0id <= qi_r[0];
   QW1 <= bmem[qb_r[1]];  QW1id <= qi_r[1];
   if (LW > 0) begin
      tq_r <= tmem[taddr_r];  tmiss2_r <= tmiss1_r;
      TW_r <= bmem[tq_r.blk];  TWi_r <= tq_r.blk;  TWstop_r <= tq_r.stop;  TWmiss_r <= tmiss2_r;
      TWm_r <= ({1'b0, tq_r.blk} >= nb_r);
   end
   if (entA)      begin SA_r <= bmem[pa1]; SAi_r <= pa1; SB_r <= bmem[pa2]; SBi_r <= pa2;
                        SAm_r <= ({1'b0, pa1} >= nb_r); SBm_r <= ({1'b0, pa2} >= nb_r); end
   else if (entB) begin SA_r <= bmem[pb1]; SAi_r <= pb1; SB_r <= bmem[pb2]; SBi_r <= pb2;
                        SAm_r <= ({1'b0, pb1} >= nb_r); SBm_r <= ({1'b0, pb2} >= nb_r); end
   // slot snapshot of the iteration entered 1 and 2 cycles ago (values after that cycle)
   for (int i = 0; i < NS; i++) begin
      if (f1_r) begin
         p1_r[i] <= sbase_r[i] + acc_r[i][0] + ((NL > 1) ? acc_r[i][(NL > 1) ? 1 : 0] : '0);
         p2_r[i] <= ((NL > 2) ? acc_r[i][(NL > 2) ? 2 : 0] : '0) + ((NL > 3) ? acc_r[i][(NL > 3) ? 3 : 0] : '0);
      end
      if (f2_r) snap_r[i] <= p1_r[i] + p2_r[i];
   end
   ec_r <= ec_n;  sq_r <= sq_n;
   cb_r <= cb_n;  cd_r <= cd_n;  base_r <= base_n;  D_r <= D_n;
   r_r <= r_n;  el_r <= el_n;  elB_r <= elB_n;  rel_r <= rel_n;
   qT_r <= qT_n;  qb_r <= qb_n;  qi_r <= qi_n;  qle_r <= qle_n;  qeq_r <= qeq_n;
   bv_r <= bv_n;  ws_r <= ws_n;  taddr_r <= taddr_n;
   if (rst) begin
      run_r <= 1'b0; k_r <= '0; it_r <= '0; ov_r <= 1'b0; last_r <= 1'b1; more_r <= 1'b0;
      ecam_r <= 1'b0; ecpm_r <= 1'b0; wc_r <= '0; f1_r <= 1'b0; f2_r <= 1'b0; f3_r <= 1'b0;
      for (int i = 0; i < NS; i++) sbase_r[i] <= '0;
      for (int j = 0; j < NL; j++) cnt_r[j] <= '0;
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) acc_r[i][j] <= '0;
      qn_r <= '0; lost_r <= 1'b0; nid_r <= '0; QW0v <= 1'b0; QW1v <= 1'b0;
      condC_r <= 1'b0; dec_r <= 1'b0; drdy_r <= 1'b0; dnear_r <= 1'b0; dlc_r <= '0; tmiss1_r <= 1'b0;
      pf_r <= '0; v1_r <= 1'b0; v2_r <= 1'b0; sqn_r <= '0;
   end else begin
      run_r <= run_n; k_r <= k_n; it_r <= it_n; ov_r <= ov_n; last_r <= last_n; more_r <= more_n;
      ecam_r <= ecam_n; ecpm_r <= ecpm_n; wc_r <= wc_n; f1_r <= ent; f2_r <= f1_r; f3_r <= f2_r;
      sbase_r <= sbase_n; cnt_r <= cnt_n; acc_r <= acc_n;
      qn_r <= qn_n; lost_r <= lost_n; nid_r <= nid_n;
      QW0v <= (qn_r > 0); QW1v <= (qn_r > 1);
      condC_r <= condC_n; dec_r <= dec_n; drdy_r <= drdy_n; dnear_r <= dnear_n; dlc_r <= dlc_n;
      tmiss1_r <= tmiss_n;
      pf_r <= pf_n; v1_r <= v1_n; v2_r <= v2_n; sqn_r <= sqn_n;
   end
end

// pragma translate_off
always @(posedge clk)
   if (!rst) begin
      if (pred_bad) $fatal(1, "qick2_player: read-ahead word is not the successor (t=%0d)", t_now);
      if (stream_bad) $fatal(1, "qick2_player: schedule stream not ready or full (t=%0d)", t_now);
   end
// pragma translate_on

assign st_run = run_r;  assign st_blk = cb_r;  assign st_iter = it_r;  assign st_k = k_r;
assign st_base = base_r;  assign st_pending = qn_r;

// ===================================================================== datapath
// Token of control cycle c: stage 1 (c+1) sums its start time and reads the pulse table
// (2 cycles); stage 3 (c+3) resolves sources from the slot snapshot, which is that of the
// token's iteration in that cycle (it is summed in the 3 cycles after the iteration is
// entered); products in 2*MP stages; frame stage FS.
typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk;
   logic [SAW+1:0] a; logic [PAW-1:0] pulse;
} tok_t;
tok_t tk1, tk2, tk3;
logic [TW-1:0] tk1_base; logic [DTW-1:0] tk1_dt; logic [SW-1:0] tk1_toff;
pulse_t pq1, pq2;
always_ff @(posedge clk) begin
   tk1 <= tok_t'{v: tk_v && !rst, t: t_now, S: '0, sub: tk_sub, blk: cr.c_blk, a: cr.c_idx, pulse: tk_pulse};
   tk1_base <= tk_base;  tk1_dt <= tk_dt;  tk1_toff <= tk_toff;
   tk2 <= tk1;  tk2.S <= tk1_base + TW'(tk1_dt) + TW'(tk1_toff);  if (rst) tk2.v <= 1'b0;
   tk3 <= tk2;  if (rst) tk3.v <= 1'b0;
   pq1 <= pmem[tk1.pulse];  pq2 <= pq1;
end

function automatic logic [SW-1:0] slot_of(input logic [SW-1:0] sn [NS], input logic [SIW-1:0] i);
   return sn[i % NS];
endfunction

typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk;
   logic [SAW+1:0] a; logic [PAW-1:0] pulse; logic [XW-1:0] tabs;
   logic [PW-1:0] freq; logic [PHVW-1:0] ph0; logic [GVW-1:0] gain; logic [EW-1:0] env;
   logic [DVW-1:0] dur; logic [PW-1:0] inc; logic [EPW-1:0] frate; logic [GRW-1:0] grate;
   logic [$clog2(NF > 1 ? NF : 2)-1:0] fi; logic [1:0] when_; logic ramp_end;
} res_t;
res_t rs;                                  // resolved (c+4)
res_t rp [2*MP];                           // alongside the products
logic [PW-1:0]  ftp [2*MP];                // freq * t_abs mod 2^PW
logic [EPW:0]   ddp [MP];                  // dur*(dur-1) mod 2^(EPW+1)
logic [PW-1:0]  qp  [MP];                  // phase given to the frame by a ramp end
always_ff @(posedge clk) begin
   res_t r;
   r.v = tk3.v && !rst; r.t = tk3.t; r.S = tk3.S; r.sub = tk3.sub; r.blk = tk3.blk; r.a = tk3.a;
   r.pulse = tk3.pulse;
   r.tabs  = XW'(tk3.t) * XW'(SPC) + XW'(tk3.sub);
   r.freq  = pq2.freq_s  ? PW'(slot_of(snap_r, pq2.freq[SIW-1:0]))   : pq2.freq;
   r.ph0   = pq2.phase_s ? PHVW'(slot_of(snap_r, pq2.phase[SIW-1:0])) : PHVW'(pq2.phase);
   r.gain  = pq2.gain_s  ? GVW'(slot_of(snap_r, pq2.gain[SIW-1:0]))   : GVW'(pq2.gain);
   r.dur   = pq2.dur_s   ? DVW'(slot_of(snap_r, pq2.dur[SIW-1:0]))    : DVW'(pq2.dur);
   r.inc   = pq2.inc_s   ? PW'(slot_of(snap_r, pq2.inc[SIW-1:0]))     : pq2.inc;
   r.frate = pq2.frate_s ? EPW'(slot_of(snap_r, pq2.frate[SIW-1:0]))  : pq2.frate;
   r.grate = pq2.grate_s ? GRW'(slot_of(snap_r, pq2.grate[SIW-1:0]))  : pq2.grate;
   r.env   = pq2.env;
   r.fi    = pq2.frame % NF;
   r.when_ = pq2.when_;  r.ramp_end = pq2.ramp_end;
   rs <= r;
   // products: freq * t_abs and dur*(dur-1), then frate * dur(dur-1)/2, MP stages each
   rp[0] <= rs;  rp[0].v <= rs.v && !rst;
   ftp[0] <= PW'(rs.freq * PW'(rs.tabs));
   ddp[0] <= (EPW+1)'(rs.dur) * ((EPW+1)'(rs.dur) - 1'b1);
   for (int i = 1; i < 2*MP; i++) begin rp[i] <= rp[i-1]; rp[i].v <= rp[i-1].v && !rst; ftp[i] <= ftp[i-1]; end
   for (int i = 1; i < MP; i++) ddp[i] <= ddp[i-1];
   qp[0] <= rp[MP-1].ramp_end ? PW'(EPW'(rp[MP-1].frate * EPW'(ddp[MP-1] >> 1)) >> RF) : '0;
   for (int i = 1; i < MP; i++) qp[i] <= qp[i-1];
end

// frame writes and records, delayed to the frame stage FS
logic [NF-1:0]    fwe_d  [1:FS];
logic [NF*PW-1:0] fwd_d  [1:FS];
crec_t            cr_d   [1:FS-1];
always_ff @(posedge clk) begin
   fwe_d[1] <= rst ? '0 : frame_we;  fwd_d[1] <= frame_wdata;  cr_d[1] <= rst ? '0 : cr;
   for (int i = 2; i <= FS; i++) begin fwe_d[i] <= rst ? '0 : fwe_d[i-1];  fwd_d[i] <= fwd_d[i-1]; end
   for (int i = 2; i <= FS-1; i++) cr_d[i] <= rst ? '0 : cr_d[i-1];
end

// stage FS-1: sums and the cycle's faults other than overlap (in the model's order)
typedef struct packed {
   logic v; logic [TW-1:0] t; logic [SUBW-1:0] sub; logic [XW-1:0] tabs; logic [PW-1:0] freq;
   logic [PHVW-1:0] ph0; logic [GVW-1:0] gain; logic [EW-1:0] env; logic [DVW-1:0] dur;
   logic [EPW-1:0] frate; logic [GRW-1:0] grate; logic [PW-1:0] q; logic [TW-1:0] S;
   logic [BAW-1:0] blk; logic [SAW+1:0] a; logic [PAW-1:0] pulse;
   logic [$clog2(NF > 1 ? NF : 2)-1:0] fi;
   logic [PW-1:0] incb, inct, pre;         // frame + incb: frame used; + inct: frame after
   logic [BUW-1:0] endp;
} pre_t;
pre_t pr;
crec_t cf;                                 // records at the frame stage
logic f_late, f_stale, f_under;            // flags of the cycle (overlap at FS)
logic fv1; logic [1:0] fk1; logic [BAW-1:0] fbk1; logic fav1; logic [SAW+1:0] fad1;  // before overlap
logic fv3; logic [1:0] fk3; logic [BAW-1:0] fbk3; logic fav3; logic [SAW+1:0] fad3;  // after
always_ff @(posedge clk) begin
   res_t r; crec_t c; logic [PW-1:0] ib, ia; logic la, lb, ld, sd, lc;
   r = rp[2*MP-1]; c = cr_d[FS-1];
   ib = (r.when_ == W_BEFORE) ? r.inc : '0;
   ia = (r.when_ == W_AFTER)  ? r.inc : '0;
   pr.v <= r.v && !rst; pr.t <= r.t; pr.sub <= r.sub; pr.tabs <= r.tabs; pr.freq <= r.freq;
   pr.ph0 <= r.ph0; pr.gain <= r.gain; pr.env <= r.env; pr.dur <= r.dur; pr.frate <= r.frate;
   pr.grate <= r.grate; pr.q <= qp[MP-1]; pr.S <= r.S; pr.blk <= r.blk; pr.a <= r.a;
   pr.pulse <= r.pulse; pr.fi <= r.fi;
   pr.incb <= ib;  pr.inct <= ib + ia + qp[MP-1];  pr.pre <= ftp[2*MP-1] + ib + PW'(r.ph0);
   pr.endp <= BUW'(r.tabs) + BUW'(r.dur);
   cf <= rst ? '0 : c;
   la = (c.a_kind == 2'd1 && c.a_sched != c.t) || c.a_kind == 2'd2;
   lb = c.b_valid && c.b_sched != c.t;
   ld = c.d_valid && c.t + TW'(D_LEAD) != c.d_sched;
   sd = c.d_valid && !c.d_ok;
   lc = c.c_kind == 2'd1 && r.S != r.t;
   f_late  <= la | lb | (c.q_n != 0) | ld | lc;
   f_stale <= sd;
   f_under <= c.am_valid | c.bm_valid | (c.c_kind >= 2'd2);
   fv1 <= 1'b1; fk1 <= '0; fbk1 <= '0; fav1 <= 1'b0; fad1 <= '0;
   if      (la)          begin fk1 <= 2'd0; fbk1 <= c.a_blk; end
   else if (c.am_valid)  begin fk1 <= 2'd3; fbk1 <= c.am_blk; end
   else if (lb)          begin fk1 <= 2'd0; fbk1 <= c.b_blk; end
   else if (c.bm_valid)  begin fk1 <= 2'd3; fbk1 <= c.bm_idx; end
   else if (c.q_n != 0)  begin fk1 <= 2'd0; fbk1 <= c.q_blk; end
   else if (ld)          begin fk1 <= 2'd0; fbk1 <= c.d_blk; end
   else if (sd)          begin fk1 <= 2'd2; fbk1 <= c.d_blk; end
   else if (lc)          begin fk1 <= 2'd0; fbk1 <= c.c_blk; fav1 <= 1'b1; fad1 <= c.c_idx; end
   else fv1 <= 1'b0;
   fv3 <= (c.c_kind >= 2'd2); fk3 <= 2'd3; fbk3 <= c.c_blk; fav3 <= (c.c_kind == 2'd2); fad3 <= (c.c_kind == 2'd2) ? c.c_idx : '0;
   if (rst) begin f_late <= 1'b0; f_stale <= 1'b0; f_under <= 1'b0; fv1 <= 1'b0; fv3 <= 1'b0; end
end

// stage FS: frames, end of pulses (overlap), flags and first fault; outputs registered
logic [PW-1:0]  frm_r [NF];
logic [BUW-1:0] busy_r;
always_ff @(posedge clk) begin
   logic [PW-1:0]  fw [NF];
   logic [PW-1:0]  f0;
   logic           ovl;
   logic           fv; logic [1:0] fk; logic [BAW-1:0] fbk; logic fav; logic [SAW+1:0] fad;
   for (int i = 0; i < NF; i++) fw[i] = fwe_d[FS][i] ? fwd_d[FS][i*PW +: PW] : frm_r[i];
   f0 = fw[pr.fi];
   ovl = pr.v && !OVERLAP_OK && (BUW'(pr.tabs) < busy_r);
   if (fv1)      begin fv = 1'b1; fk = fk1; fbk = fbk1; fav = fav1; fad = fad1; end
   else if (ovl) begin fv = 1'b1; fk = 2'd1; fbk = cf.c_blk; fav = 1'b1; fad = cf.c_idx; end
   else          begin fv = fv3; fk = fk3; fbk = fbk3; fav = fav3; fad = fad3; end
   if (rst) begin
      for (int i = 0; i < NF; i++) frm_r[i] <= '0;
      busy_r <= '0;
      fl_late <= 0; fl_overlap <= 0; fl_stale <= 0; fl_underrun <= 0; fl_cmd_lost <= 0;
      ff_valid <= 0; ff_kind <= '0; ff_t <= '0; ff_blk <= '0; ff_addr_valid <= 0; ff_addr <= '0;
      ps_valid <= 0; tr_valid <= 0;
   end else begin
      for (int i = 0; i < NF; i++) frm_r[i] <= fw[i];
      if (pr.v) begin
         frm_r[pr.fi] <= f0 + pr.inct;
         if (pr.endp > busy_r) busy_r <= pr.endp;
      end
      fl_late     <= fl_late | f_late;
      fl_overlap  <= fl_overlap | ovl;
      fl_stale    <= fl_stale | f_stale;
      fl_underrun <= fl_underrun | f_under;
      fl_cmd_lost <= lost_r;
      if (!ff_valid && fv) begin
         ff_valid <= 1'b1; ff_kind <= fk; ff_t <= cf.t; ff_blk <= fbk; ff_addr_valid <= fav; ff_addr <= fad;
      end
      ps_valid <= pr.v;
      tr_valid <= cf.v;
   end
   ps_t <= pr.t;  ps_sub <= pr.sub;  ps_tabs <= pr.tabs;  ps_freq <= pr.freq;
   ps_phase <= f0 + pr.pre;
   ps_frame <= f0 + pr.incb;  ps_ph0 <= pr.ph0;  ps_gain <= pr.gain;  ps_env <= pr.env;  ps_dur <= pr.dur;
   ps_frate <= pr.frate;  ps_grate <= pr.grate;  ps_q <= pr.q;  ps_sched <= pr.S;  ps_blk <= pr.blk;
   ps_addr <= pr.a;  ps_pulse <= pr.pulse;  ps_prev_end <= busy_r;
   tr_t <= cf.t;
   tr_a_kind <= cf.a_kind;  tr_a_blk <= cf.a_blk;  tr_a_sched <= cf.a_sched;
   tr_d_valid <= cf.d_valid;  tr_d_blk <= cf.d_blk;  tr_d_sched <= cf.d_sched;  tr_d_ok <= cf.d_ok;
   tr_am_valid <= cf.am_valid;  tr_am_target <= cf.am_target;  tr_am_idx <= cf.am_idx;
   tr_b_valid <= cf.b_valid;  tr_b_blk <= cf.b_blk;  tr_b_sched <= cf.b_sched;
   tr_bm_valid <= cf.bm_valid;  tr_bm_idx <= cf.bm_idx;
   tr_q_n <= cf.q_n;  tr_q_blk <= cf.q_blk;  tr_q_sched <= cf.q_sched;
   tr_c_kind <= cf.c_kind;  tr_c_idx <= cf.c_idx;  tr_c_blk <= cf.c_blk;
end

endmodule
