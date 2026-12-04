// QICK II raw ADC capture in UltraRAM (step 1 of slab/notes/qick2-avgcap.md, section 12.7):
// q2_capture (lab/qick2-top) with the memory in R-clock UltraRAM, a page register so that a
// capture longer than one 64 KB data region can be read, and the memory read moved into the
// R domain (UltraRAM has one clock). Same ports as q2_capture and the same registers at
// 0x00-0x1C, so it replaces it instance for instance; with AW <= 12 and PAGE = 0 the host
// sees exactly q2_capture. Model and bench: slab/sim/qick2_avgcap/raw_model.py,
// tb_raw.sv, check_raw.py.
//
// One ADC input, L samples (16-bit, real) per R clock; on a timed start, LEN + 1 consecutive
// R words are written from word 0 and read back by the host.
//
// Time: the start time is in G cycles (t_now of q2_sys). G and R come from one clock
// (R = G / 2, same buffer root), so t_now is sampled in R directly (a timed, synchronous
// path); the capture starts at the first R clock whose G time is >= START (the G time of an
// R clock: t_now_g as it is at that R edge, the edge that samples the ADC word). The word
// of that clock is word 0; its G time is kept (T0, read-only), and word w has G time
// T0 + 2 w. A START already past when the arm arrives starts at once and sets STATUS[3].
//
// Registers (AXI clock; region "capture regs"):
//   0x00 CTRL     w  [0] arm (write 1): take START and LEN, wait for the start time
//                    [1] disarm / abort (a capture being written stops; done stays 0)
//   0x04 START_LO rw start time, G cycles, [31:0]
//   0x08 START_HI rw [15:0] = start time [47:32]
//   0x0C LEN      rw words to write - 1 (0 .. 2^AW - 1)
//   0x10 STATUS   r  [0] armed (waiting), [1] writing, [2] done (since the last arm),
//                    [3] start was already past when armed (started at once; START late)
//   0x14 INFO     r  [7:0] L, [15:8] AW, [23:16] sample bits (16), [27:24] RL,
//                    [28] UltraRAM, [31:29] version (1; 0 = q2_capture)
//   0x18 T0_LO    r  G time of word 0 (valid with done), [31:0]
//   0x1C T0_HI    r  [15:0]
//   0x20 PAGE     rw [AW-13:0] (L = 8): which 2^(14 - log2(L/2)) words the data region shows
// Memory (region "capture data", 64 KB): word w = PAGE * WPP + w', lane j (sample L*w + j)
// at byte offset 4*(L/2*w' + j/2): two samples per 32-bit word, the lower lane in [15:0].
// WPP (words per page) = 4096 for L = 8. Each data read crosses to R and back: about
// 2 AXI + RL + 5 R clocks plus the synchronisers (est 70 ns at 100 MHz AXI).
`timescale 1ns/1ps
module q2_rawcap #(
   parameter int    L   = 8,        // samples per R clock
   parameter int    AW  = 15,       // log2 words (15: 16 URAM, 32768 R clocks)
   parameter string MEM = "ultra",  // "ultra" or "block"
   parameter int    RL  = 4         // memory read latency, R clocks (>= 2)
)(
   input  wire            aclk,
   input  wire            aresetn,
   // registers
   input  wire [15:0]     s_awaddr,
   input  wire            s_awvalid,
   output reg             s_awready,
   input  wire [31:0]     s_wdata,
   input  wire [3:0]      s_wstrb,
   input  wire            s_wvalid,
   output reg             s_wready,
   output wire [1:0]      s_bresp,
   output reg             s_bvalid,
   input  wire            s_bready,
   input  wire [15:0]     s_araddr,
   input  wire            s_arvalid,
   output reg             s_arready,
   output reg  [31:0]     s_rdata,
   output wire [1:0]      s_rresp,
   output reg             s_rvalid,
   input  wire            s_rready,
   // memory read port (AXI-Lite, read only; writes are answered and ignored)
   input  wire [15:0]     m_awaddr,
   input  wire            m_awvalid,
   output reg             m_awready,
   input  wire [31:0]     m_wdata,
   input  wire [3:0]      m_wstrb,
   input  wire            m_wvalid,
   output reg             m_wready,
   output wire [1:0]      m_bresp,
   output reg             m_bvalid,
   input  wire            m_bready,
   input  wire [15:0]     m_araddr,
   input  wire            m_arvalid,
   output reg             m_arready,
   output reg  [31:0]     m_rdata,
   output wire [1:0]      m_rresp,
   output reg             m_rvalid,
   input  wire            m_rready,
   // R domain
   input  wire            rclk,
   input  wire            rresetn,
   input  wire            gclk,
   input  wire            g_redge,      // G: the coming G edge is an R edge (q2_core)
   input  wire [47:0]     t_now_g,      // G-domain time base (synchronous to rclk)
   input  wire [L*16-1:0] x
);
assign s_bresp = 2'b00; assign s_rresp = 2'b00;
assign m_bresp = 2'b00; assign m_rresp = 2'b00;
localparam int LW = (L > 2) ? $clog2(L/2) : 1;   // 32-bit words per R word: L/2
localparam int OW = 14 - LW;                      // word bits inside one 64 KB page
localparam int PB = (AW > OW) ? AW - OW : 1;      // page bits
localparam int MW = L * 16;
localparam int MEMP = (MEM == "ultra") ? 3 : 2;   // xpm: a number (synthesis rejects a string parameter there)

// ---------------------------------------------------------------- AXI: registers
reg [47:0] start_q = 48'd0;
reg [AW-1:0] len_q = '1;
reg [PB-1:0] page_q = '0;
reg arm_tog = 1'b0, abort_tog = 1'b0;
wire armed_a, writing_a, done_a, late_a;
wire [47:0] t0_a;
always_ff @(posedge aclk) begin
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h00: begin if (s_wdata[0]) arm_tog <= ~arm_tog; if (s_wdata[1]) abort_tog <= ~abort_tog; end
            8'h04: start_q[31:0] <= s_wdata;
            8'h08: start_q[47:32] <= s_wdata[15:0];
            8'h0C: len_q <= s_wdata[AW-1:0];
            8'h20: page_q <= s_wdata[PB-1:0];
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h04: s_rdata <= start_q[31:0];
            8'h08: s_rdata <= {16'd0, start_q[47:32]};
            8'h0C: s_rdata <= 32'(len_q);
            8'h10: s_rdata <= {28'd0, late_a, done_a, writing_a, armed_a};
            8'h14: s_rdata <= {3'd1, (MEM == "ultra") ? 1'b1 : 1'b0, 4'(RL), 8'd16, 8'(AW), 8'(L)};
            8'h18: s_rdata <= t0_a[31:0];
            8'h1C: s_rdata <= {16'd0, t0_a[47:32]};
            8'h20: s_rdata <= 32'((AW > OW) ? page_q : '0);
            default: s_rdata <= 32'd0;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

// ---------------------------------------------------------------- R: arm, start, write
(* ASYNC_REG = "TRUE" *) reg [2:0] arm_s = 3'b000, ab_s = 3'b000;
reg [47:0] t_r, start_r;
reg [AW-1:0] len_r, wa;
reg armed = 1'b0, writing = 1'b0, done = 1'b0, late = 1'b0, first = 1'b0;
reg [47:0] t0;
reg we = 1'b0;
// t_now through two G registers: tg2 = t_now at every R edge while time runs (t_now + 3,
// taken at R edges only and held two G, so the G-to-R step has two G periods: multicycle in
// the constraints, cell names *tg2_reg* as in q2_capture).
(* shreg_extract = "no" *) reg [47:0] tg1 = 48'd0, tg2 = 48'd0;
always_ff @(posedge gclk) begin tg1 <= t_now_g + 48'd3; if (g_redge) tg2 <= tg1; end
reg [MW-1:0] xd;
always_ff @(posedge rclk) begin
   arm_s <= {arm_s[1:0], arm_tog};
   ab_s  <= {ab_s[1:0], abort_tog};
   t_r   <= tg2;
   xd    <= x;
   we    <= 1'b0;
   if (!rresetn) begin
      armed <= 1'b0; writing <= 1'b0; done <= 1'b0; late <= 1'b0;
   end else if (ab_s[2] ^ ab_s[1]) begin
      armed <= 1'b0; writing <= 1'b0;
   end else if (arm_s[2] ^ arm_s[1]) begin
      // START and LEN are quasi-static: written before the arm toggle left the AXI side
      start_r <= (start_q >= 48'd2) ? start_q - 48'd2 : 48'd0; len_r <= len_q; armed <= 1'b1; done <= 1'b0; late <= 1'b0; first <= 1'b1;
   end else begin
      first <= 1'b0;
      if (armed && t_r >= start_r) begin
         armed <= 1'b0; writing <= 1'b1; wa <= '0; we <= 1'b1; t0 <= tg2;
         if (first) late <= 1'b1;
      end else if (writing) begin
         if (wa == len_r) begin writing <= 1'b0; done <= 1'b1; end
         else begin wa <= wa + 1'b1; we <= 1'b1; end
      end
   end
end
// Timing of the start: the decision at R edge E sees t_r = (G time of R clock E) - 2 (t_r is
// one R clock behind tg2), and word 0 is the ADC word sampled at E (xd), whose G time is tg2
// at E (= T0). So the compare is against START - 2: T0 = the first R clock's G time >= START.
// (q2_capture compares against START and so starts one R clock late: T0 is START + 2 or
// START + 3; its T0 is still right. Found by this bench.)
// memory write: at the edge after `we` was decided, xd goes to address wa (as q2_capture).
// status to AXI (levels, two flops; T0 is stable once done is seen)
(* ASYNC_REG = "TRUE" *) reg [3:0] st_a1 = 4'd0, st_a2 = 4'd0;
always_ff @(posedge aclk) begin st_a1 <= {late, done, writing, armed}; st_a2 <= st_a1; end
assign {late_a, done_a, writing_a, armed_a} = st_a2;
assign t0_a = t0;

// ---------------------------------------------------------------- host reads of the memory
// AXI: take the address, toggle a request; R: read the word (RL clocks), keep it, toggle back.
reg            rq_tog = 1'b0;
reg  [AW-1:0]  rq_a = '0;
reg  [LW-1:0]  rsel = '0;
reg            rpend = 1'b0;
wire           rk_r;                           // R: toggles when the word is kept
reg  [MW-1:0]  rres;                           // R: the word, quasi-static when rk is seen
(* ASYNC_REG = "TRUE" *) reg [1:0] rk_s = 2'b00;
always_ff @(posedge aclk) begin
   rk_s <= {rk_s[0], rk_r};
   if (!aresetn) begin
      m_awready <= 1'b0; m_wready <= 1'b0; m_bvalid <= 1'b0; m_arready <= 1'b0; m_rvalid <= 1'b0; rpend <= 1'b0;
   end else begin
      m_awready <= 1'b0; m_wready <= 1'b0; m_arready <= 1'b0;
      if (m_awvalid && m_wvalid && !m_awready && !m_bvalid) begin
         m_awready <= 1'b1; m_wready <= 1'b1; m_bvalid <= 1'b1;
      end
      if (m_bvalid && m_bready) m_bvalid <= 1'b0;
      if (m_arvalid && !m_arready && !m_rvalid && !rpend && rk_s[1] == rq_tog) begin
         m_arready <= 1'b1;
         if (AW > OW) rq_a <= AW'({page_q, m_araddr[2 + LW +: OW]});
         else         rq_a <= m_araddr[2 + LW +: AW];
         rsel <= m_araddr[2 +: LW];
         rq_tog <= ~rq_tog; rpend <= 1'b1;
      end
      if (rpend && rk_s[1] == rq_tog) begin
         m_rdata <= rres[32*rsel +: 32]; m_rvalid <= 1'b1; rpend <= 1'b0;
      end
      if (m_rvalid && m_rready) m_rvalid <= 1'b0;
   end
end
(* ASYNC_REG = "TRUE" *) reg [1:0] rq_s = 2'b00;
reg  [2:0]     rq_d = 3'b000;
reg  [AW-1:0]  rd_addr = '0;
reg  [RL:0]    rp = '0;                        // rp[k]: the address went to the memory k clocks ago
reg            rk_t = 1'b0;
wire [MW-1:0]  rd_word;
always_ff @(posedge rclk) begin
   rq_s <= {rq_s[0], rq_tog};
   rq_d <= {rq_d[1:0], rq_s[1]};
   rp   <= {rp[RL-1:0], 1'b0};
   if (rq_d[2] ^ rq_d[1]) begin                // the address is quasi-static: taken 2 clocks after the sync
      rd_addr <= rq_a; rp[0] <= 1'b1;
   end
   if (rp[RL]) begin rres <= rd_word; rk_t <= ~rk_t; end
end
assign rk_r = rk_t;

// memory: L*16 bits per word, written and read in R
xpm_memory_sdpram #(
   .ADDR_WIDTH_A(AW), .ADDR_WIDTH_B(AW), .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(MW),
   .CASCADE_HEIGHT(0), .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
   .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"), .MEMORY_OPTIMIZATION("true"),
   .MEMORY_PRIMITIVE(MEMP), .MEMORY_SIZE((1 << AW) * MW), .MESSAGE_CONTROL(0),
   .READ_DATA_WIDTH_B(MW), .READ_LATENCY_B(RL), .READ_RESET_VALUE_B("0"),
   .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"), .SIM_ASSERT_CHK(0), .USE_EMBEDDED_CONSTRAINT(0),
   .USE_MEM_INIT(0), .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(MW), .WRITE_MODE_B("read_first")
) mem_i (
   .clka(rclk), .ena(we), .wea(we), .addra(wa), .dina(xd), .injectdbiterra(1'b0), .injectsbiterra(1'b0),
   .clkb(rclk), .enb(1'b1), .addrb(rd_addr), .doutb(rd_word), .regceb(1'b1), .rstb(1'b0),
   .sleep(1'b0), .dbiterrb(), .sbiterrb());
endmodule
