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
//                   6 result bits (write enable data[15:0], values data[31:16]),
//                   7 (FRAMES = 1) prepared value idx = data: k a frame, 8 + k its rate (for every NFRAMES); used
//                   by the next pulse with the load flag
//                   FRAMES = 1: ops 5 and 7 for a frame k >= NFRAMES change nothing and set "unsupported"
//   conf[11:0]  idx (block, slot or frame register); for startAt and slotAt, idx[11] = 1 says
//               T is tProc time (cycles of t_clk since time zero), converted to player time
//               ceil(TP_NUM T / TP_DEN) (qick2_tconv below); the index is idx[10:0]
//   freq        data
//   phase, env[15:0]  T = {env[15:0], phase} (player time, cycles; or tProc time, above)
//
// Every command reaches the player CMD_LAT cycles after its beat on s_cmd_axis (a beat taken
// while t_now = v is the player's input of model cycle v + CMD_LAT): one input register, the
// time conversion (all commands, so they stay in order) and one register in front of the
// player. A start (op 1) is due at that model cycle + CNOTICE.
//
// Wave word (axis_signal_gen_v6 format): pinc = frequency, phase = frame + pulse phase,
// addr = envelope, gain, nsamp = ceil(duration / 16) clocks, outsel 0 (product), mode 0,
// stdysel 1 (zero when idle), phrst 0. The generator plays whole clocks from the start clock:
// a start at a sub-clock offset, and (with CHIRP = 1) a frequency or gain ramp, are not
// representable; such pulses set the sticky "unsupported" flag (and are played as whole-clock,
// unramped pulses).
//
// RAMP_WORD = 1 (with CHIRP = 1; QICK II option [player] chirp = true): the wave word is 240
// bits, the v6 word plus grate [191:160] (ps_grate, signed GW+RF bits) and frate [239:192]
// (ps_frate, PW+RF bits), for axis_sg_b_v1 built with RAMPS = 1, which plays both ramps.
// Then only a sub-clock start sets "unsupported". RAMP_WORD = 0: the 160-bit word as above.
//
// Register map (32-bit words, byte offsets):
//   0x00 CTRL    rw  [0] hold the player in reset (1 after aresetn)
//   0x04 SEL     rw  [2:0] table: 0 pulse, 1 schedule, 2 block, 3 lookup target,
//                    4 slot step (ADDR = slot*4 + level, DATA0), 5 depths (DATA0 nP, DATA1 nS, DATA2 nB),
//                    6 (FRAMES = 1) prepared value ADDR (as command op 7; ignored for k >= NFRAMES), DATA0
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
//   With STREAM = 1 (0 otherwise), also of the snapshot:
//   0x6C STREAM  r   [0] a header or record came too late (sticky) [1] it was a header [2] a word that should be
//                    a header is not [3] ready to start [16:4] words in the ring [31:17] unused
//   0x70 SULO    r   which record (or, for a header, the first record of its segment), low 13 bits;
//   0x74 SUREC   r   the record is the largest number up to this whose low 13 bits are SULO (counted from the reset)
//   0x78/0x7C    r   its cycle, low / high
//
//   With FRAMES = 1 (0 otherwise), also of the snapshot:
//   0x80..0x9C   r   frames 0..7 as they were 5 cycles before the player time in 0x5C (before that cycle's changes);
//                    0 for k >= NFRAMES
//
//   0x18 INFO    r   [7:0] T_OFF [15:8] CNOTICE [23:16] KE [31:24] CMD_LAT
//   0x1C TPRATIO r   [15:0] TP_NUM [31:16] TP_DEN (player cycles per tProc cycles)
//
// Clock crossings (s_axi_aclk, t_clk and aclk are asynchronous; the project declares them so):
// the staged word, SEL and ADDR are held by software while STATUS[0] is set (the driver
// waits); COMMIT and SNAP are toggles through two-flop synchronisers; COMMIT takes the staged
// word CDLY aclk cycles after its synchroniser (margin for the unconstrained data routes,
// 4 cycles = 6.7 ns at 599 MHz); the snapshot registers are written in aclk only on a
// request and read after the acknowledge (two s_axi_aclk flops, then the AXI read).
// The tProc time zero is a toggle in t_clk through two flops in aclk.
`timescale 1ns/1ps
module qick2_player_axi #(
   parameter int CHIRP   = 0,     // ramps (the v6 wave word has none: 0)
   parameter int KE      = 16,
   parameter int D_LEAD  = 24,
   parameter int CNOTICE = 24,
   parameter int FIFO    = 32,
   parameter int LW      = 4,
   parameter int T_OFF   = 0,     // see "Player time"
   parameter int TIME_ZERO = 1,   // 1: follow the tProc time base; 0: time from reset
   parameter int TP_NUM  = 1,     // aclk / t_clk = TP_NUM / TP_DEN (tProc-time commands)
   parameter int TP_DEN  = 1,
   parameter int CMDQ    = 8,     // pending startAt commands (power of two, 8..128); more are dropped (cmd_lost)
   parameter int RAMP_WORD = 0,   // 1: 240-bit wave word with frate and grate (above; needs CHIRP = 1)
   parameter bit SLIM    = 1'b0,  // 1: fewer LUTs, same behaviour (qick2_player SLIM); DATA0..7 read back as 0, and with
                                  // CHIRP = 0 the player's P_OUT is 6: T_OFF is 9 less than with SLIM = 0
   parameter bit PASS    = 1'b1,  // 0: today's wave words (conf[15] = 0) are not passed to the generator: they are
                                  // dropped and set "unsupported". Needed with axis_sg_b_v1 SLIM = 1
   parameter bit STREAM  = 1'b0,  // 1: stream blocks (qick2_player STREAM; needs SLIM): block words of 151 bits, ports s?_*
   parameter bit FRAMES  = 1'b0,  // 1: NFRAMES frames with rates, preload and readback (qick2_player FRM; needs SLIM, CHIRP = 0);
                                  // pulse words two bits longer; a pulse of duration 0 only updates its frame
   parameter int NFRAMES = 8,     // FRAMES = 1: frames of this tone, 1..8. A pulse in a frame k >= NFRAMES reads 0, changes no
                                  // frame and sets "unsupported"
   parameter bit FOLLOW  = 1'b0,  // 1: slot writes also from the ports fo_*
   parameter bit BITS    = 1'b0,  // 1: result bits also from ports ro_we, ro_wd (aclk; q2_bits), beside command op 6; a
                                  // bit written by both in one cycle takes the port's value
   parameter int WW      = RAMP_WORD ? 240 : 160   // wave word width (derived; do not set)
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
   output reg  [WW-1:0] m_wave_axis_tdata,
   output reg           m_wave_axis_tvalid,
   input  wire          m_wave_axis_tready,

   input  wire          t_clk,
   input  wire [47:0]   t_time_abs,
   input  wire          fo_v,              // FOLLOW = 1: a slot write from q2_follow (aclk): slot, value. Taken in the first cycle without a
   input  wire [2:0]    fo_i,              // command; a second one that comes before replaces it
   input  wire [31:0]   fo_d,
   input  wire [15:0]   ro_we,             // BITS = 1: result-bit writes from the readouts, one per bit
   input  wire [15:0]   ro_wd,

   // streaming (STREAM = 1; to q2_stream_ch, aclk)
   output wire          st_rst,            // the player is in reset: close the stream
   output wire          so_valid,
   output wire [3:0]    so_idx,
   input  wire          sh_we,
   input  wire [39:0]   sh_dat,
   output wire          sh_room,
   input  wire          sr_we,
   input  wire [61:0]   sr_dat,
   output wire          sr_room,
   input  wire          st_rdy,
   input  wire          st_ferr,
   input  wire [12:0]   st_lvl
);
localparam int SPC = 16, PW = 32, RF = 16, GW = 16, SW = 32, NF = FRAMES ? NFRAMES : 2, NS = 4, NL = 3;
localparam int TW = 48, PAW = 8, SAW = 12, BAW = 8, TAW = 8, BIW = 4, SIW = 3;
localparam int NBUS = 1 << BIW;
function automatic int tconv_ctz(input int x);
   int n = 0;
   while (x > 1 && (x % 2) == 0) begin x = x / 2; n++; end
   return n;
endfunction
function automatic int tconv_lat(input int num, input int den, input int tw, input int sps);
   int dodd, rb, db, nd;
   dodd = den >> tconv_ctz(den);
   if (dodd == 1) return 2;
   rb = $clog2(dodd);  db = 6 - rb;
   nd = (tw - tconv_ctz(den) + db - 1) / db;
   return (nd + sps - 1) / sps + 2;
endfunction
localparam int CDLY = 4;                          // extra aclk cycles before a commit is taken
localparam int TCSPS = 3;                         // qick2_tconv: division steps per stage
localparam int CMD_LAT = tconv_lat(TP_NUM, TP_DEN, TW, TCSPS) + 2;

// ===================================================================== AXI-Lite (s_axi_aclk)
reg  [31:0] ctrl_r, sel_r, addr_r;
reg  [31:0] data_r [8];
reg         c_req = 1'b0, s_req = 1'b0;
(* ASYNC_REG = "TRUE" *) reg c_ack1 = 1'b0, c_ack2 = 1'b0;
(* ASYNC_REG = "TRUE" *) reg s_ack1 = 1'b0, s_ack2 = 1'b0;
reg  [31:0] snap_r [16:39];             // 0x40 .. 0x68 (STREAM: .. 0x7C; FRAMES: 0x80 .. 0x9C), written in aclk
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
            6'h06: s_axi_rdata <= {8'(CMD_LAT), 8'(KE), 8'(CNOTICE), 8'(T_OFF)};
            6'h07: s_axi_rdata <= {16'(TP_DEN), 16'(TP_NUM)};
            default:
               if (s_axi_araddr[7:2] >= 6'h08 && s_axi_araddr[7:2] < 6'h10) s_axi_rdata <= SLIM ? 32'd0 : data_r[s_axi_araddr[4:2]];
               else if (s_axi_araddr[7:2] >= 6'd16 && s_axi_araddr[7:2] <= (STREAM ? 6'd31 : 6'd26)) s_axi_rdata <= snap_r[s_axi_araddr[7:2]];
               else if (FRAMES && s_axi_araddr[7:5] == 3'b100) s_axi_rdata <= snap_r[s_axi_araddr[7:2]];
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
reg [CDLY:0] c_dl = '0;
always @(posedge aclk) begin
   c_rq1 <= c_req;  c_rq2 <= c_rq1;  c_rq3 <= c_rq2;
   s_rq1 <= s_req;  s_rq2 <= s_rq1;  s_rq3 <= s_rq2;
   rs1 <= ctrl_r[0];  rs2 <= rs1;
   c_dl <= {c_dl[CDLY-1:0], c_rq2 != c_rq3};
end
wire commit = c_dl[CDLY];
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
(* keep = "true", dont_touch = "true" *) reg prstP, prstS;     // copies: the player's, the stream channel's (it can be far away)
always @(posedge aclk) begin
   t_now <= (tzero || !aresetn) ? TW'(T_OFF) : t_now + 1'b1;
   tz_hold <= tzero ? 2'd3 : (tz_hold != 0 ? tz_hold - 1'b1 : 2'd0);
   prst <= !aresetn || rs2 || tzero || tz_hold != 0;
   prstP <= !aresetn || rs2 || tzero || tz_hold != 0;  prstS <= !aresetn || rs2 || tzero || tz_hold != 0;
end

// table writes from the staged word
wire [255:0] stage = {data_r[7], data_r[6], data_r[5], data_r[4], data_r[3], data_r[2], data_r[1], data_r[0]};
reg pt_we, st_we, bt_we, tt_we, sp_we, dp_we;
reg [255:0] wd;  reg [15:0] wa;
// copies of the write address, one per table (each RAM gets its own drivers)
(* keep = "true", dont_touch = "true" *) reg [15:0] waP, waS, waB, waT;
always @(posedge aclk) begin
   pt_we <= commit && sel_r[2:0] == 3'd0;  st_we <= commit && sel_r[2:0] == 3'd1;
   bt_we <= commit && sel_r[2:0] == 3'd2;  tt_we <= commit && sel_r[2:0] == 3'd3;
   sp_we <= commit && sel_r[2:0] == 3'd4;  dp_we <= commit && sel_r[2:0] == 3'd5;
   wd <= stage;  wa <= addr_r[15:0];  waP <= addr_r[15:0];  waS <= addr_r[15:0];  waB <= addr_r[15:0];  waT <= addr_r[15:0];
   if (commit) c_ack_t <= ~c_ack_t;
end

// commands from the tProc: an input register, the time conversion (every command, so they
// keep their order and spacing), a register in front of the player
reg          cv;  reg [167:0] cw;
always @(posedge aclk) begin cv <= s_cmd_axis_tvalid && !prst; cw <= s_cmd_axis_tdata; end
assign s_cmd_axis_tready = 1'b1;
wire         pc  = cw[167];               // a player command
wire [2:0]   op0 = cw[166:164];
wire [11:0]  idx0 = cw[163:152];
wire [TW-1:0] tT = {cw[79:64], cw[63:32]};
typedef struct packed { logic v; logic [2:0] op; logic tp; logic [10:0] idx; logic [31:0] dat; } cmd_t;
cmd_t c0, c1;
wire [TW-1:0] tT1, tC1;
assign c0 = '{v: cv && pc, op: op0, tp: idx0[11] && (op0 == 3'd2 || op0 == 3'd4), idx: idx0[10:0], dat: cw[31:0]};
qick2_tconv #(.TW(TW), .NUM(TP_NUM), .DEN(TP_DEN), .SPS(TCSPS), .XW($bits(cmd_t) + TW)) tconv (
   .clk(aclk), .tin(tT), .xin({c0, tT}), .tout(tC1), .xout({c1, tT1}));
// t_now + CNOTICE + 1 as of the cycle the player takes the command (a start's time)
reg  [TW-1:0] tcn_r;
always @(posedge aclk) tcn_r <= t_now + TW'(CNOTICE + 2);
logic            cmd_valid;  logic [BAW-1:0] cmd_blk;  logic [TW-1:0] cmd_time;
logic [NS-1:0]   slot_we;    logic [NF-1:0]  frame_we;
logic            tslot_valid; logic [SIW-1:0] tslot_idx;  logic [TW-1:0] tslot_time;
logic [31:0]     dat;
logic [NBUS-1:0] bus_we, bus_wdata;
// prepared frames and rates: from a command, or (a cycle without one) from the registers
logic            nofr = 1'b0;                      // a command for a frame that is not there
logic            fp_we = 1'b0, fpx = 1'b0;  logic [3:0] fp_idx, fpx_i;  logic [31:0] fp_data, fpx_d;
always_ff @(posedge aclk) if (FRAMES) begin
   fp_we <= (c1.v && c1.op == 3'd7) ? c1.idx < 11'd16 : fpx;
   nofr  <= c1.v && ((c1.op == 3'd5 && c1.idx >= 11'(NF)) || (c1.op == 3'd7 && (c1.idx >= 11'd16 || 4'(c1.idx[2:0]) >= 4'(NF))));
   if (c1.v && c1.op == 3'd7) begin fp_idx <= c1.idx[3:0];  fp_data <= c1.dat; end
   else begin fp_idx <= fpx_i;  fp_data <= fpx_d;  fpx <= 1'b0; end
   if (commit && sel_r[2:0] == 3'd6) begin fpx <= 1'b1;  fpx_i <= addr_r[3:0];  fpx_d <= data_r[0]; end
end
logic fp = 1'b0;  logic [2:0] fir;  logic [31:0] fdr;                   // q2_follow's slot write, waiting for a cycle without a command
always_ff @(posedge aclk) if (FOLLOW) begin
   fp <= (fo_v || (fp && c1.v)) && !prstS;
   if (fo_v) begin fir <= fo_i;  fdr <= fo_d; end
end
always_ff @(posedge aclk) begin
   cmd_valid   <= c1.v && (c1.op == 3'd1 || c1.op == 3'd2);
   cmd_blk     <= c1.idx[BAW-1:0];
   cmd_time    <= (c1.op == 3'd1) ? tcn_r : (c1.tp ? tC1 : tT1);
   slot_we     <= (c1.v && c1.op == 3'd3) ? NS'(1) << (c1.idx % NS) : (FOLLOW && fp && !c1.v) ? NS'(1) << (fir % NS) : '0;
   tslot_valid <= c1.v && c1.op == 3'd4;
   tslot_idx   <= c1.idx[SIW-1:0];
   tslot_time  <= c1.tp ? tC1 : tT1;             // (= cmd_time when tslot_valid: TS_CMD, SLIM)
   frame_we    <= (c1.v && c1.op == 3'd5) ? (FRAMES ? (c1.idx < 11'(NF) ? NF'(1) << c1.idx[2:0] : '0) : NF'(1) << (c1.idx % NF)) : '0;
   bus_we      <= ((c1.v && c1.op == 3'd6) ? c1.dat[NBUS-1:0] : '0) | (BITS ? NBUS'(ro_we) : '0);
   for (int j = 0; j < NBUS; j++) bus_wdata[j] <= (BITS && ro_we[j]) ? ro_wd[j] : c1.dat[16 + j];
   dat         <= (FOLLOW && !c1.v) ? 32'(fdr) : c1.dat;
end

// ===================================================================== the player
wire          ps_valid, ps_upd, ps_nofr;  wire [NF*PW-1:0] frm_q;  wire [TW-1:0] ps_t;  wire [3:0] ps_sub;
wire [PW-1:0] ps_freq, ps_phase, ps_f0, ps_incb, ps_q;  wire [SW-1:0] ps_ph0, ps_gain, ps_dur;
wire [15:0]   ps_env;    wire [PW+RF-1:0] ps_frate;  wire [GW+RF-1:0] ps_grate;
wire          fl_valid, fl_late, fl_overlap, fl_stale, fl_underrun, fl_cmd_lost, fl_slot_late;
wire [TW-1:0] fl_t, ff_t;
wire          ff_valid, ff_addr_valid, ff_slot;  wire [1:0] ff_kind;  wire [BAW-1:0] ff_blk;
wire [SAW+1:0] ff_addr;
wire          su_valid, su_hdr;  wire [TW-1:0] su_t;  wire [SAW:0] su_lo;  wire [31:0] su_rec;
assign st_rst = prstS;
wire          st_run;  wire [BAW-1:0] st_blk;  wire [$clog2(CMDQ + 1)-1:0] st_pending;
qick2_player #(.TS_CMD(SLIM), .SPC(SPC), .PW(PW), .RF(RF), .GW(GW), .SW(SW), .NF(NF), .NS(NS), .NL(NL),
               .CHIRP(CHIRP), .LW(LW), .KE(KE), .D_LEAD(D_LEAD), .CNOTICE(CNOTICE), .FIFO(FIFO),
               .TW(TW), .PAW(PAW), .SAW(SAW), .BAW(BAW), .TAW(TAW), .BIW(BIW), .SIW(SIW), .FRM(FRAMES), .FIW(FRAMES ? 4 : 2), .CMDQ(CMDQ), .SLIM(SLIM), .STREAM(STREAM)) player (
   .so_valid(so_valid), .so_idx(so_idx), .sh_we(sh_we), .sh_dat(sh_dat), .sh_room(sh_room),
   .sr_we(sr_we), .sr_dat(sr_dat), .sr_room(sr_room),
   .su_valid(su_valid), .su_hdr(su_hdr), .su_t(su_t), .su_lo(su_lo), .su_rec(su_rec),
   .tr_y_valid(), .tr_y_blk(), .tr_u_valid(), .tr_u_t(), .tr_u_blk(), .tr_u_a(),
   .clk(aclk), .rst(prstP), .t_now(t_now),
   .pt_we(pt_we), .pt_addr(waP[PAW-1:0]), .pt_data(wd),
   .st_we(st_we), .st_addr(waS[SAW-1:0]), .st_data(wd),
   .bt_we(bt_we), .bt_addr(waB[BAW-1:0]), .bt_data(wd),
   .tt_we(tt_we), .tt_addr(waT[TAW-1:0]), .tt_data(wd),
   .sp_we(sp_we), .sp_slot(wa[4:2]), .sp_lvl(wa[1:0]), .sp_data(wd[SW-1:0]),
   .dp_we(dp_we), .dp_np(wd[PAW:0]), .dp_ns(wd[32 +: SAW+1]), .dp_nb(wd[64 +: BAW+1]),
   .cmd_valid(cmd_valid), .cmd_blk(cmd_blk), .cmd_time(cmd_time),
   .slot_we(slot_we), .slot_wdata({NS{dat}}),
   .tslot_valid(tslot_valid), .tslot_idx(tslot_idx), .tslot_data(dat), .tslot_time(tslot_time),
   .frame_we(frame_we), .frame_wdata({NF{dat}}),
   .fp_we(fp_we), .fp_idx(fp_idx), .fp_data(fp_data), .frm_q(frm_q), .ps_upd(ps_upd), .ps_nofr(ps_nofr),
   .bus_we(bus_we), .bus_wdata(bus_wdata),
   .ps_valid(ps_valid), .ps_t(ps_t), .ps_sub(ps_sub), .ps_tabs(), .ps_freq(ps_freq),
   .ps_phase(ps_phase), .ps_frame(), .ps_f0(ps_f0), .ps_incb(ps_incb), .ps_ph0(ps_ph0), .ps_gain(ps_gain), .ps_env(ps_env),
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
wire pass = PASS && cv && !pc;                   // today's wave word (sg_translator's mapping)
always @(posedge aclk) begin : WAVE
   logic [239:0] w;                      // the 240-bit word; the low WW bits leave
   w = '0;
   if (ps_valid || !PASS) begin
      w[31:0]    = ps_freq;
      w[63:32]   = ps_f0 + ps_incb + ps_ph0[PW-1:0];   // (one three-input adder)
      w[79:64]   = ps_env;
      w[111:96]  = ps_gain[15:0];
      w[143:128] = (ps_dur == 0) ? 16'd1 : 16'((ps_dur + SW'(SPC - 1)) / SPC);
      w[147]     = 1'b1;
      if (RAMP_WORD) begin
         w[191:160] = 32'(ps_grate);
         w[239:192] = 48'(ps_frate);
      end
   end else begin
      w[63:0]    = cw[63:0];              // freq, phase
      w[79:64]   = cw[79:64];             // addr
      w[111:96]  = cw[103:88];            // gain
      w[143:128] = cw[135:120];           // nsamp
      w[148:144] = cw[156:152];           // phrst, stdysel, mode, outsel
   end
   m_wave_axis_tvalid <= (ps_valid && !ps_upd && !prst) || pass;
   m_wave_axis_tdata  <= w[WW-1:0];
   if (prst) begin wave_lost <= 1'b0; unsup <= 1'b0; npulse <= '0; ncmd <= '0; end
   else begin
      if (m_wave_axis_tvalid && !m_wave_axis_tready) wave_lost <= 1'b1;
      if (ps_valid && pass) wave_lost <= 1'b1;        // a passed word in a pulse's cycle: dropped
      if (ps_valid && (ps_sub != 0 || (!RAMP_WORD && (ps_frate != 0 || ps_grate != 0)))) unsup <= 1'b1;
      if (!PASS && cv && !pc) unsup <= 1'b1;
      if (FRAMES && ((ps_valid && ps_nofr) || nofr)) unsup <= 1'b1;
      // counts: the valid bit as the enable, not as the adder's carry-in (cv -> ncmd ran
      // through the whole carry chain)
      if (m_wave_axis_tvalid) npulse <= npulse + 1'b1;
      if (cv) ncmd <= ncmd + 1'b1;
   end
end

// ===================================================================== snapshot
always @(posedge aclk) begin
   if (snap) begin
      snap_r[16] <= {17'd0, st_run, ff_addr_valid, ff_kind, ff_slot, ff_valid, fl_valid, unsup, wave_lost,
                     fl_slot_late, fl_cmd_lost, fl_underrun, fl_stale, fl_overlap, fl_late};
      snap_r[17] <= {8'd0, 8'(st_pending), st_blk, ff_blk};
      snap_r[18] <= 32'(ff_addr);
      snap_r[19] <= ff_t[31:0];   snap_r[20] <= 32'(ff_t[TW-1:32]);
      snap_r[21] <= fl_t[31:0];   snap_r[22] <= 32'(fl_t[TW-1:32]);
      snap_r[23] <= t_now[31:0];  snap_r[24] <= 32'(t_now[TW-1:32]);
      snap_r[25] <= npulse;       snap_r[26] <= ncmd;
      if (STREAM) begin
         snap_r[27] <= {15'd0, st_lvl, st_rdy, st_ferr, su_hdr, su_valid};
         snap_r[28] <= 32'(su_lo);   snap_r[29] <= su_rec;
         snap_r[30] <= su_t[31:0];   snap_r[31] <= 32'(su_t[TW-1:32]);
      end
      if (FRAMES) for (int k = 0; k < 8; k++) snap_r[32 + k] <= 32'({32'd0, frm_q} >> (PW*k));
      s_ack_t <= ~s_ack_t;
   end
end
endmodule

// ===================================================================================
// qick2_tconv: tProc time -> player time, T = ceil(NUM * Tp / DEN) (both clocks restart at
// the same time zero; NUM / DEN = player clock / tProc time clock, e.g. 599.04 / 430.08 =
// 39 / 28). Tp = DEN q + r: T = NUM q + ceil(NUM r / DEN). The division by DEN's odd part
// is digit-serial, most significant digit first, DB = 6 - RB bits per step (RB: remainder
// bits), so each step is one LUT level; SPS steps per pipeline stage; then two stages
// (NUM q, + the table of r). A side payload travels with the same latency.
// Latency: tconv_lat(NUM, DEN, TW, SPS) cycles (the function is repeated in
// qick2_player_axi). Results wrap at 2^TW (Tp beyond 2^TW DEN / NUM: about 5 days at 430 MHz).
module qick2_tconv #(
   parameter int TW  = 48,
   parameter int NUM = 1,
   parameter int DEN = 1,
   parameter int SPS = 3,      // division steps per pipeline stage (LUT levels)
   parameter int XW  = 1       // side payload width
)(
   input  logic          clk,
   input  logic [TW-1:0] tin,
   input  logic [XW-1:0] xin,
   output logic [TW-1:0] tout,
   output logic [XW-1:0] xout
);
function automatic int tconv_ctz(input int x);
   int n = 0;
   while (x > 1 && (x % 2) == 0) begin x = x / 2; n++; end
   return n;
endfunction
function automatic int tconv_lat(input int num, input int den, input int tw, input int sps);
   int dodd, rb, db, nd;
   dodd = den >> tconv_ctz(den);
   if (dodd == 1) return 2;
   rb = $clog2(dodd);  db = 6 - rb;
   nd = (tw - tconv_ctz(den) + db - 1) / db;
   return (nd + sps - 1) / sps + 2;
endfunction
localparam int S0  = tconv_ctz(DEN);
localparam int DO  = DEN >> S0;
localparam int S0X = (S0 > 0) ? S0 : 1;
localparam int RB  = (DO > 1) ? $clog2(DO) : 1;
localparam int DB  = 6 - RB;
localparam int AW  = TW - S0;
localparam int ND  = (DO > 1) ? (AW + DB - 1) / DB : 0;
localparam int AWP = (DO > 1) ? ND * DB : AW;
localparam int NST = (DO > 1) ? (ND + SPS - 1) / SPS : 0;
localparam int LAT = NST + 2;
localparam int DW  = $clog2(DEN + 1);
initial begin
   if (NUM < 1 || DEN < 1) $fatal(1, "qick2_tconv: NUM and DEN must be positive");
   if (DO > 31) $fatal(1, "qick2_tconv: the odd part of DEN must be below 32");
   if (LAT != tconv_lat(NUM, DEN, TW, SPS)) $fatal(1, "qick2_tconv: latency function disagrees");
end

// ceil(NUM r / DEN), r < DEN: a constant table (a function of a run-time argument
// would be synthesised as a divider)
function automatic logic [TW-1:0] ctab(input int r);
   return TW'((NUM * r + DEN - 1) / DEN);
endfunction
logic [TW-1:0] ctab_rom [DEN];
generate for (genvar r = 0; r < DEN; r++) begin : G_ctab
   assign ctab_rom[r] = ctab(r);
end endgenerate
// NUM q as two constant products, each from at most two of NUM's set bits (one adder each),
// added with the table value in one three-input adder
function automatic int nbits(input int x, input int odd);
   int k = 0, v = 0;
   for (int b = 0; b < 31; b++) if ((x >> b) & 1) begin if ((k % 2) == odd) v |= 1 << b; k++; end
   return v;
endfunction
localparam int NUMA = nbits(NUM, 0), NUMB = nbits(NUM, 1);
initial if ($countones(NUM) > 4) $warning("qick2_tconv: NUM %0d has more than 4 set bits; the product stage has more than one adder", NUM);

logic [AWP-1:0] a_r [NST+1];      // digits not yet consumed (left-aligned)
logic [AWP-1:0] q_r [NST+1];      // quotient so far
logic [RB-1:0]  r_r [NST+1];      // remainder (odd part)
logic [S0X-1:0] lo_r [NST+1];     // the low S0 bits of Tp
logic [XW-1:0]  x_r [NST+1];
always_comb begin
   a_r[0] = AWP'(tin >> S0);  q_r[0] = '0;  r_r[0] = '0;
   lo_r[0] = S0X'(tin);  x_r[0] = xin;
end
generate for (genvar k = 0; k < NST; k++) begin : G_div
   always_ff @(posedge clk) begin
      logic [AWP-1:0] a, q;  logic [RB-1:0] r;
      a = a_r[k];  q = q_r[k];  r = r_r[k];
      for (int j = 0; j < SPS; j++)
         if (k * SPS + j < ND) begin
            logic [5:0] x;  logic [DB-1:0] d;
            d = a[AWP-1 -: DB];
            x = {r, d};
            q = (q << DB) | AWP'(x / DO);
            r = RB'(x % DO);
            a = a << DB;
         end
      a_r[k+1] <= a;  q_r[k+1] <= q;  r_r[k+1] <= r;  lo_r[k+1] <= lo_r[k];  x_r[k+1] <= x_r[k];
   end
end endgenerate

// Tp = DEN q + rem, rem = (r << S0) | lo
logic [TW-1:0] q;
logic [DW-1:0] rem;
logic [XW-1:0] x1_r;
always_comb begin
   q   = (DO > 1) ? TW'(q_r[NST]) : TW'(tin >> S0);
   rem = (DO > 1) ? DW'((int'(r_r[NST]) << S0) | ((S0 > 0) ? int'(lo_r[NST]) : 0))
                  : ((S0 > 0) ? DW'(tin[S0X-1:0]) : '0);
end
(* use_dsp = "no" *) logic [TW-1:0] ma_r, mb_r;
logic [TW-1:0] c_r;
always_ff @(posedge clk) begin
   ma_r <= q * NUMA;  mb_r <= q * NUMB;  c_r <= ctab_rom[rem];  x1_r <= x_r[NST];
   tout <= ma_r + mb_r + c_r;  xout <= x1_r;
end
endmodule
