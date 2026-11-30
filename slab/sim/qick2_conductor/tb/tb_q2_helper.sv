// Self-checking bench for q2_helper.sv (xsim or Verilator). Checks every register against
// a reference, the stall behaviour of the waiting reads and WAIT_UNTIL, and the answer
// latency in clocks (request accepted in clock k: answer valid in clock k+1 when the
// condition already holds). Prints "q2_helper: N checks, 0 errors" and PASS or FAIL.
`timescale 1ns/1ps
module tb_q2_helper;
  localparam int W = 8, LW = 8;
  logic clk = 0, rst = 1;
  logic req = 0, we = 0; logic [5:0] addr = 0; logic [31:0] wdata = 0;
  logic gnt, rvalid; logic [31:0] rdata;
  logic res_set = 0, res_clear = 0; logic [W-1:0] res_bits = 0;
  logic [31:0] tnow = 0;
  int cyc = 0, errs = 0, checks = 0;

  q2_helper #(.W(W), .LW(LW)) dut (.clk, .rst, .req, .we, .addr, .wdata, .gnt, .rvalid, .rdata,
    .res_set, .res_bits, .res_clear, .time_now(tnow));

  always #1 clk = ~clk;
  always @(posedge clk) begin cyc <= cyc + 1; tnow <= tnow + 1; end
  initial begin #200000; $display("FAIL: timeout"); $finish; end

  task automatic check(input string what, input logic [31:0] got, input logic [31:0] exp);
    checks++;
    if (got !== exp) begin errs++; $display("ERROR %s: got %h expected %h (clock %0d)", what, got, exp, cyc); end
  endtask

  // One bus access, everything sampled at the falling edge (no races). `cyc` counts rising
  // edges. lat = rising edges from the one that accepts the request to the one that sets
  // rvalid, plus one: 1 means the answer is there in the clock after the request.
  // ans_edge: index of the rising edge that set rvalid.
  int ans_edge;
  task automatic access(input logic w, input logic [5:0] a, input logic [31:0] d,
                        output logic [31:0] q, output int lat);
    int acc;
    @(negedge clk); req = 1; we = w; addr = a; wdata = d;
    while (!gnt) @(negedge clk);
    @(negedge clk); acc = cyc; req = 0;      // accepted at rising edge number acc
    while (!rvalid) @(negedge clk);
    ans_edge = cyc; lat = cyc - acc + 1; q = rdata;
  endtask

  // the result arrives: res_set high for one clock, bits valid from the next
  task automatic arrive(input logic [W-1:0] v);
    @(negedge clk); res_set = 1; res_bits = v; @(negedge clk); res_set = 0;
  endtask

  function automatic logic [W-1:0] ref_pext(logic [W-1:0] v, logic [W-1:0] m);
    logic [W-1:0] r = 0; int k = 0;
    for (int i = 0; i < W; i++) if (m[i]) begin r[k] = v[i]; k++; end
    return r;
  endfunction
  function automatic int ref_pop(logic [W-1:0] v);
    int c = 0; for (int i = 0; i < W; i++) c += v[i]; return c;
  endfunction

  logic [31:0] q; int lat;
  logic [31:0] lut [256];
  initial begin
    repeat (3) @(negedge clk); rst = 0;
    // LUT load
    access(1, 6'h18, 0, q, lat);
    for (int i = 0; i < 256; i++) begin lut[i] = $urandom; access(1, 6'h1C, lut[i], q, lat); end
    // nothing valid: BITS reads {0, bits}
    access(0, 6'h00, 0, q, lat); check("BITS empty", q[31], 0); check("BITS latency", lat, 1);
    // random results with random masks, the result already valid when read
    for (int t = 0; t < 200; t++) begin
      logic [W-1:0] m, v;
      logic [31:0] dec;
      m = $urandom; v = $urandom;
      access(1, 6'h08, m, q, lat);
      arrive(v);
      access(0, 6'h00, 0, q, lat); check("BITS", q, {1'b1, 15'b0, 8'b0, v}); check("BITS lat", lat, 1);
      access(0, 6'h04, 0, q, lat); check("W_BITS", q, v); check("W_BITS lat", lat, 1);
      access(0, 6'h0C, 0, q, lat); check("W_PEXT", q, ref_pext(v, m)); check("W_PEXT lat", lat, 1);
      dec = {ref_pop(v & m) > ref_pop(m) / 2 ? 1'b1 : 1'b0, 1'(ref_pop(v & m) & 1), 1'b0,
             5'(ref_pop(v & m)), 8'b0, 8'b0, ref_pext(v, m)};
      access(0, 6'h10, 0, q, lat); check("W_DECODE", q, dec); check("W_DECODE lat", lat, 1);
      access(0, 6'h14, 0, q, lat); check("W_LUT", q, lut[ref_pext(v, m)]); check("W_LUT lat", lat, 1);
      access(1, 6'h20, 0, q, lat);
      access(0, 6'h00, 0, q, lat); check("ACK clears valid", q[31], 0);
    end
    // stalling reads issued before the result: answered at the rising edge after the one
    // that sets valid (W_LUT one more)
    for (int k = 0; k < 4; k++) begin
      logic [5:0] a;
      int cv;
      a = k == 0 ? 6'h04 : k == 1 ? 6'h0C : k == 2 ? 6'h10 : 6'h14;
      access(1, 6'h08, 8'h0f, q, lat);
      fork
        begin repeat (7) @(negedge clk); res_set = 1; res_bits = 8'h5a; @(negedge clk); cv = cyc; res_set = 0; end
        begin access(0, a, 0, q, lat); end
      join
      check($sformatf("stall %h: answer edge - valid edge", a), ans_edge - cv, k == 3 ? 2 : 1);
      check($sformatf("stall %h: value", a), q,
            k == 0 ? 32'h5a : k == 1 ? 32'ha : k == 2 ? {3'b0, 5'd2, 8'b0, 16'h000a} : lut[8'h0a]);
      access(1, 6'h20, 0, q, lat);
    end
    // WAIT_UNTIL: past time answers at once; a future time answers when TIME reaches it
    access(0, 6'h28, 0, q, lat);
    begin
      logic [31:0] t0;
      t0 = q;
      access(1, 6'h24, t0 - 5, q, lat); check("UNTIL past lat", lat, 1);
      access(1, 6'h24, t0 + 40, q, lat);
      access(0, 6'h28, 0, q, lat);
      check("UNTIL future: TIME after", (q >= t0 + 40) && (q <= t0 + 43), 1);
    end
    $display("q2_helper: %0d checks, %0d errors", checks, errs);
    if (errs == 0) $display("PASS"); else $display("FAIL");
    $finish;
  end
endmodule
