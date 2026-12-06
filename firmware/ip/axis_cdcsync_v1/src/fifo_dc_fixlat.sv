//------------------------------------------------------------------------------
// File:        fifo_dc_fixlat.sv
// Description: Dual-clock FIFO (first word falls through) whose latency does
//              not depend on the FIFO pointer value.
//
// In a Gray-pointer dual-clock FIFO the read side learns of a write when the
// synchronised write pointer changes.  Successive writes toggle different
// pointer bits (bit 0 on every other write, bit 1 on every fourth, ...), and
// every bit has its own route and its own synchroniser.  When the two clocks
// are locked to each other (tProc timing clock and generator clock), a write
// edge that falls between the arrival times of two pointer bits makes the
// words that toggle one bit come out one read clock later than the words that
// toggle the other: the time of a pulse then depends on how many words went
// through the FIFO before it.
//
// Here the time at which a word becomes visible to the read side is set by a
// single wire (wtgl, which toggles on every write) through a single
// synchroniser, the same path for every word.  The Gray pointer still crosses,
// one register stage ahead of the toggle, but only says how many words there
// are: it bounds the visible pointer, and it recovers words whose toggles the
// read clock could not see (two writes inside one read clock period cancel).
// Such words are released CATCHUP+1 read clocks later.
//
// When the read clock is slower than the write clock (the readout
// configuration crossing, 430.08 -> 307.2 MHz), two writes on adjacent write
// clocks would toggle twice inside one read period and cancel, and both words
// would go to the catch-up path at a time that depends on the clock phase.
// TGL_GAP sets the minimum number of write clocks between two toggles: words
// written closer together are announced TGL_GAP write clocks apart, a fixed
// delay set by the write times alone.  Choose TGL_GAP * T_wr > T_rd (1 for a
// faster read clock, 2 for 430.08 -> 307.2 MHz) and CATCHUP > TGL_GAP * T_wr /
// T_rd + 1.
//
// Timing constraints: with the two clocks declared asynchronous nothing bounds
// the routes of wtgl and wgray to the read side.  Their skew must stay below
// one read clock period, or words go to the catch-up path (a late pointer
// bit) and the latency depends on the pointer value again.  Constrain it with
// set_bus_skew on {wgray, wtgl} -> {wgray_r1, wtgl_r1} (set_bus_skew is kept
// under set_clock_groups -asynchronous; set_max_delay -datapath_only is not).
//
// Requirements: N a power of two, N >= 4; 1 <= TGL_GAP <= 256.  The route
// delays of wtgl and of the wgray bits must differ by less than one read clock
// period (see the constraint above).  Both resets must be asserted together.
//------------------------------------------------------------------------------

module fifo_dc_fixlat
   #(
      // Data width.
      parameter B = 16,

      // Fifo depth (power of two, at least 4).
      parameter N = 16,

      // Read clocks without a toggle after which words that are in the
      // pointer but were not announced by a toggle are released.
      parameter CATCHUP = 3,

      // Minimum write clocks between two toggles (see above).
      parameter TGL_GAP = 1
   ) (
      input  wire          wr_rstn,
      input  wire          wr_clk,

      input  wire          rd_rstn,
      input  wire          rd_clk,

      // Write I/F.
      input  wire          wr_en,
      input  wire [B-1:0]  din,

      // Read I/F.
      input  wire          rd_en,
      output wire [B-1:0]  dout,

      // Flags.
      output wire          full,
      output wire          empty
   );

localparam AW = $clog2(N);

function automatic [AW:0] bin2gray (input [AW:0] b);
   bin2gray = b ^ (b >> 1);
endfunction

function automatic [AW:0] gray2bin (input [AW:0] g);
   integer i;
   begin
      gray2bin[AW] = g[AW];
      for (i = AW-1; i >= 0; i = i - 1)
         gray2bin[i] = gray2bin[i+1] ^ g[i];
   end
endfunction

/**************/
/* Write side */
/**************/
(* ram_style = "distributed" *) reg [B-1:0] mem [0:N-1];

reg  [AW:0] wptr;
reg  [AW:0] wgray;
reg         wtgl;
wire [AW:0] wptr_nx = wptr + 1'b1;
wire        wr_do   = wr_en & ~full;

// Words written but not yet announced by a toggle, and write clocks until the
// next toggle may happen.  With TGL_GAP = 1 owed stays 0 and wtgl toggles with
// every write.
reg  [AW:0] owed;
reg  [7:0]  gapc;
wire        tgl_fire = (wr_do | (owed != 0)) & (gapc == 0);

// Read pointer in the write domain.
reg  [AW:0] rgray;
(* ASYNC_REG = "TRUE" *) reg [AW:0] rgray_w1, rgray_w2;

always @(posedge wr_clk) begin
   if (wr_do)
      mem[wptr[AW-1:0]] <= din;

   if (~wr_rstn) begin
      wptr     <= 0;
      wgray    <= 0;
      wtgl     <= 0;
      owed     <= 0;
      gapc     <= 0;
      rgray_w1 <= 0;
      rgray_w2 <= 0;
   end
   else begin
      rgray_w1 <= rgray;
      rgray_w2 <= rgray_w1;
      if (wr_do) begin
         wptr  <= wptr_nx;
         wgray <= bin2gray(wptr_nx);
      end
      // One toggle per word, at most one every TGL_GAP write clocks.
      owed <= owed + wr_do - tgl_fire;
      if (tgl_fire) begin
         wtgl <= ~wtgl;
         gapc <= TGL_GAP - 1;
      end
      else if (gapc != 0)
         gapc <= gapc - 1'b1;
   end
end

assign full = (wgray == {~rgray_w2[AW:AW-1], rgray_w2[AW-2:0]});

/************/
/* Crossing */
/************/
// Named so that a testbench can put a delay on each wire.
wire [AW:0] wgray_cdc = wgray;
wire        wtgl_cdc  = wtgl;

/*************/
/* Read side */
/*************/
(* ASYNC_REG = "TRUE" *) reg [AW:0] wgray_r1, wgray_r2;
reg  [AW:0] wbin_r;                    // write pointer, 3 read clocks after the write
(* ASYNC_REG = "TRUE" *) reg wtgl_r1, wtgl_r2;
reg         wtgl_r3, wtgl_r4, wtgl_r5; // toggle seen at r4 != r5, 4 read clocks after the write
wire        tgl_edge = wtgl_r4 ^ wtgl_r5;

reg  [AW:0] wvis;                      // words below this pointer may be read
reg  [AW:0] rptr;
reg  [$clog2(CATCHUP+1):0] idle;
wire        more = (wvis != wbin_r);

reg  [B-1:0] dout_r;
reg          vld;
wire         load = (rptr != wvis) & (~vld | rd_en);
wire [AW:0]  rptr_nx = rptr + 1'b1;

always @(posedge rd_clk) begin
   if (~rd_rstn) begin
      wgray_r1 <= 0;
      wgray_r2 <= 0;
      wbin_r   <= 0;
      wtgl_r1  <= 0;
      wtgl_r2  <= 0;
      wtgl_r3  <= 0;
      wtgl_r4  <= 0;
      wtgl_r5  <= 0;
      wvis     <= 0;
      idle     <= 0;
      rptr     <= 0;
      rgray    <= 0;
      vld      <= 0;
   end
   else begin
      wgray_r1 <= wgray_cdc;
      wgray_r2 <= wgray_r1;
      wbin_r   <= gray2bin(wgray_r2);

      wtgl_r1  <= wtgl_cdc;
      wtgl_r2  <= wtgl_r1;
      wtgl_r3  <= wtgl_r2;
      wtgl_r4  <= wtgl_r3;
      wtgl_r5  <= wtgl_r4;

      // Visible pointer: one word per toggle, never beyond the pointer.
      if (tgl_edge) begin
         idle <= 0;
         if (more)
            wvis <= wvis + 1'b1;
      end
      else if (more) begin
         if (idle == CATCHUP) begin
            idle <= 0;
            wvis <= wbin_r;
         end
         else
            idle <= idle + 1'b1;
      end
      else
         idle <= 0;

      // Output register.
      if (load) begin
         rptr  <= rptr_nx;
         rgray <= bin2gray(rptr_nx);
         vld   <= 1'b1;
      end
      else if (rd_en)
         vld   <= 1'b0;
   end

   if (load)
      dout_r <= mem[rptr[AW-1:0]];
end

assign dout  = dout_r;
assign empty = ~vld;

endmodule
