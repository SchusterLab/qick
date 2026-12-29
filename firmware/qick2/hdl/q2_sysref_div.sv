// QICK II top, [clocks] tile_sync: PL_CLK / 4, started by an edge of SYSREF.
//
// PL_CLK (122.88 MHz) and SYSREF (7.68 MHz = PL_CLK / 16) come from one clock chip. A divider by 4
// has four possible phases; this one starts a fixed number of PL_CLK cycles after a rising edge of
// SYSREF, so its phase against SYSREF is the same after every load and every reset.
//
// After a reset it lets SYSREF pass for ARM cycles (the first samples may be cut by the reset or by
// a clock that has just come on), then takes the next rising edge, releases the buffer divider's
// clear, and lets the clock through 8 cycles later. From then on SYSREF does not act on the output:
// it may stay on for ever, or stop. Every later edge is only checked: one that is not a multiple of
// 4 cycles after the first sets `slip` (SYSREF sampled at its own edge, or not from the same chip).
//
// sysref_q, the sampled SYSREF, changes at the same place of the output's period every time: 2
// PL_CLK cycles before a rising edge of clk_div, 2 after the one before. So a register on a clock
// made from clk_div takes it with 16 ns to spare on both sides.
//
// arst: asynchronous (any width that a flip-flop sees); released in PL_CLK.
`timescale 1ns/1ps
module q2_sysref_div #(
   parameter int ARM = 32               // PL_CLK cycles after the reset before an edge counts
)(
   input  wire clk,                     // PL_CLK, on a global buffer
   input  wire arst,
   input  wire sysref,                  // from the input buffer, synchronous to PL_CLK
   output wire clk_div,                 // clk / 4, on a global buffer; low until started
   output wire sysref_q,
   output reg  aligned  = 1'b0,         // the divider runs
   output reg  mmcm_rst = 1'b1,         // for the MMCM behind it: released once clk_div has run for a while
   output reg  alive    = 1'b0,         // SYSREF edges are arriving
   output reg  slip     = 1'b0          // an edge arrived at another phase (kept until the reset)
);
(* ASYNC_REG = "TRUE" *) reg [2:0] rs = 3'b111;
always_ff @(posedge clk or posedge arst) if (arst) rs <= 3'b111; else rs <= {rs[1:0], 1'b0};
wire rst = rs[2];

// samples: no reset, so that the history is true when the reset ends
reg [2:0] s = 3'b000;
always_ff @(posedge clk) s <= {s[1:0], sysref};
assign sysref_q = s[0];
wire rise = s[1] & ~s[2];

localparam int CE_AT = 10;              // (= 2 mod 4: puts the output's edges 2 cycles after sysref_q's)
reg [$clog2(ARM+1)-1:0] arm = '0;
reg       run = 1'b0;                   // the first edge was taken
reg [6:0] n   = '0;                     // cycles since then, stops at 127
reg [1:0] ph  = '0;                     // the same, mod 4
reg       clr = 1'b1, ce = 1'b0;
always_ff @(posedge clk or posedge rst) begin
   if (rst) begin
      arm <= '0; run <= 1'b0; n <= '0; ph <= '0; clr <= 1'b1; ce <= 1'b0;
      aligned <= 1'b0; mmcm_rst <= 1'b1; slip <= 1'b0;
   end else begin
      if (arm != ARM) arm <= arm + 1'b1;
      else if (rise) run <= 1'b1;
      if (run) begin
         ph <= ph + 1'b1;
         if (n != '1) n <= n + 1'b1;
         clr <= 1'b0;
         if (n == CE_AT) begin ce <= 1'b1; aligned <= 1'b1; end
         if (n == '1) mmcm_rst <= 1'b0;
         if (rise && ph != 2'd3) slip <= 1'b1;
      end
   end
end

BUFGCE_DIV #(.BUFGCE_DIVIDE(4), .SIM_DEVICE("ULTRASCALE_PLUS")) u_div (.I(clk), .CE(ce), .CLR(clr), .O(clk_div));

// edges within the last 64 cycles (4 periods of SYSREF)
reg [5:0] age = '1;
always_ff @(posedge clk) begin
   age <= rise ? '0 : (age == '1 ? age : age + 1'b1);
   alive <= age != '1;
end
endmodule
