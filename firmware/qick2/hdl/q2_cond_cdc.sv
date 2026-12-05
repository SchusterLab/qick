// QICK II top: the conductor on the R clock (conductor clock = "G/2"). R = G / 2 from the
// same buffer root, so every crossing here is synchronous and timed; each is register to
// register (no logic between the clocks), as the readout's:
//
//   time (G -> R): t_now through two G registers (t_now + 4), then one R register: at each
//     R edge the conductor's input equals the system time at that edge while time runs
//     (t_now steps by one per G). During a time zero's hold it lags by 4 G at most.
//   results (G -> R): the G pulse toggles a flag and holds its word; R registers both and
//     makes one R pulse per toggle. Two results less than 2 G apart would merge (the result
//     bus gives one per window; windows are far longer).
//   commands (R -> G): the conductor's output register is latched in R with a toggle; G
//     takes toggle and word into *_r2g registers only at G edges that are R edges (g_redge),
//     so those paths have two G periods (the constraints say so: a 2-G multicycle into
//     *_r2g registers, which load at no other edge). The word is then offered to the merge;
//     its acceptance toggles back to R (one G register, one R register).
`timescale 1ns/1ps
module q2_cond_cdc #(
   parameter int NT = 1,
   parameter int RW = 16
)(
   input  wire            gclk,
   input  wire            g_redge,       // G: the coming G edge is an R edge
   input  wire            rclk,
   // time
   input  wire [47:0]     t_now,         // G
   output reg  [47:0]     t_c = 48'd0,   // R
   // results
   input  wire            res_set_g,
   input  wire [RW-1:0]   res_bits_g,
   output reg             res_set_c = 1'b0,
   output reg  [RW-1:0]   res_bits_c = '0,
   // commands from the conductor (R)
   input  wire [167:0]    s_tdata,
   input  wire [NT-1:0]   s_sel,
   input  wire            s_bad,
   input  wire            s_tvalid,
   output wire            s_tready,
   // to the merge (G)
   output wire [167:0]    m_tdata,
   output wire [NT-1:0]   m_sel,
   output wire            m_bad,
   output wire            m_tvalid,
   input  wire            m_tready
);
// ---------------------------------------------------------------- time
// tg2 taken only at R edges and held two G (multicycle in the constraints): + 5, one G more
// than a copy loaded every G, gives t_c the same values as before
(* shreg_extract = "no" *) reg [47:0] tg1 = 48'd0, tg2 = 48'd0;
always_ff @(posedge gclk) begin tg1 <= t_now + 48'd5; if (g_redge) tg2 <= tg1; end
always_ff @(posedge rclk) t_c <= tg2;

// ---------------------------------------------------------------- results
reg rs_tog = 1'b0; reg [RW-1:0] rs_bits = '0;
always_ff @(posedge gclk) if (res_set_g) begin rs_tog <= ~rs_tog; rs_bits <= res_bits_g; end
reg rs_tog_r = 1'b0, rs_seen = 1'b0; reg [RW-1:0] rs_bits_r = '0;
always_ff @(posedge rclk) begin
   rs_tog_r <= rs_tog; rs_bits_r <= rs_bits;
   res_set_c <= rs_tog_r != rs_seen; rs_seen <= rs_tog_r;
   if (rs_tog_r != rs_seen) res_bits_c <= rs_bits_r;
end

// ---------------------------------------------------------------- commands
reg c_tog = 1'b0, busy = 1'b0;
reg [167:0] c_d; reg [NT-1:0] c_s; reg c_b;
reg ack_g = 1'b0, ack_r = 1'b0;
assign s_tready = !busy;
always_ff @(posedge rclk) begin
   ack_r <= ack_g;
   if (s_tvalid && !busy) begin c_d <= s_tdata; c_s <= s_sel; c_b <= s_bad; c_tog <= ~c_tog; busy <= 1'b1; end
   else if (busy && ack_r == c_tog) busy <= 1'b0;
end
reg tog_r2g = 1'b0, seen = 1'b0;
reg [167:0] d_r2g; reg [NT-1:0] s_r2g; reg b_r2g;
always_ff @(posedge gclk) begin
   if (g_redge) begin tog_r2g <= c_tog; d_r2g <= c_d; s_r2g <= c_s; b_r2g <= c_b; end
   if (m_tvalid && m_tready) begin seen <= tog_r2g; ack_g <= tog_r2g; end
end
assign m_tvalid = tog_r2g != seen;
assign m_tdata = d_r2g; assign m_sel = s_r2g; assign m_bad = b_r2g;
endmodule
