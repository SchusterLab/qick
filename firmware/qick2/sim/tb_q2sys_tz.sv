// Unit bench for q2_sys's time-zero flag copies (t_zero, for generator option TZ_FLAG).
//   run_q2sys_tz.sh WORKDIR
// Checks every G cycle after reset that every copy equals (t_now == 0): through reset, the
// first R-aligned step, time-zero requests (in the hold and while counting), and the wrap of
// t_now from all ones to 0 (2^48 G cycles in hardware; here t_now is set near the end).
`timescale 1ns/1ps
module tb_q2sys_tz;
localparam int NZ = 3;
reg aclk = 0, gclk = 0, aresetn = 0, gresetn = 0, g_redge = 0;
always #5.0 aclk = ~aclk;
always #0.8 gclk = ~gclk;
always @(posedge gclk) g_redge <= ~g_redge;
reg  [15:0] awaddr = 0; reg awvalid = 0; reg [31:0] wdata = 0; reg wvalid = 0;
wire awready, wready, bvalid, arready, rvalid; wire [1:0] bresp, rresp; wire [31:0] rdata;
wire [47:0] t_now; wire [NZ-1:0] t_zero; wire clr_g;
q2_sys #(.NZ(NZ)) u (
   .aclk(aclk), .aresetn(aresetn), .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready),
   .s_wdata(wdata), .s_wstrb(4'hF), .s_wvalid(wvalid), .s_wready(wready), .s_bresp(bresp),
   .s_bvalid(bvalid), .s_bready(1'b1), .s_araddr(16'h0), .s_arvalid(1'b0), .s_arready(arready),
   .s_rdata(rdata), .s_rresp(rresp), .s_rvalid(rvalid), .s_rready(1'b1),
   .uid(32'h0), .uid_valid(1'b1), .r_ready(1'b1),
   .gclk(gclk), .gresetn(gresetn), .g_redge(g_redge), .t_now(t_now), .t_zero(t_zero),
   .flag_g(1'b0), .clr_g(clr_g));

integer ncyc = 0, nbad = 0, nzero = 0, nwrap = 0, ntzreq = 0;
reg [47:0] tprev = 0;
always @(posedge gclk) if (gresetn) begin
   ncyc <= ncyc + 1;
   if (t_zero !== {NZ{t_now == 48'd0}}) begin
      nbad <= nbad + 1;
      if (nbad < 5) $display("BAD t_now=%0h t_zero=%b", t_now, t_zero);
   end
   if (t_now == 0) nzero <= nzero + 1;
   if (tprev == 48'hFFFF_FFFF_FFFF && t_now == 0) nwrap <= nwrap + 1;
   tprev <= t_now;
end

task automatic tz_request;
   @(posedge aclk); awaddr <= 16'h10; wdata <= 32'h1; awvalid <= 1; wvalid <= 1;
   wait (awready && wready); @(posedge aclk); awvalid <= 0; wvalid <= 0;
   ntzreq = ntzreq + 1;
endtask

initial begin
   repeat (10) @(posedge aclk);
   aresetn <= 1; gresetn <= 1;
   repeat (200) @(posedge gclk);
   tz_request();                       // a time zero while counting
   repeat (300) @(posedge gclk);
   tz_request(); repeat (3) @(posedge gclk); tz_request();   // a second one close behind
   repeat (300) @(posedge gclk);
   @(negedge gclk) u.t_now = 48'hFFFF_FFFF_FFF0;              // near the wrap
   repeat (100) @(posedge gclk);
   @(negedge gclk) u.t_now = 48'hFFFF_FFFF_FFFE;              // and once more, to wrap twice
   repeat (20) @(posedge gclk);
   tz_request();                       // a time zero after the wrap
   repeat (300) @(posedge gclk);
   $display("q2_sys t_zero: %0d G cycles checked, %0d at t_now = 0, %0d wraps, %0d time-zero requests, %0d wrong",
            ncyc, nzero, nwrap, ntzreq, nbad);
   if (nbad == 0 && nwrap == 2 && nzero > 3 * 4) $display("RESULT ok"); else $display("RESULT FAIL");
   $finish;
end
endmodule
