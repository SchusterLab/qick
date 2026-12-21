// Unit bench for q2_axis_skid (the per-target command register slice, conductor.cmd_slice).
//   run_axis_skid.sh WORKDIR
// A source sends numbered words with random gaps; the sink takes them with random stalls.
// Checks: every word arrives once, in order, unchanged (no loss, no duplication); m_tvalid and
// m_tdata hold while stalled (AXI-Stream rule); s_tready never depends on m_tready in the same
// clock (it is a register: checked by changing m_tready between edges); phases with source always
// valid and sink always ready must pass one word per clock (full throughput), also right after a
// stall; reset in the middle drops both entries and the stream restarts.
`timescale 1ns/1ps
module tb_axis_skid;
localparam int W = 40;
reg clk = 0, rstn = 0;
always #1.0 clk = ~clk;
reg  [W-1:0] s_d = 0; reg s_v = 0; wire s_r;
wire [W-1:0] m_d; wire m_v; reg m_r = 0;
q2_axis_skid #(.W(W)) dut (.clk(clk), .rstn(rstn), .s_tdata(s_d), .s_tvalid(s_v), .s_tready(s_r),
                           .m_tdata(m_d), .m_tvalid(m_v), .m_tready(m_r));
integer phase = 0;          // 0 random both sides, 1 source always valid + sink always ready, 2 random sink only
integer p_src = 50, p_snk = 50;
reg [W-1:0] nsent = 0, nrecv = 0;
integer nbad = 0, nbeats_full = 0, ncyc_full = 0, nstall_hold_bad = 0, ncomb = 0;
reg [W-1:0] hold_d; reg hold_v = 0;
// source: a word stays on s_tdata until taken
always @(posedge clk) begin
   if (!rstn) begin s_v <= 0; end
   else begin
      if (s_v && s_r) nsent <= nsent + 1;
      if (!s_v || s_r) begin
         s_v <= (phase == 1 || phase == 2) ? 1'b1 : ($urandom % 100) < p_src;
         s_d <= (s_v && s_r) ? nsent + 1 : nsent;
      end
   end
end
// sink
always @(posedge clk) begin
   if (rstn) begin
      if (m_v && m_r) begin
         if (m_d !== nrecv) begin nbad <= nbad + 1; if (nbad < 5) $display("BAD word %0d, want %0d", m_d, nrecv); end
         nrecv <= nrecv + 1;
      end
      // a stalled output must hold
      if (hold_v && (!m_v || m_d !== hold_d)) nstall_hold_bad <= nstall_hold_bad + 1;
      hold_v <= m_v && !m_r; hold_d <= m_d;
      if (phase == 1) begin ncyc_full <= ncyc_full + 1; if (m_v && m_r) nbeats_full <= nbeats_full + 1; end
   end else hold_v <= 0;
end
// sink ready changes half a clock after the edge; s_tready must not follow it before the next edge
always @(posedge clk) begin
   #0.5;
   m_r = (phase == 1) ? 1'b1 : ($urandom % 100) < p_snk;
   #0.2;
   begin : comb reg r0; r0 = s_r; m_r = ~m_r; #0.1; if (s_r !== r0) ncomb = ncomb + 1; m_r = ~m_r; end
end
task automatic run(input integer ph, input integer ps, input integer pk, input integer n);
   phase = ph; p_src = ps; p_snk = pk; repeat (n) @(posedge clk);
endtask
integer nfull_ok = 1;
initial begin
   repeat (4) @(posedge clk); rstn <= 1;
   run(0, 50, 50, 4000);
   run(0, 90, 30, 4000);       // the skid entry fills often
   run(0, 20, 90, 4000);
   // full throughput: let the sink drain, then source always valid, sink always ready
   run(2, 0, 70, 50);
   begin : full
      integer c0, b0;
      phase = 1; repeat (3) @(posedge clk);
      c0 = ncyc_full; b0 = nbeats_full;
      repeat (2000) @(posedge clk);
      if (nbeats_full - b0 != ncyc_full - c0) nfull_ok = 0;
      $display("skid: full throughput phase: %0d beats in %0d clocks", nbeats_full - b0, ncyc_full - c0);
   end
   run(2, 0, 50, 3000);        // source always valid, sink random: no loss when the skid is full
   begin : after_stall
      integer c0, b0;
      phase = 1; @(posedge clk); @(posedge clk);    // one clock to move the skid word out
      c0 = ncyc_full; b0 = nbeats_full;
      repeat (500) @(posedge clk);
      if (nbeats_full - b0 != ncyc_full - c0) nfull_ok = 0;
      $display("skid: full throughput after a stall: %0d beats in %0d clocks", nbeats_full - b0, ncyc_full - c0);
   end
   run(0, 70, 40, 4000);
   // drain, then reset with words inside, then restart the numbering
   run(0, 0, 100, 20);
   $display("skid: %0d words sent, %0d received before the reset", nsent, nrecv);
   if (nsent != nrecv) nbad = nbad + 1;
   run(0, 90, 10, 7);
   rstn <= 0; @(posedge clk); @(posedge clk);
   nsent <= 0; nrecv <= 0; @(posedge clk); rstn <= 1;
   run(0, 60, 60, 4000);
   run(0, 0, 100, 20);
   $display("skid: %0d words sent, %0d received after the reset", nsent, nrecv);
   if (nsent != nrecv) nbad = nbad + 1;
   $display("skid: order/value errors %0d, stalled output changed %0d, s_tready followed m_tready %0d, full throughput %s",
            nbad, nstall_hold_bad, ncomb, nfull_ok ? "ok" : "FAIL");
   if (nbad == 0 && nstall_hold_bad == 0 && ncomb == 0 && nfull_ok) $display("RESULT ok");
   else $display("RESULT FAIL");
   $finish;
end
endmodule
