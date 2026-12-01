// Out-of-context synthesis top: one candidate core (cond_core) on the harness memory
// and register block. The QICK II side is registered at the ports, so the timing is
// the core and its memories, not the I/O.
module cond_top (
  input  logic        clk, rst_in,
  input  logic        res_set_in,
  input  logic [15:0] res_bits_in,
  output logic        cmd_valid_q, mark_valid_q, done_q,
  output logic [31:0] cmd_word_q, cmd_time_q
);
  logic rst, res_set; logic [15:0] res_bits;
  always_ff @(posedge clk) begin rst <= rst_in; res_set <= res_set_in; res_bits <= res_bits_in; end
  logic i_req, i_gnt, i_rvalid, d_req, d_we, d_gnt, d_rvalid;
  logic [31:0] i_addr, i_rdata, d_addr, d_wdata, d_rdata;
  logic [3:0] d_be;
  logic res_valid, cmd_valid, mark_valid, done;
  logic [31:0] cmd_word, cmd_time, mark_word, time_now;
  cond_core core (.*);
  cond_sys #(.AW(14)) sys (.*, .mode(32'd0));
  always_ff @(posedge clk) begin
    cmd_valid_q <= cmd_valid; mark_valid_q <= mark_valid; done_q <= done;
    cmd_word_q <= cmd_word; cmd_time_q <= cmd_time;
  end
endmodule
