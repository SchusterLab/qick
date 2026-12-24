// What the PS may read before it touches the generator (whose bus runs on the memory controller's
// clock and would hang the PS without it): calibration done, reset released, and that clock's
// frequency counted against the 100 MHz bus clock. Also the bitstream UID (USR_ACCESS).
`timescale 1ns/1ps
module ddrb_status (
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk_100 CLK" *)
   input  wire        clk_100,
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk_ui CLK" *)
   input  wire        clk_ui,
   input  wire        calib,
   input  wire        ui_aresetn,
   output wire [31:0] uid,
   output wire [0:0]  uid_valid,
   output wire [31:0] flags,           // [0] calibrated, [1] user-clock reset released, [31:16] windows counted
   output wire [31:0] ui_count         // user clock / 64 periods in the last 2^20 cycles of clk_100
);
USR_ACCESSE2 u_uid (.CFGCLK(), .DATA(uid), .DATAVALID(uid_valid));
reg [5:0] div = 0;
reg calib_q = 0, rst_q = 0, div_q = 0;
always @(posedge clk_ui) begin div <= div + 1'b1; div_q <= div[5]; calib_q <= calib; rst_q <= ui_aresetn; end
(* ASYNC_REG = "TRUE" *) reg [1:0] cal_s = 0, rst_s = 0, div_s = 0;
reg div_d = 0;
reg [19:0] win = 0;
reg [31:0] cnt = 0, cnt_q = 0;
reg [15:0] nwin = 0;
always @(posedge clk_100) begin
   cal_s <= {cal_s[0], calib_q}; rst_s <= {rst_s[0], rst_q}; div_s <= {div_s[0], div_q};
   div_d <= div_s[1];
   win <= win + 1'b1;
   if (&win) begin cnt_q <= cnt; cnt <= 0; nwin <= nwin + 1'b1; end
   else if (div_s[1] && !div_d) cnt <= cnt + 1'b1;
end
assign flags = {nwin, 14'd0, rst_s[1], cal_s[1]};
assign ui_count = cnt_q;
endmodule
