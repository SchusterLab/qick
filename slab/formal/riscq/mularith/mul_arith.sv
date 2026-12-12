// The multiplier arithmetic of rq_np_zicond_mulreg, combinationally: the partial-product and
// sum expressions copied from the generated Verilog (MulPlugin_logic_mul_*; the pipeline
// registers between them removed), against the 33 x 33 signed product. op1/op2 are the
// 33-bit {sign, rs} operands the core forms (sign = 0 for an unsigned operand).
module mul_arith (input [32:0] op1, input [32:0] op2);
  wire [17:0] a1Lo = {1'b0, op1[16:0]};
  wire [15:0] a1Hi = op1[32:17];
  wire [17:0] a2Lo = {1'b0, op2[16:0]};
  wire [15:0] a2Hi = op2[32:17];
  wire [35:0] ppLL = $signed(a1Lo) * $signed(a2Lo);
  wire [33:0] ppLH = $signed(a1Lo) * $signed(a2Hi);
  wire [33:0] ppHL = $signed(a1Hi) * $signed(a2Lo);
  wire [31:0] ppHH = $signed(a1Hi) * $signed(a2Hi);
  wire [34:0] s17_3 = {ppLH[33], ppLH};
  wire [34:0] s17_4 = {ppHL[33], ppHL};
  wire [34:0] s17_2 = $signed(s17_3) + $signed(s17_4);
  wire [63:0] s17_1 = {{29{s17_2[34]}}, s17_2};
  wire [80:0] s17   = ({17'd0, s17_1} <<< 5'd17);
  wire [63:0] sum17 = s17[63:0];
  wire [63:0] se0   = {{28{ppLL[35]}}, ppLL};
  wire [63:0] se3   = {{32{ppHH[31]}}, ppHH};
  wire [97:0] se2   = ({34'd0, se3} <<< 6'd34);
  wire [63:0] sumEnds = $signed(se0) + $signed(se2[63:0]);
  wire [63:0] product = $signed(sumEnds) + $signed(sum17);
  wire [65:0] ref = $signed(op1) * $signed(op2);
  always @* assert (product == ref[63:0]);
endmodule
