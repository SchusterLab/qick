// Out-of-context top of the readout experiment (run.py ooc; slab/notes/qick2-readout-player.md).
// MODE 0: q2_ro alone. 1: a slim player and ro_play in front, windows through the command port. 2..4: through the second word port.
`timescale 1ns/1ps
module rop_ooc #(parameter int MODE = 0)(
   input wire aclk, gclk, rclk, aresetn, gresetn, rresetn, g_redge,
   input wire [47:0] t_now, input wire [167:0] cd, input wire [1:0] cv, output wire [1:0] cr,
   input wire [15:0] awaddr, araddr, input wire [31:0] wdata, input wire [1:0] awvalid, wvalid, arvalid, bready, rready,
   output wire [1:0] awready, wready, bvalid, arready, rvalid, output wire [63:0] rdata,
   input wire [127:0] x, input wire [15:0] ro_we, ro_wd,
   output wire rb_valid, rb_bit, output wire [15:0] rb_tag, output wire fault);
wire [167:0] md; wire mv, mr; wire ptog; wire [65:0] pw;
generate if (MODE > 0) begin : g_p
   wire [159:0] w; wire wv, wr;
   qick2_player_axi #(.CHIRP(0), .KE(16), .D_LEAD(24), .CNOTICE(24), .FIFO(32), .LW(4), .T_OFF(11 + 64), .TIME_ZERO(1), .TP_NUM(1), .TP_DEN(1), .SLIM(1), .PASS(0), .BITS(1)) u_pl (
      .s_axi_aclk(aclk), .s_axi_aresetn(aresetn), .s_axi_awaddr(awaddr[7:0]), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid[0]), .s_axi_awready(awready[0]),
      .s_axi_wdata(wdata), .s_axi_wstrb(4'hF), .s_axi_wvalid(wvalid[0]), .s_axi_wready(wready[0]), .s_axi_bresp(), .s_axi_bvalid(bvalid[0]), .s_axi_bready(bready[0]),
      .s_axi_araddr(araddr[7:0]), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid[0]), .s_axi_arready(arready[0]), .s_axi_rdata(rdata[31:0]), .s_axi_rresp(), .s_axi_rvalid(rvalid[0]), .s_axi_rready(rready[0]),
      .aclk(gclk), .aresetn(gresetn), .s_cmd_axis_tdata(cd), .s_cmd_axis_tvalid(cv[0]), .s_cmd_axis_tready(cr[0]),
      .m_wave_axis_tdata(w), .m_wave_axis_tvalid(wv), .m_wave_axis_tready(wr), .t_clk(gclk), .t_time_abs(t_now), .ro_we(ro_we), .ro_wd(ro_wd));
   ro_play #(.LEAD(64), .DIRECT(MODE > 1)) u_rp (.gclk(gclk), .gresetn(gresetn), .g_redge(g_redge), .t_now(t_now), .s_wave_tdata(w), .s_wave_tvalid(wv), .s_wave_tready(wr),
      .s_tdata(cd), .s_tvalid(cv[1]), .s_tready(cr[1]), .m_tdata(md), .m_tvalid(mv), .m_tready(mr), .p_tog(ptog), .p_w_r2(pw));
end else begin : g_n
   assign md = cd; assign mv = cv[1]; assign cr = {mr, 1'b0}; assign ptog = 1'b0; assign pw = '0;
   assign awready[0] = 1'b0, wready[0] = 1'b0, bvalid[0] = 1'b0, arready[0] = 1'b0, rvalid[0] = 1'b0, rdata[31:0] = '0;
end endgenerate
q2_ro #(.NW(10), .TL(4), .FD(10), .QD(16)) u_ro (.aclk(aclk), .aresetn(aresetn),
   .s_awaddr(awaddr), .s_awvalid(awvalid[1]), .s_awready(awready[1]), .s_wdata(wdata), .s_wstrb(4'hF), .s_wvalid(wvalid[1]), .s_wready(wready[1]), .s_bresp(), .s_bvalid(bvalid[1]), .s_bready(bready[1]),
   .s_araddr(araddr), .s_arvalid(arvalid[1]), .s_arready(arready[1]), .s_rdata(rdata[63:32]), .s_rresp(), .s_rvalid(rvalid[1]), .s_rready(rready[1]),
   .gclk(gclk), .g_redge(g_redge), .gresetn(gresetn), .t_now(t_now), .clr_g(1'b0), .s_tdata(md), .s_tvalid(mv), .s_tready(mr),
`ifdef PP
   .p_tog(ptog), .p_w(pw),
`endif
   .rb_valid_g(rb_valid), .rb_bit_g(rb_bit), .rb_tag_g(rb_tag), .rb_fb_g(), .rb_sb_g(), .rb_bit2_g(), .fault_g(fault), .rclk(rclk), .rresetn(rresetn), .x(x),
   .tr_valid(), .tr_first(), .tr_last(), .tr_tag(), .tr_i(), .tr_q(), .ev_dec());
endmodule
