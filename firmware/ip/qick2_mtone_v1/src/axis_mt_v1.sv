// axis_mt_v1: QICK II multi-tone readout generator (mt_core) behind the ports of the tone
// generators in the QICK II top: AXI-Lite registers, today's 160-bit wave word from one
// player (s1_axis), 16 samples per clock out (m_axis), the tProc time base for time zero.
// Lab-only, experimental: see slab/notes/qick2-generator.md section 15.
//
// Wave word (one pulse; the player's fields, v6 layout):
//   [NT-1:0]   tone mask (the frequency field: tone k plays when bit k is set)
//   [63:32]    common phase, added to every tone's phase (2^-32 turn)
//   [111:96]   gain G (signed): scales the envelope
//   [143:128]  length in clocks (0: 65536)
//   [146]      periodic: replay while no other word is queued
//   [148]      phrst: zero the sample counter at this word
//   other fields are ignored (no envelope address, outsel, stdysel: idle output is 0)
// Words play back to back, one after the other, as axis_signal_gen_v6 plays them.
//
// Phase rule: tone k, sample j of the clock whose sample count is t:
//   theta = f_k (t + j) + phi_k + phase  (mod 2^32)
// The sample count advances 16 per clock and is loaded with TZ_LOAD when the tProc time
// leaves zero (TIME_ZERO = 1), or zeroed by phrst. With TZ_LOAD = 0 every tone is
// phase-coherent from time zero, whatever the pulse starts: the emulator and the readout's
// demodulation (same frequency word, same time zero) agree for every pulse.
//
// Registers (AXI clock; byte addresses):
//   0x000 CTRL   w  [0] COMMIT: copy all staged registers below to the generator at once
//                   (taken in the generator clock; STATUS[0] until then); [1] clear CLIP
//   0x004 STATUS r  [0] commit pending, [1] CLIP (sticky: an output sample saturated)
//   0x008 INFO   r  [7:0] NT, [15:8] NS, [31:16] 0x4D31 ("M1")
//   0x00C ETOP   rw [15:0] flat-top value of the envelope (32767: unity)
//   0x040 + 16k  tone k (k < NT): +0 FREQ (fs / 2^32 per sample), +4 PHASE (2^-32 turn),
//                +8 GAIN [15:0] (signed)
//   0x100 + 16s  envelope slot s (s < NS rise, NS <= s < 2 NS fall), an order-2 gain
//                segment: +0 {LEN [31:16] clocks (0: unused), GAIN [15:0]}, +4 GRATE,
//                +8 GACC [27:0] (gen_model / gain_segments fields)
// The staged registers are written freely; COMMIT applies them between pulses (a commit
// during a pulse changes it mid-way; j f_k follows FREQ within 16 clocks).
`timescale 1ns/1ps
module axis_mt_v1 #(
   parameter NT        = 6,
   parameter NS        = 4,
   parameter TIME_ZERO = 1,
   parameter TZ_LOAD   = 0
)(
   input  wire          s_axi_aclk,
   input  wire          s_axi_aresetn,
   input  wire [9:0]    s_axi_awaddr,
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
   input  wire [9:0]    s_axi_araddr,
   input  wire [2:0]    s_axi_arprot,
   input  wire          s_axi_arvalid,
   output reg           s_axi_arready,
   output reg  [31:0]   s_axi_rdata,
   output wire [1:0]    s_axi_rresp,
   output reg           s_axi_rvalid,
   input  wire          s_axi_rready,
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [159:0]  s1_axis_tdata,
   input  wire          s1_axis_tvalid,
   output wire          s1_axis_tready,
   input  wire          m_axis_tready,
   output wire          m_axis_tvalid,
   output wire [255:0]  m_axis_tdata,
   output wire          clip,          // aclk: one clock per output word with a saturated sample
   input  wire          t_clk,
   input  wire [47:0]   t_time_abs
);
localparam L = 16;
assign s_axi_bresp = 2'b00; assign s_axi_rresp = 2'b00;

// ================================================================ AXI side: staged registers
reg [31:0] r_f [0:NT-1], r_ph [0:NT-1]; reg [15:0] r_g [0:NT-1];
reg [15:0] r_sg [0:2*NS-1], r_sl [0:2*NS-1]; reg [31:0] r_sr [0:2*NS-1]; reg [27:0] r_sa [0:2*NS-1];
reg [15:0] r_etop = 16'd32767;
reg c_tog = 1'b0, clr_tog = 1'b0;
wire busy_a;
(* ASYNC_REG = "TRUE" *) reg [1:0] clip_s = 2'b00;
wire clip_g;
integer i;
initial for (i = 0; i < 2*NS; i = i + 1) begin r_sg[i] = 0; r_sl[i] = 0; r_sr[i] = 0; r_sa[i] = 0; end
initial for (i = 0; i < NT; i = i + 1) begin r_f[i] = 0; r_ph[i] = 0; r_g[i] = 0; end
wire [9:0] wa = s_axi_awaddr, ra = s_axi_araddr;
wire [3:0] wk = wa[7:4], rk = ra[7:4];
always @(posedge s_axi_aclk) begin
   clip_s <= {clip_s[0], clip_g};
   if (!s_axi_aresetn) begin
      s_axi_awready <= 1'b0; s_axi_wready <= 1'b0; s_axi_bvalid <= 1'b0; s_axi_arready <= 1'b0; s_axi_rvalid <= 1'b0;
   end else begin
      s_axi_awready <= 1'b0; s_axi_wready <= 1'b0; s_axi_arready <= 1'b0;
      if (s_axi_awvalid && s_axi_wvalid && !s_axi_awready && !s_axi_bvalid) begin
         s_axi_awready <= 1'b1; s_axi_wready <= 1'b1; s_axi_bvalid <= 1'b1;
         if (wa == 10'h000) begin
            if (s_axi_wdata[0] && !busy_a) c_tog <= ~c_tog;
            if (s_axi_wdata[1]) clr_tog <= ~clr_tog;
         end else if (wa == 10'h00C) r_etop <= s_axi_wdata[15:0];
         else if (wa[9:8] == 2'b00 && wa[7:6] != 2'b00 && (wa[7:4] - 4'd4) < NT) begin
            case (wa[3:2])
               2'd0: r_f[wa[7:4] - 4'd4]  <= s_axi_wdata;
               2'd1: r_ph[wa[7:4] - 4'd4] <= s_axi_wdata;
               2'd2: r_g[wa[7:4] - 4'd4]  <= s_axi_wdata[15:0];
               default: ;
            endcase
         end else if (wa[9:8] == 2'b01 && wk < 2*NS) begin
            case (wa[3:2])
               2'd0: begin r_sg[wk] <= s_axi_wdata[15:0]; r_sl[wk] <= s_axi_wdata[31:16]; end
               2'd1: r_sr[wk] <= s_axi_wdata;
               2'd2: r_sa[wk] <= s_axi_wdata[27:0];
               default: ;
            endcase
         end
      end
      if (s_axi_bvalid && s_axi_bready) s_axi_bvalid <= 1'b0;
      if (s_axi_arvalid && !s_axi_arready && !s_axi_rvalid) begin
         s_axi_arready <= 1'b1; s_axi_rvalid <= 1'b1;
         s_axi_rdata <= 32'd0;
         if (ra == 10'h004) s_axi_rdata <= {30'd0, clip_s[1], busy_a};
         else if (ra == 10'h008) s_axi_rdata <= {16'h4D31, 8'(NS), 8'(NT)};
         else if (ra == 10'h00C) s_axi_rdata <= {16'd0, r_etop};
         else if (ra[9:8] == 2'b00 && ra[7:6] != 2'b00 && (ra[7:4] - 4'd4) < NT)
            s_axi_rdata <= (ra[3:2] == 2'd0) ? r_f[ra[7:4] - 4'd4] : (ra[3:2] == 2'd1) ? r_ph[ra[7:4] - 4'd4] :
                           (ra[3:2] == 2'd2) ? {16'd0, r_g[ra[7:4] - 4'd4]} : 32'd0;
         else if (ra[9:8] == 2'b01 && rk < 2*NS)
            s_axi_rdata <= (ra[3:2] == 2'd0) ? {r_sl[rk], r_sg[rk]} : (ra[3:2] == 2'd1) ? r_sr[rk] :
                           (ra[3:2] == 2'd2) ? {4'd0, r_sa[rk]} : 32'd0;
      end
      if (s_axi_rvalid && s_axi_rready) s_axi_rvalid <= 1'b0;
   end
end

// ================================================================ commit into aclk
// The staged registers are quasi-static while the toggle crosses (writes during a pending
// commit are the user's error); taken CDLY clocks after the two-flop synchroniser.
localparam CDLY = 4, KS = 2 + CDLY;
(* ASYNC_REG = "TRUE" *) reg [1:0] c_s = 2'b00, clr_s = 2'b00;
reg [KS:2] c_d = 0; reg clr_d = 1'b0;
reg [NT*32-1:0] tf = 0, tph = 0; reg [NT*16-1:0] tg = 0;
reg [2*NS*16-1:0] sg_g = 0, sg_len = 0; reg [2*NS*32-1:0] sg_grate = 0; reg [2*NS*28-1:0] sg_gacc = 0;
reg [15:0] etop = 16'd32767;
always @(posedge aclk) begin
   c_s <= {c_s[0], c_tog};  c_d <= {c_d[KS-1:2], c_s[1]};
   clr_s <= {clr_s[0], clr_tog};  clr_d <= clr_s[1];
   if (c_d[KS] ^ c_d[KS-1]) begin
      for (i = 0; i < NT; i = i + 1) begin
         tf[32*i +: 32] <= r_f[i];  tph[32*i +: 32] <= r_ph[i];  tg[16*i +: 16] <= r_g[i];
      end
      for (i = 0; i < 2*NS; i = i + 1) begin
         sg_g[16*i +: 16] <= r_sg[i];  sg_len[16*i +: 16] <= r_sl[i];
         sg_grate[32*i +: 32] <= r_sr[i];  sg_gacc[28*i +: 28] <= r_sa[i];
      end
      etop <= r_etop;
   end
end
(* ASYNC_REG = "TRUE" *) reg [1:0] cb_s = 2'b00;
always @(posedge s_axi_aclk) cb_s <= {cb_s[0], c_d[KS]};
assign busy_a = cb_s[1] ^ c_tog;
// sticky clip (aclk), cleared from AXI
reg clip_st = 1'b0;
wire core_clip;
always @(posedge aclk) begin
   if (clr_s[1] ^ clr_d) clip_st <= 1'b0;
   else if (core_clip) clip_st <= 1'b1;
end
assign clip_g = clip_st;
assign clip = core_clip;

// ================================================================ wave words (as sg_b_top)
wire          fifo_rd_en, fifo_full, fifo_empty;
wire [159:0]  fifo_dout;
fifo_xpm #(.B(160), .N(16)) fifo_i (
   .rstn(aresetn), .clk(aclk),
   .wr_en(s1_axis_tvalid), .din(s1_axis_tdata),
   .rd_en(fifo_rd_en), .dout(fifo_dout),
   .full(fifo_full), .empty(fifo_empty));
assign s1_axis_tready = ~fifo_full;

reg  tz_tog = 1'b0, tz_prev = 1'b0;
always @(posedge t_clk) begin
   tz_prev <= (t_time_abs == 48'd0);
   if ((t_time_abs != 48'd0) && tz_prev) tz_tog <= ~tz_tog;
end
(* ASYNC_REG = "TRUE" *) reg tz_s1 = 1'b0, tz_s2 = 1'b0;
reg tz_s3 = 1'b0;
always @(posedge aclk) begin tz_s1 <= tz_tog; tz_s2 <= tz_s1; tz_s3 <= tz_s2; end
wire tzero = (TIME_ZERO != 0) && (tz_s2 != tz_s3);

wire [31:0] w_mask   = fifo_dout[31:0];
wire [31:0] w_phase  = fifo_dout[63:32];
wire [15:0] w_gain   = fifo_dout[111:96];
wire [15:0] w_nsamp  = fifo_dout[143:128];
wire        w_mode   = fifo_dout[146];
wire        w_phrst  = fifo_dout[148];

reg         act = 1'b0, lastc = 1'b0, mode_a = 1'b0, ev_v = 1'b0;
reg  [15:0] left, nsamp0;
reg  [31:0] tcnt = 32'd0, phase_a, mask_a;
reg  [15:0] gain_a;
wire done = !act || lastc;
assign fifo_rd_en = done & ~fifo_empty;
always @(posedge aclk) begin
   if (!aresetn) begin
      act <= 1'b0; lastc <= 1'b0; tcnt <= 32'd0; mode_a <= 1'b0; ev_v <= 1'b0;
   end else begin
      tcnt <= tcnt + L;
      ev_v <= 1'b0;
      if (fifo_rd_en) begin
         ev_v <= 1'b1;  act <= 1'b1;  left <= w_nsamp - 1;  lastc <= (w_nsamp == 16'd1);
         nsamp0 <= w_nsamp;  phase_a <= w_phase;  gain_a <= w_gain;  mask_a <= w_mask;  mode_a <= w_mode;
         if (w_phrst) tcnt <= 32'd0;
      end else if (done && act && mode_a) begin
         ev_v <= 1'b1;  left <= nsamp0 - 1;  lastc <= (nsamp0 == 16'd1);
      end else if (done) begin
         act <= 1'b0;
      end else begin
         left <= left - 1;  lastc <= (left == 16'd1);
      end
      if (tzero) tcnt <= TZ_LOAD;
   end
end

mt_core #(.NT(NT), .NS(NS)) core (
   .clk(aclk), .t(tcnt), .ev_valid(ev_v), .ev_nclk({(nsamp0 == 16'd0), nsamp0}),
   .ev_mask(mask_a[NT-1:0]), .ev_gain(gain_a), .ev_phase(phase_a),
   .tf(tf), .tph(tph), .tg(tg), .sg_g(sg_g), .sg_grate(sg_grate), .sg_gacc(sg_gacc), .sg_len(sg_len),
   .etop(etop), .dout(m_axis_tdata), .dvalid(m_axis_tvalid), .clip(core_clip));

endmodule
