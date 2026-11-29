// qick2_player: QICK II tone player, one tone (lab prototype, simulation only).
//
// Implements the rules of the Lean model slab/verify/qick2-player/QickPlayer/Model.lean
// (written up in slab/notes/qick2-player-model.md) cycle for cycle; the design, the
// pipeline and what was checked are in slab/notes/qick2-player-rtl.md.
//
// TIME. t_now is the player's time in clock cycles (the absolute time base shared by all
// players). The control stage handles model cycle t in the clock cycle in which
// t_now == t: it takes that cycle's inputs (result-bus writes, slot writes, start
// commands that are due) and does the model's phases A (block boundary), B (command)
// and C (one schedule read) in that cycle. Frame writes are taken with the same cycle
// number and applied P_OUT - 1 cycles later, where frames are used. The pulse-start
// record of model cycle t, every other record of that cycle, the flags and the
// first-fault latch appear at the outputs in cycle t + P_OUT (P_OUT = 6).
// The generator adds its own latency; the DAC sample of player time t*SPC + sub
// therefore leaves at a fixed lead after t (6 + the generator's latency).
//
// MEMORIES. Every table is a synchronous memory read in one cycle into a register,
// with its address taken from registers (through at most a small mux or a 12-bit add):
// no table is read and used in the same cycle. The control loop needs, in the cycle a
// block is entered, that block's descriptor and its first entry with that entry's
// time-offset slot; these were read ahead:
//  * each schedule entry carries a copy of its pulse's time-offset field, and each block
//    word a copy of its first two schedule entries (both written by the loader);
//  * the successors of the current block (fixed or loop body, and loop exit) are read
//    in the cycle the block is entered, from the word just entered (two read ports for
//    phase A's successor, two for the head of the command queue);
//  * the words of the first two queued commands are read while they wait (a command
//    must reach the player at least 2 cycles before its time, else it starts late);
//  * a lookup is decided D_LEAD cycles before the block's scheduled end (rule 5 of the
//    model with the decision lead): result bits -> target address (cycle 1), target table
//    (cycle 2), block table (cycle 3); the target is entered at the block's end.
// The schedule is read through two ports at the current entry and the next.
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
   localparam int PWW  = 1+GRW + 1+EPW + 1+SIW + 2 + 1+PW + FIW + 1+DIMW + EW + 1+GIMW + 1+PW + 1+PW + 1,
   localparam int SEW  = PAW + 1+SIW + DTW + SUBW,
   localparam int BWW  = 2*SEW + 5+TAW+4*BIW+3 + BAW+1+BAW+CNTW+LIW + BAW + 2 + 1+LIW + CNTW + LENW + SAW+1 + SAW,
   localparam int TGW  = 1 + BAW,
   localparam int P_OUT = 6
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
   entry_t           head1;               // copy of sched[start + 1] (written by the loader)
   entry_t           head0;               // copy of sched[start]
   logic [4:0]       tlen;                // lookup: number of targets loaded
   logic [TAW-1:0]   tbase;               //         first target
   logic [4*BIW-1:0] bits;                //         bus bits, bits[0] = index bit 0
   logic [2:0]       nbits;               //         0..4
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

initial begin
   if (D_LEAD < 3) $fatal(1, "qick2_player: D_LEAD must be at least 3 (lookup pipeline)");
   if ($bits(pulse_t) != PWW || $bits(entry_t) != SEW || $bits(block_t) != BWW || $bits(target_t) != TGW)
      $fatal(1, "qick2_player: word layout and port widths disagree");
end

localparam logic [1:0] NX_STOP = 2'd0, NX_FIXED = 2'd1, NX_LOOKUP = 2'd2, NX_LOOP = 2'd3;
localparam logic [1:0] W_BEFORE = 2'd1, W_AFTER = 2'd2;

// ===================================================================== memories
// All synchronous: written by the loader, read in one cycle into a register.
pulse_t  pmem [1<<PAW];                   // pulse values (read by the datapath)
entry_t  smem [1<<SAW];                   // schedule (two read ports)
block_t  bmem [1<<BAW];                   // block table (seven read ports, see above)
target_t tmem [1<<TAW];                   // lookup targets
logic [SW-1:0] step_r [NS][NL];
logic [PAW:0] np_r;  logic [SAW:0] ns_r;  logic [BAW:0] nb_r;

always_ff @(posedge clk) begin
   if (pt_we) pmem[pt_addr] <= pulse_t'(pt_data);
   if (st_we) smem[st_addr] <= entry_t'(st_data);
   if (bt_we) bmem[bt_addr] <= block_t'(bt_data);
   if (tt_we) tmem[tt_addr] <= target_t'(tt_data);
   if (sp_we) step_r[sp_slot % NS][sp_lvl % NL] <= sp_data;
   if (dp_we) begin np_r <= dp_np; ns_r <= dp_ns; nb_r <= dp_nb; end
end

// ===================================================================== control state
localparam int IDW = $clog2(CMDQ) + 2;    // command ids (match a prefetched word to its command)
logic             run_r;
logic [BAW-1:0]   cb_r;
block_t           cd_r;
logic [TW-1:0]    base_r;
logic [SAW:0]     k_r;
logic [CNTW-1:0]  it_r;
logic             ov_r;
logic [SW-1:0]    snap_r  [NS];
logic [SW-1:0]    sbase_r [NS];
logic [CNTW-1:0]  cnt_r   [NL];
logic [SW-1:0]    acc_r   [NS][NL];
logic             bv_r [NBUS], bw_r [NBUS];
logic [TW-1:0]    bt_r [NBUS];
logic [TW-1:0]    qT_r [CMDQ];
logic [BAW-1:0]   qb_r [CMDQ];
logic [IDW-1:0]   qi_r [CMDQ];
logic [IDW-1:0]   nid_r;
logic [QNW-1:0]   qn_r;
logic             lost_r;
// read ahead
entry_t           sx, sy;                 // schedule: entries k and k+1 of last cycle's state
logic             fresh_r;                // a block or iteration was entered last cycle
logic             adv_r;                  // k advanced last cycle
block_t           SA_r, SB_r;             // successors of the current block: fixed / loop body,
logic [BAW-1:0]   SAi_r, SBi_r;           //   loop exit (read when it was entered)
logic             condC_r;                // the current block's loop test at its end
block_t           QW0, QW1;               // words of the first two queued commands
logic [IDW-1:0]   QW0id, QW1id;
logic             QW0v, QW1v;
// lookup pipeline (decision at td; target word in TW from td + 3)
logic             dec_r;                  // this iteration's lookup is decided
logic [7:0]       dlc_r;
logic [TAW-1:0]   taddr_r;  logic tmiss1_r;
target_t          tq_r;     logic tmiss2_r;
block_t           TW_r;     logic [BAW-1:0] TWi_r;  logic TWstop_r, TWmiss_r;

// next state
logic             run_n;
logic [BAW-1:0]   cb_n;
block_t           cd_n;
logic [TW-1:0]    base_n;
logic [SAW:0]     k_n;
logic [CNTW-1:0]  it_n;
logic             ov_n;
logic [SW-1:0]    snap_n  [NS];
logic [SW-1:0]    sbase_n [NS];
logic [CNTW-1:0]  cnt_n   [NL];
logic [SW-1:0]    acc_n   [NS][NL];
logic             bv_n [NBUS], bw_n [NBUS];
logic [TW-1:0]    bt_n [NBUS];
logic [TW-1:0]    qT_n [CMDQ];
logic [BAW-1:0]   qb_n [CMDQ];
logic [IDW-1:0]   qi_n [CMDQ];
logic [IDW-1:0]   nid_n;
logic [QNW-1:0]   qn_n;
logic             lost_n;
logic             fresh_n, adv_n, entA, entB, condC_n, dec_n;
logic [7:0]       dlc_n;
logic [TAW-1:0]   taddr_n;  logic tmiss_n;
logic             pred_bad;               // check: a prefetched word was not the one needed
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
   logic [1:0]       c_kind;  logic [SAW+1:0] c_idx;  logic [BAW-1:0] c_blk; logic c_late;
} crec_t;
crec_t cr;

// pulse token of this cycle
logic             tk_v;
logic [TW-1:0]    tk_S;
logic [SUBW-1:0]  tk_sub;
logic [PAW-1:0]   tk_pulse;
logic [SW-1:0]    tk_snap [NS];

// words read ahead, chosen from registers only
always_comb begin
   case (cd_r.next)
      NX_LOOP:   Asrc = condC_r ? SA_r : SB_r;
      NX_LOOKUP: Asrc = TW_r;
      default:   Asrc = SA_r;
   endcase
   hrdy  = (qn_r != 0) && ((QW0v && QW0id == qi_r[0]) || (QW1v && QW1id == qi_r[0]));
   headW = (QW0v && QW0id == qi_r[0]) ? QW0 : QW1;
   pa1 = (Asrc.next == NX_FIXED) ? Asrc.fixed_b : Asrc.l_body;   pa2 = Asrc.l_exit;
   pb1 = (headW.next == NX_FIXED) ? headW.fixed_b : headW.l_body; pb2 = headW.l_exit;
end

always_comb begin : control
   logic [TW-1:0]   t, D, S;
   logic [SAW+1:0]  a;
   entry_t          e;
   logic [SW-1:0]   toffv;
   logic [3:0]      x;
   logic            ok, vb, head_due, popped, ent, lcond;
   logic [BAW-1:0]  eb, hb;
   block_t          ew;
   logic [TW-1:0]   ebase, hT;
   int              li, nv, qi;
   logic [TW-1:0]   vT [CMDQ+1];
   logic [BAW-1:0]  vb_ [CMDQ+1];
   logic [IDW-1:0]  vi [CMDQ+1];
   logic            vnew [CMDQ+1];
   logic [BIW-1:0]  bit_;
   logic            ready;
   t = t_now;

   run_n = run_r; cb_n = cb_r; cd_n = cd_r; base_n = base_r; k_n = k_r; it_n = it_r; ov_n = ov_r;
   snap_n = snap_r; cnt_n = cnt_r; acc_n = acc_r; lost_n = lost_r; nid_n = nid_r;
   fresh_n = 1'b0; adv_n = 1'b0; entA = 1'b0; entB = 1'b0; condC_n = condC_r; dec_n = dec_r;
   dlc_n = (dec_r && dlc_r != 0) ? dlc_r - 1'b1 : dlc_r;
   taddr_n = taddr_r; tmiss_n = tmiss1_r; pred_bad = 1'b0;
   cr = '0; cr.v = 1'b1; cr.t = t;
   tk_v = 1'b0; tk_S = '0; tk_sub = '0; tk_pulse = '0; tk_snap = snap_r;

   // ---- phase 0: inputs of this cycle (bus, slot bases; commands below)
   bv_n = bv_r; bw_n = bw_r; bt_n = bt_r;
   for (int j = 0; j < NBUS; j++)
      if (bus_we[j]) begin bv_n[j] = bus_wdata[j]; bw_n[j] = 1'b1; bt_n[j] = t; end
   sbase_n = sbase_r;
   for (int i = 0; i < NS; i++)
      if (slot_we[i]) sbase_n[i] = slot_wdata[i*SW +: SW];

   // ---- phase A: boundary
   ent = 1'b0; eb = '0; ew = Asrc; ebase = '0;  // block to enter in phase A (its word: Asrc)
   if (run_r) begin
      D = base_r + TW'(cd_r.len);
      // a last iteration that ends in a lookup ends D_LEAD cycles after its decision
      ready = ({1'b0, it_r} + 1'b1 < {1'b0, cd_r.reps}) || (cd_r.next != NX_LOOKUP) ||
              (dec_r && dlc_r == 0);
      if (k_r >= cd_r.n && D <= t && ready) begin
         cr.a_kind = 2'd1; cr.a_blk = cb_r; cr.a_sched = D;
         if ({1'b0, it_r} + 1'b1 < {1'b0, cd_r.reps}) begin
            if (cd_r.lvl_en) begin                       // lvlStep
               li = cd_r.lvl % NL;
               cnt_n[li] = cnt_n[li] + 1'b1;
               for (int i = 0; i < NS; i++) acc_n[i][li] = acc_n[i][li] + step_r[i][li];
            end
            base_n = D; k_n = '0; it_n = it_r + 1'b1; ov_n = 1'b0; fresh_n = 1'b1; dec_n = 1'b0;
            for (int i = 0; i < NS; i++) begin
               snap_n[i] = sbase_n[i];
               for (int j = 0; j < NL; j++) snap_n[i] = snap_n[i] + acc_n[i][j];
            end
         end else begin
            if (cd_r.lvl_en) begin                       // lvlReset
               li = cd_r.lvl % NL;
               cnt_n[li] = '0;
               for (int i = 0; i < NS; i++) acc_n[i][li] = '0;
            end
            case (cd_r.next)
               NX_STOP:  run_n = 1'b0;
               NX_FIXED: begin
                  ent = 1'b1; eb = SAi_r; ebase = D;
                  pred_bad = (SAi_r != cd_r.fixed_b);
               end
               NX_LOOKUP: begin
                  if (TWmiss_r) begin
                     run_n = 1'b0;
                     cr.am_valid = 1'b1; cr.am_target = 1'b1; cr.am_idx = cb_r; cr.am_blk = cb_r;
                  end else if (TWstop_r) run_n = 1'b0;
                  else begin ent = 1'b1; eb = TWi_r; ebase = D; end
               end
               NX_LOOP: begin
                  li = cd_r.l_lvl % NL;
                  lcond = {1'b0, cnt_n[li]} + 1'b1 < {1'b0, cd_r.l_count};
                  pred_bad = (lcond != condC_r);
                  if (lcond) begin
                     cnt_n[li] = cnt_n[li] + 1'b1;
                     for (int i = 0; i < NS; i++) acc_n[i][li] = acc_n[i][li] + step_r[i][li];
                     ent = 1'b1; eb = SAi_r; ebase = D;
                     pred_bad = pred_bad | (SAi_r != cd_r.l_body);
                  end else begin
                     cnt_n[li] = '0;
                     for (int i = 0; i < NS; i++) acc_n[i][li] = '0;
                     if (cd_r.l_exit_stop) run_n = 1'b0;
                     else begin
                        ent = 1'b1; eb = SBi_r; ebase = D;
                        pred_bad = pred_bad | (SBi_r != cd_r.l_exit);
                     end
                  end
               end
            endcase
         end
      end else if (k_r < cd_r.n && D <= t && !ov_r) begin
         // the iteration's end is due and entries remain: late now (flag when due)
         cr.a_kind = 2'd2; cr.a_blk = cb_r; cr.a_sched = D; ov_n = 1'b1;
      end
   end
   if (ent) begin                                        // enter (phase A)
      if ({1'b0, eb} >= nb_r) begin
         run_n = 1'b0;
         cr.am_valid = 1'b1; cr.am_target = 1'b0; cr.am_idx = eb; cr.am_blk = eb;
      end else begin
         run_n = 1'b1; cb_n = eb; cd_n = ew; base_n = ebase; k_n = '0; it_n = '0; ov_n = 1'b0;
         fresh_n = 1'b1; entA = 1'b1; dec_n = 1'b0;
         for (int i = 0; i < NS; i++) begin
            snap_n[i] = sbase_n[i];
            for (int j = 0; j < NL; j++) snap_n[i] = snap_n[i] + acc_n[i][j];
         end
      end
   end

   // ---- phase B: start command (queue of due commands = entries with time <= t)
   nv = qn_r;
   for (int i = 0; i < CMDQ; i++) begin vT[i] = qT_r[i]; vb_[i] = qb_r[i]; vi[i] = qi_r[i]; vnew[i] = 1'b0; end
   vT[CMDQ] = '0; vb_[CMDQ] = '0; vi[CMDQ] = '0; vnew[CMDQ] = 1'b0;
   if (cmd_valid) begin
      vT[nv] = cmd_time; vb_[nv] = cmd_blk; vi[nv] = nid_r; vnew[nv] = 1'b1; nv = nv + 1;
      nid_n = nid_r + 1'b1;
   end
   hT = vT[0]; hb = vb_[0];
   head_due = (nv > 0) && (hT <= t);
   // the head starts only once its word has been read (it was queued 2 cycles ago)
   popped = !run_n && head_due && hrdy;
   if (popped) begin
      for (int i = 0; i < CMDQ; i++) begin vT[i] = vT[i+1]; vb_[i] = vb_[i+1]; vi[i] = vi[i+1]; vnew[i] = vnew[i+1]; end
      nv = nv - 1;
      for (int j = 0; j < NL; j++) cnt_n[j] = '0;          // a start resets every counter
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) acc_n[i][j] = '0;
      cr.b_valid = 1'b1; cr.b_blk = hb; cr.b_sched = hT;
      if ({1'b0, hb} >= nb_r) begin
         run_n = 1'b0;
         cr.bm_valid = 1'b1; cr.bm_idx = hb;
      end else begin
         run_n = 1'b1; cb_n = hb; cd_n = headW; base_n = hT; k_n = '0; it_n = '0; ov_n = 1'b0;
         fresh_n = 1'b1; entB = 1'b1; dec_n = 1'b0;
         for (int i = 0; i < NS; i++) snap_n[i] = sbase_n[i];
      end
   end
   // a command due in this cycle (its time is now, or it arrived late) and not started:
   // late now
   qi = 0;
   for (int i = 0; i < CMDQ + 1; i++)
      if (i < nv && (vT[i] == t || (vnew[i] && vT[i] < t))) begin
         if (qi == 0) begin cr.q_blk = vb_[i]; cr.q_sched = vT[i]; end
         qi = qi + 1;
      end
   cr.q_n = QNW'(qi);
   if (nv > CMDQ) begin lost_n = 1'b1; nv = CMDQ; end     // queue full: the newest is dropped
   for (int i = 0; i < CMDQ; i++) begin qT_n[i] = vT[i]; qb_n[i] = vb_[i]; qi_n[i] = vi[i]; end
   qn_n = QNW'(nv);

   // a block entered now: its loop test at its end (counters change only at its own
   // boundaries: its repeats step, then clear, its own level)
   if (entA || entB) begin
      li = cd_n.l_lvl % NL;
      condC_n = ((cd_n.lvl_en && (cd_n.lvl % NL) == li) ? (CNTW+1)'(1)
                 : {1'b0, cnt_n[li]} + 1'b1) < {1'b0, cd_n.l_count};
   end

   // ---- phase D: the lookup decision, D_LEAD cycles before the last iteration's end
   if (run_n && cd_n.next == NX_LOOKUP && !dec_n && !({1'b0, it_n} + 1'b1 < {1'b0, cd_n.reps}) &&
       base_n + TW'(cd_n.len) <= t + TW'(D_LEAD)) begin
      x = '0; ok = 1'b1;
      for (int j = 0; j < 4; j++)
         if (j < cd_n.nbits) begin
            bit_ = cd_n.bits[j*BIW +: BIW];
            vb = bw_n[bit_] && (bt_n[bit_] >= base_n);   // written in [base, t]
            ok = ok & vb;
            x[j] = vb & bv_n[bit_];
         end
      cr.d_valid = 1'b1; cr.d_blk = cb_n; cr.d_sched = base_n + TW'(cd_n.len); cr.d_ok = ok;
      dec_n = 1'b1; dlc_n = 8'(D_LEAD - 1);
      taddr_n = TAW'(cd_n.tbase + x); tmiss_n = !({1'b0, x} < cd_n.tlen);
   end

   // ---- phase C: one schedule read
   if (run_n && k_n < cd_n.n) begin
      a = (SAW+2)'(cd_n.start) + (SAW+2)'(k_n);
      cr.c_blk = cb_n;
      if (a >= (SAW+2)'(ns_r)) begin
         cr.c_kind = 2'd2; cr.c_idx = a; k_n = k_n + 1'b1; adv_n = 1'b1;
      end else begin
         // entry k: from the block word (k < 2 after an entry) or the schedule ports
         if (fresh_n || fresh_r) e = (k_n == 0) ? cd_n.head0 : cd_n.head1;
         else                    e = adv_r ? sy : sx;
         if ({1'b0, e.pulse} >= np_r) begin
            cr.c_kind = 2'd3; cr.c_idx = (SAW+2)'(e.pulse); k_n = k_n + 1'b1; adv_n = 1'b1;
         end else begin
            toffv = e.toff_en ? snap_n[e.toff % NS] : '0;
            S = base_n + TW'(e.dt) + TW'(toffv);
            if (S <= t) begin
               cr.c_kind = 2'd1; cr.c_idx = a; cr.c_late = (S != t);
               tk_v = 1'b1; tk_S = S; tk_sub = SUBW'(e.sub % SPC); tk_pulse = e.pulse; tk_snap = snap_n;
               k_n = k_n + 1'b1; adv_n = 1'b1;
            end
         end
      end
   end
end

always_ff @(posedge clk) begin
   // reads, addresses from registers
   sx <= smem[SAW'(cd_r.start + k_r)];
   sy <= smem[SAW'(cd_r.start + k_r + 1'b1)];
   QW0 <= bmem[qb_r[0]];  QW0id <= qi_r[0];
   QW1 <= bmem[qb_r[1]];  QW1id <= qi_r[1];
   tq_r <= tmem[taddr_r];  tmiss2_r <= tmiss1_r;
   TW_r <= bmem[tq_r.blk];  TWi_r <= tq_r.blk;  TWstop_r <= tq_r.stop;  TWmiss_r <= tmiss2_r;
   if (entA)      begin SA_r <= bmem[pa1]; SAi_r <= pa1; SB_r <= bmem[pa2]; SBi_r <= pa2; end
   else if (entB) begin SA_r <= bmem[pb1]; SAi_r <= pb1; SB_r <= bmem[pb2]; SBi_r <= pb2; end
   if (rst) begin
      run_r <= 1'b0; cb_r <= '0; cd_r <= '0; base_r <= '0; k_r <= '0; it_r <= '0; ov_r <= 1'b0;
      for (int i = 0; i < NS; i++) begin snap_r[i] <= '0; sbase_r[i] <= '0; end
      for (int j = 0; j < NL; j++) cnt_r[j] <= '0;
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) acc_r[i][j] <= '0;
      for (int j = 0; j < NBUS; j++) begin bv_r[j] <= 1'b0; bw_r[j] <= 1'b0; bt_r[j] <= '0; end
      for (int i = 0; i < CMDQ; i++) begin qT_r[i] <= '0; qb_r[i] <= '0; qi_r[i] <= '0; end
      qn_r <= '0; lost_r <= 1'b0; nid_r <= '0; QW0v <= 1'b0; QW1v <= 1'b0;
      fresh_r <= 1'b0; adv_r <= 1'b0; condC_r <= 1'b0; dec_r <= 1'b0; dlc_r <= '0;
      taddr_r <= '0; tmiss1_r <= 1'b0;
   end else begin
      run_r <= run_n; cb_r <= cb_n; cd_r <= cd_n; base_r <= base_n; k_r <= k_n; it_r <= it_n; ov_r <= ov_n;
      snap_r <= snap_n; sbase_r <= sbase_n; cnt_r <= cnt_n; acc_r <= acc_n;
      bv_r <= bv_n; bw_r <= bw_n; bt_r <= bt_n;
      qT_r <= qT_n; qb_r <= qb_n; qi_r <= qi_n; qn_r <= qn_n; lost_r <= lost_n; nid_r <= nid_n;
      QW0v <= (qn_r > 0); QW1v <= (qn_r > 1);
      fresh_r <= fresh_n; adv_r <= adv_n; condC_r <= condC_n; dec_r <= dec_n; dlc_r <= dlc_n;
      taddr_r <= taddr_n; tmiss1_r <= tmiss_n;
   end
end

// pragma translate_off
always @(posedge clk)
   if (!rst && pred_bad) $fatal(1, "qick2_player: read-ahead word is not the successor (t=%0d)", t_now);
// pragma translate_on

assign st_run = run_r;  assign st_blk = cb_r;  assign st_iter = it_r;  assign st_k = k_r;
assign st_base = base_r;  assign st_pending = qn_r;

// ===================================================================== datapath
// stage 1-2: pulse table read (address from the stage-1 token); token alongside
pulse_t pq2;
typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk;
   logic [SAW+1:0] a; logic [PAW-1:0] pulse;
} tok_t;
tok_t tk1, tk2;
logic [SW-1:0] sn1 [NS], sn2 [NS];
always_ff @(posedge clk) begin
   pq2 <= pmem[tk1.pulse];
   tk1 <= tok_t'{v: tk_v && !rst, t: t_now, S: tk_S, sub: tk_sub, blk: cr.c_blk, a: cr.c_idx, pulse: tk_pulse};
   tk2 <= tk1;  if (rst) tk2.v <= 1'b0;
   sn1 <= tk_snap;  sn2 <= sn1;
end

// stage 2 -> 3: resolve sources from the slot snapshot taken at the iteration's start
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
res_t r3, r4, r5;
logic [EPW:0]  dd4;                        // dur*(dur-1) mod 2^(EPW+1)
logic [PW-1:0] ft4, ft5;                   // freq * t_abs mod 2^PW
logic [PW-1:0] q5;

always_ff @(posedge clk) begin
   res_t r;
   r.v = tk2.v && !rst; r.t = tk2.t; r.S = tk2.S; r.sub = tk2.sub; r.blk = tk2.blk; r.a = tk2.a;
   r.pulse = tk2.pulse;
   r.tabs  = XW'(tk2.t) * XW'(SPC) + XW'(tk2.sub);
   r.freq  = pq2.freq_s  ? PW'(slot_of(sn2, pq2.freq[SIW-1:0]))   : pq2.freq;
   r.ph0   = pq2.phase_s ? PHVW'(slot_of(sn2, pq2.phase[SIW-1:0])) : PHVW'(pq2.phase);
   r.gain  = pq2.gain_s  ? GVW'(slot_of(sn2, pq2.gain[SIW-1:0]))   : GVW'(pq2.gain);
   r.dur   = pq2.dur_s   ? DVW'(slot_of(sn2, pq2.dur[SIW-1:0]))    : DVW'(pq2.dur);
   r.inc   = pq2.inc_s   ? PW'(slot_of(sn2, pq2.inc[SIW-1:0]))     : pq2.inc;
   r.frate = pq2.frate_s ? EPW'(slot_of(sn2, pq2.frate[SIW-1:0]))  : pq2.frate;
   r.grate = pq2.grate_s ? GRW'(slot_of(sn2, pq2.grate[SIW-1:0]))  : pq2.grate;
   r.env   = pq2.env;
   r.fi    = pq2.frame % NF;
   r.when_ = pq2.when_;  r.ramp_end = pq2.ramp_end;
   r3 <= r;
   // stage 3 -> 4: products
   r4  <= r3;  r4.v <= r3.v && !rst;
   dd4 <= (EPW+1)'(r3.dur) * ((EPW+1)'(r3.dur) - 1'b1);
   ft4 <= PW'(r3.freq * r3.tabs);
   // stage 4 -> 5: phase given to the frame by a continuous ramp end
   r5  <= r4;  r5.v <= r4.v && !rst;
   ft5 <= ft4;
   q5  <= r4.ramp_end ? PW'(EPW'(r4.frate * EPW'(dd4 >> 1)) >> RF) : '0;
end

// frame writes, delayed to stage 5 (the stage of model cycle t's pulse)
logic [NF-1:0]    fwe_d  [1:5];
logic [NF*PW-1:0] fwd_d  [1:5];
crec_t            cr_d   [1:5];
always_ff @(posedge clk) begin
   fwe_d[1] <= rst ? '0 : frame_we;  fwd_d[1] <= frame_wdata;  cr_d[1] <= rst ? '0 : cr;
   for (int i = 2; i <= 5; i++) begin
      fwe_d[i] <= rst ? '0 : fwe_d[i-1];  fwd_d[i] <= fwd_d[i-1];  cr_d[i] <= rst ? '0 : cr_d[i-1];
   end
end

// stage 5: frames, end of pulses (overlap), flags and first fault; outputs registered
logic [PW-1:0]  frm_r [NF];
logic [BUW-1:0] busy_r;
logic           tr_v5;
always_ff @(posedge clk) begin
   logic [PW-1:0]  fw [NF];
   logic [PW-1:0]  f0, fb, fa;
   logic [BUW-1:0] endp;
   logic           ovl;
   crec_t          c;
   logic           fv; logic [1:0] fk; logic [BAW-1:0] fbk; logic fav; logic [SAW+1:0] fad;
   c = cr_d[5];
   for (int i = 0; i < NF; i++) fw[i] = fwe_d[5][i] ? fwd_d[5][i*PW +: PW] : frm_r[i];
   f0 = fw[r5.fi];
   fb = (r5.when_ == W_BEFORE) ? f0 + r5.inc : f0;
   fa = (r5.when_ == W_AFTER)  ? fb + r5.inc : fb;
   endp = BUW'(r5.tabs) + BUW'(r5.dur);
   ovl  = r5.v && !OVERLAP_OK && (BUW'(r5.tabs) < busy_r);
   // faults of the cycle in the model's order: boundary, command, read
   fv = 1'b0; fk = '0; fbk = '0; fav = 1'b0; fad = '0;
   if      ((c.a_kind == 2'd1 && c.a_sched != c.t) || c.a_kind == 2'd2)
                                       begin fv = 1; fk = 2'd0; fbk = c.a_blk; end
   else if (c.am_valid)                begin fv = 1; fk = 2'd3; fbk = c.am_blk; end
   else if (c.b_valid && c.b_sched != c.t)
                                       begin fv = 1; fk = 2'd0; fbk = c.b_blk; end
   else if (c.bm_valid)                begin fv = 1; fk = 2'd3; fbk = c.bm_idx; end
   else if (c.q_n != 0)                begin fv = 1; fk = 2'd0; fbk = c.q_blk; end
   else if (c.d_valid && c.t + TW'(D_LEAD) != c.d_sched)
                                       begin fv = 1; fk = 2'd0; fbk = c.d_blk; end
   else if (c.d_valid && !c.d_ok)      begin fv = 1; fk = 2'd2; fbk = c.d_blk; end
   else if (c.c_kind == 2'd1 && c.c_late)
                                       begin fv = 1; fk = 2'd0; fbk = c.c_blk; fav = 1; fad = c.c_idx; end
   else if (c.c_kind == 2'd1 && ovl)   begin fv = 1; fk = 2'd1; fbk = c.c_blk; fav = 1; fad = c.c_idx; end
   else if (c.c_kind == 2'd2)          begin fv = 1; fk = 2'd3; fbk = c.c_blk; fav = 1; fad = c.c_idx; end
   else if (c.c_kind == 2'd3)          begin fv = 1; fk = 2'd3; fbk = c.c_blk; end
   if (rst) begin
      for (int i = 0; i < NF; i++) frm_r[i] <= '0;
      busy_r <= '0;
      fl_late <= 0; fl_overlap <= 0; fl_stale <= 0; fl_underrun <= 0; fl_cmd_lost <= 0;
      ff_valid <= 0; ff_kind <= '0; ff_t <= '0; ff_blk <= '0; ff_addr_valid <= 0; ff_addr <= '0;
      ps_valid <= 0; tr_valid <= 0;
   end else begin
      for (int i = 0; i < NF; i++) frm_r[i] <= fw[i];
      if (r5.v) begin
         frm_r[r5.fi] <= fa + q5;
         if (endp > busy_r) busy_r <= endp;
      end
      fl_late     <= fl_late | (c.a_kind == 2'd1 && c.a_sched != c.t) | (c.a_kind == 2'd2)
                     | (c.b_valid && c.b_sched != c.t) | (c.q_n != 0) | (c.c_kind == 2'd1 && c.c_late)
                     | (c.d_valid && c.t + TW'(D_LEAD) != c.d_sched);
      fl_overlap  <= fl_overlap | (c.c_kind == 2'd1 && ovl);
      fl_stale    <= fl_stale | (c.d_valid && !c.d_ok);
      fl_underrun <= fl_underrun | c.am_valid | c.bm_valid | (c.c_kind >= 2'd2);
      fl_cmd_lost <= lost_r;
      if (!ff_valid && fv) begin
         ff_valid <= 1'b1; ff_kind <= fk; ff_t <= c.t; ff_blk <= fbk; ff_addr_valid <= fav; ff_addr <= fad;
      end
      ps_valid <= r5.v;
      tr_valid <= c.v;
   end
   ps_t <= r5.t;  ps_sub <= r5.sub;  ps_tabs <= r5.tabs;  ps_freq <= r5.freq;
   ps_phase <= ft5 + fb + PW'(r5.ph0);
   ps_frame <= fb;  ps_ph0 <= r5.ph0;  ps_gain <= r5.gain;  ps_env <= r5.env;  ps_dur <= r5.dur;
   ps_frate <= r5.frate;  ps_grate <= r5.grate;  ps_q <= q5;  ps_sched <= r5.S;  ps_blk <= r5.blk;
   ps_addr <= r5.a;  ps_pulse <= r5.pulse;  ps_prev_end <= busy_r;
   tr_t <= c.t;
   tr_a_kind <= c.a_kind;  tr_a_blk <= c.a_blk;  tr_a_sched <= c.a_sched;
   tr_d_valid <= c.d_valid;  tr_d_blk <= c.d_blk;  tr_d_sched <= c.d_sched;  tr_d_ok <= c.d_ok;
   tr_am_valid <= c.am_valid;  tr_am_target <= c.am_target;  tr_am_idx <= c.am_idx;
   tr_b_valid <= c.b_valid;  tr_b_blk <= c.b_blk;  tr_b_sched <= c.b_sched;
   tr_bm_valid <= c.bm_valid;  tr_bm_idx <= c.bm_idx;
   tr_q_n <= c.q_n;  tr_q_blk <= c.q_blk;  tr_q_sched <= c.q_sched;
   tr_c_kind <= c.c_kind;  tr_c_idx <= c.c_idx;  tr_c_blk <= c.c_blk;
end

endmodule
