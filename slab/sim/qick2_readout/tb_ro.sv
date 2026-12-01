// Bench for qick2_readout (K = 1): drives input words, window records and the weight
// memory from hex files written by check_rtl.py, and logs every output event with the
// clock (t_now) it appears in. check_rtl.py compares the log with ro_model.py.
`timescale 1ns/1ps
module tb_ro;
parameter L = 8, CPLX = 0, W = 1, NW = 10, QD = 4, NC = 2000, RSTC = 1100;
parameter [47:0] T0 = 48'h0001_1FFF_F800;   // = check_rtl.T0; 8 T wraps 2^32 inside the run
localparam XB = L * (CPLX + 1) * 16;
localparam RB = 1 + 48 + 3 + 24 + 32 + 32 + 1 + NW + 48 + 16 + 1;

reg clk = 0;
always #1.627 clk = ~clk;
reg [XB-1:0] xmem [0:NC-1];
reg [RB-1:0] rmem [0:NC-1];
reg [31:0]   wmem [0:(1<<NW)-1];
initial begin
   $readmemh("x.hex", xmem);
   $readmemh("rec.hex", rmem);
   $readmemh("w.hex", wmem);
end
integer cyc = 0;
wire [47:0] t_now = T0 + cyc;
reg  rst = 1;
wire [RB-1:0] r = (cyc < NC) ? rmem[cyc] : {RB{1'b0}};
wire [XB-1:0] x = (cyc < NC) ? xmem[cyc] : {XB{1'b0}};
wire wv = (cyc < (1 << NW));

wire res_valid, res_bit, res_late, res_ovl, rb_valid, rb_bit, tr_valid, tr_first, tr_last;
wire [15:0] res_tag, rb_tag, tr_tag, ff_tag; wire [31:0] res_seq;
wire [47:0] res_a, res_i, res_q, ff_time, ev_time; wire [26:0] tr_i, tr_q;
wire fl_late, fl_ovl, fl_drop, ff_valid, ev_drop; wire [1:0] ff_kind, ev_dec;
qick2_readout #(.K(1), .L(L), .CPLX(CPLX), .W(W), .NW(NW), .QD(QD)) dut (
   .clk(clk), .rst(rst), .t_now(t_now), .x_in(x),
   .rec_valid(r[0] && !rst), .rec_s(r[48:1]), .rec_sub(r[51:49]), .rec_nm1(r[75:52]),
   .rec_pinc(r[107:76]), .rec_phase(r[139:108]), .rec_wen(r[140]), .rec_waddr(r[141 +: NW]),
   .rec_thr(r[141+NW +: 48]), .rec_tag(r[189+NW +: 16]), .rec_trace(r[205+NW]),
   .w_we(wv), .w_addr(cyc[NW-1:0]), .w_data(wmem[cyc[NW-1:0]]),
   .res_valid(res_valid), .res_tag(res_tag), .res_seq(res_seq), .res_a(res_a),
   .res_i(res_i), .res_q(res_q), .res_bit(res_bit), .res_late(res_late), .res_ovl(res_ovl),
   .rb_valid(rb_valid), .rb_bit(rb_bit), .rb_tag(rb_tag),
   .tr_valid(tr_valid), .tr_first(tr_first), .tr_last(tr_last), .tr_tag(tr_tag),
   .tr_i(tr_i), .tr_q(tr_q), .fl_clr(1'b0), .fl_late(fl_late), .fl_ovl(fl_ovl),
   .fl_drop(fl_drop), .ff_valid(ff_valid), .ff_kind(ff_kind), .ff_time(ff_time),
   .ff_tag(ff_tag), .ev_dec(ev_dec), .ev_drop(ev_drop), .ev_time(ev_time));

integer fo;
initial fo = $fopen("out.txt", "w");
always @(posedge clk) begin
   if (!rst) begin
      if (res_valid === 1'b1)
         $fwrite(fo, "R %0d %0d %0d %0d %0d %0d %0d %0d %0d\n", t_now, res_tag, res_seq, res_a,
                 $signed(res_i), $signed(res_q), res_bit, res_late, res_ovl);
      if (rb_valid === 1'b1) $fwrite(fo, "B %0d %0d %0d\n", t_now, rb_bit, rb_tag);
      if (tr_valid === 1'b1)
         $fwrite(fo, "T %0d %0d %0d %0d %0d %0d\n", t_now, $signed(tr_i), $signed(tr_q), tr_tag,
                 tr_first, tr_last);
      if (ev_dec != 2'd0) $fwrite(fo, "F %0d %0d\n", ev_time, ev_dec);
      if (ev_drop) $fwrite(fo, "F %0d 3\n", ev_time);
      if (res_valid === 1'bx || rb_valid === 1'bx) $fwrite(fo, "X %0d\n", t_now);
   end
   cyc <= cyc + 1;
   if (cyc == RSTC) rst <= 0;
   if (cyc == NC + 80) begin
      $fwrite(fo, "S %0d %0d %0d %0d %0d %0d %0d\n", fl_late, fl_ovl, fl_drop, ff_valid, ff_kind,
              ff_time, ff_tag);
      $fclose(fo);
      $finish;
   end
end
endmodule
