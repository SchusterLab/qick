// q2_clktree and q2_clkregs with the vendor's primitive models: the phase of the divided clock, of G and
// R and of the converters' SYSREF against the SYSREF pin, over resets at random times; the status bits
// and the reset order. Prints one line per check; sync_bench.py reads RESULT and the BAD lines.
`timescale 1ps/1ps
`ifndef TB_N
 `define TB_N 36
`endif
module tb_sync;
localparam int  N = `TB_N;
localparam real TP = 8138.0;                    // PL_CLK
localparam real TS = 16 * TP;                   // SYSREF
int bad = 0, resets = 12, seed = 7;

logic pl = 0, pl_on = 1, sys_on = 1, aclk = 0, aresetn = 0;
int   k = 0, shift = 0;
logic sys = 0;
initial forever begin
   #4069 if (pl_on) pl = 1;
   #4069 pl = 0;
end
// SYSREF 1.5 ns after a PL_CLK edge: high for 8 cycles, low for 8
realtime t_sys = 0;
always @(posedge pl) begin
   k <= k + 1;
   #1500;
   if (sys_on && ((k + shift) % 16) < 8) begin if (!sys) t_sys = $realtime; sys = 1; end else sys = 0;
end
initial forever #5000 aclk = ~aclk;

// AXI-Lite
logic [15:0] awaddr = 0, araddr = 0; logic awvalid = 0, wvalid = 0, arvalid = 0; logic [31:0] wdata = 0, rdata;
wire awready, wready, bvalid, arready, rvalid;
wire rst_req, clk_ok, blk_rstn, g_src, r_src, us_dac, us_adc; wire [15:0] status;
q2_clkregs u_regs (.aclk(aclk), .aresetn(aresetn), .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready), .s_wdata(wdata),
   .s_wstrb(4'hF), .s_wvalid(wvalid), .s_wready(wready), .s_bresp(), .s_bvalid(bvalid), .s_bready(1'b1), .s_araddr(araddr),
   .s_arvalid(arvalid), .s_arready(arready), .s_rdata(rdata), .s_rresp(), .s_rvalid(rvalid), .s_rready(1'b1),
   .status(status), .rst_req(rst_req));
wire gclk, rclk;
BUFGCE u_bufg_g (.I(g_src), .CE(1'b1), .O(gclk));
BUFGCE u_bufg_r (.I(r_src), .CE(1'b1), .O(rclk));
q2_clktree #(.N(N)) dut (.pl_clk_p(pl), .pl_clk_n(~pl), .pl_sysref_p(sys), .pl_sysref_n(~sys), .aclk(aclk), .aresetn(aresetn),
   .rst_req(rst_req), .clk_ok(clk_ok), .blk_rstn(blk_rstn), .status(status), .g_src(g_src), .r_src(r_src), .gclk(gclk), .rclk(rclk),
   .user_sysref_dac(us_dac), .user_sysref_adc(us_adc));

task wr(input [15:0] a, input [31:0] d);
   @(posedge aclk); #100 awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
   do @(posedge aclk); while (!awready); #100 awvalid = 0; wvalid = 0; repeat (6) @(posedge aclk);
endtask
task rd(input [15:0] a, output [31:0] d);
   @(posedge aclk); #100 araddr = a; arvalid = 1;
   do @(posedge aclk); while (!rvalid); d = rdata; #100 arvalid = 0; @(posedge aclk); @(posedge aclk);
endtask
task fail(input string s); $display("BAD %s at %0t", s, $time); bad++; endtask

// phase of an event against the last SYSREF edge at the pin, modulo m
function automatic real mod(input real x, input real m); mod = x - m * $floor(x / m); endfunction
function automatic real apart(input real a, input real b, input real m); real d; d = mod(a - b, m); apart = d > m / 2 ? m - d : d; endfunction
real p_div, p_g, p_r, p_d, p_a; real q_div, q_g, q_r, q_d, q_a;
task phases;
   @(posedge dut.clk_div) p_div = mod($realtime - t_sys, 4 * TP);
   @(posedge sys);
   @(posedge gclk) p_g = mod($realtime - t_sys, 8 * TP / N);       // T(30.72) / (N / 2)
   @(posedge rclk) p_r = mod($realtime - t_sys, 16 * TP / N);
   @(posedge us_dac) p_d = mod($realtime - t_sys, TS);
   @(posedge us_adc) p_a = mod($realtime - t_sys, TS);
endtask
task locked(output logic ok);
   ok = 0;
   for (int i = 0; i < 4000 && !ok; i++) begin @(posedge aclk); ok = clk_ok; end
endtask

// widths of the divided clock: never a short pulse once it runs, whatever SYSREF does
realtime t_up = 0, t_dn = 0;
always @(posedge dut.clk_div) begin t_up = $realtime;
   if (t_dn != 0 && dut.aligned && apart(t_up - t_dn, 2 * TP, 1.0e9) > 10) fail("short low of clk_div"); end
always @(negedge dut.clk_div) begin
   if (dut.aligned && t_up != 0 && apart($realtime - t_up, 2 * TP, 1.0e9) > 10) fail("short high of clk_div");
   if (dut.aligned) t_dn = $realtime; end
always @(negedge dut.aligned) begin t_up = 0; t_dn = 0; end
// G runs with its reset still held, and the AXI side is reset meanwhile, before every release
int g_in_rst = 0, b_in_rst = 0;
always @(posedge gclk) if (!clk_ok) g_in_rst++; else g_in_rst = 0;
always @(posedge aclk) if (!clk_ok) b_in_rst += int'(!blk_rstn && dut.lk); else b_in_rst = 0;
always @(posedge clk_ok) begin
   if (g_in_rst < 100) fail("G did not run in reset before clk_ok");
   if (b_in_rst < 64) fail("AXI side not in reset before clk_ok");
end

logic ok; logic [31:0] v;
initial begin
   repeat (20) @(posedge aclk); aresetn = 1;
   locked(ok);
   if (!ok) fail("no lock after the start");
   #2000000 rd(0, v); if (v != 32'h51324354) fail("ID");
   for (int i = 0; i < resets; i++) begin
      if (i > 0) begin
         #($urandom(seed + i) % 300000);                             // anywhere in SYSREF's period
         wr(8, 1);
         if (clk_ok || blk_rstn) fail("the request did not reset the tree");
         locked(ok); if (!ok) fail("no lock after a reset");
         #1000000;
      end
      rd(4, v);
      if (v[6:0] != 7'b0011111) begin $display("status %h", v); fail("status after a good lock"); end
      if (v[15:8] != 8'(i + 1)) fail("lock count");
      phases;
      $display("reset %0d: clk_div %0.0f, G %0.0f, R %0.0f, sysref dac %0.0f adc %0.0f ps after SYSREF", i, p_div, p_g, p_r, p_d, p_a);
      if (i == 0) begin q_div = p_div; q_g = p_g; q_r = p_r; q_d = p_d; q_a = p_a; end
      if (apart(p_div, q_div, 4 * TP) > 100) fail("phase of clk_div");
      if (apart(p_g, q_g, 8 * TP / N) > 200) fail("phase of G");
      if (apart(p_r, q_r, 16 * TP / N) > 200) fail("phase of R");
      if (apart(p_d, q_d, TS) > 200) fail("SYSREF for the DACs");
      if (apart(p_a, q_a, TS) > 200) fail("SYSREF for the ADCs");
   end
   // sysref_q changes in the middle of C's period
   @(posedge dut.sysref_q) p_d = $realtime; @(posedge dut.clk_c);
   if ($realtime - p_d < 1.5 * TP || $realtime - p_d > 2.5 * TP) begin $display("%0.0f", $realtime - p_d); fail("sysref_q too near an edge of C"); end
   // SYSREF stops: the clocks go on with the same phase, only the status says so
   sys_on = 0; #3000000 rd(4, v);
   if (v[6:0] != 7'b0010111) begin $display("status %h", v); fail("status without SYSREF"); end
   sys_on = 1; #2000000 phases;
   if (apart(p_div, q_div, 4 * TP) > 100 || apart(p_r, q_r, 16 * TP / N) > 200) fail("phase after a pause of SYSREF");
   // SYSREF moves by one PL_CLK cycle: seen, and the output stays
   wr(16'h44, 32'h1234); shift = 1; #3000000 rd(4, v);
   if (v[6:0] != 7'b0111111) begin $display("status %h", v); fail("slip not seen"); end
   wr(8, 1); locked(ok); rd(4, v); if (!ok || v[5]) fail("slip not cleared by a reset");
   rd(16'h44, v); if (v != 32'h1234) fail("note lost in a tree reset");
   // PL_CLK away: lock lost, and a reset without it does not lock and says why; registers answer
   pl_on = 0; #20000000 rd(4, v);
   if (v[0] || v[1] || v[4] || !v[6]) begin $display("status %h", v); fail("status without PL_CLK"); end
   if (!blk_rstn) fail("AXI side held in reset without PL_CLK");
   wr(8, 1); #5000000 rd(4, v); if (v[1:0] != 0 || v[4]) fail("locked without PL_CLK");
   pl_on = 1; sys_on = 0; wr(8, 1); #5000000 rd(4, v);
   if (v[4:0] != 5'b10000) begin $display("status %h", v); fail("status without SYSREF from the start"); end
   sys_on = 1; locked(ok); if (!ok) fail("no lock when SYSREF comes late");
   $display("RESULT %0s N=%0d bad=%0d", bad == 0 ? "ok" : "failed", N, bad);
   $finish;
end
initial begin #(64'd3000000000); $display("RESULT failed timeout"); $finish; end
endmodule
