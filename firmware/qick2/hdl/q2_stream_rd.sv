// QICK II sequence streaming: the shared burst reader (memory clock). N channels (q2_stream_ch), each
// with its ring, are served in turn, one 1 KB burst (32 beats of 32 B) at a time, over one AXI read
// port with one ID, so data returns in the order of the requests.
//
// A burst is asked for when its channel has room for it in the ring and fewer than OUT bursts on
// their way. Room is reserved at the request, so read data is always taken (rready = 1).
// The stream table has 16 entries per channel: base (KB) and length (8-byte words). Opening stream
// i of channel c reads entry {c, i}; entries must not be changed while they are being opened.
// The last burst of a stream may be partly filled; the channel is told where the data ends.
`timescale 1ns/1ps
module q2_stream_rd #(
   parameter int N   = 2,         // clients: channels, and the conductor's if there is one
   parameter int RBW = 4,         // log2 of a ring's bursts
   parameter int OUT = 4,         // bursts on their way per client, at most 7
   parameter int GOW = 5,         // log2 of the bursts on their way in all
   localparam int CW = (N > 1) ? $clog2(N) : 1
)(
   input  wire            clk,
   input  wire            rst,
   // stream table write
   input  wire            t_we,
   input  wire  [CW+3:0]  t_addr,        // {client, stream}
   input  wire  [21:0]    t_base,        // KB
   input  wire  [28:0]    t_len,         // words
   // clients
   input  wire  [N-1:0]   c_oseq,
   input  wire  [N*4-1:0] c_oidx,
   input  wire  [N*6-1:0] c_rdb,
   output logic [N-1:0]   c_seq = '0,
   output logic [N*6-1:0] c_start = '0,
   output logic [N*13-1:0] c_vis = '0,
   output logic [N-1:0]   c_eos = '0,
   output logic [N-1:0]   c_we,
   output logic [RBW+4:0] c_waddr,
   output logic [255:0]   c_wdata,
   // AXI read port
   output logic [31:0]    araddr,
   output logic           arvalid,
   input  wire            arready,
   input  wire  [255:0]   rdata,
   input  wire  [1:0]     rresp,
   input  wire            rlast,
   input  wire            rvalid,
   output logic           rerr           // sticky: an error response, or a burst of another length
);
// ---- per client
logic [5:0]   reqb [N] = '{default: '0};             // bursts asked for since the start, modulo 64
logic [2:0]   infl [N];                  // ... and not complete
logic [N-1:0] more, el, oreq;
logic [N-1:0] gdone;                     // a burst complete (and in the ring)

// ---- sequencer: an open or a request every 6 cycles (a burst takes 32). A pick is used 3 cycles
// after the last change of what it depends on (W1, W2).
typedef enum logic [2:0] {IDLE, O1, O2, O3, R1, R2, W1, W2} st_t;
st_t st;
logic [CW-1:0] ch, last;
logic [N-1:0]  chh;
(* ram_style = "block" *) logic [50:0] tab [1 << (CW + 4)];
logic [50:0] tq0, tq;
// where a client's stream goes on: {full bursts left, words after them, next address (KB)}
(* ram_style = "distributed" *) logic [50:0] pm [1 << CW];
logic [50:0] pr;
logic        pfin, full;
assign pfin = pr[50:30] == 0 && (!pr[29] || pr[28:22] == 0);
function automatic logic [CW:0] pick(input logic [N-1:0] r, input logic [CW-1:0] l);   // the next after l
   pick = '0;
   for (int i = N - 1; i >= 0; i--) if (r[i]) pick = {1'b1, CW'(i)};
   for (int i = N - 1; i >= 0; i--) if (r[i] && CW'(i) > l) pick = {1'b1, CW'(i)};
endfunction
logic [CW:0] pk, pko;
always_ff @(posedge clk) begin
   if (t_we) tab[t_addr] <= {t_len, t_base};
   tq0 <= tab[{ch, c_oidx[4*ch +: 4]}];  tq <= tq0;
end

// ---- bursts on their way, in order: whose, where in its ring, where its data ends
typedef struct packed { logic [CW-1:0] c; logic [RBW-1:0] slot; logic [12:0] e; logic eos; } ord_t;
(* ram_style = "distributed" *) ord_t om [1 << GOW];
logic [GOW-1:0] owp, orp;  logic [GOW:0] on;  logic opush, onew, opop;  ord_t oin, cur;  logic curv, done;

always_ff @(posedge clk) begin
   for (int c = 0; c < N; c++) begin
      oreq[c] <= c_oseq[c] != c_seq[c];
      el[c] <= more[c] && infl[c] < 3'(OUT) && 6'(reqb[c] - c_rdb[6*c +: 6]) < 6'(1 << RBW)
               && c_oseq[c] == c_seq[c];
      infl[c] <= infl[c] + (st == R2 && chh[c]) - gdone[c];
   end
   pk <= pick(el, last);  pko <= pick(oreq, last);
   full <= on >= (GOW+1)'((1 << GOW) - 2);
   opush <= 1'b0;
   if (arvalid && arready) arvalid <= 1'b0;
   case (st)
      IDLE:
         if (pko[CW])                          begin ch <= pko[CW-1:0];  chh <= N'(1) << pko[CW-1:0];  st <= O1; end
         else if (pk[CW] && !full && !arvalid) begin ch <= pk[CW-1:0];  chh <= N'(1) << pk[CW-1:0];  st <= R1; end
      O1: st <= O2;
      O2: st <= O3;
      O3: begin                          // tq: the table's entry
         pm[ch] <= tq;
         for (int c = 0; c < N; c++) if (chh[c]) begin
            c_seq[c] <= ~c_seq[c];  c_start[6*c +: 6] <= reqb[c];  more[c] <= tq[50:22] != 0;
         end
         last <= ch;  st <= W1;
      end
      R1: begin pr <= pm[ch];  st <= R2; end
      R2: begin
         araddr <= {pr[21:0], 10'd0};  arvalid <= 1'b1;
         pm[ch] <= {pr[50:29] - 1'b1, pr[28:22], pr[21:0] + 1'b1};
         oin <= '{c: ch, slot: RBW'(reqb[ch]), eos: pfin,
                  e: (pr[50:29] != 0) ? {reqb[ch] + 6'd1, 7'd0} : {reqb[ch], pr[28:22]}};
         opush <= 1'b1;
         for (int c = 0; c < N; c++) if (chh[c]) begin reqb[c] <= reqb[c] + 1'b1;  more[c] <= !pfin; end
         last <= ch;  st <= W1;
      end
      W1: st <= W2;
      default: st <= IDLE;
   endcase
   if (rst) begin
      st <= IDLE;  arvalid <= 1'b0;  more <= '0;  el <= '0;  oreq <= '0;  pk <= '0;  pko <= '0;  last <= '0;
      opush <= 1'b0;
      for (int c = 0; c < N; c++) infl[c] <= '0;
   end
end

// ---- read data: registered, given its place, written into the rings a cycle later
logic v1, l1;  logic [255:0] d1;  logic [4:0] bc;
logic [2:0] fv;  logic [12:0] fe [3];  logic [2:0] feo;  logic [CW-1:0] fc [3];
assign done = v1 && l1;
assign onew = (on != 0);
assign opop = onew && (!curv || done);
always_ff @(posedge clk) begin
   if (opush) om[owp] <= oin;
   owp <= owp + opush;  orp <= orp + opop;  on <= on + opush - opop;
   if (opop) begin cur <= om[orp];  curv <= 1'b1; end else if (done) curv <= 1'b0;
   v1 <= rvalid;  l1 <= rlast;  d1 <= rdata;
   if (v1) bc <= l1 ? '0 : bc + 1'b1;
   c_we <= v1 ? N'(1) << cur.c : '0;  c_waddr <= {cur.slot, bc};  c_wdata <= d1;
   // the burst is announced once its last beat is in the ring
   fv <= {fv[1:0], done};  feo <= {feo[1:0], cur.eos};
   fe[0] <= cur.e;  fc[0] <= cur.c;
   for (int k = 1; k < 3; k++) begin fe[k] <= fe[k-1];  fc[k] <= fc[k-1]; end
   gdone <= fv[1] ? N'(1) << fc[1] : '0;
   for (int c = 0; c < N; c++)
      if (gdone[c]) begin c_vis[13*c +: 13] <= fe[2];  c_eos[c] <= feo[2]; end
      else if (st == O3 && chh[c]) begin c_vis[13*c +: 13] <= {reqb[c], 7'd0};  c_eos[c] <= 1'b0; end
   if (v1 && (!curv || l1 != (bc == 5'd31))) rerr <= 1'b1;
   if (rvalid && rresp[1]) rerr <= 1'b1;
   if (rst) begin
      owp <= '0;  orp <= '0;  on <= '0;  curv <= 1'b0;  v1 <= 1'b0;  bc <= '0;  c_we <= '0;  fv <= '0;  gdone <= '0;  rerr <= 1'b0;
   end
end
endmodule
