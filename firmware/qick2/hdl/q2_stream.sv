// QICK II sequence streaming: the block q2_core holds with [player] stream = true. One shared reader of
// the PL memory (q2_stream_rd), one ring and unpacker per tone (q2_stream_ch), and the PS registers.
// Clocks: aclk (AXI-Lite, 100 MHz), gclk (G), mclk (the DDR4 controller's user clock).
//
//   0x00 ID      r   0x51325354 ("Q2ST")
//   0x04 INFO    r   [7:0] tones [15:8] ring (KB) [23:16] streams per tone [31:24] version (1)
//   0x08 STATUS  r   [0] the memory is calibrated and out of reset [1] table write on its way (BUSY)
//                    [2] read error since reset (sticky) [3] a word that should be a header is not (any tone,
//                    until its next open)
//   0x0C READY   r   bit k: tone k's open stream can be started (2 KB in its ring, or all of it)
//   0x10 BASE    w   stream address in the memory, KB
//   0x14 LEN     w   stream length, 8-byte words
//   0x18 ADDR    w   [3:0] stream [11:4] tone: writes BASE and LEN to that entry. Wait for BUSY = 0 first (a
//                    write while BUSY is ignored). Not for a stream that is being opened at that moment.
//   0x1C BURSTS  r   1 KB bursts read since reset, modulo 2^32 (Gray-coded across the clocks)
`timescale 1ns/1ps
module q2_stream #(
   parameter int NT = 2
)(
   input  wire              aclk,
   input  wire              aresetn,
   input  wire  [15:0]      s_awaddr,
   input  wire              s_awvalid,
   output logic             s_awready,
   input  wire  [31:0]      s_wdata,
   input  wire  [3:0]       s_wstrb,
   input  wire              s_wvalid,
   output logic             s_wready,
   output wire  [1:0]       s_bresp,
   output logic             s_bvalid,
   input  wire              s_bready,
   input  wire  [15:0]      s_araddr,
   input  wire              s_arvalid,
   output logic             s_arready,
   output logic [31:0]      s_rdata,
   output wire  [1:0]       s_rresp,
   output logic             s_rvalid,
   input  wire              s_rready,
   // the players
   input  wire              gclk,
   input  wire  [NT-1:0]    st_rst,
   input  wire  [NT-1:0]    so_valid,
   input  wire  [NT*4-1:0]  so_idx,
   output wire  [NT-1:0]    sh_we,
   output wire  [NT*40-1:0] sh_dat,
   input  wire  [NT-1:0]    sh_room,
   output wire  [NT-1:0]    sr_we,
   output wire  [NT*62-1:0] sr_dat,
   input  wire  [NT-1:0]    sr_room,
   output wire  [NT-1:0]    st_rdy,
   output wire  [NT-1:0]    st_ferr,
   output wire  [NT*13-1:0] st_lvl,
   // the memory: 1 KB read bursts, one ID, data always taken
   input  wire              mclk,
   input  wire              mresetn,
   input  wire              mcalib,
   output wire  [31:0]      m_araddr,
   output wire              m_arvalid,
   input  wire              m_arready,
   input  wire  [255:0]     m_rdata,
   input  wire  [1:0]       m_rresp,
   input  wire              m_rlast,
   input  wire              m_rvalid
);
localparam int CW = (NT > 1) ? $clog2(NT) : 1;
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;

// ---- memory clock: reset, table write, reader
logic mrst = 1'b1, mok = 1'b0;
always_ff @(posedge mclk) begin mok <= mresetn && mcalib;  mrst <= !mok; end

logic        t_tog = 1'b0;                         // aclk: BASE, LEN, ADDR are held until acknowledged
logic [21:0] t_base;  logic [28:0] t_len;  logic [CW+3:0] t_addr;
logic [21:0] h_base;  logic [28:0] h_len;
(* ASYNC_REG = "TRUE" *) logic [1:0] mt_s = '0, at_s = '0;
logic        mt_q = 1'b0, mt_we = 1'b0;
logic [21:0] mt_base;  logic [28:0] mt_len;  logic [CW+3:0] mt_addr;
always_ff @(posedge mclk) begin
   mt_s <= {mt_s[0], t_tog};  mt_we <= 1'b0;
   if (mt_s[1] != mt_q) begin mt_q <= mt_s[1];  mt_we <= 1'b1;  mt_base <= t_base;  mt_len <= t_len;  mt_addr <= t_addr; end
end

wire [NT-1:0] c_oseq, c_seq, c_eos, c_we;  wire [NT*4-1:0] c_oidx;  wire [NT*6-1:0] c_rdb, c_start;
wire [NT*13-1:0] c_vis;  wire [8:0] c_waddr;  wire [255:0] c_wdata;  wire rerr;
q2_stream_rd #(.N(NT), .RBW(4), .OUT(4)) rd (.clk(mclk), .rst(mrst), .t_we(mt_we), .t_addr(mt_addr), .t_base(mt_base), .t_len(mt_len),
   .c_oseq(c_oseq), .c_oidx(c_oidx), .c_rdb(c_rdb), .c_seq(c_seq), .c_start(c_start), .c_vis(c_vis), .c_eos(c_eos),
   .c_we(c_we), .c_waddr(c_waddr), .c_wdata(c_wdata), .araddr(m_araddr), .arvalid(m_arvalid), .arready(m_arready),
   .rdata(m_rdata), .rresp(m_rresp), .rlast(m_rlast), .rvalid(m_rvalid), .rerr(rerr));

logic [31:0] nb = '0, nb_g = '0;                   // bursts, binary and Gray
always_ff @(posedge mclk) begin
   if (m_rvalid && m_rlast) nb <= nb + 1'b1;
   nb_g <= nb ^ (nb >> 1);
end

// ---- per tone
generate for (genvar k = 0; k < NT; k++) begin : ch
   // the beats are registered again beside each ring
   logic we_q = 1'b0;  logic [8:0] wa_q;  logic [255:0] wd_q;
   always_ff @(posedge mclk) begin we_q <= c_we[k];  wa_q <= c_waddr;  if (c_we[k]) wd_q <= c_wdata; end
   q2_stream_ch u (.mclk(mclk), .m_we(we_q), .m_waddr(wa_q), .m_wdata(wd_q), .m_oseq(c_oseq[k]), .m_oidx(c_oidx[4*k +: 4]),
      .m_rdb(c_rdb[6*k +: 6]), .m_seq(c_seq[k]), .m_start(c_start[6*k +: 6]), .m_vis(c_vis[13*k +: 13]), .m_eos(c_eos[k]),
      .gclk(gclk), .grst(st_rst[k]), .so_valid(so_valid[k]), .so_idx(so_idx[4*k +: 4]),
      .sh_we(sh_we[k]), .sh_dat(sh_dat[40*k +: 40]), .sh_room(sh_room[k]), .sr_we(sr_we[k]), .sr_dat(sr_dat[62*k +: 62]), .sr_room(sr_room[k]),
      .w_valid(), .w_data(), .w_ready(1'b0), .rdy(st_rdy[k]), .ferr(st_ferr[k]), .lvl(st_lvl[13*k +: 13]));
end endgenerate

// ---- AXI-Lite clock: registers; single bits and the Gray count through two flip-flops
(* ASYNC_REG = "TRUE" *) logic [NT-1:0] rdy_a0, rdy_a1, fer_a0, fer_a1;
(* ASYNC_REG = "TRUE" *) logic [31:0] nb_a0, nb_a1;
(* ASYNC_REG = "TRUE" *) logic ok_a0, ok_a1, er_a0, er_a1;
logic [31:0] nb_a;
wire busy = at_s[1] != t_tog;
always_ff @(posedge aclk) begin
   rdy_a0 <= st_rdy;  rdy_a1 <= rdy_a0;  fer_a0 <= st_ferr;  fer_a1 <= fer_a0;
   nb_a0 <= nb_g;  nb_a1 <= nb_a0;  ok_a0 <= mok;  ok_a1 <= ok_a0;  er_a0 <= rerr;  er_a1 <= er_a0;
   at_s <= {at_s[0], mt_q};
   for (int i = 0; i < 32; i++) nb_a[i] <= ^(nb_a1 >> i);
   s_awready <= 1'b0;  s_wready <= 1'b0;  s_arready <= 1'b0;
   if (s_awvalid && s_wvalid && !s_bvalid && !s_awready) begin
      s_awready <= 1'b1;  s_wready <= 1'b1;  s_bvalid <= 1'b1;
      case (s_awaddr[7:0])
         8'h10: h_base <= s_wdata[21:0];
         8'h14: h_len <= s_wdata[28:0];
         8'h18: if (!busy && s_wdata[11:4] < 8'(NT)) begin
            t_base <= h_base;  t_len <= h_len;  t_addr <= s_wdata[CW+3:0];  t_tog <= ~t_tog;
         end
         default: ;
      endcase
   end
   if (s_bvalid && s_bready) s_bvalid <= 1'b0;
   if (s_arvalid && !s_arready && !s_rvalid) begin
      s_arready <= 1'b1;  s_rvalid <= 1'b1;
      case (s_araddr[7:0])
         8'h00: s_rdata <= 32'h51325354;
         8'h04: s_rdata <= {8'd1, 8'd16, 8'd16, 8'(NT)};
         8'h08: s_rdata <= {28'd0, |fer_a1, er_a1, busy, ok_a1};
         8'h0C: s_rdata <= 32'(rdy_a1);
         8'h1C: s_rdata <= nb_a;
         default: s_rdata <= 32'd0;
      endcase
   end
   if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   if (!aresetn) begin s_awready <= 1'b0;  s_wready <= 1'b0;  s_bvalid <= 1'b0;  s_arready <= 1'b0;  s_rvalid <= 1'b0; end
end
endmodule
