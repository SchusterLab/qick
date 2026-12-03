// QICK II top: system registers and the time base (region 0 of the PS window).
//
// Time base. t_now (48 bits, G clock, the generator clock 599.04 MHz) counts G cycles since
// the last time zero. Software writes CTRL bit 0: the request crosses to G (toggle, two
// flops), t_now is held at 0 for HOLD cycles (and one more if needed, so that it steps to 1
// at an R edge: then every R clock samples an even t_now, and t_now / 2 is the R-clock
// time the readouts use) and then counts 1, 2, ... Every block that follows the time base
// (players, generators, captures, readouts, conductor) sees t_now leave 0 in the same G
// cycle. Before the first request t_now counts from the end of reset (also R-aligned).
// A time zero also clears the sticky flags of the blocks (clr_g).
// t_zero: NZ registered copies of (t_now == 0), updated on the same edge as t_now (one per
// generator, dont_touch, so each generator takes a 1-bit flag instead of a 48-bit compare of
// the shared t_now: generator option TZ_FLAG). Formed from the cause, not from a compare of the
// next value: 1 after reset and a time zero, unchanged while t_now holds, and on a step 1 only
// when t_now wraps (all ones -> 0, after 2^48 G cycles).
//
// Registers (32-bit, byte offsets; AXI clock):
//   0x00 ID        r   0x51325450 ("Q2TP")
//   0x04 VERSION   r   [15:0] description schema version, [31:16] register-map version
//   0x08 CFG_HASH  r   first 4 bytes of sha256 of the normalized configuration (q2cfg.gen.cfg_hash)
//   0x0C UID       r   USR_ACCESS word of the bitstream (the build's UID)
//   0x10 CTRL      w   [0] time zero (write 1); [1] clear the sticky flags (write 1)
//   0x14 STATUS    r   [0] G-domain reset released, [1] R-domain reset released,
//                      [2] UID valid, [3] time-zero request pending
//   0x18 TIME_LO   r   reading it latches t_now (Gray-coded crossing); bits [31:0]
//   0x1C TIME_HI   r   bits [47:32] of the value latched by the last TIME_LO read
//   0x20 FLAGS     r   sticky flags since the last time zero or clear (NF bits: bit k = flag_g[k], the
//                      description says which is which); cleared by CTRL[1]
//   0x24 GCLK_KHZ  r   nominal G clock in kHz (from the configuration)
//   0x28 NTZ       r   number of time zeros taken (G domain, crossed like TIME)
`timescale 1ns/1ps
module q2_sys #(
   parameter logic [31:0] CFG_HASH = 32'h0,
   parameter logic [31:0] VERSION  = 32'h0001_0001,
   parameter logic [31:0] GCLK_KHZ = 32'd599040,
   parameter int          NF       = 1,
   parameter int          HOLD     = 4,
   parameter int          NZ       = 1        // copies of the time-zero flag (t_zero)
)(
   // AXI-Lite (aclk)
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [15:0]   s_awaddr,
   input  wire          s_awvalid,
   output reg           s_awready,
   input  wire [31:0]   s_wdata,
   input  wire [3:0]    s_wstrb,
   input  wire          s_wvalid,
   output reg           s_wready,
   output wire [1:0]    s_bresp,
   output reg           s_bvalid,
   input  wire          s_bready,
   input  wire [15:0]   s_araddr,
   input  wire          s_arvalid,
   output reg           s_arready,
   output reg  [31:0]   s_rdata,
   output wire [1:0]    s_rresp,
   output reg           s_rvalid,
   input  wire          s_rready,
   input  wire [31:0]   uid,
   input  wire          uid_valid,
   input  wire          r_ready,        // R-domain reset released (level, any domain)
   // G domain
   input  wire          gclk,
   input  wire          gresetn,
   input  wire          g_redge,        // G: the coming G edge is an R edge (R = G / 2, same root; q2_core)
   output reg  [47:0]   t_now,
   output wire [NZ-1:0] t_zero,         // t_now == 0, registered beside t_now (copies)
   input  wire [NF-1:0] flag_g,         // sticky sources in G (pulses or levels)
   output wire          clr_g           // one G cycle: clear the sticky flags of the blocks
);
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;

// ------------------------------------------------------------ AXI side
reg tz_tog = 1'b0, clr_tog = 1'b0;
reg [47:0] t_lat;
reg [31:0] ntz_lat;
wire [47:0] t_ax;          // t_now crossed (binary again)
wire [31:0] ntz_ax;
wire        tz_pend;
wire [NF-1:0] flags_ax;
(* ASYNC_REG = "TRUE" *) reg [1:0] rr_s = 2'b00, gr_s = 2'b00;
reg g_ready = 1'b0;

always_ff @(posedge aclk) begin
   rr_s <= {rr_s[0], r_ready};
   gr_s <= {gr_s[0], g_ready};
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         if (s_awaddr[7:0] == 8'h10) begin
            if (s_wdata[0]) tz_tog <= ~tz_tog;
            if (s_wdata[1]) clr_tog <= ~clr_tog;
         end
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h00: s_rdata <= 32'h5132_5450;
            8'h04: s_rdata <= VERSION;
            8'h08: s_rdata <= CFG_HASH;
            8'h0C: s_rdata <= uid;
            8'h14: s_rdata <= {28'd0, tz_pend, uid_valid, rr_s[1], gr_s[1]};
            8'h18: begin s_rdata <= t_ax[31:0]; t_lat <= t_ax; end
            8'h1C: s_rdata <= {16'd0, t_lat[47:32]};
            8'h20: s_rdata <= 32'(flags_ax);
            8'h24: s_rdata <= GCLK_KHZ;
            8'h28: s_rdata <= ntz_ax;
            default: s_rdata <= 32'd0;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ------------------------------------------------------------ G side
(* ASYNC_REG = "TRUE" *) reg [2:0] tz_s = 3'b000, clr_s = 3'b000;
reg [3:0] hold = 4'd0;
reg [31:0] ntz = 32'd0;
reg [NF-1:0] fl = '0;
reg clr_p = 1'b0, tz_p = 1'b0;
reg run = 1'b0;
(* dont_touch = "true" *) reg [NZ-1:0] zero_r = '1;
assign t_zero = zero_r;
assign clr_g = clr_p | tz_p;   // also at time zero
always_ff @(posedge gclk) begin
   tz_s <= {tz_s[1:0], tz_tog};
   clr_s <= {clr_s[1:0], clr_tog};
   clr_p <= clr_s[2] ^ clr_s[1];
   tz_p <= tz_s[2] ^ tz_s[1];
   if (!gresetn) begin
      t_now <= 48'd0; hold <= 4'd0; ntz <= 32'd0; fl <= '0; g_ready <= 1'b0; run <= 1'b0;
      zero_r <= '1;
   end else begin
      g_ready <= 1'b1;
      if (tz_s[2] ^ tz_s[1]) begin
         t_now <= 48'd0; hold <= 4'(HOLD); ntz <= ntz + 1; run <= 1'b0;
         zero_r <= '1;
      end else if (hold != 0) begin
         hold <= hold - 1;
      end else if (run || g_redge) begin
         // the first step (0 -> 1) is taken at an R edge, so every R edge samples an even t_now
         t_now <= t_now + 1; run <= 1'b1;
         zero_r <= {NZ{&t_now}};   // the step lands on 0 only from all ones
      end
      fl <= (clr_p || (tz_s[2] ^ tz_s[1])) ? '0 : (fl | flag_g);   // cleared by CTRL[1] and by time zero
   end
end
// tz_pend: the request has not reached G yet (toggle seen back through two aclk flops)
(* ASYNC_REG = "TRUE" *) reg [1:0] tzb_s = 2'b00;
always_ff @(posedge aclk) tzb_s <= {tzb_s[0], tz_s[2]};
assign tz_pend = tzb_s[1] ^ tz_tog;

// Gray-coded crossings of t_now and ntz (both change by at most 1 per G cycle)
reg  [47:0] t_gray_g;
reg  [31:0] n_gray_g;
always_ff @(posedge gclk) begin
   t_gray_g <= t_now ^ (t_now >> 1);
   n_gray_g <= ntz ^ (ntz >> 1);
end
(* ASYNC_REG = "TRUE" *) reg [47:0] t_gray_a1, t_gray_a2;
(* ASYNC_REG = "TRUE" *) reg [31:0] n_gray_a1, n_gray_a2;
(* ASYNC_REG = "TRUE" *) reg [NF-1:0] fl_a1, fl_a2;
always_ff @(posedge aclk) begin
   t_gray_a1 <= t_gray_g; t_gray_a2 <= t_gray_a1;
   n_gray_a1 <= n_gray_g; n_gray_a2 <= n_gray_a1;
   fl_a1 <= fl; fl_a2 <= fl_a1;
end
function automatic logic [47:0] g2b48(input logic [47:0] g);
   g2b48[47] = g[47];
   for (int i = 46; i >= 0; i--) g2b48[i] = g2b48[i+1] ^ g[i];
endfunction
function automatic logic [31:0] g2b32(input logic [31:0] g);
   g2b32[31] = g[31];
   for (int i = 30; i >= 0; i--) g2b32[i] = g2b32[i+1] ^ g[i];
endfunction
assign t_ax = g2b48(t_gray_a2);
assign ntz_ax = g2b32(n_gray_a2);
assign flags_ax = fl_a2;
endmodule
