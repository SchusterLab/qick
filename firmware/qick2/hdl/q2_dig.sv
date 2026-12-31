// QICK II top: digital (trigger) outputs, in place of a generator behind a tone player ([[triggers]];
// slab/notes/qick2-triggers.md). The player (qick2_player_axi, SLIM = 1, PASS = 0) sends one record per
// pulse; the record says which pins are high and for how long:
//   gain [7:0]   wave word [103:96]    pin pattern, bit k = pin k high (gain can be a slot, so can the pattern)
//   nsamp        wave word [143:128]   length in G cycles (the player's duration / 16, rounded up; 1..65535)
// Everything else in the word is ignored. Between records every pin is low. Records back to back do not
// glitch: the pattern register goes straight from one value to the next, and a pin that is high in both stays high.
//
// Time. Records go through the same FIFO and the same issue rule as the generator's (sg_b_top.sv), then
// through DLY more registers, so that the pins change in the G cycle in which the DAC word of a
// pulse with the same player time leaves q2_core (q2cfg sets DLY from timing.dac_latency; run_core.py
// checks it). What follows differs: the DAC word still has the RF-DAC's data path before it, the pin only its pad.
//
// Each output is a register with nothing behind it but the pad. Out of configuration, in reset and
// before the first record it holds the idle level (0, or 1 for a pin in INV).
//
// Registers (32-bit, byte offsets, AXI clock):
//   0x00 ID      r   0x51324447 ("Q2DG")
//   0x04 INFO    r   [7:0] pins, [15:8] DLY
//   0x08 INVERT  rw  [NP-1:0] pins whose level is inverted (active low). Reset value: INV
//   0x0C FORCE   rw  [NP-1:0] pins held at the level in [16 + NP-1:16], whatever the records say (before the
//                    inversion). For cable checks and to keep a pin quiet. Reset value: 0
//   0x10 STATUS  r   [NP-1:0] pin levels now, [16] a record is being played
// INVERT and FORCE cross bit by bit (two flip-flops each): change them while nothing plays.
`timescale 1ns/1ps
module q2_dig #(
   parameter int NP = 8,                    // pins, 1..8
   parameter int DLY = 8,                   // registers after the issue stage, the output register included (at least 4)
   parameter logic [NP-1:0] INV = '0        // pins that idle high
)(
   input  wire            aclk,
   input  wire            aresetn,
   input  wire [7:0]      s_awaddr,
   input  wire            s_awvalid,
   output reg             s_awready,
   input  wire [31:0]     s_wdata,
   input  wire [3:0]      s_wstrb,
   input  wire            s_wvalid,
   output reg             s_wready,
   output wire [1:0]      s_bresp,
   output reg             s_bvalid,
   input  wire            s_bready,
   input  wire [7:0]      s_araddr,
   input  wire            s_arvalid,
   output reg             s_arready,
   output reg  [31:0]     s_rdata,
   output wire [1:0]      s_rresp,
   output reg             s_rvalid,
   input  wire            s_rready,
   input  wire            gclk,
   input  wire            gresetn,
   input  wire [159:0]    s_wave_tdata,
   input  wire            s_wave_tvalid,
   output wire            s_wave_tready,
   output wire [NP-1:0]   pin
);
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;

// ------------------------------------------------------------ registers
reg [NP-1:0] a_inv = INV, a_fen = '0, a_fval = '0;
(* ASYNC_REG = "TRUE" *) reg [NP:0] st_s0 = '0, st_s1 = '0;
wire [NP:0] g_stat;
always_ff @(posedge aclk) begin
   st_s0 <= g_stat;  st_s1 <= st_s0;
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      a_inv <= INV; a_fen <= '0; a_fval <= '0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h08: a_inv <= s_wdata[NP-1:0];
            8'h0C: begin a_fen <= s_wdata[NP-1:0]; a_fval <= s_wdata[16 +: NP]; end
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h00: s_rdata <= 32'h5132_4447;
            8'h04: s_rdata <= {16'd0, 8'(DLY), 8'(NP)};
            8'h08: s_rdata <= 32'(a_inv);
            8'h0C: s_rdata <= {16'(a_fval), 16'(a_fen)};
            8'h10: s_rdata <= {15'd0, st_s1[NP], 16'(st_s1[NP-1:0])};
            default: s_rdata <= 32'd0;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ------------------------------------------------------------ record FIFO and issue stage (as the generator's)
wire        f_full, f_empty, f_rd;
wire [NP+15:0] f_q;
fifo_xpm #(.B(NP + 16), .N(16)) u_fifo (
   .rstn(gresetn), .clk(gclk), .wr_en(s_wave_tvalid), .din({s_wave_tdata[96 +: NP], s_wave_tdata[143:128]}),
   .rd_en(f_rd), .dout(f_q), .full(f_full), .empty(f_empty));
assign s_wave_tready = ~f_full;
reg          act = 1'b0, last = 1'b0;
reg [15:0]   left = '0;
reg [NP-1:0] lv = '0;
wire         done = ~act | last;
assign f_rd = done & ~f_empty;
always_ff @(posedge gclk) begin
   if (!gresetn) begin
      act <= 1'b0; last <= 1'b0; lv <= '0;
   end else if (f_rd) begin
      act <= 1'b1; last <= f_q[15:0] == 16'd1; lv <= f_q[16 +: NP];
   end else if (done) begin
      act <= 1'b0; last <= 1'b0; lv <= '0;
   end else
      last <= left == 16'd1;
   left <= f_rd ? f_q[15:0] - 16'd1 : left - 16'd1;
end

// ------------------------------------------------------------ to the pins
(* ASYNC_REG = "TRUE" *) reg [NP-1:0] inv0 = INV, inv1 = INV, fen0 = '0, fen1 = '0, fvl0 = '0, fvl1 = '0;
reg [NP-1:0] dl [0:DLY-4];                                     // the delay (LUT shift registers)
initial for (int k = 0; k <= DLY - 4; k++) dl[k] = '0;
(* shreg_extract = "no" *) reg [NP-1:0] d1 = '0, d2 = INV;     // on the way to the pads, out of the shift register
// In the fabric, not in the I/O blocks: those of the PMOD banks need a clock period of 8 ns or more (slab/sim/qick2_trig)
(* shreg_extract = "no", dont_touch = "true", iob = "false" *) reg [NP-1:0] pin_q = INV;
always_ff @(posedge gclk) begin
   inv0 <= a_inv; inv1 <= inv0; fen0 <= a_fen; fen1 <= fen0; fvl0 <= a_fval; fvl1 <= fvl0;
   dl[0] <= lv;
   for (int k = 1; k <= DLY - 4; k++) dl[k] <= dl[k-1];
   d1 <= gresetn ? dl[DLY-4] : '0;
   d2 <= ((d1 & ~fen1) | (fvl1 & fen1)) ^ inv1;
   pin_q <= d2;
end
assign pin = pin_q;
reg [NP:0] stat = '0;
always_ff @(posedge gclk) stat <= {act, d2};      // (not from pin_q, whose only load is the pad)
assign g_stat = stat;
endmodule
