`timescale 1ns/1ps
// Out-of-context top for mt_core: every input registered once (as in axis_mt_v1, where they
// come from registers), the output registered.
module mt_ooc #(parameter NT = 6, parameter NS = 4) (
   input  wire               clk,
   input  wire [31:0]        t,
   input  wire               ev_valid,
   input  wire [16:0]        ev_nclk,
   input  wire [NT-1:0]      ev_mask,
   input  wire [15:0]        ev_gain,
   input  wire [31:0]        ev_phase,
   input  wire [NT*32-1:0]   tf,
   input  wire [NT*32-1:0]   tph,
   input  wire [NT*16-1:0]   tg,
   input  wire [2*NS*16-1:0] sg_g,
   input  wire [2*NS*32-1:0] sg_grate,
   input  wire [2*NS*28-1:0] sg_gacc,
   input  wire [2*NS*16-1:0] sg_len,
   input  wire [15:0]        etop,
   output reg  [255:0]       dout,
   output reg                dvalid,
   output reg                clip
);
reg [31:0] t_r; reg ev_r; reg [16:0] n_r; reg [NT-1:0] m_r; reg [15:0] g_r; reg [31:0] p_r;
reg [NT*32-1:0] tf_r, tph_r; reg [NT*16-1:0] tg_r;
reg [2*NS*16-1:0] sgg_r, sgl_r; reg [2*NS*32-1:0] sgr_r; reg [2*NS*28-1:0] sga_r; reg [15:0] et_r;
wire [255:0] d; wire v, c;
always @(posedge clk) begin
   t_r <= t; ev_r <= ev_valid; n_r <= ev_nclk; m_r <= ev_mask; g_r <= ev_gain; p_r <= ev_phase;
   tf_r <= tf; tph_r <= tph; tg_r <= tg; sgg_r <= sg_g; sgl_r <= sg_len; sgr_r <= sg_grate; sga_r <= sg_gacc;
   et_r <= etop;
   dout <= d; dvalid <= v; clip <= c;
end
mt_core #(.NT(NT), .NS(NS)) core (.clk(clk), .t(t_r), .ev_valid(ev_r), .ev_nclk(n_r), .ev_mask(m_r),
   .ev_gain(g_r), .ev_phase(p_r), .tf(tf_r), .tph(tph_r), .tg(tg_r), .sg_g(sgg_r), .sg_grate(sgr_r),
   .sg_gacc(sga_r), .sg_len(sgl_r), .etop(et_r), .dout(d), .dvalid(v), .clip(c));
endmodule
