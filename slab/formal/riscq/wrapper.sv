// riscv-formal wrapper for RISC-Q, conductor configuration rq_np_zicond_mulreg (no predictors,
// Zmmul with registered multiplier operands, Zicond), generated with RvfiPlugin as
// rq_np_zicond_mulreg_rvfi. SchusterLab fork; same terms as riscv-formal (ISC).
//
// Environment: both memory buses are free inputs constrained only by their protocols.
//  - iBus (TileLink Get, 2 source ids): a_ready free; a response (d_valid) only for a source id
//    with a Get outstanding since an earlier cycle; one response per Get; data free (any
//    instruction word); opcode AccessAckData, not denied, not corrupt.
//  - dBus (single-outstanding cmd/rsp): cmd_ready free; rsp_valid only while a command accepted
//    in an earlier cycle has no response yet; rsp data free.
//  RISCQ_FAIRNESS (liveness only): every wait (a_ready, i-response, cmd_ready, d-response) lasts
//  fewer than RISCQ_FAIR_WAIT clocks (default 2, i.e. at most one wait clock).
//  RISCQ_ASSUME_ALIGNED: the retired stream contains no misaligned load/store address and no
//  taken branch/jump to a target that is not 4-byte aligned (the core neither traps on nor
//  handles these; see README).
//  RISCQ_ASSUME_ALIGNED_MEM / RISCQ_ASSUME_ALIGNED_CF: either half of RISCQ_ASSUME_ALIGNED.
//  RISCQ_ASSUME_NO_ILLEGAL: no illegal instruction retires (see below).
//  Power-up model (setup.sh adds it to the core copy): mtvec and mepc, which have no reset,
//  start with bits [1:0] = 0, the only values their WARL writes can produce; all other
//  registers and the register file start free.
module rvfi_wrapper (
	input         clock,
	input         reset,
	`RVFI_OUTPUTS
);
	// ---- iBus ----
	(* keep *) `rvformal_rand_reg        i_a_ready;
	(* keep *) `rvformal_rand_reg        i_d_valid;
	(* keep *) `rvformal_rand_reg [0:0]  i_d_source;
	(* keep *) `rvformal_rand_reg [31:0] i_d_data;
	(* keep *) wire        i_a_valid;
	(* keep *) wire [2:0]  i_a_opcode;
	(* keep *) wire [2:0]  i_a_param;
	(* keep *) wire [0:0]  i_a_source;
	(* keep *) wire [31:0] i_a_address;
	(* keep *) wire [1:0]  i_a_size;
	(* keep *) wire        i_d_ready;

	// ---- dBus ----
	(* keep *) `rvformal_rand_reg        d_cmd_ready;
	(* keep *) `rvformal_rand_reg        d_rsp_valid;
	(* keep *) `rvformal_rand_reg [31:0] d_rsp_data;
	(* keep *) wire        d_cmd_valid;
	(* keep *) wire        d_cmd_write;
	(* keep *) wire [31:0] d_cmd_address;
	(* keep *) wire [31:0] d_cmd_data;
	(* keep *) wire [3:0]  d_cmd_mask;

	rq_np_zicond_mulreg_rvfi uut (
		.FetchPlugin_logic_iBus_a_valid          (i_a_valid),
		.FetchPlugin_logic_iBus_a_ready          (i_a_ready),
		.FetchPlugin_logic_iBus_a_payload_opcode (i_a_opcode),
		.FetchPlugin_logic_iBus_a_payload_param  (i_a_param),
		.FetchPlugin_logic_iBus_a_payload_source (i_a_source),
		.FetchPlugin_logic_iBus_a_payload_address(i_a_address),
		.FetchPlugin_logic_iBus_a_payload_size   (i_a_size),
		.FetchPlugin_logic_iBus_d_valid          (i_d_valid),
		.FetchPlugin_logic_iBus_d_ready          (i_d_ready),
		.FetchPlugin_logic_iBus_d_payload_opcode (3'd1),   // AccessAckData
		.FetchPlugin_logic_iBus_d_payload_param  (3'd0),
		.FetchPlugin_logic_iBus_d_payload_source (i_d_source),
		.FetchPlugin_logic_iBus_d_payload_size   (2'd2),
		.FetchPlugin_logic_iBus_d_payload_denied (1'b0),
		.FetchPlugin_logic_iBus_d_payload_data   (i_d_data),
		.FetchPlugin_logic_iBus_d_payload_corrupt(1'b0),
		.LsuPlugin_logic_dBus_cmd_valid          (d_cmd_valid),
		.LsuPlugin_logic_dBus_cmd_ready          (d_cmd_ready),
		.LsuPlugin_logic_dBus_cmd_payload_write  (d_cmd_write),
		.LsuPlugin_logic_dBus_cmd_payload_address(d_cmd_address),
		.LsuPlugin_logic_dBus_cmd_payload_data   (d_cmd_data),
		.LsuPlugin_logic_dBus_cmd_payload_mask   (d_cmd_mask),
		.LsuPlugin_logic_dBus_rsp_valid          (d_rsp_valid),
		.LsuPlugin_logic_dBus_rsp_payload_data   (d_rsp_data),
		.RvfiPlugin_logic_rvfi_valid    (rvfi_valid),
		.RvfiPlugin_logic_rvfi_order    (rvfi_order),
		.RvfiPlugin_logic_rvfi_insn     (rvfi_insn),
		.RvfiPlugin_logic_rvfi_trap     (rvfi_trap),
		.RvfiPlugin_logic_rvfi_halt     (rvfi_halt),
		.RvfiPlugin_logic_rvfi_intr     (rvfi_intr),
		.RvfiPlugin_logic_rvfi_mode     (rvfi_mode),
		.RvfiPlugin_logic_rvfi_ixl      (rvfi_ixl),
		.RvfiPlugin_logic_rvfi_rs1_addr (rvfi_rs1_addr),
		.RvfiPlugin_logic_rvfi_rs2_addr (rvfi_rs2_addr),
		.RvfiPlugin_logic_rvfi_rs1_rdata(rvfi_rs1_rdata),
		.RvfiPlugin_logic_rvfi_rs2_rdata(rvfi_rs2_rdata),
		.RvfiPlugin_logic_rvfi_rd_addr  (rvfi_rd_addr),
		.RvfiPlugin_logic_rvfi_rd_wdata (rvfi_rd_wdata),
		.RvfiPlugin_logic_rvfi_pc_rdata (rvfi_pc_rdata),
		.RvfiPlugin_logic_rvfi_pc_wdata (rvfi_pc_wdata),
		.RvfiPlugin_logic_rvfi_mem_addr (rvfi_mem_addr),
		.RvfiPlugin_logic_rvfi_mem_rmask(rvfi_mem_rmask),
		.RvfiPlugin_logic_rvfi_mem_wmask(rvfi_mem_wmask),
		.RvfiPlugin_logic_rvfi_mem_rdata(rvfi_mem_rdata),
		.RvfiPlugin_logic_rvfi_mem_wdata(rvfi_mem_wdata),
		.clk  (clock),
		.reset(reset)
	);

	// ---- iBus protocol: responses only for outstanding Gets (accepted in an earlier cycle) ----
	reg [1:0] i_out = 0;
	wire i_a_fire = i_a_valid && i_a_ready;
	wire i_d_fire = i_d_valid && i_d_ready;
	always @(posedge clock) begin
		if (reset) i_out <= 0;
		else begin
			if (i_d_fire) i_out[i_d_source] <= 1'b0;
			if (i_a_fire) i_out[i_a_source] <= 1'b1;
		end
	end
	always @* if (!reset && i_d_valid) assume (i_out[i_d_source]);

	// ---- dBus protocol: one response per accepted command, at least one cycle later ----
	reg d_pend = 0;
	always @(posedge clock) begin
		if (reset) d_pend <= 0;
		else if (d_rsp_valid) d_pend <= 0;
		else if (d_cmd_valid && d_cmd_ready) d_pend <= 1;
	end
	always @* if (!reset && d_rsp_valid) assume (d_pend);

`ifdef RISCQ_FAIRNESS
`ifndef RISCQ_FAIR_WAIT
`define RISCQ_FAIR_WAIT 2
`endif
	reg [2:0] w_ar = 0, w_cr = 0, w_ir0 = 0, w_ir1 = 0, w_dr = 0;
	always @(posedge clock) begin
		w_ar  <= (i_a_valid && !i_a_ready) ? w_ar + 1 : 0;
		w_cr  <= (d_cmd_valid && !d_cmd_ready) ? w_cr + 1 : 0;
		w_ir0 <= (i_out[0] && !(i_d_valid && i_d_source == 0)) ? w_ir0 + 1 : 0;
		w_ir1 <= (i_out[1] && !(i_d_valid && i_d_source == 1)) ? w_ir1 + 1 : 0;
		w_dr  <= (d_pend && !d_rsp_valid) ? w_dr + 1 : 0;
	end
	always @* begin
		assume (w_ar < `RISCQ_FAIR_WAIT); assume (w_cr < `RISCQ_FAIR_WAIT); assume (w_ir0 < `RISCQ_FAIR_WAIT);
		assume (w_ir1 < `RISCQ_FAIR_WAIT); assume (w_dr < `RISCQ_FAIR_WAIT);
	end
`endif

`ifdef RISCQ_ASSUME_ALIGNED
`define RISCQ_ASSUME_ALIGNED_MEM
`define RISCQ_ASSUME_ALIGNED_CF
`endif
`ifdef RISCQ_ASSUME_ALIGNED_MEM
`define RISCQ_ALIGN_LOGIC
`endif
`ifdef RISCQ_ASSUME_ALIGNED_CF
`define RISCQ_ALIGN_LOGIC
`endif
`ifdef RISCQ_ALIGN_LOGIC
	// Architectural values of the retiring instruction (from its RVFI record).
	wire [6:0]  op  = rvfi_insn[6:0];
	wire [2:0]  f3  = rvfi_insn[14:12];
	wire [31:0] r1  = rvfi_rs1_addr ? rvfi_rs1_rdata : 32'd0;
	wire [31:0] r2  = rvfi_rs2_addr ? rvfi_rs2_rdata : 32'd0;
	wire [31:0] immI = {{20{rvfi_insn[31]}}, rvfi_insn[31:20]};
	wire [31:0] immS = {{20{rvfi_insn[31]}}, rvfi_insn[31:25], rvfi_insn[11:7]};
	wire [31:0] immB = {{19{rvfi_insn[31]}}, rvfi_insn[31], rvfi_insn[7], rvfi_insn[30:25], rvfi_insn[11:8], 1'b0};
	wire [31:0] immJ = {{11{rvfi_insn[31]}}, rvfi_insn[31], rvfi_insn[19:12], rvfi_insn[20], rvfi_insn[30:21], 1'b0};
	wire [31:0] ea   = r1 + ((op == 7'b0100011) ? immS : immI);
	wire misal_mem = (op == 7'b0000011 || op == 7'b0100011) &&
		((f3[1:0] == 2'd1 && ea[0]) || (f3[1:0] == 2'd2 && ea[1:0] != 0));
	reg take;
	always @* begin
		case (f3)
			3'b000: take = r1 == r2;
			3'b001: take = r1 != r2;
			3'b100: take = $signed(r1) <  $signed(r2);
			3'b101: take = $signed(r1) >= $signed(r2);
			3'b110: take = r1 <  r2;
			3'b111: take = r1 >= r2;
			default: take = 0;
		endcase
	end
	wire [31:0] jalr_t = (r1 + immI) & ~32'd1;
	wire misal_cf = (op == 7'b1101111 && immJ[1]) || (op == 7'b1100111 && f3 == 0 && jalr_t[1]) ||
		(op == 7'b1100011 && take && immB[1]);
`ifdef RISCQ_ASSUME_ALIGNED_MEM
	always @* if (!reset && rvfi_valid) assume (!misal_mem);
`endif
`ifdef RISCQ_ASSUME_ALIGNED_CF
	always @* if (!reset && rvfi_valid) assume (!misal_cf);
`endif
`endif

`ifdef RISCQ_ASSUME_NO_ILLEGAL
	// The only trapping words retired are ECALL, EBREAK and the all-zero word. Used to look past
	// the "illegal instruction writes rd" bug (README) to the rest of the checks.
	always @* if (!reset && rvfi_valid && rvfi_trap)
		assume (rvfi_insn == 32'h00000073 || rvfi_insn == 32'h00100073 || rvfi_insn == 32'h0);
`endif
endmodule
