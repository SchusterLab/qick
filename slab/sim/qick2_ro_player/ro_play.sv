// Experiment (slab/notes/qick2-readout-player.md), not part of any image: the wave records of a slim player (qick2_player_axi,
// SLIM = 1, PASS = 0) as readout windows of a q2_ro. Fields of a record:
//   env  [11:0]  template of the window       gain [15:0]  its tag (can be a slot)       freq [1:0]  its first sample within T (0..3)
// T is the record's start time: the player runs LEAD G cycles ahead (T_OFF = 11 + LEAD), so a window of block time t0 + dt opens in
// the G cycle in which a tone's pulse of the same player time would start in system time.
//   DIRECT = 0: through q2_ro's command port, as the conductor's windows (a 16-deep FIFO in front; the conductor's words pass when it is empty)
//   DIRECT = 1: a register pair next to that port into q2_ro's word register in R (run.py adds the port to a copy of q2_ro)
`timescale 1ns/1ps
module ro_play #(parameter int LEAD = 64, parameter bit DIRECT = 1'b0)(
   input  wire         gclk, input wire gresetn, input wire g_redge,
   input  wire [47:0]  t_now,
   input  wire [159:0] s_wave_tdata, input wire s_wave_tvalid, output wire s_wave_tready,
   input  wire [167:0] s_tdata, input wire s_tvalid, output wire s_tready,       // the conductor
   output wire [167:0] m_tdata, output wire m_tvalid, input wire m_tready,       // q2_ro
   output reg          p_tog, output reg [65:0] p_w_r2                           // DIRECT: {tag, template, sub, T[41:0]}, held two G
);
localparam int K = 7;                                   // a record for player time T is on the port when the player's time is T + 7
(* shreg_extract = "no" *) reg [47:0] tw = '0;
always_ff @(posedge gclk) tw <= t_now + 48'(LEAD - K + 1);
wire [65:0] rec = {s_wave_tdata[111:96], s_wave_tdata[64 +: 6] & 6'h0F, s_wave_tdata[1:0], tw[41:0]};
generate if (DIRECT) begin : g_d
   reg h_v = 1'b0; reg [65:0] h_w;
   always_ff @(posedge gclk) begin
      if (g_redge && h_v) begin p_tog <= ~p_tog; p_w_r2 <= h_w; end
      if (g_redge) h_v <= 1'b0;
      if (s_wave_tvalid) begin h_v <= 1'b1; h_w <= rec; end
      if (!gresetn) begin h_v <= 1'b0; p_tog <= 1'b0; end
   end
   assign s_wave_tready = !h_v || g_redge;              // two records in one R clock: the player's wave_lost
   assign m_tdata = s_tdata; assign m_tvalid = s_tvalid; assign s_tready = m_tready;
end else begin : g_c
   wire full, empty; wire [65:0] q;
   fifo_xpm #(.B(66), .N(16)) u_f (.rstn(gresetn), .clk(gclk), .wr_en(s_wave_tvalid), .din(rec), .rd_en(!empty && m_tready), .dout(q), .full(full), .empty(empty));
   assign s_wave_tready = !full;
   assign m_tvalid = !empty || s_tvalid;
   assign s_tready = m_tready && empty;
   assign m_tdata = empty ? s_tdata : {1'b1, 3'd1, 6'd0, q[49:44], 72'd0, 6'd0, q[41:0], q[65:50], 14'd0, q[43:42]};
   initial begin p_tog = 1'b0; p_w_r2 = '0; end
end endgenerate
endmodule
