// QICK II top, [clocks] tile_sync: G and R from the clock chip, and SYSREF for the RF converters
// (slab/notes/qick2-phase.md section 5.1).
//
//   PL_CLK 122.88 MHz -> q2_sysref_div (/4 at an edge of SYSREF) -> 30.72 MHz -> MMCM x N
//   VCO = 30.72 N MHz; /2 = G, /4 = R, /N = C (30.72 MHz again), each through a plain buffer.
//
// N has to be a multiple of 4: then G and R make a whole number of cycles (N/2, N/4) in a cycle of
// 30.72 MHz, and the MMCM has only one way to lock to it. With another N it has 2 or 4, and the
// phase against SYSREF would be drawn anew at each lock.
//
// SYSREF goes from PL_CLK to C (16 ns to spare on both sides, see q2_sysref_div), and from C to G and
// to R, which are synchronous to C and timed as such: always the same G and R cycle.
//
// The G and R buffers are in the top (u_bufg_g, u_bufg_r); C's is here, in the same delay group.
//
// Resets, in aclk. A request (rst_req, one cycle), a load or an AXI reset hold the divider and the
// MMCM reset for 128 cycles; the divider then waits for SYSREF, the MMCM for the divider. When the
// MMCM has been locked for 128 cycles, clk_ok lets the G and R domains run. blk_rstn resets the AXI
// side of every block that talks to G or R during the request and during those last 128 cycles, in
// which G and R run and their side is in reset too: both ends of every handshake start from zero.
// While the MMCM waits for its clock blk_rstn is high, so that a register access never hangs.
`timescale 1ns/1ps
module q2_clktree #(
   parameter int N = 36
)(
   input  wire        pl_clk_p,
   input  wire        pl_clk_n,
   input  wire        pl_sysref_p,
   input  wire        pl_sysref_n,
   input  wire        aclk,
   input  wire        aresetn,
   input  wire        rst_req,
   output reg         clk_ok   = 1'b0,
   output reg         blk_rstn = 1'b0,
   output wire [15:0] status,           // q2_clkregs STATUS
   output wire        g_src,            // MMCM outputs, to the buffers
   output wire        r_src,
   input  wire        gclk,             // the same after them
   input  wire        rclk,
   output wire        user_sysref_dac,  // in G
   output wire        user_sysref_adc   // in R
);
generate if (N % 4 != 0) begin : g_bad
   $error("q2_clktree: N has to be a multiple of 4");
end endgenerate

// ------------------------------------------------------------ PL_CLK, SYSREF, divider
wire pl_clk_i, pl_clk, sysref_i, clk_div, c_src, clk_c, fb_o, fb_i, locked;
wire sysref_q, aligned, mmcm_rst, alive, slip;
reg  tree_rst = 1'b1;
IBUFDS u_ib_clk (.I(pl_clk_p), .IB(pl_clk_n), .O(pl_clk_i));
IBUFDS u_ib_sys (.I(pl_sysref_p), .IB(pl_sysref_n), .O(sysref_i));
BUFGCE u_bufg_pl (.I(pl_clk_i), .CE(1'b1), .O(pl_clk));
q2_sysref_div u_div (.clk(pl_clk), .arst(tree_rst), .sysref(sysref_i), .clk_div(clk_div), .sysref_q(sysref_q),
   .aligned(aligned), .mmcm_rst(mmcm_rst), .alive(alive), .slip(slip));

// ------------------------------------------------------------ MMCM
MMCME4_BASE #(
   .BANDWIDTH("HIGH"), .CLKIN1_PERIOD(32.552), .DIVCLK_DIVIDE(1), .CLKFBOUT_MULT_F(1.0 * N),
   .CLKOUT0_DIVIDE_F(2.0), .CLKOUT1_DIVIDE(4), .CLKOUT2_DIVIDE(N)
) u_mmcm (
   .CLKIN1(clk_div), .CLKFBIN(fb_i), .RST(mmcm_rst), .PWRDWN(1'b0), .CLKFBOUT(fb_o), .CLKFBOUTB(), .LOCKED(locked),
   .CLKOUT0(g_src), .CLKOUT0B(), .CLKOUT1(r_src), .CLKOUT1B(), .CLKOUT2(c_src), .CLKOUT2B(), .CLKOUT3(), .CLKOUT3B(),
   .CLKOUT4(), .CLKOUT5(), .CLKOUT6()
);
BUFGCE u_bufg_fb (.I(fb_o), .CE(1'b1), .O(fb_i));
BUFGCE u_bufg_c (.I(c_src), .CE(1'b1), .O(clk_c));

// ------------------------------------------------------------ SYSREF for the converters
reg sref_c = 1'b0;
reg [1:0] sref_g = 2'b00, sref_r = 2'b00;
always_ff @(posedge clk_c) sref_c <= sysref_q;
always_ff @(posedge gclk) sref_g <= {sref_g[0], sref_c};
always_ff @(posedge rclk) sref_r <= {sref_r[0], sref_c};
assign user_sysref_dac = sref_g[1];
assign user_sysref_adc = sref_r[1];

// ------------------------------------------------------------ PL_CLK present (counter seen from aclk)
reg [4:0] pdiv = '0;
always_ff @(posedge pl_clk) pdiv <= pdiv + 1'b1;

// ------------------------------------------------------------ aclk: resets and status
(* ASYNC_REG = "TRUE" *) reg [1:0] lk_s = '0, al_s = '0, av_s = '0, sl_s = '0;
(* ASYNC_REG = "TRUE" *) reg [2:0] pd_s = '0;
reg [6:0] rcnt = '1, okc = '0, page = '1;
reg [7:0] nlock = '0;
reg       lost = 1'b0;
wire      lk = lk_s[1];
wire      full = okc == '1;
always_ff @(posedge aclk) begin
   lk_s <= {lk_s[0], locked};  al_s <= {al_s[0], aligned};  av_s <= {av_s[0], alive};  sl_s <= {sl_s[0], slip};
   pd_s <= {pd_s[1:0], pdiv[4]};
   page <= (pd_s[2] != pd_s[1]) ? '0 : (page == '1 ? page : page + 1'b1);
   if (!aresetn || rst_req) rcnt <= '1; else if (rcnt != '0) rcnt <= rcnt - 1'b1;
   tree_rst <= rcnt != '0;
   if (tree_rst || !lk) okc <= '0; else if (!full) okc <= okc + 1'b1;
   clk_ok   <= aresetn && full && lk && !tree_rst;
   blk_rstn <= aresetn && !tree_rst && !(lk && !full);
   if (tree_rst) lost <= 1'b0;
   else if (clk_ok && !lk) lost <= 1'b1;
   if (full && lk && !tree_rst && !clk_ok) nlock <= nlock + 1'b1;
end
assign status = {nlock, 1'b0, lost, sl_s[1], page != '1, av_s[1], al_s[1], clk_ok, lk};
endmodule
