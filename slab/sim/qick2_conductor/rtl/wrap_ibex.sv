// Ibex (lowRISC) on the harness ports. Its native bus is the same request/grant/rvalid
// protocol as the harness. Configuration from defines:
//   IBEX_MAXPERF: single-cycle multiplier, branch target ALU, writeback stage
//   (Ibex's "maxperf"); otherwise "small" with the FPGA register file (fast multiplier,
//   two-stage pipeline). Compressed decoding cannot be removed in Ibex (Zca is the
//   minimum); the programs here contain no compressed instructions.
module cond_core (
  input  logic clk, rst,
  output logic i_req, output logic [31:0] i_addr, input logic i_gnt, i_rvalid, input logic [31:0] i_rdata,
  output logic d_req, d_we, output logic [3:0] d_be, output logic [31:0] d_addr, d_wdata,
  input  logic d_gnt, d_rvalid, input logic [31:0] d_rdata
);
  import ibex_pkg::*;
`ifdef IBEX_MAXPERF
  localparam rv32m_e M = RV32MSingleCycle; localparam bit BTA = 1'b1, WB = 1'b1;
`else
  localparam rv32m_e M = RV32MFast;        localparam bit BTA = 1'b0, WB = 1'b0;
`endif
`ifdef IBEX_RF_FF
  localparam regfile_e RF = RegFileFF;
`else
  localparam regfile_e RF = RegFileFPGA;
`endif
`ifdef IBEX_ZBB
  localparam rv32b_e B = RV32BBalanced;
`else
  localparam rv32b_e B = RV32BNone;
`endif
  ibex_top #(
    .RV32M(M), .RV32B(B), .RV32ZC(RV32Zca), .RegFile(RF), .BranchTargetALU(BTA),
    .WritebackStage(WB), .ICache(1'b0), .BranchPredictor(1'b0), .PMPEnable(1'b0),
    .MHPMCounterNum(0), .DbgTriggerEn(1'b0), .SecureIbex(1'b0)
  ) core (
    .clk_i(clk), .rst_ni(~rst), .test_en_i(1'b0), .ram_cfg_icache_tag_i('0), .ram_cfg_icache_tag_o(),
    .ram_cfg_icache_data_i('0), .ram_cfg_icache_data_o(),
    .cheriot_enable_i(IbexMuBiOff), .cheriot_enable_shadow_i(IbexMuBiOff), .cheriot_enable_cmp_i(IbexMuBiOff),
    .hart_id_i(32'd0), .boot_addr_i(32'h8000_0000), .trvk_heap_base_addr_i(32'd0),
    .instr_req_o(i_req), .instr_gnt_i(i_gnt), .instr_rvalid_i(i_rvalid), .instr_addr_o(i_addr),
    .instr_rdata_i(i_rdata), .instr_rdata_intg_i(7'd0), .instr_err_i(1'b0),
    .data_req_o(d_req), .data_gnt_i(d_gnt), .data_rvalid_i(d_rvalid), .data_we_o(d_we), .data_be_o(d_be),
    .data_addr_o(d_addr), .data_wdata_o(d_wdata), .data_wdata_intg_o(), .data_tag_o(),
    .data_rdata_i(d_rdata), .data_rdata_intg_i(7'd0), .data_tag_i('0), .data_err_i(1'b0),
    .trvk_revbm_req_o(), .trvk_revbm_gnt_i(1'b0), .trvk_revbm_rvalid_i(1'b0), .trvk_revbm_addr_o(),
    .trvk_revbm_rdata_i(32'd0), .trvk_revbm_rdata_intg_i(7'd0), .trvk_revbm_err_i(1'b0),
    .irq_software_i(1'b0), .irq_timer_i(1'b0), .irq_external_i(1'b0), .irq_fast_i(15'd0), .irq_nm_i(1'b0),
    .scramble_key_valid_i(1'b0), .scramble_key_i('0), .scramble_nonce_i('0), .scramble_req_o(),
    .debug_req_i(1'b0), .crash_dump_o(), .double_fault_seen_o(),
    .fetch_enable_i(IbexMuBiOn), .mcounteren_writable_i(IbexMuBiOff),
    .alert_minor_o(), .alert_major_internal_o(), .alert_major_bus_o(), .core_sleep_o(),
    .scan_rst_ni(1'b1), .lockstep_cmp_en_o()
  );
endmodule
