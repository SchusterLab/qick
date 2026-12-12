// Reproduction: illegal instructions that trap but also have side effects
// (RISC-Q rq_np_zicond_mulreg as generated for the conductor, no RVFI plugin).
// Program at 0x80000000 (word index):
//   0 lui  x2, 0x80000 ; 1 addi x2, x2, 0x40 ; 2 csrw mtvec, x2      (handler at word 16)
//   3 addi x1, x0, 5   ; 4 addi x8, x0, 0x300
//   5 ILLEGAL (+insn=<hex>)
//   6 sw x1, 0x200(x0)    marker: the word did not trap
//   9 sw x1, 0x180(x0)    marker: the word jumped to pc+16
//  16 sw x1, 0x100(x0)    marker: trap handler (reports x1)
// Every store the core puts on the data bus is printed, and a fetch at a misaligned address.
// Not only for illegal words: +insn=0060006f (jal x0,+6) shows the missing misaligned-target trap.
`timescale 1ns/1ps
module tb;
  reg clk = 0, reset = 1;
  always #1 clk = ~clk;
  reg [31:0] mem [0:63];
  reg [31:0] ILLEGAL;
  integer i;
  initial begin
    if (!$value$plusargs("insn=%h", ILLEGAL)) ILLEGAL = 32'h8ff070b3;
    for (i = 0; i < 64; i = i + 1) mem[i] = 32'h00000013; // nop
    mem[0] = 32'h80000137; // lui  x2,0x80000
    mem[1] = 32'h04010113; // addi x2,x2,64
    mem[2] = 32'h30511073; // csrw mtvec,x2
    mem[3] = 32'h00500093; // addi x1,x0,5
    mem[4] = 32'h30000413; // addi x8,x0,0x300
    mem[5] = ILLEGAL;
    mem[6] = 32'h20102023; // sw x1,0x200(x0)
    mem[7] = 32'h0000006f; // j .
    mem[9] = 32'h18102023; // sw x1,0x180(x0)
    mem[10] = 32'h0000006f; // j .
    mem[16] = 32'h10102023; // sw x1,0x100(x0)
    mem[17] = 32'h0000006f; // j .
  end
  wire a_valid; wire [0:0] a_source; wire [31:0] a_addr;
  reg d_valid = 0; reg [0:0] d_source; reg [31:0] d_data;
  always @(posedge clk) begin   // iBus: answer each Get on the next clock
    d_valid <= a_valid && !reset; d_source <= a_source; d_data <= mem[a_addr[7:2]];
    if (a_valid && !reset && a_addr[1:0] != 0) begin
      $display("insn %08x: fetch request at misaligned address %08x (no trap)", ILLEGAL, a_addr); $finish;
    end
    if (a_valid && !reset && a_addr[31:8] != 24'h800000) begin
      $display("insn %08x: fetch from %08x, outside the program (the handler was skipped)", ILLEGAL, a_addr); $finish;
    end
  end
  wire c_valid, c_write; wire [31:0] c_addr, c_data; wire [3:0] c_mask;
  reg r_valid = 0;
  always @(posedge clk) begin   // dBus: answer on the next clock
    r_valid <= c_valid && !reset;
    if (c_valid && !reset && !r_valid) begin
      if (!c_write) $display("insn %08x: load  addr=%08x", ILLEGAL, c_addr);
      else case (c_addr)
        32'h100: begin $display("insn %08x: trapped; x1 at the handler = %0d", ILLEGAL, c_data); $finish; end
        32'h180: begin $display("insn %08x: jumped to pc+16 (x1 = %0d)", ILLEGAL, c_data); $finish; end
        32'h200: begin $display("insn %08x: no trap; x1 = %0d", ILLEGAL, c_data); $finish; end
        default: $display("insn %08x: store addr=%08x mask=%b data=%08x", ILLEGAL, c_addr, c_mask, c_data);
      endcase
    end
  end
  rq_np_zicond_mulreg dut (
    .FetchPlugin_logic_iBus_a_valid(a_valid), .FetchPlugin_logic_iBus_a_ready(1'b1),
    .FetchPlugin_logic_iBus_a_payload_opcode(), .FetchPlugin_logic_iBus_a_payload_param(),
    .FetchPlugin_logic_iBus_a_payload_source(a_source), .FetchPlugin_logic_iBus_a_payload_address(a_addr),
    .FetchPlugin_logic_iBus_a_payload_size(),
    .FetchPlugin_logic_iBus_d_valid(d_valid), .FetchPlugin_logic_iBus_d_ready(),
    .FetchPlugin_logic_iBus_d_payload_opcode(3'd1), .FetchPlugin_logic_iBus_d_payload_param(3'd0),
    .FetchPlugin_logic_iBus_d_payload_source(d_source), .FetchPlugin_logic_iBus_d_payload_size(2'd2),
    .FetchPlugin_logic_iBus_d_payload_denied(1'b0), .FetchPlugin_logic_iBus_d_payload_data(d_data),
    .FetchPlugin_logic_iBus_d_payload_corrupt(1'b0),
    .LsuPlugin_logic_dBus_cmd_valid(c_valid), .LsuPlugin_logic_dBus_cmd_ready(1'b1),
    .LsuPlugin_logic_dBus_cmd_payload_write(c_write), .LsuPlugin_logic_dBus_cmd_payload_address(c_addr),
    .LsuPlugin_logic_dBus_cmd_payload_data(c_data), .LsuPlugin_logic_dBus_cmd_payload_mask(c_mask),
    .LsuPlugin_logic_dBus_rsp_valid(r_valid), .LsuPlugin_logic_dBus_rsp_payload_data(32'd0),
    .clk(clk), .reset(reset));
  initial begin #5 reset = 0; #400 $display("insn %08x: timeout", ILLEGAL); $finish; end
endmodule
