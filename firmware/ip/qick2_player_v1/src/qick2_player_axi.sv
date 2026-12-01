// qick2_player_axi: the QICK II tone player beside the tProc, in front of one generator
// (axis_sg_b_v1, today's 160-bit wave word). Lab-only, experimental: see
// slab/notes/qick2-player-integration.md.
//
//   s_axi        (s_axi_aclk)  table loads, reset, flags and first fault (register map below)
//   s_cmd_axis   (aclk)        the tProc's wave port for this channel, after its clock crossing
//                              (axis_cdcsync_v1): one player command per word (format below)
//   m_wave_axis  (aclk)        one wave word per pulse start, into the generator's s1_axis
//   t_clk, t_time_abs          the tProc time base: when it leaves zero, the player is reset
//                              and its time restarts (as axis_sg_b_v1's TIME_ZERO = 1)
//
// Player time. t_now = cycles of aclk since tProc time zero + T_OFF. The pulse-start record of
// model cycle t leaves the player at t + P_OUT; its wave word is registered once and reaches
// the generator FIFO; the generator issues it D cycles later (FIFO and issue stage) with its
// sample counter at 16 (cycles since time zero). T_OFF = P_OUT + 1 + D makes that counter
// 16 t at the issue of the pulse of model cycle t, so the generator's phase rule (frequency x
// sample counter + word phase) gives the player's start phase freq x t_abs + frame + phase
// with the word phase frame + phase. D is measured in slab/sim/qick2_player/tb_integ.sv.
//
// Command word (168 bits, the tProc's wave registers: freq [31:0], phase [63:32],
// env [87:64], gain [119:88], length [151:120], conf [167:152]):
//   conf[15]    1: a player command; 0: today's wave word, passed to the generator as
//               sg_translator does (so channel-0 tProc programs keep working; do not mix
//               them with player pulses in one time window: the player does not see them)
//   conf[14:12] op: 0 none, 1 start (block idx, at arrival + CNOTICE), 2 startAt (block idx at T),
//                   3 slot (base of slot idx = data, now), 4 slotAt (slot idx = data for the
//                   iterations starting at or after T), 5 frame (register idx = data),
//                   6 result bits (write enable data[15:0], values data[31:16])
//   conf[11:0]  idx (block, slot or frame register)
//   freq        data
//   phase, env[15:0]  T = {env[15:0], phase} (player time, cycles)
//
// Wave word (axis_signal_gen_v6 format): pinc = frequency, phase = frame + pulse phase,
// addr = envelope, gain, nsamp = ceil(duration / 16) clocks, outsel 0 (product), mode 0,
// stdysel 1 (zero when idle), phrst 0. The generator plays whole clocks from the start clock:
// a start at a sub-clock offset, and (with CHIRP = 1) a frequency or gain ramp, are not
// representable; such pulses set the sticky "unsupported" flag (and are played as whole-clock,
// unramped pulses).
//
// Register map (32-bit words, byte offsets):
//   0x00 CTRL    rw  [0] hold the player in reset (1 after aresetn)
//   0x04 SEL     rw  [2:0] table: 0 pulse, 1 schedule, 2 block, 3 lookup target,
//                    4 slot step (ADDR = slot*4 + level, DATA0), 5 depths (DATA0 nP, DATA1 nS, DATA2 nB)
//   0x08 ADDR    rw
//   0x0C COMMIT  w   write the staged word (DATA0..7, least significant first) to SEL/ADDR
//   0x10 SNAP    w   take a snapshot of the status registers 0x40..
//   0x14 STATUS  r   [0] commit pending, [1] snapshot pending
//   0x20..0x3C DATA0..DATA7 rw
//   snapshot (valid when STATUS[1] = 0 after a SNAP):
//   0x40 FLAGS   r   [0] late [1] overlap [2] stale [3] underrun [4] command lost [5] slot late
//                    [6] wave lost (generator FIFO full) [7] unsupported [8] flags valid
//                    [9] first fault valid [10] first fault is a slot write [12:11] its kind
//                    (0 late, 1 overlap, 2 stale, 3 underrun) [13] its address valid [14] running
//   0x44 FFBLK   r   [7:0] first fault block (or slot) [15:8] current block [23:16] commands queued
//   0x48 FFADDR  r   first fault address
//   0x4C/0x50    r   first fault cycle, low / high
//   0x54/0x58    r   flags as of cycle, low / high
//   0x5C/0x60    r   player time, low / high
//   0x64 NPULSE  r   wave words sent since reset
//   0x68 NCMD    r   command words received since reset
//
// Clock crossings: the staged word, SEL and ADDR are held by software while STATUS[0] is set
// (the driver waits); COMMIT and SNAP are toggles through two-flop synchronisers; the
// snapshot registers are written in aclk only on a request and read after the acknowledge.
`timescale 1ns/1ps
module qick2_player_axi #(
   parameter int CHIRP   = 0,     // ramps (the v6 wave word has none: 0)
   parameter int KE      = 16,
   parameter int D_LEAD  = 24,
   parameter int CNOTICE = 24,
   parameter int FIFO    = 32,
   parameter int LW      = 4,
   parameter int T_OFF   = 0,     // see "Player time"
   parameter int TIME_ZERO = 1    // 1: follow the tProc time base; 0: time from reset
)(
   input  wire          s_axi_aclk,
   input  wire          s_axi_aresetn,
   input  wire [7:0]    s_axi_awaddr,
   input  wire [2:0]    s_axi_awprot,
   input  wire          s_axi_awvalid,
   output reg           s_axi_awready,
   input  wire [31:0]   s_axi_wdata,
   input  wire [3:0]    s_axi_wstrb,
   input  wire          s_axi_wvalid,
   output reg           s_axi_wready,
   output wire [1:0]    s_axi_bresp,
   output reg           s_axi_bvalid,
   input  wire          s_axi_bready,
   input  wire [7:0]    s_axi_araddr,
   input  wire [2:0]    s_axi_arprot,
   input  wire          s_axi_arvalid,
   output reg           s_axi_arready,
   output reg  [31:0]   s_axi_rdata,
   output wire [1:0]    s_axi_rresp,
   output reg           s_axi_rvalid,
   input  wire          s_axi_rready,

   input  wire          aclk,
   input  wire          aresetn,
   input  wire [167:0]  s_cmd_axis_tdata,
   input  wire          s_cmd_axis_tvalid,
   output wire          s_cmd_axis_tready,
   output reg  [159:0]  m_wave_axis_tdata,
   output reg           m_wave_axis_tvalid,
   input  wire          m_wave_axis_tready,

   input  wire          t_clk,
   input  wire [47:0]   t_time_abs
);
localparam int SPC = 16, PW = 32, RF = 16, GW = 16, SW = 32, NF = 2, NS = 4, NL = 3;
localparam int TW = 48, PAW = 8, SAW = 12, BAW = 8, TAW = 8, BIW = 4, SIW = 3;
localparam int NBUS = 1 << BIW;

// ===================================================================== AXI-Lite (s_axi_aclk)
reg  [31:0] ctrl_r, sel_r, addr_r;
reg  [31:0] data_r [8];
reg         c_req = 1'b0, s_req = 1'b0;
(* ASYNC_REG = "TRUE" *) reg c_ack1 = 1'b0, c_ack2 = 1'b0;
(* ASYNC_REG = "TRUE" *) reg s_ack1 = 1'b0, s_ack2 = 1'b0;
reg  [31:0] snap_r [16:26];             // 0x40 .. 0x68, written in aclk
reg         c_ack_t = 1'b0, s_ack_t = 1'b0;   // aclk side
assign s_axi_bresp = 2'b00;
assign s_axi_rresp = 2'b00;
always @(posedge s_axi_aclk) begin
   c_ack1 <= c_ack_t;  c_ack2 <= c_ack1;
   s_ack1 <= s_ack_t;  s_ack2 <= s_ack1;
   if (!s_axi_aresetn) begin
      s_axi_awready <= 1'b0;  s_axi_wready <= 1'b0;  s_axi_bvalid <= 1'b0;
      s_axi_arready <= 1'b0;  s_axi_rvalid <= 1'b0;
      ctrl_r <= 32'd1;  sel_r <= '0;  addr_r <= '0;
   end else begin
      // write: one beat when address and data are both there
      s_axi_awready <= 1'b0;  s_axi_wready <= 1'b0;
      if (s_axi_awvalid && s_axi_wvalid && !s_axi_awready && !s_axi_bvalid) begin
         s_axi_awready <= 1'b1;  s_axi_wready <= 1'b1;  s_axi_bvalid <= 1'b1;
         case (s_axi_awaddr[7:2])
            6'h00: ctrl_r <= s_axi_wdata;
            6'h01: sel_r  <= s_axi_wdata;
            6'h02: addr_r <= s_axi_wdata;
            6'h03: c_req  <= ~c_req;
            6'h04: s_req  <= ~s_req;
            default: if (s_axi_awaddr[7:2] >= 6'h08 && s_axi_awaddr[7:2] < 6'h10)
                        data_r[s_axi_awaddr[4:2]] <= s_axi_wdata;
         endcase
      end
      if (s_axi_bvalid && s_axi_bready) s_axi_bvalid <= 1'b0;
      // read
      s_axi_arready <= 1'b0;
      if (s_axi_arvalid && !s_axi_arready && !s_axi_rvalid) begin
         s_axi_arready <= 1'b1;  s_axi_rvalid <= 1'b1;
         case (s_axi_araddr[7:2])
            6'h00: s_axi_rdata <= ctrl_r;
            6'h01: s_axi_rdata <= sel_r;
            6'h02: s_axi_rdata <= addr_r;
            6'h05: s_axi_rdata <= {30'd0, s_req != s_ack2, c_req != c_ack2};
            default:
               if (s_axi_araddr[7:2] >= 6'h08 && s_axi_araddr[7:2] < 6'h10) s_axi_rdata <= data_r[s_axi_araddr[4:2]];
               else if (s_axi_araddr[7:2] >= 6'd16 && s_axi_araddr[7:2] <= 6'd26) s_axi_rdata <= snap_r[s_axi_araddr[7:2]];
               else s_axi_rdata <= 32'd0;
         endcase
      end
      if (s_axi_rvalid && s_axi_rready) s_axi_rvalid <= 1'b0;
   end
end

// ===================================================================== aclk side
(* ASYNC_REG = "TRUE" *) reg c_rq1 = 1'b0, c_rq2 = 1'b0;
(* ASYNC_REG = "TRUE" *) reg s_rq1 = 1'b0, s_rq2 = 1'b0;
(* ASYNC_REG = "TRUE" *) reg rs1 = 1'b1, rs2 = 1'b1;
reg c_rq3 = 1'b0, s_rq3 = 1'b0;
always @(posedge aclk) begin
   c_rq1 <= c_req;  c_rq2 <= c_rq1;  c_rq3 <= c_rq2;
   s_rq1 <= s_req;  s_rq2 <= s_rq1;  s_rq3 <= s_rq2;
   rs1 <= ctrl_r[0];  rs2 <= rs1;
end
wire commit = c_rq2 != c_rq3;
wire snap   = s_rq2 != s_rq3;

// tProc time zero (as sg_b_top: toggle in t_clk, three flops in aclk)
reg  tz_tog = 1'b0, tz_prev = 1'b0;
always @(posedge t_clk) begin
   tz_prev <= (t_time_abs == 48'd0);
   if ((t_time_abs != 48'd0) && tz_prev) tz_tog <= ~tz_tog;
end
(* ASYNC_REG = "TRUE" *) reg tz_s1 = 1'b0, tz_s2 = 1'b0;
reg tz_s3 = 1'b0;
always @(posedge aclk) begin tz_s1 <= tz_tog; tz_s2 <= tz_s1; tz_s3 <= tz_s2; end
wire tzero = (TIME_ZERO != 0) && (tz_s2 != tz_s3);

reg  [TW-1:0] t_now = TW'(T_OFF);
reg  [1:0]    tz_hold = 2'd0;
reg           prst;
always @(posedge aclk) begin
   t_now <= (tzero || !aresetn) ? TW'(T_OFF) : t_now + 1'b1;
   tz_hold <= tzero ? 2'd3 : (tz_hold != 0 ? tz_hold - 1'b1 : 2'd0);
   prst <= !aresetn || rs2 || tzero || tz_hold != 0;
end

// table writes from the staged word
wire [255:0] stage = {data_r[7], data_r[6], data_r[5], data_r[4], data_r[3], data_r[2], data_r[1], data_r[0]};
reg pt_we, st_we, bt_we, tt_we, sp_we, dp_we;
reg [255:0] wd;  reg [15:0] wa;
always @(posedge aclk) begin
   pt_we <= commit && sel_r[2:0] == 3'd0;  st_we <= commit && sel_r[2:0] == 3'd1;
   bt_we <= commit && sel_r[2:0] == 3'd2;  tt_we <= commit && sel_r[2:0] == 3'd3;
   sp_we <= commit && sel_r[2:0] == 3'd4;  dp_we <= commit && sel_r[2:0] == 3'd5;
   wd <= stage;  wa <= addr_r[15:0];
   if (commit) c_ack_t <= ~c_ack_t;
end

// commands from the tProc
reg          cv;  reg [167:0] cw;
always @(posedge aclk) begin cv <= s_cmd_axis_tvalid && !prst; cw <= s_cmd_axis_tdata; end
assign s_cmd_axis_tready = 1'b1;
wire         pc  = cw[167];               // a player command
wire [2:0]   op  = pc ? cw[166:164] : 3'd0;
wire [11:0]  idx = cw[163:152];
wire [31:0]  dat = cw[31:0];
wire [TW-1:0] tT = {cw[79:64], cw[63:32]};
logic            cmd_valid;  logic [BAW-1:0] cmd_blk;  logic [TW-1:0] cmd_time;
logic [NS-1:0]   slot_we;    logic [NF-1:0]  frame_we;
logic            tslot_valid;
logic [NBUS-1:0] bus_we, bus_wdata;
always_comb begin
   cmd_valid = cv && (op == 3'd1 || op == 3'd2);
   cmd_blk   = idx[BAW-1:0];
   cmd_time  = (op == 3'd1) ? t_now + TW'(CNOTICE) : tT;
   slot_we   = (cv && op == 3'd3) ? NS'(1) << (idx % NS) : '0;
   tslot_valid = cv && op == 3'd4;
   frame_we  = (cv && op == 3'd5) ? NF'(1) << (idx % NF) : '0;
   bus_we    = (cv && op == 3'd6) ? dat[NBUS-1:0] : '0;
   bus_wdata = dat[16 +: NBUS];
end

// ===================================================================== the player
wire          ps_valid;  wire [TW-1:0] ps_t;  wire [3:0] ps_sub;
wire [PW-1:0] ps_freq, ps_phase, ps_frame, ps_q;  wire [SW-1:0] ps_ph0, ps_gain, ps_dur;
wire [15:0]   ps_env;    wire [PW+RF-1:0] ps_frate;  wire [GW+RF-1:0] ps_grate;
wire          fl_valid, fl_late, fl_overlap, fl_stale, fl_underrun, fl_cmd_lost, fl_slot_late;
wire [TW-1:0] fl_t, ff_t;
wire          ff_valid, ff_addr_valid, ff_slot;  wire [1:0] ff_kind;  wire [BAW-1:0] ff_blk;
wire [SAW+1:0] ff_addr;
wire          st_run;  wire [BAW-1:0] st_blk;  wire [3:0] st_pending;
qick2_player #(.SPC(SPC), .PW(PW), .RF(RF), .GW(GW), .SW(SW), .NF(NF), .NS(NS), .NL(NL),
               .CHIRP(CHIRP), .LW(LW), .KE(KE), .D_LEAD(D_LEAD), .CNOTICE(CNOTICE), .FIFO(FIFO),
               .TW(TW), .PAW(PAW), .SAW(SAW), .BAW(BAW), .TAW(TAW), .BIW(BIW), .SIW(SIW)) player (
   .clk(aclk), .rst(prst), .t_now(t_now),
   .pt_we(pt_we), .pt_addr(wa[PAW-1:0]), .pt_data(wd),
   .st_we(st_we), .st_addr(wa[SAW-1:0]), .st_data(wd),
   .bt_we(bt_we), .bt_addr(wa[BAW-1:0]), .bt_data(wd),
   .tt_we(tt_we), .tt_addr(wa[TAW-1:0]), .tt_data(wd),
   .sp_we(sp_we), .sp_slot(wa[4:2]), .sp_lvl(wa[1:0]), .sp_data(wd[SW-1:0]),
   .dp_we(dp_we), .dp_np(wd[PAW:0]), .dp_ns(wd[32 +: SAW+1]), .dp_nb(wd[64 +: BAW+1]),
   .cmd_valid(cmd_valid), .cmd_blk(cmd_blk), .cmd_time(cmd_time),
   .slot_we(slot_we), .slot_wdata({NS{dat}}),
   .tslot_valid(tslot_valid), .tslot_idx(idx[SIW-1:0]), .tslot_data(dat), .tslot_time(tT),
   .frame_we(frame_we), .frame_wdata({NF{dat}}),
   .bus_we(bus_we), .bus_wdata(bus_wdata),
   .ps_valid(ps_valid), .ps_t(ps_t), .ps_sub(ps_sub), .ps_tabs(), .ps_freq(ps_freq),
   .ps_phase(ps_phase), .ps_frame(ps_frame), .ps_ph0(ps_ph0), .ps_gain(ps_gain), .ps_env(ps_env),
   .ps_dur(ps_dur), .ps_frate(ps_frate), .ps_grate(ps_grate), .ps_q(ps_q), .ps_sched(),
   .ps_blk(), .ps_addr(), .ps_pulse(), .ps_prev_end(),
   .fl_valid(fl_valid), .fl_t(fl_t), .fl_late(fl_late), .fl_overlap(fl_overlap), .fl_stale(fl_stale),
   .fl_underrun(fl_underrun), .fl_cmd_lost(fl_cmd_lost), .fl_slot_late(fl_slot_late),
   .ff_valid(ff_valid), .ff_kind(ff_kind), .ff_t(ff_t), .ff_blk(ff_blk),
   .ff_addr_valid(ff_addr_valid), .ff_addr(ff_addr), .ff_slot(ff_slot),
   .st_run(st_run), .st_blk(st_blk), .st_pending(st_pending),
   .tr_l_valid(), .tr_l_slot(), .tr_s_valid(), .tr_s_blk(), .tr_s_sched(), .tr_seq_t(),
   .tr_a_valid(), .tr_a_blk(), .tr_a_sched(), .tr_am_kind(), .tr_am_idx(),
   .tr_b_valid(), .tr_b_blk(), .tr_b_sched(), .tr_bm_valid(), .tr_q_n(), .tr_q_blk(), .tr_q_sched(), .tr_q_t(),
   .tr_d_valid(), .tr_d_t(), .tr_d_blk(), .tr_d_sched(), .tr_d_ok(),
   .tr_c_kind(), .tr_c_t(), .tr_c_blk(), .tr_c_idx(), .tr_c_S(),
   .tr_g_valid(), .tr_g_t(), .tr_g_blk(), .tr_g_sched());

// ===================================================================== wave words
reg wave_lost = 1'b0, unsup = 1'b0;
reg [31:0] npulse = '0, ncmd = '0;
wire pass = cv && !pc;                   // today's wave word (sg_translator's mapping)
always @(posedge aclk) begin
   m_wave_axis_tvalid <= (ps_valid && !prst) || pass;
   m_wave_axis_tdata  <= '0;
   if (ps_valid) begin
      m_wave_axis_tdata[31:0]    <= ps_freq;
      m_wave_axis_tdata[63:32]   <= ps_frame + ps_ph0[PW-1:0];
      m_wave_axis_tdata[79:64]   <= ps_env;
      m_wave_axis_tdata[111:96]  <= ps_gain[15:0];
      m_wave_axis_tdata[143:128] <= (ps_dur == 0) ? 16'd1 : 16'((ps_dur + SW'(SPC - 1)) / SPC);
      m_wave_axis_tdata[147]     <= 1'b1;
   end else begin
      m_wave_axis_tdata[63:0]    <= cw[63:0];         // freq, phase
      m_wave_axis_tdata[79:64]   <= cw[79:64];        // addr
      m_wave_axis_tdata[111:96]  <= cw[103:88];       // gain
      m_wave_axis_tdata[143:128] <= cw[135:120];      // nsamp
      m_wave_axis_tdata[148:144] <= cw[156:152];      // phrst, stdysel, mode, outsel
   end
   if (prst) begin wave_lost <= 1'b0; unsup <= 1'b0; npulse <= '0; ncmd <= '0; end
   else begin
      if (m_wave_axis_tvalid && !m_wave_axis_tready) wave_lost <= 1'b1;
      if (ps_valid && pass) wave_lost <= 1'b1;        // a passed word in a pulse's cycle: dropped
      if (ps_valid && (ps_sub != 0 || ps_frate != 0 || ps_grate != 0)) unsup <= 1'b1;
      npulse <= npulse + m_wave_axis_tvalid;
      ncmd   <= ncmd + cv;
   end
end

// ===================================================================== snapshot
always @(posedge aclk) begin
   if (snap) begin
      snap_r[16] <= {17'd0, st_run, ff_addr_valid, ff_kind, ff_slot, ff_valid, fl_valid, unsup, wave_lost,
                     fl_slot_late, fl_cmd_lost, fl_underrun, fl_stale, fl_overlap, fl_late};
      snap_r[17] <= {8'd0, 4'd0, st_pending, st_blk, ff_blk};
      snap_r[18] <= 32'(ff_addr);
      snap_r[19] <= ff_t[31:0];   snap_r[20] <= 32'(ff_t[TW-1:32]);
      snap_r[21] <= fl_t[31:0];   snap_r[22] <= 32'(fl_t[TW-1:32]);
      snap_r[23] <= t_now[31:0];  snap_r[24] <= 32'(t_now[TW-1:32]);
      snap_r[25] <= npulse;       snap_r[26] <= ncmd;
      s_ack_t <= ~s_ack_t;
   end
end
endmodule
