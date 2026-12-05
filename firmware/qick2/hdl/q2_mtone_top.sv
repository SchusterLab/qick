// QICK II multi-tone block: one player's wave words, NT tones at the full DAC rate (16 samples per
// G clock), each tone its own frequency, phase and gain, all sharing the pulse's start, length,
// envelope and output mode. For several readout tones on one DAC (frequency-multiplexed
// readout) from one player and one envelope memory instead of one player and generator each.
//
// Interfaces as sg_b_top (axis_sg_b_v1): s0_axis + START_ADDR_REG / WE_REG load the envelope and,
// above it, the tone table; s1_axis takes the player's 160-bit wave word into a 16-deep FIFO,
// played with v6's rules (one word after another, nsamp clocks each); dout carries NT words of 16
// samples per clock, tone k at [256 k +: 256]. The DAC channel's q2_sum adds them (with the
// channel's other tones), saturates and flags a clip; the sum of the tones is exact until then.
//
// Tone table: NS sets x NT tones of {pinc, phase, gain}. A word selects set s = pinc[SW-1:0]
// (the player's frequency field; a slot can step through sets); tone k of the word plays
//   pinc_k  = T[s][k].pinc
//   phase_k = T[s][k].phase + word.phase           (mod 2^32: a common phase offset)
//   gain_k  = sat16((T[s][k].gain * word.gain + 2^14) >> 15)   (signed; the word's gain scales all)
// and every other field (envelope address, nsamp, outsel, stdysel, mode, phrst) is the word's.
// Tone k's samples are exactly those of axis_sg_b_v1 with EXTRA_LAT = D_MT given the word with
// (pinc_k, phase_k, gain_k): the table read and the gain product take D_MT = 4 clocks, and the
// time base given to the cores is delayed by the same 4 clocks, so the carrier phase of every
// output sample is that of the generator's. A configuration with a multi-tone block gives the
// image's other generators EXTRA_LAT = D_MT, so every tone has the same DAC latency.
// A table write lands between words: a word reads its set when it is issued (D_MT clocks before
// its event), so a set rewritten while it plays changes the next word that selects it.
//
// Table write: through the envelope stream with START_ADDR >= 2^(N+4) (sample address above the
// envelope); stream word w (counted from START_ADDR - 2^(N+4)) is table word w:
//   w = ((s * 2^KW + k) << 2) | f,  KW = clog2(NT), f = 0 pinc, 1 phase, 2 gain (low 16 bits), 3 unused.
// Envelope as sg_b_top (shared by the tones; one memory read, the cores' read addresses are equal).
`timescale 1ns/1ps
module q2_mtone_top #(
   parameter N           = 12,   // envelope words: 2^N, each 16 samples
   parameter NT          = 6,    // tones, 1..16
   parameter NS          = 16,   // tone sets (power of two), 1..256
   parameter COMPAT_HALF = 0,
   parameter TIME_ZERO   = 0,
   parameter TZ_LOAD     = 0,
   parameter EXTRA_LAT   = 0,    // output delay beyond D_MT
   parameter ENV_MEM     = "auto",
   parameter PIPE_IN     = 0,
   parameter PIPE_PH     = 0,
   parameter PIPE_DSP    = 0,
   parameter PIPE_OUT    = 0,
   parameter FOLD_NEG    = 0,
   parameter TZ_FLAG     = 0
)(
   input  wire               aresetn,
   input  wire               aclk,
   input  wire               s0_axis_aresetn,
   input  wire               s0_axis_aclk,
   input  wire [31:0]        s0_axis_tdata_i,
   input  wire               s0_axis_tvalid_i,
   output wire               s0_axis_tready_o,
   input  wire [159:0]       s1_axis_tdata_i,
   input  wire               s1_axis_tvalid_i,
   output wire               s1_axis_tready_o,
   output wire               m_axis_tvalid_o,
   output wire [NT*256-1:0]  m_axis_tdata_o,
   input  wire [31:0]        START_ADDR_REG,
   input  wire               WE_REG,
   input  wire               t_clk,
   input  wire [47:0]        t_time_abs_i,
   input  wire               t_time_zero_i
);
localparam L  = 16;
localparam LW = 4;
localparam KW = (NT > 1) ? $clog2(NT) : 1;
localparam SW = (NS > 1) ? $clog2(NS) : 1;
localparam TW = SW + KW + 2;                  // table word index bits
localparam D_MT = 4;                          // clocks from the issue stage to the cores (table read, gain product)

// ------------------------------------------------------------------ wave FIFO (as v6)
wire          fifo_rd_en, fifo_full, fifo_empty;
wire [159:0]  fifo_dout;
fifo_xpm #(.B(160), .N(16)) fifo_i (
   .rstn(aresetn), .clk(aclk),
   .wr_en(s1_axis_tvalid_i), .din(s1_axis_tdata_i),
   .rd_en(fifo_rd_en), .dout(fifo_dout),
   .full(fifo_full), .empty(fifo_empty));
assign s1_axis_tready_o = ~fifo_full;

// ------------------------------------------------------------------ envelope and table writes
// data_writer with one more address bit: the top bit selects the tone table
wire [L-1:0]  mem_ena;
wire          mem_wea;
wire [N:0]    mem_addra;
wire [31:0]   mem_dia;
data_writer #(.NT(L), .N(N+1), .B(32)) data_writer_i (
   .rstn(s0_axis_aresetn), .clk(s0_axis_aclk),
   .s_axis_tready(s0_axis_tready_o), .s_axis_tdata(s0_axis_tdata_i), .s_axis_tvalid(s0_axis_tvalid_i),
   .mem_en(mem_ena), .mem_we(mem_wea), .mem_addr(mem_addra), .mem_di(mem_dia),
   .START_ADDR_REG(START_ADDR_REG), .WE_REG(WE_REG));

localparam ENV_LAT = 6;
reg  [LW-1:0] wr_lane;
integer li;
always @* begin wr_lane = 0; for (li = 0; li < L; li = li + 1) if (mem_ena[li]) wr_lane = li; end
wire          wf_empty, wf_full;
wire [LW+N+1+32-1:0] wf_dout;
fifo_dc_axi_xpm #(.B(LW+N+1+32), .N(16)) env_wfifo_i (
   .wr_rstn(s0_axis_aresetn), .wr_clk(s0_axis_aclk), .rd_rstn(aresetn), .rd_clk(aclk),
   .wr_en(mem_wea && (|mem_ena) && !wf_full), .din({wr_lane, mem_addra, mem_dia}),
   .rd_en(!wf_empty), .dout(wf_dout), .full(wf_full), .empty(wf_empty));
wire          wf_tab  = wf_dout[32 + N];
wire [TW-1:0] wf_tidx = {wf_dout[32 +: N], wf_dout[N+33 +: LW]} ;   // stream word index (16 per address)
reg               uw_en = 1'b0;
reg  [N-1:0]      uw_addr;
reg  [L*32-1:0]   uw_data;
reg  [L*4-1:0]    uw_be;
reg               tw_en = 1'b0;
reg  [TW-1:0]     tw_idx;
reg  [31:0]       tw_data;
always @(posedge aclk) begin
   uw_en   <= !wf_empty && !wf_tab;
   uw_addr <= wf_dout[32 +: N];
   uw_data <= {L{wf_dout[31:0]}};
   uw_be   <= {{(L*4-4){1'b0}}, 4'hf} << (4 * wf_dout[N+33 +: LW]);
   tw_en   <= !wf_empty && wf_tab;
   tw_idx  <= wf_tidx;
   tw_data <= wf_dout[31:0];
end

wire [N-1:0]    env_raddr;
wire [L*32-1:0] env_rdata;
sg_b_envmem #(.N(N), .L(L), .MEM(ENV_MEM)) env_mem_i (
   .clk(aclk), .we(uw_en), .be(uw_be), .waddr(uw_addr), .wdata(uw_data),
   .raddr(env_raddr), .rdata(env_rdata));

// tone table: per tone, NS entries (LUT RAM, written one 32-bit field at a time)
reg [31:0] tp_m [NT][NS];
reg [31:0] tf_m [NT][NS];
reg [15:0] tg_m [NT][NS];
wire [1:0]    tw_f = tw_idx[1:0];
wire [KW-1:0] tw_k = tw_idx[2 +: KW];
wire [SW-1:0] tw_s = (NS > 1) ? tw_idx[2 + KW +: SW] : '0;
always @(posedge aclk) begin
   for (int k = 0; k < NT; k++)
      if (tw_en && tw_k == k) begin
         if (tw_f == 2'd0) tp_m[k][tw_s] <= tw_data;
         if (tw_f == 2'd1) tf_m[k][tw_s] <= tw_data;
         if (tw_f == 2'd2) tg_m[k][tw_s] <= tw_data[15:0];
      end
end

// ------------------------------------------------------------------ tProc time zero (as sg_b_top)
reg  tz_tog = 1'b0, tz_prev = 1'b0;
wire t_zero = (TZ_FLAG != 0) ? t_time_zero_i : (t_time_abs_i == 48'd0);
always @(posedge t_clk) begin
   tz_prev <= t_zero;
   if (!t_zero && tz_prev) tz_tog <= ~tz_tog;
end
(* ASYNC_REG = "TRUE" *) reg tz_s1 = 1'b0, tz_s2 = 1'b0;
reg tz_s3 = 1'b0;
always @(posedge aclk) begin tz_s1 <= tz_tog; tz_s2 <= tz_s1; tz_s3 <= tz_s2; end
wire tzero = (TIME_ZERO != 0) && (tz_s2 != tz_s3);

// ------------------------------------------------------------------ issue stage (as sg_b_top)
wire [31:0] w_pinc   = fifo_dout[31:0];
wire [31:0] w_phase  = fifo_dout[63:32];
wire [15:0] w_addr   = fifo_dout[79:64];
wire [15:0] w_gain   = fifo_dout[111:96];
wire [15:0] w_nsamp  = fifo_dout[143:128];
wire [1:0]  w_outsel = fifo_dout[145:144];
wire        w_mode   = fifo_dout[146];
wire        w_stdy   = fifo_dout[147];
wire        w_phrst  = fifo_dout[148];

localparam NCP = 5;
(* keep = "true", dont_touch = "true" *) reg [NCP-1:0] act_c = 0, lastc_c = 0;
wire [NCP-1:0] done_c = ~act_c | lastc_c;
reg  [15:0] left;
reg  [N-1:0] addr0;
reg  [15:0] nsamp0;
reg  [31:0] tcnt = 32'd0, pinc_a, phase_a;
reg  [15:0] gain_a;
reg  [1:0]  outsel_a;
reg         mode_a = 1'b0, stdy_a = 1'b0;
reg         ev_v = 1'b0;
reg         tze = 1'b0;

assign fifo_rd_en = done_c[0] & ~fifo_empty;
wire rd1 = done_c[1] & ~fifo_empty, rd2 = done_c[2] & ~fifo_empty, rd3 = done_c[3] & ~fifo_empty;
wire rd4 = done_c[4] & ~fifo_empty;
reg  [15:0] nsamp0m;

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
      end else if (done_c[1] && act_c[1] && mode_a) begin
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

always @(posedge aclk) begin
   if (aresetn) begin
      if (rd4) left <= w_nsamp - 1;
      else if (done_c[4] && act_c[4] && mode_a) left <= nsamp0m;
      else if (!done_c[4]) left <= left - 1;
   end
end

always @(posedge aclk) begin
   if (!aresetn) begin
      mode_a <= 1'b0; stdy_a <= 1'b0;
   end else if (rd2) begin
      mode_a <= w_mode;  stdy_a <= w_stdy;
   end
   if (rd2) begin
      addr0 <= w_addr[N-1:0];  nsamp0 <= w_nsamp;  nsamp0m <= w_nsamp - 1;
      pinc_a <= w_pinc;  phase_a <= w_phase;  gain_a <= w_gain;
      outsel_a <= w_outsel;
   end
end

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

// ------------------------------------------------------------------ per-tone parameters (D_MT = 4)
// stage 1 (b): table read with the word's set (registered: the gain product's DSP A/B registers)
// stage 2 (c): gain product (DSP M register)
// stage 3 (d): + 2^14 rounding (DSP P register)
// stage 4 (e): >> 15 and saturation to 16 bits; the cores take the event, the word's fields and
//              the time base of this stage
// (one clock for the whole product missed 1.860 ns by 0.94 ns out of context.)
reg                ev_s   [1:D_MT];
reg  [31:0]        t_s    [1:D_MT];
reg  [N-1:0]       addr_s [1:D_MT];
reg  [16:0]        dur_s  [1:D_MT];      // nsamp (0: 65536), clocks
reg  [1:0]         os_s   [1:D_MT];
reg                hold_s [1:D_MT];
reg  [31:0]        pk_s   [1:D_MT][NT];
reg  [31:0]        fk_s   [1:D_MT][NT];
reg  signed [15:0] gw_b;
reg  signed [15:0] gk_b [NT];
reg  signed [31:0] pm_c [NT], pr_d [NT];
reg  [15:0]        gk_e [NT];
initial for (int q = 1; q <= D_MT; q++) ev_s[q] = 1'b0;
wire [SW-1:0] set_a = (NS > 1) ? pinc_a[SW-1:0] : '0;
always @(posedge aclk) begin
   ev_s[1] <= ev_v && aresetn;
   t_s[1] <= t_core;
   addr_s[1] <= addr0;
   dur_s[1] <= {(nsamp0 == 16'd0), nsamp0};
   os_s[1] <= outsel_a;
   hold_s[1] <= ~stdy_a;
   for (int q = 2; q <= D_MT; q++) begin
      ev_s[q] <= ev_s[q-1] && aresetn;
      t_s[q] <= t_s[q-1];
      addr_s[q] <= addr_s[q-1];
      dur_s[q] <= dur_s[q-1];
      os_s[q] <= os_s[q-1];
      hold_s[q] <= hold_s[q-1];
   end
   gw_b <= gain_a;
   for (int k = 0; k < NT; k++) begin
      pk_s[1][k] <= tp_m[k][set_a];
      fk_s[1][k] <= tf_m[k][set_a] + phase_a;
      gk_b[k] <= tg_m[k][set_a];
      for (int q = 2; q <= D_MT; q++) begin
         pk_s[q][k] <= pk_s[q-1][k];
         fk_s[q][k] <= fk_s[q-1][k];
      end
      pm_c[k] <= gk_b[k] * gw_b;
      pr_d[k] <= pm_c[k] + 32'sd16384;
      gk_e[k] <= sat_g(pr_d[k]);
   end
end

function automatic [15:0] sat_g(input signed [31:0] p);
   logic signed [31:0] r;
   r = p >>> 15;
   sat_g = (r > 32767) ? 16'h7FFF : (r < -32768) ? 16'h8000 : r[15:0];
endfunction

// ------------------------------------------------------------------ the tones (generator cores)
wire [NT*256-1:0] core_dout;
wire [NT-1:0]     core_dvalid;
wire [L*N-1:0]    env_raddr_c [NT];
generate for (genvar k = 0; k < NT; k++) begin : G_tone
   cand_gen_core #(.L(L), .NE(N), .ENV_LAT(ENV_LAT), .COMPAT_HALF(COMPAT_HALF), .SR(0), .RAMPS(0), .BB(0),
                 .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT),
                 .FOLD_NEG(FOLD_NEG)) core (
      .clk(aclk), .t(t_s[D_MT]), .ev_valid(ev_s[D_MT]), .ev_sub(4'd0),
      .ev_dur({dur_s[D_MT], 4'd0}), .ev_pinc(pk_s[D_MT][k]), .ev_phase(fk_s[D_MT][k]),
      .ev_gain(gk_e[k]), .ev_grate(32'd0), .ev_gacc(28'd0), .mod_freq(32'd0), .mod_phase(32'd0),
      .mod_amp(16'd0), .ev_frate(48'd0), .ev_dc(16'd0), .ev_addr(addr_s[D_MT]),
      .ev_outsel(os_s[D_MT]), .ev_hold(hold_s[D_MT]), .ev_toframe(1'b0),
      .env_raddr_c(env_raddr_c[k]), .env_rdata_c(env_rdata), .env_raddr_n(), .env_rdata_n({L*32{1'b0}}),
      .dout(core_dout[256*k +: 256]), .dvalid(core_dvalid[k]), .q_valid(), .q());
end endgenerate
assign env_raddr = env_raddr_c[0][N-1:0];   // equal in every core (same events)

generate if (EXTRA_LAT == 0) begin : G_nolat
   assign m_axis_tdata_o = core_dout;  assign m_axis_tvalid_o = core_dvalid[0];
end else begin : G_lat
   reg [NT*256-1:0] dl [1:EXTRA_LAT]; reg vl [1:EXTRA_LAT];
   always @(posedge aclk) begin
      dl[1] <= core_dout;  vl[1] <= core_dvalid[0];
      for (int q = 2; q <= EXTRA_LAT; q++) begin dl[q] <= dl[q-1]; vl[q] <= vl[q-1]; end
   end
   assign m_axis_tdata_o = dl[EXTRA_LAT];  assign m_axis_tvalid_o = vl[EXTRA_LAT];
end endgenerate

endmodule
