// Player -> ro_play -> q2_ro (dut), and a second q2_ro (ref) that gets its windows from the bench. Vectors as in tb_q2core.sv:
//   w ADDR VAL | p ADDR BIT VAL | r ADDR | g T | n N | mark S | z (time zero) | c PORT HEX (command: 0 player, 1 dut's conductor port, 2 ref)
// ADDR[17:16]: 0 player, 1 dut, 2 ref. Output: "rec W S SUB TAG TR" (a window's record in R, at readout time TR), "res W A TAG LATE OVL I Q",
// "wave T TAG" (a record leaves the player), "drop W", "con T" (a conductor word taken by the dut's port).
`timescale 1ps/1ps
`include "cfg.svh"
module tb_rop;
logic aclk = 0, gclk = 0, rclk = 0;
always #5000 aclk = ~aclk;
initial forever begin #904 gclk = 1; rclk = ~rclk; #904 gclk = 0; end
logic aresetn = 0; logic [3:0] gs = 0, rs = 0;
always @(posedge gclk) gs <= {gs[2:0], aresetn};
always @(posedge rclk) rs <= {rs[2:0], aresetn};
wire gresetn = gs[3], rresetn = rs[3];
logic [47:0] t_now = 0; int zc = 0; logic zreq = 0, zack = 0;
wire g_redge = !t_now[0];                    // the coming G edge is an R edge: t_now is even there
always @(posedge gclk) begin
   if (zreq != zack && t_now[0]) begin t_now <= 0; zc <= 8; zack <= zreq; end     // even count next, as in q2_sys
   else if (zc != 0) begin zc <= zc - 1; t_now <= {47'd0, ~t_now[0]}; if (zc == 1) t_now <= 0; end
   else t_now <= t_now + 1;
end
logic [31:0] awaddr = 0, wdata = 0, araddr = 0; logic awvalid = 0, wvalid = 0, arvalid = 0;
logic [31:0] rdata [3]; logic [2:0] awready, wready, bvalid, arready, rvalid;
logic [127:0] x; longint unsigned rc = 0;
always @(posedge rclk) begin rc <= rc + 1; for (int j = 0; j < 8; j++) x[16*j +: 16] <= #100 16'($signed(16'(((rc * 8 + j) * 40503) ^ ((rc * 8 + j) >> 5))) >>> 2); end
logic [167:0] cd = 0; logic [2:0] cv = 0; wire [2:0] cr;
wire [159:0] w; wire wv, wr;
wire [167:0] md; wire mv, mr; wire ptog; wire [65:0] pw;
`define AX(P, K, AWD) .``P``awaddr(awaddr[AWD-1:0]), .``P``awvalid(awvalid && awaddr[17:16] == K), .``P``awready(awready[K]), .``P``wdata(wdata), .``P``wstrb(4'hF), \
   .``P``wvalid(wvalid && awaddr[17:16] == K), .``P``wready(wready[K]), .``P``bresp(), .``P``bvalid(bvalid[K]), .``P``bready(1'b1), .``P``araddr(araddr[AWD-1:0]), \
   .``P``arvalid(arvalid && araddr[17:16] == K), .``P``arready(arready[K]), .``P``rdata(rdata[K]), .``P``rresp(), .``P``rvalid(rvalid[K]), .``P``rready(1'b1)
qick2_player_axi #(.CHIRP(0), .KE(16), .D_LEAD(24), .CNOTICE(24), .FIFO(32), .LW(4), .T_OFF(11 + `LEAD), .TIME_ZERO(1), .TP_NUM(1), .TP_DEN(1), .SLIM(1), .PASS(0)) u_pl (
   .s_axi_aclk(aclk), .s_axi_aresetn(aresetn), `AX(s_axi_, 0, 8), .s_axi_awprot(3'd0), .s_axi_arprot(3'd0),
   .aclk(gclk), .aresetn(gresetn), .s_cmd_axis_tdata(cd), .s_cmd_axis_tvalid(cv[0]), .s_cmd_axis_tready(cr[0]),
   .m_wave_axis_tdata(w), .m_wave_axis_tvalid(wv), .m_wave_axis_tready(wr), .t_clk(gclk), .t_time_abs(t_now));
ro_play #(.LEAD(`LEAD), .DIRECT(`DIRECT)) u_rp (.gclk(gclk), .gresetn(gresetn), .g_redge(g_redge), .t_now(t_now), .s_wave_tdata(w), .s_wave_tvalid(wv), .s_wave_tready(wr),
   .s_tdata(cd), .s_tvalid(cv[1]), .s_tready(cr[1]), .m_tdata(md), .m_tvalid(mv), .m_tready(mr), .p_tog(ptog), .p_w_r2(pw));
q2_ro #(.NW(8), .TL(4), .FD(10), .QD(`QD)) dut (.aclk(aclk), .aresetn(aresetn), `AX(s_, 1, 16), .gclk(gclk), .g_redge(g_redge), .gresetn(gresetn), .t_now(t_now), .clr_g(1'b0),
   .s_tdata(md), .s_tvalid(mv), .s_tready(mr), `ifdef PP .p_tog(ptog), .p_w(pw), `endif
   .rb_valid_g(), .rb_bit_g(), .rb_tag_g(), .rb_fb_g(), .rb_sb_g(), .rb_bit2_g(), .fault_g(), .rclk(rclk), .rresetn(rresetn), .x(x),
   .tr_valid(), .tr_first(), .tr_last(), .tr_tag(), .tr_i(), .tr_q(), .ev_dec());
q2_ro #(.NW(8), .TL(4), .FD(10), .QD(16)) refr (.aclk(aclk), .aresetn(aresetn), `AX(s_, 2, 16), .gclk(gclk), .g_redge(g_redge), .gresetn(gresetn), .t_now(t_now), .clr_g(1'b0),
   .s_tdata(cd), .s_tvalid(cv[2]), .s_tready(cr[2]), `ifdef PP .p_tog(1'b0), .p_w('0), `endif
   .rb_valid_g(), .rb_bit_g(), .rb_tag_g(), .rb_fb_g(), .rb_sb_g(), .rb_bit2_g(), .fault_g(), .rclk(rclk), .rresetn(rresetn), .x(x),
   .tr_valid(), .tr_first(), .tr_last(), .tr_tag(), .tr_i(), .tr_q(), .ev_dec());
int fo, fd, r; string tok, s; logic [31:0] a, v; int b, n, wd = 0; longint unsigned T; logic [167:0] h;
always @(posedge gclk) begin
   wd++; if (wd > 3000000) $fatal(1, "watchdog %s", tok);
   if (wv) $fdisplay(fo, "wave %0d %0d", t_now, w[111:96]);
   if (cv[1] && cr[1]) $fdisplay(fo, "con %0d", t_now);
end
`define LOG(U, K) \
always @(posedge rclk) begin \
   if (U.rec_valid) $fdisplay(fo, "rec %0d %0d %0d %0d %0d", K, U.rec_s, U.rec_sub, U.rec_tag, U.t_r); \
   if (U.res_valid) $fdisplay(fo, "res %0d %0d %0d %0d %0d %0d %0d", K, U.res_a, U.res_tag, U.res_late, U.res_ovl, $signed(U.res_i), $signed(U.res_q)); end
`LOG(dut, 0)
`LOG(refr, 1)
logic dd = 0; always @(posedge rclk) begin dd <= dut.fl_drop; if (dut.fl_drop && !dd) $fdisplay(fo, "drop"); end
task automatic aw(input logic [31:0] ad, d);
   bit d1 = 0; @(posedge aclk); #1; awaddr = ad; wdata = d; awvalid = 1; wvalid = 1;
   while (!d1) begin @(posedge aclk); if (awready[ad[17:16]]) d1 = 1; #1; end
   awvalid = 0; wvalid = 0; repeat (2) @(posedge aclk);
endtask
task automatic ar(input logic [31:0] ad, output logic [31:0] d);
   bit d1 = 0; @(posedge aclk); #1; araddr = ad; arvalid = 1;
   while (!d1) begin @(posedge aclk); if (rvalid[ad[17:16]]) begin d1 = 1; d = rdata[ad[17:16]]; end #1; if (d1 || arready[ad[17:16]]) arvalid = 0; end
   @(posedge aclk);
endtask
initial begin
   fd = $fopen("vec.txt", "r"); fo = $fopen("out.txt", "w");
   repeat (5) @(posedge aclk); aresetn = 1; repeat (30) @(posedge aclk);
   while ($fscanf(fd, "%s", tok) == 1) case (tok)
      "w": begin r = $fscanf(fd, "%h %h", a, v); aw(a, v); end
      "r": begin r = $fscanf(fd, "%h", a); ar(a, v); $fdisplay(fo, "rd %h %h", a, v); end
      "p": begin r = $fscanf(fd, "%h %d %d", a, b, n); do ar(a, v); while (v[b] != n[0]); end
      "g": begin r = $fscanf(fd, "%d", T); while (t_now < T) @(posedge gclk); end
      "n": begin r = $fscanf(fd, "%d", n); repeat (n) @(posedge aclk); end
      "z": begin zreq = ~zreq; repeat (10) @(posedge aclk); end
      "mark": begin r = $fscanf(fd, "%s", s); $fdisplay(fo, "mark %s", s); end
      "c": begin r = $fscanf(fd, "%d %h", b, h); @(posedge gclk); #1; cd = h; cv[b] = 1; #1;
         while (!cr[b]) begin @(posedge gclk); #1; end @(posedge gclk); #1; cv = 0; end
      default: $fatal(1, "token %s", tok);
   endcase
   $fclose(fo); $finish;
end
endmodule
