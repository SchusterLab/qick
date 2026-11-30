// qick2_player: QICK II tone player, one tone (lab prototype), half-rate control.
//
// Implements the rules of the Lean model slab/verify/qick2-player/QickPlayer/Model.lean
// (written up in slab/notes/qick2-player-model.md) cycle for cycle; the design, the
// pipeline and what was checked are in slab/notes/qick2-player-rtl.md.
//
// CLOCKS. clk is the generator clock (599.04 MHz); clk2 is a phase-locked clock at half
// that rate whose rising edges coincide with every other rising edge of clk (one MMCM
// output pair, or a BUFGCE_DIV by 2 beside the BUFGCE of clk). There is no asynchronous
// crossing: every clk <-> clk2 path is timed as a path of one fast cycle.
//
// TIME. t_now is the player's time in fast cycles (the absolute time base shared by all
// players). The control runs on clk2 and handles two model cycles per slow cycle, a
// pair (te, te + 1), te the fast cycle that ends half a slow cycle before a clk2 edge;
// the pair's parity is not fixed. Its inputs are captured at the clk2 edge after te + 1
// (te's from a register on clk), the pair is computed in the next slow cycle, and its
// records and pulse tokens are serialised to the datapath on clk in the slow cycle after
// that. The records of model cycle t, the pulse-start record, the flags and the first
// fault appear at the outputs in fast cycle t + P_OUT.
//
// PAIR RULE (the model's rule 18): no block boundary or command start in the cycle after
// another. A pair therefore has at most one event (a boundary, a command start, or both
// in the same cycle), and the pair's logic is: from registers, the even cycle's event
// and schedule read; the odd cycle's event, from registers and the even cycle's read;
// for every candidate iteration (repeat, successor, queued command, entered at the even
// or at the odd cycle) its reads in the rest of the pair, in parallel; then a choice.
// Times are counts of fast cycles relative to te (stepped by 2 per pair: a slow-cycle
// count and a phase bit), whose signs are the "due" flags.
//
// MEMORIES. Every table read by the control is a one-read-port block RAM read on clk2
// (data the next slow cycle), written by the loader on clk. The block table has three
// copies: one for the control (successor and lookup target), one for each half of the
// pair's start commands (a command's word is read when it arrives and kept in a word
// store by command id). A block word carries copies of its first HN = 8 schedule
// entries; entries 8.. are streamed two per slow cycle from two schedule banks (even and
// odd addresses). The pulse table is read by the datapath on clk.
//
// LEADS (fast cycles; the model's Cfg): decision lead D_LEAD >= 8, minimum block length
// L_MIN = 6 (fixed or loop next), time-offset lead TL = 6, command notice CNOTICE = 6
// (a start command arriving with less is recorded late at its arrival and started no
// earlier than arrival + 6).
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
   parameter int D_LEAD = 8,    // decision lead (fast cycles, >= 8): the model's Cfg.dlead
   localparam int TL   = 6,     // time-offset lead: the model's Cfg.tlead
   localparam int L_MIN = 6,    // minimum block length (fixed / loop next): the model's Cfg.lmin
   localparam int CNOTICE = 6,  // command notice: the model's Cfg.cnotice
   localparam int HN   = 8,     // schedule entries copied into a block word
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
   localparam int BWW  = HN*SEW + TLW+TAWX+LWX*BIW+NBW + BAW+1+BAW+CNTW+LIW + BAW + 2 + 1+LIW + CNTW + LENW + SAW+1 + SAW,
   localparam int TGW  = 1 + BAW,
   localparam int FS   = 15,                              // frame stage (from datapath stage 1)
   localparam int SER  = 4,                               // model cycle t enters stage 1 at t + SER
   localparam int P_OUT = FS + 1 + SER
)(
   input  logic                 clk,
   input  logic                 clk2,         // clk / 2, phase-locked (see CLOCKS)
   input  logic                 rst,          // synchronous, at least 2 fast cycles; clears the player, not the tables
   input  logic [TW-1:0]        t_now,
   // ---- table write ports (clk)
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
   // ---- run-time inputs of cycle t_now (clk)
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
   // ---- readable state (control, clk2)
   output logic                 st_run,
   output logic [BAW-1:0]       st_blk,
   output logic [CNTW-1:0]      st_iter,
   output logic [SAW:0]         st_k,
   output logic [TW-1:0]        st_base,
   output logic [QNW-1:0]       st_pending,
   // ---- every record of model cycle tr_t (for replay against the model)
   output logic                 tr_valid,
   output logic [TW-1:0]        tr_t,
   output logic                 tr_s_valid,   // start command with short notice (late at arrival)
   output logic [BAW-1:0]       tr_s_blk,
   output logic [TW-1:0]        tr_s_sched,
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
   entry_t [HN-1:0]  head;                // copies of sched[start + HN-1] ... sched[start]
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

localparam int RQ  = 8;                   // schedule queue behind the two-entry window
localparam int RW0 = (LENW > DTW) ? LENW : DTW;
localparam int RW  = ((RW0 > SW) ? RW0 : SW) + 3;    // relative times (signed)
localparam int IDW = $clog2(CMDQ) + 2;    // command ids
localparam int QSW = $clog2(CMDQ);        // word store slot (id mod CMDQ)
localparam int MP  = 5;                   // register stages after each wide product
localparam int SAH = (SAW > 1) ? SAW - 1 : 1;   // schedule bank address
localparam logic signed [RW-1:0] DLs = RW'(D_LEAD), DLm1 = RW'(D_LEAD - 1);

initial begin
   if (D_LEAD < 8) $fatal(1, "qick2_player: D_LEAD must be at least 8 (lookup pipeline)");
   if ((1 << $clog2(CMDQ)) != CMDQ) $fatal(1, "qick2_player: CMDQ must be a power of two");
   if (!(LW == 0 || LW == 2 || LW == 4)) $fatal(1, "qick2_player: LW must be 0, 2 or 4");
   if (NL > 4) $fatal(1, "qick2_player: at most 4 loop levels (slot snapshot adder)");
   if (FS != 5 + 2*MP) $fatal(1, "qick2_player: FS must be 5 + 2*MP");
   if ($bits(pulse_t) != PWW || $bits(entry_t) != SEW || $bits(block_t) != BWW || $bits(target_t) != TGW)
      $fatal(1, "qick2_player: word layout and port widths disagree");
end

localparam logic [1:0] NX_STOP = 2'd0, NX_FIXED = 2'd1, NX_LOOKUP = 2'd2, NX_LOOP = 2'd3;
localparam logic [1:0] W_BEFORE = 2'd1, W_AFTER = 2'd2;

// ===================================================================== memories
// written on clk; read on clk2 (the pulse table on clk), one read port each, data in
// the next cycle of the reading clock
(* ram_style = "block" *) logic [PWW-1:0] pmem  [1<<PAW];   // pulse values
(* ram_style = "block" *) logic [SEW-1:0] smem0 [1<<SAH];   // schedule, even addresses
(* ram_style = "block" *) logic [SEW-1:0] smem1 [1<<SAH];   //           odd addresses
(* ram_style = "block" *) logic [BWW-1:0] bmem  [1<<BAW];   // block table: control
(* ram_style = "block" *) logic [BWW-1:0] bmemE [1<<BAW];   //   commands of the even cycle
(* ram_style = "block" *) logic [BWW-1:0] bmemO [1<<BAW];   //   commands of the odd cycle
(* ram_style = "block" *) logic [TGW-1:0] tmem  [1<<TAWX];  // lookup targets
logic [SW-1:0] step_f [NS][NL];
logic [PAW:0] np_f;  logic [SAW:0] ns_f;  logic [BAW:0] nb_f;

always_ff @(posedge clk) begin
   if (pt_we) pmem[pt_addr] <= pt_data;
   if (st_we && !st_addr[0]) smem0[SAH'(st_addr >> 1)] <= st_data;
   if (st_we &&  st_addr[0]) smem1[SAH'(st_addr >> 1)] <= st_data;
   if (bt_we) begin bmem[bt_addr] <= bt_data; bmemE[bt_addr] <= bt_data; bmemO[bt_addr] <= bt_data; end
   if (tt_we && LW > 0) tmem[TAWX'(tt_addr)] <= tt_data;
   if (sp_we) step_f[sp_slot % NS][sp_lvl % NL] <= sp_data;
   if (dp_we) begin np_f <= dp_np; ns_f <= dp_ns; nb_f <= dp_nb; end
end
// loader registers, re-registered on clk2
logic [SW-1:0] step_r [NS][NL];
logic [PAW:0] np_r;  logic [SAW:0] ns_r;  logic [BAW:0] nb_r;
always_ff @(posedge clk2) begin step_r <= step_f; np_r <= np_f; ns_r <= ns_f; nb_r <= nb_f; end

// ===================================================================== input capture
typedef struct packed {
   logic             cv;  logic [BAW-1:0] cb;  logic [TW-1:0] ct;
   logic [NS-1:0]    swe; logic [NS*SW-1:0] swd;
   logic [NBUS-1:0]  bwe, bwd;
} inp_t;
inp_t ip, i1, inE, inO;
logic [TW-1:0] te_r;
assign ip = '{cv: cmd_valid, cb: cmd_blk, ct: cmd_time, swe: slot_we, swd: slot_wdata,
              bwe: bus_we, bwd: bus_wdata};
always_ff @(posedge clk) i1 <= rst ? '0 : ip;
always_ff @(posedge clk2) begin
   inE <= rst ? '0 : i1;  inO <= rst ? '0 : ip;  te_r <= t_now - 1'b1;
end

// ===================================================================== control state (clk2)
// Relative times (fast cycles, signed RW bits, at the pair's even cycle te):
//   r_r   = D - te - 1, D the iteration's scheduled end: its sign is "the end is due"
//   el_r  = te - base (cycles since the iteration's scheduled start)
//   elB_r = te - T of the first queued command
//   we_r  = te - went (cycles since the iteration was entered; saturates at 7)
typedef struct packed {
   entry_t e;
   logic v, am, pm;                       // index < n; address / pulse not loaded
} wen_t;

logic             run_r;
logic [BAW-1:0]   cb_r;
block_t           cd_r;
logic [TW-1:0]    base_r, D_r;
logic signed [RW-1:0] r_r, el_r, elB_r;
logic [2:0]       we_r;
logic [SAW:0]     k_r;
logic [CNTW-1:0]  it_r;
logic             ov_r, last_r, evo_r;
logic             edE_r, edO_r, dnE_r, dnO_r;   // r < 0, r <= 0 (end due at te, te + 1);
                                                // r <= D_LEAD - 1, r <= D_LEAD (decision due)
wen_t             w0_r, w1_r;             // entries k, k+1
logic             dE0_r, dO0_r, dO1_r;    // w0 due at the even cycle, at the odd; w1 at the odd
wen_t             rq_r [RQ];              // entries k+2.. (heads, then the stream)
logic [3:0]       rqn_r;
logic [SW-1:0]    sbase_r [NS];
logic [CNTW-1:0]  cnt_r   [NL];
logic [CNTW:0]    cp1_r   [NL], cp2_r [NL];   // cnt + 1; (cnt + 1 mod 2^CNTW) + 1
logic [SW-1:0]    acc_r   [NS][NL];
logic [NBUS-1:0]  bv_r, ws_r;             // result bus: value; written since entered
// slot snapshots, two banks (an iteration's tokens may still be in the datapath when
// the next one's snapshot is summed): bank bk_r is the current iteration's
logic [SW-1:0]    sn_r [2][NS];
logic             bk_r, spend_r, sbk_r;
logic [SW-1:0]    snb_r [NS];             // slot bases of the entered iteration
// start commands: queue in order, block words in a store by command id
logic [TW-1:0]    qT_r [CMDQ], qE_r [CMDQ];   // time; earliest start (time, or arrival + notice)
logic [BAW-1:0]   qb_r [CMDQ];
logic [IDW-1:0]   qi_r [CMDQ];
logic             qeE_r [CMDQ], qeO_r [CMDQ]; // time == te, == te + 1
logic             hlE_r, hlO_r;           // head may start at te / at te + 1
logic [IDW-1:0]   nid_r;
logic [QNW-1:0]   qn_r;
logic             lost_r;
block_t           wst [CMDQ];             // block words of queued commands
logic             wv  [CMDQ];
logic [IDW-1:0]   wid [CMDQ];
logic             awE_r, awO_r;           // last pair's accepted arrivals: word to store
logic [IDW-1:0]   aiE_r, aiO_r;
logic [BWW-1:0]   bqE, bqO;               // their words (command copies of the block table)
block_t           hW_r;                   // the queue head's word
logic             hbm_r;                  //   its block is not loaded
// successor of the current block (fixed / loop body or exit, or lookup target)
block_t           S_r;
logic [BAW-1:0]   Si_r;
logic             Sm_r, Sstop_r, Stmiss_r, srdy_r, fb1_r;
logic             condC_r;                // the current block's loop test at its end
// control block-table port
logic [BAW-1:0]   baddr;
logic [1:0]       bk0, bk1_r;             // 0 none, 1 successor, 2 lookup target
logic [BAW-1:0]   bix1_r;
logic [BWW-1:0]   b_q;
// schedule stream (entries HN.. of the current iteration): read two per slow cycle
logic [SAW:0]     pf_r, spf1_r;
logic             s1v_r, sdv_r, sw1_r;
logic [SEW-1:0]   s0_q, s1_q;
wen_t             sd_r [2];
// lookup: decision in pair p; target address p+1; target p+2; its word in S_r from p+4
logic             dec_r;
logic signed [7:0] dlc_r;                 // fast cycles from te until the target is ready
logic             dz0_r, dz1_r;           // dlc_r <= 0, <= 1
logic [TAWX-1:0]  taddr_r;  logic tmiss1_r, lk1_r, lk2_r, tmiss2_r;
logic [TGW-1:0]   t_qw;     target_t t_q;
assign t_q = target_t'(t_qw);

// records of one model cycle
typedef struct packed {
   logic             v;
   logic [TW-1:0]    t;
   logic             s_valid; logic [BAW-1:0] s_blk; logic [TW-1:0] s_sched;
   logic [1:0]       a_kind;  logic [BAW-1:0] a_blk;  logic [TW-1:0] a_sched;
   logic             d_valid; logic [BAW-1:0] d_blk;  logic [TW-1:0] d_sched; logic d_ok;
   logic             am_valid; logic am_target; logic [BAW-1:0] am_idx; logic [BAW-1:0] am_blk;
   logic             b_valid; logic [BAW-1:0] b_blk;  logic [TW-1:0] b_sched;
   logic             bm_valid; logic [BAW-1:0] bm_idx;
   logic [QNW-1:0]   q_n;     logic [BAW-1:0] q_blk;  logic [TW-1:0] q_sched;
   logic [1:0]       c_kind;  logic [SAW+1:0] c_idx;  logic [BAW-1:0] c_blk;
} crec_t;
// pulse token of one model cycle (its start time base + dt + toff is summed on clk)
typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] base; logic [DTW-1:0] dt; logic [SW-1:0] toff;
   logic [SUBW-1:0] sub; logic [PAW-1:0] pulse; logic [BAW-1:0] blk; logic [SAW+1:0] a; logic bank;
} stok_t;
crec_t crE, crO, crE_r, crO_r;
stok_t tkE, tkO, tkE_r, tkO_r;

// next state
logic             run_n;
logic [BAW-1:0]   cb_n;
block_t           cd_n;
logic [TW-1:0]    base_n, D_n;
logic signed [RW-1:0] r_n, el_n, elB_n;
logic [2:0]       we_n;
logic [SAW:0]     k_n;
logic [CNTW-1:0]  it_n;
logic             ov_n, last_n, evo_n;
logic             edE_n, edO_n, dnE_n, dnO_n;
wen_t             w0_n, w1_n;
logic             dE0_n, dO0_n, dO1_n;
wen_t             rq_n [RQ];
logic [3:0]       rqn_n;
logic [SW-1:0]    sbase_n [NS];
logic [CNTW-1:0]  cnt_n   [NL];
logic [CNTW:0]    cp1_n   [NL], cp2_n [NL];
logic [SW-1:0]    acc_n   [NS][NL];
logic [NBUS-1:0]  bv_n, ws_n;
logic             bk_n, spend_n;
logic [SW-1:0]    snb_n [NS];
logic [TW-1:0]    qT_n [CMDQ], qE_n [CMDQ];
logic [BAW-1:0]   qb_n [CMDQ];
logic [IDW-1:0]   qi_n [CMDQ];
logic             qeE_n [CMDQ], qeO_n [CMDQ];
logic             hlE_n, hlO_n;
logic [IDW-1:0]   nid_n;
logic [QNW-1:0]   qn_n;
logic             lost_n, accE, accO;
logic [IDW-1:0]   idE, idO;
block_t           hW_n;
logic             hbm_n;
logic             condC_n, dec_n, dfire, fb1_n;
logic signed [7:0] dlc_n;
logic [TAWX-1:0]  taddr_n;  logic tmiss_n;
logic [SAW:0]     pf_n, spf1_n;  logic s1v_n, sdv_n, rd_now;
logic [SAW-1:0]   saddr;
logic             pred_bad, stream_bad, port_bad, word_bad;   // checks (simulation)

typedef struct packed {
   logic [CMDQ-1:0][TW-1:0] T, E; logic [CMDQ-1:0][BAW-1:0] b; logic [CMDQ-1:0][IDW-1:0] id;
   logic [CMDQ-1:0] eE, eO; logic [QNW-1:0] n; logic aE, aO, lost, bm;
   logic [QNW-1:0] qE_n, qO_n; logic [BAW-1:0] qE_blk, qO_blk; logic [TW-1:0] qE_T, qO_T;
} qvar_t;
qvar_t qv [2];

// ---- helpers
function automatic wen_t mkw(input block_t w, input int j, input logic [SAW:0] ns, input logic [PAW:0] np);
   wen_t x;
   x.e  = w.head[j];
   x.v  = (SAW+1)'(j) < w.n;
   x.am = ({1'b0, w.start} + (SAW+1)'(j)) >= ns;
   x.pm = {1'b0, w.head[j].pulse} >= np;
   return x;
endfunction

function automatic logic nneg(input logic signed [RW-1:0] x);   // x >= 0
   return !x[RW-1];
endfunction

typedef struct packed { logic ok, tmiss; logic [TAWX-1:0] taddr; } bits_t;
function automatic bits_t rbits(input block_t w, input logic [NBUS-1:0] vm, input logic [NBUS-1:0] vv);
   bits_t r; logic [LWX-1:0] x; logic [BIW-1:0] b;
   x = '0; r.ok = 1'b1;
   for (int j = 0; j < LW; j++)
      if (j < w.nbits) begin
         b = w.bits[j*BIW +: BIW];
         r.ok = r.ok & vm[b];
         x[j] = vm[b] & vv[b];
      end
   r.taddr = TAWX'(w.tbase + x);
   r.tmiss = !(TLW'(x) < w.tlen);
   return r;
endfunction

// An iteration entered at cycle x (the even cycle, isE, or the odd): its schedule
// reads in the rest of the pair, its decision, and next pair's window. elx = x - base,
// eln = next pair's even cycle - base.
typedef struct packed {
   logic gx, go;                          // entry 0 read at x; the odd cycle's read (isE)
   logic [1:0] kn;                        // entries read in the pair
   logic ovo;                             // overrun at the odd cycle (isE)
   logic dx, dov;                         // decision at x; at the odd cycle (isE)
   bits_t bx, bo;
   logic fE0, fO0, fO1;                   // next pair: due flags of the new w0, w1
   wen_t hx, ho;                          // the entries read at x and at the odd cycle
   logic [SAW+1:0] ix, io;                //   their addresses
   wen_t w0, w1;                          // next pair's window and queue
   wen_t [RQ-1:0] rq;
} cand_t;

function automatic cand_t cand(input block_t w, input logic signed [RW-1:0] elx, input logic isE,
      input logic last, input logic [SAW:0] ns, input logic [PAW:0] np,
      input logic [NBUS-1:0] vmx, input logic [NBUS-1:0] vvx,
      input logic [NBUS-1:0] vmo, input logic [NBUS-1:0] vvo, input logic signed [RW-1:0] eln);
   cand_t c; wen_t h0, h1; logic look; logic fE [4], fO [4]; wen_t hs [HN];
   for (int j = 0; j < HN; j++) hs[j] = mkw(w, j, ns, np);
   h0 = hs[0];  h1 = hs[1];
   c.gx = h0.v && (h0.am || h0.pm || (!h0.e.toff_en && nneg(elx - RW'(h0.e.dt))));
   if (c.gx) c.go = isE && h1.v && (h1.am || h1.pm || (!h1.e.toff_en && nneg(elx + 1'b1 - RW'(h1.e.dt))));
   else      c.go = isE && h0.v && (h0.am || h0.pm || (!h0.e.toff_en && nneg(elx + 1'b1 - RW'(h0.e.dt))));
   c.kn = {1'b0, c.gx} + {1'b0, c.go};
   c.ovo = isE && (c.gx ? h1.v : h0.v) && nneg(elx + 1'b1 - RW'(w.len));
   look = (LW > 0) && (w.next == NX_LOOKUP) && last;
   c.dx  = look && ($signed(RW'(w.len)) - elx <= DLs);
   c.dov = isE && look && !c.dx && ($signed(RW'(w.len)) - elx <= DLs + $signed(RW'(1)));
   c.bx = rbits(w, vmx, vvx);
   c.bo = rbits(w, vmo, vvo);
   for (int j = 0; j < 4; j++) begin
      fE[j] = nneg(eln - RW'(w.head[j].dt));
      fO[j] = nneg(eln + 1'b1 - RW'(w.head[j].dt));
   end
   c.fE0 = fE[c.kn];  c.fO0 = fO[c.kn];  c.fO1 = fO[c.kn + 1];
   c.hx = h0;  c.ho = c.gx ? h1 : h0;
   c.ix = (SAW+2)'(w.start);  c.io = (SAW+2)'(w.start) + c.gx;
   c.w0 = hs[c.kn];  c.w1 = hs[c.kn + 1];
   for (int i = 0; i < RQ; i++) c.rq[i] = (i + c.kn + 2 < HN) ? hs[i + c.kn + 2] : '0;
   return c;
endfunction

// the read record and token of an entry of a newly entered iteration (no time offset:
// such an entry is not due before TL)
function automatic crec_t cfill(input crec_t c, input wen_t h, input logic [SAW+1:0] ia, input logic [BAW-1:0] blk);
   c.c_blk = blk;
   if (h.am)      begin c.c_kind = 2'd2; c.c_idx = ia; end
   else if (h.pm) begin c.c_kind = 2'd3; c.c_idx = (SAW+2)'(h.e.pulse); end
   else           begin c.c_kind = 2'd1; c.c_idx = ia; end
   return c;
endfunction
function automatic stok_t tfill(input stok_t t, input wen_t h, input logic [SAW+1:0] ia, input logic [TW-1:0] base,
      input logic [BAW-1:0] blk, input logic bank);
   if (!h.am && !h.pm) begin
      t.v = 1'b1; t.base = base; t.dt = h.e.dt; t.sub = SUBW'(h.e.sub % SPC); t.pulse = h.e.pulse;
      t.toff = '0; t.blk = blk; t.a = ia; t.bank = bank;
   end
   return t;
endfunction

always_comb saddr = SAW'(cd_r.start + pf_r);

// ---- the pair
always_comb begin : control
   logic [TW-1:0]   te, to_;
   logic [NBUS-1:0] bvE, bvO, wE, wO;
   logic [SW-1:0]   sbE [NS], snc [NS];
   logic            edueE, edueO, rdyE, rdyO, fireE, fireO, Ee, Eo, fA, rep, lastA, A_stop, A_tmiss, A_bm;
   logic            runA, popE, popO, pop, entA, entB, ent, ovrE, ovrO;
   logic            dueE0, goCE, goCO, moreO, dOx, dueO;
   logic            lookc, dCE, dCO;
   bits_t           bCE, bCO;
   wen_t            ex, s4 [4], V [RQ+2];
   logic            fEj [4], fOj [4];
   logic [SW-1:0]   tv;
   logic [1:0]      a;
   logic [3:0]      vcnt;
   cand_t           cRe, cAe, cBe, cRo, cAo, cBo, cX;
   logic            lastR, lastAw, lastBw;
   logic signed [RW-1:0] elRe, elBe, eln_ra, eln_b;
   logic [CNTW-1:0] cntL [NL];
   int              li, la, nv, qc, fi;
   logic            condCA, lcond;
   logic [CNTW:0]   cX1, cs1 [NL], cs2 [NL], cpL1 [NL], cpL2 [NL];
   logic [SW-1:0]   accS [NS][NL];
   logic [BAW-1:0]  vb_ [CMDQ+2];
   logic [IDW-1:0]  vi [CMDQ+2];
   logic            shE, shO;
   logic [TW-1:0]   TeE, TeO, newD;
   logic [SAW:0]    kc;
   logic [SAW+1:0]  ia;
   te = te_r;  to_ = te_r + 1'b1;
   for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) accS[i][j] = acc_r[i][j] + step_r[i][j];
   for (int i = 0; i < NS; i++) snc[i] = sn_r[bk_r][i];

   // defaults: nothing happens
   run_n = run_r; cb_n = cb_r; cd_n = cd_r; base_n = base_r; D_n = D_r; k_n = k_r; it_n = it_r;
   ov_n = ov_r; last_n = last_r; evo_n = 1'b0;
   r_n = r_r - 2'd2; el_n = el_r + 2'd2; we_n = (we_r >= 3'd5) ? 3'd7 : we_r + 2'd2;
   w0_n = w0_r; w1_n = w1_r; dE0_n = dE0_r; dO0_n = dO0_r; dO1_n = dO1_r; rq_n = rq_r; rqn_n = rqn_r;
   cnt_n = cnt_r; acc_n = acc_r; lost_n = lost_r; nid_n = nid_r;
   condC_n = condC_r; dec_n = dec_r;
   dlc_n = (dlc_r > -8'sd2) ? dlc_r - 8'sd2 : dlc_r;
   taddr_n = taddr_r; tmiss_n = tmiss1_r; dfire = 1'b0;
   bk_n = bk_r; spend_n = 1'b0; snb_n = snb_r; fb1_n = 1'b0;
   pred_bad = 1'b0; stream_bad = 1'b0; word_bad = 1'b0;
   crE = '0; crE.v = 1'b1; crE.t = te;
   crO = '0; crO.v = 1'b1; crO.t = to_;
   tkE = '0; tkE.t = te;  tkO = '0; tkO.t = to_;

   // ---- phase 0: inputs of the two cycles (bus, slot bases)
   wE = inE.bwe;  wO = inO.bwe;
   for (int j = 0; j < NBUS; j++) begin
      bvE[j] = wE[j] ? inE.bwd[j] : bv_r[j];
      bvO[j] = wO[j] ? inO.bwd[j] : bvE[j];
   end
   bv_n = bvO;
   for (int i = 0; i < NS; i++) begin
      sbE[i] = inE.swe[i] ? inE.swd[i*SW +: SW] : sbase_r[i];
      sbase_n[i] = inO.swe[i] ? inO.swd[i*SW +: SW] : sbE[i];
   end

   // ---- the counters after the current block's last iteration (lvlReset, then its loop)
   for (int j = 0; j < NL; j++) begin
      cs1[j] = {1'b0, CNTW'(cnt_r[j] + 1'b1)} + 1'b1;
      cs2[j] = {1'b0, CNTW'(cnt_r[j] + 2'd2)} + 1'b1;
      cp1_n[j] = cp1_r[j];  cp2_n[j] = cp2_r[j];
      cpL1[j] = cp1_r[j];   cpL2[j] = cp2_r[j];
   end
   for (int j = 0; j < NL; j++) cntL[j] = (cd_r.lvl_en && (cd_r.lvl % NL) == j) ? '0 : cnt_r[j];
   for (int j = 0; j < NL; j++)
      if (cd_r.lvl_en && (cd_r.lvl % NL) == j) begin cpL1[j] = 1; cpL2[j] = 2; end
   la = cd_r.l_lvl % NL;
   lcond = {1'b0, cntL[la]} + 1'b1 < {1'b0, cd_r.l_count};
   if (cd_r.next == NX_LOOP) begin
      cntL[la] = condC_r ? cntL[la] + 1'b1 : '0;
      if (!condC_r) begin cpL1[la] = 1; cpL2[la] = 2; end
      else if (cd_r.lvl_en && (cd_r.lvl % NL) == la) begin cpL1[la] = 2; cpL2[la] = 3; end
      else begin cpL1[la] = cs1[la]; cpL2[la] = cs2[la]; end
   end
   // the successor's loop test, from registered cnt+1 and cnt+2 (no adder in this path)
   li = S_r.l_lvl % NL;
   if (S_r.lvl_en && (S_r.lvl % NL) == li)              cX1 = (CNTW+1)'(1);
   else if (cd_r.next == NX_LOOP && la == li)
      cX1 = !condC_r ? (CNTW+1)'(1) : ((cd_r.lvl_en && (cd_r.lvl % NL) == li) ? (CNTW+1)'(2) : cp2_r[li]);
   else if (cd_r.lvl_en && (cd_r.lvl % NL) == li)       cX1 = (CNTW+1)'(1);
   else                                                cX1 = cp1_r[li];
   condCA = cX1 < {1'b0, S_r.l_count};

   // ---- phase A at the even cycle and at the odd (every term a register or a few LUTs)
   edueE = edE_r;                                       // D <= te
   edueO = edO_r;                                       // D <= te + 1
   case (cd_r.next)
      NX_LOOKUP: begin rdyE = (LW == 0) || (dec_r && dz0_r);
                       rdyO = (LW == 0) || (dec_r && dz1_r); end
      NX_STOP:   begin rdyE = 1'b1; rdyO = 1'b1; end
      default:   begin rdyE = (we_r >= 3'(L_MIN)); rdyO = (we_r >= 3'(L_MIN - 1)); end
   endcase
   A_stop = (cd_r.next == NX_STOP) ||
            (cd_r.next == NX_LOOKUP && (LW == 0 || Sstop_r || Stmiss_r)) ||
            (cd_r.next == NX_LOOP && !condC_r && cd_r.l_exit_stop);
   A_tmiss = (LW > 0) && cd_r.next == NX_LOOKUP && Stmiss_r;
   A_bm = !A_stop && Sm_r;
   fireE = run_r && !w0_r.v && edueE && (!last_r || rdyE) && !evo_r;
   ovrE  = run_r && w0_r.v && edueE && !ov_r;
   // the even cycle's schedule read of the running iteration
   dueE0 = w0_r.am || w0_r.pm || (dE0_r && (!w0_r.e.toff_en || we_r >= 3'(TL)));
   goCE  = run_r && w0_r.v && dueE0;
   ex    = goCE ? w1_r : w0_r;                          // the odd cycle's entry
   dOx   = goCE ? dO1_r : dO0_r;
   moreO = ex.v;
   // phase B at the even cycle: the queue head, once its time and notice have come
   runA  = run_r && !(fireE && last_r && (A_stop || A_bm));
   popE  = !runA && (qn_r != 0) && hlE_r && !evo_r;
   Ee    = fireE || popE;
   // the odd cycle's event as if the even had none (from registers), then gated
   begin
      logic fo, ro, po;
      fo = run_r && !moreO && edueO && (!last_r || rdyO);
      ro = run_r && !(fo && last_r && (A_stop || A_bm));
      po = !ro && (qn_r != 0) && hlO_r;
      fireO = !Ee && fo;
      popO  = !Ee && po;
      if (!Ee) runA = ro;
   end
   ovrO  = !Ee && run_r && moreO && edueO && !(ov_r || ovrE);
   Eo    = fireO || popO;
   goCO  = !Ee && !Eo && run_r && moreO &&
           (ex.am || ex.pm || (dOx && (!ex.e.toff_en || we_r >= 3'(TL - 1))));
   fA = fireE || fireO;  rep = fA && !last_r;  lastA = fA && last_r;
   pop = popE || popO;
   entA = lastA && !A_stop && !A_bm;
   entB = pop && !hbm_r;
   ent  = rep || entA || entB;
   run_n = runA || entB;
   evo_n = Eo;

   if (fireE) begin crE.a_kind = 2'd1; crE.a_blk = cb_r; crE.a_sched = D_r; end
   else if (ovrE) begin crE.a_kind = 2'd2; crE.a_blk = cb_r; crE.a_sched = D_r; end
   if (fireO) begin crO.a_kind = 2'd1; crO.a_blk = cb_r; crO.a_sched = D_r; end
   else if (ovrO) begin crO.a_kind = 2'd2; crO.a_blk = cb_r; crO.a_sched = D_r; end
   ov_n = ov_r || ovrE || ovrO;
   if (lastA && (A_tmiss || A_bm)) begin
      if (fireE) begin crE.am_valid = 1'b1; crE.am_target = A_tmiss;
                       crE.am_idx = A_tmiss ? cb_r : Si_r; crE.am_blk = crE.am_idx; end
      else       begin crO.am_valid = 1'b1; crO.am_target = A_tmiss;
                       crO.am_idx = A_tmiss ? cb_r : Si_r; crO.am_blk = crO.am_idx; end
   end
   if (popE) begin
      crE.b_valid = 1'b1; crE.b_blk = qb_r[0]; crE.b_sched = qT_r[0];
      if (hbm_r) begin crE.bm_valid = 1'b1; crE.bm_idx = qb_r[0]; end
   end
   if (popO) begin
      crO.b_valid = 1'b1; crO.b_blk = qb_r[0]; crO.b_sched = qT_r[0];
      if (hbm_r) begin crO.bm_valid = 1'b1; crO.bm_idx = qb_r[0]; end
   end
   word_bad = pop && !hbm_r && !(wv[qi_r[0][QSW-1:0]] && wid[qi_r[0][QSW-1:0]] == qi_r[0]);

   // ---- loop counters and slot accumulators (at most one event per pair)
   if (rep) begin
      if (cd_r.lvl_en) begin                             // lvlStep
         li = cd_r.lvl % NL;
         cnt_n[li] = cnt_r[li] + 1'b1;  cp1_n[li] = cs1[li];  cp2_n[li] = cs2[li];
         for (int i = 0; i < NS; i++) acc_n[i][li] = accS[i][li];
      end
   end else if (lastA) begin
      cnt_n = cntL;  cp1_n = cpL1;  cp2_n = cpL2;
      if (cd_r.lvl_en) begin                             // lvlReset
         li = cd_r.lvl % NL;
         for (int i = 0; i < NS; i++) acc_n[i][li] = '0;
      end
      if (cd_r.next == NX_LOOP) begin
         for (int i = 0; i < NS; i++)
            acc_n[i][la] = !condC_r ? '0 :
               ((cd_r.lvl_en && (cd_r.lvl % NL) == la) ? step_r[i][la] : accS[i][la]);
         pred_bad = (lcond != condC_r) || (!A_stop && !srdy_r) ||
                    (!A_stop && Si_r != (condC_r ? cd_r.l_body : cd_r.l_exit));
      end
      if (cd_r.next == NX_FIXED) pred_bad = !srdy_r || (Si_r != cd_r.fixed_b);
   end
   if (pop) begin                                       // a start resets every counter
      for (int j = 0; j < NL; j++) begin cnt_n[j] = '0;  cp1_n[j] = 1;  cp2_n[j] = 2; end
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) acc_n[i][j] = '0;
   end

   // ---- start commands: arrivals (notice checked at arrival), queue, queued records
   shE = inE.cv && (inE.ct < te + TW'(CNOTICE));
   shO = inO.cv && (inO.ct < to_ + TW'(CNOTICE));
   TeE = shE ? te + TW'(CNOTICE) : inE.ct;
   TeO = shO ? to_ + TW'(CNOTICE) : inO.ct;
   crE.s_valid = shE; crE.s_blk = inE.cb; crE.s_sched = inE.ct;
   crO.s_valid = shO; crO.s_blk = inO.cb; crO.s_sched = inO.ct;
   // the next queue, built for "no start this pair" (p = 0) and "head started" (p = 1)
   // from registers only; the pair's start chooses between them last
   for (int p = 0; p < 2; p++) begin
      logic [TW-1:0] wT [CMDQ+2], wE_ [CMDQ+2]; logic [BAW-1:0] wb [CMDQ+2]; logic [IDW-1:0] wi [CMDQ+2];
      logic weE [CMDQ+2], weO [CMDQ+2]; int n; logic aE, aO; int c; int f;
      for (int i = 0; i < CMDQ + 2; i++) begin
         int j; j = i + p;
         if (j < CMDQ) begin
            wT[i] = qT_r[j]; wE_[i] = qE_r[j]; wb[i] = qb_r[j]; wi[i] = qi_r[j];
            weE[i] = (qT_r[j] == te + 2'd2); weO[i] = (qT_r[j] == te + 2'd3);
         end else begin
            wT[i] = '0; wE_[i] = '0; wb[i] = '0; wi[i] = '0; weE[i] = 1'b0; weO[i] = 1'b0;
         end
      end
      n = (qn_r > p) ? qn_r - p : 0;
      aE = 1'b0; aO = 1'b0;
      if (inE.cv && n < CMDQ) begin
         wT[n] = inE.ct; wE_[n] = TeE; wb[n] = inE.cb; wi[n] = nid_r;
         weE[n] = (inE.ct == te + 2'd2); weO[n] = (inE.ct == te + 2'd3);
         n = n + 1; aE = 1'b1;
      end
      if (inO.cv && n < CMDQ) begin
         wT[n] = inO.ct; wE_[n] = TeO; wb[n] = inO.cb; wi[n] = nid_r + aE;
         weE[n] = (inO.ct == te + 2'd2); weO[n] = (inO.ct == te + 2'd3);
         n = n + 1; aO = 1'b1;
      end
      for (int i = 0; i < CMDQ; i++) begin
         qv[p].T[i] = wT[i]; qv[p].E[i] = wE_[i]; qv[p].b[i] = wb[i]; qv[p].id[i] = wi[i];
         qv[p].eE[i] = weE[i]; qv[p].eO[i] = weO[i];
      end
      qv[p].n = QNW'(n); qv[p].aE = aE; qv[p].aO = aO;
      qv[p].lost = (inE.cv && !aE) || (inO.cv && !aO);
      qv[p].bm = {1'b0, wb[0]} >= nb_r;
      // queued and due at te + 1: the queue after phase B plus both arrivals
      c = 0; f = -1;
      for (int i = p; i < CMDQ; i++)
         if (i < qn_r && qeO_r[i]) begin c = c + 1; if (f < 0) f = i; end
      qv[p].qO_blk = (f >= 0) ? qb_r[f] : (aE && inE.ct == to_) ? inE.cb : inO.cb;
      qv[p].qO_T   = (f >= 0) ? qT_r[f] : (aE && inE.ct == to_) ? inE.ct : inO.ct;
      if (aE && inE.ct == to_) c = c + 1;
      if (aO && inO.ct == to_) c = c + 1;
      qv[p].qO_n = QNW'(c);
      // ... at te
      c = 0; f = -1;
      for (int i = p; i < CMDQ; i++)
         if (i < qn_r && qeE_r[i]) begin c = c + 1; if (f < 0) f = i; end
      qv[p].qE_blk = (f >= 0) ? qb_r[f] : inE.cb;
      qv[p].qE_T   = (f >= 0) ? qT_r[f] : inE.ct;
      if (aE && inE.ct == te) c = c + 1;
      qv[p].qE_n = QNW'(c);
   end
   begin
      qvar_t q; q = qv[pop];
      for (int i = 0; i < CMDQ; i++) begin
         qT_n[i] = q.T[i]; qE_n[i] = q.E[i]; qb_n[i] = q.b[i]; qi_n[i] = q.id[i]; qeE_n[i] = q.eE[i]; qeO_n[i] = q.eO[i];
      end
      qn_n = q.n; accE = q.aE; accO = q.aO; hbm_n = q.bm;
      if (q.lost) lost_n = 1'b1;
   end
   idE = nid_r;  idO = nid_r + accE;
   nid_n = nid_r + accE + accO;
   crE.q_n = qv[popE].qE_n; crE.q_blk = qv[popE].qE_blk; crE.q_sched = qv[popE].qE_T;
   crO.q_n = qv[pop].qO_n;  crO.q_blk = qv[pop].qO_blk;  crO.q_sched = qv[pop].qO_T;
   // the next head: may it start at te + 2, te + 3 (an arrival never: notice >= 6)
   if (pop) begin
      hlE_n = (qn_r > 1) && (qE_r[1] <= te + 2'd2);  hlO_n = (qn_r > 1) && (qE_r[1] <= te + 2'd3);
      elB_n = (qn_r > 1) ? RW'(te + 2'd2 - qT_r[1]) : (inE.cv ? RW'(te + 2'd2 - inE.ct) : RW'(te + 2'd2 - inO.ct));
   end else begin
      hlE_n = (qn_r > 0) && (qE_r[0] <= te + 2'd2);  hlO_n = (qn_r > 0) && (qE_r[0] <= te + 2'd3);
      elB_n = (qn_r > 0) ? elB_r + 2'd2 : (inE.cv ? RW'(te + 2'd2 - inE.ct) : RW'(te + 2'd2 - inO.ct));
   end
   hW_n  = pop ? wst[qi_r[1][QSW-1:0]] : wst[qi_r[0][QSW-1:0]];

   // ---- candidate iterations, entered at the even cycle (e) or the odd (o): a repeat
   // (R), phase A's successor (A, in S_r), the head of the command queue (B, in hW_r)
   lastR  = !({1'b0, it_r} + 2'd2 < {1'b0, cd_r.reps});
   lastAw = !(S_r.reps > 1);
   lastBw = !(hW_r.reps > 1);
   elRe   = ~r_r;                                       // te - D
   elBe   = elB_r;                                      // te - T
   eln_ra = RW'(1) - r_r;                               // te + 2 - D
   eln_b  = elB_r + 2'd2;
   cRe = cand(cd_r, elRe, 1'b1, lastR,  ns_r, np_r, wE, bvE, wE | wO, bvO, eln_ra);
   cAe = cand(S_r,  elRe, 1'b1, lastAw, ns_r, np_r, wE, bvE, wE | wO, bvO, eln_ra);
   cBe = cand(hW_r, elBe, 1'b1, lastBw, ns_r, np_r, wE, bvE, wE | wO, bvO, eln_b);
   cRo = cand(cd_r, elRe + 1'b1, 1'b0, lastR,  ns_r, np_r, wO, bvO, wO, bvO, eln_ra);
   cAo = cand(S_r,  elRe + 1'b1, 1'b0, lastAw, ns_r, np_r, wO, bvO, wO, bvO, eln_ra);
   cBo = cand(hW_r, elBe + 1'b1, 1'b0, lastBw, ns_r, np_r, wO, bvO, wO, bvO, eln_b);
   if (Ee) cX = rep ? cRe : (entA ? cAe : cBe);
   else    cX = rep ? cRo : (entA ? cAo : cBo);

   // ---- phase D of the running iteration (its lookup decision, D_LEAD before its end)
   lookc = (LW > 0) && run_r && cd_r.next == NX_LOOKUP && last_r && !dec_r;
   dCE = lookc && dnE_r;                                // D - te <= D_LEAD
   dCO = !Ee && !Eo && lookc && !dCE && dnO_r;          // D - te - 1 <= D_LEAD
   bCE = rbits(cd_r, ws_r | wE, bvE);
   bCO = rbits(cd_r, ws_r | wE | wO, bvO);
   if (dCE) begin
      crE.d_valid = 1'b1; crE.d_blk = cb_r; crE.d_sched = D_r; crE.d_ok = bCE.ok;
      dec_n = 1'b1; dlc_n = 8'(D_LEAD - 2); taddr_n = bCE.taddr; tmiss_n = bCE.tmiss; dfire = 1'b1;
   end else if (dCO) begin
      crO.d_valid = 1'b1; crO.d_blk = cb_r; crO.d_sched = D_r; crO.d_ok = bCO.ok;
      dec_n = 1'b1; dlc_n = 8'(D_LEAD - 1); taddr_n = bCO.taddr; tmiss_n = bCO.tmiss; dfire = 1'b1;
   end

   // ---- phase C of the running iteration: one read per cycle
   kc = k_r;  ia = (SAW+2)'(cd_r.start) + (SAW+2)'(k_r);
   if (goCE) begin
      crE.c_blk = cb_r;
      if (w0_r.am)      begin crE.c_kind = 2'd2; crE.c_idx = ia; end
      else if (w0_r.pm) begin crE.c_kind = 2'd3; crE.c_idx = (SAW+2)'(w0_r.e.pulse); end
      else begin
         crE.c_kind = 2'd1; crE.c_idx = ia;
         tkE.v = 1'b1; tkE.base = base_r; tkE.dt = w0_r.e.dt; tkE.sub = SUBW'(w0_r.e.sub % SPC);
         tkE.pulse = w0_r.e.pulse; tkE.toff = w0_r.e.toff_en ? snc[w0_r.e.toff % NS] : '0;
         tkE.blk = cb_r; tkE.a = ia; tkE.bank = bk_r;
      end
      ia = ia + 1'b1;
   end
   if (goCO) begin
      crO.c_blk = cb_r;
      if (ex.am)      begin crO.c_kind = 2'd2; crO.c_idx = ia; end
      else if (ex.pm) begin crO.c_kind = 2'd3; crO.c_idx = (SAW+2)'(ex.e.pulse); end
      else begin
         crO.c_kind = 2'd1; crO.c_idx = ia;
         tkO.v = 1'b1; tkO.base = base_r; tkO.dt = ex.e.dt; tkO.sub = SUBW'(ex.e.sub % SPC);
         tkO.pulse = ex.e.pulse; tkO.toff = ex.e.toff_en ? snc[ex.e.toff % NS] : '0;
         tkO.blk = cb_r; tkO.a = ia; tkO.bank = bk_r;
      end
   end
   // window advance: the next two entries from w0, w1 and the queue behind them (rq,
   // then the stream data sd); due flags for the next pair, time offsets included
   vcnt = rqn_r + (sdv_r ? 4'd2 : 4'd0);
   for (int j = 0; j < RQ + 2; j++) begin
      V[j] = '0;
      if (j < rqn_r) V[j] = rq_r[j];
      else if (sdv_r && j - rqn_r < 2) V[j] = sd_r[j - rqn_r];
   end
   s4[0] = w0_r; s4[1] = w1_r; s4[2] = V[0]; s4[3] = V[1];
   for (int j = 0; j < 4; j++) begin
      tv = s4[j].e.toff_en ? snc[s4[j].e.toff % NS] : '0;
      fEj[j] = nneg(el_r + 2'd2 - RW'(s4[j].e.dt) - RW'(tv));
      fOj[j] = nneg(el_r + 2'd3 - RW'(s4[j].e.dt) - RW'(tv));
   end
   a = {1'b0, goCE} + {1'b0, goCO};
   w0_n = s4[a]; w1_n = s4[a + 1]; dE0_n = fEj[a]; dO0_n = fOj[a]; dO1_n = fOj[a + 1];
   for (int i = 0; i < RQ; i++) rq_n[i] = V[i + a];
   rqn_n = (vcnt > a) ? vcnt - a : '0;
   k_n = k_r + a;
   // an entry needed from the queue that has not arrived; the queue overflowing
   stream_bad = (a >= 2'd1 && k_r + 2 < cd_r.n && vcnt < 1) || (a == 2'd2 && k_r + 3 < cd_r.n && vcnt < 2) ||
                (vcnt > a + RQ);

   // ---- entering an iteration: R, A or B, at the even cycle or the odd
   if (ent) begin
      if (rep) begin
         newD = D_r + TW'(cd_r.len);
         base_n = D_r; D_n = newD; r_n = r_r + RW'(cd_r.len) - 2'd2; el_n = eln_ra;
         it_n = it_r + 1'b1; last_n = lastR;
      end else if (entA) begin
         newD = D_r + TW'(S_r.len);
         cb_n = Si_r; cd_n = S_r; base_n = D_r; D_n = newD; r_n = r_r + RW'(S_r.len) - 2'd2; el_n = eln_ra;
         it_n = '0; last_n = lastAw; condC_n = condCA;
      end else begin
         newD = qT_r[0] + TW'(hW_r.len);
         cb_n = qb_r[0]; cd_n = hW_r; base_n = qT_r[0]; D_n = newD; r_n = RW'(hW_r.len) - elB_r - 2'd3;
         el_n = eln_b; it_n = '0; last_n = lastBw; condC_n = (hW_r.l_count > 1);
      end
      fb1_n = entA || entB;
      we_n = Ee ? 3'd2 : 3'd1;
      ov_n = cX.ovo;
      bk_n = !bk_r; spend_n = 1'b1;
      for (int i = 0; i < NS; i++) snb_n[i] = Ee ? sbE[i] : sbase_n[i];
      // its window: heads kn.. of the new word; the stream from HN
      k_n = (SAW+1)'(cX.kn);
      w0_n = cX.w0;  w1_n = cX.w1;
      dE0_n = cX.fE0; dO0_n = cX.fO0; dO1_n = cX.fO1;
      for (int i = 0; i < RQ; i++) rq_n[i] = cX.rq[i];
      rqn_n = 4'(HN - 2) - cX.kn;
      stream_bad = 1'b0;
      // its decision, if due at once
      dec_n = 1'b0;
      if (cX.dx) begin
         dec_n = 1'b1; dfire = 1'b1;
         dlc_n = Ee ? 8'(D_LEAD - 2) : 8'(D_LEAD - 1);
         taddr_n = cX.bx.taddr; tmiss_n = cX.bx.tmiss;
         if (Ee) begin crE.d_valid = 1'b1; crE.d_blk = cb_n; crE.d_sched = newD; crE.d_ok = cX.bx.ok; end
         else    begin crO.d_valid = 1'b1; crO.d_blk = cb_n; crO.d_sched = newD; crO.d_ok = cX.bx.ok; end
      end else if (cX.dov) begin
         dec_n = 1'b1; dfire = 1'b1; dlc_n = 8'(D_LEAD - 1);
         taddr_n = cX.bo.taddr; tmiss_n = cX.bo.tmiss;
         crO.d_valid = 1'b1; crO.d_blk = cb_n; crO.d_sched = newD; crO.d_ok = cX.bo.ok;
      end
      if (cX.ovo) begin crO.a_kind = 2'd2; crO.a_blk = cb_n; crO.a_sched = newD; end
      // its reads: entry 0 at the entry cycle, and (entered at the even cycle) the odd's
      if (Ee) begin
         if (cX.gx) begin crE = cfill(crE, cX.hx, cX.ix, cb_n); tkE = tfill(tkE, cX.hx, cX.ix, base_n, cb_n, !bk_r); end
         if (cX.go) begin crO = cfill(crO, cX.ho, cX.io, cb_n); tkO = tfill(tkO, cX.ho, cX.io, base_n, cb_n, !bk_r); end
      end else if (cX.gx) begin
         crO = cfill(crO, cX.hx, cX.ix, cb_n); tkO = tfill(tkO, cX.hx, cX.ix, base_n, cb_n, !bk_r);
      end
   end
   if (!ent) begin
      if (lastA && (A_stop || A_bm)) dec_n = 1'b0;
   end
   ws_n = ent ? (Ee ? (wE | wO) : wO) : (ws_r | wE | wO);
   // next pair's due flags, from each possible next r (no adder after the choice)
   begin
      logic signed [RW-1:0] rv [4]; logic fl [4][4]; int x;
      rv[0] = r_r - 2'd2;  rv[1] = r_r + RW'(cd_r.len) - 2'd2;  rv[2] = r_r + RW'(S_r.len) - 2'd2;
      rv[3] = RW'(hW_r.len) - elB_r - 2'd3;
      for (int k = 0; k < 4; k++) begin
         fl[k][0] = rv[k][RW-1];  fl[k][1] = rv[k][RW-1] || (rv[k] == '0);
         fl[k][2] = (rv[k] <= DLm1);  fl[k][3] = (rv[k] <= DLs);
      end
      x = !ent ? 0 : (rep ? 1 : (entA ? 2 : 3));
      edE_n = fl[x][0]; edO_n = fl[x][1]; dnE_n = fl[x][2]; dnO_n = fl[x][3];
   end

   // ---- schedule stream: two entries per pair into the queue, from the pair after entry
   rd_now = run_r && !ent && (pf_r < cd_r.n) && ({1'b0, rqn_r} + (sdv_r ? 5'd2 : 5'd0) + (s1v_r ? 5'd2 : 5'd0) <= 5'(RQ - 2));
   s1v_n  = rd_now;
   spf1_n = pf_r;
   pf_n   = ent ? (SAW+1)'(HN) : (rd_now ? pf_r + 2'd2 : pf_r);
   sdv_n  = s1v_r && !ent;

   // ---- control block-table port: successor (the pair after a block is entered), or
   // the lookup target (two pairs after the decision)
   bk0 = 2'd0; baddr = '0; port_bad = 1'b0;
   if (fb1_r && (cd_r.next == NX_FIXED || cd_r.next == NX_LOOP)) begin
      bk0 = 2'd1;
      baddr = (cd_r.next == NX_FIXED) ? cd_r.fixed_b : (condC_r ? cd_r.l_body : cd_r.l_exit);
      port_bad = (LW > 0) && lk2_r && !tmiss2_r && !t_q.stop;
   end else if ((LW > 0) && lk2_r && !tmiss2_r && !t_q.stop) begin
      bk0 = 2'd2; baddr = t_q.blk;
   end
end

always_ff @(posedge clk2) begin
   // control block table, target table, command copies: one read port each
   b_q <= bmem[baddr];  bk1_r <= rst ? 2'd0 : bk0;  bix1_r <= baddr;
   t_qw <= tmem[taddr_r];
   bqE <= bmemE[inE.cb];  bqO <= bmemO[inO.cb];
   lk1_r <= !rst && dfire;  lk2_r <= !rst && lk1_r;  tmiss2_r <= tmiss1_r;
   // returns into S_r
   if (fb1_r) begin srdy_r <= 1'b0; Sstop_r <= 1'b0; Stmiss_r <= 1'b0; end
   if (LW > 0 && lk2_r) begin Sstop_r <= t_q.stop; Stmiss_r <= tmiss2_r; end
   if (bk1_r == 2'd1 || bk1_r == 2'd2) begin
      S_r <= block_t'(b_q); Si_r <= bix1_r; Sm_r <= ({1'b0, bix1_r} >= nb_r);
      if (bk1_r == 2'd1) srdy_r <= 1'b1;
   end
   // command words into the store (read the pair they arrived)
   if (awE_r) begin wst[aiE_r[QSW-1:0]] <= block_t'(bqE); wv[aiE_r[QSW-1:0]] <= 1'b1; end
   if (awO_r) begin wst[aiO_r[QSW-1:0]] <= block_t'(bqO); wv[aiO_r[QSW-1:0]] <= 1'b1; end
   if (accE) begin wid[idE[QSW-1:0]] <= idE; wv[idE[QSW-1:0]] <= 1'b0; end
   if (accO) begin wid[idO[QSW-1:0]] <= idO; wv[idO[QSW-1:0]] <= 1'b0; end
   awE_r <= !rst && accE;  awO_r <= !rst && accO;  aiE_r <= idE;  aiO_r <= idO;
   hW_r <= hW_n;  hbm_r <= hbm_n;
   // schedule banks: entries A and A+1 (A = start + pf)
   s0_q <= smem0[SAH'((saddr + 1'b1) >> 1)];  s1_q <= smem1[SAH'(saddr >> 1)];  sw1_r <= saddr[0];
   for (int i = 0; i < 2; i++) begin
      entry_t e;
      e = entry_t'((sw1_r ^ (i == 1)) ? s1_q : s0_q);
      sd_r[i].e  <= e;
      sd_r[i].v  <= (spf1_r + (SAW+1)'(i)) < cd_r.n;
      sd_r[i].am <= ({1'b0, cd_r.start} + spf1_r + (SAW+1)'(i)) >= ns_r;
      sd_r[i].pm <= {1'b0, e.pulse} >= np_r;
   end
   // slot snapshot of the iteration entered in the last pair (bank sbk_r)
   if (spend_r)
      for (int i = 0; i < NS; i++)
         sn_r[sbk_r][i] <= snb_r[i] + acc_r[i][0] + ((NL > 1) ? acc_r[i][(NL > 1) ? 1 : 0] : '0) +
                           ((NL > 2) ? acc_r[i][(NL > 2) ? 2 : 0] : '0) + ((NL > 3) ? acc_r[i][(NL > 3) ? 3 : 0] : '0);
   sbk_r <= bk_n;  snb_r <= snb_n;
   w0_r <= w0_n; w1_r <= w1_n; rq_r <= rq_n;
   dE0_r <= dE0_n; dO0_r <= dO0_n; dO1_r <= dO1_n;
   cb_r <= cb_n;  cd_r <= cd_n;  base_r <= base_n;  D_r <= D_n;
   r_r <= r_n;  el_r <= el_n;  elB_r <= elB_n;
   edE_r <= edE_n;  edO_r <= edO_n;  dnE_r <= dnE_n;  dnO_r <= dnO_n;
   // dlc_n is dlc_r - 2 (saturating) or, after a decision, D_LEAD - 2 or - 1 (>= 6)
   dz0_r <= !dfire && (dlc_r <= 8'sd2);  dz1_r <= !dfire && (dlc_r <= 8'sd3);
   qT_r <= qT_n;  qE_r <= qE_n;  qb_r <= qb_n;  qi_r <= qi_n;  qeE_r <= qeE_n;  qeO_r <= qeO_n;
   bv_r <= bv_n;  ws_r <= ws_n;  taddr_r <= taddr_n;
   crE_r <= crE;  crO_r <= crO;  tkE_r <= tkE;  tkO_r <= tkO;
   if (rst) begin
      run_r <= 1'b0; k_r <= '0; it_r <= '0; ov_r <= 1'b0; last_r <= 1'b1; evo_r <= 1'b0;
      we_r <= '0; rqn_r <= '0; w0_r.v <= 1'b0; w1_r.v <= 1'b0;
      for (int i = 0; i < NS; i++) sbase_r[i] <= '0;
      for (int j = 0; j < NL; j++) begin cnt_r[j] <= '0; cp1_r[j] <= 1; cp2_r[j] <= 2; end
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) acc_r[i][j] <= '0;
      for (int i = 0; i < CMDQ; i++) wv[i] <= 1'b0;
      qn_r <= '0; lost_r <= 1'b0; nid_r <= '0; hlE_r <= 1'b0; hlO_r <= 1'b0;
      condC_r <= 1'b0; dec_r <= 1'b0; dlc_r <= '0; tmiss1_r <= 1'b0;
      pf_r <= '0; s1v_r <= 1'b0; sdv_r <= 1'b0; srdy_r <= 1'b0; fb1_r <= 1'b0;
      bk_r <= 1'b0; spend_r <= 1'b0;
      for (int b = 0; b < 2; b++) for (int i = 0; i < NS; i++) sn_r[b][i] <= '0;
      crE_r <= '0; crO_r <= '0; tkE_r <= '0; tkO_r <= '0;
   end else begin
      run_r <= run_n; k_r <= k_n; it_r <= it_n; ov_r <= ov_n; last_r <= last_n; evo_r <= evo_n;
      we_r <= we_n; rqn_r <= rqn_n;
      sbase_r <= sbase_n; cnt_r <= cnt_n; acc_r <= acc_n;
      for (int j = 0; j < NL; j++) begin cp1_r[j] <= cp1_n[j]; cp2_r[j] <= cp2_n[j]; end
      qn_r <= qn_n; lost_r <= lost_n; nid_r <= nid_n; hlE_r <= hlE_n; hlO_r <= hlO_n;
      condC_r <= condC_n; dec_r <= dec_n; dlc_r <= dlc_n; tmiss1_r <= tmiss_n;
      pf_r <= pf_n; s1v_r <= s1v_n; sdv_r <= sdv_n; spf1_r <= spf1_n; fb1_r <= fb1_n;
      bk_r <= bk_n; spend_r <= spend_n;
   end
end

// pragma translate_off
always @(posedge clk2)
   if (!rst) begin
      if (pred_bad) $fatal(1, "qick2_player: successor word missing or not the successor (te=%0d)", te_r);
      if (stream_bad) $fatal(1, "qick2_player: schedule entry not there in time, or queue full (te=%0d)", te_r);
      if (word_bad) $fatal(1, "qick2_player: command started before its block word was stored (te=%0d)", te_r);
      for (int j = 0; j < NL; j++)
         if (cp1_r[j] != {1'b0, cnt_r[j]} + 1'b1 || cp2_r[j] != {1'b0, CNTW'(cnt_r[j] + 1'b1)} + 1'b1)
            $fatal(1, "qick2_player: cnt+1 / cnt+2 registers out of step (te=%0d)", te_r);
      if (port_bad) $fatal(1, "qick2_player: block-table port wanted twice (te=%0d)", te_r);
   end
// pragma translate_on

assign st_run = run_r;  assign st_blk = cb_r;  assign st_iter = it_r;  assign st_k = k_r;
assign st_base = base_r;  assign st_pending = qn_r;

// ===================================================================== serialiser (clk)
// The pair's records and tokens, registered on clk2, go to the datapath one per fast
// cycle: the even cycle's in the first fast cycle after the clk2 edge, the odd's in the
// second. One 2:1 choice between registers, a register: one fast cycle by construction.
logic tg_s = 1'b0, tg_f = 1'b0;
always_ff @(posedge clk2) tg_s <= !tg_s;
always_ff @(posedge clk)  tg_f <= tg_s;
wire first = (tg_f != tg_s);

typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk;
   logic [SAW+1:0] a; logic [PAW-1:0] pulse; logic bank;
} tok_t;
tok_t tk1, tk2, tk3;
logic [TW-1:0] tk1_base; logic [DTW-1:0] tk1_dt; logic [SW-1:0] tk1_toff;
pulse_t pq1, pq2;
crec_t  cr1;
always_ff @(posedge clk) begin
   stok_t s;
   s   = first ? tkE_r : tkO_r;
   cr1 <= rst ? '0 : (first ? crE_r : crO_r);
   tk1 <= tok_t'{v: s.v && !rst, t: s.t, S: '0, sub: s.sub, blk: s.blk, a: s.a, pulse: s.pulse, bank: s.bank};
   tk1_base <= s.base;  tk1_dt <= s.dt;  tk1_toff <= s.toff;
end

// ===================================================================== datapath (clk)
// Token of model cycle t, in stage 1 at fast cycle t + SER: stage 2 sums its start time
// and the pulse table is read (2 cycles); stage 3 resolves sources from its iteration's
// slot snapshot (bank); products in 2*MP stages; frame stage FS.
always_ff @(posedge clk) begin
   tk2 <= tk1;  tk2.S <= tk1_base + TW'(tk1_dt) + TW'(tk1_toff);  if (rst) tk2.v <= 1'b0;
   tk3 <= tk2;  if (rst) tk3.v <= 1'b0;
   pq1 <= pmem[tk1.pulse];  pq2 <= pq1;
end

function automatic logic [SW-1:0] slot_of(input logic [SW-1:0] sn [2][NS], input logic bank, input logic [SIW-1:0] i);
   return sn[bank][i % NS];
endfunction

typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk;
   logic [SAW+1:0] a; logic [PAW-1:0] pulse; logic [XW-1:0] tabs;
   logic [PW-1:0] freq; logic [PHVW-1:0] ph0; logic [GVW-1:0] gain; logic [EW-1:0] env;
   logic [DVW-1:0] dur; logic [PW-1:0] inc; logic [EPW-1:0] frate; logic [GRW-1:0] grate;
   logic [$clog2(NF > 1 ? NF : 2)-1:0] fi; logic [1:0] when_; logic ramp_end;
} res_t;
res_t rs;                                  // resolved
res_t rp [2*MP];                           // alongside the products
logic [PW-1:0]  ftp [2*MP];                // freq * t_abs mod 2^PW
logic [EPW:0]   ddp [MP-1];                // dur*dur mod 2^(EPW+1)
logic [EPW:0]   ddq;                       // dur*(dur-1) = dur*dur - dur, beside rp[MP-1]
logic [EPW-1:0] qm  [MP-1];                // frate * dur(dur-1)/2 (no logic after the
                                           // multiplier, so it maps onto the DSP registers)
logic [PW-1:0]  qf;                        // phase given to the frame by a ramp end
always_ff @(posedge clk) begin
   res_t r; logic b;
   b = tk3.bank;
   r.v = tk3.v && !rst; r.t = tk3.t; r.S = tk3.S; r.sub = tk3.sub; r.blk = tk3.blk; r.a = tk3.a;
   r.pulse = tk3.pulse;
   r.tabs  = XW'(tk3.t) * XW'(SPC) + XW'(tk3.sub);
   r.freq  = pq2.freq_s  ? PW'(slot_of(sn_r, b, pq2.freq[SIW-1:0]))   : pq2.freq;
   r.ph0   = pq2.phase_s ? PHVW'(slot_of(sn_r, b, pq2.phase[SIW-1:0])) : PHVW'(pq2.phase);
   r.gain  = pq2.gain_s  ? GVW'(slot_of(sn_r, b, pq2.gain[SIW-1:0]))   : GVW'(pq2.gain);
   r.dur   = pq2.dur_s   ? DVW'(slot_of(sn_r, b, pq2.dur[SIW-1:0]))    : DVW'(pq2.dur);
   r.inc   = pq2.inc_s   ? PW'(slot_of(sn_r, b, pq2.inc[SIW-1:0]))     : pq2.inc;
   r.frate = pq2.frate_s ? EPW'(slot_of(sn_r, b, pq2.frate[SIW-1:0]))  : pq2.frate;
   r.grate = pq2.grate_s ? GRW'(slot_of(sn_r, b, pq2.grate[SIW-1:0]))  : pq2.grate;
   r.env   = pq2.env;
   r.fi    = pq2.frame % NF;
   r.when_ = pq2.when_;  r.ramp_end = pq2.ramp_end;
   rs <= r;
   // products: freq * t_abs and dur*(dur-1), then frate * dur(dur-1)/2, MP stages each
   rp[0] <= rs;  rp[0].v <= rs.v && !rst;
   ftp[0] <= PW'(rs.freq * PW'(rs.tabs));
   ddp[0] <= (EPW+1)'(rs.dur) * (EPW+1)'(rs.dur);
   for (int i = 1; i < 2*MP; i++) begin rp[i] <= rp[i-1]; rp[i].v <= rp[i-1].v && !rst; ftp[i] <= ftp[i-1]; end
   for (int i = 1; i < MP - 1; i++) ddp[i] <= ddp[i-1];
   ddq <= ddp[MP-2] - (EPW+1)'(rp[MP-2].dur);
   qm[0] <= EPW'(rp[MP-1].frate * EPW'(ddq >> 1));
   for (int i = 1; i < MP - 1; i++) qm[i] <= qm[i-1];
   qf <= rp[2*MP-2].ramp_end ? PW'(qm[MP-2] >> RF) : '0;
end

// frame writes (delayed by SER to meet their cycle's token) and records, to stage FS
logic [NF-1:0]    fwe_d  [1:FS+SER];
logic [NF*PW-1:0] fwd_d  [1:FS+SER];
crec_t            cr_d   [2:FS-1];
always_ff @(posedge clk) begin
   fwe_d[1] <= rst ? '0 : frame_we;  fwd_d[1] <= frame_wdata;
   for (int i = 2; i <= FS+SER; i++) begin fwe_d[i] <= rst ? '0 : fwe_d[i-1];  fwd_d[i] <= fwd_d[i-1]; end
   cr_d[2] <= rst ? '0 : cr1;
   for (int i = 3; i <= FS-1; i++) cr_d[i] <= rst ? '0 : cr_d[i-1];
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
logic aeq_r, beq_r, deq_r, ceq_r;
logic fv1; logic [1:0] fk1; logic [BAW-1:0] fbk1; logic fav1; logic [SAW+1:0] fad1;  // before overlap
logic fv3; logic [1:0] fk3; logic [BAW-1:0] fbk3; logic fav3; logic [SAW+1:0] fad3;  // after
always_ff @(posedge clk) begin
   res_t r; crec_t c; logic [PW-1:0] ib, ia; logic la, lb, ld, sd, lc;
   r = rp[2*MP-1]; c = cr_d[FS-1];
   ib = (r.when_ == W_BEFORE) ? r.inc : '0;
   ia = (r.when_ == W_AFTER)  ? r.inc : '0;
   pr.v <= r.v && !rst; pr.t <= r.t; pr.sub <= r.sub; pr.tabs <= r.tabs; pr.freq <= r.freq;
   pr.ph0 <= r.ph0; pr.gain <= r.gain; pr.env <= r.env; pr.dur <= r.dur; pr.frate <= r.frate;
   pr.grate <= r.grate; pr.q <= qf; pr.S <= r.S; pr.blk <= r.blk; pr.a <= r.a;
   pr.pulse <= r.pulse; pr.fi <= r.fi;
   pr.incb <= ib;  pr.inct <= ib + ia + qf;  pr.pre <= ftp[2*MP-1] + ib + PW'(r.ph0);
   pr.endp <= BUW'(r.tabs) + BUW'(r.dur);
   cf <= rst ? '0 : c;
   // time compares one stage ahead (aeq_r .. ceq_r: registered from stage FS-2)
   aeq_r <= cr_d[FS-2].a_sched == cr_d[FS-2].t;
   beq_r <= cr_d[FS-2].b_sched == cr_d[FS-2].t;
   deq_r <= cr_d[FS-2].t + TW'(D_LEAD) == cr_d[FS-2].d_sched;
   ceq_r <= rp[2*MP-2].S == rp[2*MP-2].t;
   la = (c.a_kind == 2'd1 && !aeq_r) || c.a_kind == 2'd2;
   lb = c.b_valid && !beq_r;
   ld = c.d_valid && !deq_r;
   sd = c.d_valid && !c.d_ok;
   lc = c.c_kind == 2'd1 && !ceq_r;
   f_late  <= c.s_valid | la | lb | (c.q_n != 0) | ld | lc;
   f_stale <= sd;
   f_under <= c.am_valid | c.bm_valid | (c.c_kind >= 2'd2);
   fv1 <= 1'b1; fk1 <= '0; fbk1 <= '0; fav1 <= 1'b0; fad1 <= '0;
   if      (c.s_valid)   begin fk1 <= 2'd0; fbk1 <= c.s_blk; end
   else if (la)          begin fk1 <= 2'd0; fbk1 <= c.a_blk; end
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
   for (int i = 0; i < NF; i++) fw[i] = fwe_d[FS+SER][i] ? fwd_d[FS+SER][i*PW +: PW] : frm_r[i];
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
   tr_s_valid <= cf.s_valid;  tr_s_blk <= cf.s_blk;  tr_s_sched <= cf.s_sched;
   tr_a_kind <= cf.a_kind;  tr_a_blk <= cf.a_blk;  tr_a_sched <= cf.a_sched;
   tr_d_valid <= cf.d_valid;  tr_d_blk <= cf.d_blk;  tr_d_sched <= cf.d_sched;  tr_d_ok <= cf.d_ok;
   tr_am_valid <= cf.am_valid;  tr_am_target <= cf.am_target;  tr_am_idx <= cf.am_idx;
   tr_b_valid <= cf.b_valid;  tr_b_blk <= cf.b_blk;  tr_b_sched <= cf.b_sched;
   tr_bm_valid <= cf.bm_valid;  tr_bm_idx <= cf.bm_idx;
   tr_q_n <= cf.q_n;  tr_q_blk <= cf.q_blk;  tr_q_sched <= cf.q_sched;
   tr_c_kind <= cf.c_kind;  tr_c_idx <= cf.c_idx;  tr_c_blk <= cf.c_blk;
end

endmodule
