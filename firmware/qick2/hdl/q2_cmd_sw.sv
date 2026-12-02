// QICK II top: player commands from software. The PS stages a 168-bit player command word
// (the format of qick2_player_axi, qick_lib/qick/qick2/player_drv.py builds them) and a
// target tone, then pushes it; the word crosses to G through an asynchronous FIFO and is
// handed to that tone's player command port. Timed commands (startAt, slotAt) carry their
// own time, so the crossing's latency does not move a pulse; untimed ones (start, slot)
// act when they arrive (CNOTICE after it, for a start).
//
// Registers (AXI clock):
//   0x00..0x14 DATA0..DATA5  rw  the word, least significant first (DATA5 bits [7:0] = word[167:160])
//   0x18 TARGET              rw  tone index (0 .. NT-1)
//   0x1C PUSH                w   push {TARGET, DATA}; dropped and LOST set if the FIFO is full
//   0x20 STATUS              r   [0] FIFO full, [1] LOST (sticky; write 1 to STATUS to clear),
//                                [2] FIFO empty (every pushed word has left for its player)
//   0x24 NPUSH               r   words pushed since reset
//   0x28 INFO                r   [7:0] NT, [15:8] FIFO depth log2
//
// In G, the FIFO head goes to player TARGET when that player is ready; a word for a
// target >= NT is discarded (and counted in NBAD, 0x2C, crossed by two flops; for tests).
// A second source (a conductor) merges in front of the players in q2_core, not here.
`timescale 1ns/1ps
module q2_cmd_sw #(
   parameter int NT = 1,
   parameter int DEPTH_LOG2 = 4
)(
   input  wire            aclk,
   input  wire            aresetn,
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
   input  wire            gclk,
   input  wire            gresetn,
   output wire [NT*168-1:0] m_tdata,
   output wire [NT-1:0]   m_tvalid,
   input  wire [NT-1:0]   m_tready
);
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;
localparam int W = 176;   // 168 data + 8 target

reg [31:0] data [0:5];
reg [7:0]  target = 8'd0;
reg        lost = 1'b0;
reg [31:0] npush = 32'd0;
reg        wr_en = 1'b0;
wire       full, empty_w, wr_rst_busy;
wire [W-1:0] dout;
wire         empty, rd_en, rd_rst_busy;
reg  [NT-1:0] o_valid = '0;
reg  [31:0] nbad = 32'd0;
(* ASYNC_REG = "TRUE" *) reg [1:0] em_s = 2'b11;
(* ASYNC_REG = "TRUE" *) reg [31:0] nb_s1, nb_s2;
wire [0:0] o_valid_a;
wire empty_a = em_s[1] && !(|o_valid_a);
(* ASYNC_REG = "TRUE" *) reg [1:0] ov_s = 2'b00;
assign o_valid_a = ov_s[1];
always_ff @(posedge aclk) begin
   em_s <= {em_s[0], empty};
   ov_s <= {ov_s[0], |o_valid};
   nb_s1 <= nbad; nb_s2 <= nb_s1;     // quasi-static (tests only)
end
wire [31:0] nbad_a = nb_s2;
wire [W-1:0] din = {target, data[5][7:0], data[4], data[3], data[2], data[1], data[0]};

always_ff @(posedge aclk) begin
   wr_en <= 1'b0;
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      lost <= 1'b0; npush <= 32'd0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h00, 8'h04, 8'h08, 8'h0C, 8'h10, 8'h14: data[s_awaddr[4:2]] <= s_wdata;
            8'h18: target <= s_wdata[7:0];
            8'h1C: if (full || wr_rst_busy) lost <= 1'b1; else begin wr_en <= 1'b1; npush <= npush + 1; end
            8'h20: if (s_wdata[1]) lost <= 1'b0;
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h00, 8'h04, 8'h08, 8'h0C, 8'h10, 8'h14: s_rdata <= data[s_araddr[4:2]];
            8'h18: s_rdata <= {24'd0, target};
            8'h20: s_rdata <= {29'd0, empty_a, lost, full};
            8'h24: s_rdata <= npush;
            8'h28: s_rdata <= {16'd0, 8'(DEPTH_LOG2), 8'(NT)};
            8'h2C: s_rdata <= nbad_a;
            default: s_rdata <= 32'd0;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end

xpm_fifo_async #(
   .CDC_SYNC_STAGES(2), .DOUT_RESET_VALUE("0"), .ECC_MODE("no_ecc"),
   .FIFO_MEMORY_TYPE("distributed"), .FIFO_READ_LATENCY(0), .FIFO_WRITE_DEPTH(1 << DEPTH_LOG2),
   .FULL_RESET_VALUE(1), .PROG_EMPTY_THRESH(3), .PROG_FULL_THRESH(7), .RD_DATA_COUNT_WIDTH(1),
   .READ_DATA_WIDTH(W), .READ_MODE("fwft"), .RELATED_CLOCKS(0), .SIM_ASSERT_CHK(0),
   .USE_ADV_FEATURES("0000"), .WAKEUP_TIME(0), .WRITE_DATA_WIDTH(W), .WR_DATA_COUNT_WIDTH(1)
) fifo_i (
   .wr_clk(aclk), .rst(~aresetn), .wr_en(wr_en), .din(din), .full(full), .wr_rst_busy(wr_rst_busy),
   .rd_clk(gclk), .rd_en(rd_en), .dout(dout), .empty(empty), .rd_rst_busy(rd_rst_busy),
   .sleep(1'b0), .injectsbiterr(1'b0), .injectdbiterr(1'b0),
   .overflow(), .prog_full(), .wr_data_count(), .almost_full(), .wr_ack(),
   .underflow(), .prog_empty(), .rd_data_count(), .almost_empty(), .data_valid(),
   .sbiterr(), .dbiterr());

// G side: one output register stage per target
wire [7:0] tgt = dout[175:168];
reg  [167:0] o_data;
// The head is read only when every output register is empty (registered terms only: the
// players' ready does not reach the FIFO's read side); a software word every two G at most.
assign rd_en = !empty && !rd_rst_busy && !(|o_valid);
always_ff @(posedge gclk) begin
   if (!gresetn) begin
      o_valid <= '0; nbad <= 32'd0;
   end else begin
      o_valid <= o_valid & ~m_tready;
      if (rd_en) begin
         o_data <= dout[167:0];
         if (tgt < NT) o_valid[tgt] <= 1'b1;
         else nbad <= nbad + 1;
      end
   end
end
genvar k;
generate for (k = 0; k < NT; k = k + 1) begin : G_o
   assign m_tdata[168*k +: 168] = o_data;
   assign m_tvalid[k] = o_valid[k];
end endgenerate

endmodule
