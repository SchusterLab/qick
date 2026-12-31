// One trigger output (player and q2_dig, 8 pins) placed on the real pads, for its resources, its timing at the image's G clock and
// the choice of the output register's place (pads.tcl). Not a design to load: the inputs come from shift registers fed by one
// pin, the unused outputs are folded into another.
`timescale 1ns/1ps
module pads_top #(parameter int DLY = 32, parameter int BITS = 1)(
   input wire clk_p, input wire clk_n, input wire din, output wire dout,
   output wire [7:0] pmod
);
wire ci, gclk, aclk;
IBUFDS u_ib (.I(clk_p), .IB(clk_n), .O(ci));
BUFGCE u_bg (.I(ci), .CE(1'b1), .O(gclk));
BUFGCE_DIV #(.BUFGCE_DIVIDE(6)) u_ba (.I(gclk), .CE(1'b1), .CLR(1'b0), .O(aclk));
(* shreg_extract = "no" *) reg [255:0] g = '0;      // command, time, resets
(* shreg_extract = "no" *) reg [255:0] a = '0;      // both AXI ports
always @(posedge gclk) g <= {g[254:0], din};
always @(posedge aclk) a <= {a[254:0], din};
wire [31:0] r0, r1; wire [15:0] o;
wire [159:0] w; wire wv, wr;
qick2_player_axi #(.CHIRP(0), .KE(16), .D_LEAD(24), .CNOTICE(24), .FIFO(32), .LW(4), .T_OFF(11), .TIME_ZERO(1), .TP_NUM(1), .TP_DEN(1),
   .SLIM(1), .PASS(0), .BITS(BITS)) u_tplayer0 (
   .s_axi_aclk(aclk), .s_axi_aresetn(a[0]), .s_axi_awaddr(a[8:1]), .s_axi_awprot(3'd0), .s_axi_awvalid(a[9]), .s_axi_awready(o[0]),
   .s_axi_wdata(a[41:10]), .s_axi_wstrb(4'hF), .s_axi_wvalid(a[42]), .s_axi_wready(o[1]), .s_axi_bresp(), .s_axi_bvalid(o[2]), .s_axi_bready(a[43]),
   .s_axi_araddr(a[51:44]), .s_axi_arprot(3'd0), .s_axi_arvalid(a[52]), .s_axi_arready(o[3]), .s_axi_rdata(r0), .s_axi_rresp(), .s_axi_rvalid(o[4]), .s_axi_rready(a[53]),
   .aclk(gclk), .aresetn(g[0]), .s_cmd_axis_tdata(g[168:1]), .s_cmd_axis_tvalid(g[169]), .s_cmd_axis_tready(o[5]),
   .m_wave_axis_tdata(w), .m_wave_axis_tvalid(wv), .m_wave_axis_tready(wr),
   .t_clk(gclk), .t_time_abs(g[217:170]), .ro_we(g[233:218]), .ro_wd(g[249:234]));
q2_dig #(.NP(8), .DLY(DLY)) u_dig0 (.aclk(aclk), .aresetn(a[54]), .s_awaddr(a[62:55]), .s_awvalid(a[63]), .s_awready(o[6]), .s_wdata(a[95:64]), .s_wstrb(4'hF),
   .s_wvalid(a[96]), .s_wready(o[7]), .s_bresp(), .s_bvalid(o[8]), .s_bready(a[97]), .s_araddr(a[105:98]), .s_arvalid(a[106]), .s_arready(o[9]),
   .s_rdata(r1), .s_rresp(), .s_rvalid(o[10]), .s_rready(a[107]),
   .gclk(gclk), .gresetn(g[250]), .s_wave_tdata(w), .s_wave_tvalid(wv), .s_wave_tready(wr), .pin(pmod));
assign o[15:11] = '0;
reg [31:0] q0 = '0, q1 = '0; reg q = 1'b0, og = 1'b0;
always @(posedge gclk) og <= o[5];
(* ASYNC_REG = "TRUE" *) reg [1:0] os = '0;
always @(posedge aclk) begin os <= {os[0], og}; q0 <= r0; q1 <= r1; q <= ^q0 ^ ^q1 ^ ^{o[10:6], o[4:0]} ^ os[1]; end
assign dout = q;
endmodule
