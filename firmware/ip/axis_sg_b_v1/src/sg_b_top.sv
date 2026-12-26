// Candidate B behind today's generator interfaces (as signal_gen_top.v of axis_signal_gen_v6):
//   s0_axis + START_ADDR_REG/WE_REG : envelope load, as v6 (data_writer); memory in UltraRAM
//   s1_axis                         : today's 160-bit wave word into a 16-deep FIFO, unchanged
//   m_axis                          : 16 samples per clock to the DAC
// The wave word is played with v6's rules: one word after another, back to back; nsamp clock
// cycles each (any nsamp >= 1; 0 plays 65536); mode=periodic replays the word while the FIFO
// is empty; stdysel picks last sample or zero when idle; phrst zeroes the sample counter.
//
// Sample time: a 32-bit counter of DAC samples in this clock (+16 per cycle). It is zeroed by
// phrst (so phases follow today's rule: frequency x time since the last reset), and, when
// TIME_ZERO = 1, also loaded with TZ_LOAD when the tProc time base starts counting from zero
// (t_time_abs_i leaves 0; t_clk domain, crossed with a toggle and a two-flop synchroniser).
// The crossing adds a fixed delay of 2-3 generator cycles; with the tProc's TIME_SYNC_PERIOD
// aligned to the common period of the two clocks the delay is the same at every reset, and
// TZ_LOAD (in samples) absorbs it. Time offsets/updates of the tProc (time_init, time_updt)
// are not followed: only phrst and time zero move this counter.
//
// RAMPS = 1 (QICK II, configuration option [player] chirp = true): the wave word is 240 bits,
// the v6 word plus grate [191:160] (signed, 16 fractional bits, gain LSB per sample) and frate
// [239:192] (16 fractional bits, frequency LSB per sample), as qick2_player_axi RAMP_WORD = 1
// writes them, and the core is built with RAMPS = 1, GORD = 1 (the player's linear gain ramp):
//   phase(n) = floor(((R (f t + phase) + f R n + frate tri(n)) mod 2^48) / R)
//   gain(n)  = sat16(floor((g R + grate n) / R)),   R = 2^16, tri(n) = n (n - 1) / 2,
// n samples from the pulse's first (whole-clock starts: SR stays 0). The core is 2 clocks
// later than with RAMPS = 0 (gen_model LATENCY ramps1 - base; measured again in the QICK II
// core bench). A periodic replay restarts the ramp. RAMPS = 0: the 160-bit word and the core
// exactly as before.
`timescale 1ns/1ps
module sg_b_top #(
   parameter N           = 12,   // envelope words: 2^N, each 16 samples
   parameter COMPAT_HALF = 1,    // 1: product path at half scale, like axis_signal_gen_v6
   parameter TIME_ZERO   = 0,
   parameter TZ_LOAD     = 0,    // sample count loaded at tProc time zero
   parameter EXTRA_LAT   = 0,    // output delay: 0 matches axis_signal_gen_v6 (wave push to DAC word)
   parameter ENV_MEM     = "auto", // envelope memory: auto (by depth), ultra, block, distributed
   parameter PIPE_IN     = 0,    // core pipeline options for in-design timing (cand_gen_core.sv);
   parameter PIPE_PH     = 0,    // each adds clocks of latency (PIPE_DSP: one per bit set)
   parameter PIPE_DSP    = 0,
   parameter PIPE_OUT    = 0,
   parameter FOLD_NEG    = 0,    // carrier fold negations precomputed (area only, same output)
   parameter TZ_FLAG     = 0,    // 1: time zero from t_time_zero_i (registered by the time source) instead of a 48-bit compare
   parameter RAMPS       = 0,    // 1: frequency and gain ramps, 240-bit wave word (above)
   // SLIM also puts the fold, the Taylor products and the lane phases in DSPs (slab/notes/qick2-lean.md); outsel 1 plays as 0
   parameter SLIM        = 0,    // 1: fewer LUTs (slab/notes/qick2-slim-player.md): the carrier correction in one DSP per
                                 // lane (same output and latency), and only the words qick2_player_axi writes: outsel
                                 // 0 or 1, zero when idle, no periodic replay, no phase reset (those fields are ignored)
   parameter WW          = (RAMPS != 0) ? 240 : 160   // wave word width (derived; do not set)
)(
   input  wire               aresetn,
   input  wire               aclk,
   input  wire               s0_axis_aresetn,
   input  wire               s0_axis_aclk,
   input  wire [31:0]        s0_axis_tdata_i,
   input  wire               s0_axis_tvalid_i,
   output wire               s0_axis_tready_o,
   input  wire [WW-1:0]      s1_axis_tdata_i,
   input  wire               s1_axis_tvalid_i,
   output wire               s1_axis_tready_o,
   input  wire               m_axis_tready_i,
   output wire               m_axis_tvalid_o,
   output wire [255:0]       m_axis_tdata_o,
   input  wire [31:0]        START_ADDR_REG,
   input  wire               WE_REG,
   input  wire               t_clk,
   input  wire [47:0]        t_time_abs_i,
   input  wire               t_time_zero_i   // TZ_FLAG = 1: t_time_abs_i == 0, a register at the source
);
localparam L = 16;

// ------------------------------------------------------------------ wave FIFO (as v6)
wire          fifo_rd_en, fifo_full, fifo_empty;
wire [WW-1:0] fifo_dout;
fifo_xpm #(.B(WW), .N(16)) fifo_i (
   .rstn(aresetn), .clk(aclk),
   .wr_en(s1_axis_tvalid_i), .din(s1_axis_tdata_i),
   .rd_en(fifo_rd_en), .dout(fifo_dout),
   .full(fifo_full), .empty(fifo_empty));
assign s1_axis_tready_o = ~fifo_full;

// ------------------------------------------------------------------ envelope memory (as v6)
wire [L-1:0]  mem_ena;
wire          mem_wea;
wire [N-1:0]  mem_addra;
wire [31:0]   mem_dia;
data_writer #(.NT(L), .N(N), .B(32)) data_writer_i (
   .rstn(s0_axis_aresetn), .clk(s0_axis_aclk),
   .s_axis_tready(s0_axis_tready_o), .s_axis_tdata(s0_axis_tdata_i), .s_axis_tvalid(s0_axis_tvalid_i),
   .mem_en(mem_ena), .mem_we(mem_wea), .mem_addr(mem_addra), .mem_di(mem_dia),
   .START_ADDR_REG(START_ADDR_REG), .WE_REG(WE_REG));

// The envelope lives in UltraRAM: one 2^N x 512-bit memory (lane i at bits [32i +: 32],
// {Q, I}), 8 URAM288 at N = 12. UltraRAM has one clock, so the host writes (s0_axis_aclk,
// one 32-bit sample at a time) cross to aclk through a small asynchronous FIFO and are
// written with a byte-write mask on the lane's 4 bytes. aclk is about 6 times the write
// clock and the FIFO is popped on every aclk cycle, so it cannot fill.
// Read: two address registers (the second sits next to the URAMs), 3 cycles in the URAM
// (array, output register, one pipeline register), one fabric register: ENV_LAT = 6.
localparam ENV_LAT = 6;
localparam LW = $clog2(L);
reg  [LW-1:0] wr_lane;
integer li;
always @* begin wr_lane = 0; for (li = 0; li < L; li = li + 1) if (mem_ena[li]) wr_lane = li; end
wire          wf_empty, wf_full;
wire [LW+N+32-1:0] wf_dout;
fifo_dc_axi_xpm #(.B(LW+N+32), .N(16)) env_wfifo_i (
   .wr_rstn(s0_axis_aresetn), .wr_clk(s0_axis_aclk), .rd_rstn(aresetn), .rd_clk(aclk),
   .wr_en(mem_wea && (|mem_ena) && !wf_full), .din({wr_lane, mem_addra, mem_dia}),
   .rd_en(!wf_empty), .dout(wf_dout), .full(wf_full), .empty(wf_empty));
reg               uw_en = 1'b0;
reg  [N-1:0]      uw_addr;
reg  [L*32-1:0]   uw_data;
reg  [L*4-1:0]    uw_be;
always @(posedge aclk) begin
   uw_en   <= !wf_empty;
   uw_addr <= wf_dout[32 +: N];
   uw_data <= {L{wf_dout[31:0]}};
   uw_be   <= {{(L*4-4){1'b0}}, 4'hf} << (4 * wf_dout[N+32 +: LW]);
end

wire [N-1:0]    env_raddr;
wire [L*32-1:0] env_rdata;
sg_b_envmem #(.N(N), .L(L), .MEM(ENV_MEM)) env_mem_i (
   .clk(aclk), .we(uw_en), .be(uw_be), .waddr(uw_addr), .wdata(uw_data),
   .raddr(env_raddr), .rdata(env_rdata));

// ------------------------------------------------------------------ tProc time zero (optional)
// TZ_FLAG = 1: the time source supplies the zero flag beside the time (a register there, from
// its next value), so no 48-bit compare sits on the wire from the time source to each
// generator (in the one-chip build that compare and route was a failing path). Same edges.
reg  tz_tog = 1'b0, tz_prev = 1'b0;
wire t_zero = (TZ_FLAG != 0) ? t_time_zero_i : (t_time_abs_i == 48'd0);
always @(posedge t_clk) begin
   tz_prev <= t_zero;
   if (!t_zero && tz_prev) tz_tog <= ~tz_tog;   // time leaves zero
end
(* ASYNC_REG = "TRUE" *) reg tz_s1 = 1'b0, tz_s2 = 1'b0;
reg tz_s3 = 1'b0;
always @(posedge aclk) begin tz_s1 <= tz_tog; tz_s2 <= tz_s1; tz_s3 <= tz_s2; end
wire tzero = (TIME_ZERO != 0) && (tz_s2 != tz_s3);

// ------------------------------------------------------------------ issue stage (v6 rules)
// wave word fields (ctrl_sg_v6.sv:1-15)
wire [31:0] w_pinc   = fifo_dout[31:0];
wire [31:0] w_phase  = fifo_dout[63:32];
wire [15:0] w_addr   = fifo_dout[79:64];
wire [15:0] w_gain   = fifo_dout[111:96];
wire [15:0] w_nsamp  = fifo_dout[143:128];
wire [1:0]  w_outsel = fifo_dout[145:144];
wire        w_mode   = (SLIM == 0) && fifo_dout[146];
wire        w_stdy   = (SLIM != 0) || fifo_dout[147];
wire        w_phrst  = (SLIM == 0) && fifo_dout[148];
// ramp fields (RAMPS = 1 only; 0 otherwise, so the core's ramp inputs are constant)
wire [31:0] w_grate;
wire [47:0] w_frate;
generate if (RAMPS != 0) begin : G_rw
   assign w_grate = fifo_dout[191:160];
   assign w_frate = fifo_dout[239:192];
end else begin : G_norw
   assign w_grate = 32'd0;
   assign w_frate = 48'd0;
end endgenerate

// act and lastc are kept as NCP identical copies, one per consumer group (one register
// fanned out to the FIFO read and to every word register was a long route in the full
// design); keep and dont_touch stop synthesis and opt from merging them. Copy 0: FIFO read; 1: issue control;
// 2: word registers; 3: sample count; 4: the samples-left count.
localparam NCP = 5;
(* keep = "true", dont_touch = "true" *) reg [NCP-1:0] act_c = 0, lastc_c = 0;
wire [NCP-1:0] done_c = ~act_c | lastc_c;
wire        act = act_c[1], lastc = lastc_c[1];
reg  [15:0] left;
reg  [N-1:0] addr0;
reg  [15:0] nsamp0;
reg  [31:0] tcnt = 32'd0, pinc_a, phase_a;
reg  [15:0] gain_a;
reg  [31:0] grate_a;
reg  [47:0] frate_a;
reg  [1:0]  outsel_a;
reg         mode_a = 1'b0, stdy_a = 1'b0;
reg         ev_v = 1'b0;           // a word (or a periodic replay) starts in this clock
reg         tze = 1'b0;            // tzero, one clock later

assign fifo_rd_en = done_c[0] & ~fifo_empty;
wire rd1 = done_c[1] & ~fifo_empty, rd2 = done_c[2] & ~fifo_empty, rd3 = done_c[3] & ~fifo_empty;
wire rd4 = done_c[4] & ~fifo_empty;
reg  [15:0] nsamp0m;               // nsamp0 - 1

// issue control
always @(posedge aclk) begin : ISSUE
   reg act_n, lastc_n;
   act_n = act_c[1];  lastc_n = lastc_c[1];
   if (!aresetn) begin
      act_n = 1'b0;  lastc_n = 1'b0;  ev_v <= 1'b0;
   end else begin
      ev_v <= 1'b0;
      if (rd1) begin
         ev_v <= 1'b1;
         act_n = 1'b1;  lastc_n = (w_nsamp == 16'd1);
      end else if (done_c[1] && act_c[1] && mode_a) begin   // periodic: replay the word
         ev_v <= 1'b1;
         lastc_n = (nsamp0 == 16'd1);
      end else if (done_c[1]) begin
         act_n = 1'b0;
      end else begin
         lastc_n = (left == 16'd1);
      end
   end
   act_c <= {NCP{act_n}};  lastc_c <= {NCP{lastc_n}};
end

// samples left in the word (copy 4 of act/lastc; same updates as the issue control's)
always @(posedge aclk) begin
   if (aresetn) begin
      if (rd4) left <= w_nsamp - 1;
      else if (done_c[4] && act_c[4] && mode_a) left <= nsamp0m;
      else if (!done_c[4]) left <= left - 1;
   end
end

// word registers. The data fields have no reset: they are used only from the clock their
// word starts (ev_v and the load in the same clock), so their value before the first load
// after a reset is never seen (a reset fanned out to their enables was a long route).
always @(posedge aclk) begin
   if (!aresetn) begin
      mode_a <= 1'b0; stdy_a <= 1'b0;
   end else if (rd2) begin
      mode_a <= w_mode;  stdy_a <= w_stdy;
   end
   if (rd2) begin
      addr0 <= w_addr[N-1:0];  nsamp0 <= w_nsamp;  nsamp0m <= w_nsamp - 1;
      pinc_a <= w_pinc;  phase_a <= w_phase;  gain_a <= w_gain;
      grate_a <= w_grate;  frate_a <= w_frate;
      outsel_a <= w_outsel;
   end
end

// sample count. Time zero is applied one clock after its edge (tze, a plain register, in
// place of the synchronizer's output fanned out to the 32 bits): the count is loaded with
// TZ_LOAD + L then, and the core's time input shows TZ_LOAD in the clock between. The
// core sees the same count in every clock as when the edge loaded TZ_LOAD directly
// (a phase reset in the clock after the edge still wins, as it did).
always @(posedge aclk) begin
   if (!aresetn) begin
      tcnt <= 32'd0;  tze <= 1'b0;
   end else begin
      tze <= tzero;
      tcnt <= tcnt + L;
      if (rd3 && w_phrst) tcnt <= 32'd0;
      else if (tze) tcnt <= TZ_LOAD + L;
   end
end
wire [31:0] t_core = tze ? TZ_LOAD : tcnt;

// ------------------------------------------------------------------ datapath
// One start event per word: whole clocks, nsamp x 16 samples (nsamp = 0: 65536 clocks).
// Features of the core that the v6 word cannot express are off (SR, BB = 0; RAMPS only with
// the 240-bit word, gain order 1: the player's linear ramp).
// envelope read: ENV_LAT cycles (above)
wire [255:0] core_dout; wire core_dvalid;
wire [L*N-1:0] env_raddr_c;
cand_gen_core #(.L(L), .NE(N), .ENV_LAT(ENV_LAT), .COMPAT_HALF(COMPAT_HALF), .SR(0), .RAMPS(RAMPS), .BB(0), .GORD(1),
              .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT), .FOLD_NEG(FOLD_NEG),
              .TAY_DSP(SLIM != 0), .FOLD_DSP(SLIM != 0 && FOLD_NEG == 0 && PIPE_DSP < 2), .TH_DSP(SLIM != 0 && RAMPS == 0 && PIPE_PH == 0),
              .OS_ENV(SLIM == 0), .OS_DDS(SLIM == 0), .HOLD(SLIM == 0)) core (
   .clk(aclk), .t(t_core), .ev_valid(ev_v), .ev_sub(4'd0),
   .ev_dur({(nsamp0 == 16'd0), nsamp0, 4'd0}), .ev_pinc(pinc_a), .ev_phase(phase_a),
   .ev_gain(gain_a), .ev_grate(grate_a), .ev_gacc(28'd0), .mod_freq(32'd0), .mod_phase(32'd0), .mod_amp(16'd0), .ev_frate(frate_a), .ev_dc(16'd0), .ev_addr(addr0),
   .ev_outsel(outsel_a), .ev_hold(~stdy_a), .ev_toframe(1'b0),
   .env_raddr_c(env_raddr_c), .env_rdata_c(env_rdata), .env_raddr_n(), .env_rdata_n({L*32{1'b0}}),
   .dout(core_dout), .dvalid(core_dvalid), .q_valid(), .q());
assign env_raddr = env_raddr_c[N-1:0];

generate if (EXTRA_LAT == 0) begin : G_nolat
   assign m_axis_tdata_o = core_dout;  assign m_axis_tvalid_o = core_dvalid;
end else begin : G_lat
   reg [255:0] dl [1:EXTRA_LAT]; reg vl [1:EXTRA_LAT];
   integer q;
   always @(posedge aclk) begin
      dl[1] <= core_dout;  vl[1] <= core_dvalid;
      for (q=2;q<=EXTRA_LAT;q=q+1) begin dl[q] <= dl[q-1]; vl[q] <= vl[q-1]; end
   end
   assign m_axis_tdata_o = dl[EXTRA_LAT];  assign m_axis_tvalid_o = vl[EXTRA_LAT];
end endgenerate

endmodule
