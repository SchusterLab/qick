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
// are not followed: only phrst and time zero move this counter. TZ_FREE_REG = 1 (AXI register 2,
// bit 0) turns the time-zero load off at run time, for the library's phase_ref 'free'.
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
   input  wire               TZ_FREE_REG,   // s_axi domain, quasi-static: 1 = ignore time zero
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
reg  [N-1:0]    env_raddr_r, env_raddr_r2;
wire [L*32-1:0] env_q;
reg  [L*32-1:0] env_rdata;
always @(posedge aclk) begin env_raddr_r <= env_raddr; env_raddr_r2 <= env_raddr_r; env_rdata <= env_q; end
xpm_memory_sdpram #(
   .ADDR_WIDTH_A(N), .ADDR_WIDTH_B(N), .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(8),
   .CASCADE_HEIGHT(0), .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
   .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"), .MEMORY_OPTIMIZATION("true"),
   .MEMORY_PRIMITIVE("ultra"), .MEMORY_SIZE((1<<N)*L*32), .MESSAGE_CONTROL(0),
   .READ_DATA_WIDTH_B(L*32), .READ_LATENCY_B(3), .READ_RESET_VALUE_B("0"),
   .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"), .SIM_ASSERT_CHK(0), .USE_EMBEDDED_CONSTRAINT(0),
   .USE_MEM_INIT(0), .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(L*32),
   .WRITE_MODE_B("read_first")
) env_mem_i (
   .clka(aclk), .ena(uw_en), .wea(uw_be), .addra(uw_addr), .dina(uw_data), .injectdbiterra(1'b0),
   .injectsbiterra(1'b0),
   .clkb(aclk), .enb(1'b1), .addrb(env_raddr_r2), .doutb(env_q), .regceb(1'b1), .rstb(1'b0),
   .sleep(1'b0), .dbiterrb(), .sbiterrb());

// ------------------------------------------------------------------ tProc time zero (optional)
reg  tz_tog = 1'b0, tz_prev = 1'b0;
always @(posedge t_clk) begin
   tz_prev <= (t_time_abs_i == 48'd0);
   if ((t_time_abs_i != 48'd0) && tz_prev) tz_tog <= ~tz_tog;   // time leaves zero
end
(* ASYNC_REG = "TRUE" *) reg tz_s1 = 1'b0, tz_s2 = 1'b0;
reg tz_s3 = 1'b0;
always @(posedge aclk) begin tz_s1 <= tz_tog; tz_s2 <= tz_s1; tz_s3 <= tz_s2; end
(* ASYNC_REG = "TRUE" *) reg tzf_s1 = 1'b0, tzf_s2 = 1'b0;
always @(posedge aclk) begin tzf_s1 <= TZ_FREE_REG; tzf_s2 <= tzf_s1; end
wire tzero = (TIME_ZERO != 0) && !tzf_s2 && (tz_s2 != tz_s3);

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
// envelope read: ENV_LAT cycles (above)
wire [255:0] core_dout; wire core_dvalid;
wire [L*N-1:0] env_raddr_c;
cand_gen_core #(.L(L), .NE(N), .ENV_LAT(ENV_LAT), .COMPAT_HALF(COMPAT_HALF), .SR(0), .RAMPS(0), .BB(0)) core (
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
