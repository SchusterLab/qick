// QICK II conductor measurement harness: memory and register block shared by every
// candidate core. Each core sits behind a thin wrapper that speaks the two simple
// request/grant/response ports below (OBI-like: a request is accepted in a cycle with
// req && gnt; its response comes with rvalid exactly one cycle later, except a read of
// RES_WAIT, which answers one cycle after the result is valid).
//
// Memory map
//   0x8000_0000  RAM, 2**AW bytes, instruction and data, one-cycle synchronous read
//                (block RAM), read-first, byte-write enables.
//   0x1000_0000  register block standing in for the QICK II interface:
//     0x00 RES_POLL  R  {valid, 15'b0, bits[15:0]}: result bits, returns at once
//     0x04 RES_WAIT  R  bits[15:0]: holds the response until the result is valid
//     0x08 TIME      R  free-running time counter (clocks since reset)
//     0x0C CMD_T     W  time for the next command
//     0x10 CMD       W  command word; issues {CMD_T, word} on cmd_valid
//     0x14 RES_ACK   W  clears result valid (the result has been consumed)
//     0x18 MARK      W  marker for the bench (no effect on the hardware)
//                    R  the `mode` input (the bench's run options; 0 in hardware)
//     0x1C DONE      W  end of program (bench)
//   0x1000_0100  q2_helper (decoders and stalling waits on the same result; RES_ACK
//                above also clears its valid)
//
// REQ_REG (define COND_REQ_REG): the data request is registered before anything decodes
// it, and the data grant is a register (one access outstanding). Nothing then follows a
// core's address adder but a flip-flop, at the price of one more clock per load or
// store (responses two clocks after the request).
// RSP_REG (define COND_RSP_REG): the read data and its valid are registered once more
// after the memory/register mux (block RAM clock-to-out then feeds only a flip-flop);
// one more clock per load or store.
module cond_sys #(
  parameter int AW = 14,            // RAM bytes = 2**AW
  parameter string INIT = "",       // $readmemh image, one 32-bit word per line
`ifdef COND_REQ_REG
  parameter bit REQ_REG = 1'b1,
`else
  parameter bit REQ_REG = 1'b0,
`endif
`ifdef COND_RSP_REG
  parameter bit RSP_REG = 1'b1
`else
  parameter bit RSP_REG = 1'b0
`endif
) (
  input  logic        clk,
  input  logic        rst,
  // instruction port (read only)
  input  logic        i_req,
  input  logic [31:0] i_addr,
  output logic        i_gnt,
  output logic        i_rvalid,
  output logic [31:0] i_rdata,
  // data port
  input  logic        d_req,
  input  logic        d_we,
  input  logic [3:0]  d_be,
  input  logic [31:0] d_addr,
  input  logic [31:0] d_wdata,
  output logic        d_gnt,
  output logic        d_rvalid,
  output logic [31:0] d_rdata,
  // QICK II side
  input  logic        res_set,      // pulse: result bits valid from now
  input  logic [15:0] res_bits,
  input  logic [31:0] mode,
  output logic        res_valid,
  output logic        cmd_valid,    // one clock per command write
  output logic [31:0] cmd_word,
  output logic [31:0] cmd_time,
  output logic        mark_valid,
  output logic [31:0] mark_word,
  output logic        done,
  output logic [31:0] time_now
);
  localparam int WORDS = 2 ** (AW - 2);
  (* ram_style = "block" *) logic [31:0] ram [WORDS];
  initial if (INIT != "") $readmemh(INIT, ram);

  // ---------------- instruction port: always granted, one-cycle read
  assign i_gnt = 1'b1;
  logic [AW-3:0] i_idx;
  assign i_idx = i_addr[AW-1:2];
  always_ff @(posedge clk) begin
    i_rdata  <= ram[i_idx];
    i_rvalid <= rst ? 1'b0 : i_req;
  end

  // ---------------- data port
  // r_*: the request as the memory and registers see it (the port itself, or registered)
  logic        r_req, r_we, r_gnt;
  logic [3:0]  r_be;
  logic [31:0] r_addr, r_wdata;
  generate if (REQ_REG) begin : g_rr
    logic busy;
    always_ff @(posedge clk) begin
      if (rst) begin busy <= 1'b0; r_req <= 1'b0; end
      else begin
        r_req <= d_req & d_gnt;
        if (d_req && d_gnt) busy <= 1'b1;
        else if (d_rvalid) busy <= 1'b0;
      end
      if (d_req && d_gnt) begin r_we <= d_we; r_be <= d_be; r_addr <= d_addr; r_wdata <= d_wdata; end
    end
    assign d_gnt = ~busy | d_rvalid;     // registers only
  end else begin : g_direct
    assign r_req = d_req; assign r_we = d_we; assign r_be = d_be;
    assign r_addr = d_addr; assign r_wdata = d_wdata;
    assign d_gnt = r_gnt;
  end endgenerate

  logic is_ram, is_io;
  assign is_ram = r_addr[31:28] == 4'h8;
  assign is_io  = r_addr[31:28] == 4'h1;

  logic        res_v;
  logic [15:0] res_b;
  logic        wait_pend;       // a RES_WAIT read is outstanding
  logic        io_rv;           // registered I/O read response
  logic [31:0] io_rd;
  logic        ram_rv;
  logic [31:0] ram_rd;
  logic [31:0] tcount, cmd_t;

  // helper block at 0x1000_0100
  logic is_hlp;
  assign is_hlp = is_io & r_addr[8];
  logic h_gnt, h_rvalid, h_pend; logic [31:0] h_rdata;
  logic ack_w;
  assign ack_w = r_req & r_gnt & is_io & ~r_addr[8] & r_we & (r_addr[4:2] == 3'd5);
  q2_helper hlp (
    .clk, .rst, .req(r_req & is_hlp & ~wait_pend & ~h_pend), .we(r_we), .addr(r_addr[5:0]),
    .wdata(r_wdata), .gnt(h_gnt), .rvalid(h_rvalid), .rdata(h_rdata),
    .res_set, .res_bits(res_bits[7:0]), .res_clear(ack_w), .time_now(tcount));
  // h_pend: a helper access is outstanding (the bus is single-outstanding for every core)
  always_ff @(posedge clk)
    if (rst) h_pend <= 1'b0;
    else if (h_rvalid) h_pend <= 1'b0;
    else if (r_req && is_hlp && h_gnt && !wait_pend && !h_pend) h_pend <= 1'b1;

  // While a stalling read is outstanding no new request is granted.
  assign r_gnt = ~wait_pend & ~h_pend & (~is_hlp | h_gnt);
  logic acc;
  assign acc = r_req & r_gnt & ~is_hlp;

  logic [AW-3:0] d_idx;
  assign d_idx = r_addr[AW-1:2];
  always_ff @(posedge clk) begin
    if (acc && is_ram && r_we) begin
      for (int b = 0; b < 4; b++) if (r_be[b]) ram[d_idx][8*b +: 8] <= r_wdata[8*b +: 8];
    end
    ram_rd <= ram[d_idx];
  end

  always_ff @(posedge clk) begin
    if (rst) begin
      res_v <= 1'b0; res_b <= '0; wait_pend <= 1'b0; io_rv <= 1'b0; ram_rv <= 1'b0;
      tcount <= '0; cmd_t <= '0; cmd_valid <= 1'b0; mark_valid <= 1'b0; done <= 1'b0;
      io_rd <= '0; cmd_word <= '0; cmd_time <= '0; mark_word <= '0;
    end else begin
      tcount     <= tcount + 1;
      cmd_valid  <= 1'b0;
      mark_valid <= 1'b0;
      io_rv      <= 1'b0;
      ram_rv     <= acc & is_ram;
      if (res_set) begin res_v <= 1'b1; res_b <= res_bits; end
      // outstanding RES_WAIT: answer one cycle after the result is valid
      if (wait_pend && res_v) begin
        wait_pend <= 1'b0; io_rv <= 1'b1; io_rd <= {16'b0, res_b};
      end
      if (acc && is_io) begin
        if (!r_we) begin
          unique case (r_addr[4:2])
            3'd0: begin io_rv <= 1'b1; io_rd <= {res_v, 15'b0, res_b}; end
            3'd1: if (res_v) begin io_rv <= 1'b1; io_rd <= {16'b0, res_b}; end
                  else wait_pend <= 1'b1;
            3'd2: begin io_rv <= 1'b1; io_rd <= tcount; end
            3'd6: begin io_rv <= 1'b1; io_rd <= mode; end
            default: begin io_rv <= 1'b1; io_rd <= '0; end
          endcase
        end else begin
          io_rv <= 1'b1;   // write acknowledge
          unique case (r_addr[4:2])
            3'd3: cmd_t <= r_wdata;
            3'd4: begin cmd_valid <= 1'b1; cmd_word <= r_wdata; cmd_time <= cmd_t; end
            3'd5: res_v <= 1'b0;
            3'd6: begin mark_valid <= 1'b1; mark_word <= r_wdata; end
            3'd7: done <= 1'b1;
            default: ;
          endcase
        end
      end
      // an access outside RAM and I/O still answers (reads zero)
      if (acc && !is_ram && !is_io) begin io_rv <= 1'b1; io_rd <= '0; end
    end
  end

  logic        m_rvalid;
  logic [31:0] m_rdata;
  assign m_rvalid = ram_rv | io_rv | h_rvalid;
  assign m_rdata  = ram_rv ? ram_rd : h_rvalid ? h_rdata : io_rd;
  generate if (RSP_REG) begin : g_rsp
    logic        q_rvalid;
    logic [31:0] q_rdata;
    always_ff @(posedge clk) begin
      q_rvalid <= rst ? 1'b0 : m_rvalid;
      q_rdata  <= m_rdata;
    end
    assign d_rvalid = q_rvalid;
    assign d_rdata  = q_rdata;
  end else begin : g_rsp_direct
    assign d_rvalid = m_rvalid;
    assign d_rdata  = m_rdata;
  end endgenerate
  assign res_valid = res_v;
  assign time_now  = tcount;
endmodule
