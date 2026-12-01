// PicoRV32 (YosysHQ) on the harness ports. Its single memory port is split by mem_instr
// into the harness's instruction and data ports; each transfer is issued once and
// completes (mem_ready) with the port's response.
//   PICO_BARREL: barrel shifter (else the two-stage shifter)
//   PICO_2CYC:   TWO_CYCLE_ALU and TWO_CYCLE_COMPARE (shorter paths, more clocks)
// Always: ENABLE_FAST_MUL, ENABLE_DIV (RV32IM), counters on, no IRQ, no compressed.
module cond_core (
  input  logic clk, rst,
  output logic i_req, output logic [31:0] i_addr, input logic i_gnt, i_rvalid, input logic [31:0] i_rdata,
  output logic d_req, d_we, output logic [3:0] d_be, output logic [31:0] d_addr, d_wdata,
  input  logic d_gnt, d_rvalid, input logic [31:0] d_rdata
);
`ifdef PICO_BARREL
  localparam bit BAR = 1'b1;
`else
  localparam bit BAR = 1'b0;
`endif
`ifdef PICO_2CYC
  localparam bit TC = 1'b1;
`else
  localparam bit TC = 1'b0;
`endif
  logic mem_valid, mem_instr, mem_ready; logic [31:0] mem_addr, mem_wdata, mem_rdata; logic [3:0] mem_wstrb;
  logic issued;
  logic go;
  assign go = mem_valid & ~issued;
  assign i_req  = go &  mem_instr;
  assign d_req  = go & ~mem_instr;
  assign i_addr = mem_addr; assign d_addr = mem_addr; assign d_wdata = mem_wdata;
  assign d_we   = |mem_wstrb; assign d_be = d_we ? mem_wstrb : 4'hf;
  assign mem_ready = issued & (mem_instr ? i_rvalid : d_rvalid);
  assign mem_rdata = mem_instr ? i_rdata : d_rdata;
  always_ff @(posedge clk)
    if (rst) issued <= 1'b0;
    else if (mem_ready) issued <= 1'b0;
    else if ((i_req && i_gnt) || (d_req && d_gnt)) issued <= 1'b1;
  picorv32 #(
    .ENABLE_COUNTERS(1), .ENABLE_COUNTERS64(0), .ENABLE_REGS_DUALPORT(1), .TWO_STAGE_SHIFT(~BAR),
    .BARREL_SHIFTER(BAR), .TWO_CYCLE_COMPARE(TC), .TWO_CYCLE_ALU(TC), .COMPRESSED_ISA(0),
    .ENABLE_MUL(0), .ENABLE_FAST_MUL(1), .ENABLE_DIV(1), .ENABLE_IRQ(0),
    .PROGADDR_RESET(32'h8000_0000)
  ) core (
    .clk(clk), .resetn(~rst), .trap(), .mem_valid(mem_valid), .mem_instr(mem_instr), .mem_ready(mem_ready),
    .mem_addr(mem_addr), .mem_wdata(mem_wdata), .mem_wstrb(mem_wstrb), .mem_rdata(mem_rdata),
    .mem_la_read(), .mem_la_write(), .mem_la_addr(), .mem_la_wdata(), .mem_la_wstrb(),
    .pcpi_valid(), .pcpi_insn(), .pcpi_rs1(), .pcpi_rs2(), .pcpi_wr(1'b0), .pcpi_rd(32'd0),
    .pcpi_wait(1'b0), .pcpi_ready(1'b0), .irq(32'd0), .eoi(), .trace_valid(), .trace_data()
  );
endmodule
