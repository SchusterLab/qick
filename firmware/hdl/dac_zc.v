`timescale 1ns/1ps
// DAC output stage between the full-speed generators of one RF-DAC tile and the RF data converter.
// Its purpose is dither: the RF-DAC's binary low bits make tones of small amplitude arrive wrong (a
// floor that does not shrink with the gain), and a uniform dither about 1024 LSB16 wide, gated to
// pulses, removes it. It also offers a DC offset and raw test codes for characterising the DAC.
//
// Four channels (s<c>_axis -> m<c>_axis), each LANES samples of 16 bits per clock (16 real
// samples on the full-speed tile 0). Latency 6 clocks in every mode: the stage replaces the
// stock 6-stage axis_register_slice_nb in front of each DAC, so with every feature off the
// output is the input delayed by 6 clocks, bit for bit, as before. tvalid out is always 1 and
// tready in is always 1, as the register slice did (the RF-DAC does not use them).
//
// Per channel, at each output sample (lane j, clock t):
//     x  = raw mode ? raw value : generator sample
//     y  = sat16( x + offset + dither )            (offset if enabled, dither if enabled and,
//                                                  with the gate bit, only while the generator's
//                                                  tvalid, i.e. a pulse, is high)
// Dither (u, v: independent k-bit uniform integers and b one more uniform bit, from a per-lane
// xorshift32, D = 2^k):
//     shape 0  RPDF        2u + b - D           every integer in [-D, D-1], white
//     shape 1  TPDF        u - v                triangular, white
//     shape 2  TPDF, high  u[n] - u[n-1]        triangular, zero at DC, peak at fs/2
//     shape 3  TPDF, low   u[n] + u[n-1] - (D-1) triangular, zero at fs/2
// (n-1 is the previous sample of the same channel: lane j-1, lane 0 takes lane LANES-1 of the
// previous clock.) k = 0 gives no dither. The triangular shapes are zero-mean; RPDF has mean -1/2
// (an even number of equally likely consecutive integers cannot have mean 0), applied only while
// dither is on. All shapes step in single LSB16: the RF-DAC drops the 2 low bits of the word, and
// a dither on every integer makes the average of its 14-bit output follow every 16-bit input
// value. (An odd-only RPDF, 2u - (D-1), skips half the residues: the averaged output then depends
// on the parity of the input, a 15-bit DAC, and at the smallest gains a tone can vanish.)
// Raw modes (the generator is ignored; every lane gets the same value each clock):
//     1 const     C0
//     2 square    C0 for P clocks, C1 for P clocks, repeating
//     3 triangle  from C0 up to C1 and back, STEP/65536 LSB per 2 clocks (C0 < C1)
// Sign mode (CTRL[14], over the raw mode): each sample is C1 where the generator's sample is >= 0
// and C0 where it is < 0, so a tone from the generator becomes a two-level pattern between two
// chosen codes at the tone's frequency and phase (reads the DAC's levels with an RF readout; phase
// 180 swaps the levels). Raw gate (CTRL[15]): raw and sign modes act only while the generator's
// tvalid is high (during pulses); otherwise its samples pass through.
//
// Registers (AXI-Lite, s_axi_aclk). Channel c at 0x20*c; writes go to shadow registers and
// take effect together when UPDATE is written (which also restarts the raw generator and
// reseeds the dither). Reads return the shadow registers.
//   0x00 CTRL    [0] offset on  [1] dither on  [2] dither only during pulses
//                [5:4] dither shape  [11:8] dither bits k (0..12)  [13:12] raw mode
//                [14] sign mode  [15] raw/sign only during pulses
//   0x04 OFFSET  [15:0] signed offset, LSB16
//   0x08 RAW     [15:0] C0, [31:16] C1 (signed)
//   0x0C PERIOD  [23:0] square half period, clocks (0 is taken as 1)
//   0x10 STEP    [30:0] triangle step, 1/65536 LSB16 per 2 clocks (bit 31 ignored)
//   0x14 SEED    [31:0] dither seed (lane and channel are mixed in; 0 is allowed)
//   0x18 UPDATE  write: apply this channel's shadow registers
// 0x100 ID 0x5A430001 ("ZC", version 1); 0x104 [7:0] channels, [15:8] lanes, [23:16] tile.
module dac_zc #(
   parameter LANES = 16,
   parameter TILE  = 0
) (
   // AXI-Lite (PS clock)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn" *)
   input  wire                 s_axi_aclk,
   input  wire                 s_axi_aresetn,
   input  wire [15:0]          s_axi_awaddr,
   input  wire [2:0]           s_axi_awprot,
   input  wire                 s_axi_awvalid,
   output reg                  s_axi_awready,
   input  wire [31:0]          s_axi_wdata,
   input  wire [3:0]           s_axi_wstrb,
   input  wire                 s_axi_wvalid,
   output reg                  s_axi_wready,
   output wire [1:0]           s_axi_bresp,
   output reg                  s_axi_bvalid,
   input  wire                 s_axi_bready,
   input  wire [15:0]          s_axi_araddr,
   input  wire [2:0]           s_axi_arprot,
   input  wire                 s_axi_arvalid,
   output reg                  s_axi_arready,
   output reg  [31:0]          s_axi_rdata,
   output wire [1:0]           s_axi_rresp,
   output reg                  s_axi_rvalid,
   input  wire                 s_axi_rready,
   // data (DAC tile clock)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s0_axis:s1_axis:s2_axis:s3_axis:m0_axis:m1_axis:m2_axis:m3_axis, ASSOCIATED_RESET aresetn" *)
   input  wire                 aclk,
   input  wire                 aresetn,
   input  wire [16*LANES-1:0]  s0_axis_tdata,  input wire s0_axis_tvalid, output wire s0_axis_tready,
   input  wire [16*LANES-1:0]  s1_axis_tdata,  input wire s1_axis_tvalid, output wire s1_axis_tready,
   input  wire [16*LANES-1:0]  s2_axis_tdata,  input wire s2_axis_tvalid, output wire s2_axis_tready,
   input  wire [16*LANES-1:0]  s3_axis_tdata,  input wire s3_axis_tvalid, output wire s3_axis_tready,
   output wire [16*LANES-1:0]  m0_axis_tdata,  output wire m0_axis_tvalid, input wire m0_axis_tready,
   output wire [16*LANES-1:0]  m1_axis_tdata,  output wire m1_axis_tvalid, input wire m1_axis_tready,
   output wire [16*LANES-1:0]  m2_axis_tdata,  output wire m2_axis_tvalid, input wire m2_axis_tready,
   output wire [16*LANES-1:0]  m3_axis_tdata,  output wire m3_axis_tvalid, input wire m3_axis_tready
);
   localparam NCH = 4;

   // ------------------------------------------------------------------ AXI-Lite
   reg [31:0] sh_ctrl [0:NCH-1], sh_off [0:NCH-1], sh_raw [0:NCH-1], sh_per [0:NCH-1],
              sh_step [0:NCH-1], sh_seed [0:NCH-1];
   reg [NCH-1:0] upd_tgl;
   reg [8:0] awa; reg aw_have, w_have; reg [31:0] wd;
   assign s_axi_bresp = 2'b00;
   assign s_axi_rresp = 2'b00;
   integer c;
   always @(posedge s_axi_aclk) begin
      if (!s_axi_aresetn) begin
         s_axi_awready <= 1'b0; s_axi_wready <= 1'b0; s_axi_bvalid <= 1'b0;
         aw_have <= 1'b0; w_have <= 1'b0; awa <= 9'd0; wd <= 32'd0; upd_tgl <= {NCH{1'b0}};
         for (c = 0; c < NCH; c = c + 1) begin
            sh_ctrl[c] <= 0; sh_off[c] <= 0; sh_raw[c] <= 0; sh_per[c] <= 0; sh_step[c] <= 0; sh_seed[c] <= 0;
         end
      end else begin
         s_axi_awready <= 1'b0; s_axi_wready <= 1'b0;
         if (s_axi_awvalid && !aw_have && !s_axi_awready) begin awa <= s_axi_awaddr; aw_have <= 1'b1; s_axi_awready <= 1'b1; end
         if (s_axi_wvalid && !w_have && !s_axi_wready) begin wd <= s_axi_wdata; w_have <= 1'b1; s_axi_wready <= 1'b1; end
         if (aw_have && w_have && !s_axi_bvalid) begin
            if (awa[8] == 1'b0 && awa[7:5] < NCH) begin
               case (awa[4:2])
                  3'd0: sh_ctrl[awa[7:5]] <= wd;
                  3'd1: sh_off[awa[7:5]]  <= wd;
                  3'd2: sh_raw[awa[7:5]]  <= wd;
                  3'd3: sh_per[awa[7:5]]  <= wd;
                  3'd4: sh_step[awa[7:5]] <= wd;
                  3'd5: sh_seed[awa[7:5]] <= wd;
                  3'd6: upd_tgl[awa[7:5]] <= ~upd_tgl[awa[7:5]];
                  default: ;
               endcase
            end
            aw_have <= 1'b0; w_have <= 1'b0; s_axi_bvalid <= 1'b1;
         end
         if (s_axi_bvalid && s_axi_bready) s_axi_bvalid <= 1'b0;
      end
   end
   always @(posedge s_axi_aclk) begin
      if (!s_axi_aresetn) begin
         s_axi_arready <= 1'b0; s_axi_rvalid <= 1'b0; s_axi_rdata <= 32'd0;
      end else begin
         s_axi_arready <= 1'b0;
         if (s_axi_arvalid && !s_axi_rvalid && !s_axi_arready) begin
            s_axi_arready <= 1'b1; s_axi_rvalid <= 1'b1;
            if (s_axi_araddr[8]) begin
               case (s_axi_araddr[2])
                  1'b0: s_axi_rdata <= 32'h5A430001;
                  1'b1: s_axi_rdata <= {8'd0, TILE[7:0], LANES[7:0], NCH[7:0]};
               endcase
            end else if (s_axi_araddr[7:5] < NCH) begin
               case (s_axi_araddr[4:2])
                  3'd0: s_axi_rdata <= sh_ctrl[s_axi_araddr[7:5]];
                  3'd1: s_axi_rdata <= sh_off[s_axi_araddr[7:5]];
                  3'd2: s_axi_rdata <= sh_raw[s_axi_araddr[7:5]];
                  3'd3: s_axi_rdata <= sh_per[s_axi_araddr[7:5]];
                  3'd4: s_axi_rdata <= sh_step[s_axi_araddr[7:5]];
                  3'd5: s_axi_rdata <= sh_seed[s_axi_araddr[7:5]];
                  default: s_axi_rdata <= 32'd0;
               endcase
            end else s_axi_rdata <= 32'd0;
         end
         if (s_axi_rvalid && s_axi_rready) s_axi_rvalid <= 1'b0;
      end
   end

   // ------------------------------------------------------------------ channels
   wire [16*LANES-1:0] sd [0:NCH-1]; wire [NCH-1:0] sv;
   wire [16*LANES-1:0] md [0:NCH-1];
   assign sd[0] = s0_axis_tdata; assign sd[1] = s1_axis_tdata; assign sd[2] = s2_axis_tdata; assign sd[3] = s3_axis_tdata;
   assign sv = {s3_axis_tvalid, s2_axis_tvalid, s1_axis_tvalid, s0_axis_tvalid};
   assign m0_axis_tdata = md[0]; assign m1_axis_tdata = md[1]; assign m2_axis_tdata = md[2]; assign m3_axis_tdata = md[3];
   assign {s0_axis_tready, s1_axis_tready, s2_axis_tready, s3_axis_tready} = 4'b1111;
   assign {m0_axis_tvalid, m1_axis_tvalid, m2_axis_tvalid, m3_axis_tvalid} = 4'b1111;

   genvar g;
   generate for (g = 0; g < NCH; g = g + 1) begin : G_ch
      dac_zc_ch #(.LANES(LANES), .CH(g)) ch_i (
         .clk(aclk), .rstn(aresetn), .upd_tgl_a(upd_tgl[g]),
         .sh_ctrl(sh_ctrl[g]), .sh_off(sh_off[g]), .sh_raw(sh_raw[g]), .sh_per(sh_per[g]),
         .sh_step(sh_step[g]), .sh_seed(sh_seed[g]),
         .din(sd[g]), .vin(sv[g]), .dout(md[g]));
   end endgenerate
endmodule


// One channel, in the DAC clock domain.
module dac_zc_ch #(
   parameter LANES = 16,
   parameter CH    = 0
) (
   input  wire                clk,
   input  wire                rstn,
   input  wire                upd_tgl_a,     // toggles in the AXI domain after the shadow registers are written
   input  wire [31:0]         sh_ctrl, sh_off, sh_raw, sh_per, sh_step, sh_seed,
   input  wire [16*LANES-1:0] din,
   input  wire                vin,
   output wire [16*LANES-1:0] dout
);
   // update: toggle synchroniser; the shadow registers are stable when the toggle arrives
   (* ASYNC_REG = "TRUE" *) reg tgl_s0, tgl_s1;
   reg tgl_s2, load;
   always @(posedge clk) begin
      tgl_s0 <= upd_tgl_a; tgl_s1 <= tgl_s0; tgl_s2 <= tgl_s1;
      load <= rstn & (tgl_s1 ^ tgl_s2);
   end
   // the configuration bits that steer all 16 lanes are replicated by synthesis (fanout, 599 MHz)
   (* max_fanout = 32 *) reg cfg_off_en;
   reg        cfg_dith_en, cfg_gate;
   (* max_fanout = 32 *) reg [1:0] cfg_shape, cfg_raw;
   (* max_fanout = 32 *) reg cfg_sign, cfg_rgate;
   reg [3:0]  cfg_k;
   reg [15:0] cfg_off;
   reg signed [15:0] cfg_c0, cfg_c1;
   reg [23:0] cfg_per;
   reg [31:0] cfg_step, cfg_seed;
   always @(posedge clk) begin
      if (!rstn) begin
         cfg_off_en <= 0; cfg_dith_en <= 0; cfg_gate <= 0; cfg_shape <= 0; cfg_raw <= 0; cfg_k <= 0;
         cfg_sign <= 0; cfg_rgate <= 0;
         cfg_off <= 0; cfg_c0 <= 0; cfg_c1 <= 0; cfg_per <= 0; cfg_step <= 0; cfg_seed <= 0;
      end else if (load) begin
         cfg_off_en <= sh_ctrl[0]; cfg_dith_en <= sh_ctrl[1]; cfg_gate <= sh_ctrl[2];
         cfg_shape <= sh_ctrl[5:4]; cfg_k <= (sh_ctrl[11:8] > 4'd12) ? 4'd12 : sh_ctrl[11:8];
         cfg_raw <= sh_ctrl[13:12]; cfg_sign <= sh_ctrl[14]; cfg_rgate <= sh_ctrl[15];
         cfg_off <= sh_off[15:0]; cfg_c0 <= sh_raw[15:0]; cfg_c1 <= sh_raw[31:16];
         cfg_per <= sh_per[23:0]; cfg_step <= sh_step; cfg_seed <= sh_seed;
      end
   end
   reg load_d;   // the generators restart one clock after the configuration is loaded
   always @(posedge clk) load_d <= load;

   // ---------------------------------------------------------------- raw generator
   // Timing at 599 MHz: the square counts down to 0 (a zero detect, not a compare with P-1), the
   // triangle works in 33 bits (no wrap to guard against) with the candidate and the commit on
   // alternate clocks, and the constants derived from the configuration are registered. The turn
   // test is made on the candidate clock against precomputed limits (cand >= hi  <=>  acc >= hi - step,
   // cand <= lo  <=>  acc <= lo + step, exact in 34 bits), so the commit clock is a registered flag and a
   // mux; the output is the same, clock for clock, as testing the candidate itself.
   (* max_fanout = 64 *) reg [15:0] raw_val;
   reg         sq_lvl; reg [23:0] sq_cnt, per_m1_r;
   reg  signed [32:0] tri_acc, tri_cand; reg tri_dir, tri_ph;
   reg  signed [32:0] lo_r, hi_r; reg tri_ok_r;
   reg  signed [33:0] hms_r, lps_r; reg tri_turn;   // hi - step, lo + step; turn at the next commit
   wire signed [32:0] lo = {cfg_c0[15], cfg_c0, 16'd0}, hi = {cfg_c1[15], cfg_c1, 16'd0};
   wire signed [32:0] stp = {2'b00, cfg_step[30:0]};
   wire [23:0] per_m1 = (cfg_per == 24'd0) ? 24'd0 : cfg_per - 24'd1;
   always @(posedge clk) begin
      per_m1_r <= per_m1; lo_r <= lo; hi_r <= hi; tri_ok_r <= (cfg_c0 < cfg_c1);
      hms_r <= {hi[32], hi} - {1'b0, stp}; lps_r <= {lo[32], lo} + {1'b0, stp};
      if (!rstn || load_d) begin
         sq_lvl <= 1'b0; sq_cnt <= per_m1; tri_acc <= lo; tri_cand <= lo; tri_dir <= 1'b0; tri_ph <= 1'b0;
         tri_turn <= 1'b0; raw_val <= cfg_c0;
      end else begin
         // square: P clocks per level
         if (sq_cnt == 24'd0) begin sq_cnt <= per_m1_r; sq_lvl <= ~sq_lvl; end
         else sq_cnt <= sq_cnt - 24'd1;
         // triangle, one step every 2 clocks
         tri_ph <= ~tri_ph;
         if (!tri_ph) begin
            tri_cand <= tri_dir ? tri_acc - stp : tri_acc + stp;
            tri_turn <= tri_dir ? ($signed({tri_acc[32], tri_acc}) <= lps_r) : ($signed({tri_acc[32], tri_acc}) >= hms_r);
         end else if (!tri_dir) begin
            if (tri_turn) begin tri_acc <= hi_r; tri_dir <= 1'b1; end
            else tri_acc <= tri_cand;
         end else begin
            if (tri_turn) begin tri_acc <= lo_r; tri_dir <= 1'b0; end
            else tri_acc <= tri_cand;
         end
         case (cfg_raw)
            2'd2:    raw_val <= sq_lvl ? cfg_c1 : cfg_c0;
            2'd3:    raw_val <= tri_ok_r ? tri_acc[31:16] : cfg_c0;
            default: raw_val <= cfg_c0;
         endcase
      end
   end

   // ---------------------------------------------------------------- dither sources
   // per-lane xorshift32 (13, 17, 5); u from bits [k-1:0], v from bits [16+k-1:16], b from bit 31
   reg  [31:0] st [0:LANES-1];
   // masked uniforms, registered (timing): um = u, vm = v, bm = b of each lane; um_pl = lane LANES-1's
   // um of the previous clock; dmax_r = D - 1, dd_r = D
   reg  [12:0] um [0:LANES-1], vm [0:LANES-1], um_pl;
   reg         bm [0:LANES-1];
   (* max_fanout = 32 *) reg [12:0] dmax_r, dd_r;
   wire [31:0] mask = (32'd1 << cfg_k) - 32'd1;
   function [31:0] xs32(input [31:0] x);
      reg [31:0] a, b;
      begin
         a = x ^ (x << 13); b = a ^ (a >> 17); xs32 = b ^ (b << 5);
      end
   endfunction
   function [31:0] seed_of(input [31:0] s, input integer lane);
      reg [31:0] t;
      begin
         t = s ^ (32'h9E3779B9 * (lane + 1)) ^ (32'h85EBCA6B * (CH + 1));
         seed_of = (t == 32'd0) ? 32'h6A09E667 : t;
      end
   endfunction
   integer jj, j;
   always @(posedge clk) begin
      if (!rstn || load) begin   // reseeded with the configuration, so the first dithered sample uses the new seed
         for (jj = 0; jj < LANES; jj = jj + 1) st[jj] <= seed_of(rstn ? sh_seed : 32'd0, jj);
      end else begin
         for (jj = 0; jj < LANES; jj = jj + 1) st[jj] <= xs32(st[jj]);
      end
   end
   always @(posedge clk) begin
      for (jj = 0; jj < LANES; jj = jj + 1) begin
         um[jj] <= st[jj][12:0] & mask[12:0];
         vm[jj] <= st[jj][28:16] & mask[12:0];
         bm[jj] <= st[jj][31];
      end
      um_pl <= um[LANES-1];
      dmax_r <= mask[12:0];
      dd_r <= mask[12:0] + 13'd1;
   end

   // ---------------------------------------------------------------- datapath, 6 registers
   reg [16*LANES-1:0] x1;  reg v1;                   // r1
   (* max_fanout = 32 *) reg sign_act1, raw_act1;    // r1: sign / raw source for this clock (timing)
   reg signed [15:0]  x2 [0:LANES-1];                // r2
   reg signed [13:0]  d2 [0:LANES-1];
   reg                dith_on2;
   reg signed [16:0]  s3 [0:LANES-1];                // r3
   reg signed [13:0]  d3 [0:LANES-1];
   reg signed [17:0]  s4 [0:LANES-1];                // r4
   reg [16*LANES-1:0] y5, y6;                        // r5, r6
   wire signed [13:0] dmax = $signed({1'b0, dmax_r});       // D - 1
   wire signed [14:0] dd   = $signed({2'b0, dd_r});         // D
   always @(posedge clk) begin
      if (!rstn) begin
         x1 <= 0; v1 <= 1'b0; sign_act1 <= 1'b0; raw_act1 <= 1'b0; dith_on2 <= 1'b0; y5 <= 0; y6 <= 0;
         for (j = 0; j < LANES; j = j + 1) begin x2[j] <= 0; d2[j] <= 0; s3[j] <= 0; d3[j] <= 0; s4[j] <= 0; end
      end else begin
         x1 <= din; v1 <= vin;
         sign_act1 <= cfg_sign & (~cfg_rgate | vin);
         raw_act1  <= ~cfg_sign & (cfg_raw != 2'd0) & (~cfg_rgate | vin);
         dith_on2 <= cfg_dith_en & (cfg_k != 4'd0) & (~cfg_gate | v1);
         for (j = 0; j < LANES; j = j + 1) begin
            // r2: source select and dither value
            x2[j] <= sign_act1 ? (x1[16*j+15] ? cfg_c0 : cfg_c1) : raw_act1 ? raw_val : x1[16*j +: 16];
            case (cfg_shape)
               2'd0: d2[j] <= $signed({1'b0, um[j], bm[j]}) - dd;   // 2u + b - D
               2'd1: d2[j] <= $signed({1'b0, um[j]}) - $signed({1'b0, vm[j]});
               2'd2: d2[j] <= $signed({1'b0, um[j]}) - $signed({1'b0, (j == 0) ? um_pl : um[(j+LANES-1)%LANES]});
               2'd3: d2[j] <= $signed({1'b0, um[j]}) + $signed({1'b0, (j == 0) ? um_pl : um[(j+LANES-1)%LANES]}) - dmax;
            endcase
            // r3: offset
            s3[j] <= x2[j] + (cfg_off_en ? $signed(cfg_off) : 16'sd0);
            d3[j] <= dith_on2 ? d2[j] : 14'sd0;
            // r4: dither
            s4[j] <= s3[j] + d3[j];
            // r5: saturate
            y5[16*j +: 16] <= (s4[j] > 18'sd32767) ? 16'h7fff : (s4[j] < -18'sd32768) ? 16'h8000 : s4[j][15:0];
         end
         y6 <= y5;
      end
   end
   assign dout = y6;
endmodule
