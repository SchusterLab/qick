`timescale 1ns/1ps
// DAC output stage between the full-speed generators of one RF-DAC tile and the RF data converter:
// dither only (the minimal stage).
//
// The RF-DAC's binary low bits make tones of small amplitude arrive wrong (a floor that does not
// shrink with the gain); a uniform dither about 1024 LSB16 wide, gated to pulses, removes it. This
// stage does that and nothing else: bypass, and gated uniform (RPDF) dither of k bits. The full
// stage (offset, raw test codes, sign mode, triangular dither shapes) is the same module on the
// feat/dac-zc-stage branch; this one is that stage with those features removed, and for every
// setting it keeps it gives the same output, sample for sample (checked in
// firmware/hdl/tb_dac_zc/, full and minimal stage side by side).
//
// Four channels (s<c>_axis -> m<c>_axis), each LANES samples of 16 bits per clock (16 real
// samples on the full-speed tile 0). Latency 6 clocks: the stage replaces the stock 6-stage
// axis_register_slice_nb in front of each DAC, so with dither off the output is the input
// delayed by 6 clocks, bit for bit, as before. tvalid out is always 1 and tready in is always 1,
// as the register slice did (the RF-DAC does not use them).
//
// Per channel, at each output sample (lane j, clock t):
//     y  = sat16( x + dither )      dither if enabled and, with the gate bit, only while the
//                                   generator's tvalid (a pulse) is high
//     dither = 2u + b - D, u a k-bit uniform integer and b one more uniform bit from a per-lane
//              xorshift32, D = 2^k: every integer in [-D, D-1], white, mean -1/2 (an even number
//              of equally likely consecutive integers cannot have mean 0; applied only while
//              dither is on). k = 0 gives no dither.
//     The dither steps in single LSB16: the RF-DAC drops the 2 low bits of the word, and a dither
//     on every integer makes the average of its 14-bit output follow every 16-bit input value.
//     (An odd-only dither, 2u - (D-1), skips half the residues: the averaged output then depends
//     on the parity of the input, a 15-bit DAC, and at the smallest gains a tone can vanish.)
//
// Registers (AXI-Lite, s_axi_aclk), the addresses of the full stage. Channel c at 0x20*c; writes
// go to shadow registers and take effect together when UPDATE is written (which also reseeds the
// dither). Fields of the full stage that this one does not have are accepted and ignored, and
// read 0.
//   0x00 CTRL    [1] dither on  [2] dither only during pulses  [11:8] dither bits k (0..12, more
//                is taken as 12); reads back these bits only ([0], [5:4], [15:12] read 0)
//   0x04 OFFSET, 0x08 RAW, 0x0C PERIOD, 0x10 STEP: not present, read 0
//   0x14 SEED    [31:0] dither seed (lane and channel are mixed in; 0 is allowed)
//   0x18 UPDATE  write: apply this channel's shadow registers
// 0x100 ID 0x5A430001 ("ZC", version 1)
// 0x104 [7:0] channels, [15:8] lanes, [23:16] tile, [31:24] features this stage does NOT have
//       (0 on the full stage): [24] offset, [25] raw codes and sign mode, [26] dither shapes
//       other than RPDF. Here 0x07.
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
   localparam [7:0] MISSING = 8'h07;   // no offset, no raw/sign, RPDF only
   // ------------------------------------------------------------------ AXI-Lite
   // CTRL keeps only the bits this stage has: [1] dither on, [2] gate, [11:8] k
   reg [31:0] sh_ctrl [0:NCH-1], sh_seed [0:NCH-1];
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
            sh_ctrl[c] <= 0; sh_seed[c] <= 0;
         end
      end else begin
         s_axi_awready <= 1'b0; s_axi_wready <= 1'b0;
         if (s_axi_awvalid && !aw_have && !s_axi_awready) begin awa <= s_axi_awaddr; aw_have <= 1'b1; s_axi_awready <= 1'b1; end
         if (s_axi_wvalid && !w_have && !s_axi_wready) begin wd <= s_axi_wdata; w_have <= 1'b1; s_axi_wready <= 1'b1; end
         if (aw_have && w_have && !s_axi_bvalid) begin
            if (awa[8] == 1'b0 && awa[7:5] < NCH) begin
               case (awa[4:2])
                  3'd0: sh_ctrl[awa[7:5]] <= wd & 32'h00000F06;
                  3'd5: sh_seed[awa[7:5]] <= wd;
                  3'd6: upd_tgl[awa[7:5]] <= ~upd_tgl[awa[7:5]];
                  default: ;   // OFFSET, RAW, PERIOD, STEP: not present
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
                  1'b1: s_axi_rdata <= {MISSING, TILE[7:0], LANES[7:0], NCH[7:0]};
               endcase
            end else if (s_axi_araddr[7:5] < NCH) begin
               case (s_axi_araddr[4:2])
                  3'd0: s_axi_rdata <= sh_ctrl[s_axi_araddr[7:5]];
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
         .sh_ctrl(sh_ctrl[g]), .sh_seed(sh_seed[g]),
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
   input  wire [31:0]         sh_ctrl, sh_seed,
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
   reg        cfg_dith_en, cfg_gate;
   reg [3:0]  cfg_k;
   always @(posedge clk) begin
      if (!rstn) begin
         cfg_dith_en <= 0; cfg_gate <= 0; cfg_k <= 0;
      end else if (load) begin
         cfg_dith_en <= sh_ctrl[1]; cfg_gate <= sh_ctrl[2];
         cfg_k <= (sh_ctrl[11:8] > 4'd12) ? 4'd12 : sh_ctrl[11:8];
      end
   end
   // ---------------------------------------------------------------- dither source
   // per-lane xorshift32 (13, 17, 5); u from bits [k-1:0], b from bit 31
   reg  [31:0] st [0:LANES-1];
   reg  [11:0] um [0:LANES-1];                       // masked uniform of each lane, registered
   reg         bm [0:LANES-1];                       // extra bit of each lane, registered
   (* max_fanout = 32 *) reg [12:0] dd_r;            // D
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
         um[jj] <= st[jj][11:0] & mask[11:0];
         bm[jj] <= st[jj][31];
      end
      dd_r <= mask[12:0] + 13'd1;
   end
   // ---------------------------------------------------------------- datapath, 6 registers
   reg [16*LANES-1:0] x1;  reg v1;                   // r1
   reg signed [15:0]  x2 [0:LANES-1];                // r2
   reg signed [12:0]  d2 [0:LANES-1];
   reg                dith_on2;
   reg signed [15:0]  s3 [0:LANES-1];                // r3
   reg signed [12:0]  d3 [0:LANES-1];
   reg signed [16:0]  s4 [0:LANES-1];                // r4
   reg [16*LANES-1:0] y5, y6;                        // r5, r6
   wire signed [13:0] dd   = $signed({1'b0, dd_r});         // D
   always @(posedge clk) begin
      if (!rstn) begin
         x1 <= 0; v1 <= 1'b0; dith_on2 <= 1'b0; y5 <= 0; y6 <= 0;
         for (j = 0; j < LANES; j = j + 1) begin x2[j] <= 0; d2[j] <= 0; s3[j] <= 0; d3[j] <= 0; s4[j] <= 0; end
      end else begin
         x1 <= din; v1 <= vin;
         dith_on2 <= cfg_dith_en & (cfg_k != 4'd0) & (~cfg_gate | v1);
         for (j = 0; j < LANES; j = j + 1) begin
            // r2: sample and dither value
            x2[j] <= x1[16*j +: 16];
            d2[j] <= $signed({1'b0, um[j], bm[j]}) - dd;   // 2u + b - D
            // r3: gate
            s3[j] <= x2[j];
            d3[j] <= dith_on2 ? d2[j] : 13'sd0;
            // r4: dither
            s4[j] <= s3[j] + d3[j];
            // r5: saturate
            y5[16*j +: 16] <= (s4[j] > 17'sd32767) ? 16'h7fff : (s4[j] < -17'sd32768) ? 16'h8000 : s4[j][15:0];
         end
         y6 <= y5;
      end
   end
   assign dout = y6;
endmodule
