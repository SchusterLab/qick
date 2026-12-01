// Copy of slab/sim/qick2_conductor/rtl/q2_helper.sv (lab/qick2-conductor), used by q2_cond.
// QICK II conductor helper registers: result-bit decoding in hardware and stalling waits,
// for any core with a plain request/grant/response bus (the harness's OBI-like port: a
// request is accepted when req && gnt; its response comes with rvalid; one outstanding).
// The waits stall the core through the bus: a stalling read answers only when its
// condition holds, a stalling write is not granted until it holds.
//
// Registers (byte offsets, 32-bit words):
//   0x00 BITS        R  {valid, 15'b0, bits}        at once
//   0x04 W_BITS      R  bits                         stalls until valid
//   0x08 MASK        RW bit mask applied by the decoders below (write it before the result
//                       arrives: the decoders run on the arriving bits)
//   0x0C W_PEXT      R  bits under MASK gathered to the low end (pext)        stalls
//   0x10 W_DECODE    R  {maj, par, 1'b0, pop[4:0], 8'b0, pext[15:0]}         stalls
//                       pop = popcount(bits & MASK), par = parity, maj = pop > popcount(MASK)/2
//   0x14 W_LUT       R  LUT[pext[LW-1:0]]            stalls
//   0x18 LUT_ADDR    W  LUT write address
//   0x1C LUT_DATA    W  LUT[addr] = data; addr += 1
//   0x20 ACK         W  result consumed: clears valid
//   0x24 WAIT_UNTIL  W  stalls until TIME - data >= 0 (signed difference)
//   0x28 TIME        R  the time counter (input)
// Answers in the clock after the request, or in the clock after its condition starts to
// hold (W_BITS/W_PEXT/W_DECODE: valid; W_LUT: one clock after valid). Answers are
// registered, so the block adds no combinational path back into the core.
module q2_helper #(
  parameter int W  = 8,    // result bits (at most 16)
  parameter int LW = 8     // LUT index bits (2**LW entries of 32 bits)
) (
  input  logic        clk, rst,
  input  logic        req, we,
  input  logic [5:0]  addr,      // byte offset
  input  logic [31:0] wdata,
  output logic        gnt,
  output logic        rvalid,
  output logic [31:0] rdata,
  // result bus side
  input  logic        res_set,   // result bits valid from the next clock
  input  logic [W-1:0] res_bits,
  input  logic        res_clear, // also cleared by an external acknowledge
  input  logic [31:0] time_now
);
  logic         valid;
  logic [W-1:0] bits, mask;
  logic [31:0]  lut [2**LW];
  logic [LW-1:0] lut_a;

  // decoders, registered on result arrival so the answer path is one register
  function automatic logic [W-1:0] pext(input logic [W-1:0] v, input logic [W-1:0] m);
    logic [W-1:0] r; int k;
    r = '0; k = 0;
    for (int i = 0; i < W; i++) if (m[i]) begin r[k] = v[i]; k++; end
    return r;
  endfunction
  function automatic logic [4:0] popc(input logic [W-1:0] v);
    logic [4:0] c; c = '0;
    for (int i = 0; i < W; i++) c += v[i];
    return c;
  endfunction

  // Decoders run on the arriving bits (with the MASK already written), so PEXT and DECODE
  // are ready with the bits themselves; the LUT is read one clock later.
  logic [W-1:0] px;
  logic [4:0]   pc, pm;
  logic [31:0]  dec_w, lut_w;
  logic         lut_ok;
  always_ff @(posedge clk) begin
    if (res_set) begin
      px <= pext(res_bits, mask);
      pc <= popc(res_bits & mask);
      pm <= popc(mask);
    end
    lut_w  <= lut[px[LW-1:0]];
    lut_ok <= valid & ~res_set & ~res_clear;
  end
  assign dec_w = {(pc > (pm >> 1)), ^pc[0], 1'b0, pc, 8'b0, {(16 - W){1'b0}}, px};

  // One outstanding access. A request whose condition already holds is answered in the
  // next clock; otherwise op holds it and it is answered in the clock after the condition
  // starts to hold.
  typedef enum logic [3:0] {NONE, RD_BITS, RD_WBITS, RD_PEXT, RD_DEC, RD_LUT, RD_MASK, RD_TIME,
                            WR_UNTIL, RD_ZERO, WR_ACKED} op_e;
  op_e op, nop;
  logic [31:0] t_until;
  assign gnt = op == NONE;

  function automatic op_e decode(input logic w, input logic [3:0] a);
    if (w) return a == 4'h9 ? WR_UNTIL : WR_ACKED;
    unique case (a)
      4'h0: return RD_BITS;   4'h1: return RD_WBITS; 4'h2: return RD_MASK;
      4'h3: return RD_PEXT;   4'h4: return RD_DEC;   4'h5: return RD_LUT;
      4'ha: return RD_TIME;   default: return RD_ZERO;
    endcase
  endfunction
  // ready: the answer may be given now; value: what it is
  logic        rdy;
  logic [31:0] val;
  logic [31:0] tu;
  always_comb begin
    tu = op == NONE ? wdata : t_until;
    unique case (nop)
      RD_WBITS, RD_PEXT, RD_DEC: rdy = valid;
      RD_LUT:   rdy = lut_ok;
      WR_UNTIL: rdy = $signed(time_now - tu) >= 0;
      default:  rdy = 1'b1;
    endcase
    unique case (nop)
      RD_BITS:  val = {valid, 15'b0, {(16 - W){1'b0}}, bits};
      RD_WBITS: val = {{(32 - W){1'b0}}, bits};
      RD_MASK:  val = {{(32 - W){1'b0}}, mask};
      RD_PEXT:  val = {{(32 - W){1'b0}}, px};
      RD_DEC:   val = dec_w;
      RD_LUT:   val = lut_w;
      RD_TIME:  val = time_now;
      default:  val = '0;
    endcase
  end
  assign nop = op != NONE ? op : (req ? decode(we, addr[5:2]) : NONE);

  always_ff @(posedge clk) begin
    if (rst) begin
      valid <= 1'b0; bits <= '0; mask <= '0; lut_a <= '0; op <= NONE; rvalid <= 1'b0; rdata <= '0;
    end else begin
      rvalid <= 1'b0;
      if (res_set) begin valid <= 1'b1; bits <= res_bits; end
      if (res_clear) valid <= 1'b0;
      if (req && gnt && we) begin
        unique case (addr[5:2])
          4'h2: mask <= wdata[W-1:0];
          4'h6: lut_a <= wdata[LW-1:0];
          4'h7: begin lut[lut_a] <= wdata; lut_a <= lut_a + 1'b1; end
          4'h8: valid <= 1'b0;
          4'h9: t_until <= wdata;
          default: ;
        endcase
      end
      if (nop != NONE) begin
        if (rdy) begin rvalid <= 1'b1; rdata <= val; op <= NONE; end
        else op <= nop;
      end
    end
  end
endmodule
