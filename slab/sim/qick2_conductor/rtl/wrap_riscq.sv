// RISC-Q core (generated Verilog, module name given by CORE_MOD) on the harness ports.
// iBus: Tilelink get-only, multi-outstanding; always ready, answered one cycle later with
// the request's source id. dBus: cmd stream / rsp flow, single outstanding.
`ifndef RQ_MOD
`define RQ_MOD rq_nopred_mul
`endif
module cond_core (
  input  logic clk, rst,
  output logic i_req, output logic [31:0] i_addr, input logic i_gnt, i_rvalid, input logic [31:0] i_rdata,
  output logic d_req, d_we, output logic [3:0] d_be, output logic [31:0] d_addr, d_wdata,
  input  logic d_gnt, d_rvalid, input logic [31:0] d_rdata
);
  logic [0:0] a_src, d_src;
  logic [2:0] a_opc, a_par; logic [1:0] a_size;
  always_ff @(posedge clk) if (i_req && i_gnt) d_src <= a_src;
  `RQ_MOD core (
    .FetchPlugin_logic_iBus_a_valid(i_req), .FetchPlugin_logic_iBus_a_ready(i_gnt),
    .FetchPlugin_logic_iBus_a_payload_opcode(a_opc), .FetchPlugin_logic_iBus_a_payload_param(a_par),
    .FetchPlugin_logic_iBus_a_payload_source(a_src), .FetchPlugin_logic_iBus_a_payload_address(i_addr),
    .FetchPlugin_logic_iBus_a_payload_size(a_size),
    .FetchPlugin_logic_iBus_d_valid(i_rvalid), .FetchPlugin_logic_iBus_d_ready(),
    .FetchPlugin_logic_iBus_d_payload_opcode(3'd1), .FetchPlugin_logic_iBus_d_payload_param(3'd0),
    .FetchPlugin_logic_iBus_d_payload_source(d_src), .FetchPlugin_logic_iBus_d_payload_size(2'd2),
    .FetchPlugin_logic_iBus_d_payload_denied(1'b0), .FetchPlugin_logic_iBus_d_payload_data(i_rdata),
    .FetchPlugin_logic_iBus_d_payload_corrupt(1'b0),
    .LsuPlugin_logic_dBus_cmd_valid(d_req), .LsuPlugin_logic_dBus_cmd_ready(d_gnt),
    .LsuPlugin_logic_dBus_cmd_payload_write(d_we), .LsuPlugin_logic_dBus_cmd_payload_address(d_addr),
    .LsuPlugin_logic_dBus_cmd_payload_data(d_wdata), .LsuPlugin_logic_dBus_cmd_payload_mask(d_be),
    .LsuPlugin_logic_dBus_rsp_valid(d_rvalid), .LsuPlugin_logic_dBus_rsp_payload_data(d_rdata),
    .clk(clk), .reset(rst));
endmodule
