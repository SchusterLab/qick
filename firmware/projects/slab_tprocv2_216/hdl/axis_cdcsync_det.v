// axis_cdcsync_det: drop-in for axis_cdcsync_v1 (tProc time-tagged ports -> another fabric clock) whose
// latency does not depend on which word it is. Lab fix for UPSTREAM-LOG B29.
//
// The problem (B29): axis_cdcsync_v1 crosses with an asynchronous FIFO (xpm_fifo_async). The read side
// sees a word when its synchronised Gray write pointer changes, and each write changes a different
// Gray bit (bit 0 on every other write, bit 1 on every fourth, ...). Each bit has its own route into
// its synchroniser, and the routes may differ by up to the bus-skew limit (about one clock). When the
// write lands at a phase where a read-clock edge falls between bit 0's arrival and the other bits',
// the read latency alternates by one read clock from word to word. The tProc writes one word per
// pulse, so a generator plays every other pulse one fabric clock late. Which phase a program gets
// depends on where its time origin falls in the clocks' common period.
//
// The fix: the FIFO still carries the data, but a word is released on a read clock computed from the
// write tick itself, not when the FIFO shows it. The write side tags every word with its position in
// the clocks' common period (PW write clocks = PR read clocks, e.g. 28 x 430.08 MHz = 39 x 599.04 MHz)
// and a 2-bit period number. A single marker bit (rising once every 4 periods, always the same flop
// and route) aligns a free-running read-side frame counter once; it is realigned only if it is off by
// more than one read clock (a clock restart). Word (period P, slot s) is released when the frame
// counter reaches P*PR + ceil(s*PR/PW) + D. D (read clocks) must cover the FIFO's latency; a word that
// arrives after its target is released at once (in order), as the plain FIFO would.
// The latency is then the same for every word at a given slot and changes with the slot only by the
// sub-clock rounding of the tick to the read clock (the physical tick-to-clock mapping). PW = 0 gives
// the plain FIFO behaviour (axis_cdcsync_v1).
//
// Ports as axis_cdcsync_v1 with up to four channels (packed into one FIFO word; one write per write
// clock in which any channel is valid). Outputs honour tready as axis_cdcsync_v1 does.
`timescale 1ns/1ps
module axis_cdcsync_det #(
   parameter N  = 4,      // channels used (1..4)
   parameter B  = 168,    // data bits per channel
   parameter PW = 28,     // write clocks per common period (0: plain FIFO)
   parameter PR = 39,     // read clocks per common period
   parameter D  = 10      // release delay, read clocks
) (
   input  wire          s_axis_aresetn,
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s_axis_aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s0_axis:s1_axis:s2_axis:s3_axis, ASSOCIATED_RESET s_axis_aresetn" *)
   input  wire          s_axis_aclk,
   output wire          s0_axis_tready, input wire s0_axis_tvalid, input wire [B-1:0] s0_axis_tdata,
   output wire          s1_axis_tready, input wire s1_axis_tvalid, input wire [B-1:0] s1_axis_tdata,
   output wire          s2_axis_tready, input wire s2_axis_tvalid, input wire [B-1:0] s2_axis_tdata,
   output wire          s3_axis_tready, input wire s3_axis_tvalid, input wire [B-1:0] s3_axis_tdata,
   input  wire          m_axis_aresetn,
   (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 m_axis_aclk CLK" *)
   (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF m0_axis:m1_axis:m2_axis:m3_axis, ASSOCIATED_RESET m_axis_aresetn" *)
   input  wire          m_axis_aclk,
   input  wire          m0_axis_tready, output wire m0_axis_tvalid, output wire [B-1:0] m0_axis_tdata,
   input  wire          m1_axis_tready, output wire m1_axis_tvalid, output wire [B-1:0] m1_axis_tdata,
   input  wire          m2_axis_tready, output wire m2_axis_tvalid, output wire [B-1:0] m2_axis_tdata,
   input  wire          m3_axis_tready, output wire m3_axis_tvalid, output wire [B-1:0] m3_axis_tdata,
   output wire          late_o,           // sticky: a word arrived after its release time (D too small)
   output wire          aligned_o
);
   localparam integer PWX = (PW > 1) ? PW : 2;
   localparam integer FR  = 4 * PR;               // frame: 4 periods, in read clocks
   localparam integer FW  = $clog2(FR + 1);
   localparam integer BD  = B + 1;
   localparam integer BT  = 4 * BD + 2 * FW;

   // ------------------------------------------------------------------ write side
   wire [3:0] vin = {s3_axis_tvalid & (N > 3), s2_axis_tvalid & (N > 2), s1_axis_tvalid & (N > 1), s0_axis_tvalid};
   wire full, empty;
   assign s0_axis_tready = ~full;  assign s1_axis_tready = ~full;
   assign s2_axis_tready = ~full;  assign s3_axis_tready = ~full;

   // release window of a word written at (period p, slot s): [t, t + 2 PR) mod FR,
   // t = (p * PR + ceil(s * PR / PW) + D) mod FR. Tabulated for all 4 * PW positions.
   reg [FW-1:0] rom_t  [0:4*PWX-1];
   reg [FW-1:0] rom_t2 [0:4*PWX-1];
   integer k, t;
   initial for (k = 0; k < 4 * PWX; k = k + 1) begin
      t = ((k / PWX) * PR + ((k % PWX) * PR + PWX - 1) / PWX + D) % FR;
      rom_t[k]  = t;
      rom_t2[k] = (t + 2 * PR) % FR;
   end

   reg [$clog2(PWX)-1:0] slot_w;  reg [1:0] per_w;
   reg [FW-1:0] tgt_w, tgt2_w;                     // window of a word written in this clock
   (* dont_touch = "true" *) reg marker_w;         // the one CDC bit of the timing path
   wire last = (slot_w == PWX - 1);
   wire [$clog2(PWX)-1:0] slot_n = last ? 0 : slot_w + 1'b1;
   wire [1:0] per_n = last ? per_w + 2'd1 : per_w;
   always @(posedge s_axis_aclk) begin
      if (!s_axis_aresetn) begin
         slot_w <= 0; per_w <= 0; marker_w <= 1'b0; tgt_w <= rom_t[0]; tgt2_w <= rom_t2[0];
      end else begin
         slot_w <= slot_n; per_w <= per_n;
         tgt_w  <= rom_t [per_n * PWX + slot_n];
         tgt2_w <= rom_t2[per_n * PWX + slot_n];
         // high from (0, 0) for half a period, once every 4 periods
         marker_w <= (PW > 1) && (per_n == 2'd0) && (slot_n < PWX / 2);
      end
   end

   wire [BT-1:0] din = {tgt2_w, tgt_w,
                        vin[3], s3_axis_tdata, vin[2], s2_axis_tdata, vin[1], s1_axis_tdata, vin[0], s0_axis_tdata};
   wire [BT-1:0] dout;
   wire rd_en;
   fifo_dc_axi_xpm #(.B(BT), .N(32)) fifo_i (
      .wr_rstn(s_axis_aresetn), .wr_clk(s_axis_aclk), .rd_rstn(m_axis_aresetn), .rd_clk(m_axis_aclk),
      .wr_en(|vin), .din(din), .rd_en(rd_en), .dout(dout), .full(full), .empty(empty));

   // ------------------------------------------------------------------ read side
   (* ASYNC_REG = "TRUE" *) reg m_s1, m_s2;
   reg m_s3;
   reg [FW-1:0] fcnt;            // frame counter 0..FR-1
   reg aligned, late;
   wire mrise = m_s2 & ~m_s3;
   wire [FW-1:0] fnext = (fcnt == FR - 1) ? {FW{1'b0}} : fcnt + 1'b1;
   // at a marker rise fcnt should be at 0 (+-1 read clock for a marker sampled at an edge)
   wire near = (fnext == 0) || (fnext == 1) || (fnext == FR - 1);
   always @(posedge m_axis_aclk) begin
      if (!m_axis_aresetn) begin
         m_s1 <= 0; m_s2 <= 0; m_s3 <= 0; fcnt <= 0; aligned <= 0;
      end else begin
         m_s1 <= marker_w; m_s2 <= m_s1; m_s3 <= m_s2;
         if (mrise && (!aligned || !near)) begin fcnt <= 0; aligned <= 1'b1; end
         else fcnt <= fnext;
      end
   end

   wire [FW-1:0] tgt  = dout[4*BD      +: FW];
   wire [FW-1:0] tgt2 = dout[4*BD + FW +: FW];
   wire in_win = (tgt < tgt2) ? (fcnt >= tgt && fcnt < tgt2) : (fcnt >= tgt || fcnt < tgt2);
   wire due   = (PW <= 1) || !aligned || in_win;
   wire ready_all = (m0_axis_tready | (N < 1)) & (m1_axis_tready | (N < 2)) &
                    (m2_axis_tready | (N < 3)) & (m3_axis_tready | (N < 4));
   wire go    = ~empty & due;
   assign rd_en = go & ready_all;    // as axis_cdcsync_v1: a word leaves when all outputs take it
   always @(posedge m_axis_aclk)
      if (!m_axis_aresetn) late <= 1'b0;
      // (read clock slower than the write clock: two words written on adjacent ticks can share a target;
      // the second leaves one clock later, every time, and is not counted)
      else if (rd_en && aligned && PW > 1 && fcnt != tgt && !(PR < PW && fcnt == ((tgt == FR - 1) ? 0 : tgt + 1))) late <= 1'b1;

   assign m0_axis_tvalid = go & dout[0*BD + B];  assign m0_axis_tdata = dout[0*BD +: B];
   assign m1_axis_tvalid = go & dout[1*BD + B];  assign m1_axis_tdata = dout[1*BD +: B];
   assign m2_axis_tvalid = go & dout[2*BD + B];  assign m2_axis_tdata = dout[2*BD +: B];
   assign m3_axis_tvalid = go & dout[3*BD + B];  assign m3_axis_tdata = dout[3*BD +: B];
   assign late_o = late;
   assign aligned_o = aligned;
endmodule
