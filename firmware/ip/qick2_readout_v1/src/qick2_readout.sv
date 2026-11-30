// QICK II readout: K tones on one ADC input (slab/notes/qick2-readout.md).
//
// Kind is a build choice:
//   full band, candidate A: L = 8, CPLX = 0 (real ADC samples, 8 per clock), K = 1 (or more)
//   converter DDC, candidate B: L = 1 or 2, CPLX = 1 (complex samples after the RF-DC's
//   NCO and decimation), K = 1..8 tones in the DDC band (multiplexed readout)
// Each tone is a qick2_ro_tone with its own window records, weights, results and flags;
// the input word and t_now are shared. Ports are the tones' ports concatenated.
`timescale 1ns/1ps
module qick2_readout #(
   parameter K    = 1,
   parameter L    = 8,
   parameter CPLX = 0,
   parameter W    = 1,
   parameter NW   = 10,
   parameter QD   = 4
)(
   input  wire                      clk,
   input  wire                      rst,
   input  wire [47:0]               t_now,
   input  wire [L*(CPLX+1)*16-1:0]  x_in,
   input  wire [K-1:0]              rec_valid,
   input  wire [K*48-1:0]           rec_s,
   input  wire [K*3-1:0]            rec_sub,
   input  wire [K*24-1:0]           rec_nm1,
   input  wire [K*32-1:0]           rec_pinc,
   input  wire [K*32-1:0]           rec_phase,
   input  wire [K-1:0]              rec_wen,
   input  wire [K*NW-1:0]           rec_waddr,
   input  wire [K*48-1:0]           rec_thr,
   input  wire [K*16-1:0]           rec_tag,
   input  wire [K-1:0]              rec_trace,
   input  wire [K-1:0]              w_we,
   input  wire [K*NW-1:0]           w_addr,
   input  wire [K*32-1:0]           w_data,
   output wire [K-1:0]              res_valid,
   output wire [K*16-1:0]           res_tag,
   output wire [K*32-1:0]           res_seq,
   output wire [K*48-1:0]           res_a,
   output wire [K*48-1:0]           res_i,
   output wire [K*48-1:0]           res_q,
   output wire [K-1:0]              res_bit,
   output wire [K-1:0]              res_late,
   output wire [K-1:0]              res_ovl,
   output wire [K-1:0]              rb_valid,
   output wire [K-1:0]              rb_bit,
   output wire [K*16-1:0]           rb_tag,
   output wire [K-1:0]              tr_valid,
   output wire [K-1:0]              tr_first,
   output wire [K-1:0]              tr_last,
   output wire [K*16-1:0]           tr_tag,
   output wire [K*27-1:0]           tr_i,
   output wire [K*27-1:0]           tr_q,
   input  wire [K-1:0]              fl_clr,
   output wire [K-1:0]              fl_late,
   output wire [K-1:0]              fl_ovl,
   output wire [K-1:0]              fl_drop,
   output wire [K-1:0]              ff_valid,
   output wire [K*2-1:0]            ff_kind,
   output wire [K*48-1:0]           ff_time,
   output wire [K*16-1:0]           ff_tag,
   output wire [K*2-1:0]            ev_dec,
   output wire [K-1:0]              ev_drop,
   output wire [K*48-1:0]           ev_time
);
genvar k;
generate for (k = 0; k < K; k = k + 1) begin : G_tone
   qick2_ro_tone #(.L(L), .CPLX(CPLX), .W(W), .NW(NW), .QD(QD)) tone_i (
      .clk(clk), .rst(rst), .t_now(t_now), .x_in(x_in),
      .rec_valid(rec_valid[k]), .rec_s(rec_s[48*k +: 48]), .rec_sub(rec_sub[3*k +: 3]),
      .rec_nm1(rec_nm1[24*k +: 24]), .rec_pinc(rec_pinc[32*k +: 32]),
      .rec_phase(rec_phase[32*k +: 32]), .rec_wen(rec_wen[k]), .rec_waddr(rec_waddr[NW*k +: NW]),
      .rec_thr(rec_thr[48*k +: 48]), .rec_tag(rec_tag[16*k +: 16]), .rec_trace(rec_trace[k]),
      .w_we(w_we[k]), .w_addr(w_addr[NW*k +: NW]), .w_data(w_data[32*k +: 32]),
      .res_valid(res_valid[k]), .res_tag(res_tag[16*k +: 16]), .res_seq(res_seq[32*k +: 32]),
      .res_a(res_a[48*k +: 48]), .res_i(res_i[48*k +: 48]), .res_q(res_q[48*k +: 48]),
      .res_bit(res_bit[k]), .res_late(res_late[k]), .res_ovl(res_ovl[k]),
      .rb_valid(rb_valid[k]), .rb_bit(rb_bit[k]), .rb_tag(rb_tag[16*k +: 16]),
      .tr_valid(tr_valid[k]), .tr_first(tr_first[k]), .tr_last(tr_last[k]),
      .tr_tag(tr_tag[16*k +: 16]), .tr_i(tr_i[27*k +: 27]), .tr_q(tr_q[27*k +: 27]),
      .fl_clr(fl_clr[k]), .fl_late(fl_late[k]), .fl_ovl(fl_ovl[k]), .fl_drop(fl_drop[k]),
      .ff_valid(ff_valid[k]), .ff_kind(ff_kind[2*k +: 2]), .ff_time(ff_time[48*k +: 48]),
      .ff_tag(ff_tag[16*k +: 16]), .ev_dec(ev_dec[2*k +: 2]), .ev_drop(ev_drop[k]),
      .ev_time(ev_time[48*k +: 48]));
end endgenerate
endmodule
