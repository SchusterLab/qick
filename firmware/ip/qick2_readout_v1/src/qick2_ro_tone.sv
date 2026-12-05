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
(* use_dsp = "no" *) reg [31:0] pk2 [0:L-1];
reg [31:0] pk3 [0:L-1], pk4 [0:L-1], pk5 [0:L-1];
integer kk;
always @(posedge clk)
   for (kk = 0; kk < L; kk = kk + 1) begin
      pk2[kk] <= c_pinc * kk; pk3[kk] <= pk2[kk]; pk4[kk] <= pk3[kk]; pk5[kk] <= pk4[kk];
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
// residual-phase constant dk[d] = round(d * pi), d = -128..127, in LUTs
(* rom_style = "distributed" *) reg signed [9:0] dkr [0:255];
integer ii;
initial for (ii = 0; ii < 256; ii = ii + 1) dkr[ii] = dkrom(ii);

wire signed [39:0] prodI [0:NP-1];
wire signed [39:0] prodQ [0:NP-1];
genvar j;
generate for (j = 0; j < L; j = j + 1) begin : G_lane
   // D6: lane phase
   reg [31:0] th;
   always @(posedge clk) th <= phi + pk5[j];
   // D7, D8: addresses; D9..D11 table read; dk alongside
   reg [9:0] ia, ib, iar, ibr; reg [1:0] q7, q7b; reg [7:0] fd7, fd7b;
   always @(posedge clk) begin
      ia <= th[29:20];  ib <= ~th[29:20];  q7 <= th[31:30];  fd7 <= th[19:12];
      iar <= ia;  ibr <= ib;  q7b <= q7;  fd7b <= fd7;
   end
   (* ram_style = "block" *) reg [16:0] tabl [0:1023];
   integer it;
   initial for (it = 0; it < 1024; it = it + 1) tabl[it] = sintab(it);
   reg [16:0] s0a, c0a, s0b, c0b, s0, c0; reg [1:0] q8, q8b, q9; reg signed [9:0] dk8, dk8b, dk9;
   always @(posedge clk) begin
      s0a <= tabl[iar];  c0a <= tabl[ibr];  s0b <= s0a;  c0b <= c0a;  s0 <= s0b;  c0 <= c0b;
      q8 <= q7b; q8b <= q8; q9 <= q8b;
      dk8 <= dkr[fd7b ^ 8'h80];  dk8b <= dk8;  dk9 <= dk8b;
   end
   // D12..D14: Taylor products dk * (top 8 bits of the other value)
   (* use_dsp = "no" *) reg signed [12:0] cp0, cp1, cp2, cp3, sp0, sp1, sp2, sp3;
   (* use_dsp = "no" *) reg signed [16:0] csa, csb, cca, ccb;
   (* use_dsp = "no" *) reg signed [18:0] cs, cc;
   reg [16:0] s9b, c9b, s9c, c9c, s10, c10; reg [1:0] q9b, q9c, q10;
   always @(posedge clk) begin
      cp0 <= dk9 * $signed({1'b0, c0[10:9]});   cp1 <= dk9 * $signed({1'b0, c0[12:11]});
      cp2 <= dk9 * $signed({1'b0, c0[14:13]});  cp3 <= dk9 * $signed({1'b0, c0[16:15]});
      sp0 <= dk9 * $signed({1'b0, s0[10:9]});   sp1 <= dk9 * $signed({1'b0, s0[12:11]});
      sp2 <= dk9 * $signed({1'b0, s0[14:13]});  sp3 <= dk9 * $signed({1'b0, s0[16:15]});
      s9b <= s0; c9b <= c0; q9b <= q9;
      csa <= cp0 + (cp1 <<< 2);  csb <= cp2 + (cp3 <<< 2);
      cca <= sp0 + (sp1 <<< 2);  ccb <= sp2 + (sp3 <<< 2);
      s9c <= s9b; c9c <= c9b; q9c <= q9b;
      cs <= csa + (csb <<< 4);   cc <= cca + (ccb <<< 4);
      s10 <= s9c; c10 <= c9c; q10 <= q9c;
   end
   // D15: round the correction; D16: apply it; D17: quadrant fold -> cos, sin, -sin
   reg signed [8:0] csr, ccr; reg [16:0] s12, c12; reg [1:0] q12;
   always @(posedge clk) begin
      csr <= (cs + 19'sd512) >>> 10;  ccr <= (cc + 19'sd512) >>> 10;
      s12 <= s10; c12 <= c10; q12 <= q10;
   end
   reg signed [17:0] s11, c11; reg [1:0] q11;
   always @(posedge clk) begin
      s11 <= $signed({1'b0, s12}) + csr;
      c11 <= $signed({1'b0, c12}) - ccr;
      q11 <= q12;
   end
   (* dont_touch = "true" *) reg signed [17:0] cosv, sinv, nsinv;
   always @(posedge clk) begin
      case (q11)
         2'd0: begin cosv <=  c11; sinv <=  s11; nsinv <= -s11; end
         2'd1: begin cosv <= -s11; sinv <=  c11; nsinv <= -c11; end
         2'd2: begin cosv <= -c11; sinv <= -s11; nsinv <=  s11; end
         2'd3: begin cosv <=  s11; sinv <= -c11; nsinv <=  c11; end
      endcase
   end
   // T+2: DSP input registers (mask resets A); T+3: M; T+4: P (+ rounding on lane 0)
   localparam signed [39:0] RND = (j == 0) ? 40'sd1024 : 40'sd0;
   if (CPLX == 0) begin : G_real
      reg signed [15:0] a_i, a_q; reg signed [17:0] b_i, b_q;
      reg signed [33:0] m_i, m_q; reg signed [39:0] p_i, p_q;
      always @(posedge clk) begin
         a_i <= mask[j] ? $signed(xr[16*j +: 16]) : 16'sd0;
         a_q <= mask[j] ? $signed(xr[16*j +: 16]) : 16'sd0;
         b_i <= cosv;  b_q <= nsinv;
         m_i <= a_i * b_i;  m_q <= a_q * b_q;
         p_i <= m_i + RND;  p_q <= m_q + RND;
      end
      assign prodI[j] = p_i;
      assign prodQ[j] = p_q;
   end else begin : G_cplx
      reg signed [15:0] a_ic, a_qs, a_qc, a_is; reg signed [17:0] b_ic, b_qs, b_qc, b_is;
      reg signed [33:0] m_ic, m_qs, m_qc, m_is; reg signed [39:0] p_ic, p_qs, p_qc, p_is;
      wire signed [15:0] xi = xr[32*j +: 16];
      wire signed [15:0] xq = xr[32*j+16 +: 16];
      always @(posedge clk) begin
         a_ic <= mask[j] ? xi : 16'sd0;  b_ic <= cosv;
         a_qs <= mask[j] ? xq : 16'sd0;  b_qs <= sinv;
         a_qc <= mask[j] ? xq : 16'sd0;  b_qc <= cosv;
         a_is <= mask[j] ? xi : 16'sd0;  b_is <= nsinv;
         m_ic <= a_ic * b_ic;  m_qs <= a_qs * b_qs;  m_qc <= a_qc * b_qc;  m_is <= a_is * b_is;
         p_ic <= m_ic + RND;   p_qs <= m_qs;         p_qc <= m_qc + RND;   p_is <= m_is;
      end
      assign prodI[2*j] = p_ic;  assign prodI[2*j+1] = p_qs;
      assign prodQ[2*j] = p_qc;  assign prodQ[2*j+1] = p_is;
   end
end endgenerate

// ------------------------------------------------------------------ lane sum (T+5 ..)
wire signed [39:0] sumI, sumQ;
generate if (NLV == 0) begin : G_t0
   assign sumI = prodI[0];
   assign sumQ = prodQ[0];
end else begin : G_tree
   reg signed [39:0] tI [1:NLV][0:NP-1];
   reg signed [39:0] tQ [1:NLV][0:NP-1];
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
reg signed [47:0] accI, accQ;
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
