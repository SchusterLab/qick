// QICK II: AXI-Stream register slice (two-entry skid buffer), one per command target when the
// configuration sets conductor.cmd_slice (q2cfg/gen.py). Everything leaving it is a register:
// m_tvalid and m_tdata (the output entry) and s_tready (registered from the next state), so no
// path runs through it combinationally in either direction; m_tready reaches only registers.
//
// Full throughput: with m_tready = 1 every beat passes with one clock of latency and s_tready
// stays 1. When m_tready drops with the output entry full, the beat already on its way (s_tready
// was 1) goes to the second (skid) entry and s_tready falls; when m_tready returns, the skid entry
// moves to the output and s_tready rises again, with no bubble at the output.
//
// The command merge in q2_core drives s_*; a player (s_cmd_axis_tready = 1) never fills the
// skid entry, so synthesis removes it there and the slice is one register stage of W + 1 bits.
// The point is placement: the slice is a register between the conductor's crossing and the
// target, so the long route from the merge splits in two.
`timescale 1ns/1ps
module q2_axis_skid #(
   parameter int W = 168
)(
   input  wire          clk,
   input  wire          rstn,       // synchronous; drops both entries
   input  wire [W-1:0]  s_tdata,
   input  wire          s_tvalid,
   output wire          s_tready,
   output wire [W-1:0]  m_tdata,
   output wire          m_tvalid,
   input  wire          m_tready
);
reg          s_rdy = 1'b0, m_v = 1'b0, k_v = 1'b0;
reg [W-1:0]  m_d = '0, k_d = '0;
// s_tready of the next clock, from this clock's state and inputs (registered: m_tready reaches
// only this register). Ready unless the skid entry is full, or about to fill (output full, a
// beat arriving, and the output not taken).
wire s_rdy_n = m_tready || (!k_v && (!m_v || !s_tvalid));
always_ff @(posedge clk) begin
   if (s_rdy) begin
      if (m_tready || !m_v) begin m_v <= s_tvalid; m_d <= s_tdata; end   // input to output
      else begin k_v <= s_tvalid; k_d <= s_tdata; end                  // output held: input to skid
   end else if (m_tready) begin
      m_v <= k_v; m_d <= k_d; k_v <= 1'b0;                              // skid to output
   end
   s_rdy <= s_rdy_n;
   if (!rstn) begin s_rdy <= 1'b0; m_v <= 1'b0; k_v <= 1'b0; end
end
assign s_tready = s_rdy;
assign m_tvalid = m_v;
assign m_tdata  = m_d;
endmodule
