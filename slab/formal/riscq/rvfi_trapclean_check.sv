// Extra check (SchusterLab fork, not part of riscv-formal): an instruction that retires with
// rvfi_trap = 1 changes no register and makes no memory access. riscv-formal's own checks do
// not cover this for arbitrary words (ill covers only insn == 0; reg ignores trapping
// instructions; insn_* only see decodable instructions).
module rvfi_trapclean_check (
	input clock, reset, check,
	`RVFI_INPUTS
);
	wire valid = !reset && rvfi_valid[0];
	always @* begin
		if (!reset) cover(check && valid && rvfi_trap[0]);
		if (!reset && check) begin
			assume(valid);
			assume(rvfi_trap[0]);
			assert(rvfi_rd_addr[4:0] == 0);
			assert(rvfi_mem_wmask[3:0] == 0);
			assert(rvfi_mem_rmask[3:0] == 0);
		end
	end
endmodule
