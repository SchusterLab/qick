// QICK II readout, one tone (candidates A and B of slab/notes/qick2-readout.md).
//
// Rules: slab/sim/qick2_readout/ro_model.py (the RTL is bit-exact to it; check_rtl.py).
//
//   Input word on x_in while t_now = T: samples n = L*T + k, k = 0..L-1 (lane k);
//   real (CPLX = 0, 16 bits per lane) or complex (CPLX = 1, {Q16, I16} per lane).
//   theta(n) = pinc * n + phase (mod 2^32), from absolute time, every clock: no phase
//   accumulator and no reset. LO = the generator's quarter-wave table + Taylor term.
//   y(T) = round(sum over lanes of x * (c - j s), 2^-11)  (lanes outside the window = 0)
//   z(T) = round(y(T) * w, 2^-15) with w = weights[waddr + m] (W = 1, wen = 1),
//          w = 2^15 exactly when wen = 0, so z = y;  W = 0: z = y, no weight hardware
//   I + jQ = sum of z over the window (48 bits); bit = (I >= thr).
//
// Window records (rec_*), at most one per clock, are queued (QD deep) and started at
// their time S (clock of the window's first input word), decided DLO clocks ahead. A
// record whose S has passed when it reaches the queue head while no window runs is
// started at once and flagged (overlap if S <= the previous window's last clock, else
// late); a record arriving to a full queue is dropped and flagged. Sticky flags, first
// fault (kind, t_now, tag).
//
// Datapath clocks after the last input word of a window (L = 8 real, W = 1): y at +7,
// accumulators at +12; the result record and the result-bus bit are valid at +12.
`timescale 1ns/1ps
module qick2_ro_tone
   import qick2_ro_pkg::*;
#(
   parameter L    = 8,     // lanes per clock (power of two, 1..8)
   parameter CPLX = 0,     // 0: real input lanes; 1: complex
   parameter W    = 1,     // integration weights built
   parameter NW   = 10,    // weight memory: 2^NW clocks
   parameter QD   = 4      // record queue depth (2..16, or 32, 64, 128: then the LUT RAM is QD deep)
)(
   input  wire                      clk,
   input  wire                      rst,
   input  wire [47:0]               t_now,
   input  wire [L*(CPLX+1)*16-1:0]  x_in,
   // window record
   input  wire                      rec_valid,
   input  wire [47:0]               rec_s,
   input  wire [2:0]                rec_sub,
   input  wire [23:0]               rec_nm1,
   input  wire [31:0]               rec_pinc,
   input  wire [31:0]               rec_phase,
   input  wire                      rec_wen,
   input  wire [NW-1:0]             rec_waddr,
   input  wire [47:0]               rec_thr,
   input  wire [15:0]               rec_tag,
   input  wire                      rec_trace,
   // weight memory write port ({wi16, wr16})
   input  wire                      w_we,
   input  wire [NW-1:0]             w_addr,
   input  wire [31:0]               w_data,
   // result record
   output reg                       res_valid,
   output reg  [15:0]               res_tag,
   output reg  [31:0]               res_seq,
   output reg  [47:0]               res_a,
   output wire [47:0]               res_i,
   output wire [47:0]               res_q,
   output wire                      res_bit,
   output reg                       res_late,
   output reg                       res_ovl,
   // result-bus bit (same clock as the record)
   output wire                      rb_valid,
   output wire                      rb_bit,
   output wire [15:0]               rb_tag,
   // trace: y(T) of windows with trace = 1
   output reg                       tr_valid,
   output reg                       tr_first,
   output reg                       tr_last,
   output reg  [15:0]               tr_tag,
   output wire [26:0]               tr_i,
   output wire [26:0]               tr_q,
   // flags
   input  wire                      fl_clr,
   output reg                       fl_late,
   output reg                       fl_ovl,
   output reg                       fl_drop,
   output reg                       ff_valid,
   output reg  [1:0]                ff_kind,
   output reg  [47:0]               ff_time,
   output reg  [15:0]               ff_tag,
   // per-clock fault events (for the bench): decision fault, drop
   output reg  [1:0]                ev_dec,
   output reg                       ev_drop,
   output reg  [47:0]               ev_time
);

localparam LG   = (L >= 8) ? 3 : (L >= 4) ? 2 : (L >= 2) ? 1 : 0;
localparam NP   = L * (CPLX + 1);                 // products per component
localparam NLV  = (NP >= 16) ? 4 : (NP >= 8) ? 3 : (NP >= 4) ? 2 : (NP >= 2) ? 1 : 0;
localparam DLO  = 16;                             // decision lead
localparam LY   = 4 + NLV;                        // y valid at T + LY
localparam LACC = (W != 0) ? LY + 5 : LY + 1;     // accumulators at T + LACC
localparam QW   = 24 - LG + 1;                    // clocks-left counter width
localparam RW   = 48 + 3 + 24 + 32 + 32 + 1 + NW + 48 + 16 + 1;   // record width
localparam YW   = 27;

// ------------------------------------------------------------------ record queue
// head register + LUT RAM behind it. An arrival is usable from the next clock.
wire [2:0]  rsub = (LG == 0) ? 3'd0 : (rec_sub & ((1 << LG) - 1));
wire [RW-1:0] rec_w = {rec_s, rsub, rec_nm1, rec_pinc, rec_phase, rec_wen, rec_waddr,
                       rec_thr, rec_tag, rec_trace};
// the memory is 16 deep (QD <= 16) or QD deep (a power of two above 16)
localparam QM   = (QD > 16) ? QD : 16;
localparam QA   = $clog2(QM);
(* ram_style = "distributed" *) reg [RW-1:0] qmem [0:QM-1];
reg  [QA-1:0] qwp, qrp;
reg  [QA:0]   qcnt;                                // records in the queue incl. the head
reg         hv;
reg  [RW-1:0] hd;
wire [47:0] h_s;  wire [2:0] h_sub; wire [23:0] h_nm1; wire [31:0] h_pinc, h_phase;
wire        h_wen; wire [NW-1:0] h_waddr; wire [47:0] h_thr; wire [15:0] h_tag; wire h_trace;
assign {h_s, h_sub, h_nm1, h_pinc, h_phase, h_wen, h_waddr, h_thr, h_tag, h_trace} = hd;
// q = clocks after the first, ll = last lane, precomputed per head
wire [24:0] h_end = {1'b0, h_nm1} + h_sub;
wire [QW-1:0] h_q = h_end >> LG;
wire [2:0]  h_ll = (LG == 0) ? 3'd0 : (h_end[2:0] & ((1 << LG) - 1));

// ------------------------------------------------------------------ decision (clock c)
reg  [47:0] tdec;                                  // = t_now + DLO in this clock
reg  [QW-1:0] rem;
reg         have_prev;
reg  [47:0] e_prev;
reg  [31:0] seq;
wire        h_due   = hv && ($signed({1'b0, h_s}) <= $signed({1'b0, tdec}));
wire        busy    = (rem != 0);
wire        start   = !busy && h_due;
wire        h_past  = (h_s != tdec);               // with start: S < T
wire        h_inprev = have_prev && (h_s <= e_prev);
wire [1:0]  dec_f   = (start && h_past) ? (h_inprev ? 2'd2 : 2'd1) : 2'd0;
wire        pop     = start;
wire [QA:0] cnt_after = qcnt - pop;
wire        drop    = rec_valid && (cnt_after >= QD);
wire        push    = rec_valid && !drop;

always @(posedge clk) begin
   if (rst) begin
      tdec <= t_now + DLO + 1;   // next clock: t_now + 1 + DLO
      rem <= 0; have_prev <= 1'b0; e_prev <= 0; seq <= 0;
      qwp <= 0; qrp <= 0; qcnt <= 0; hv <= 1'b0;
   end else begin
      tdec <= tdec + 1;
      if (busy) rem <= rem - 1;
      else if (start) rem <= h_q;
      if (start) begin have_prev <= 1'b1; e_prev <= tdec + h_q; seq <= seq + 1; end
      qcnt <= cnt_after + push;
      // head: next queued record, or the arrival if nothing is queued behind the head
      if (pop || !hv) begin
         if (qcnt - (hv ? 1 : 0) > 0) begin
            hd <= qmem[qrp]; qrp <= qrp + 1; hv <= 1'b1;
         end else if (push) begin
            hd <= rec_w; hv <= 1'b1;
         end else hv <= 1'b0;
      end
      if (push && !((pop || !hv) && (qcnt - (hv ? 1 : 0) == 0))) begin
         qmem[qwp] <= rec_w; qwp <= qwp + 1;
      end
   end
end

// faults
always @(posedge clk) begin
   if (rst || fl_clr) begin
      fl_late <= 0; fl_ovl <= 0; fl_drop <= 0; ff_valid <= 0; ff_kind <= 0; ff_time <= 0; ff_tag <= 0;
   end else begin
      if (dec_f == 2'd1) fl_late <= 1'b1;
      if (dec_f == 2'd2) fl_ovl <= 1'b1;
      if (drop) fl_drop <= 1'b1;
      if (!ff_valid && (dec_f != 0 || drop)) begin
         ff_valid <= 1'b1;
         ff_kind  <= (dec_f != 0) ? dec_f : 2'd3;
         ff_time  <= t_now;
         ff_tag   <= (dec_f != 0) ? h_tag : rec_tag;
      end
   end
end
always @(posedge clk) begin ev_dec <= rst ? 2'd0 : dec_f; ev_drop <= !rst && drop; ev_time <= t_now; end

// ------------------------------------------------------------------ context (D1)
reg         c_act, c_first, c_last, c_wen, c_trace, c_late, c_ovl;
reg  [2:0]  c_sub, c_ll;
reg  [31:0] c_pinc, c_phase, c_nt, c_seq;
reg  [NW-1:0] c_wa;
reg  [47:0] c_thr, c_a;
reg  [15:0] c_tag;
always @(posedge clk) begin
   c_act   <= !rst && (busy || start);
   c_first <= start;
   c_last  <= start ? (h_q == 0) : (rem == 1);
   c_nt    <= tdec[31:0] << LG;
   if (start) begin
      c_pinc <= h_pinc; c_phase <= h_phase; c_sub <= h_sub; c_ll <= h_ll; c_wen <= h_wen;
      c_wa <= h_waddr; c_thr <= h_thr; c_tag <= h_tag; c_trace <= h_trace; c_a <= tdec;
      c_seq <= seq; c_late <= (dec_f == 2'd1); c_ovl <= (dec_f == 2'd2);
   end else begin
      c_wa <= c_wa + 1;
   end
end

// ------------------------------------------------------------------ phase (D2..D6)
// Phi = pinc * (L T) + phase, low 32 bits from three 17x17 products (as the generator)
reg [33:0] m0, m0r; reg [29:0] m1, m2, m1r, m2r; reg [31:0] phi_lo, phi;
reg [31:0] ph2, ph3, ph4;
always @(posedge clk) begin
   m0 <= c_pinc[16:0]  * c_nt[16:0];
   m1 <= c_pinc[31:17] * c_nt[16:0];
   m2 <= c_pinc[16:0]  * c_nt[31:17];
   m0r <= m0; m1r <= m1; m2r <= m2;
   phi_lo <= m0r[31:0] + {m1r[14:0], 17'd0} + {m2r[14:0], 17'd0};
   ph2 <= c_phase; ph3 <= ph2; ph4 <= ph3;
   phi <= phi_lo + ph4;
end
// lane offsets k * pinc (D2), delayed to D5
(* use_dsp = "yes" *) reg [31:0] pk2 [0:L-1];         // (two shifted terms: one adder each)
reg [31:0] pk3 [0:L-1], pk4 [0:L-1], pk5 [0:L-1];
integer kk;
always @(posedge clk)
   for (kk = 0; kk < L; kk = kk + 1) begin
      pk2[kk] <= (kk == 7) ? (c_pinc << 3) - c_pinc : (kk[2] ? c_pinc << 2 : 32'd0) + (kk[1] ? c_pinc << 1 : kk[0] ? c_pinc : 32'd0) + ((kk == 3) ? c_pinc : 32'd0);
      pk3[kk] <= pk2[kk]; pk4[kk] <= pk3[kk]; pk5[kk] <= pk4[kk];
   end

// lane masks (D2), delayed to T+1 (= D(DLO+1))
reg [L-1:0] mk2;
integer jm;
always @(posedge clk)
   for (jm = 0; jm < L; jm = jm + 1)
      mk2[jm] <= c_act && (!c_first || jm >= c_sub) && (!c_last || jm <= c_ll);
localparam MD = DLO + 1 - 2;                       // D2 -> D(DLO+1)
reg [L-1:0] mkd [1:MD];
integer im;
always @(posedge clk) begin mkd[1] <= mk2; for (im = 2; im <= MD; im = im + 1) mkd[im] <= mkd[im-1]; end
wire [L-1:0] mask = mkd[MD];                       // for the word in xr

// input register: word T in xr during clock T+1
reg [L*(CPLX+1)*16-1:0] xr;
always @(posedge clk) xr <= x_in;

// ------------------------------------------------------------------ lanes
// residual-phase constant dk[d] = round(d * pi), d = -128..127, with the sign of the lane's quadrant: {q[0], d} ->
// q[0] ? dk[d] : -dk[d]; block RAM, one RAMB18 per two lanes (address register in the lane, two clocks)
localparam LP = (L + 1) / 2 * 2;
wire [LP*9-1:0] kaddr;  wire [LP*10-1:0] kdata;
genvar jk;
generate for (jk = 0; jk < LP; jk = jk + 2) begin : G_dkr
   (* ram_style = "block" *) reg [9:0] rom [0:511];
   reg [9:0] a3, b3, a4, b4;
   integer ik;
   initial for (ik = 0; ik < 512; ik = ik + 1) rom[ik] = (ik >= 256) ? dkrom(ik[7:0]) : -dkrom(ik[7:0]);
   always @(posedge clk) begin a3 <= rom[kaddr[9*jk +: 9]];  b3 <= rom[kaddr[9*jk+9 +: 9]];  a4 <= a3;  b4 <= b3; end
   assign kdata[10*jk +: 20] = {b4, a4};
end
if (LP > L) begin : G_dkx assign kaddr[9*L +: 9] = 9'd0; end
endgenerate

wire signed [39:0] prodI [0:NP-1];
wire signed [39:0] prodQ [0:NP-1];
genvar j;
generate for (j = 0; j < L; j = j + 1) begin : G_lane
   // D6: lane phase
   (* use_dsp = "yes" *) reg [31:0] th;
   always @(posedge clk) th <= phi + pk5[j];
   // The carrier, with the fold's adders inside the DSPs (the generator's G_carf, cand_gen_core.sv). With q the
   // quadrant, s and c the table at the address a and at its complement, r(v) = floor((v + 512) / 1024):
   //   s' = s + r(dk c), c' = c - r(dk s); cos = c', -s', -c', s' and sin = s', c', -s', -c' for q = 0..3.
   // u = (q[0] ? s : c) and v the other one, by address. dkq = q[0] ? dk : -dk, f(w) = floor((dkq w + 511 + q[0]) / 1024):
   // f = r(dk w) for odd q and -r(dk w) for even q (-floor((x + 512) / 1024) = floor((-x + 511) / 1024)), so
   //   cos = (q[1] ^ q[0] ? -1 : 1) (u + f(v)),  sin = (q[1] ? -1 : 1) (v - f(u)).
   reg [9:0] iu, iv, iur, ivr; reg [1:0] qd [7:17]; reg [7:0] fd7; reg [8:0] kad;
   (* ram_style = "block" *) reg [16:0] tabl [0:1023];
   integer it;
   initial for (it = 0; it < 1024; it = it + 1) tabl[it] = sintab(it);
   reg [16:0] u3, v3, u4, v4;
   (* shreg_extract = "yes", srl_style = "reg_srl_reg" *) reg [16:0] ud [11:15], vd [11:16];
   wire signed [9:0] dk4 = kdata[10*j +: 10];           // D10
   assign kaddr[9*j +: 9] = kad;
   reg signed [9:0] dkd, dkb;
   (* use_dsp = "yes" *) reg signed [26:0] ta;
   (* use_dsp = "yes" *) reg signed [36:0] tm;
   (* use_dsp = "yes" *) reg signed [37:0] tp;
   reg signed [8:0] fv9, fv10, fu9;                     // f(v), f(u) from D15
   integer k;
   always @(posedge clk) begin
      iu <= th[29:20] ^ {10{~th[30]}};  iv <= th[29:20] ^ {10{th[30]}};  fd7 <= th[19:12];      // D7
      iur <= iu;  ivr <= iv;  kad <= {qd[7][0], ~fd7[7], fd7[6:0]};                             // D8
      u3 <= tabl[iur];  v3 <= tabl[ivr];  u4 <= u3;  v4 <= v3;                                  // D9, D10
      qd[7] <= th[31:30];
      for (k = 8; k <= 17; k = k + 1) qd[k] <= qd[k-1];
      ud[11] <= u4;  vd[11] <= v4;
      for (k = 12; k <= 15; k = k + 1) ud[k] <= ud[k-1];
      for (k = 12; k <= 16; k = k + 1) vd[k] <= vd[k-1];
      dkd <= dk4;                                                                               // D11
      // D12..D14: both products dkq * (top 8 bits of the other value) in one DSP; in each 18-bit field the
      // rounding term 511 + q[0] and 2^17, which keeps the low field positive
      dkb <= dkd;  ta <= {1'b0, ud[11][16:9], 10'd0, vd[11][16:9]};                             // D12
      tm <= ta * dkb;                                                                           // D13
      tp <= tm + $signed({2'b00, {2{1'b1, 7'd0, qd[13][0], {9{~qd[13][0]}}}}});                 // D14
      fv9 <= $signed({~tp[17], tp[16:10]});  fu9 <= $signed({~tp[35], tp[34:28]});              // D15
      fv10 <= fv9;
   end
   // T+2 = D18: DSP input registers and pre-adder sums (mask resets the sample's); T+3: M; T+4: P (+ rounding on lane 0)
   localparam [47:0] RND = (j == 0) ? 48'd1024 : 48'd0;
   wire mz = !mask[j];
   reg cn, sn;  always @(posedge clk) begin cn <= qd[17][1] ^ qd[17][0];  sn <= qd[17][1]; end    // signs of cos, sin (D18)
   if (CPLX == 0) begin : G_real
      wire [17:0] xi = {{2{xr[16*j+15]}}, xr[16*j +: 16]};
      wire [47:0] pi, pq;
      qick2_ro_dsp #(.SUB(0)) u_i (.clk(clk), .a({10'd0, ud[15]}), .d(27'(fv10)), .b(xi), .bz(mz), .c(RND), .neg(cn), .p(pi));
      qick2_ro_dsp #(.SUB(1)) u_q (.clk(clk), .a(27'(fu9)), .d({10'd0, vd[16]}), .b(xi), .bz(mz), .c(RND), .neg(~sn), .p(pq));
      assign prodI[j] = pi[39:0];
      assign prodQ[j] = pq[39:0];
   end else begin : G_cplx
      wire [17:0] xi = {{2{xr[32*j+15]}}, xr[32*j +: 16]};
      wire [17:0] xq = {{2{xr[32*j+31]}}, xr[32*j+16 +: 16]};
      wire [47:0] pic, pqs, pqc, pis;
      qick2_ro_dsp #(.SUB(0)) u_ic (.clk(clk), .a({10'd0, ud[15]}), .d(27'(fv10)), .b(xi), .bz(mz), .c(RND), .neg(cn), .p(pic));
      qick2_ro_dsp #(.SUB(1)) u_qs (.clk(clk), .a(27'(fu9)), .d({10'd0, vd[16]}), .b(xq), .bz(mz), .c(48'd0), .neg(sn), .p(pqs));
      qick2_ro_dsp #(.SUB(0)) u_qc (.clk(clk), .a({10'd0, ud[15]}), .d(27'(fv10)), .b(xq), .bz(mz), .c(RND), .neg(cn), .p(pqc));
      qick2_ro_dsp #(.SUB(1)) u_is (.clk(clk), .a(27'(fu9)), .d({10'd0, vd[16]}), .b(xi), .bz(mz), .c(48'd0), .neg(~sn), .p(pis));
      assign prodI[2*j] = pic[39:0];  assign prodI[2*j+1] = pqs[39:0];
      assign prodQ[2*j] = pqc[39:0];  assign prodQ[2*j+1] = pis[39:0];
   end
end endgenerate

// ------------------------------------------------------------------ lane sum (T+5 ..)
wire signed [39:0] sumI, sumQ;
generate if (NLV == 0) begin : G_t0
   assign sumI = prodI[0];
   assign sumQ = prodQ[0];
end else begin : G_tree
   (* use_dsp = "yes" *) reg signed [39:0] tI [1:NLV][0:NP-1];
   (* use_dsp = "yes" *) reg signed [39:0] tQ [1:NLV][0:NP-1];
   integer lv, ti;
   always @(posedge clk)
      for (lv = 1; lv <= NLV; lv = lv + 1)
         for (ti = 0; ti < (NP >> lv); ti = ti + 1) begin
            tI[lv][ti] <= (lv == 1) ? prodI[2*ti] + prodI[2*ti+1] : tI[lv-1][2*ti] + tI[lv-1][2*ti+1];
            tQ[lv][ti] <= (lv == 1) ? prodQ[2*ti] + prodQ[2*ti+1] : tQ[lv-1][2*ti] + tQ[lv-1][2*ti+1];
         end
   assign sumI = tI[NLV][0];
   assign sumQ = tQ[NLV][0];
end endgenerate
wire signed [YW-1:0] yI = sumI >>> 11;     // valid at T + LY
wire signed [YW-1:0] yQ = sumQ >>> 11;
assign tr_i = yI;
assign tr_q = yQ;

// ------------------------------------------------------------------ per-clock context delays
// D1 = T - DLO + 1. Fields needed at T + LY (trace), T + LY - 1 (weight data), T + LACC.
localparam DTR = DLO - 1 + LY;                     // D1 -> T + LY
localparam DAC = DLO - 1 + LACC;                   // D1 -> T + LACC
localparam CW  = 1 + 1 + 1 + 1 + 16;               // act, first, last, trace, tag
reg [CW-1:0] cxd [1:DAC];
reg [47:0]   thd [1:DAC];
reg [48+32+2-1:0] rxd [1:DAC];                     // A, seq, late, ovl
integer id;
always @(posedge clk) begin
   cxd[1] <= {c_act, c_first, c_last, c_trace, c_tag};
   thd[1] <= c_thr;
   rxd[1] <= {c_a, c_seq, c_late, c_ovl};
   for (id = 2; id <= DAC; id = id + 1) begin cxd[id] <= cxd[id-1]; thd[id] <= thd[id-1]; rxd[id] <= rxd[id-1]; end
end
wire tr_act = cxd[DTR][19], tr_f = cxd[DTR][18], tr_l = cxd[DTR][17], tr_tr = cxd[DTR][16];
always @* begin
   tr_valid = tr_act && tr_tr;  tr_first = tr_f;  tr_last = tr_l;  tr_tag = cxd[DTR][15:0];
end

// ------------------------------------------------------------------ weights
wire signed [29:0] zI, zQ;
generate if (W != 0) begin : G_w
   (* ram_style = "block" *) reg [31:0] wm [0:(1<<NW)-1];
   always @(posedge clk) if (w_we) wm[w_addr] <= w_data;
   // address of the word's weight held in clock T + LY - 2, data in T + LY (RAM + output register)
   localparam DWA = DLO + LY - 3;                  // address held in clock T + LY - 2
   reg [NW:0] wad [1:DWA];                         // {wen, address}
   integer iw;
   always @(posedge clk) begin
      wad[1] <= {c_wen, c_wa};
      for (iw = 2; iw <= DWA; iw = iw + 1) wad[iw] <= wad[iw-1];
   end
   reg [31:0] wq1, wq2; reg we1, we2;
   always @(posedge clk) begin
      wq1 <= wm[wad[DWA][NW-1:0]];  we1 <= wad[DWA][NW];
      wq2 <= wq1;                   we2 <= we1;
   end
   wire signed [17:0] wr = we2 ? {{2{wq2[15]}}, wq2[15:0]}  : 18'sd32768;
   wire signed [17:0] wi = we2 ? {{2{wq2[31]}}, wq2[31:16]} : 18'sd0;
   // zI = yI wr - yQ wi + 2^14 ;  zQ = yI wi + yQ wr + 2^14  (two cascaded DSPs each)
   reg signed [YW-1:0] a1, a3, a2a, a2, a4a, a4; reg signed [17:0] b1, b3, b2a, b2, b4a, b4;
   reg signed [44:0] m1, m2, m3, m4; reg signed [45:0] p1, p2, p3, p4;
   always @(posedge clk) begin
      a1 <= yI; b1 <= wr;   a3 <= yI; b3 <= wi;
      a2a <= yQ; b2a <= wi; a2 <= a2a; b2 <= b2a;
      a4a <= yQ; b4a <= wr; a4 <= a4a; b4 <= b4a;
      m1 <= a1 * b1;  m3 <= a3 * b3;  m2 <= a2 * b2;  m4 <= a4 * b4;
      p1 <= m1 + 46'sd16384;  p3 <= m3 + 46'sd16384;
      p2 <= p1 - m2;          p4 <= p3 + m4;
   end
   assign zI = p2 >>> 15;   // T + LY + 4
   assign zQ = p4 >>> 15;
end else begin : G_nw
   assign zI = yI;
   assign zQ = yQ;
end endgenerate

// ------------------------------------------------------------------ accumulate (T + LACC)
wire a_act = cxd[DAC-1][19], a_first = cxd[DAC-1][18];   // context of z (one clock earlier)
(* use_dsp = "yes" *) reg signed [47:0] accI, accQ;
reg signed [48:0] accD;                             // I - thr
always @(posedge clk) begin
   if (a_act) begin
      accI <= a_first ? zI : accI + zI;
      accQ <= a_first ? zQ : accQ + zQ;
      accD <= a_first ? $signed(zI) - $signed(thd[DAC-1]) : accD + zI;
   end
end
wire r_act = cxd[DAC][19], r_last = cxd[DAC][17];
assign res_i = accI;
assign res_q = accQ;
assign res_bit = !accD[48];
assign rb_valid = r_act && r_last;
assign rb_bit = !accD[48];
assign rb_tag = cxd[DAC][15:0];
always @* begin
   res_valid = r_act && r_last;
   res_tag = cxd[DAC][15:0];
   {res_a, res_seq, res_late, res_ovl} = rxd[DAC];
end

endmodule

// One DSP48E2 with all registers: p = c +- (d + a) b (SUB = 0) or c +- (d - a) b (SUB = 1), neg = 1: minus.
// Clocks to p: a 5, d 4, b 3, c and neg 2. bz clears b's register.
module qick2_ro_dsp #(parameter SUB = 0)(
   input  wire        clk,
   input  wire [26:0] a, d,
   input  wire [17:0] b,
   input  wire        bz,
   input  wire [47:0] c,
   input  wire        neg,
   output wire [47:0] p
);
DSP48E2 #(.AMULTSEL("AD"), .AREG(2), .ACASCREG(2), .BREG(1), .BCASCREG(1), .CREG(1), .DREG(1), .ADREG(1), .MREG(1), .PREG(1),
          .ALUMODEREG(1), .OPMODEREG(0), .INMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0), .USE_MULT("MULTIPLY")) dsp (
   .CLK(clk), .A({{3{a[26]}}, a}), .B(b), .C(c), .D(d), .P(p), .PCIN(48'd0), .PCOUT(),
   .OPMODE(9'b00_011_01_01), .ALUMODE({2'b00, neg, neg}), .INMODE(SUB ? 5'b01100 : 5'b00100),
   .CARRYIN(1'b0), .CARRYINSEL(3'd0), .ACIN(30'd0), .BCIN(18'd0), .CARRYCASCIN(1'b0), .MULTSIGNIN(1'b0),
   .CEA1(1'b1), .CEA2(1'b1), .CEAD(1'b1), .CEALUMODE(1'b1), .CEB1(1'b1), .CEB2(1'b1), .CEC(1'b1), .CECARRYIN(1'b1), .CECTRL(1'b1), .CED(1'b1),
   .CEINMODE(1'b1), .CEM(1'b1), .CEP(1'b1),
   .RSTA(1'b0), .RSTALLCARRYIN(1'b0), .RSTALUMODE(1'b0), .RSTB(bz), .RSTC(1'b0), .RSTCTRL(1'b0), .RSTD(1'b0), .RSTINMODE(1'b0), .RSTM(1'b0), .RSTP(1'b0),
   .ACOUT(), .BCOUT(), .CARRYCASCOUT(), .MULTSIGNOUT(), .CARRYOUT(), .OVERFLOW(), .PATTERNBDETECT(), .PATTERNDETECT(), .UNDERFLOW(), .XOROUT());
endmodule
