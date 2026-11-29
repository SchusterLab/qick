// Candidate B behind today's generator interfaces (as signal_gen_top.v of axis_signal_gen_v6):
//   s0_axis + START_ADDR_REG/WE_REG : envelope load, unchanged (data_writer, 2 x 16 BRAM banks)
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
`timescale 1ns/1ps
module sg_b_top #(
   parameter N           = 12,   // envelope words: 2^N, each 16 samples
   parameter COMPAT_HALF = 1,    // 1: product path at half scale, like axis_signal_gen_v6
   parameter TIME_ZERO   = 0,
   parameter TZ_LOAD     = 0,    // sample count loaded at tProc time zero
   parameter EXTRA_LAT   = 0     // output delay: 0 matches axis_signal_gen_v6 (wave push to DAC word)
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
   input  wire               m_axis_tready_i,
   output wire               m_axis_tvalid_o,
   output wire [255:0]       m_axis_tdata_o,
   input  wire [31:0]        START_ADDR_REG,
   input  wire               WE_REG,
   input  wire               t_clk,
   input  wire [47:0]        t_time_abs_i
);
localparam L = 16;

// ------------------------------------------------------------------ wave FIFO (as v6)
wire          fifo_rd_en, fifo_full, fifo_empty;
wire [159:0]  fifo_dout;
fifo_xpm #(.B(160), .N(16)) fifo_i (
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

wire [N-1:0]    env_raddr;
reg  [N-1:0]    env_raddr_r;
wire [L*32-1:0] env_rdata;
always @(posedge aclk) env_raddr_r <= env_raddr;
genvar i;
generate for (i=0;i<L;i=i+1) begin : GEN_mem
   bram_dp_xpm #(.OUT_REG_ENA(1), .N(N), .B(16)) mem_real_i (
      .clka(s0_axis_aclk), .clkb(aclk), .ena(mem_ena[i]), .enb(1'b1), .wea(mem_wea), .web(1'b0),
      .addra(mem_addra), .addrb(env_raddr_r), .dia(mem_dia[15:0]), .dib(16'h0000),
      .doa(), .dob(env_rdata[32*i +: 16]));
   bram_dp_xpm #(.OUT_REG_ENA(1), .N(N), .B(16)) mem_imag_i (
      .clka(s0_axis_aclk), .clkb(aclk), .ena(mem_ena[i]), .enb(1'b1), .wea(mem_wea), .web(1'b0),
      .addra(mem_addra), .addrb(env_raddr_r), .dia(mem_dia[31:16]), .dib(16'h0000),
      .doa(), .dob(env_rdata[32*i+16 +: 16]));
end endgenerate

// ------------------------------------------------------------------ tProc time zero (optional)
reg  tz_tog = 1'b0, tz_prev = 1'b0;
always @(posedge t_clk) begin
   tz_prev <= (t_time_abs_i == 48'd0);
   if ((t_time_abs_i != 48'd0) && tz_prev) tz_tog <= ~tz_tog;   // time leaves zero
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
wire        w_mode   = fifo_dout[146];
wire        w_stdy   = fifo_dout[147];
wire        w_phrst  = fifo_dout[148];

reg         act = 1'b0, lastc = 1'b0;
reg  [15:0] left;
reg  [N-1:0] addr0;
reg  [15:0] nsamp0;
reg  [31:0] tcnt = 32'd0, pinc_a, phase_a;
reg  [15:0] gain_a;
reg  [1:0]  outsel_a;
reg         mode_a = 1'b0, stdy_a = 1'b0;
reg         ev_v = 1'b0;           // a word (or a periodic replay) starts in this clock

wire done = !act || lastc;
assign fifo_rd_en = done & ~fifo_empty;

always @(posedge aclk) begin
   if (!aresetn) begin
      act <= 1'b0; lastc <= 1'b0; tcnt <= 32'd0; mode_a <= 1'b0; stdy_a <= 1'b0; ev_v <= 1'b0;
   end else begin
      tcnt <= tcnt + L;
      ev_v <= 1'b0;
      if (fifo_rd_en) begin
         ev_v <= 1'b1;
         act <= 1'b1;  left <= w_nsamp - 1;  lastc <= (w_nsamp == 16'd1);
         addr0 <= w_addr[N-1:0];  nsamp0 <= w_nsamp;
         pinc_a <= w_pinc;  phase_a <= w_phase;  gain_a <= w_gain;
         outsel_a <= w_outsel;  mode_a <= w_mode;  stdy_a <= w_stdy;
         if (w_phrst) tcnt <= 32'd0;
      end else if (done && act && mode_a) begin            // periodic: replay the word
         ev_v <= 1'b1;
         left <= nsamp0 - 1;  lastc <= (nsamp0 == 16'd1);
      end else if (done) begin
         act <= 1'b0;
      end else begin
         left <= left - 1;  lastc <= (left == 16'd1);
      end
      if (tzero) tcnt <= TZ_LOAD;
   end
end

// ------------------------------------------------------------------ datapath
// One start event per word: whole clocks, nsamp x 16 samples (nsamp = 0: 65536 clocks).
// Features of the core that the v6 word cannot express are off (SR, RAMPS, BB = 0).
// envelope read: register + 2-cycle BRAM = 3 cycles
wire [255:0] core_dout; wire core_dvalid;
wire [L*N-1:0] env_raddr_c;
cand_gen_core #(.L(L), .NE(N), .ENV_LAT(3), .COMPAT_HALF(COMPAT_HALF), .SR(0), .RAMPS(0), .BB(0)) core (
   .clk(aclk), .t(tcnt), .ev_valid(ev_v), .ev_sub(4'd0),
   .ev_dur({(nsamp0 == 16'd0), nsamp0, 4'd0}), .ev_pinc(pinc_a), .ev_phase(phase_a),
   .ev_gain(gain_a), .ev_grate(32'd0), .ev_frate(48'd0), .ev_dc(16'd0), .ev_addr(addr0),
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
