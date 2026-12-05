// QICK II band-limited multi-tone block: the player interface, tone-set table and table layout
// of q2_mtone_top, but the tones are made at baseband and summed there, two complex samples per
// G clock, then interpolated to 16 per clock and mixed to the band by one generator core.
// Design and numbers: slab/notes/qick2-top.md, "Band-limited multi-tone block"; bit-exact
// model slab/sim/qick2_mtbl/mtbl_model.py.
//
// A word selects set s = pinc mod NS (as q2_mtone). Of the set's tones with a non-zero table gain,
// the block takes the carrier f_c = (min f + max f) / 2 (unsigned 32-bit frequency words), and
// tone k's offset d_k = f_k - f_c (|d_k| <= 0.4 x 2^29 for the passband, about +-430 MHz at
// 8601.6 MS/s). For pulse sample k_s (absolute sample n0 + k_s, n0 = the pulse's first sample):
//   baseband   S(k_s)  = sum_k g_k exp(j (d_k (n0 + k_s) + ph_k))      (g, ph: table gain, phase)
//              x(k_s)  = sat16(env(k_s) S(k_s)),  at k_s = 16 r + 5 and 16 r + 13 (r = clock)
//   interpolated to every sample (three half-band stages, q2_hb2x), then
//   y(k_s)    = core: Re(x(k_s) exp(j (f_c (n0 + k_s) + word phase))) x word gain
// so tone k's total phase is f_k (n0 + k_s) + ph_k + word phase, exactly the rule of a standalone
// generator at f_k (mod 2^32 at the baseband sample instants; between them the interpolator's).
// Word outsel 1 (oscillator only): the baseband takes env = full scale; outsel 0 and 3 as the
// generator; outsel 2 gives the real part of the baseband without carrier.
`timescale 1ns/1ps
module q2_mtbl_top #(
   parameter N           = 9,    // envelope words: 2^N (lanes 5 and 13 stored)
   parameter NT          = 6,    // tones, 1..16
   parameter NS          = 16,   // tone sets (power of two), 1..256
   parameter TIME_ZERO   = 0,
   parameter TZ_LOAD     = 0,
   parameter EXTRA_LAT   = 0,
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
   output wire [255:0]       m_axis_tdata_o,
   input  wire [31:0]        START_ADDR_REG,
   input  wire               WE_REG,
   input  wire               t_clk,
   input  wire [47:0]        t_time_abs_i,
   input  wire               t_time_zero_i
);
`include "q2_mtbl_coef.svh"
localparam L  = 16;
localparam LW = 4;
localparam KW = (NT > 1) ? $clog2(NT) : 1;
localparam SW = (NS > 1) ? $clog2(NS) : 1;
localparam TW = SW + KW + 2;                  // table word index bits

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

// envelope: only lanes 5 and 13 of each word are used (the baseband samples sit at pulse samples
// 16 r + 5 and 16 r + 13); the other lanes' writes are dropped
(* ram_style = "block" *) reg [31:0] em5 [2**N];
(* ram_style = "block" *) reg [31:0] em13 [2**N];
reg  [N-1:0] er_addr;
reg  [31:0]  er5_q, er13_q, er5, er13;
always @(posedge aclk) begin
   if (uw_en && uw_be[4*5])  em5[uw_addr]  <= uw_data[31:0];
   if (uw_en && uw_be[4*13]) em13[uw_addr] <= uw_data[31:0];
   er5_q <= em5[er_addr];  er13_q <= em13[er_addr];
   er5 <= er5_q;  er13 <= er13_q;                    // read latency 2 from er_addr
end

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

// ================================================================== baseband
localparam int LK  = (NT > 1) ? $clog2(NT) : 0;       // min/max and sum tree levels
localparam int NTP = 1 << LK;
// stages after the issue stage (ev_v at stage 0):
localparam int S_FC = 1 + LK + 1;                     // f_c registered
localparam int S_TH = S_FC + 1 + 3;                   // theta at the pulse start ready
localparam int LX   = 13 + LK;                        // NCO clock r -> its baseband word (SE + 5)
localparam int D1 = 1 + (HB1_NP + 1) / 2 + 5 + $clog2(HB1_NP);   // q2_hb2x: 1 + DLY + LAT
localparam int D2 = 1 + (HB2_NP + 3) / 4 + 5 + $clog2(HB2_NP);
localparam int D3 = 1 + (HB3_NP + 7) / 8 + 5 + $clog2(HB3_NP);
localparam int A_OFF = LX + D1 + D2 + D3 + 2;         // ring write address = word counter - A_OFF
localparam int EC   = 16 + PIPE_IN + PIPE_PH;         // core: event -> envelope address of clock 0, PD + 2 + EA
                                                      // (the bench finds the boundary: one clock less fails)
localparam int DC   = A_OFF + 1 - EC;                 // S_TH -> core event: the earliest that reads each word
                                                      // the clock after it is written
localparam int DMAX = S_TH + DC;
localparam int D_BL = DMAX;                           // clocks beyond a generator (equalised)

typedef struct packed {
   logic        v;
   logic [31:0] t;
   logic [N-1:0] addr;
   logic [16:0] dur;
   logic [1:0]  os;
   logic        hold;
   logic [31:0] phw;
   logic [15:0] gw;
} ev_t;
ev_t ev [0:DMAX];
always @* begin
   ev[0].v = ev_v && aresetn;  ev[0].t = t_core;  ev[0].addr = addr0;
   ev[0].dur = {(nsamp0 == 16'd0), nsamp0};  ev[0].os = outsel_a;  ev[0].hold = ~stdy_a;
   ev[0].phw = phase_a;  ev[0].gw = gain_a;
end
always @(posedge aclk) for (int d = 1; d <= DMAX; d++) begin ev[d] <= ev[d-1]; if (!aresetn) ev[d].v <= 1'b0; end
initial for (int d = 1; d <= DMAX; d++) ev[d] = '0;

// ---- stage 1: the set's tones
wire [SW-1:0] set_a = (NS > 1) ? pinc_a[SW-1:0] : '0;
reg  [31:0] f1 [NT], ph1 [NT];
reg  signed [15:0] g1 [NT];
always @(posedge aclk)
   for (int k = 0; k < NT; k++) begin
      f1[k] <= tp_m[k][set_a];  ph1[k] <= tf_m[k][set_a];  g1[k] <= tg_m[k][set_a];
   end
// ---- stages 2 .. 1 + LK: min and max of the frequencies of tones with a non-zero gain
reg  [31:0] mn [LK+1][NTP], mx [LK+1][NTP];
reg         vl [LK+1][NTP];
always @*
   for (int k = 0; k < NTP; k++) begin
      mn[0][k] = (k < NT) ? f1[k] : '0;  mx[0][k] = mn[0][k];  vl[0][k] = (k < NT) && (g1[k] != 0);
   end
genvar lv;
generate for (lv = 1; lv <= LK; lv++) begin : G_mm
   always @(posedge aclk)
      for (int k = 0; k < (NTP >> lv); k++) begin
         vl[lv][k] <= vl[lv-1][2*k] | vl[lv-1][2*k+1];
         mn[lv][k] <= !vl[lv-1][2*k] ? mn[lv-1][2*k+1] : !vl[lv-1][2*k+1] ? mn[lv-1][2*k]
                      : (mn[lv-1][2*k] < mn[lv-1][2*k+1]) ? mn[lv-1][2*k] : mn[lv-1][2*k+1];
         mx[lv][k] <= !vl[lv-1][2*k] ? mx[lv-1][2*k+1] : !vl[lv-1][2*k+1] ? mx[lv-1][2*k]
                      : (mx[lv-1][2*k] > mx[lv-1][2*k+1]) ? mx[lv-1][2*k] : mx[lv-1][2*k+1];
      end
end endgenerate
// tone values carried to the f_c stage
reg [31:0] fd [1:S_FC][NT], phd [1:S_FC+3][NT];
reg signed [15:0] gd [1:S_TH][NT];
always @* for (int k = 0; k < NT; k++) begin fd[1][k] = f1[k]; phd[1][k] = ph1[k]; gd[1][k] = g1[k]; end
always @(posedge aclk) for (int k = 0; k < NT; k++) begin
   for (int d = 2; d <= S_FC; d++) fd[d][k] <= fd[d-1][k];
   for (int d = 2; d <= S_FC + 3; d++) phd[d][k] <= phd[d-1][k];
   for (int d = 2; d <= S_TH; d++) gd[d][k] <= gd[d-1][k];
end
// ---- stage S_FC: carrier (the first tone's frequency when every gain is 0)
reg [31:0] fc;
always @(posedge aclk) fc <= vl[LK][0] ? 32'(({1'b0, mn[LK][0]} + {1'b0, mx[LK][0]}) >> 1) : fd[S_FC-1][0];
// ---- stage S_FC + 1: offsets; S_FC + 2 .. S_TH: theta at sample 5 of the pulse
reg [31:0] dl [NT], dl2 [NT], dl3 [NT], dl4 [NT];
reg [31:0] n5;
reg [31:0] p_ll [NT], p_hl [NT], p_lh [NT];
reg [31:0] q_ll [NT]; reg [15:0] q_m [NT];
reg [31:0] th_i [NT];
always @(posedge aclk) begin
   n5 <= ev[S_FC].t + 32'd5;
   for (int k = 0; k < NT; k++) begin
      dl[k] <= fd[S_FC][k] - fc;                                     // S_FC + 1
      p_ll[k] <= dl[k][15:0] * n5[15:0];                             // S_FC + 2
      p_hl[k] <= dl[k][31:16] * n5[15:0];
      p_lh[k] <= dl[k][15:0] * n5[31:16];
      dl2[k] <= dl[k];
      q_ll[k] <= p_ll[k];                                            // S_FC + 3
      q_m[k]  <= p_hl[k][15:0] + p_lh[k][15:0];
      dl3[k] <= dl2[k];
      th_i[k] <= q_ll[k] + {q_m[k], 16'd0} + phd[S_FC+3][k];         // S_FC + 4 = S_TH
      dl4[k] <= dl3[k];
   end
end

// ---- NCO, from stage S_TH (the pulse start loads theta; otherwise +16 d per clock)
reg [31:0] th0 [NT], d16 [NT], d8 [NT];
reg signed [15:0] gl [6][NT];             // the pulse's tone gains, NCO stages 0..5
always @(posedge aclk)
   for (int k = 0; k < NT; k++) begin
      if (ev[S_TH].v) begin th0[k] <= th_i[k]; d16[k] <= dl4[k] << 4; d8[k] <= dl4[k] << 3; gl[0][k] <= gd[S_TH][k]; end
      else th0[k] <= th0[k] + d16[k];
      for (int d = 1; d < 6; d++) gl[d][k] <= gl[d-1][k];
   end
// envelope read and pulse window, same clock as th0 (r = 0 at the load)
reg        act = 1'b0, act_e = 1'b0;
reg [16:0] rem;
reg [1:0]  os_e;
always @(posedge aclk) begin
   if (ev[S_TH].v) begin er_addr <= ev[S_TH].addr; act <= 1'b1; rem <= ev[S_TH].dur - 17'd1; os_e <= ev[S_TH].os; end
   else begin er_addr <= er_addr + 1'b1; if (rem == 0) act <= 1'b0; else rem <= rem - 1'b1; end
   if (!aresetn) act <= 1'b0;
end
// (act/os_e/er_addr hold the values of NCO clock r one clock after th0 loads: stage 1 below)
// NCO pipeline: 1 lane-1 add, 2 ROM address, 3-4 ROM, 5 sign, 6-7 gain products, then the sum tree
reg  [31:0] tl0 [NT], tl1 [NT];
reg  [11:0] ra [NT][2][2];                // [tone][lane][0 sin, 1 cos]
reg         rn [NT][2][2][3];             // negate, delayed
reg  [15:0] rq [NT][2][2], rq2 [NT][2][2];
reg  signed [16:0] cs [NT][2][2];
reg  signed [31:0] pg [NT][2][2], pg2 [NT][2][2];
always @(posedge aclk)
   for (int k = 0; k < NT; k++) begin
      tl0[k] <= th0[k];  tl1[k] <= th0[k] + d8[k];                                  // 1
      for (int l = 0; l < 2; l++) begin
         automatic logic [31:0] th = l ? tl1[k] : tl0[k];
         automatic logic [13:0] ix = th[31:18];
         automatic logic [13:0] ic = ix + 14'd4096;                                 // cos = sin(+pi/2)
         ra[k][l][0] <= ix[12] ? ~ix[11:0] : ix[11:0];  rn[k][l][0][0] <= ix[13];   // 2
         ra[k][l][1] <= ic[12] ? ~ic[11:0] : ic[11:0];  rn[k][l][1][0] <= ic[13];
         for (int u = 0; u < 2; u++) begin
            rq[k][l][u] <= QROM[ra[k][l][u]];                                       // 3
            rq2[k][l][u] <= rq[k][l][u];                                            // 4
            rn[k][l][u][1] <= rn[k][l][u][0];  rn[k][l][u][2] <= rn[k][l][u][1];
            cs[k][l][u] <= rn[k][l][u][2] ? -$signed({1'b0, rq2[k][l][u]}) : $signed({1'b0, rq2[k][l][u]});   // 5
            pg[k][l][u] <= gl[5][k] * cs[k][l][u];                             // 6
            pg2[k][l][u] <= pg[k][l][u];                                            // 7
         end
      end
   end
// sum over tones (LK registered levels): [lane][0 imag (sin), 1 real (cos)]
reg signed [35:0] sm [LK+1][NTP][2][2];
always @*
   for (int k = 0; k < NTP; k++) for (int l = 0; l < 2; l++) for (int u = 0; u < 2; u++)
      sm[0][k][l][u] = (k < NT) ? 36'(pg2[k][l][u]) : '0;
generate for (lv = 1; lv <= LK; lv++) begin : G_sum
   always @(posedge aclk)
      for (int k = 0; k < (NTP >> lv); k++) for (int l = 0; l < 2; l++) for (int u = 0; u < 2; u++)
         sm[lv][k][l][u] <= sm[lv-1][2*k][l][u] + sm[lv-1][2*k+1][l][u];
end endgenerate
// S = round(sum / 2^15) (stage 7 + LK + 1), times the envelope (complex), round, saturate
localparam int SE = 7 + LK + 1;            // stage of S, counted from the NCO load (th0 at 0)
reg signed [20:0] sr [2], si [2];
reg [31:0] ev5 [SE+1], ev13 [SE+1];        // envelope words aligned to S
reg        ac [1:SE]; reg [1:0] oe [1:SE];   // window and outsel of NCO clock r at stage d
always @* begin ev5[2] = er5; ev13[2] = er13; end
// er5/er13 are the words of NCO clock r at stage 2 + 1 (address at 1, latency 2)
always @(posedge aclk) begin
   for (int d = 3; d <= SE; d++) begin ev5[d] <= ev5[d-1]; ev13[d] <= ev13[d-1]; end
   ac[1] <= act;  oe[1] <= os_e;
   for (int d = 2; d <= SE; d++) begin ac[d] <= ac[d-1]; oe[d] <= oe[d-1]; end
   for (int l = 0; l < 2; l++) begin
      sr[l] <= 21'((sm[LK][0][l][1] + 36'sd16384) >>> 15);
      si[l] <= 21'((sm[LK][0][l][0] + 36'sd16384) >>> 15);
   end
end
// envelope product: SE + 1 operands registered (the outsel 1 choice), SE + 2 product (M),
// SE + 3 product (P), SE + 4 the complex sum with the rounding constant, SE + 5 shift and saturate
reg signed [15:0] ein [2], eqn [2];
reg signed [20:0] srd [2], sid [2];
reg signed [36:0] xmm [2][4], xm [2][4];
reg signed [37:0] xs [2][2];
reg [63:0] xbb = '0;
always @(posedge aclk) begin
   for (int l = 0; l < 2; l++) begin
      automatic logic [31:0] e = l ? ev13[SE] : ev5[SE];
      ein[l] <= (oe[SE] == 2'd1) ? 16'sd32767 : $signed(e[15:0]);                 // SE + 1
      eqn[l] <= (oe[SE] == 2'd1) ? 16'sd0 : $signed(e[31:16]);
      srd[l] <= sr[l];  sid[l] <= si[l];
      xmm[l][0] <= ein[l] * srd[l];  xmm[l][1] <= eqn[l] * sid[l];             // SE + 2
      xmm[l][2] <= ein[l] * sid[l];  xmm[l][3] <= eqn[l] * srd[l];
      for (int u = 0; u < 4; u++) xm[l][u] <= xmm[l][u];                       // SE + 3
      xs[l][0] <= 38'(xm[l][0]) - 38'(xm[l][1]) + 38'sd16384;                  // SE + 4
      xs[l][1] <= 38'(xm[l][2]) + 38'(xm[l][3]) + 38'sd16384;
   end
end
reg ac1, ac2, ac3, ac4;
always @(posedge aclk) begin ac1 <= ac[SE]; ac2 <= ac1; ac3 <= ac2; ac4 <= ac3; end
function automatic logic [15:0] r15s(input logic signed [37:0] p);
   logic signed [37:0] r;
   r = p >>> 15;
   r15s = (r > 32767) ? 16'h7FFF : (r < -32768) ? 16'h8000 : r[15:0];
endfunction
always @(posedge aclk)                                                         // SE + 5 = LX
   xbb <= ac4 ? {r15s(xs[1][1]), r15s(xs[1][0]), r15s(xs[0][1]), r15s(xs[0][0])} : 64'd0;

// ---- interpolation 2 -> 4 -> 8 -> 16 samples per clock
wire [127:0] x4;  wire [255:0] x8;  wire [511:0] x16;
q2_hb2x #(.P(2), .NP(HB1_NP), .C(HB1_C)) hb1 (.clk(aclk), .din(xbb), .dout(x4));
q2_hb2x #(.P(4), .NP(HB2_NP), .C(HB2_C)) hb2 (.clk(aclk), .din(x4),  .dout(x8));
q2_hb2x #(.P(8), .NP(HB3_NP), .C(HB3_C)) hb3 (.clk(aclk), .din(x8),  .dout(x16));
// re-lane: the grid samples (pulse samples 16 r + 5, + 13) leave on lanes 0 and 8 (the half-band
// stages are zero-phase: x[i] passes through); pulse word r is lanes 11..15 of output word r - 1
// then lanes 0..10 of output word r
reg [511:0] x16_d, xal;
always @(posedge aclk) begin x16_d <= x16; xal <= {x16[0 +: 11*32], x16_d[11*32 +: 5*32]}; end

// ---- ring of 32 words between the baseband and the core (the core reads by address)
reg [4:0] wc = '0;                       // word counter of the NCO clock
always @(posedge aclk) wc <= wc + 1'b1;
reg [4:0] base;                          // ring address of a pulse's word 0
always @(posedge aclk) if (ev[S_TH].v) base <= wc;
reg [4:0] base_d [S_TH+1:DMAX];
always @* base_d[S_TH+1] = base;
always @(posedge aclk) for (int d = S_TH + 2; d <= DMAX; d++) base_d[d] <= base_d[d-1];
(* ram_style = "distributed" *) reg [511:0] ring [32];
wire [4:0] wa = wc - 5'(A_OFF);          // the aligned word now leaving belongs to NCO clock wc - A_OFF
always @(posedge aclk) ring[wa] <= xal;
wire [L*5-1:0] c_raddr;
reg  [4:0] rra;  reg [511:0] rrd [5];
always @(posedge aclk) begin
   rra <= c_raddr[4:0];  rrd[0] <= ring[rra];
   for (int d = 1; d < 5; d++) rrd[d] <= rrd[d-1];
end
reg [31:0] fc_d [S_FC+1:DMAX];
always @(posedge aclk) begin fc_d[S_FC+1] <= fc; for (int d = S_FC + 2; d <= DMAX; d++) fc_d[d] <= fc_d[d-1]; end
wire [255:0] core_dout; wire core_dvalid;
cand_gen_core #(.L(L), .NE(5), .ENV_LAT(6), .COMPAT_HALF(0), .SR(0), .RAMPS(0), .BB(0),
              .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT),
              .FOLD_NEG(FOLD_NEG)) core (
   .clk(aclk), .t(ev[DMAX].t), .ev_valid(ev[DMAX].v), .ev_sub(4'd0),
   .ev_dur({ev[DMAX].dur, 4'd0}), .ev_pinc(fc_d[DMAX]), .ev_phase(ev[DMAX].phw),
   .ev_gain(ev[DMAX].gw), .ev_grate(32'd0), .ev_gacc(28'd0), .mod_freq(32'd0), .mod_phase(32'd0),
   .mod_amp(16'd0), .ev_frate(48'd0), .ev_dc(16'd0), .ev_addr(base_d[DMAX]),
   .ev_outsel(ev[DMAX].os == 2'd1 ? 2'd0 : ev[DMAX].os), .ev_hold(ev[DMAX].hold), .ev_toframe(1'b0),
   .env_raddr_c(c_raddr), .env_rdata_c(rrd[4]), .env_raddr_n(), .env_rdata_n({L*32{1'b0}}),
   .dout(core_dout), .dvalid(core_dvalid), .q_valid(), .q());

generate if (EXTRA_LAT == 0) begin : G_nolat
   assign m_axis_tdata_o = core_dout;  assign m_axis_tvalid_o = core_dvalid;
end else begin : G_lat
   reg [255:0] dl_o [1:EXTRA_LAT]; reg vl_o [1:EXTRA_LAT];
   always @(posedge aclk) begin
      dl_o[1] <= core_dout;  vl_o[1] <= core_dvalid;
      for (int q = 2; q <= EXTRA_LAT; q++) begin dl_o[q] <= dl_o[q-1]; vl_o[q] <= vl_o[q-1]; end
   end
   assign m_axis_tdata_o = dl_o[EXTRA_LAT];  assign m_axis_tvalid_o = vl_o[EXTRA_LAT];
end endgenerate
endmodule
