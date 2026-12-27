// qick2_player: QICK II tone player, one tone (lab prototype), sixth version: an
// expander that runs ahead of time and a dispatcher that starts its records on time.
//
// Implements the rules of the Lean model slab/verify/qick2-player/QickPlayer/Model.lean
// (written up in slab/notes/qick2-player-model.md) cycle for cycle; the design, the
// pipeline and what was checked are in slab/notes/qick2-player-rtl.md ("Sixth version").
//
// ONE CLOCK. Everything runs on clk, the generator clock (599.04 MHz). t_now is the
// player's time in cycles (the absolute time base shared by all players). Model cycle t
// is handled by the sequencer, the emitter and the dispatcher in clock cycle t + 1 (its
// inputs registered first); the sequencer's lookup decisions in cycle t + 2. Records
// carry their model cycle; the pulse-start record of model cycle t appears at the outputs
// in cycle t + P_OUT, its flags and first fault in cycle t + P_OUT + 1.
//
// EXPANDER (no absolute time in its decisions). The sequencer enters the iteration whose
// scheduled start is B at cycle B - KE (never earlier): it keeps the iteration's end as a
// count of cycles (rA = end - KE - t; "due" is its sign), and each candidate next
// iteration (repeat, successor, queued command) is prepared one cycle ahead, so entering
// is a choice between registers. It steps loop counters and slot accumulators, decides
// lookups D_LEAD cycles before the block's end and hands each iteration with entries to
// the emitter (a queue of DQ descriptors). The emitter turns entries into fully resolved
// records (start time S = block start + dt + time offset, every field from the
// iteration's slot snapshot), one per cycle, through a 12-cycle pipeline (PIPE) into the
// dispatcher's FIFO; it emits only while fewer than FIFO records are outstanding.
//
// DISPATCHER. A FIFO of FIFO records whose head starts when S <= t (late if S < t); the
// first four entries are registers carrying "S <= t" computed two cycles ahead. When no
// record is there, the expander's horizon (the earliest start it could still emit, from
// PIPE cycles earlier) says whether one was due: a gap, late at that cycle.
//
// LEADS (cycles; the model's Cfg): KE = 16 (entry lead; slot writes reach iterations
// that start KE or more cycles later), D_LEAD = 24 (decision lead; >= KE + 6: the target
// is read in D_LEAD - KE cycles), CNOTICE = 24 (command notice; >= KE + 4: a command's
// block word is read in CNOTICE - KE cycles), L_MIN = 6 (minimum block length before a
// fixed or loop link), PIPE = 12, DQ = 4.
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
   parameter bit CHIRP = 1'b1,  // 0: no frequency or gain ramps: frate, grate and the ramp end
                                // read as 0 (the table fields are ignored; no ramp multipliers)
   parameter int LW   = 4,      // lookup width: result bits per lookup, 0 (no lookups), 2 or 4
   parameter int KE   = 16,     // entry lead: the model's Cfg.kE
   parameter int D_LEAD = 24,   // decision lead: Cfg.dlead (>= KE + 6)
   parameter int CNOTICE = 24,  // command notice: Cfg.cnotice (>= KE + 4)
   parameter int FIFO = 32,     // records outstanding: Cfg.fifo (power of two, >= 8)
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
   parameter bit TS_CMD = 1'b0, // 1: tslot_time is cmd_time (the wrapper's: one time register for both)
   parameter int CMDQ = 8,      // start-command queue depth (power of two)
   parameter int PIPE = 12,     // Cfg.pipe: emitted at t, in the FIFO from t + PIPE. 12, or 13:
                                // one more emitter stage, after the pulse RAM's output (EX)
   parameter bit SLIM = 1'b0,   // 1: fewer LUTs, the same cycle-for-cycle behaviour (slab/notes/qick2-slim-player.md).
                                // t_now must count for the last 4 cycles of rst; with CHIRP = 0 P_OUT is 6, not 15
   parameter bit FRM  = 1'b0,   // 1: the frame ledger (slab/notes/qick2-frames.md; rules: Cfg.ledger of player_emu.py): NF = 1..8,
                                // FIW = 4 (load flag on top), SLIM = 1, CHIRP = 0. A frame index is not taken mod NF: one of a frame
                                // that is not there reads 0, changes nothing and raises ps_nofr. 0: fp_* ignored, no 'set', no load
   parameter bit STREAM = 1'b0, // 1: stream blocks (slab/notes/qick2-stream-rtl.md; rules: qick2/stream.py): six more
                                // bits per block word, the ports s?_*. Needs SLIM = 1. 0: the ports are ignored
   localparam int STB  = STREAM ? 6 : 0,                  // block word: {open index, open, stream}, on top
   localparam int KW   = (STREAM && SAW < 15) ? 16 : SAW + 1,   // entries of an iteration
   localparam int L_MIN = 6,    // Cfg.lmin
   localparam int DQ   = 4,     // Cfg.dq: iterations outstanding at the emitter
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
   localparam int PWW  = 1+GRW + 1+EPW + 1+SIW + 2 + 1+PW + FIW + 1+DIMW + EW + 1+GIMW + 1+PW + 1+PW + 2,
   localparam int SEW  = PAW + 1+SIW + DTW + SUBW,
   localparam int BWW  = TLW+TAWX+LWX*BIW+NBW + BAW+1+BAW+CNTW+LIW + BAW + 2 + 1+LIW + CNTW + LENW + SAW+1 + SAW + STB,
   localparam int BW0  = BWW - STB,
   localparam int TGW  = 1 + BAW,
   localparam int MP   = 5,                               // register stages after each wide product
   localparam bit SHORT = SLIM && !CHIRP,                 // no wait for the ramp products
   localparam int RPN  = SHORT ? 1 : 2*MP,                // product stages in the datapath
   localparam int FPD  = 4 + RPN,                         // frame stage: model cycle t in cycle t + FPD
   localparam int FSD  = SHORT ? PIPE - 2 : FPD,          // fault stage: the emitter's faults arrive in t + 9 + EX
   localparam int P_OUT = FPD + 1
)(
   input  logic                 clk,
   input  logic                 rst,          // synchronous, at least 2 cycles; clears the player, not the tables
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
   input  logic                 tslot_valid,  // timed slot write (rule 20): slot tslot_idx (mod NS)
   input  logic [SIW-1:0]       tslot_idx,    // for the iterations starting at or after
   input  logic [SW-1:0]        tslot_data,   // tslot_time, applied at tslot_time - KE
   input  logic [TW-1:0]        tslot_time,   // (after this cycle's slot_we writes)
   input  logic [NF-1:0]        frame_we,     // frame register writes
   input  logic [NF*PW-1:0]     frame_wdata,
   input  logic                 fp_we,        // FRM: prepared value fp_idx (k: frame, 8 + k: rate, for every NF; k >= NF: ignored); a load of
   input  logic [3:0]           fp_idx,       //      this cycle or later uses it. Not reset, like the tables
   input  logic [PW-1:0]        fp_data,
   output logic [NF*PW-1:0]     frm_q,        // FRM: the frames of model cycle t_now - FPD, before its writes and pulse
   input  logic [NBUS-1:0]      bus_we,       // result-bus writes (valid from this cycle)
   input  logic [NBUS-1:0]      bus_wdata,
   // ---- streaming (STREAM = 1): the channel's unpacker (q2_stream_ch), all registered
   output logic                 so_valid,     // open stream so_idx: everything read so far is dropped
   output logic [3:0]           so_idx,
   input  logic                 sh_we,        // a segment's header: {pulses, length}
   input  logic [39:0]          sh_dat,
   output logic                 sh_room,      // at least 6 more fit
   input  logic                 sr_we,        // a record: {value, ovr, sub, dt, pulse}
   input  logic [61:0]          sr_dat,
   output logic                 sr_room,
   output logic                 su_valid,     // sticky: a header or record came too late (also fl_underrun), the first:
   output logic                 su_hdr,       //   a header
   output logic [TW-1:0]        su_t,         //   when
   output logic [SAW:0]         su_lo,        //   which record since reset, low bits;
   output logic [31:0]          su_rec,       //   the records played (su_hdr: announced) by then: the record is the last
                                              //   number up to su_rec whose low bits are su_lo
   output logic                 tr_y_valid,   // trace: a header is late (model cycle tr_seq_t)
   output logic [BAW-1:0]       tr_y_blk,
   output logic                 tr_u_valid,   // trace: a record is late
   output logic [TW-1:0]        tr_u_t,
   output logic [BAW-1:0]       tr_u_blk,
   output logic [SAW:0]         tr_u_a,
   // ---- pulse-start record (model cycle ps_t, output in cycle ps_t + P_OUT)
   output logic                 ps_valid,
   output logic [TW-1:0]        ps_t,
   output logic [SUBW-1:0]      ps_sub,       // sub-clock start offset (samples)
   output logic [XW-1:0]        ps_tabs,      // ps_t*SPC + ps_sub
   output logic [PW-1:0]        ps_freq,
   output logic [PW-1:0]        ps_phase,     // start phase: freq*t_abs + frame + pulse phase
   output logic [PW-1:0]        ps_frame,     // frame value used, = ps_f0 + ps_incb
   output logic [PW-1:0]        ps_f0,        // the frame's value,
   output logic [PW-1:0]        ps_incb,      //   and the increment that comes before the pulse
   output logic [PHVW-1:0]      ps_ph0,       // pulse phase
   output logic [GVW-1:0]       ps_gain,
   output logic [EW-1:0]        ps_env,
   output logic [DVW-1:0]       ps_dur,       // samples
   output logic [EPW-1:0]       ps_frate,
   output logic signed [GRW-1:0] ps_grate,
   output logic                 ps_nofr,      // FRM: the pulse named a frame that is not there (k >= NF)
   output logic                 ps_upd,       // FRM: duration 0: a frame update only, no pulse to play
   output logic [PW-1:0]        ps_q,         // phase given to the frame at the ramp's end
   output logic [TW-1:0]        ps_sched,
   output logic [BAW-1:0]       ps_blk,
   output logic [SAW+1:0]       ps_addr,
   output logic [PAW-1:0]       ps_pulse,
   output logic [BUW-1:0]       ps_prev_end,
   // ---- sticky flags and first fault, as of model cycle fl_t (fl_valid: from cycle 0)
   output logic                 fl_valid,
   output logic [TW-1:0]        fl_t,
   output logic                 fl_late, fl_overlap, fl_stale, fl_underrun,
   output logic                 fl_cmd_lost,  // start command dropped: queue full (not in the model)
   output logic                 fl_slot_late, // a timed slot write was late (its faults are in fl_late
                                              // and the first fault, with ff_blk = the slot)
   output logic                 ff_valid,
   output logic [1:0]           ff_kind,      // 0 late, 1 overlap, 2 stale, 3 underrun
   output logic [TW-1:0]        ff_t,
   output logic [BAW-1:0]       ff_blk,
   output logic                 ff_addr_valid,
   output logic                 ff_slot,      // the first fault is a timed slot write (ff_blk: its slot)
   output logic [SAW+1:0]       ff_addr,
   // ---- readable state
   output logic                 st_run,
   output logic [BAW-1:0]       st_blk,
   output logic [QNW-1:0]       st_pending,
   // ---- every other record, each with its model cycle (for replay against the model)
   output logic                 tr_l_valid,   // timed slot write late (slotLate), model cycle tr_seq_t
   output logic [SIW-1:0]       tr_l_slot,
   output logic                 tr_s_valid,   // start command with short notice (late at arrival)
   output logic [BAW-1:0]       tr_s_blk,
   output logic [TW-1:0]        tr_s_sched,
   output logic [TW-1:0]        tr_seq_t,     // model cycle of tr_s, tr_a, tr_b
   output logic                 tr_a_valid,   // boundary
   output logic [BAW-1:0]       tr_a_blk,
   output logic [TW-1:0]        tr_a_sched,
   output logic [1:0]           tr_am_kind,   // miss in phase A: 0 none, 1 block, 2 target
   output logic [BAW-1:0]       tr_am_idx,
   output logic                 tr_b_valid,   // command start
   output logic [BAW-1:0]       tr_b_blk,
   output logic [TW-1:0]        tr_b_sched,
   output logic                 tr_bm_valid,  // miss (block) in phase B
   output logic [QNW-1:0]       tr_q_n,       // commands due now and still queued
   output logic [BAW-1:0]       tr_q_blk,     // ... one of them
   output logic [TW-1:0]        tr_q_sched,
   output logic [TW-1:0]        tr_q_t,       // ... their model cycle
   output logic                 tr_d_valid,   // lookup decision
   output logic [TW-1:0]        tr_d_t,
   output logic [BAW-1:0]       tr_d_blk,
   output logic [TW-1:0]        tr_d_sched,   // ... the block's scheduled end
   output logic                 tr_d_ok,
   output logic [1:0]           tr_c_kind,    // emitter: 0 none, 1 miss entry, 2 miss pulse, 3 order
   output logic [TW-1:0]        tr_c_t,
   output logic [BAW-1:0]       tr_c_blk,
   output logic [SAW+1:0]       tr_c_idx,     // address (entry, order) or pulse index
   output logic [TW-1:0]        tr_c_S,
   output logic                 tr_g_valid,   // dispatcher: gap
   output logic [TW-1:0]        tr_g_t,
   output logic [BAW-1:0]       tr_g_blk,
   output logic [TW-1:0]        tr_g_sched
);

// ===================================================================== table formats
// Packed words, most significant field first. A "source" field is an immediate or,
// with its _s bit set, the slot whose index is the field's low SIW bits.
typedef struct packed {
   logic [1:0]       ramp_end;            // 0 coherent, 1 toFrame (final freq), 2 toFrameStart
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

localparam int RW   = LENW + 4;                // relative times (signed), saturating
localparam int RL   = 8;                       // low part of the split rA counter
localparam int XTW  = TW + 1;                  // exact relative command times (signed)
localparam int XLW  = 16;                      // ... kept as a low part (XLW bits) and a high part
localparam int XHW  = XTW - XLW;
localparam int XHB  = 1 << (RW - 2 - XLW);     // RMAX >> XLW
localparam int QIW  = $clog2(CMDQ);
localparam int DK   = D_LEAD - KE;             // decision lead beyond the entry lead
// Target address stages after the decision: the result bits are gathered from registers in
// the cycle after the decision and the table base is added in the next, when DK >= 8 leaves
// the two cycles (the successor word is then ready at the decision + 7, the earliest entry
// at DK = 8); with DK = 6 or 7 both happen in the decision cycle, as before.
localparam int TD   = (D_LEAD - KE >= 8) ? 2 : 0;
localparam int EX   = PIPE - 12;               // emitter stages added after the pulse RAM (0 or 1)
localparam int CR   = CNOTICE - KE;            // cycles to read a command's block word
localparam bit WLATE = CR >= 5;                // the queue's word store written a cycle later
localparam bit RDLATE = SLIM && CR >= 7;       // the command's block word read from the registered input
localparam bit WLM3  = CR >= 6;                // ... and its len - 4 (wlm_r) a cycle after that, from a register
localparam int FXW  = FRM ? 3 : $clog2(NF > 1 ? NF : 2);
localparam int NFX  = FRM ? 8 : NF;                  // frames an index can name
localparam int FQW  = $clog2(FIFO);
localparam int SIDW = 3;                       // snapshot ring: 8 iterations
localparam logic signed [RW-1:0] RMIN = -(RW'(1) <<< (RW - 2));
localparam logic signed [RW-1:0] RMAX =  (RW'(1) <<< (RW - 2));

initial begin
   if (D_LEAD < KE + 6) $fatal(1, "qick2_player: D_LEAD must be at least KE + 6 (lookup target read)");
   if (RW - 2 < XLW) $fatal(1, "qick2_player: LENW too small for the split command counter");
   if (CNOTICE < KE + 4) $fatal(1, "qick2_player: CNOTICE must be at least KE + 4 (command word read)");
   if (KE < 1) $fatal(1, "qick2_player: KE must be at least 1");
   if (PIPE != 12 && PIPE != 13) $fatal(1, "qick2_player: PIPE must be 12 or 13");
   if (KE < PIPE + 2) $fatal(1, "qick2_player: KE must be at least PIPE + 2");
   if (LENW >= TW) $fatal(1, "qick2_player: LENW must be below TW (successor end in two parts)");
   if (D_LEAD - KE > 255) $fatal(1, "qick2_player: D_LEAD - KE must fit the rA counter's low part");
   if (RW - RL < 2) $fatal(1, "qick2_player: LENW too small for the split rA counter");
   if (FRM && (!SHORT || NF < 1 || NF > 8 || FIW != 4)) $fatal(1, "qick2_player: FRM needs SLIM = 1, CHIRP = 0, NF = 1..8, FIW = 4");
   if ((1 << QIW) != CMDQ) $fatal(1, "qick2_player: CMDQ must be a power of two");
   if ((1 << FQW) != FIFO || FIFO < 8) $fatal(1, "qick2_player: FIFO must be a power of two, at least 8");
   if (!(LW == 0 || LW == 2 || LW == 4)) $fatal(1, "qick2_player: LW must be 0, 2 or 4");
   if (NL > 4) $fatal(1, "qick2_player: at most 4 loop levels (slot snapshot adder)");
   if ($bits(pulse_t) != PWW || $bits(entry_t) != SEW || $bits(block_t) != BW0 || $bits(target_t) != TGW)
      $fatal(1, "qick2_player: word layout and port widths disagree");
   if (STREAM && (!SLIM || PAW != 8 || DTW != 16 || SUBW != 4)) $fatal(1, "qick2_player: STREAM needs SLIM = 1 and the default record widths");
end

// SLIM: delay lines of three stages or fewer stay flip-flops (SRX). The longer ones are SRLs between two
// flip-flops (SRE): half a LUT per bit for two flip-flops or more, and the flip-flops fill the device first
localparam SRX = SLIM ? "no" : "yes";
localparam SRE = "reg_srl_reg";
localparam logic [1:0] NX_STOP = 2'd0, NX_FIXED = 2'd1, NX_LOOKUP = 2'd2, NX_LOOP = 2'd3;
localparam logic [1:0] W_BEFORE = 2'd1, W_AFTER = 2'd2;
localparam logic [1:0] LK_IDLE = 2'd0, LK_ENTER = 2'd1, LK_MISSB = 2'd2, LK_MISST = 2'd3;

// ---- streaming: state (constant with STREAM = 0)
typedef struct packed { logic [3:0] oi; logic op; logic st; } sx_t;      // open index, open, stream block
sx_t             Sx_r, cx_r, hWx_r;          // of the successor, the running block, the queue's head
logic            Sstr_r;                     // the successor is a stream block (and loaded)
(* keep = "true", dont_touch = "true" *) logic slS_r, slD_r;   // Slen_r, SlenD_r take the header's length
logic            strm_n, strm_q;             // the block RAM's word is a stream block
logic            hh_v, hh_nz;  logic [LENW-1:0] hh_len;  logic [15:0] hh_n;    // the next header
logic            hrdy_r;                     // ... and the candidates are formed from it
logic            popH, popH_r;
logic [15:0]     hn_r;                       // the running segment's pulses
logic [31:0]     nread_r, er_r;              // records announced by the headers taken, records emitted
logic            opn_r;  logic [3:0] opi_r;  // an open waits for the last stream entries to be emitted
logic [2:0]      nsd_r;                      // stream iterations at the emitter
logic            hblk, dryn, dry_r, dryD_r;
logic            hvT_r, hvS_r;               // the head descriptor: from the tables, from the stream
logic            rec_v, popR_s, wait_r;      // a record is there; taken; the emitter had to wait for it
logic [27:0]     rq_r;  logic [PAW+SIW:0] rqx;   // the record's entry part; its pulse's time offset
logic [31:0]     ov_add, ov_val;  logic ov_g, ov_i;
logic            und_r;

// internal reset: one cycle longer than rst, so that model cycle 0 (inputs of the first
// cycle after rst) is handled from a cleared state
logic rst_d, rst_i;
always_ff @(posedge clk) rst_d <= rst;
assign rst_i = rst | rst_d;

// ===================================================================== memories
// one read port each, registered (data the next cycle; the schedule two)
(* ram_style = "block" *) logic [PWW-1:0] pmem  [1<<PAW];   // pulse values (emitter)
(* ram_style = "block" *) logic [SEW-1:0] smem  [1<<SAW];   // schedule (emitter)
(* ram_style = "block" *) logic [BWW-1:0] bmem  [1<<BAW];   // block table: successor, target
(* ram_style = "block" *) logic [BWW-1:0] bmemC [1<<BAW];   //   start commands
(* ram_style = "distributed" *) logic [TGW-1:0] tmem  [1<<TAWX];  // lookup targets
logic [SW-1:0] step_r [NS][NL];
logic [PAW:0] np_r;  logic [SAW:0] ns_r;  logic [BAW:0] nb_r;

always_ff @(posedge clk) begin
   if (pt_we) pmem[pt_addr] <= pt_data;
   if (st_we) smem[st_addr] <= st_data;
   if (bt_we) begin bmem[bt_addr] <= bt_data; bmemC[bt_addr] <= bt_data; end
   if (tt_we && LW > 0) tmem[TAWX'(tt_addr)] <= tt_data;
   if (sp_we) step_r[sp_slot % NS][sp_lvl % NL] <= sp_data;
   if (dp_we) begin np_r <= dp_np; ns_r <= dp_ns; nb_r <= dp_nb; end
end

// ===================================================================== time and inputs
// In clock cycle p the sequencer, the emitter and the dispatcher handle model cycle
// p - 1 = tm_r; the other counters are tm_r plus constants, registered.
logic [TW-1:0] tm_r, tHz_r, tA_r, tA1_r, tA2_r, tD2_r;
always_ff @(posedge clk) begin
   tm_r  <= t_now;
   tHz_r <= t_now + TW'(PIPE - 2);     // horizon compare (cycle e + 3): e + PIPE
   // SLIM: each of the next two is the one above it a cycle later (time counts, as for tk below)
   tA_r  <= SLIM ? tA1_r : t_now + TW'(PIPE - 7 - EX);  // arrival compares (cycle e + 8 + EX): e + PIPE
   tA1_r <= SLIM ? tA2_r : t_now + TW'(PIPE - 6 - EX);  //                                  e + PIPE + 1
   tA2_r <= t_now + TW'(PIPE - 5 - EX);     //                                  e + PIPE + 2
   tD2_r <= t_now + 2'd2;              // dispatcher: t + 2
end

// SLIM: tk[k] = t_now + KE - 2 + k and tcn = t_now + CNOTICE, in registers: one adder each for
// the largest, the others its value one cycle later. Compares and equalities against them
// replace the subtractions of the input stage and the countdowns of the queue and held writes.
logic [TW-1:0] tk [6];  logic [TW-1:0] tcn;
always_ff @(posedge clk) if (SLIM) begin
   tk[5] <= t_now + TW'(KE + 4);  tcn <= t_now + TW'(CNOTICE + 1);
   for (int k = 0; k < 5; k++) tk[k] <= tk[k+1];
end
// SLIM: a start whose time's high part is below tvl_r is 2^(RW-3) cycles or more late, and every
// start 2 x 2^(RW-3) late or more is (xvl; the head's x is then not read from its low bits). None just before time 0 (all ones)
// (from tm_r, a cycle behind t_now, with the two tests registered: tvl_r may step a cycle late, "2 x" is then one cycle more)
logic [TW-RW+2:0] tvl_r;  logic tvz_r;
always_ff @(posedge clk) begin
   tvz_r <= !SLIM || t_now[TW-1:RW-3] == 0 || &t_now[TW-1:RW-3];
   tvl_r <= tvz_r ? '0 : tm_r[TW-1:RW-3] - 1'b1;
end

typedef struct packed {
   logic             v;                // a model cycle (not reset)
   logic             cv;  logic [BAW-1:0] cb;  logic [TW-1:0] ct;
   logic             cm;               // cb >= nb (the block is not loaded)
   logic signed [TW:0] dx;             // ct - t (t: the model cycle of this input)
   logic [3:0]       dle;              // dx <= KE - 1 + k (k = 0..3): sign bits of their own
   logic             dlc;              // dx <= CNOTICE - 1     carry chains beside dx's (no
                                       //                       compare of dx after the register)
   logic signed [TW:0] x1;             // ct - t - (KE + 1): the queue slot's x a cycle later
   logic signed [TW:0] xh;             // x1 - 2^XLW: its high part is x1's high part - 1
   logic signed [TW:0] xm;             // x1 - 2^(XLW+1): its high part is x1's high part - 2
   logic [NS-1:0]    swe; logic [NS*SW-1:0] swd;
   logic             tv;  logic [SIW-1:0] ti;  logic [SW-1:0] td;
   logic [NS-1:0]    tio;              // tv ? 1 << ti : 0 (decoded before the register)
   logic signed [TW:0] xs;             // tslot_time - t - KE: cycles until it applies
   logic             xsle;             // xs <= 0: the sign of tslot_time - t - (KE + 1), a carry
                                       // chain beside xs's (no compare of xs after the register)
   logic [NBUS-1:0]  bwe, bwd;
   logic             de3;              // SLIM: dx = KE + 3
   logic             xslt, xs1;        // xs < 0, xs = 1
   logic             xvl;              // SLIM: 2^(RW-3) cycles late or more
   logic [TW-1:0]    tT;               // SLIM: tslot_time
} inp_t;
inp_t i1, i2;
generate if (SLIM) begin : G_i1s
// consecutive times: one magnitude compare, the later ones by equality with the one before; a timed slot
// write's flags are the same compares when its time is the command's (TS_CMD)
wire cl2 = cmd_time < tk[2],      ce2 = cmd_time == tk[2],  ce3 = cmd_time == tk[3],  ce4 = cmd_time == tk[4];
wire cl3 = cl2 || ce2,            cl4 = cl3 || ce3;
wire [TW-1:0] tsT = TS_CMD ? cmd_time : tslot_time;
wire sl2 = TS_CMD ? cl2 : tslot_time < tk[2],  sl3 = TS_CMD ? cl3 : tslot_time < tk[3],  se3 = TS_CMD ? ce3 : tslot_time == tk[3];
always_ff @(posedge clk) begin
   if (rst) i1 <= '0;
   else i1 <= '{v: 1'b1, cv: cmd_valid, cb: cmd_blk, ct: cmd_time, cm: {1'b0, cmd_blk} >= nb_r,
                dx: '0, x1: '0, xh: '0, xm: '0, xs: '0,
                dle: {cl4 || ce4, cl4, cl3, cl2},
                dlc: cmd_time < tcn, de3: cmd_time == tk[5], xvl: cmd_time[TW-1:RW-3] < tvl_r,
                swe: slot_we, swd: slot_wdata,
                tv: tslot_valid, ti: tslot_idx % NS, td: tslot_data,
                tio: tslot_valid ? NS'(1) << (tslot_idx % NS) : '0,
                xsle: sl3, xslt: sl2, xs1: se3, tT: tsT,
                bwe: bus_we, bwd: bus_wdata};
   i2 <= rst ? '0 : i1;
end
end else begin : G_i1
always_ff @(posedge clk) begin
   if (rst) i1 <= '0;
   else i1 <= '{de3: 1'b0, xvl: 1'b0, tT: '0, xs1: 1'b0, xslt: 1'b0,
                v: 1'b1, cv: cmd_valid, cb: cmd_blk, ct: cmd_time, cm: {1'b0, cmd_blk} >= nb_r,
                dx: $signed({1'b0, cmd_time}) - $signed({1'b0, t_now}),
                dle: {$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 3) < 0,
                      $signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 2) < 0,
                      $signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 1) < 0,
                      $signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - KE < 0},
                dlc: $signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - CNOTICE < 0,
                x1: $signed({1'b0, cmd_time}) - $signed({1'b0, t_now}) - (KE + 1),
                xh: $signed({1'b0, cmd_time}) - $signed({1'b0, t_now}) - (KE + 1) - (TW+1)'(1 << XLW),
                xm: $signed({1'b0, cmd_time}) - $signed({1'b0, t_now}) - (KE + 1) - (TW+1)'(2 << XLW),
                swe: slot_we, swd: slot_wdata,
                tv: tslot_valid, ti: tslot_idx % NS, td: tslot_data,
                tio: tslot_valid ? NS'(1) << (tslot_idx % NS) : '0,
                xs: $signed({1'b0, tslot_time}) - $signed({1'b0, t_now}) - KE,
                xsle: $signed({2'b0, tslot_time}) - $signed({2'b0, t_now}) - (KE + 1) < 0,
                bwe: bus_we, bwd: bus_wdata};
   i2 <= rst ? '0 : i1;
end
end endgenerate

function automatic logic signed [RW-1:0] satx(input logic signed [XTW-1:0] x);
   if (x < XTW'(RMIN)) return RMIN;
   if (x > XTW'(RMAX)) return RMAX;
   return RW'(x);
endfunction

// ===================================================================== command queue
// Queued start commands: time T, block, x = T - KE - t (exact), its flags for this
// cycle (x <= 0: due; x = 0: on time; age >= CR: block word read), the block word.
logic [CMDQ-1:0]       cq_v, cq_due, cq_z, cq_rd, cq_m;
logic [CMDQ-1:0]       cq_due2, cq_z2;  // x <= 1, x = 1 (the next cycle's due, zero)
// The start decision's view of a slot, one register: cq_dr = cq_due2 && age + 1 >= CR (due in
// the next cycle and its word read), formed a cycle ahead from cq_due3 (x <= 2: cq_due2 of the
// next cycle) and the age. In the two cycles after an arrival the age is below CR - 1, so
// cq_dr is 0 there and cq_due3 is not needed exact (it is loaded with the arrival's x <= 1).
logic [CMDQ-1:0]       cq_due3, cq_dr;
logic [TW-1:0]         cq_T   [CMDQ];
// SLIM: the times also in a LUT RAM read at the head and the slot behind it (in place of the
// CMDQ-way selects); x reaches 2 (cq_e3); very late (cq_vl = 3: so at arrival, or the third
// change of time bit RW - 3 since due, when the lateness is 2 to 3 times 2^(RW-3))
(* ram_style = "distributed" *) logic [TW-1:0] cq_Tm [CMDQ];
(* ram_style = "distributed" *) logic [BAW-1:0] cq_bm [CMDQ];   // the block numbers likewise
logic [BAW-1:0]        Bhd, Bhd1;          // of the head, of the slot behind it
logic [CMDQ-1:0]       cq_e3;  logic [1:0] cq_vl [CMDQ];  logic tkb_r;
logic [TW-1:0]         Thd, Thd1;       // the time of the head, of the slot behind it
logic [1:0]            xv_r;
logic [BAW-1:0]        cq_b   [CMDQ];
// x = T - KE - t of each slot, counting down by one per cycle, as a low part cq_lo (XLW bits)
// and a high part cq_hi that steps down when the low part wraps (registered "low is zero"
// cq_lz), with hi - 1 (cq_hd) and the facts about hi that the uses need (cq_hz: hi = 0,
// cq_hgt: hi > XHB, cq_heq: hi = XHB, cq_hlt: hi < -XHB) kept beside it. Uses: x <= 2,
// x = 2 and satx(x). (One 49-bit countdown before: the worst routed path.)
logic [XLW-1:0]        cq_lo  [CMDQ];
logic signed [XHW-1:0] cq_hi  [CMDQ], cq_hd [CMDQ];
logic [CMDQ-1:0]       cq_lz, cq_hz, cq_hgt, cq_heq, cq_hlt;
// hi - 2 and the facts about hi - 1, computed every cycle from cq_hd (one cycle stale after
// cq_hd changes; a step is 2^XLW cycles after the previous one, and an arrival loads them
// with the slot), so a step only moves registers: no subtract or compare on its path
logic signed [XHW-1:0] cq_hm  [CMDQ];
logic [CMDQ-1:0]       cq_dz, cq_dgt, cq_deq, cq_dlt;
// arrival slot one-hot (= 1 << ctl_r) and room (= cqn_r < CMDQ), registered: the slot
// writes need no decode of ctl_r or compare of cqn_r
logic [CMDQ-1:0]       ctl_oh_r;
logic                  cq_room_r;
(* keep = "true", dont_touch = "true" *) logic cq_roomH_r;   // its copy for the head select
// per-slot copies of the arrival's valid (i1.v && i1.cv) and of the room, so that each
// slot's write enable (cvA && roomA && ctl_oh) has its own drivers (fanout: every slot
// field)
(* keep = "true", dont_touch = "true" *) logic [CMDQ-1:0] cvA_r, roomA_r;
always_ff @(posedge clk) cvA_r <= {CMDQ{!rst && cmd_valid}};   // (= i1.v && i1.cv, registered with i1)
// copies of the head index and head + 1 for the registered head's selects
(* keep = "true", dont_touch = "true" *) logic [QIW-1:0] chT_r, chT1_r;
// the head's valid, time and block for this cycle (= cq_v/cq_T/cq_b at ch_r), registered a
// cycle ahead with the arrival bypassed in: the horizon reads them without the 8-way select
logic                  hdV_r, hdH_r;  logic [TW-1:0] hdT_r;  logic [BAW-1:0] hdB_r;
logic [3:0]            cq_age [CMDQ];
block_t                wst    [CMDQ];
logic signed [RW-1:0]  cs_r   [CMDQ];   // satx(x) a cycle ago
logic [CMDQ-1:0]       wl_r, wz_r;      // the word: one iteration; entries
logic [CNTW:0]         wr_r   [CMDQ];   // the word: iterations after the first
block_t                wq_r;  logic cw2_v;  logic [QIW-1:0] cw2_slot;
logic [QIW-1:0]        ch_r, ctl_r;
// copies of the head index for the head-word and head-x selects (fanout; kept apart)
(* keep = "true", dont_touch = "true" *) logic [QIW-1:0] chW_r, chX_r;
// ... and for the start decision's cq_dr select
(* keep = "true", dont_touch = "true" *) logic [QIW-1:0] chB_r;
logic [QNW-1:0]        cqn_r;
logic                  lost_r;
logic [BWW-1:0]        bqC, bq0;
logic                  bwy1, bwy2;  logic [BWW-1:0] bwd1, bwd2;   // a table write meeting the read
logic                  cw_v, cwe_v;  logic [QIW-1:0] cw_slot, cwe_slot;
logic                  cw3_v; logic [QIW-1:0] cw3_slot;  logic signed [LENW+1:0] wlq_r;   // WLM3: len - 4, registered
// The head, prepared ahead: a start is never in the cycle after another, so the head's
// registers may lag a pop by one cycle; the candidate's end count and time are formed in
// two stages, from the head and the one behind it (the head after a pop).
logic                  vH_r, dueH_r, zH_r, rdH_r;
block_t                hW_r;
sx_t                   wstx [CMDQ];           // STREAM: the queue's words' stream fields
logic [BAW-1:0]        hb_r;
logic [TW-1:0]         hT_r;
logic                  lastH_r, nzH_r, hm_r;
// copies of hm_r for the command-entry loads: base/D, cb/cd, the rA group (fanout)
(* keep = "true", dont_touch = "true" *) logic hmD_r, hmC_r, hmA_r;
logic [CNTW:0]         remH_r;
logic signed [RW-1:0]  xs_r [2];
logic [LENW-1:0]       hl_r [2];
logic signed [LENW+1:0] wlm_r [CMDQ], hm4_r [2];   // the word's len - 4 (c_cmd's add has two operands)
logic [TW-1:0]         hT2_r [2];
logic                  pop_r;
logic [TW-1:0]         D_cmd_r;
logic signed [RW-1:0]  c_cmd_r;

// ===================================================================== sequencer state
logic             run_r;
(* keep = "true", dont_touch = "true" *) logic runH_r;    // copy of run_r for the horizon's select (fanout)
logic [BAW-1:0]   cb_r;
block_t           cd_r;
logic             nzC_r;                // cd_r.n != 0, loaded with cd_r (from nzS_r, nzH_r)
logic [TW-1:0]    base_r, D_r;
logic [CNTW:0]    rem_r;                // iterations after this one
logic             last_r;
// rA = D - KE - t, D the iteration's scheduled end: a saturating down-counter kept as a
// low part (RL bits) and a high part with its decrement and "is zero" registered beside it
// (as the command queue's x), so the per-cycle logic and the flags use RL-bit compares and
// two registered flags. rA_r is the value {rAh_r, rAl_r} (for the candidates' adds).
logic [RL-1:0]            rAl_r;
logic signed [RW-RL-1:0]  rAh_r, rAhd_r;  // high part; high part - 1
logic                     rAlz_r, rAhz_r; // low part = 0; high part = 0
logic                     rAl2_r;         // low part <= 2 (rAle1_r's next value without an 8-bit compare)
logic signed [RW-1:0]     rA_r;
assign rA_r = {rAh_r, rAl_r};
// rA <= k and rA = k for 0 <= k < 2^RL: high part negative, or zero and the low part
function automatic logic rA_le(input int k);
   return rAh_r[RW-RL-1] || (rAhz_r && rAl_r <= RL'(k));
endfunction
function automatic logic rA_eq(input int k);
   return rAhz_r && rAl_r == RL'(k);
endfunction
logic             rAle1_r;               // rA <= 1 (kept beside rA: off aFn's path)
logic             dueA_r, zA_r;         // rA <= 0, rA = 0 (this cycle)
logic [2:0]       wc_r;                 // t - went (saturating)
logic             fw_r;                 // wc >= L_MIN
logic             fwn_r;                // wc + 1 >= L_MIN (phase A's readiness for the next cycle)
logic             evp_r;                // a boundary or command start in the previous cycle
logic [3:0]       nseen_r;              // iterations outstanding, as the sequencer sees them
logic             room_r;
logic             ent_r;                // an iteration was entered in the previous cycle
logic             push_r;               // ... and handed to the emitter
// successor / lookup target word
block_t           S_r;
// the successor's length in fabric (S_r may become the block RAM's output register; the
// 48-bit adds that use the length then start at the RAM: routing)
// The successor's length: from the block word, or a stream block's from its next header. Two registers of
// which one is zero, joined by an OR in the adders' own LUTs: the block RAM's output, late in its cycle,
// ends in a flip-flop (its reset selects) with no logic in front
(* dont_touch = "true", extract_reset = "yes" *) logic [LENW-1:0] SlenB_r;
(* dont_touch = "true" *) logic [LENW-1:0] SlenH_r;
wire [LENW-1:0] Slen_r = STREAM ? SlenB_r | SlenH_r : SlenB_r;
// D_succ = D_r + Slen in two parts: LENW low bits, and the high part plus the carry, chosen
// from D_r's high part and its increment formed a cycle ahead (D_r is fixed from the cycle
// after an entry; D_succ_r is used at a successor entry, at least L_MIN cycles later).
// SlenD_r: a copy of Slen_r for this add (Slen_r's other add is c_succ_r's)
(* keep = "true", dont_touch = "true", extract_reset = "yes" *) logic [LENW-1:0] SlenDB_r;
(* keep = "true", dont_touch = "true" *) logic [LENW-1:0] SlenDH_r;
wire [LENW-1:0] SlenD_r = STREAM ? SlenDB_r | SlenDH_r : SlenDB_r;
logic [TW-LENW-1:0] DhP_r;
logic [BAW-1:0]   Si_r;
logic             Sm_r, Sstop_r, Stm_r;
logic [1:0]       lk_r;
// copies of lk_r for the successor's D/base load and its rA/rem/last load (fanout)
(* keep = "true", dont_touch = "true" *) logic [1:0] lkD_r, lkA_r;
logic             condC_r;
// the loop condition in two stages: per level (c + 1 < l_count), the level select, then
// condC_r. condC_r is the condition of cd_r and the counters two cycles ago, one more than
// before. Both are fixed from an entry's next cycle until the next entry, and condC_r is
// used (lb_r, lc_r, the successor read) only in a fetch block's last iteration, at least
// L_MIN cycles after its entry, so the value used is the same.
logic [NL-1:0]    condL_r, condO_r;     // per level: c + 1 < l_count; l_lvl is the level
logic             condZ_r, cond1_r;     // the level counter reads 0 (lvl_en at l_lvl); 1 < l_count
logic             gA_r;                 // !last || ready (valid when there was no entry
                                        // in the previous cycle)
// candidates for the next iteration, prepared a cycle ahead
logic signed [RW-1:0] c_rep_r, c_succ_r;
logic [TW-1:0]    D_rep_r, D_succ_r;
logic             lastR_r, lastS_r, nzS_r;
logic [CNTW:0]    remS_r;
// loop counters, slot accumulators, slot bases; per level: stepped by a repeat (rs),
// stepped by the loop link (lb; from 0 if also reset: lbs), cleared at the last (lc)
logic [CNTW-1:0]  cnt_r [NL], cnt1_r [NL];
logic [SW-1:0]    acc_r [NS][NL], accS_r [NS][NL];
// SLIM: the accumulators are DSP blocks, a cycle later than acc_r (the snapshot below has the cycle to spare)
logic [SW-1:0]    acd   [NS][NL];
logic [NL-1:0]    acz_r, acl_r, ace_r;    // per level: clear, load the step, change at all
logic [SW-1:0]    spd_r;                  // a step being written
always_ff @(posedge clk) spd_r <= sp_data;
generate if (SLIM) begin : G_acd
   for (genvar i = 0; i < NS; i++) for (genvar j = 0; j < NL; j++) begin : z
      // the step's value is held in the DSP itself (its C register), written two cycles after sp_we
      logic w_r;
      always_ff @(posedge clk) w_r <= sp_we && sp_slot % NS == i && sp_lvl % NL == j;
      qick2_acc #(.W(SW)) u (.clk(clk), .z(acz_r[j]), .l(acl_r[j]), .e(ace_r[j]), .w(w_r), .c(spd_r), .p(acd[i][j]));
   end
end endgenerate
// pragma translate_off
// Simulation only: the accumulators have no reset (see the reset below). +ACC_POISON=1 sets
// them to X in every reset cycle, +ACC_POISON=2 to random values (+ACC_SEED=n), to show
// that no output depends on their value before the first block entry clears them.
int acc_poison = 0, acc_seed = 1;
initial begin
   void'($value$plusargs("ACC_POISON=%d", acc_poison));
   void'($value$plusargs("ACC_SEED=%d", acc_seed));
end
// pragma translate_on
logic [SW-1:0]    sbase_r [NS];  logic [NS-1:0] sbE_r, sbT_r, sbH_r;
// timed slot writes held per slot (rule 20): value, cycles left + 1 (no subtract after the
// arrival's xs: routing), last cycle flag
logic [NS-1:0]    th_v, th_z;
logic [SW-1:0]    th_d [NS];
logic [TW-1:0]    th_c [NS];
// SLIM: th_c == tk[2] in two cycles: th_c == tk[3] a cycle earlier in THS parts, registered, then joined. In the cycle after
// an arrival th_c is new: the parts of its time itself (th_a) count then (th_n)
localparam int THS = 8, THW = (TW + THS - 1) / THS;
logic [THS-1:0]   th_e [NS], th_a;  logic [NS-1:0] th_n;
logic [NS-1:0]    th_f;                  // the held write applies in this cycle
assign th_f = SLIM ? th_z : th_v & th_z;
logic             tl_arr;                // a timed write late at arrival (model cycle of i1)
logic             sl_r;  logic [SIW-1:0] sl_j;  logic sll_r;
assign tl_arr = i1.v && i1.tv && ((SLIM ? i1.xslt : i1.xs < 0) || th_v[i1.ti]);
always_ff @(posedge clk) begin
   for (int j = 0; j < THS; j++) th_a[j] <= THW'(i1.tT >> (j*THW)) == THW'(tk[3] >> (j*THW));
   th_n <= i1.tio;
   for (int i = 0; i < NS; i++) begin
      for (int j = 0; j < THS; j++) th_e[i][j] <= THW'(th_c[i] >> (j*THW)) == THW'(tk[3] >> (j*THW));
      if (i1.tio[i]) begin                       // (i1.tv && i1.ti == i)
         th_v[i] <= !i1.xsle;  th_d[i] <= i1.td;
         th_c[i] <= SLIM ? i1.tT : TW'(i1.xs);  th_z[i] <= SLIM ? i1.xs1 : i1.xs == 1;
      end else if (SLIM) begin                   // th_c holds the write's time; th_z only with th_v
         if (th_z[i]) th_v[i] <= 1'b0;
         th_z[i] <= th_v[i] && (th_n[i] ? &th_a : &th_e[i]);     // (= th_v && th_c == tk[2])
      end else if (th_v[i] && th_z[i]) th_v[i] <= 1'b0;
      else if (th_v[i]) begin th_c[i] <= th_c[i] - 1'b1;  th_z[i] <= th_c[i] == TW'(2); end
   end
   sl_r <= tl_arr;  sl_j <= i1.ti;
   if (sl_r) sll_r <= 1'b1;
   if (rst_i) begin th_v <= '0; th_z <= '0; sl_r <= 1'b0; sll_r <= 1'b0; end
end
logic [NL-1:0]    rs_r, lb_r, lbs_r, lc_r;
// lookup decision (handled a cycle later, in cycle t + 2)
logic             dec_r, lr_r, dF_r, dOk_r, dlate_r;
logic [4:0]       dc_r;
logic             dcge_r;               // dc + 1 >= DK (saturating), registered with dc_r
logic [NBUS-1:0]  ws_r, bv_r;
logic [LWX-1:0]   didx_r;
logic [TAWX-1:0]  tad_r;                // target-table address, formed with didx_r
// TD = 2: the bus bits as of the decision (written since entry and 1: ws_e & bv_e), and the
// decision delayed by one and two cycles (address, then the table read)
logic [NBUS-1:0]  wbv_r;
logic             dF2_r, dF3_r;
logic [BAW-1:0]   dcb_r;
logic [TW-1:0]    dD_r, dt_r;
logic             lk2_r, tmiss2_r;
// emitter descriptors
logic [DQ-1:0]    dv_r;
logic [BAW-1:0]   db_r [DQ];
logic [TW-1:0]    dbase_r [DQ], dend_r [DQ];
logic [SAW-1:0]   dstart_r [DQ];
(* ram_style = "registers" *) logic [KW-1:0] dn_r [DQ];
logic [DQ-1:0]    dst_r;                // ... from the stream
logic             hv_r;                 // the head descriptor is valid
logic [SIDW-1:0]  dsid_r [DQ];
logic [1:0]       dhp_r, dtp_r;
(* keep = "true", dont_touch = "true" *) logic [1:0] dhpE_r, dhpH_r, dhpA_r;   // copies of dhp_r: emit reads, horizon (fanout), schedule address
logic [KW-1:0]    k_r;
logic             kl_r;                 // k is the head's last entry
logic [DQ-1:0]    dn1_r;                // the descriptor has one entry
logic             fin1_r;
logic             emit, efin;           // the emitter emits; ... its head's last entry
logic [SIDW-1:0]  sq_r;
logic [SW-1:0]    ring_r [1<<SIDW][NS];
logic [FQW:0]     cnt_f_r;              // records outstanding
logic             cred_r;

// ===================================================================== sequencer: model cycle tm_r
logic isLook, isFetch, evOk, lrdy, aF, aRep, aLast, aSucc, aSuccD, aSuccA, idleA, bF, bEnt, hand, entr;
logic bEntD, bEntC, bEntA;              // = bEnt, from the copies of hm_r
// Phases A and B decide a cycle ahead: an event in cycle t forbids one in t + 1 (rule
// 18), so the next cycle's decision is formed from this cycle's registers' next values
// assuming no event now, and gated by "no event now". Registered, and replicated.
(* max_fanout = 48 *) logic aF_r, bF_r;
(* keep = "true", dont_touch = "true" *) logic [NS-1:0] bFa_r;   // copies of bF_r, one per slot: counter/accumulator clears
logic aFn, bFn, roomn, lrn, gAn, vHn, dueHn, rdHn, hdH;
logic [1:0] lk_n;
logic condNow;
logic [BAW-1:0] baddr;
logic [1:0] bsrc_n;  logic bstop_n, btm_n;
target_t t_q;
logic [BWW-1:0] b_q;
logic [1:0] bsrc_r;  logic [BAW-1:0] bix_r;  logic bstop_r, btm_r;

function automatic logic [CNTW:0] reps1(input block_t w);
   return (w.reps == 0) ? (CNTW+1)'(1) : {1'b0, w.reps};
endfunction

always_comb begin
   isLook  = (LW > 0) && cd_r.next == NX_LOOKUP;
   isFetch = cd_r.next == NX_FIXED || cd_r.next == NX_LOOP;
   evOk    = !evp_r;
   lrdy    = isLook ? (dec_r && lr_r) : (isFetch ? fw_r : 1'b1);
   aF      = aF_r;                       // = i1.v && run_r && dueA_r && evOk && room_r && gA_r
   aRep    = aF && !last_r;
   aLast   = aF && last_r;
   aSucc   = aLast && lk_r == LK_ENTER;
   aSuccD  = aLast && lkD_r == LK_ENTER; // = aSucc (copies of lk_r)
   aSuccA  = aLast && lkA_r == LK_ENTER;
   idleA   = !run_r || (aLast && lk_r != LK_ENTER);
   bF      = bF_r;                       // = i1.v && idleA && vH_r && dueH_r && rdH_r && evOk && room_r
   bEnt    = bF && !hm_r;
   bEntD   = bF && !hmD_r;  bEntC = bF && !hmC_r;  bEntA = bF && !hmA_r;
   entr    = aRep || aSucc || bEnt;
   hand    = (aRep && nzC_r) || (aSucc && nzS_r) || (bEnt && nzH_r);
   // loop condition of the running block (counters are stable between boundaries; only
   // the check uses this one-stage form, condC_r is formed in two stages below)
   begin
      logic [CNTW:0] c;
      c = (cd_r.lvl_en && (cd_r.lvl % NL) == (cd_r.l_lvl % NL)) ? '0 : {1'b0, cnt_r[cd_r.l_lvl % NL]};
      condNow = (c + 1'b1) < {1'b0, cd_r.l_count};
   end
   // block-table port: the lookup target (two cycles after the decision), else the
   // successor of a fixed or loop link
   if ((LW > 0) && lk2_r) begin
      baddr = t_q.blk;  bsrc_n = 2'd2;  bstop_n = t_q.stop;  btm_n = tmiss2_r;
   end else begin
      baddr = (cd_r.next == NX_FIXED) ? cd_r.fixed_b : (condC_r ? cd_r.l_body : cd_r.l_exit);
      bsrc_n = (run_r && isFetch) ? 2'd1 : 2'd0;
      bstop_n = cd_r.next == NX_LOOP && !condC_r && cd_r.l_exit_stop;  btm_n = 1'b0;
   end
end

logic arr_ok, arrH, arr_q, arr_short;
always_comb begin
   roomn = (nseen_r - fin1_r) < DQ;
   vHn   = arrH || hdV_r;                  // (hdV_r = cq_v[ch_r])
   dueHn = arrH ? i1.dle[2] : cq_due2[ch_r];        // (dx <= KE + 1)
   rdHn  = arrH ? (1 >= CR) : (cq_age[ch_r] + 1 >= CR);
   case (cd_r.next)
      NX_STOP:   lk_n = LK_IDLE;
      NX_FIXED:  lk_n = Sm_r ? LK_MISSB : LK_ENTER;
      NX_LOOKUP: lk_n = (LW == 0) ? LK_IDLE : Stm_r ? LK_MISST : Sstop_r ? LK_IDLE : Sm_r ? LK_MISSB : LK_ENTER;
      default:   lk_n = Sstop_r ? LK_IDLE : Sm_r ? LK_MISSB : LK_ENTER;
   endcase
   // (aF_r and bF_r are reset with rst_i, which covers rst: no rst term in aFn, bFn.)
   // The head's readiness: vHn && dueHn && rdHn is hdH: an arrival into the head slot (arrH)
   // is never ready (its word is read CR >= 4 cycles later), and when the queue holds a
   // command (hdV_r) the arrival does not go to the head slot.
   // hdH_r = hdV_r && cq_dr[chB_r], selected a cycle ahead as hdV_r is.
   hdH = hdH_r;
   // a stream block is entered only with its header (hrdy_r). Sstr_r keeps the last successor fetched: a
   // block that ends in a stop has none (without this term one entered from a stream's own fetch waited for a header)
   hblk = STREAM && !hrdy_r && (last_r ? Sstr_r && cd_r.next != NX_STOP : cx_r.st);
   aFn  = !aF_r && !bF_r && run_r && rAle1_r && roomn && gAn && !hblk;
   dryn = STREAM && !aF_r && !bF_r && run_r && rAle1_r && roomn && gAn && hblk;
   bFn = !aF_r && !bF_r && roomn && hdH && (!run_r || (rAle1_r && last_r && gAn && lk_n != LK_ENTER));
end

always_comb begin
   arr_ok = i1.v && i1.cv && cq_room_r;   // (cq_room_r = cqn_r < CMDQ)
   arrH   = arr_ok && ctl_r == ch_r;              // into the head slot (queue empty)
   arr_q  = arr_ok && i1.dle[1] && !i1.dle[0];      // (dx == KE)
   arr_short = i1.v && i1.cv && i1.dlc;              // (dx < CNOTICE)
end

// queued records of model cycle t (commands due now, x = 0, and not started; an arrival
// due now): their flags registered in cycle t + 1, counted in cycle t + 2
(* keep = "true", dont_touch = "true" *) logic [CMDQ-1:0] qzb_r;   // copy of qz_r for the qb select
// copy of qz_r for the qT select: qT reaches only the trace output tr_q_sched, which the AXI
// wrapper leaves open, so synthesis removes it (unloaded) and it is not dont_touch
(* keep = "true" *) logic [CMDQ-1:0] qzT_r;
logic [CMDQ-1:0] qz_r;  logic qa_r;  logic [BAW-1:0] qab_r;  logic [TW-1:0] qaT_r, qtm_r;
logic [QNW-1:0] qn;  logic [BAW-1:0] qb;  logic [TW-1:0] qT;
logic [QIW-1:0] qsi;
logic [CMDQ-1:0] qst;                       // the first queued command due now (one-hot)
logic sh_r;  logic [BAW-1:0] sh_b;          // a short-notice arrival (merged a stage later)
always_ff @(posedge clk) begin
   for (int i = 0; i < CMDQ; i++) begin
      qz_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);
      qzb_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);
      qzT_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);
   end
   sh_r <= arr_short;  sh_b <= i1.cb;
   qa_r <= arr_q;  qab_r <= i1.cb;  qaT_r <= i1.ct;  qtm_r <= tm_r;
   if (rst_i) begin qz_r <= '0; qzb_r <= '0; qzT_r <= '0; qa_r <= 1'b0; sh_r <= 1'b0; end
end
always_comb begin
   qn = '0; qb = '0; qT = '0;
   // The queued block is the first in arrival (queue) order. Commands are in time order, so
   // the ones due now (one time) are a run of consecutive slots in ring order; its first is
   // the slot whose predecessor is not in it. All CMDQ in it: the queue is full and none was
   // started, so the first is the head (hdB_r = cq_b[ch_r]). (Before: the lowest slot index,
   // wrong when the run wraps from slot CMDQ - 1 to 0.) The times are all t + kE: qT from
   // any of them.
   qst = qzb_r & ~{qzb_r[CMDQ-2:0], qzb_r[CMDQ-1]};
   qsi = '0;
   for (int i = 0; i < CMDQ; i++) if (qst[i]) begin qsi = qsi | QIW'(i);  if (!SLIM) qb = qb | cq_b[i]; end
   if (SLIM && |qst) qb = cq_bm[qsi];
   if (&qzb_r) qb = hdB_r;
   for (int i = CMDQ - 1; i >= 0; i--)
      begin if (qz_r[i]) qn = qn + 1'b1; if (qzT_r[i]) qT = cq_T[i]; end
   // an arrival due now is the queued block only if no command is (qn = 0 before it, from
   // each select's own copy: no path from the count)
   if (qa_r) begin if (!(|qzb_r)) qb = qab_r; if (!(|qzT_r)) qT = qaT_r; qn = qn + 1'b1; end
end
logic q2_v;  logic [QNW-1:0] q2_n;  logic [BAW-1:0] q2_b;  logic [TW-1:0] q2_T, q2_t;
always_ff @(posedge clk) begin
   q2_v <= qn != 0;  q2_n <= qn;  q2_b <= qb;  q2_T <= qT;  q2_t <= qtm_r;
   if (rst_i) q2_v <= 1'b0;
end

assign Thd  = SLIM ? cq_Tm[chX_r]  : cq_T[chT_r];
assign Thd1 = SLIM ? cq_Tm[chT1_r] : cq_T[chT1_r];
always_ff @(posedge clk) if (SLIM && arr_ok) begin cq_Tm[ctl_r] <= i1.ct;  cq_bm[ctl_r] <= i1.cb; end
assign Bhd  = SLIM ? cq_bm[chX_r]  : cq_b[chT_r];
assign Bhd1 = SLIM ? cq_bm[chT1_r] : cq_b[chT1_r];
// SLIM: the copies of the head index that only split a fanout are not used where they would cost another LUT RAM
wire [QIW-1:0] chWs = SLIM ? chX_r : chW_r;
wire [1:0]     dhpHs = SLIM ? dhpE_r : dhpH_r;

always_ff @(posedge clk) begin
   logic [CMDQ-1:0] due_n, z_n, rd_n;
   block_t wq;  sx_t wx;  logic hmn;
   logic [QIW-1:0] h1;
   // ---- command queue
   for (int i = 0; i < CMDQ; i++) begin
      due_n[i] = cq_due2[i];  z_n[i] = cq_z2[i];  rd_n[i] = cq_age[i] + 1 >= CR;
      // x <= 2: hi < 0, or hi = 0 and lo <= 2; x = 2: hi = 0 and lo = 2
      cq_due2[i] <= cq_hi[i][XHW-1] || (cq_hz[i] && cq_lo[i] <= 2);  cq_z2[i] <= cq_hz[i] && cq_lo[i] == 2;
      // x <= 3 now: cq_due2 of the next cycle; cq_dr: cq_due2 && age + 1 >= CR of the next cycle
      cq_due3[i] <= cq_hi[i][XHW-1] || (cq_hz[i] && cq_lo[i] <= 3);
      cq_dr[i] <= cq_due3[i] && ((cq_age[i] == 4'hf) ? 5'd16 : 5'(cq_age[i]) + 5'd2) >= CR;
      cq_lo[i]  <= cq_lo[i] - 1'b1;  cq_lz[i] <= cq_lo[i] == 1;
      cq_hm[i] <= cq_hd[i] - 1'b1;
      cq_dz[i] <= cq_hd[i] == 0;  cq_deq[i] <= cq_hd[i] == XHB;
      cq_dgt[i] <= cq_hd[i] > XHB;  cq_dlt[i] <= cq_hd[i] < -XHB;
      if (SLIM) begin
         // x = T - KE - t reaches 2 in the next cycle: T = t_now + KE + 2; then x <= 2 stays
         cq_e3[i] <= cq_T[i] == tk[4];  cq_due3[i] <= cq_due3[i] || cq_T[i] == tk[4];
         cq_due2[i] <= cq_due3[i];  cq_z2[i] <= cq_e3[i];
         if (!cq_due[i]) cq_vl[i] <= '0;
         else if (tk[0][RW-3] != tkb_r && cq_vl[i] != 2'd3) cq_vl[i] <= cq_vl[i] + 1'b1;
      end
      if (cq_lz[i]) begin
         cq_hi[i] <= cq_hd[i];  cq_hd[i] <= cq_hm[i];
         cq_hz[i] <= cq_dz[i];  cq_heq[i] <= cq_deq[i];
         cq_hgt[i] <= cq_dgt[i];  cq_hlt[i] <= cq_dlt[i];
      end
      cq_due[i] <= due_n[i];
      cq_z[i]   <= z_n[i];
      cq_age[i] <= (cq_age[i] == 4'hf) ? cq_age[i] : cq_age[i] + 1'b1;
      cq_rd[i]  <= rd_n[i];
   end
   tkb_r <= tk[0][RW-3];
   if (bF) cq_v[ch_r] <= 1'b0;
   for (int i = 0; i < CMDQ; i++)
      if (cvA_r[i] && roomA_r[i] && ctl_oh_r[i]) begin     // (= arr_ok && ctl_r == i)
         cq_v[i] <= 1'b1;  cq_T[i] <= i1.ct;  cq_b[i] <= i1.cb;
         cq_lo[i] <= i1.x1[XLW-1:0];  cq_lz[i] <= i1.x1[XLW-1:0] == 0;
         cq_hi[i] <= i1.x1[XTW-1:XLW];  cq_hd[i] <= i1.xh[XTW-1:XLW];  cq_hm[i] <= i1.xm[XTW-1:XLW];
         cq_hz[i] <= i1.x1[XTW-1:XLW] == 0;  cq_heq[i] <= $signed(i1.x1[XTW-1:XLW]) == XHB;
         cq_hgt[i] <= $signed(i1.x1[XTW-1:XLW]) > XHB;  cq_hlt[i] <= $signed(i1.x1[XTW-1:XLW]) < -XHB;
         cq_dz[i] <= i1.xh[XTW-1:XLW] == 0;  cq_deq[i] <= $signed(i1.xh[XTW-1:XLW]) == XHB;
         cq_dgt[i] <= $signed(i1.xh[XTW-1:XLW]) > XHB;  cq_dlt[i] <= $signed(i1.xh[XTW-1:XLW]) < -XHB;
         cq_due[i] <= i1.dle[2];  cq_z[i] <= i1.dle[2] && !i1.dle[1];     // dx <= KE + 1, = KE + 1
         cq_due2[i] <= i1.dle[3];  cq_z2[i] <= i1.dle[3] && !i1.dle[2];   // dx <= KE + 2, = KE + 2
         cq_due3[i] <= i1.dle[3] || (SLIM && i1.de3);  cq_e3[i] <= i1.de3;  cq_vl[i] <= {2{i1.xvl}};  cq_dr[i] <= 1'b0;                       // (not ready for CR - 1 cycles)
         cq_age[i] <= 4'd1;  cq_rd[i] <= 1 >= CR;
         cq_m[i] <= i1.cm;
      end
   // the head's valid, time and block for the next cycle: slot ch_r + bF after this cycle's
   // writes (a pop clears ch_r, not ch_r + 1; an arrival into it is bypassed)
   // (slot ch_r + bF: both candidates read with registered indexes, bF selects last)
   begin
      logic an;  logic [CMDQ-1:0] rn;
      an = i1.v && i1.cv && cq_roomH_r && (bF ? ctl_r == chT1_r : ctl_r == chT_r);   // (arr_ok && ...)
      hdV_r <= an || (bF ? cq_v[chT1_r] : cq_v[chT_r]);
      for (int i = 0; i < CMDQ; i++) rn[i] = cq_v[i] && cq_due3[i] && ((cq_age[i] == 4'hf) ? 5'd16 : 5'(cq_age[i]) + 5'd2) >= CR;
      hdH_r <= !an && (bF ? rn[chT1_r] : rn[chT_r]);
      hdT_r <= an ? i1.ct : (bF ? Thd1 : Thd);
      hdB_r <= an ? i1.cb : (bF ? Bhd1 : Bhd);
   end
   ctl_oh_r <= arr_ok ? {ctl_oh_r[CMDQ-2:0], ctl_oh_r[CMDQ-1]} : ctl_oh_r;
   begin
      logic [QNW-1:0] qn1;
      qn1 = cqn_r + arr_ok - bF;
      cq_room_r <= qn1 < CMDQ;  cq_roomH_r <= qn1 < CMDQ;
      roomA_r <= {CMDQ{qn1 < CMDQ}};
   end
   ch_r  <= ch_r + bF;  chB_r <= chB_r + bF;  chW_r <= chW_r + bF;  chX_r <= chX_r + bF;  chT_r <= chT_r + bF;  chT1_r <= chT1_r + bF;
   ctl_r <= ctl_r + arr_ok;
   cqn_r <= cqn_r + arr_ok - bF;
   if (i1.v && i1.cv && !arr_ok) lost_r <= 1'b1;
   // block word of an arrival: read now, stored next cycle
   // (read with the input register, from the port: i1.cb = cmd_blk a cycle ago; bqC is
   //  then the RAM's output register, so the word leaves a register, not the RAM array)
   // RDLATE: read a cycle later (a write in the command's cycle is then in the RAM: no bypass)
   bq0 <= bmemC[RDLATE ? i1.cb : cmd_blk];  bqC <= bq0;
   cwe_v <= arr_ok;  cwe_slot <= ctl_r;
   cw_v <= RDLATE ? cwe_v : arr_ok;  cw_slot <= RDLATE ? cwe_slot : ctl_r;
   // a write of the same block on the read's edge: the written word, as when the read was
   // a cycle later (a RAM gives no defined word for the collision)
   bwy1 <= bt_we && bt_addr == cmd_blk;  bwd1 <= bt_data;  bwy2 <= bwy1;  bwd2 <= bwd1;
   // With CNOTICE - KE >= 5 (WLATE) the queue's word store wst is written from wq_r, a
   // cycle later, with the word's flags: the bypass then selects into wq_r, a register
   // beside the RAM, not in front of wst. With 4 (the least allowed) wst is written from
   // the select in the cycle after the RAM's output register, as before.
   begin
      logic [BWW-1:0] ww;
      ww = (!RDLATE && bwy2) ? bwd2 : bqC;
      wq = block_t'(ww[BW0-1:0]);  wx = STREAM ? sx_t'(ww[BWW-1 -: 6]) : '0;
      if (STREAM && cw_v) wstx[cw_slot] <= wx;
   end
   if (!WLATE && cw_v) begin wst[cw_slot] <= wq;  wlm_r[cw_slot] <= $signed({2'b0, wq.len}) - 4; end
   wq_r <= wq;  cw2_v <= cw_v;  cw2_slot <= cw_slot;
   // With CNOTICE - KE >= 6 (WLM3) wlm_r is written a cycle after wst, from the register wlq_r
   // (the subtract no longer ends at the LUT RAM's data input). It is read for c_cmd_r two
   // cycles before the head can start, CR cycles after its arrival: written by arrival + 3.
   wlq_r <= $signed({2'b0, wq_r.len}) - 4;  cw3_v <= cw2_v;  cw3_slot <= cw2_slot;
   if (WLM3 && cw3_v) wlm_r[cw3_slot] <= wlq_r;
   if (cw2_v) begin
      if (WLATE) wst[cw2_slot] <= wq_r;
      if (WLATE && !WLM3) wlm_r[cw2_slot] <= $signed({2'b0, wq_r.len}) - 4;
      wl_r[cw2_slot] <= reps1(wq_r) <= 1;  wz_r[cw2_slot] <= wq_r.n != 0;  wr_r[cw2_slot] <= reps1(wq_r) - 1'b1;
   end
   // satx(x) from the parts: below RMIN iff hi < -XHB; above RMAX iff hi > XHB, or hi = XHB
   // and lo > 0; else x fits in RW bits
   for (int i = 0; i < CMDQ; i++)
      cs_r[i] <= cq_hlt[i] ? RMIN : (cq_hgt[i] || (cq_heq[i] && !cq_lz[i])) ? RMAX
                 : $signed({cq_hi[i][RW-XLW-1:0], cq_lo[i]});
   // the head's flags for the next cycle (from the head now: after a pop they are not
   // used in the next cycle)
   vH_r   <= vHn;
   dueH_r <= dueHn;
   zH_r   <= arrH ? (i1.dle[2] && !i1.dle[1]) : z_n[ch_r];   // (dx == KE + 1)
   rdH_r  <= rdHn;
   aF_r   <= aFn;
   bF_r   <= bFn;
   bFa_r  <= {NS{bFn}};
   // the head's word (lags a pop by one cycle, as above)
   hmn = cq_m[chWs] || (STREAM && wstx[chWs].st);        // a start command cannot begin with a stream block
   hWx_r <= STREAM ? wstx[chWs] : '0;
   hW_r <= wst[chWs];  hb_r <= SLIM ? Bhd : cq_b[chW_r];  hT_r <= SLIM ? Thd : cq_T[chW_r];
   lastH_r <= wl_r[chWs];  nzH_r <= wz_r[chWs];  hm_r <= hmn;  hmD_r <= hmn;  hmC_r <= hmn;  hmA_r <= hmn;  remH_r <= wr_r[chWs];
   // its end count and end time, two stages (head and head + 1, chosen by the pop)
   h1 = SLIM ? chT1_r : chX_r + 1'b1;
   // (x two cycles ago: the word and x of a slot are used at least 4 cycles after arrival)
   // SLIM: x of two cycles ago from the time itself; only a start uses it, so x <= 0, and the
   // difference is exact down to -2^(RW-1); a head later than that has cq_vl = 3 (xv_r)
   xs_r[0] <= SLIM ? RW'(Thd[RW-1:0] - tk[0][RW-1:0]) : cs_r[chX_r];
   xv_r <= {cq_vl[chT1_r] == 2'd3, cq_vl[chX_r] == 2'd3};
   hl_r[0] <= wst[chX_r].len;  hT2_r[0] <= SLIM ? Thd : cq_T[chX_r];  hm4_r[0] <= wlm_r[chX_r];
   xs_r[1] <= SLIM ? RW'(Thd1[RW-1:0] - tk[0][RW-1:0]) : cs_r[h1];
   hl_r[1] <= wst[h1].len;    hT2_r[1] <= SLIM ? Thd1 : cq_T[h1];     hm4_r[1] <= wlm_r[h1];
   pop_r <= bF;
   c_cmd_r <= ((SLIM && xv_r[pop_r]) ? $signed({3'b101, xs_r[pop_r][RW-4:0]}) : xs_r[pop_r]) + hm4_r[pop_r];   // (= xs - 4 + len)
   D_cmd_r <= hT2_r[pop_r] + TW'(hl_r[pop_r]);
   if (rst_i) begin cq_v <= '0; ch_r <= '0; chB_r <= '0; chW_r <= '0; chX_r <= '0; chT_r <= '0; chT1_r <= QIW'(1); roomA_r <= '1;
                    hdV_r <= 1'b0; hdH_r <= 1'b0; ctl_oh_r <= CMDQ'(1); cq_room_r <= 1'b1; cq_roomH_r <= 1'b1; ctl_r <= '0; cqn_r <= '0; lost_r <= 1'b0; cw_v <= 1'b0; cwe_v <= 1'b0; cw2_v <= 1'b0; cw3_v <= 1'b0;
                    vH_r <= 1'b0; pop_r <= 1'b0; aF_r <= 1'b0; bF_r <= 1'b0; bFa_r <= '0; end
end

// ---- running iteration, counters, slots
// SLIM: flags of the three candidates for rA (repeat, successor, command): low part 0, high
// part 0, value <= 1, low part <= 2
(* keep = "true" *) logic [2:0] cz_l, cz_h, cz_1, cz_2;
always_comb begin
   logic signed [RW-1:0] c [3];
   c[0] = c_rep_r;  c[1] = c_succ_r;  c[2] = c_cmd_r;
   for (int k = 0; k < 3; k++) begin
      cz_l[k] = c[k][RL-1:0] == 0;  cz_h[k] = c[k][RW-1:RL] == 0;  cz_2[k] = c[k][RL-1:0] <= RL'(2);
      cz_1[k] = c[k][RW-1] || (cz_h[k] && c[k][RL-1:0] <= RL'(1));
   end
end
always_ff @(posedge clk) begin
   logic [LIW-1:0] li, ll;
   block_t bq_w;
   bq_w = block_t'(b_q[BW0-1:0]);
   li = LIW'(cd_r.lvl % NL);  ll = LIW'(cd_r.l_lvl % NL);
   // defaults: the iteration's end comes a cycle closer
   // (saturated, top bits 10: rA below -2^(RW-2), holds)
   if (!(rAh_r[RW-RL-1] && !rAh_r[RW-RL-2])) begin
      rAl_r <= rAl_r - 1'b1;  rAlz_r <= rAl_r == RL'(1);  rAl2_r <= rAl_r >= RL'(1) && rAl_r <= RL'(3);
      if (rAlz_r) begin rAh_r <= rAhd_r;  rAhd_r <= rAhd_r - 1'b1;  rAhz_r <= rAhd_r == 0; end
   end
   rAle1_r <= rAh_r[RW-RL-1] || (rAhz_r && rAl2_r);   // = rA_le(2) (saturated: rA <= 1 already)
   dueA_r <= rA_le(1);
   zA_r   <= rA_eq(1);
   wc_r   <= (wc_r == 3'd7) ? wc_r : wc_r + 1'b1;
   fw_r   <= ((wc_r == 3'd7) ? 3'd7 : wc_r + 1'b1) >= L_MIN;
   fwn_r  <= ((wc_r >= 3'd6) ? 3'd7 : wc_r + 3'd2) >= L_MIN;
   evp_r  <= aF || bF;
   ent_r  <= entr;
   push_r <= hand;
   // candidates for the next cycle
   c_rep_r  <= rA_r - 2 + $signed({4'b0, cd_r.len});
   c_succ_r <= rA_r - 2 + $signed({4'b0, Slen_r});
   D_rep_r  <= D_r + TW'(cd_r.len);
   begin : dsucc
      logic [LENW:0] sl;
      sl = {1'b0, D_r[LENW-1:0]} + {1'b0, SlenD_r};
      D_succ_r <= {sl[LENW] ? DhP_r : D_r[TW-1:LENW], sl[LENW-1:0]};
   end
   DhP_r <= D_r[TW-1:LENW] + 1'b1;
   lastR_r  <= rem_r <= 1;
   lastS_r  <= reps1(S_r) <= 1;
   remS_r   <= reps1(S_r) - 1'b1;
   nzS_r    <= (STREAM && Sstr_r) ? hh_nz : S_r.n != 0;
   for (int j = 0; j < NL; j++) begin
      condL_r[j] <= SLIM ? (j == 0) && ({1'b0, cnt_r[cd_r.l_lvl % NL]} + 1'b1) < {1'b0, cd_r.l_count}   // level first, one compare
                         : ({1'b0, cnt_r[j]} + 1'b1) < {1'b0, cd_r.l_count};
      condO_r[j] <= SLIM ? j == 0 : (cd_r.l_lvl % NL) == j;
   end
   condZ_r  <= cd_r.lvl_en && (cd_r.lvl % NL) == (cd_r.l_lvl % NL);
   cond1_r  <= cd_r.l_count > 1;
   condC_r  <= condZ_r ? cond1_r : |(condO_r & condL_r);
   lk_r <= lk_n;  lkD_r <= lk_n;  lkA_r <= lk_n;
   for (int j = 0; j < NL; j++) begin
      rs_r[j]  <= cd_r.lvl_en && li == j;
      lb_r[j]  <= cd_r.next == NX_LOOP && condC_r && ll == j;
      lbs_r[j] <= cd_r.lvl_en && li == j;
      lc_r[j]  <= (cd_r.lvl_en && li == j) || (cd_r.next == NX_LOOP && !condC_r && ll == j);
      cnt1_r[j] <= cnt_r[j] + 1'b1;
   end
   for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) accS_r[i][j] <= acc_r[i][j] + step_r[i][j];
   // entering
   // three load groups, each with its own copy of the successor select (same priority:
   // a command entry over a successor over a repeat)
   if (aRep)   begin base_r <= D_r;  D_r <= D_rep_r;  end
   if (aSuccD) begin base_r <= D_r;  D_r <= D_succ_r; end
   if (bEntD)  begin base_r <= hT_r; D_r <= D_cmd_r;  end
   if (aSucc)  begin cb_r <= Si_r;  cd_r <= S_r;  nzC_r <= nzS_r; end
   if (bEntC)  begin cb_r <= hb_r;  cd_r <= hW_r; nzC_r <= nzH_r; end
   // a running stream block's next iteration: the next header's length and pulses
   if (STREAM && cx_r.st && !aSucc && !bEntC) begin cd_r.len <= hh_len;  nzC_r <= hh_nz; end
   if (aRep || aSuccA || bEntA) begin : ld_a
      logic signed [RW-1:0] c;
      c = bEntA ? c_cmd_r : aSuccA ? c_succ_r : c_rep_r;
      rAl_r <= c[RL-1:0];  rAlz_r <= c[RL-1:0] == 0;  rAl2_r <= c[RL-1:0] <= RL'(2);
      rAh_r <= c[RW-1:RL];  rAhd_r <= c[RW-1:RL] - 1'b1;  rAhz_r <= c[RW-1:RL] == 0;
      if (SLIM) begin
         // each candidate's flags from its own register, then the select: the decision (aF, bF)
         // passes only the last LUT, not the select and the compare behind it
         rAlz_r  <= bEntA ? cz_l[2] : aSuccA ? cz_l[1] : cz_l[0];
         rAhz_r  <= bEntA ? cz_h[2] : aSuccA ? cz_h[1] : cz_h[0];
         rAle1_r <= bEntA ? cz_1[2] : aSuccA ? cz_1[1] : cz_1[0];
         rAl2_r  <= bEntA ? cz_2[2] : aSuccA ? cz_2[1] : cz_2[0];
      end else
      rAle1_r <= c <= 1;
      wc_r <= 3'd1;  fw_r <= 1 >= L_MIN;  fwn_r <= 2 >= L_MIN;
      rem_r  <= bEntA ? remH_r : aSuccA ? remS_r : rem_r - 1'b1;
      last_r <= bEntA ? lastH_r : aSuccA ? lastS_r : lastR_r;
   end
   run_r <= bEnt || (run_r && !(aLast && !aSucc));
   runH_r <= bEnt || (runH_r && !(aLast && !aSucc));
   // loop counters and accumulators
   for (int j = 0; j < NL; j++) begin
      if (bFa_r[0]) cnt_r[j] <= '0;
      else if (aRep && rs_r[j]) cnt_r[j] <= cnt1_r[j];
      else if (aLast && lb_r[j]) cnt_r[j] <= lbs_r[j] ? CNTW'(1) : cnt1_r[j];
      else if (aLast && lc_r[j]) cnt_r[j] <= '0;
      // the same rules for the DSP accumulators (a repeat adds the step, also at last)
      acz_r[j] <= bFa_r[0] || (aLast && lc_r[j] && !lb_r[j]);
      acl_r[j] <= last_r && lbs_r[j];
      ace_r[j] <= (aRep && rs_r[j]) || (aLast && lb_r[j]);
      for (int i = 0; i < NS; i++) begin
         if (SLIM) acc_r[i][j] <= '0;             // (acd)
         else
         if (bFa_r[i]) acc_r[i][j] <= '0;
         else if (aRep && rs_r[j]) acc_r[i][j] <= accS_r[i][j];
         else if (aLast && lb_r[j]) acc_r[i][j] <= lbs_r[j] ? step_r[i][j] : accS_r[i][j];
         else if (aLast && lc_r[j]) acc_r[i][j] <= '0;
      end
   end
   // SLIM: the same writes a cycle later (the accumulators are a cycle later too), chosen in flip-flops: the
   // enables reach the bases without logic (th_d is still the applied value: nothing arrived in between)
   for (int i = 0; i < NS; i++) if (SLIM) begin
      sbT_r[i] <= i1.tio[i] && i1.xsle;  sbH_r[i] <= !i1.tio[i] && th_f[i];
      sbE_r[i] <= i1.swe[i] || (i1.tio[i] ? i1.xsle : th_f[i]);
      if (sbE_r[i]) sbase_r[i] <= sbT_r[i] ? i2.td : sbH_r[i] ? th_d[i] : i2.swd[i*SW +: SW];
   end else begin
      if (i1.swe[i]) sbase_r[i] <= i1.swd[i*SW +: SW];
      // timed writes (after the untimed ones): a new one applies now if due or late, or is
      // held (replacing a held one); a held one applies when its count runs out
      if (i1.tio[i]) begin
         if (i1.xsle) sbase_r[i] <= i1.td;       // (i1.xs <= 0)
      end else if (th_f[i]) sbase_r[i] <= th_d[i];
   end
   // iterations outstanding (handed, minus finished two cycles or more ago)
   nseen_r <= nseen_r + hand - fin1_r;
   room_r  <= roomn;
   // successor / target word
   b_q <= bmem[baddr];  bsrc_r <= bsrc_n;  bix_r <= baddr;  bstop_r <= bstop_n;  btm_r <= btm_n;
   if (STREAM ? (bsrc_r != 2'd0 || Sstr_r) : bsrc_r != 2'd0) begin
      if (STREAM && slS_r) SlenB_r  <= '0; else SlenB_r  <= bq_w.len;
      if (STREAM && slD_r) SlenDB_r <= '0; else SlenDB_r <= bq_w.len;
      SlenH_r  <= (STREAM && slS_r) ? hh_len : '0;           // a stream block's length: its next header's
      SlenDH_r <= (STREAM && slD_r) ? hh_len : '0;
   end
   slS_r <= STREAM && !(bsrc_n != 2'd0 && !strm_n);  slD_r <= STREAM && !(bsrc_n != 2'd0 && !strm_n);
   if (bsrc_r != 2'd0) begin
      S_r <= bq_w;  Si_r <= bix_r;  Sm_r <= {1'b0, bix_r} >= nb_r;  Sstop_r <= bstop_r;  Stm_r <= btm_r;
   end
   if (rst_i) begin
      run_r <= 1'b0;  runH_r <= 1'b0;  evp_r <= 1'b0;  ent_r <= 1'b0;  push_r <= 1'b0;  nseen_r <= '0;  room_r <= 1'b1;
      bsrc_r <= '0;  last_r <= 1'b1;  rAl_r <= '0;  rAlz_r <= 1'b1;  rAl2_r <= 1'b1;  rAh_r <= '0;  rAhd_r <= '1;  rAhz_r <= 1'b1;
      rAle1_r <= 1'b1;  dueA_r <= 1'b0;  zA_r <= 1'b0;  wc_r <= '0;  fw_r <= 1'b0;  fwn_r <= 1'b0;
      lk_r <= LK_IDLE;  lkD_r <= LK_IDLE;  lkA_r <= LK_IDLE;  condC_r <= 1'b0;  rs_r <= '0;  lb_r <= '0;  lbs_r <= '0;  lc_r <= '0;
      for (int j = 0; j < NL; j++) cnt_r[j] <= '0;
      // the accumulators have no reset: they are read only while running (accS_r under aRep
      // or aLast; sa_r/sb_r into the ring at a hand-over), and a run starts only with a block
      // entry (bF), which clears every accumulator (bFa_r). Before that their value is unused.
      for (int i = 0; i < NS; i++) sbase_r[i] <= '0;
      sbE_r <= '0;  sbT_r <= '0;  sbH_r <= '0;
      // pragma translate_off
      for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++)
         if (acc_poison == 1) acc_r[i][j] <= 'x;
         else if (acc_poison == 2) acc_r[i][j] <= SW'({$random(acc_seed), $random(acc_seed)});
      // pragma translate_on
   end
end

// ---- phase D, one cycle later (cycle t + 2 for model cycle t), from the state after
// phases A and B of cycle t and the bus as of cycle t; its record and the target-table
// read a cycle after that
logic dF, dOk; logic [LWX-1:0] didx; logic [NBUS-1:0] ws_e, bv_e; logic dec_e;
always_comb begin
   ws_e = ent_r ? i2.bwe : (ws_r | i2.bwe);
   for (int j = 0; j < NBUS; j++) bv_e[j] = i2.bwe[j] ? i2.bwd[j] : bv_r[j];
   dec_e = ent_r ? 1'b0 : dec_r;
   dF = i2.v && (LW > 0) && run_r && cd_r.next == NX_LOOKUP && last_r && !dec_e && rA_le(DK - 1);
   lrn = !dF && !dF_r && (((dc_r == 5'h1f) ? dc_r : dc_r + 1'b1) >= DK);
   // phase A's readiness for the next cycle (cd, last unchanged without an entry). With
   // dec_e there is no decision now (dF needs !dec_e), so dec_e && lrn = dec_e && !dF_r &&
   // dcge_r: no path from dF; the counts' compares are registered (dcge_r, fwn_r).
   gAn = !last_r || (isLook ? (dec_e && !dF_r && dcge_r) : (isFetch ? fwn_r : 1'b1));
   dOk = 1'b1;  didx = '0;
   for (int j = 0; j < LWX; j++)
      if (j < cd_r.nbits) begin
         logic [BIW-1:0] b;
         b = cd_r.bits[j*BIW +: BIW];
         if (ws_e[b]) didx[j] = bv_e[b]; else dOk = 1'b0;
      end
end
// TD = 2: the index from wbv_r (the bits as of the decision) in the cycle after it
logic [LWX-1:0] didxB;
always_comb begin
   didxB = '0;
   for (int j = 0; j < LWX; j++)
      if (j < cd_r.nbits) didxB[j] = wbv_r[cd_r.bits[j*BIW +: BIW]];
end
always_ff @(posedge clk) begin
   ws_r <= ws_e;  bv_r <= bv_e;  wbv_r <= ws_e & bv_e;
   dec_r <= dec_e || dF;
   dF_r <= dF;  dOk_r <= dOk;  dlate_r <= !rA_eq(DK - 1);  dcb_r <= cb_r;  dD_r <= D_r;  dt_r <= tm_r - 1'b1;
   dF2_r <= dF_r;  dF3_r <= dF2_r;
   // cd_r is unchanged from the decision until the entry it leads to, at least DK - 1 cycles
   // later (the boundary waits for dc >= DK); no repeat follows a decision (it needs last_r)
   if (TD == 0) begin
      if (dF) begin didx_r <= didx;  tad_r <= TAWX'(cd_r.tbase + didx); end
   end else begin
      if (dF_r) didx_r <= didxB;                          // (= didx of the decision cycle)
      if (dF2_r) tad_r <= TAWX'(cd_r.tbase + didx_r);
   end
   // cycles since the decision (as A sees them): 3 in the cycle after dF_r
   begin
      logic [4:0] dn;
      dn = dF_r ? 5'd3 : ((dc_r == 5'h1f) ? dc_r : dc_r + 1'b1);
      dc_r <= dn;
      dcge_r <= ((dn == 5'h1f) ? dn : dn + 1'b1) >= DK;
   end
   lr_r <= lrn;
   gA_r <= gAn;
   // target read (the cycle after the decision), then its block word (bsrc 2)
   t_q <= target_t'(tmem[tad_r]);
   lk2_r <= (TD == 0) ? dF_r : dF3_r;  tmiss2_r <= {1'b0, didx_r} >= cd_r.tlen;
   if (rst_i) begin dec_r <= 1'b0; dc_r <= '0; dcge_r <= 1'b0; lr_r <= 1'b0; gA_r <= 1'b0; dF_r <= 1'b0; dF2_r <= 1'b0; dF3_r <= 1'b0;
                    lk2_r <= 1'b0; ws_r <= '0; bv_r <= '0; wbv_r <= '0; end
end

// ---- slot snapshot of the iteration handed over in the previous cycle: base after the
// writes of its entry cycle + every level's accumulated steps
logic sp1_v, sp2_v, sp3_v, spw_v; logic [SIDW-1:0] sp1_id, sp2_id, sp3_id, spw_id;
logic [SW-1:0] sa_r [NS], sb_r [NS], ss_r [NS];
// SLIM: one cycle more (the accumulators are a cycle later): the ring is written in the last cycle before
// the first read of the iteration's row can be
logic sp3d_v;  logic [SIDW-1:0] sp3d_id;
assign spw_v = SLIM ? sp3d_v : sp3_v;  assign spw_id = SLIM ? sp3d_id : sp3_id;
always_ff @(posedge clk) begin
   sp1_v <= hand;  sp1_id <= sq_r;  sq_r <= sq_r + hand;
   for (int i = 0; i < NS; i++) begin
      logic [SW-1:0] b;
      b = '0;
      for (int j = 1; j < NL; j++) b = b + (SLIM ? acd[i][j] : acc_r[i][j]);
      if (SLIM && NL <= 3) begin sa_r[i] <= sbase_r[i];  sb_r[i] <= b + acd[i][0]; end   // one three-input adder
      else if (SLIM) begin sa_r[i] <= sbase_r[i] + acd[i][0];  sb_r[i] <= b; end
      else begin sa_r[i] <= sbase_r[i] + acc_r[i][0];  sb_r[i] <= b; end
   end
   sp2_v <= sp1_v;  sp2_id <= sp1_id;
   for (int i = 0; i < NS; i++) ss_r[i] <= sa_r[i] + sb_r[i];
   sp3_v <= sp2_v;  sp3_id <= sp2_id;
   sp3d_v <= sp3_v;  sp3d_id <= sp3_id;
   if (spw_v) for (int i = 0; i < NS; i++) ring_r[spw_id][i] <= ss_r[i];
   if (rst_i) begin sp1_v <= 1'b0; sp2_v <= 1'b0; sp3_v <= 1'b0; sp3d_v <= 1'b0; sq_r <= '0; end
end

// ===================================================================== emitter
// Descriptors are queued from registers a cycle after the hand-over (the model's avail
// = entry + 2). The head emits entry k when fewer than FIFO records are outstanding.
logic [SAW:0] ea;
logic start_p, drop_p;
always_comb begin
   emit = i1.v && cred_r && (STREAM ? hvT_r || (hvS_r && rec_v) : hv_r);
   popR_s = STREAM && emit && hvS_r;
   ea   = (STREAM && hvS_r) ? er_r[SAW:0] : {1'b0, dstart_r[dhpA_r]} + k_r[SAW:0];
   efin = emit && kl_r;
end

typedef struct packed {
   logic v; logic mE; logic st, w; logic [TW-1:0] t; logic [BAW-1:0] b; logic [SAW:0] a;   // st: a stream record; w: waited for
   logic [TW-1:0] base, dend; logic [SIDW-1:0] sid;
} e1_t;
(* srl_style = SRE *) e1_t e1, e2, e3, e3b;
always_ff @(posedge clk) begin
   logic [1:0] h1; logic [KW-1:0] pn;  logic hvn, hsn;
   pn = (STREAM && cx_r.st) ? KW'(hn_r) : KW'(cd_r.n);
   if (push_r) begin
      dv_r[dtp_r] <= 1'b1;  db_r[dtp_r] <= cb_r;  dbase_r[dtp_r] <= base_r;  dend_r[dtp_r] <= D_r;
      dstart_r[dtp_r] <= cd_r.start;  dn_r[dtp_r] <= pn;  dn1_r[dtp_r] <= pn == 1;  dst_r[dtp_r] <= cx_r.st;  dsid_r[dtp_r] <= sq_r - 1'b1;
   end
   dtp_r <= dtp_r + push_r;
   if (efin) begin dv_r[dhp_r] <= 1'b0; dhp_r <= dhp_r + 1'b1; dhpE_r <= dhpE_r + 1'b1; dhpA_r <= dhpA_r + 1'b1; dhpH_r <= dhpH_r + 1'b1; k_r <= '0; end
   else if (emit) k_r <= k_r + 1'b1;
   // is the next cycle's k the last of its descriptor (a descriptor being queued now counts with
   // its own n; when it is queued as the head, the queue was empty and k is 0: n = 1 in both cases)
   h1 = dhp_r + 1'b1;
   kl_r <= efin ? ((push_r && dtp_r == h1) ? pn == 1 : dn1_r[h1])
         : emit ? k_r + 2'd2 == dn_r[dhp_r]
         : (push_r && dtp_r == dhp_r) ? pn == 1 : k_r + 1'b1 == dn_r[dhp_r];
   hvn = efin ? (dv_r[h1] || (push_r && dtp_r == h1)) : (dv_r[dhp_r] || (push_r && dtp_r == dhp_r));
   hsn = efin ? ((push_r && dtp_r == h1) ? cx_r.st : dst_r[h1]) : ((push_r && dtp_r == dhp_r) ? cx_r.st : dst_r[dhp_r]);
   hv_r <= hvn;  hvT_r <= hvn && !hsn;  hvS_r <= hvn && hsn;
   fin1_r <= efin;
   e1 <= '{v: emit, mE: 1'b0, st: STREAM && hvS_r, w: STREAM && hvS_r && wait_r, t: tm_r, b: db_r[dhpE_r], a: ea, base: dbase_r[dhpE_r],
           dend: dend_r[dhpE_r], sid: dsid_r[dhpE_r]};
   // records outstanding: + emitted, - started, - dropped (missing entry or pulse)
   begin
      logic [FQW+1:0] n; logic [3:0] lt; int d;
      n = {1'b0, cnt_f_r} + emit - start_p - drop_p;
      // cnt_f + m - 2 < FIFO for each change m - 2, compared from the register alone
      for (int m = 0; m < 4; m++) lt[m] = int'(cnt_f_r) < FIFO + 2 - m;
      d = 2 + emit - start_p - drop_p;
      cnt_f_r <= (FQW+1)'(n);
      cred_r <= lt[d];
   end
   if (rst_i) begin dv_r <= '0; dhp_r <= '0; dhpE_r <= '0; dhpA_r <= '0; dhpH_r <= '0; dtp_r <= '0; k_r <= '0; kl_r <= 1'b0; hv_r <= 1'b0; hvT_r <= 1'b0; hvS_r <= 1'b0; fin1_r <= 1'b0; e1.v <= 1'b0;
                    cnt_f_r <= '0; cred_r <= 1'b1; end
end

// E1, E2: schedule read (two cycles); E3: entry -> pulse read (two cycles), time offset
// from the snapshot; E4: S; E5: sources resolved, order check; E6..E11: to the FIFO.
logic [SEW-1:0] s_q1, s_q2, s_q3;
logic [PWW-1:0] pq1, pq2, pq3;
typedef struct packed {
   logic v; logic mE; logic mP; logic st, w; logic [TW-1:0] t; logic [BAW-1:0] b; logic [SAW:0] a;
   logic [TW-1:0] dend; logic [SIDW-1:0] sid; entry_t e; logic [TW-1:0] S; logic [SW-1:0] tof;
} e4_t;
(* shreg_extract = SRX *) e4_t e4, e4b;
(* max_fanout = 24 *) e4_t e5;            // its slot index selects every slot-sourced field
typedef struct packed {
   logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk; logic [SAW:0] a; logic [PAW-1:0] pulse;
   logic [PW-1:0] freq; logic [PHVW-1:0] ph0; logic [GVW-1:0] gain; logic [EW-1:0] env;
   logic [DVW-1:0] dur; logic [PW-1:0] inc; logic [EPW-1:0] frate; logic [GRW-1:0] grate;
   logic [FXW-1:0] fi; logic ld; logic [1:0] when_; logic [1:0] ramp_end;
} rec_t;
// le, le1, le2: S <= t, t + 1, t + 2 at the record's arrival t
typedef struct packed { logic v; logic good; logic w; logic [TW-1:0] t; logic le, le1, le2; rec_t r; } tok_t;
// ep[k]: registered at the end of E(k-1). The middle stages may become SRLs; the first and
// last stay flip-flops (an SRL's data input has a long setup: the E5 muxes and the pulse
// table's output ended there).
(* srl_style = SRE *) tok_t ep [7+EX:PIPE];
localparam bit IM2 = SLIM && STREAM;       // (the FIFO is written from ep[8+EX])
logic imP_r, imG_r, imI_r;  logic [PHVW-1:0] imph_r;  logic [GVW-1:0] imgn_r;  logic [PW-1:0] imin_r;   // the pulse word's own values
logic [TW-1:0] lstS_r; logic lstSv_r;
logic          aLe, aEq1;                 // the record at E6: S <= tA_r, S = tA1_r
assign aLe = ep[7+EX].r.S <= tA_r;  assign aEq1 = ep[7+EX].r.S == tA1_r;
// the snapshot row of the record's iteration, selected a stage before its fields are read
// (E2 for the time offset in E3, E4 for the sources in E5): the field reads are NS-way
logic [SW-1:0] trow_r [NS], rrow_r [NS];
logic [SW-1:0] trow_n [NS], rrow_n [NS];
// copies of the iteration's ring index, one per slot column, for the two ring-row reads
// (each drives the SW-bit 8-way muxes of one column)
(* keep = "true", dont_touch = "true" *) logic [SIDW-1:0] sidT_r [NS], sidR_r [NS];
// emitter records (E5)
(* keep = "true", dont_touch = "true" *) logic [1:0] c_kindF;   // c_kind's copy for the first-fault pipe
logic [1:0] c_kind; logic [TW-1:0] c_t; logic [BAW-1:0] c_b; logic [SAW+1:0] c_idx; logic [TW-1:0] c_S;

generate for (genvar i = 0; i < NS; i++) begin : G_ring
   if (SLIM) begin : G_ram                       // the ring in LUT RAM (one per slot, two reads)
      (* ram_style = "distributed" *) logic [SW-1:0] rm [1<<SIDW];
      always_ff @(posedge clk) if (spw_v) rm[spw_id] <= ss_r[i];
      assign trow_n[i] = rm[sidT_r[i]];  assign rrow_n[i] = rm[sidR_r[i]];
   end else begin : G_reg
      assign trow_n[i] = ring_r[sidT_r[i]][i];  assign rrow_n[i] = ring_r[sidR_r[i]][i];
   end
end endgenerate

function automatic logic [SW-1:0] snap(input logic [SW-1:0] r [1<<SIDW][NS], input logic [SIDW-1:0] id,
                                       input logic [SIW-1:0] i);
   return r[id][i % NS];
endfunction

always_ff @(posedge clk) begin
   e2 <= e1;  e2.mE <= !(STREAM && e1.st) && e1.a >= ns_r;  e3 <= e2;  e3b <= e3;
   for (int i = 0; i < NS; i++) begin sidT_r[i] <= e2.sid;  sidR_r[i] <= (EX > 0) ? e4.sid : e3b.sid; end   // (= e3.sid; the sid of E5's next token)
   for (int i = 0; i < NS; i++) trow_r[i] <= trow_n[i];
   // s_q3: the schedule word leaves the RAM's output register (s_q2) into a register of
   // its own before the pulse RAM's address (the stage is taken from the ep delay line)
   s_q1 <= smem[SAW'(e1.a)];  s_q2 <= s_q1;  s_q3 <= (STREAM && e3.st) ? {rqx, rq_r[23:8], rq_r[27:24]} : s_q2;
   // E3
   begin
      entry_t e;
      e = entry_t'(s_q3);
      pq1 <= pmem[e.pulse];
      e4.v <= e3b.v;  e4.st <= e3b.st;  e4.w <= e3b.w;  e4.mE <= e3b.mE;  e4.mP <= !e3b.mE && ({1'b0, e.pulse} >= np_r);
      e4.t <= e3b.t;  e4.b <= e3b.b;  e4.a <= e3b.a;  e4.dend <= e3b.dend;  e4.sid <= e3b.sid;  e4.e <= e;
      e4.S <= e3b.base + TW'(e.dt);
      e4.tof <= e.toff_en ? trow_r[e.toff % NS] : '0;
   end
   // E4 (with EX, E4b: the pulse word and the token one cycle more, pq3 and e4b)
   pq2 <= pq1;
   begin
      e4_t n;
      n = e4;  n.S = e4.S + TW'(e4.tof);
      if (EX > 0) begin e4b <= n;  e5 <= e4b;  pq3 <= pq2; end
      else e5 <= n;
   end
   for (int i = 0; i < NS; i++) rrow_r[i] <= rrow_n[i];
   // E5
   begin
      pulse_t p; rec_t r; logic good, bad; logic [SIDW-1:0] id;
      p = pulse_t'(EX > 0 ? pq3 : pq2);  id = e5.sid;
      good = e5.v && !e5.mE && !e5.mP;
      bad  = good && ((lstSv_r && e5.S <= lstS_r) || e5.dend <= e5.S);
      r.S = e5.S;  r.sub = SUBW'(e5.e.sub % SPC);  r.blk = e5.b;  r.a = e5.a;  r.pulse = e5.e.pulse;
      r.freq  = p.freq_s  ? PW'(rrow_r[p.freq[SIW-1:0] % NS])   : p.freq;
      // (with STREAM: ph0, gain, inc take the slot's value here, and the word's own a stage later, in the
      // LUTs that also apply a stream record's override)
      r.ph0   = IM2 || p.phase_s ? PHVW'(rrow_r[p.phase[SIW-1:0] % NS]) : PHVW'(p.phase);
      r.gain  = IM2 || p.gain_s  ? GVW'(rrow_r[p.gain[SIW-1:0] % NS])   : GVW'(p.gain);
      imP_r <= !p.phase_s;  imG_r <= !p.gain_s;  imI_r <= !p.inc_s;  imph_r <= PHVW'(p.phase);  imgn_r <= GVW'(p.gain);  imin_r <= p.inc;
      r.dur   = p.dur_s   ? DVW'(rrow_r[p.dur[SIW-1:0] % NS])    : DVW'(p.dur);
      r.inc   = IM2 || p.inc_s   ? PW'(rrow_r[p.inc[SIW-1:0] % NS])     : p.inc;
      r.frate = !CHIRP ? '0 : p.frate_s ? EPW'(rrow_r[p.frate[SIW-1:0] % NS])  : p.frate;
      r.grate = !CHIRP ? '0 : p.grate_s ? GRW'(rrow_r[p.grate[SIW-1:0] % NS])  : p.grate;
      r.env   = p.env;  r.fi = FRM ? FXW'(p.frame) : FXW'(p.frame % NF);  r.ld = FRM && p.frame[FIW-1];  r.when_ = p.when_;
      r.ramp_end = CHIRP ? p.ramp_end : 2'd0;
      ep[7+EX] <= '{v: e5.v && !rst_i, good: good, w: e5.w, t: e5.t, le: 1'b0, le1: 1'b0, le2: 1'b0, r: r};
      if (good) begin lstS_r <= e5.S; lstSv_r <= 1'b1; end
      c_kind <= !e5.v ? 2'd0 : e5.mE ? 2'd1 : e5.mP ? 2'd2 : bad ? 2'd3 : 2'd0;
      c_kindF <= !e5.v ? 2'd0 : e5.mE ? 2'd1 : e5.mP ? 2'd2 : bad ? 2'd3 : 2'd0;
      c_t <= e5.t;  c_b <= e5.b;  c_S <= e5.S;
      c_idx <= e5.mP ? (SAW+2)'(e5.e.pulse) : (SAW+2)'(e5.a);
   end
   // E6: arrival compares (the record is in the FIFO from t + PIPE)
   ep[8+EX] <= ep[7+EX];
   if (IM2) begin
      if (imG_r) ep[8+EX].r.gain <= imgn_r;
      if (imI_r) ep[8+EX].r.inc <= imin_r;
   end
   if (STREAM) ep[8+EX].r.ph0 <= (IM2 && imP_r ? imph_r : ep[7+EX].r.ph0) + PHVW'(ov_add);
   if (STREAM) begin                          // the record's override
      if (ov_g) ep[8+EX].r.gain <= GVW'(ov_val[31:16]);
      if (ov_i) ep[8+EX].r.inc <= PW'(ov_val);
   end
   // (tA1_r = tA_r + 1, tA2_r = tA_r + 2: equality costs a third less than another compare)
   ep[8+EX].le <= aLe;  ep[8+EX].le1 <= aLe || aEq1;  ep[8+EX].le2 <= aLe || aEq1 || ep[7+EX].r.S == tA2_r;
   if (rst_i) ep[8+EX].v <= 1'b0;
   for (int k = 9 + EX; k <= PIPE; k++) begin ep[k] <= ep[k-1]; if (rst_i) ep[k].v <= 1'b0; end
   if (rst_i) begin e2.v <= 1'b0; e3.v <= 1'b0; e3b.v <= 1'b0; e4.v <= 1'b0; e4b.v <= 1'b0; e5.v <= 1'b0; ep[7+EX].v <= 1'b0;
                    lstSv_r <= 1'b0; c_kind <= '0; c_kindF <= '0; end
end

// ===================================================================== horizon
// After cycle e (registers in cycle e + 2): the earliest start the expander could still
// emit; compared with e + PIPE in cycle e + 3; at the dispatcher in cycle e + PIPE + 1.
typedef struct packed { logic v; logic [TW-1:0] H; logic [BAW-1:0] b; logic le; } hz_t;
(* srl_style = SRE *) hz_t hz [0:PIPE-2];
// H <= tHz_r in two cycles: the two halves compared, then joined (a register in the middle of what was
// the worst path of the 16-channel image; le is used only at the end of the delay)
localparam int HZL = TW / 2;
logic hzl_r, hzg_r, hze_r;                   // low half <=; high half <, =
logic hzv_r;
always_ff @(posedge clk) begin
   hzv_r <= i1.v;
   hz[0].le <= 1'b0;
   if (dv_r[dhpHs])      begin hz[0].v <= hzv_r; hz[0].H <= dbase_r[dhpHs]; hz[0].b <= db_r[dhpHs]; end
   else if (push_r)      begin hz[0].v <= hzv_r; hz[0].H <= base_r; hz[0].b <= cb_r; end
   else if (runH_r)      begin hz[0].v <= hzv_r; hz[0].H <= D_r; hz[0].b <= cb_r; end
   else if (hdV_r)       begin hz[0].v <= hzv_r; hz[0].H <= hdT_r; hz[0].b <= hdB_r; end
   else                  begin hz[0].v <= 1'b0; hz[0].H <= '0; hz[0].b <= '0; end
   hz[1] <= hz[0];
   hzl_r <= hz[0].H[HZL-1:0] <= tHz_r[HZL-1:0];
   hzg_r <= hz[0].H[TW-1:HZL] < tHz_r[TW-1:HZL];  hze_r <= hz[0].H[TW-1:HZL] == tHz_r[TW-1:HZL];
   for (int k = 2; k <= PIPE - 2; k++) hz[k] <= hz[k-1];
   hz[2].le <= hz[1].v && (hzg_r || (hze_r && hzl_r));
   if (rst_i) begin hzv_r <= 1'b0; for (int k = 0; k <= PIPE - 2; k++) hz[k].v <= 1'b0; end
end

// ===================================================================== dispatcher
// Model cycle tm_r. The FIFO: registers R[0..3], each with S <= t (le, R[0..2]) and
// S <= t + 1 (le1) prepared a cycle ahead, and a distributed RAM behind them (non-empty
// only while R is full). An arrival (ep[PIPE], in the FIFO from this cycle) joins the
// tail, or starts at once if R is empty; a missing entry or pulse is dropped.
rec_t           R [4];
logic [3:0]     Rv;
// Records leave in arrival order, so their payload (all but S) need not pass through R and
// the RAM: it goes into its own LUT-RAM FIFO, written by every good arrival and read at
// every start (routing: R's enables reached the whole 330-bit record). R and fm keep S;
// synthesis trims their other bits. Depth 2 FIFO >= FIFO + 4 records held (FIFO >= 4).
// SLIM: the payload is written as soon as the record is resolved (ep[7 + EX]), not at its arrival,
// so it is not delayed with S and a record that starts at once is read here too; the credits
// keep emitted and not started records to FIFO, so depth FIFO is enough.
localparam int PQW = SLIM ? FQW : FQW + 1;
// payload RAM in two halves of the record's bits, each read with its own copy of the read
// pointer (its address reached every RAM bit of the record)
localparam int RECW = $bits(rec_t), RCH = RECW / 2;
(* ram_style = "distributed" *) logic [RCH-1:0]      pbufL [1 << PQW];
(* ram_style = "distributed" *) logic [RECW-1:RCH]   pbufH [1 << PQW];
logic [PQW-1:0] pwp_r, prp_r;
(* keep = "true", dont_touch = "true" *) logic [PQW-1:0] prpL_r, prpH_r;   // copies of prp_r for the two halves
logic [2:0]     le_r;
(* keep = "true", dont_touch = "true" *) logic le0p_r;     // copy of le_r[0] for start_p and the read pointer (fanout)
logic [3:0]     le1_r;
logic [4:0]     nr_r;                      // one-hot count of R
logic           fmnz_r;                    // RAM not empty
(* keep = "true", dont_touch = "true" *) logic fmnzR_r;                // copy of fmnz_r for R[3]'s refill select (fanout)
logic [FQW:0]   fmn_r;
rec_t           fm [FIFO];
logic [FQW-1:0] fwp_r, frp_r;
logic           Av_r;                      // ep[PIPE].v && ep[PIPE].good
always_ff @(posedge clk) Av_r <= ep[PIPE-1].v && ep[PIPE-1].good && !rst_i;
tok_t           A;
logic           Av, gap, popR, Ast, toM, toR, fromM;
rec_t           hr, fmo;
logic [3:0]     cmp2R;
logic           cmpM;
logic           pw_we;  rec_t pw_r;
localparam int EPW_ = STREAM ? 8 + EX : 7 + EX;     // (STREAM: with the override)
assign pw_we = SLIM ? ep[EPW_].v && ep[EPW_].good : Av;     // (in reset: a write that nothing reads)
assign pw_r  = SLIM ? ep[EPW_].r : A.r;
always_comb begin
   A = ep[PIPE];
   Av = Av_r;
   drop_p = A.v && !A.good;
   popR = Rv[0] && le_r[0];
   start_p = Rv[0] ? le0p_r : (Av && A.le);
   hr = (SLIM || Rv[0]) ? rec_t'({pbufH[prpH_r], pbufL[prpL_r]}) : A.r;
   gap = !Rv[0] && !Av && hz[PIPE-2].v && hz[PIPE-2].le;
   Ast = Av && (Rv[0] || !A.le);              // the arrival stays
   toM = Ast && (fmnz_r || (nr_r[4] && !popR));
   toR = Ast && !toM;
   fromM = fmnz_r && popR;
   fmo = fm[frp_r];
   for (int k = 0; k < 4; k++) cmp2R[k] = R[k].S <= tD2_r;
   cmpM = fmo.S <= tD2_r;
end

logic dsp_v; rec_t dsp_r; logic [TW-1:0] dsp_t;
always_ff @(posedge clk) begin
   logic [4:0] nn; logic at [4];
   for (int k = 0; k < 4; k++) at[k] = toR && (popR ? nr_r[k+1] : nr_r[k]);   // the arrival's slot
   for (int k = 0; k < 4; k++) begin
      // the slot behind the last record always takes A.r, a record or not (then Rv stays 0): the arrival's
      // flags do not reach these enables and selects
      if (popR) R[k] <= Rv[(k+1)%4] && k < 3 ? R[(k+1)%4] : (fmnzR_r && k == 3) ? fmo : A.r;
      else if (!Rv[k]) R[k] <= A.r;
      if (k < 3) le_r[k] <= at[k] ? A.le1 : (popR ? le1_r[k+1] : le1_r[k]);
      if (k == 0) le0p_r <= at[0] ? A.le1 : (popR ? le1_r[1] : le1_r[0]);
      le1_r[k] <= at[k] ? A.le2 : (fromM && k == 3) ? cmpM : ((popR && k < 3) ? cmp2R[k+1] : cmp2R[k]);
   end
   // count: - pop + arrival + refill (one-hot), valid bits
   nn = popR ? (nr_r >> 1) : nr_r;
   if (toR || fromM) nn = {nn[3:0], 1'b0};
   nr_r <= nn;
   Rv <= {nn[4], nn[4] | nn[3], nn[4] | nn[3] | nn[2], ~nn[0]};
   if (toM) fm[fwp_r] <= A.r;
   if (pw_we) begin pbufL[pwp_r] <= pw_r[RCH-1:0]; pbufH[pwp_r] <= pw_r[RECW-1:RCH]; end
   pwp_r <= pwp_r + pw_we;  prp_r <= prp_r + start_p;  prpL_r <= prpL_r + start_p;  prpH_r <= prpH_r + start_p;
   frp_r <= frp_r + fromM;  fwp_r <= fwp_r + toM;
   fmn_r  <= fmn_r + toM - fromM;
   fmnz_r <= toM || (fmnz_r && !(fromM && fmn_r == 1));
   fmnzR_r <= toM || (fmnz_r && !(fromM && fmn_r == 1));
   // started record
   dsp_v <= start_p && i1.v;  dsp_r <= hr;  dsp_t <= tm_r;
   if (rst_i) begin Rv <= '0; nr_r <= 5'b00001; frp_r <= '0; fwp_r <= '0; fmnz_r <= 1'b0; fmnzR_r <= 1'b0; fmn_r <= '0;
                    pwp_r <= '0; prp_r <= '0; prpL_r <= '0; prpH_r <= '0;
                    dsp_v <= 1'b0; end
end

// ===================================================================== datapath
// stage rs (t + 2): t_abs; products freq * t_abs, frate * dur(dur-1)/2 and
// floor(frate dur / R) * (t_abs + dur) (the toFrame phase) in 2*MP stages;
// stage FSD - 1: sums; stage FSD: frames, end of pulses (overlap), flags, outputs.
typedef struct packed {
   logic v; logic [TW-1:0] t; logic [TW-1:0] S; logic [SUBW-1:0] sub; logic [BAW-1:0] blk;
   logic [SAW:0] a; logic [PAW-1:0] pulse; logic [XW-1:0] tabs;
   logic [PW-1:0] freq; logic [PHVW-1:0] ph0; logic [GVW-1:0] gain; logic [EW-1:0] env;
   logic [DVW-1:0] dur; logic [PW-1:0] inc; logic [EPW-1:0] frate; logic [GRW-1:0] grate;
   logic [FXW-1:0] fi; logic ld; logic [1:0] when_; logic [1:0] ramp_end;
   logic [BUW-1:0] endp;               // tabs + dur, formed in rp[0] (not in stage FSD - 1)
} res_t;
(* shreg_extract = SRX *) res_t rs;
(* shreg_extract = SRX *) res_t rp [RPN];
logic [PW-1:0]  ftp [RPN];
logic [EPW:0]   ddp [MP-1];
logic [EPW:0]   ddq;
logic [EPW-1:0] qm  [MP-1];
// toFrame at the final frequency: dF = floor(frate dur / R), then dF (t_abs + dur)
logic [EPW-1:0] fdp [MP-1];
logic [PW-1:0]  dFr;  logic [XW:0] tdr;
logic [PW-1:0]  pm  [MP-1];
logic [PW-1:0]  qf;
always_ff @(posedge clk) begin
   res_t r;
   r.v = dsp_v && !rst_i;  r.t = dsp_t;  r.S = dsp_r.S;  r.sub = dsp_r.sub;  r.blk = dsp_r.blk;
   r.a = dsp_r.a;  r.pulse = dsp_r.pulse;
   r.tabs  = XW'(dsp_t) * XW'(SPC) + XW'(dsp_r.sub);
   r.freq = dsp_r.freq;  r.ph0 = dsp_r.ph0;  r.gain = dsp_r.gain;  r.env = dsp_r.env;  r.dur = dsp_r.dur;
   r.inc = dsp_r.inc;  r.frate = dsp_r.frate;  r.grate = dsp_r.grate;  r.fi = dsp_r.fi;  r.ld = dsp_r.ld;
   r.when_ = dsp_r.when_;  r.ramp_end = dsp_r.ramp_end;  r.endp = '0;
   rs <= r;
   rp[0] <= rs;  rp[0].v <= rs.v && !rst_i;  rp[0].endp <= BUW'(rs.tabs) + BUW'(rs.dur);
   ftp[0] <= PW'(rs.freq * PW'(rs.tabs));
   ddp[0] <= CHIRP ? (EPW+1)'(rs.dur) * (EPW+1)'(rs.dur) : '0;   // dur^2 - dur: the product keeps its input register
   for (int i = 1; i < RPN; i++) begin rp[i] <= rp[i-1]; rp[i].v <= rp[i-1].v && !rst_i; ftp[i] <= ftp[i-1]; end
   for (int i = 1; i < MP - 1; i++) ddp[i] <= ddp[i-1];
   ddq <= ddp[MP-2] - (EPW+1)'(rp[SHORT ? 0 : MP-2].dur);
   qm[0] <= CHIRP ? EPW'(rp[SHORT ? 0 : MP-1].frate * EPW'(ddq >> 1)) : '0;
   for (int i = 1; i < MP - 1; i++) qm[i] <= qm[i-1];
   fdp[0] <= CHIRP ? EPW'(rs.frate * EPW'(rs.dur)) : '0;
   for (int i = 1; i < MP - 1; i++) fdp[i] <= fdp[i-1];
   dFr <= PW'(fdp[MP-2] >> RF);  tdr <= (XW+1)'(rp[SHORT ? 0 : MP-2].tabs) + (XW+1)'(rp[SHORT ? 0 : MP-2].dur);
   pm[0] <= CHIRP ? PW'(dFr * PW'(tdr)) : '0;
   for (int i = 1; i < MP - 1; i++) pm[i] <= pm[i-1];
   qf <= (!CHIRP || rp[SHORT ? 0 : 2*MP-2].ramp_end == 2'd0) ? '0 :
         PW'(qm[MP-2] >> RF) - (rp[SHORT ? 0 : 2*MP-2].ramp_end[0] ? pm[MP-2] : '0);
end

// ===================================================================== faults
// Each source's faults of model cycle t, in the model's order within the cycle, delayed
// to cycle t + FSD where the first-fault latch takes them in the order of the phases.
typedef struct packed {
   logic v; logic late, stale, under;               // flags set
   logic fv; logic [1:0] fk; logic [BAW-1:0] fb; logic fav; logic [SAW+1:0] fa;  // first
   logic fsl;                                       // ... is a timed slot write (fb: the slot)
   logic fst;                                       // a stream header or record too late (fa: its number)
} flt_t;
(* srl_style = SRE *) flt_t fs_q [3:FSD], fd_q [4:FSD], fc_q [9+EX:FSD], fg_q [2:FSD];
logic [TW-1:0] ft_q [2:FSD];
logic fr_dr;  logic [BAW-1:0] fr_nx;  logic [SAW:0] fr_nr;
logic fr_v, fr_la, fr_lb, fr_mb, fr_mt, fr_bm;  logic [BAW-1:0] fr_cb, fr_si, fr_hb;
always_ff @(posedge clk) begin
   flt_t s, d, c, g; logic la, lb;
   fr_dr <= STREAM && dry_r && !dryD_r && i1.v;  fr_nx <= last_r ? Si_r : cb_r;  fr_nr <= nread_r[SAW:0];
   // sequencer (shorts, A, B), cycle t + 1: its fault conditions and the three candidate
   // blocks are registered as they are (fr_*); the fault word is formed from them in cycle
   // t + 2 (the decisions aF/bF reach one flip-flop each, not the fault word's fields)
   la = aF && !zA_r;  lb = bF && !zH_r;
   fr_v <= i1.v;  fr_la <= la;  fr_lb <= lb;  fr_mb <= aLast && lk_r == LK_MISSB;  fr_mt <= aLast && lk_r == LK_MISST;
   fr_bm <= bF && hm_r;  fr_cb <= cb_r;  fr_si <= Si_r;  fr_hb <= hb_r;  ft_q[2] <= tm_r;
   // ... in cycle t + 2, with the short-notice arrival (first in the cycle)
   s = '0;  s.v = fr_v;
   s.late  = fr_la || fr_lb;
   s.under = fr_mb || fr_mt || fr_bm;
   s.fv = 1'b1;
   if (fr_la)        begin s.fk = 2'd0; s.fb = fr_cb; end
   else if (fr_mb)   begin s.fk = 2'd3; s.fb = fr_si; end
   else if (fr_mt)   begin s.fk = 2'd3; s.fb = fr_cb; end
   else if (fr_lb)   begin s.fk = 2'd0; s.fb = fr_hb; end
   else if (fr_bm)   begin s.fk = 2'd3; s.fb = fr_hb; end
   else s.fv = 1'b0;
   if (STREAM && fr_dr) begin                 // the header is late
      s.under = 1'b1; s.fv = 1'b1; s.fk = 2'd3; s.fb = fr_nx; s.fav = 1'b1; s.fa = (SAW+2)'(fr_nr); s.fst = 1'b1;
   end
   if (sl_r) begin s.late = 1'b1; s.fav = 1'b0; s.fv = 1'b1; s.fk = 2'd0; s.fb = BAW'(sl_j); s.fsl = 1'b1; end
   if (sh_r) begin s.late = 1'b1; s.fav = 1'b0; s.fv = 1'b1; s.fk = 2'd0; s.fb = sh_b; s.fsl = 1'b0; end
   fs_q[3] <= s;
   // ... and the queued records (last), cycle t + 3
   s = fs_q[3];
   s.late = s.late || q2_v;
   if (!s.fv && q2_v) begin s.fv = 1'b1; s.fk = 2'd0; s.fb = q2_b; end
   fs_q[4] <= s;
   // phase D, cycle t + 3 (its flags registered in cycle t + 2)
   d = '0;  d.v = 1'b1;
   d.late = dF_r && dlate_r;  d.stale = dF_r && !dOk_r;
   d.fv = d.late || d.stale;  d.fk = d.late ? 2'd0 : 2'd2;  d.fb = dcb_r;
   fd_q[4] <= d;
   // emitter, cycle t + 7 (its records registered at E5)
   c = '0;  c.v = 1'b1;
   c.under = c_kindF == 2'd1 || c_kindF == 2'd2;  c.late = c_kindF == 2'd3;
   c.fv = c_kindF != 2'd0;  c.fk = c.late ? 2'd0 : 2'd3;  c.fb = c_b;
   c.fav = c_kindF != 2'd2;  c.fa = c_idx;
   fc_q[9+EX] <= c;
   // dispatcher gap, cycle t + 1
   g = '0;  g.v = 1'b1;  g.late = gap && i1.v;  g.fv = g.late;  g.fk = 2'd0;  g.fb = hz[PIPE-2].b;
   fg_q[2] <= g;
   for (int k = 5; k <= FSD; k++) fs_q[k] <= fs_q[k-1];
   for (int k = 3; k <= FSD; k++) begin fg_q[k] <= fg_q[k-1]; ft_q[k] <= ft_q[k-1]; end
   for (int k = 5; k <= FSD; k++) fd_q[k] <= fd_q[k-1];
   for (int k = 10 + EX; k <= FSD; k++) fc_q[k] <= fc_q[k-1];
   if (STREAM && und_r) begin                 // the record was waited for and is late: before an order fault
      fc_q[10+EX].under <= 1'b1;  fc_q[10+EX].fv <= 1'b1;  fc_q[10+EX].fk <= 2'd3;  fc_q[10+EX].fst <= 1'b1;
   end
   if (rst_i) begin
      // (the flags alone: the other fields count only with fv, and can so be SRLs)
      for (int k = 3; k <= FSD; k++) begin fs_q[k].v <= 1'b0;  fs_q[k].late <= 1'b0;  fs_q[k].stale <= 1'b0;  fs_q[k].under <= 1'b0;  fs_q[k].fv <= 1'b0; end
      for (int k = 2; k <= FSD; k++) begin fg_q[k].v <= 1'b0;  fg_q[k].late <= 1'b0;  fg_q[k].stale <= 1'b0;  fg_q[k].under <= 1'b0;  fg_q[k].fv <= 1'b0; end
      fr_dr <= 1'b0;  fr_v <= 1'b0;  fr_la <= 1'b0;  fr_lb <= 1'b0;  fr_mb <= 1'b0;  fr_mt <= 1'b0;  fr_bm <= 1'b0;
      for (int k = 4; k <= FSD; k++) begin fd_q[k].v <= 1'b0;  fd_q[k].late <= 1'b0;  fd_q[k].stale <= 1'b0;  fd_q[k].under <= 1'b0;  fd_q[k].fv <= 1'b0; end
      for (int k = 9 + EX; k <= FSD; k++) fc_q[k] <= '0;
   end
end

// frame writes, delayed to meet their cycle's pulses at stage FSD
(* shreg_extract = SRX *) logic [NF-1:0]    fwe_d [1:FPD];
(* srl_style = SRE *) logic [NF*PW-1:0] fwd_d [1:FPD];
always_ff @(posedge clk) begin
   fwe_d[1] <= rst ? '0 : frame_we;  fwd_d[1] <= frame_wdata;
   for (int i = 2; i <= FPD; i++) begin fwe_d[i] <= rst_i ? '0 : fwe_d[i-1]; fwd_d[i] <= fwd_d[i-1]; end
end

// FRM: eight frames that each turn at a rate, all replaced by prepared values at a pulse with the load flag:
//   B(t+1) = (set ? 0 : load ? P : write ? data : B(t)) + (rate or loaded rate) + (this frame's increment)
// The second and third terms are added a stage ahead (dl_r), so the loop is one adder behind a 4-way choice.
logic [PW-1:0] fpp_r [NF], fpp_q [NF], fpw_r [NF];   // prepared frames (_q: a stage later) and rates
logic [PW-1:0] rt_r [NF], dl_r [NF], ig_r [NF];
logic [1:0]    fs_r [NF];                     // the choice: 0 B, 1 data, 2 P, 3 zero
logic [PW-1:0] frm_r [NF];
// the same for every index a pulse can name: 0 for a frame that is not there
logic [NFX-1:0] fwe_x;  logic [PW-1:0] fwd_x [NFX], fpp_x [NFX], frm_x [NFX];
always_comb for (int i = 0; i < NFX; i++) begin
   fwe_x[i] = 1'b0;  fwd_x[i] = '0;  fpp_x[i] = '0;  frm_x[i] = '0;
   for (int k = 0; k < NF; k++) if (k == i) begin
      fwe_x[i] = fwe_d[FPD-1][k];  fwd_x[i] = fwd_d[FPD-1][k*PW +: PW];  fpp_x[i] = fpp_r[k];  frm_x[i] = frm_r[k];
   end
end

// stage FSD - 1: sums
typedef struct packed {
   logic v; logic [TW-1:0] t; logic [SUBW-1:0] sub; logic [XW-1:0] tabs; logic [PW-1:0] freq;
   logic [PHVW-1:0] ph0; logic [GVW-1:0] gain; logic [EW-1:0] env; logic [DVW-1:0] dur;
   logic [EPW-1:0] frate; logic [GRW-1:0] grate; logic [PW-1:0] q; logic [TW-1:0] S;
   logic [BAW-1:0] blk; logic [SAW:0] a; logic [PAW-1:0] pulse;
   logic [FXW-1:0] fi;
   logic [PW-1:0] incb, inct, pre;
   logic [BUW-1:0] endp;
   logic late;
   logic upd;                          // FRM: no pulse
   logic fwv; logic [PW-1:0] fwd;      // this cycle's frame write to frame fi (stage FSD)
} pre_t;
(* shreg_extract = SRX *) pre_t pr;
always_ff @(posedge clk) begin
   res_t r; logic [PW-1:0] ib, ia;
   r = rp[RPN-1];
   ib = (r.when_ == W_BEFORE) ? r.inc : '0;
   ia = (r.when_ == W_AFTER)  ? r.inc : '0;
   pr.v <= r.v && !rst_i; pr.t <= r.t; pr.sub <= r.sub; pr.tabs <= r.tabs; pr.freq <= r.freq;
   pr.ph0 <= r.ph0; pr.gain <= r.gain; pr.env <= r.env; pr.dur <= r.dur; pr.frate <= r.frate;
   pr.grate <= r.grate; pr.q <= qf; pr.S <= r.S; pr.blk <= r.blk; pr.a <= r.a;
   pr.pulse <= r.pulse; pr.fi <= r.fi;
   pr.incb <= ib;  pr.inct <= ib + ia + qf;  pr.pre <= ftp[RPN-1] + ib + PW'(r.ph0);
   pr.endp <= r.endp;                      // (= BUW'(r.tabs) + BUW'(r.dur))
   pr.late <= r.S != r.t;
   // (no reset term: f0 is used only with pr.v, and pr.v is 0 after a reset cycle)
   pr.fwv <= fwe_x[r.fi];  pr.fwd <= fwd_x[r.fi];
   pr.upd <= FRM && r.dur == '0;
   if (FRM && r.ld) begin pr.fwv <= 1'b1;  pr.fwd <= fpp_x[r.fi]; end
end

generate if (FRM) begin : G_frm
   logic [FPD-2:1] pw_v;  (* shreg_extract = "no" *) logic [3:0] pw_i [1:FPD-2];  (* shreg_extract = "no" *) logic [PW-1:0] pw_d [1:FPD-2];
   logic [NF-1:0] st_r;
   always_ff @(posedge clk) begin
      // written so that a load of the same cycle or later sees them at stage FSD - 1
      pw_v <= {pw_v[FPD-3:1], fp_we};  pw_i[1] <= fp_idx;  pw_d[1] <= fp_data;
      for (int k = 2; k <= FPD - 2; k++) begin pw_i[k] <= pw_i[k-1];  pw_d[k] <= pw_d[k-1]; end
      for (int i = 0; i < NF; i++) begin
         if (pw_v[FPD-2] && pw_i[FPD-2] == 4'(i))      fpp_r[i] <= pw_d[FPD-2];
         if (pw_v[FPD-2] && pw_i[FPD-2] == 4'(8 + i)) fpw_r[i] <= pw_d[FPD-2];
      end
      // from stage rs: the increment at its own frame only
      for (int i = 0; i < NF; i++) begin
         fpp_q[i] <= fpp_r[i];
         ig_r[i] <= rs.inc;
         if (!rs.v || rs.fi != FXW'(i) || rs.when_ == 2'd0) ig_r[i] <= '0;
         st_r[i] <= rs.v && rs.fi == FXW'(i) && rs.when_ == 2'd3;
         // stage FSD - 1
         dl_r[i] <= (rp[0].v && rp[0].ld ? fpw_r[i] : rt_r[i]) + ig_r[i];
         fs_r[i] <= st_r[i] ? 2'd3 : (rp[0].v && rp[0].ld) ? 2'd2 : fwe_d[FPD-1][i] ? 2'd1 : 2'd0;
         if (rp[0].v && rp[0].ld) rt_r[i] <= fpw_r[i];
         if (rst_i) begin rt_r[i] <= '0;  dl_r[i] <= '0; end
      end
   end
end else begin : G_nofrm
   for (genvar i = 0; i < NF; i++) begin : z
      assign fpp_r[i] = '0;  assign fpp_q[i] = '0;  assign fpw_r[i] = '0;  assign rt_r[i] = '0;  assign dl_r[i] = '0;  assign ig_r[i] = '0;  assign fs_r[i] = '0;
   end
end endgenerate
always_comb for (int i = 0; i < NF; i++) frm_q[i*PW +: PW] = FRM ? frm_r[i] : '0;

// stage FSD: frames, end of pulses (overlap), flags and first fault; outputs registered
logic [BUW-1:0] busy_r;
flt_t           lt_s, lt_d, lt_c, lt_g;
logic           lt_v, lt_pl, lt_ovl;
typedef struct packed { logic pl, ovl; logic [BAW-1:0] blk; logic [SAW+1:0] a; } pdl_t;
(* srl_style = SRE *) pdl_t pd [0:FSD-FPD];
(* keep = "true", dont_touch = "true" *) logic ltf_v;      // copy of lt_v for the first-fault registers (fanout)
logic [TW-1:0]  lt_t;  logic [BAW-1:0] lt_blk;  logic [SAW+1:0] lt_a;
assign {lt_pl, lt_ovl, lt_blk, lt_a} = pd[FSD-FPD];
always_ff @(posedge clk) begin
   logic [PW-1:0] fw [NF];
   logic [PW-1:0] f0;
   logic ovl, pl;
   flt_t s, d, c, g;
   s = fs_q[FSD];  d = fd_q[FSD];  c = fc_q[FSD];  g = fg_q[FSD];
   for (int i = 0; i < NF; i++) fw[i] = fwe_d[FPD][i] ? fwd_d[FPD][i*PW +: PW] : frm_r[i];
   f0 = pr.fwv ? pr.fwd : frm_x[pr.fi];     // (= fw[pr.fi])
   ovl = pr.v && !OVERLAP_OK && !pr.upd && (BUW'(pr.tabs) < busy_r);
   pl  = pr.v && pr.late;
   if (rst_i) begin
      for (int i = 0; i < NF; i++) frm_r[i] <= '0;
      busy_r <= '0;
      ps_valid <= 0;  lt_v <= 1'b0;  ltf_v <= 1'b0;
   end else begin
      for (int i = 0; i < NF; i++) frm_r[i] <= fw[i];
      if (FRM) for (int i = 0; i < NF; i++)
         frm_r[i] <= (fs_r[i] == 2'd0 ? frm_r[i] : fs_r[i] == 2'd1 ? fwd_d[FPD][i*PW +: PW] : fs_r[i] == 2'd2 ? fpp_q[i] : '0) + dl_r[i];
      if (pr.v) begin
         if (!FRM) frm_r[pr.fi] <= f0 + pr.inct;
         if (pr.endp > busy_r) busy_r <= pr.endp;
      end
      ps_valid <= pr.v;  lt_v <= s.v;  ltf_v <= s.v;
   end
   ps_t <= pr.t;  ps_sub <= pr.sub;  ps_tabs <= pr.tabs;  ps_freq <= pr.freq;
   ps_phase <= f0 + pr.pre;
   ps_upd <= pr.upd;  ps_nofr <= FRM && 4'(pr.fi) >= 4'(NF);
   ps_f0 <= f0;  ps_incb <= pr.incb;  ps_ph0 <= pr.ph0;  ps_gain <= pr.gain;  ps_env <= pr.env;  ps_dur <= pr.dur;
   ps_frate <= pr.frate;  ps_grate <= pr.grate;  ps_q <= pr.q;  ps_sched <= pr.S;  ps_blk <= pr.blk;
   ps_addr <= (SAW+2)'(pr.a);  ps_pulse <= pr.pulse;  ps_prev_end <= busy_r;
   // to the latch stage
   lt_s <= s;  lt_d <= d;  lt_c <= c;  lt_g <= g;
   lt_t <= SLIM ? t_now - TW'(FSD) : ft_q[FSD];     // (the same: time counts)
   // the pulse's own faults, delayed to the fault stage when that is later (SHORT)
   pd[0] <= '{pl: pl && !(SHORT && rst_i), ovl: ovl && !(SHORT && rst_i), blk: pr.blk, a: (SAW+2)'(pr.a)};
   for (int k = 1; k <= FSD - FPD; k++) begin pd[k] <= pd[k-1]; if (rst_i) begin pd[k].pl <= 1'b0; pd[k].ovl <= 1'b0; end end
end

// stage FSD + 1: flags and the first fault, in the order of the phases
always_ff @(posedge clk) begin
   logic fv; logic [1:0] fk; logic [BAW-1:0] fbk; logic fav; logic [SAW+1:0] fad; logic fsl;
   fv = 1'b1;  fav = 1'b0;  fad = '0;  fk = '0;  fbk = '0;  fsl = 1'b0;
   if (lt_s.fv)      begin fk = lt_s.fk; fbk = lt_s.fb; fsl = lt_s.fsl; if (STREAM) begin fav = lt_s.fav; fad = lt_s.fa; end end
   else if (lt_d.fv) begin fk = lt_d.fk; fbk = lt_d.fb; end
   else if (lt_c.fv) begin fk = lt_c.fk; fbk = lt_c.fb; fav = lt_c.fav; fad = lt_c.fa; end
   else if (lt_pl)   begin fk = 2'd0; fbk = lt_blk; fav = 1'b1; fad = lt_a; end
   else if (lt_ovl)  begin fk = 2'd1; fbk = lt_blk; fav = 1'b1; fad = lt_a; end
   else if (lt_g.fv) begin fk = 2'd0; fbk = lt_g.fb; end
   else fv = 1'b0;
   if (rst_i) begin
      fl_valid <= 0; fl_late <= 0; fl_overlap <= 0; fl_stale <= 0; fl_underrun <= 0; fl_cmd_lost <= 0; fl_slot_late <= 0;
      ff_valid <= 0; ff_kind <= '0; ff_t <= '0; ff_blk <= '0; ff_addr_valid <= 0; ff_addr <= '0; ff_slot <= 0;
   end else begin
      if (lt_v) begin
         fl_valid <= 1'b1;  fl_t <= lt_t;
         fl_late     <= fl_late | lt_s.late | lt_d.late | lt_c.late | lt_pl | lt_g.late;
         fl_overlap  <= fl_overlap | lt_ovl;
         fl_stale    <= fl_stale | lt_d.stale;
         fl_underrun <= fl_underrun | lt_s.under | lt_c.under;
      end
      if (ltf_v) begin
         if (!ff_valid && fv) begin
            ff_valid <= 1'b1; ff_kind <= fk; ff_t <= lt_t; ff_blk <= fbk; ff_addr_valid <= fav; ff_addr <= fad;
            ff_slot <= fsl;
         end
      end
      fl_cmd_lost <= lost_r;  fl_slot_late <= sll_r;
   end
end

// ===================================================================== streaming
generate if (STREAM) begin : G_str
   // the block table's stream bit, read beside the RAM: it selects the length behind the RAM's output
   (* ram_style = "distributed" *) logic sm [1<<BAW];
   always_ff @(posedge clk) if (bt_we) sm[bt_addr] <= bt_data[BW0];
   assign strm_n = sm[baddr];
   // the pulse table's time-offset field, for the records (a schedule entry carries its own copy)
   (* ram_style = "distributed" *) logic [SIW:0] pto [1<<PAW];
   pulse_t ptw;  assign ptw = pulse_t'(pt_data);
   always_ff @(posedge clk) if (pt_we) pto[pt_addr] <= {ptw.toff_en, ptw.toff};
   assign rqx = {rq_r[7:0], pto[rq_r[7:0]]};

   // ---- header queue: LUT RAM and the next header in a register
   (* ram_style = "distributed" *) logic [39:0] hm [16];
   logic [3:0] hwp, hrp;  logic [4:0] hc;  logic hld, ign1, ign2;
   assign hld = !hh_v && hc != 0;
   always_ff @(posedge clk) begin
      if (sh_we && !ign1 && !ign2) begin hm[hwp] <= sh_dat;  hwp <= hwp + 1'b1; end
      if (hld) begin
         {hh_n, hh_len} <= hm[hrp];  hh_nz <= hm[hrp][39:24] != 0;  hh_v <= 1'b1;  hrp <= hrp + 1'b1;
      end
      if (popH_r) hh_v <= 1'b0;
      hc <= hc + (sh_we && !ign1 && !ign2) - hld;
      sh_room <= hc < 5'd10;
      ign1 <= so_valid;  ign2 <= ign1;        // what the unpacker still sends in the two cycles after an open
      if (rst_i || so_valid) begin hh_v <= 1'b0;  hc <= '0;  hwp <= '0;  hrp <= '0; end
      if (rst_i) begin ign1 <= 1'b1;  ign2 <= 1'b1; end
   end
   logic opset;  logic [3:0] opsi;
   // hrdy_r: the candidates a cycle from now are formed from this header
   assign popH = (aRep && cx_r.st) || (aSucc && Sstr_r);
   always_ff @(posedge clk) begin
      popH_r <= popH;
      hrdy_r <= hh_v && !popH && !popH_r && !opn_r && !opset && !so_valid;
      if (popH) begin hn_r <= hh_n;  nread_r <= nread_r + hh_n; end
      strm_q <= strm_n;
      if (bsrc_r != 2'd0) begin
         Sx_r <= sx_t'(b_q[BWW-1 -: 6]);
         Sstr_r <= strm_q && !({1'b0, bix_r} >= nb_r) && !bstop_r && !btm_r;
      end
      if (aSucc) cx_r <= Sx_r;
      if (bEntC) cx_r <= hWx_r;
      dry_r <= dryn;  dryD_r <= dry_r;
      if (rst_i) begin popH_r <= 1'b0;  hrdy_r <= 1'b0;  nread_r <= '0;  Sstr_r <= 1'b0;  cx_r <= '0;  dry_r <= 1'b0;  dryD_r <= 1'b0; end
   end
   // ---- opening: when no stream iteration is left at the emitter
   assign opset = (aRep && cx_r.op) || (aSucc && Sx_r.op) || (bEntC && hWx_r.op);
   assign opsi  = bEntC ? hWx_r.oi : aSucc ? Sx_r.oi : cx_r.oi;
   always_ff @(posedge clk) begin
      so_valid <= 1'b0;
      nsd_r <= nsd_r + (hand && popH) - (efin && hvS_r);
      if (opset) begin opn_r <= 1'b1;  opi_r <= opsi; end
      else if (opn_r && nsd_r == 0) begin opn_r <= 1'b0;  so_valid <= 1'b1; end
      so_idx <= opi_r;                              // (read only with so_valid)
      if (rst_i) begin opn_r <= 1'b0;  so_valid <= 1'b0;  nsd_r <= '0; end
   end

   // ---- record queue. Three read positions: the emitter's (counts), the entry part's (read with
   // the schedule's place in the pipeline, E3) and the value's (read for E6); an open moves the
   // write position back to the emitter's, so records already emitted keep theirs.
   (* ram_style = "distributed" *) logic [27:0] qe [32];
   (* ram_style = "distributed" *) logic [33:0] qv [32];
   logic [4:0] rwp, rrE, rrL, rrV;  logic [5:0] rc;  logic rwe;
   logic [33:0] vq;  assign vq = qv[rrV];
   assign rwe = sr_we && !ign1 && !ign2;
   always_ff @(posedge clk) begin
      if (rwe) begin qe[rwp] <= sr_dat[27:0];  qv[rwp] <= sr_dat[61:28]; end
      rwp <= rwp + rwe;  rc <= rc + rwe - popR_s;
      rec_v <= rwe || rc > 6'(popR_s);
      sr_room <= 5'(rwp - rrV) < 5'd22 && rc < 6'd22;
      rrE <= rrE + popR_s;
      rq_r <= qe[rrL];  rrL <= rrL + (e2.v && e2.st);
      rrV <= rrV + (e5.v && e5.st);
      ov_val <= vq[33:2];  ov_g <= e5.st && vq[1:0] == 2'd2;  ov_i <= e5.st && vq[1:0] == 2'd3;
      ov_add <= !e5.st ? '0 : (vq[1:0] == 2'd1) ? vq[33:2] : (vq[1:0] == 2'd2) ? {vq[17:2], 16'd0} : '0;
      er_r <= er_r + popR_s;
      wait_r <= !popR_s && (wait_r || (i1.v && cred_r && hvS_r));
      if (so_valid) begin rwp <= rrE;  rc <= '0;  rec_v <= 1'b0; end
      if (rst_i) begin rwp <= '0;  rrE <= '0;  rrL <= '0;  rrV <= '0;  rc <= '0;  rec_v <= 1'b0;  er_r <= '0;  wait_r <= 1'b0; end
   end
   // a record that had to be waited for and starts before it can be in the FIFO: S < t + PIPE
   logic [31:0] dnr_r, uer_r;  logic dcap_r, ucap_r;
   always_ff @(posedge clk) begin
      und_r <= ep[7+EX].v && ep[7+EX].good && ep[7+EX].w && aLe && ep[7+EX].r.S != tA_r && !rst_i;   // S <= tA_r - 1
      tr_u_valid <= und_r && !rst_i;  tr_u_t <= ep[8+EX].t;  tr_u_blk <= ep[8+EX].r.blk;  tr_u_a <= ep[8+EX].r.a;
      tr_y_valid <= dry_r && !dryD_r && i1.v && !rst_i;  tr_y_blk <= last_r ? Si_r : cb_r;
      // the counts at the first late header and the first late record; the earlier of the two is kept
      if (dry_r && !dryD_r && !dcap_r) begin dcap_r <= 1'b1;  dnr_r <= nread_r; end
      if (und_r && !ucap_r) begin ucap_r <= 1'b1;  uer_r <= er_r; end
      if (!su_valid && lt_v && (lt_s.fst || lt_c.fst)) begin
         su_valid <= 1'b1;  su_hdr <= lt_s.fst;  su_t <= lt_t;  su_lo <= lt_s.fst ? lt_s.fa[SAW:0] : lt_c.fa[SAW:0];
      end
      if (rst_i) begin su_valid <= 1'b0;  su_hdr <= 1'b0;  dcap_r <= 1'b0;  ucap_r <= 1'b0; end
   end
   assign su_rec = su_hdr ? dnr_r : uer_r;
   // pragma translate_off
   always @(posedge clk) if (!rst_i) begin
      if (rwe && 5'(rwp - rrV) == 5'd31) $fatal(1, "qick2_player: record queue overflow (t=%0d)", tm_r);
      if (hc > 16) $fatal(1, "qick2_player: header queue overflow (t=%0d)", tm_r);
      if (popH && (!hh_v || opn_r)) $fatal(1, "qick2_player: a stream block entered without its header (t=%0d)", tm_r);
      if (popH && ((aRep ? cd_r.len : Slen_r) != hh_len || (aRep ? nzC_r : nzS_r) != hh_nz))
         $fatal(1, "qick2_player: a stream block entered with another header's length (t=%0d)", tm_r);
      if (so_valid && hvS_r) $fatal(1, "qick2_player: stream opened while entries of the old one are waiting (t=%0d)", tm_r);
   end
   // pragma translate_on
end else begin : G_nostr
   assign strm_n = 1'b0;  assign strm_q = 1'b0;  assign rqx = '0;  assign rq_r = '0;
   assign {hh_v, hh_nz, hh_len, hh_n, hrdy_r, popH, popH_r, hn_r, nread_r, er_r, opn_r, opi_r, nsd_r} = '0;
   assign {dry_r, dryD_r, rec_v, wait_r, ov_add, ov_val, ov_g, ov_i, und_r, Sx_r, cx_r, Sstr_r} = '0;
   assign {so_valid, so_idx, sh_room, sr_room, su_valid, su_hdr, su_t, su_lo, su_rec} = '0;
   assign {tr_y_valid, tr_y_blk, tr_u_valid, tr_u_t, tr_u_blk, tr_u_a} = '0;
end endgenerate

// ===================================================================== traces
always_ff @(posedge clk) begin
   tr_seq_t <= tm_r;
   tr_s_valid <= arr_short;  tr_s_blk <= i1.cb;  tr_s_sched <= i1.ct;
   tr_l_valid <= tl_arr;  tr_l_slot <= i1.ti;
   tr_a_valid <= aF;  tr_a_blk <= cb_r;  tr_a_sched <= D_r;
   tr_am_kind <= !aLast ? 2'd0 : (lk_r == LK_MISSB) ? 2'd1 : (lk_r == LK_MISST) ? 2'd2 : 2'd0;
   tr_am_idx <= (lk_r == LK_MISSB) ? Si_r : cb_r;
   tr_b_valid <= bF;  tr_b_blk <= hb_r;  tr_b_sched <= hT_r;  tr_bm_valid <= bF && hm_r;
   tr_q_n <= q2_n & {QNW{q2_v}};  tr_q_blk <= q2_b;  tr_q_sched <= q2_T;  tr_q_t <= q2_t;
   tr_d_valid <= dF_r;  tr_d_t <= dt_r;  tr_d_blk <= dcb_r;  tr_d_sched <= dD_r;  tr_d_ok <= dOk_r;
   tr_c_kind <= c_kind;  tr_c_t <= c_t;  tr_c_blk <= c_b;  tr_c_idx <= c_idx;  tr_c_S <= c_S;
   tr_g_valid <= gap && i1.v;  tr_g_t <= tm_r;  tr_g_blk <= hz[PIPE-2].b;  tr_g_sched <= hz[PIPE-2].H;
   if (rst_i) begin tr_s_valid <= 0; tr_l_valid <= 0; tr_a_valid <= 0; tr_am_kind <= 0; tr_b_valid <= 0; tr_bm_valid <= 0;
                    tr_q_n <= 0; tr_d_valid <= 0; tr_c_kind <= 0; tr_g_valid <= 0; end
end

assign ps_frame = ps_f0 + ps_incb;
assign st_run = run_r;  assign st_blk = cb_r;  assign st_pending = cqn_r;

// pragma translate_off
// the exact rA countdown (the 28-bit saturating rule the split counter replaces), for the checks
logic signed [RW-1:0] rA_xref;
// accumulators with the reset (as before), compared once a block entry has followed the reset
logic [SW-1:0] acc_x [NS][NL], accS_x [NS][NL], acc_xd [NS][NL];  logic accx_on, accx_on_d;
always_ff @(posedge clk) begin
   for (int i = 0; i < NS; i++) for (int j = 0; j < NL; j++) begin
      accS_x[i][j] <= acc_x[i][j] + step_r[i][j];  acc_xd[i][j] <= acc_x[i][j];
      if (bFa_r[i]) acc_x[i][j] <= '0;
      else if (aRep && rs_r[j]) acc_x[i][j] <= accS_x[i][j];
      else if (aLast && lb_r[j]) acc_x[i][j] <= lbs_r[j] ? step_r[i][j] : accS_x[i][j];
      else if (aLast && lc_r[j]) acc_x[i][j] <= '0;
      if (rst_i) acc_x[i][j] <= '0;
      if (SLIM ? accx_on && accx_on_d && acc_xd[i][j] !== acd[i][j] : accx_on && acc_x[i][j] !== acc_r[i][j])
         $fatal(1, "qick2_player: accumulator %0d/%0d differs from the reset one (t=%0d)", i, j, tm_r);
   end
   if (bF_r) accx_on <= 1'b1;
   if (rst_i) accx_on <= 1'b0;
   accx_on_d <= accx_on;
   if (run_r && !accx_on) $fatal(1, "qick2_player: running without a block entry since reset (t=%0d)", tm_r);
   // no accumulator value is consumed between a reset and the first clearing block entry:
   // accS_r (this cycle: from last cycle's acc_r) is taken under aRep && rs_r or
   // aLast && lb_r && !lbs_r; acc_r goes to the snapshot (sa_r, sb_r) in the cycle sp1_v
   if (!accx_on_d && ((aRep && |rs_r) || (aLast && |(lb_r & ~lbs_r))))
      $fatal(1, "qick2_player: accumulator stepped before its first clear since reset (t=%0d)", tm_r);
   if (!accx_on && sp1_v)
      $fatal(1, "qick2_player: accumulator snapshot before its first clear since reset (t=%0d)", tm_r);
end
always @(posedge clk) begin
   rA_xref <= (rA_xref[RW-1] && !rA_xref[RW-2]) ? rA_xref : rA_xref - 1'b1;
   if (aRep) rA_xref <= c_rep_r;
   if (aSucc) rA_xref <= c_succ_r;
   if (bEnt) rA_xref <= c_cmd_r;
   if (rst_i) rA_xref <= '0;
end
always @(posedge clk)
   if (!rst_i && (rA_r != rA_xref || rA_le(1) != (rA_xref <= 1) || rA_le(2) != (rA_xref <= 2)
                  || rA_le(DK - 1) != (rA_xref <= DK - 1) || rA_eq(1) != (rA_xref == 1)
                  || rA_eq(DK - 1) != (rA_xref == DK - 1)))
      $fatal(1, "qick2_player: split rA counter differs from the exact countdown (t=%0d)", tm_r);
// the loop condition in one stage (as before the two-stage form), and the successor end
// in one add, for the checks
logic condP_r;  logic [TW-1:0] DsP_r, ftx_r;
always @(posedge clk) ftx_r <= ft_q[FSD];
// the command candidate's end count from the stored length itself (not wlm_r), for the check
logic signed [RW-1:0] c_cmdX_r;
always @(posedge clk) c_cmdX_r <= ((SLIM && xv_r[pop_r]) ? $signed({3'b101, xs_r[pop_r][RW-4:0]}) : xs_r[pop_r]) + $signed({4'b0, hl_r[pop_r]}) - 4;
// the decision's index as formed in its own cycle (the one-stage form), for the target checks
logic [LWX-1:0] didxO_r;
always @(posedge clk) if (dF) didxO_r <= didx;
always @(posedge clk) begin condP_r <= rst_i ? 1'b0 : condNow;  DsP_r <= D_r + TW'(Slen_r); end
// the exact countdown, for the checks
logic signed [XTW-1:0] cq_xref [CMDQ];
always @(posedge clk) begin
   for (int i = 0; i < CMDQ; i++) cq_xref[i] <= cq_xref[i] - 1'b1;
   if (arr_ok) cq_xref[ctl_r] <= SLIM ? $signed({1'b0, i1.ct}) - $signed({1'b0, tm_r}) - (KE + 1) : i1.x1;
end
logic signed [RW-1:0] cs_ref [CMDQ];
logic [CMDQ-1:0] cqv_d;
always @(posedge clk) begin for (int i = 0; i < CMDQ; i++) cs_ref[i] <= satx(cq_xref[i]); cqv_d <= cq_v; end
logic hblkD;  always @(posedge clk) hblkD <= hblk;
always @(posedge clk)
   if (!rst_i) begin
      for (int i = 0; i < CMDQ; i++)
         if (!SLIM && cq_v[i] && cqv_d[i] && cs_r[i] != cs_ref[i])
            $fatal(1, "qick2_player: satx of the split counter %0d differs (t=%0d)", i, tm_r);
      for (int i = 0; i < CMDQ; i++)
         if (!SLIM && cq_v[i] && ($signed({cq_hi[i], cq_lo[i]}) != cq_xref[i] || cq_lz[i] != (cq_lo[i] == 0)
                         || cq_hd[i] != cq_hi[i] - 1 || cq_hz[i] != (cq_hi[i] == 0) || cq_heq[i] != (cq_hi[i] == XHB)
                         || cq_hgt[i] != (cq_hi[i] > XHB) || cq_hlt[i] != (cq_hi[i] < -XHB)))
            $fatal(1, "qick2_player: split command counter %0d differs (t=%0d)", i, tm_r);
      if (SLIM) begin
         // the registered times, and the queue's flags and start count against the exact countdown
         for (int k = 0; k < 6; k++) if (i1.v && (k > 0 || i2.v) && tk[k] != t_now + TW'(KE - 2 + k)) $fatal(1, "qick2_player: tk[%0d] is not t_now + KE - 2 + %0d (t=%0d)", k, k, tm_r);
         if (i1.v && tcn != t_now + TW'(CNOTICE)) $fatal(1, "qick2_player: tcn is not t_now + CNOTICE (t=%0d)", tm_r);
         for (int i = 0; i < CMDQ; i++)
            if (cq_v[i] && (cq_due3[i] != (cq_xref[i] <= 2) || cq_due2[i] != (cq_xref[i] <= 1) || cq_z2[i] != (cq_xref[i] == 1)
                            || cq_T[i] != cq_Tm[i]))
               $fatal(1, "qick2_player: queue flags of slot %0d differ from x = %0d (t=%0d)", i, cq_xref[i], tm_r);
         if (bEnt && $signed({cq_xref[ch_r]}) > -(1 << (RW - 3)) && c_cmd_r != RW'(cq_xref[ch_r] + $signed({1'b0, hW_r.len}) - 1))
            $fatal(1, "qick2_player: command entry's end count differs (t=%0d)", tm_r);
         if (Thd != cq_T[ch_r] && cq_v[ch_r]) $fatal(1, "qick2_player: head time read from the RAM differs (t=%0d)", tm_r);
      end
      if (rAle1_r != (rA_r <= 1)) $fatal(1, "qick2_player: registered rA <= 1 differs (t=%0d)", tm_r);
      if ((TD == 0 ? dF_r : dF3_r) && (didx_r != didxO_r || tad_r != TAWX'(cd_r.tbase + didxO_r)))
         $fatal(1, "qick2_player: target index or address differs from the decision's (t=%0d)", tm_r);
      if (c_kindF != c_kind || cq_roomH_r != cq_room_r) $fatal(1, "qick2_player: a pass-M copy differs (t=%0d)", tm_r);
      if (i1.v && i1.cm != ({1'b0, i1.cb} >= nb_r)) $fatal(1, "qick2_player: missing-block flag of the input differs (t=%0d)", tm_r);
      if (run_r && wc_r >= 3 && condC_r != condP_r) $fatal(1, "qick2_player: two-stage loop condition differs (t=%0d)", tm_r);
      if (SlenD_r != Slen_r || (run_r && wc_r >= 3 && D_succ_r != DsP_r))
         $fatal(1, "qick2_player: successor end in two parts differs (t=%0d)", tm_r);
      if (rp[RPN-1].v && rp[RPN-1].endp != BUW'(rp[RPN-1].tabs) + BUW'(rp[RPN-1].dur))
         $fatal(1, "qick2_player: end of pulse formed early differs (t=%0d)", tm_r);
      for (int k = 0; k < 4; k++)
         if (!SLIM && i1.v && i1.dle[k] != (i1.dx <= KE - 1 + k)) $fatal(1, "qick2_player: command flag dx <= KE - 1 + %0d differs (t=%0d)", k, tm_r);
      if (!SLIM && i1.v && i1.dlc != (i1.dx < CNOTICE)) $fatal(1, "qick2_player: command flag dx < CNOTICE differs (t=%0d)", tm_r);
      if (|qzb_r && !(&qzb_r) && $countones(qst) != 1)
         $fatal(1, "qick2_player: queued commands due now are not one run of slots (t=%0d)", tm_r);
      if (!FRM && pr.v && (pr.fwv != fwe_d[FPD][pr.fi] || (pr.fwv && pr.fwd != fwd_d[FPD][pr.fi*PW +: PW])))
         $fatal(1, "qick2_player: frame write selected ahead differs (t=%0d)", tm_r);
      if (!SLIM && i1.v && i1.xsle != (i1.xs <= 0)) $fatal(1, "qick2_player: slot-write flag xs <= 0 differs (t=%0d)", tm_r);
      if (i1.tio != (i1.tv ? NS'(1) << i1.ti : '0)) $fatal(1, "qick2_player: slot-write one-hot differs (t=%0d)", tm_r);
      for (int i = 0; i < NS; i++)
         if (!SLIM && ((e3b.v && trow_r[i] != ring_r[e3b.sid][i]) || (e5.v && rrow_r[i] != ring_r[e5.sid][i])))
            $fatal(1, "qick2_player: snapshot row read ahead differs from the ring (t=%0d)", tm_r);
      for (int i = 0; i < NS; i++)
         if (sidT_r[i] != e3.sid || sidR_r[i] != (EX > 0 ? e4b.sid : e4.sid)) $fatal(1, "qick2_player: ring index copy differs (t=%0d)", tm_r);
      for (int i = 0; i < CMDQ; i++)
         if (!SLIM && cq_v[i] && cq_lz[i] && (cq_hm[i] != cq_hd[i] - 1 || cq_dz[i] != (cq_hd[i] == 0) || cq_deq[i] != (cq_hd[i] == XHB)
                                     || cq_dgt[i] != (cq_hd[i] > XHB) || cq_dlt[i] != (cq_hd[i] < -XHB)))
            $fatal(1, "qick2_player: command counter %0d steps with stale hi - 2 or flags (t=%0d)", i, tm_r);
      if (ctl_oh_r != CMDQ'(1) << ctl_r || cq_room_r != (cqn_r < CMDQ))
         $fatal(1, "qick2_player: registered arrival slot or room differs (t=%0d)", tm_r);
      if (hdV_r != cq_v[ch_r] || (hdV_r && (hdT_r != cq_T[ch_r] || hdB_r != cq_b[ch_r])))
         $fatal(1, "qick2_player: registered queue head differs (t=%0d)", tm_r);
      if (rAlz_r != (rAl_r == 0) || rAhz_r != (rAh_r == 0) || rAhd_r != rAh_r - 1)
         $fatal(1, "qick2_player: split rA counter flags differ (t=%0d)", tm_r);
      if (chW_r != ch_r || chX_r != ch_r || lkD_r != lk_r || lkA_r != lk_r || runH_r != run_r
          || qzb_r != qz_r || qzT_r != qz_r || bFa_r != {NS{bF_r}} || le0p_r != le_r[0] || ltf_v != lt_v)
         $fatal(1, "qick2_player: a replicated register differs from its original (t=%0d)", tm_r);
      if (hmD_r != hm_r || hmC_r != hm_r || hmA_r != hm_r || dhpE_r != dhp_r || dhpA_r != dhp_r || dhpH_r != dhp_r
          || fmnzR_r != fmnz_r || prpL_r != prp_r || prpH_r != prp_r)
         $fatal(1, "qick2_player: a control-register copy differs from its original (t=%0d)", tm_r);
      if (cvA_r != {CMDQ{i1.v && i1.cv}} || roomA_r != {CMDQ{cq_room_r}} || chT_r != ch_r || chT1_r != ch_r + 1'b1)
         $fatal(1, "qick2_player: a queue-control copy differs from its original (t=%0d)", tm_r);
      if (push_r && dv_r[dtp_r]) $fatal(1, "qick2_player: descriptor queue overflow (t=%0d)", tm_r);
      if (aF_r != (i1.v && run_r && dueA_r && !evp_r && room_r && gA_r && !hblkD))
         $fatal(1, "qick2_player: registered boundary decision differs (t=%0d)", tm_r);
      if (bF_r != (i1.v && (!run_r || (aF_r && last_r && lk_r != LK_ENTER)) && vH_r && dueH_r && rdH_r && !evp_r && room_r))
         $fatal(1, "qick2_player: registered command decision differs (t=%0d)", tm_r);
      if (gAn != (!last_r || (isLook ? (dec_e && lrn) : (isFetch ? (((wc_r == 3'd7) ? 3'd7 : wc_r + 1'b1) >= L_MIN) : 1'b1)))
          || hdH != (vHn && dueHn && rdHn) || chB_r != ch_r)
         $fatal(1, "qick2_player: start decision's registered readiness differs (t=%0d)", tm_r);
      if (rAl2_r != (rAl_r <= 2) || (run_r && !cx_r.st && nzC_r != (cd_r.n != 0)))
         $fatal(1, "qick2_player: registered rA low part <= 2 or entry count flag differs (t=%0d)", tm_r);
      if (bEnt && c_cmd_r !== c_cmdX_r) $fatal(1, "qick2_player: command entry's end count not from its word's length (t=%0d)", tm_r);
      if (cnt_f_r > FIFO) $fatal(1, "qick2_player: FIFO overflow (t=%0d)", tm_r);
      if (fmn_r > FIFO - 4) $fatal(1, "qick2_player: FIFO RAM overflow (t=%0d)", tm_r);
      if (SLIM && lt_v && lt_t != ftx_r) $fatal(1, "qick2_player: fault time differs (t=%0d)", tm_r);
      if (!SHORT && fs_q[FSD].v && pr.v && pr.t != ft_q[FSD]) $fatal(1, "qick2_player: fault streams out of step (t=%0d)", tm_r);
   end
// pragma translate_on

endmodule

// An accumulator in a DSP block (its step in the C register): 0 on z, else on e the step (l) or itself plus the step.
module qick2_acc #(parameter W = 32)(input wire clk, input wire z, l, e, w, input wire [W-1:0] c, output wire [W-1:0] p);
(* use_dsp = "yes" *) logic [W-1:0] p_r;  logic [W-1:0] c_r;
always_ff @(posedge clk) begin
   if (w) c_r <= c;
   if (z) p_r <= '0;
   else if (e) p_r <= l ? c_r : p_r + c_r;
end
assign p = p_r;
endmodule
