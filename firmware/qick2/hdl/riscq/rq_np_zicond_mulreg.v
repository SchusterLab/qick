// rq_np_zicond_mulreg: a RISC-Q core (RISC-V, written in SpinalHDL), generated Verilog.
// Upstream: https://github.com/Wu-Quantum-Application-System-Group/RISC-Q
// Configuration: no branch predictors, multiplier operands registered (lab patch 0002),
// Zicond (lab patch 0003), generated with lab patch 0004 (conductor generator); the patches
// are in slab/conductor/riscq-patches/ and the choice in slab/notes/qick2-conductor-cores.md.
// RISC-Q commit 243d814. Generated code, unmodified below this header.
//
// MIT License
//
// Copyright (c) 2026 RISC-Q contributors
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.
// Generator : SpinalHDL v1.15.0    git head : 243d814dc2bdb323dbca891f6c6a263d18ab853f
// Component : rq_np_zicond_mulreg
// Git hash  : 243d814dc2bdb323dbca891f6c6a263d18ab853f

`timescale 1ns/1ps

module rq_np_zicond_mulreg (
  output wire          FetchPlugin_logic_iBus_a_valid,
  input  wire          FetchPlugin_logic_iBus_a_ready,
  output wire [2:0]    FetchPlugin_logic_iBus_a_payload_opcode,
  output wire [2:0]    FetchPlugin_logic_iBus_a_payload_param,
  output wire [0:0]    FetchPlugin_logic_iBus_a_payload_source,
  output wire [31:0]   FetchPlugin_logic_iBus_a_payload_address,
  output wire [1:0]    FetchPlugin_logic_iBus_a_payload_size,
  input  wire          FetchPlugin_logic_iBus_d_valid,
  output wire          FetchPlugin_logic_iBus_d_ready,
  input  wire [2:0]    FetchPlugin_logic_iBus_d_payload_opcode,
  input  wire [2:0]    FetchPlugin_logic_iBus_d_payload_param,
  input  wire [0:0]    FetchPlugin_logic_iBus_d_payload_source,
  input  wire [1:0]    FetchPlugin_logic_iBus_d_payload_size,
  input  wire          FetchPlugin_logic_iBus_d_payload_denied,
  input  wire [31:0]   FetchPlugin_logic_iBus_d_payload_data,
  input  wire          FetchPlugin_logic_iBus_d_payload_corrupt,
  output wire          LsuPlugin_logic_dBus_cmd_valid,
  input  wire          LsuPlugin_logic_dBus_cmd_ready,
  output wire          LsuPlugin_logic_dBus_cmd_payload_write,
  output wire [31:0]   LsuPlugin_logic_dBus_cmd_payload_address,
  output wire [31:0]   LsuPlugin_logic_dBus_cmd_payload_data,
  output wire [3:0]    LsuPlugin_logic_dBus_cmd_payload_mask,
  input  wire          LsuPlugin_logic_dBus_rsp_valid,
  input  wire [31:0]   LsuPlugin_logic_dBus_rsp_payload_data,
  input  wire          clk,
  input  wire          reset
);
  localparam AluSel_ADD = 3'd0;
  localparam AluSel_SHIFT = 3'd1;
  localparam AluSel_SLT = 3'd2;
  localparam AluSel_XOR_1 = 3'd3;
  localparam AluSel_OR_1 = 3'd4;
  localparam AluSel_AND_1 = 3'd5;
  localparam Src1Sel_RF = 2'd0;
  localparam Src1Sel_ZERO = 2'd1;
  localparam Src1Sel_PC = 2'd2;
  localparam ImmType_NONE = 3'd0;
  localparam ImmType_I = 3'd1;
  localparam ImmType_S = 3'd2;
  localparam ImmType_B = 3'd3;
  localparam ImmType_U = 3'd4;
  localparam ImmType_J = 3'd5;
  localparam A_PUT_FULL_DATA = 3'd0;
  localparam A_PUT_PARTIAL_DATA = 3'd1;
  localparam A_GET = 3'd4;
  localparam A_ACQUIRE_BLOCK = 3'd6;
  localparam A_ACQUIRE_PERM = 3'd7;
  localparam D_ACCESS_ACK = 3'd0;
  localparam D_ACCESS_ACK_DATA = 3'd1;
  localparam D_GRANT = 3'd4;
  localparam D_GRANT_DATA = 3'd5;
  localparam D_RELEASE_ACK = 3'd6;

  wire       [31:0]   RegFilePlugin_logic_regs_spinal_port0;
  wire       [31:0]   RegFilePlugin_logic_regs_spinal_port1;
  wire       [31:0]   _zz_PcPlugin_logic_fetcher_predictedNext;
  reg                 _zz_FetchPlugin_logic_fork_full;
  reg                 _zz_FetchPlugin_logic_join_ready;
  reg        [31:0]   _zz_pipeline_ctrl1_down_Fetch_WORD;
  wire       [31:0]   _zz_SrcPlugin_logic_src_addSub;
  wire       [31:0]   _zz_SrcPlugin_logic_src_addSub_1;
  wire       [31:0]   _zz_IntAluPlugin_logic_alu_sltResult;
  wire       [0:0]    _zz_IntAluPlugin_logic_alu_sltResult_1;
  wire       [4:0]    _zz_IntAluPlugin_logic_alu_shamt;
  wire       [31:0]   _zz_IntAluPlugin_logic_alu_shiftLeft;
  wire       [31:0]   _zz_IntAluPlugin_logic_alu_shiftRightL;
  wire       [31:0]   _zz_IntAluPlugin_logic_alu_shiftResult;
  wire       [31:0]   _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET;
  wire       [31:0]   _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET_1;
  wire       [31:0]   _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET_2;
  wire       [3:0]    _zz_LsuPlugin_logic_dBus_cmd_payload_mask;
  wire       [31:0]   _zz_LsuPlugin_logic_lsu_loaded;
  wire       [7:0]    _zz_LsuPlugin_logic_lsu_loaded_1;
  wire       [31:0]   _zz_LsuPlugin_logic_lsu_loaded_2;
  wire       [15:0]   _zz_LsuPlugin_logic_lsu_loaded_3;
  wire       [31:0]   _zz_CsrPlugin_logic_csr_zimm;
  wire       [4:0]    _zz_CsrPlugin_logic_csr_zimm_1;
  wire       [31:0]   _zz_CsrPlugin_logic_mcause;
  wire       [80:0]   _zz_MulPlugin_logic_mul_sum17;
  wire       [63:0]   _zz_MulPlugin_logic_mul_sum17_1;
  wire       [34:0]   _zz_MulPlugin_logic_mul_sum17_2;
  wire       [34:0]   _zz_MulPlugin_logic_mul_sum17_3;
  wire       [34:0]   _zz_MulPlugin_logic_mul_sum17_4;
  wire       [63:0]   _zz_MulPlugin_logic_mul_sumEnds;
  wire       [63:0]   _zz_MulPlugin_logic_mul_sumEnds_1;
  wire       [97:0]   _zz_MulPlugin_logic_mul_sumEnds_2;
  wire       [63:0]   _zz_MulPlugin_logic_mul_sumEnds_3;
  wire       [31:0]   _zz_BitExtPlugin_logic_ex_one;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_1;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_2;
  wire                _zz_pipeline_ctrl2_down_Decode_LEGAL_3;
  wire       [0:0]    _zz_pipeline_ctrl2_down_Decode_LEGAL_4;
  wire       [14:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_5;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_6;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_7;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_8;
  wire                _zz_pipeline_ctrl2_down_Decode_LEGAL_9;
  wire       [0:0]    _zz_pipeline_ctrl2_down_Decode_LEGAL_10;
  wire       [8:0]    _zz_pipeline_ctrl2_down_Decode_LEGAL_11;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_12;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_13;
  wire       [31:0]   _zz_pipeline_ctrl2_down_Decode_LEGAL_14;
  wire                _zz_pipeline_ctrl2_down_Decode_LEGAL_15;
  wire       [0:0]    _zz_pipeline_ctrl2_down_Decode_LEGAL_16;
  wire       [2:0]    _zz_pipeline_ctrl2_down_Decode_LEGAL_17;
  wire       [31:0]   _zz_DecoderPlugin_logic_decoder_imm;
  wire       [11:0]   _zz_DecoderPlugin_logic_decoder_imm_1;
  wire       [31:0]   _zz_DecoderPlugin_logic_decoder_imm_2;
  wire       [11:0]   _zz_DecoderPlugin_logic_decoder_imm_3;
  wire       [31:0]   _zz_DecoderPlugin_logic_decoder_imm_4;
  wire       [12:0]   _zz_DecoderPlugin_logic_decoder_imm_5;
  wire       [31:0]   _zz_DecoderPlugin_logic_decoder_imm_6;
  wire       [31:0]   _zz_DecoderPlugin_logic_decoder_imm_7;
  wire       [20:0]   _zz_DecoderPlugin_logic_decoder_imm_8;
  wire       [0:0]    _zz_pipeline_ctrl2_down_SrcPlugin_SRC2_RS2;
  wire       [0:0]    _zz_pipeline_ctrl2_down_SrcPlugin_SRC2_RS2_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_2;
  wire       [0:0]    _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_3;
  wire       [0:0]    _zz_pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED;
  wire       [0:0]    _zz_pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED_1;
  wire       [31:0]   _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2;
  wire       [31:0]   _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_1;
  wire       [31:0]   _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_2;
  wire       [31:0]   _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_3;
  wire       [0:0]    _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_4;
  wire       [0:0]    _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_5;
  wire       [0:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT;
  wire       [0:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH;
  wire       [0:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD_2;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH_2;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_JAL;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_JAL_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_JALR;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_JALR_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_2;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_3;
  wire       [0:0]    _zz_pipeline_ctrl2_down_LsuPlugin_IS_LOAD;
  wire       [0:0]    _zz_pipeline_ctrl2_down_LsuPlugin_IS_LOAD_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_LsuPlugin_IS_STORE;
  wire       [0:0]    _zz_pipeline_ctrl2_down_LsuPlugin_IS_STORE_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_CSR;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_CSR_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_ECALL;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_ECALL_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_EBREAK;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_EBREAK_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_MRET;
  wire       [0:0]    _zz_pipeline_ctrl2_down_CsrPlugin_IS_MRET_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_MulPlugin_SEL_MUL;
  wire       [0:0]    _zz_pipeline_ctrl2_down_MulPlugin_SEL_MUL_1;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT;
  wire       [0:0]    _zz_pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT_1;
  wire       [31:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM;
  wire       [11:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_1;
  wire       [31:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_2;
  wire       [11:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_3;
  wire       [31:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_4;
  wire       [12:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_5;
  wire       [31:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_6;
  wire       [31:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_7;
  wire       [20:0]   _zz__zz_pipeline_ctrl3_down_Decode_IMM_8;
  wire                pipeline_ctrl5_down_isValid;
  wire                pipeline_ctrl0_up_isCancel;
  wire                pipeline_ctrl0_up_isReady;
  wire                pipeline_skid1_down_isReady;
  wire                pipeline_ctrl5_down_isReady;
  wire                pipeline_ctrl4_down_Fetch_PREDICTED_TAKEN;
  wire                pipeline_ctrl4_down_isValid;
  wire                pipeline_ctrl4_down_isReady;
  reg        [31:0]   pipeline_ctrl5_up_BitExtPlugin_BEXT_RD_DATA;
  reg        [31:0]   pipeline_ctrl5_up_MulPlugin_MUL_RD_DATA;
  reg        [31:0]   pipeline_ctrl5_up_Execute_CSR_RD_DATA;
  reg        [31:0]   pipeline_ctrl5_up_Execute_LOAD_DATA;
  reg                 pipeline_ctrl5_up_Execute_BAD_TARGET;
  reg        [31:0]   pipeline_ctrl5_up_Execute_TARGET_ALIGNED;
  reg                 pipeline_ctrl5_up_Execute_TAKE;
  reg        [31:0]   pipeline_ctrl5_up_Execute_LINK_PC;
  reg        [31:0]   pipeline_ctrl5_up_Execute_ALU_RESULT;
  reg                 pipeline_ctrl5_up_Execute_RD_WRITE;
  reg                 pipeline_ctrl5_up_BitExtPlugin_SEL_BEXT;
  reg                 pipeline_ctrl5_up_MulPlugin_SEL_MUL;
  reg                 pipeline_ctrl5_up_CsrPlugin_IS_CSR;
  reg                 pipeline_ctrl5_up_LsuPlugin_IS_LOAD;
  reg                 pipeline_ctrl5_up_BranchPlugin_IS_JUMP;
  reg                 pipeline_ctrl5_up_BranchPlugin_IS_JALR;
  reg                 pipeline_ctrl5_up_BranchPlugin_IS_JAL;
  reg                 pipeline_ctrl5_up_BranchPlugin_IS_BRANCH;
  reg                 pipeline_ctrl5_up_IntAluPlugin_ALU_WRITES_RD;
  reg        [4:0]    pipeline_ctrl5_up_Decode_RD;
  reg                 pipeline_ctrl5_up_Fetch_PREDICTED_TAKEN;
  wire       [4:0]    pipeline_ctrl3_down_BitExtPlugin_BEXT_OP;
  wire                pipeline_ctrl3_down_BitExtPlugin_SEL_BEXT;
  wire                pipeline_ctrl3_down_MulPlugin_SEL_MUL;
  wire                pipeline_ctrl3_down_CsrPlugin_IS_MRET;
  wire                pipeline_ctrl3_down_CsrPlugin_IS_EBREAK;
  wire                pipeline_ctrl3_down_CsrPlugin_IS_ECALL;
  wire                pipeline_ctrl3_down_CsrPlugin_IS_CSR;
  wire                pipeline_ctrl3_down_LsuPlugin_IS_STORE;
  wire                pipeline_ctrl3_down_LsuPlugin_IS_LOAD;
  wire                pipeline_ctrl3_down_BranchPlugin_IS_JUMP;
  wire                pipeline_ctrl3_down_BranchPlugin_IS_JALR;
  wire                pipeline_ctrl3_down_BranchPlugin_IS_JAL;
  wire                pipeline_ctrl3_down_BranchPlugin_IS_BRANCH;
  wire                pipeline_ctrl3_down_IntAluPlugin_ALU_WRITES_RD;
  wire                pipeline_ctrl3_down_IntAluPlugin_SHIFT_ARITH;
  wire                pipeline_ctrl3_down_IntAluPlugin_SHIFT_LEFT;
  wire       [2:0]    pipeline_ctrl3_down_IntAluPlugin_ALU_SEL;
  wire                pipeline_ctrl3_down_SrcPlugin_CMP_UNSIGNED;
  wire                pipeline_ctrl3_down_SrcPlugin_DO_SUB;
  wire                pipeline_ctrl3_down_Decode_LEGAL;
  wire       [2:0]    pipeline_ctrl3_down_Decode_FUNCT3;
  wire       [4:0]    pipeline_ctrl3_down_Decode_RD;
  wire                pipeline_ctrl3_down_Fetch_PREDICTED_TAKEN;
  wire       [31:0]   pipeline_ctrl3_down_Fetch_NEXT_PC_PRED;
  wire                pipeline_ctrl3_down_isValid;
  wire                pipeline_ctrl3_down_isReady;
  reg        [31:0]   pipeline_ctrl4_up_Execute_BRANCH_TARGET;
  reg        [31:0]   pipeline_ctrl4_up_Execute_SRC2;
  reg        [31:0]   pipeline_ctrl4_up_Execute_SRC1;
  reg        [31:0]   pipeline_ctrl4_up_Execute_RS2_DATA;
  reg        [31:0]   pipeline_ctrl4_up_Execute_RS1_DATA;
  reg        [4:0]    pipeline_ctrl4_up_BitExtPlugin_BEXT_OP;
  reg                 pipeline_ctrl4_up_BitExtPlugin_SEL_BEXT;
  reg                 pipeline_ctrl4_up_MulPlugin_SEL_MUL;
  reg                 pipeline_ctrl4_up_CsrPlugin_IS_MRET;
  reg                 pipeline_ctrl4_up_CsrPlugin_IS_EBREAK;
  reg                 pipeline_ctrl4_up_CsrPlugin_IS_ECALL;
  reg                 pipeline_ctrl4_up_CsrPlugin_IS_CSR;
  reg                 pipeline_ctrl4_up_LsuPlugin_IS_STORE;
  reg                 pipeline_ctrl4_up_LsuPlugin_IS_LOAD;
  reg                 pipeline_ctrl4_up_BranchPlugin_IS_JUMP;
  reg                 pipeline_ctrl4_up_BranchPlugin_IS_JALR;
  reg                 pipeline_ctrl4_up_BranchPlugin_IS_JAL;
  reg                 pipeline_ctrl4_up_BranchPlugin_IS_BRANCH;
  reg                 pipeline_ctrl4_up_IntAluPlugin_ALU_WRITES_RD;
  reg                 pipeline_ctrl4_up_IntAluPlugin_SHIFT_ARITH;
  reg                 pipeline_ctrl4_up_IntAluPlugin_SHIFT_LEFT;
  reg        [2:0]    pipeline_ctrl4_up_IntAluPlugin_ALU_SEL;
  reg                 pipeline_ctrl4_up_SrcPlugin_CMP_UNSIGNED;
  reg                 pipeline_ctrl4_up_SrcPlugin_DO_SUB;
  reg                 pipeline_ctrl4_up_Decode_LEGAL;
  reg        [2:0]    pipeline_ctrl4_up_Decode_FUNCT3;
  reg        [4:0]    pipeline_ctrl4_up_Decode_RD;
  reg                 pipeline_ctrl4_up_Fetch_PREDICTED_TAKEN;
  reg        [31:0]   pipeline_ctrl4_up_Fetch_NEXT_PC_PRED;
  reg        [31:0]   pipeline_ctrl4_up_PC;
  wire                pipeline_ctrl3_up_isValid;
  wire       [31:0]   pipeline_ctrl2_down_Fetch_WORD;
  wire                pipeline_ctrl2_down_Fetch_PREDICTED_TAKEN;
  wire       [31:0]   pipeline_ctrl2_down_Fetch_NEXT_PC_PRED;
  wire       [31:0]   pipeline_ctrl2_down_PC;
  wire                pipeline_ctrl2_down_isValid;
  wire                pipeline_ctrl2_down_isReady;
  reg        [4:0]    pipeline_ctrl3_up_BitExtPlugin_BEXT_OP;
  reg                 pipeline_ctrl3_up_BitExtPlugin_SEL_BEXT;
  reg                 pipeline_ctrl3_up_MulPlugin_SEL_MUL;
  reg                 pipeline_ctrl3_up_CsrPlugin_IS_MRET;
  reg                 pipeline_ctrl3_up_CsrPlugin_IS_EBREAK;
  reg                 pipeline_ctrl3_up_CsrPlugin_IS_ECALL;
  reg                 pipeline_ctrl3_up_CsrPlugin_IS_CSR;
  reg                 pipeline_ctrl3_up_LsuPlugin_IS_STORE;
  reg                 pipeline_ctrl3_up_LsuPlugin_IS_LOAD;
  reg                 pipeline_ctrl3_up_BranchPlugin_IS_JUMP;
  reg                 pipeline_ctrl3_up_BranchPlugin_IS_JALR;
  reg                 pipeline_ctrl3_up_BranchPlugin_IS_JAL;
  reg                 pipeline_ctrl3_up_BranchPlugin_IS_BRANCH;
  reg                 pipeline_ctrl3_up_IntAluPlugin_ALU_WRITES_RD;
  reg                 pipeline_ctrl3_up_IntAluPlugin_SHIFT_ARITH;
  reg                 pipeline_ctrl3_up_IntAluPlugin_SHIFT_LEFT;
  reg        [2:0]    pipeline_ctrl3_up_IntAluPlugin_ALU_SEL;
  reg                 pipeline_ctrl3_up_SrcPlugin_CMP_UNSIGNED;
  reg                 pipeline_ctrl3_up_SrcPlugin_DO_SUB;
  reg                 pipeline_ctrl3_up_SrcPlugin_SRC2_RS2;
  reg        [1:0]    pipeline_ctrl3_up_SrcPlugin_SRC1_SEL;
  reg        [2:0]    pipeline_ctrl3_up_Decode_IMM_TYPE;
  reg                 pipeline_ctrl3_up_Decode_LEGAL;
  reg        [2:0]    pipeline_ctrl3_up_Decode_FUNCT3;
  reg        [4:0]    pipeline_ctrl3_up_Decode_RD;
  reg        [4:0]    pipeline_ctrl3_up_Decode_RS2;
  reg        [4:0]    pipeline_ctrl3_up_Decode_RS1;
  reg        [31:0]   pipeline_ctrl3_up_Fetch_WORD;
  reg                 pipeline_ctrl3_up_Fetch_PREDICTED_TAKEN;
  reg        [31:0]   pipeline_ctrl3_up_Fetch_NEXT_PC_PRED;
  reg        [31:0]   pipeline_ctrl3_up_PC;
  reg                 pipeline_ctrl2_up_Fetch_PREDICTED_TAKEN;
  reg        [31:0]   pipeline_ctrl2_up_Fetch_NEXT_PC_PRED;
  reg        [31:0]   pipeline_ctrl2_up_PC;
  wire       [31:0]   pipeline_skid1_down_Fetch_WORD;
  wire                pipeline_skid1_down_Fetch_PREDICTED_TAKEN;
  wire       [31:0]   pipeline_skid1_down_Fetch_NEXT_PC_PRED;
  wire       [31:0]   pipeline_skid1_down_PC;
  wire                pipeline_skid1_down_isValid;
  wire                pipeline_skid1_up_isValid;
  wire                pipeline_ctrl1_down_Fetch_PREDICTED_TAKEN;
  wire       [31:0]   pipeline_ctrl1_down_Fetch_NEXT_PC_PRED;
  wire                pipeline_ctrl1_down_isValid;
  wire                pipeline_ctrl1_down_isReady;
  reg        [31:0]   pipeline_skid1_up_Fetch_WORD;
  reg                 pipeline_skid1_up_Fetch_PREDICTED_TAKEN;
  reg        [31:0]   pipeline_skid1_up_Fetch_NEXT_PC_PRED;
  reg        [31:0]   pipeline_skid1_up_PC;
  wire                pipeline_ctrl0_down_Fetch_PREDICTED_TAKEN;
  wire       [31:0]   pipeline_ctrl0_down_Fetch_NEXT_PC_PRED;
  wire                pipeline_ctrl0_down_isValid;
  wire                pipeline_ctrl0_down_isReady;
  reg        [0:0]    pipeline_ctrl1_up_FetchPlugin_logic_ID;
  reg                 pipeline_ctrl1_up_Fetch_PREDICTED_TAKEN;
  reg        [31:0]   pipeline_ctrl1_up_Fetch_NEXT_PC_PRED;
  reg        [31:0]   pipeline_ctrl1_up_PC;
  wire                pipeline_ctrl5_down_valid;
  reg                 pipeline_ctrl5_up_valid;
  reg                 pipeline_ctrl4_down_valid;
  reg                 pipeline_ctrl4_up_valid;
  reg                 pipeline_ctrl3_down_valid;
  reg                 pipeline_ctrl3_up_valid;
  reg                 pipeline_ctrl2_down_valid;
  wire                pipeline_ctrl2_up_valid;
  reg                 pipeline_skid1_down_valid;
  reg                 pipeline_skid1_up_valid;
  reg                 pipeline_ctrl1_down_valid;
  reg                 pipeline_ctrl1_up_valid;
  reg                 pipeline_ctrl0_down_valid;
  reg                 pipeline_ctrl0_up_ready;
  wire                pipeline_ctrl0_up_cancel;
  reg                 pipeline_ctrl0_down_ready;
  reg                 pipeline_ctrl1_up_ready;
  wire                pipeline_ctrl1_up_cancel;
  reg                 pipeline_ctrl1_down_ready;
  wire                pipeline_skid1_up_ready;
  wire                pipeline_skid1_up_cancel;
  wire                pipeline_skid1_down_ready;
  wire                pipeline_skid1_down_cancel;
  wire                pipeline_ctrl2_up_ready;
  wire                pipeline_ctrl2_up_cancel;
  reg                 pipeline_ctrl2_down_ready;
  reg                 pipeline_ctrl3_up_ready;
  wire                pipeline_ctrl3_up_cancel;
  reg                 pipeline_ctrl4_up_ready;
  wire                pipeline_ctrl4_up_cancel;
  reg                 pipeline_ctrl4_down_ready;
  wire                pipeline_ctrl5_up_ready;
  (* MAX_FANOUT = 128 *) reg                 pipeline_ctrl3_down_ready;
  wire                pipeline_ctrl5_down_ready;
  wire       [31:0]   pipeline_ctrl5_down_BitExtPlugin_BEXT_RD_DATA;
  wire                pipeline_ctrl5_down_BitExtPlugin_SEL_BEXT;
  wire       [31:0]   pipeline_ctrl5_down_MulPlugin_MUL_RD_DATA;
  wire                pipeline_ctrl5_down_MulPlugin_SEL_MUL;
  wire       [31:0]   pipeline_ctrl5_down_Execute_LOAD_DATA;
  wire       [31:0]   pipeline_ctrl5_down_Execute_CSR_RD_DATA;
  wire       [31:0]   pipeline_ctrl5_down_Execute_ALU_RESULT;
  wire                pipeline_ctrl5_down_IntAluPlugin_ALU_WRITES_RD;
  wire                pipeline_ctrl5_down_LsuPlugin_IS_LOAD;
  wire                pipeline_ctrl5_down_BranchPlugin_IS_JUMP;
  wire                pipeline_ctrl5_down_CsrPlugin_IS_CSR;
  wire                pipeline_ctrl4_down_BitExtPlugin_SEL_BEXT;
  wire                pipeline_ctrl4_down_BranchPlugin_IS_JUMP;
  wire       [2:0]    pipeline_ctrl3_down_Decode_IMM_TYPE;
  wire       [31:0]   pipeline_ctrl3_down_Fetch_WORD;
  wire       [4:0]    pipeline_ctrl2_down_BitExtPlugin_BEXT_OP;
  wire                pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT;
  wire                pipeline_ctrl2_down_MulPlugin_SEL_MUL;
  wire                pipeline_ctrl2_down_CsrPlugin_IS_MRET;
  wire                pipeline_ctrl2_down_CsrPlugin_IS_EBREAK;
  wire                pipeline_ctrl2_down_CsrPlugin_IS_ECALL;
  wire                pipeline_ctrl2_down_CsrPlugin_IS_CSR;
  wire                pipeline_ctrl2_down_LsuPlugin_IS_STORE;
  wire                pipeline_ctrl2_down_LsuPlugin_IS_LOAD;
  wire                pipeline_ctrl2_down_BranchPlugin_IS_JUMP;
  wire                pipeline_ctrl2_down_BranchPlugin_IS_JALR;
  wire                pipeline_ctrl2_down_BranchPlugin_IS_JAL;
  wire                pipeline_ctrl2_down_BranchPlugin_IS_BRANCH;
  wire                pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD;
  wire                pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH;
  wire                pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT;
  wire       [2:0]    pipeline_ctrl2_down_IntAluPlugin_ALU_SEL;
  wire                pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED;
  wire                pipeline_ctrl2_down_SrcPlugin_DO_SUB;
  wire                pipeline_ctrl2_down_SrcPlugin_SRC2_RS2;
  wire       [1:0]    pipeline_ctrl2_down_SrcPlugin_SRC1_SEL;
  wire       [2:0]    pipeline_ctrl2_down_Decode_IMM_TYPE;
  wire                pipeline_ctrl2_down_Decode_LEGAL;
  wire       [6:0]    pipeline_ctrl2_down_Decode_FUNCT7;
  wire       [2:0]    pipeline_ctrl2_down_Decode_FUNCT3;
  wire       [4:0]    pipeline_ctrl2_down_Decode_RD;
  wire       [4:0]    pipeline_ctrl2_down_Decode_RS2;
  wire       [4:0]    pipeline_ctrl2_down_Decode_RS1;
  reg        [31:0]   pipeline_ctrl2_up_Fetch_WORD;
  wire       [31:0]   pipeline_ctrl4_down_BitExtPlugin_BEXT_RD_DATA;
  wire       [4:0]    pipeline_ctrl4_down_BitExtPlugin_BEXT_OP;
  wire       [31:0]   pipeline_ctrl4_down_MulPlugin_MUL_RD_DATA;
  wire                pipeline_ctrl4_down_MulPlugin_SEL_MUL;
  wire       [31:0]   pipeline_ctrl4_down_Execute_CSR_RD_DATA;
  wire       [31:0]   pipeline_ctrl4_down_Execute_RS1_DATA;
  wire                pipeline_ctrl4_down_Decode_LEGAL;
  wire                pipeline_ctrl4_down_CsrPlugin_IS_MRET;
  wire                pipeline_ctrl4_down_CsrPlugin_IS_EBREAK;
  wire                pipeline_ctrl4_down_CsrPlugin_IS_ECALL;
  wire                pipeline_ctrl4_down_CsrPlugin_IS_CSR;
  reg        [31:0]   pipeline_ctrl4_up_Fetch_WORD;
  wire       [31:0]   pipeline_ctrl4_down_Execute_LOAD_DATA;
  wire       [31:0]   pipeline_ctrl4_down_Execute_RS2_DATA;
  wire                pipeline_ctrl4_up_isCancel;
  wire                pipeline_ctrl4_down_LsuPlugin_IS_STORE;
  wire                pipeline_ctrl4_down_LsuPlugin_IS_LOAD;
  wire       [31:0]   pipeline_ctrl3_down_Execute_BRANCH_TARGET;
  wire       [31:0]   pipeline_ctrl5_down_Execute_LINK_PC;
  wire       [31:0]   pipeline_ctrl5_down_Execute_TARGET_ALIGNED;
  wire                pipeline_ctrl5_down_Execute_BAD_TARGET;
  wire                pipeline_ctrl5_down_Fetch_PREDICTED_TAKEN;
  wire                pipeline_ctrl5_down_BranchPlugin_IS_JALR;
  wire                pipeline_ctrl5_down_BranchPlugin_IS_JAL;
  wire                pipeline_ctrl5_down_BranchPlugin_IS_BRANCH;
  wire                pipeline_ctrl5_down_Execute_TAKE;
  wire       [31:0]   pipeline_ctrl4_down_Fetch_NEXT_PC_PRED;
  wire                pipeline_ctrl4_down_Execute_BAD_TARGET;
  wire       [31:0]   pipeline_ctrl4_down_Execute_TARGET_ALIGNED;
  wire                pipeline_ctrl4_down_Execute_TAKE;
  wire       [31:0]   pipeline_ctrl4_down_Execute_LINK_PC;
  wire       [31:0]   pipeline_ctrl4_down_Execute_BRANCH_TARGET;
  wire                pipeline_ctrl4_down_BranchPlugin_IS_JALR;
  wire                pipeline_ctrl4_down_BranchPlugin_IS_JAL;
  wire                pipeline_ctrl4_down_BranchPlugin_IS_BRANCH;
  wire       [2:0]    pipeline_ctrl4_down_Decode_FUNCT3;
  wire       [31:0]   pipeline_ctrl4_down_Execute_ALU_RESULT;
  wire                pipeline_ctrl4_down_IntAluPlugin_SHIFT_ARITH;
  wire                pipeline_ctrl4_down_IntAluPlugin_SHIFT_LEFT;
  wire                pipeline_ctrl4_down_Execute_EQ;
  wire                pipeline_ctrl4_down_Execute_LESS;
  wire                pipeline_ctrl4_down_SrcPlugin_CMP_UNSIGNED;
  wire       [31:0]   pipeline_ctrl4_down_Execute_ADD_SUB;
  wire                pipeline_ctrl4_down_SrcPlugin_DO_SUB;
  (* max_fanout = 16 *) wire       [31:0]   pipeline_ctrl4_down_Execute_SRC2;
  (* max_fanout = 16 *) wire       [31:0]   pipeline_ctrl4_down_Execute_SRC1;
  wire                pipeline_ctrl3_down_SrcPlugin_SRC2_RS2;
  wire       [31:0]   pipeline_ctrl3_down_Execute_SRC2;
  wire       [1:0]    pipeline_ctrl3_down_SrcPlugin_SRC1_SEL;
  reg        [31:0]   pipeline_ctrl3_down_Execute_SRC1;
  wire       [31:0]   pipeline_ctrl3_down_PC;
  wire       [31:0]   pipeline_ctrl3_down_Decode_IMM;
  wire                pipeline_ctrl5_down_isFiring;
  wire       [31:0]   pipeline_ctrl4_down_Execute_RD_DATA_DBG;
  wire       [31:0]   pipeline_ctrl4_down_Fetch_WORD;
  wire       [31:0]   pipeline_ctrl4_down_PC;
  wire                pipeline_ctrl4_down_isFiring;
  wire                pipeline_ctrl4_down_Execute_RD_WRITE;
  wire       [31:0]   pipeline_ctrl3_down_Execute_RS2_DATA;
  wire       [31:0]   pipeline_ctrl3_down_Execute_RS1_DATA;
  wire                pipeline_ctrl5_down_Execute_RD_WRITE;
  wire                pipeline_ctrl5_up_isValid;
  wire       [31:0]   pipeline_ctrl5_down_Execute_RD_DATA;
  wire       [4:0]    pipeline_ctrl5_down_Decode_RD;
  wire                pipeline_ctrl4_up_isValid;
  wire       [31:0]   pipeline_ctrl4_down_Execute_ALU_FAST;
  wire       [2:0]    pipeline_ctrl4_down_IntAluPlugin_ALU_SEL;
  wire                pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD;
  wire       [4:0]    pipeline_ctrl4_down_Decode_RD;
  wire       [4:0]    pipeline_ctrl3_down_Decode_RS2;
  wire       [31:0]   pipeline_ctrl3_down_Execute_RS2_RAW;
  wire       [4:0]    pipeline_ctrl3_down_Decode_RS1;
  wire       [31:0]   pipeline_ctrl3_down_Execute_RS1_RAW;
  wire       [31:0]   pipeline_ctrl1_down_PC;
  wire                pipeline_ctrl1_down_isFiring;
  wire                pipeline_ctrl1_up_isValid;
  wire       [31:0]   pipeline_ctrl1_down_Fetch_WORD;
  wire       [0:0]    pipeline_ctrl1_down_FetchPlugin_logic_ID;
  wire       [0:0]    pipeline_ctrl0_down_FetchPlugin_logic_ID;
  wire       [31:0]   pipeline_ctrl0_down_PC;
  wire                pipeline_ctrl0_up_isMoving;
  wire                pipeline_ctrl0_up_isValid;
  wire                pipeline_ctrl0_up_isFiring;
  wire                pipeline_ctrl0_up_Fetch_PREDICTED_TAKEN;
  wire       [31:0]   pipeline_ctrl0_up_Fetch_NEXT_PC_PRED;
  wire       [31:0]   pipeline_ctrl0_up_PC;
  wire                pipeline_ctrl0_up_valid;
  (* max_fanout = 16 *) reg        [31:0]   PcPlugin_logic_pcReg;
  wire                PcPlugin_logic_predict_valid;
  wire       [31:0]   PcPlugin_logic_predict_payload;
  wire       [31:0]   PcPlugin_logic_fetcher_predictedNext;
  reg                 FetchPlugin_logic_buffer_reserveId_willIncrement;
  wire                FetchPlugin_logic_buffer_reserveId_willDecrement;
  wire                FetchPlugin_logic_buffer_reserveId_willClear;
  wire                FetchPlugin_logic_buffer_reserveId_willLoad;
  reg        [0:0]    FetchPlugin_logic_buffer_reserveId_valueNext;
  (* MAX_FANOUT = 16 *) reg        [0:0]    FetchPlugin_logic_buffer_reserveId_value;
  wire                FetchPlugin_logic_buffer_reserveId_willOverflowIfInc;
  wire                FetchPlugin_logic_buffer_reserveId_willUnderflowIfDec;
  wire                FetchPlugin_logic_buffer_reserveId_willOverflow;
  wire                FetchPlugin_logic_buffer_reserveId_willUnderflow;
  (* MAX_FANOUT = 16 *) reg                 FetchPlugin_logic_buffer_inflight_0;
  (* MAX_FANOUT = 16 *) reg                 FetchPlugin_logic_buffer_inflight_1;
  reg        [31:0]   FetchPlugin_logic_buffer_words_0;
  reg        [31:0]   FetchPlugin_logic_buffer_words_1;
  wire                FetchPlugin_logic_iBus_d_fire;
  wire       [1:0]    _zz_1;
  wire       [1:0]    _zz_2;
  wire                FetchPlugin_logic_fork_full;
  wire       [1:0]    _zz_3;
  wire                _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127;
  wire                _zz_FetchPlugin_logic_fork_stream_valid;
  wire                _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_1;
  reg                 _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_2;
  wire                _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_3;
  wire                pipeline_ctrl0_haltRequest_CtrlLink_l127;
  wire                _zz_FetchPlugin_logic_fork_stream_valid_1;
  wire                FetchPlugin_logic_fork_stream_valid;
  wire                FetchPlugin_logic_fork_stream_ready;
  wire                FetchPlugin_logic_iBus_a_fire;
  wire                FetchPlugin_logic_join_bypass;
  wire                FetchPlugin_logic_join_ready;
  wire                pipeline_ctrl1_haltRequest_FetchPlugin_l97;
  wire                FetchPlugin_logic_join_dbgFiring;
  wire       [31:0]   FetchPlugin_logic_join_dbgPc;
  wire       [31:0]   FetchPlugin_logic_join_dbgWord;
  wire       [4:0]    RegFilePlugin_logic_forward_srcA_rd;
  wire                RegFilePlugin_logic_forward_srcA_cheap;
  wire       [31:0]   RegFilePlugin_logic_forward_srcA_data;
  wire                RegFilePlugin_logic_forward_srcA_valid;
  wire       [4:0]    RegFilePlugin_logic_forward_srcB_rd;
  wire       [31:0]   RegFilePlugin_logic_forward_srcB_data;
  wire                RegFilePlugin_logic_forward_srcB_valid;
  wire                RegFilePlugin_logic_forward_prod_cheap;
  wire                RegFilePlugin_logic_forward_prod_blocks;
  wire                pipeline_ctrl3_haltRequest_RegFilePlugin_l119;
  wire                RegFilePlugin_logic_exec_doWrite;
  wire                RegFilePlugin_logic_exec_dbgFiring;
  wire       [31:0]   RegFilePlugin_logic_exec_dbgPc;
  wire       [31:0]   RegFilePlugin_logic_exec_dbgInstr;
  wire       [4:0]    RegFilePlugin_logic_exec_dbgRd;
  wire       [31:0]   RegFilePlugin_logic_exec_dbgRdData;
  wire                RegFilePlugin_logic_exec_dbgWrite;
  wire                RegFilePlugin_logic_write_doWrite;
  wire       [31:0]   SrcPlugin_logic_select_rs1;
  wire       [31:0]   SrcPlugin_logic_select_rs2;
  wire       [31:0]   SrcPlugin_logic_select_imm;
  wire       [31:0]   SrcPlugin_logic_select_pc;
  (* keep , syn_keep *) wire       [31:0]   SrcPlugin_logic_src_addSub /* synthesis syn_keep = 1 */ ;
  wire       [31:0]   IntAluPlugin_logic_alu_sltResult;
  wire       [4:0]    IntAluPlugin_logic_alu_shamt;
  wire       [31:0]   IntAluPlugin_logic_alu_shiftLeft;
  wire       [31:0]   IntAluPlugin_logic_alu_shiftRightL;
  wire       [31:0]   IntAluPlugin_logic_alu_shiftRightA;
  wire       [31:0]   IntAluPlugin_logic_alu_shiftResult;
  reg        [31:0]   IntAluPlugin_logic_alu_result;
  wire       [31:0]   IntAluPlugin_logic_alu_fast;
  wire                BranchPlugin_logic_redirect_valid;
  wire       [31:0]   BranchPlugin_logic_redirect_payload;
  wire                BranchPlugin_logic_br_isCfi;
  reg                 BranchPlugin_logic_br_cond;
  wire                BranchPlugin_logic_br_take;
  wire       [31:0]   BranchPlugin_logic_br_jalrTarget;
  reg        [31:0]   BranchPlugin_logic_br_jalrAligned;
  wire       [31:0]   BranchPlugin_logic_br_targetAligned;
  wire       [31:0]   BranchPlugin_logic_br_seqNext;
  wire                BranchPlugin_logic_br_cmdValid;
  reg                 BranchPlugin_logic_br_cmdValid_regNext;
  reg        [31:0]   pipeline_ctrl4_down_PC_regNext;
  reg        [31:0]   BranchPlugin_logic_br_targetAligned_regNext;
  reg                 BranchPlugin_logic_br_take_regNext;
  reg                 pipeline_ctrl4_down_BranchPlugin_IS_BRANCH_regNext;
  (* MAX_FANOUT = 16 *) wire                BranchPlugin_logic_act_mispredict;
  wire                pipeline_ctrl0_throwWhen_PipelinePlugin_l74;
  wire                pipeline_ctrl1_throwWhen_PipelinePlugin_l74;
  wire                pipeline_ctrl2_throwWhen_PipelinePlugin_l74;
  wire                pipeline_ctrl3_throwWhen_PipelinePlugin_l74;
  wire                pipeline_ctrl4_throwWhen_PipelinePlugin_l74;
  wire                pipeline_skid1_throwWhen_PipelinePlugin_l55;
  wire                BranchPlugin_logic_act_dbgMispredict;
  wire                LsuPlugin_logic_lsu_active;
  reg                 LsuPlugin_logic_lsu_cmdSent;
  reg                 LsuPlugin_logic_lsu_rspGot;
  reg        [31:0]   LsuPlugin_logic_lsu_rspData;
  wire                LsuPlugin_logic_lsu_rspNow;
  wire                LsuPlugin_logic_dBus_cmd_fire;
  wire                LsuPlugin_logic_lsu_haltActive;
  wire                pipeline_ctrl4_haltRequest_LsuPlugin_l92;
  reg                 LsuPlugin_logic_lsu_latched;
  wire                LsuPlugin_logic_lsu_first;
  wire       [31:0]   LsuPlugin_logic_lsu_liveAddr;
  reg        [31:0]   LsuPlugin_logic_lsu_addrReg;
  reg        [31:0]   LsuPlugin_logic_lsu_storeDataReg;
  wire                LsuPlugin_logic_lsu_snapSel;
  wire       [31:0]   LsuPlugin_logic_lsu_addr;
  wire       [31:0]   LsuPlugin_logic_lsu_rawStore;
  wire       [1:0]    LsuPlugin_logic_lsu_byteOff;
  wire       [4:0]    LsuPlugin_logic_lsu_shift;
  wire       [4:0]    LsuPlugin_logic_lsu_loadShift;
  reg        [3:0]    LsuPlugin_logic_lsu_sizeBytes;
  wire       [1:0]    switch_LsuPlugin_l138;
  wire       [3:0]    LsuPlugin_logic_lsu_fullMask;
  wire       [31:0]   LsuPlugin_logic_lsu_storeData;
  wire       [31:0]   LsuPlugin_logic_lsu_word;
  wire       [31:0]   LsuPlugin_logic_lsu_shifted;
  wire       [7:0]    LsuPlugin_logic_lsu_byte;
  wire       [15:0]   LsuPlugin_logic_lsu_half;
  reg        [31:0]   LsuPlugin_logic_lsu_loaded;
  reg        [2:0]    LsuPlugin_logic_lsu_nbytes;
  wire       [1:0]    switch_LsuPlugin_l171;
  wire                LsuPlugin_logic_lsu_dbgMemValid;
  wire                LsuPlugin_logic_lsu_dbgIsStore;
  wire       [31:0]   LsuPlugin_logic_lsu_dbgAddr;
  wire       [2:0]    LsuPlugin_logic_lsu_dbgSize;
  wire       [31:0]   LsuPlugin_logic_lsu_dbgData;
  wire                CsrPlugin_logic_redirect_valid;
  wire       [31:0]   CsrPlugin_logic_redirect_payload;
  reg                 CsrPlugin_logic_mstatusMie;
  reg                 CsrPlugin_logic_mstatusMpie;
  wire       [1:0]    CsrPlugin_logic_mstatusMpp;
  reg        [31:0]   CsrPlugin_logic_mtvec;
  reg        [31:0]   CsrPlugin_logic_mepc;
  reg        [31:0]   CsrPlugin_logic_mcause;
  wire       [31:0]   CsrPlugin_logic_mtval;
  reg        [31:0]   CsrPlugin_logic_mscratch;
  reg        [31:0]   CsrPlugin_logic_mie;
  wire       [11:0]   CsrPlugin_logic_csr_addr;
  wire       [4:0]    CsrPlugin_logic_csr_rs1Idx;
  wire       [31:0]   CsrPlugin_logic_csr_zimm;
  wire                CsrPlugin_logic_csr_isIllegal;
  reg        [31:0]   CsrPlugin_logic_csr_mstatusRead;
  reg        [31:0]   CsrPlugin_logic_csr_rdValue;
  wire       [31:0]   CsrPlugin_logic_csr_src;
  reg        [31:0]   CsrPlugin_logic_csr_nextValue;
  wire       [1:0]    switch_CsrPlugin_l146;
  wire                CsrPlugin_logic_csr_writeEn;
  wire                when_CsrPlugin_l180;
  wire                when_CsrPlugin_l180_1;
  wire                when_CsrPlugin_l180_2;
  wire                when_CsrPlugin_l180_3;
  wire                when_CsrPlugin_l180_4;
  wire                when_CsrPlugin_l180_5;
  wire                CsrPlugin_logic_csr_exception;
  reg        [3:0]    CsrPlugin_logic_csr_cause;
  wire                CsrPlugin_logic_csr_doMret;
  wire                CsrPlugin_logic_csr_doRedirect;
  wire                pipeline_ctrl0_throwWhen_PipelinePlugin_l74_1;
  wire                pipeline_ctrl1_throwWhen_PipelinePlugin_l74_1;
  wire                pipeline_ctrl2_throwWhen_PipelinePlugin_l74_1;
  wire                pipeline_ctrl3_throwWhen_PipelinePlugin_l74_1;
  wire                pipeline_skid1_throwWhen_PipelinePlugin_l55_1;
  wire                CsrPlugin_logic_csr_dbgTrap;
  wire       [3:0]    CsrPlugin_logic_csr_dbgCause;
  wire                CsrPlugin_logic_csr_dbgCsrValid;
  wire       [11:0]   CsrPlugin_logic_csr_dbgCsrAddr;
  wire                CsrPlugin_logic_csr_dbgCsrWrite;
  wire       [31:0]   CsrPlugin_logic_csr_dbgCsrWdata;
  wire       [31:0]   CsrPlugin_logic_csr_dbgCsrRdata;
  wire                MulPlugin_logic_mul_active;
  reg        [2:0]    MulPlugin_logic_mul_counter;
  wire                MulPlugin_logic_mul_busy;
  wire                when_MulPlugin_l84;
  wire                MulPlugin_logic_mul_haltActive;
  wire                pipeline_ctrl4_haltRequest_MulPlugin_l90;
  wire                MulPlugin_logic_mul_first;
  wire                MulPlugin_logic_mul_second;
  wire                MulPlugin_logic_mul_third;
  wire                MulPlugin_logic_mul_capture;
  wire                MulPlugin_logic_mul_high;
  wire                MulPlugin_logic_mul_rs1Signed;
  wire                MulPlugin_logic_mul_rs2Signed;
  wire       [32:0]   MulPlugin_logic_mul_op1c;
  wire       [32:0]   MulPlugin_logic_mul_op2c;
  reg        [32:0]   MulPlugin_logic_mul_op1;
  reg        [32:0]   MulPlugin_logic_mul_op2;
  wire       [17:0]   MulPlugin_logic_mul_a1Lo;
  wire       [15:0]   MulPlugin_logic_mul_a1Hi;
  wire       [17:0]   MulPlugin_logic_mul_a2Lo;
  wire       [15:0]   MulPlugin_logic_mul_a2Hi;
  reg        [35:0]   MulPlugin_logic_mul_ppLL;
  reg        [33:0]   MulPlugin_logic_mul_ppLH;
  reg        [33:0]   MulPlugin_logic_mul_ppHL;
  reg        [31:0]   MulPlugin_logic_mul_ppHH;
  reg        [63:0]   MulPlugin_logic_mul_sum17;
  reg        [63:0]   MulPlugin_logic_mul_sumEnds;
  reg        [63:0]   MulPlugin_logic_mul_product;
  wire       [63:0]   MulPlugin_logic_mul_pBits;
  wire       [4:0]    BitExtPlugin_logic_ex_op;
  wire       [4:0]    BitExtPlugin_logic_ex_shI;
  wire       [4:0]    BitExtPlugin_logic_ex_shR;
  wire                BitExtPlugin_logic_ex_imm;
  wire       [4:0]    BitExtPlugin_logic_ex_sh;
  wire       [31:0]   BitExtPlugin_logic_ex_one;
  reg        [31:0]   BitExtPlugin_logic_ex_r;
  wire                when_BitExtPlugin_l111;
  wire                when_BitExtPlugin_l112;
  wire                _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD;
  wire                _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP;
  wire       [2:0]    DecoderPlugin_logic_decoder_immType;
  wire       [2:0]    _zz_DecoderPlugin_logic_decoder_immType;
  reg        [31:0]   DecoderPlugin_logic_decoder_imm;
  wire       [1:0]    _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL;
  wire       [1:0]    _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1;
  wire       [1:0]    _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2;
  wire                _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH;
  wire                _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB;
  wire                _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_1;
  wire                _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL;
  wire       [2:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1;
  wire       [2:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2;
  wire       [2:0]    _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3;
  wire                _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_1;
  reg        [31:0]   _zz_pipeline_ctrl3_down_Decode_IMM;
  wire                PcPlugin_logic_redirectFire;
  wire       [2:0]    _zz_when_PcPlugin_l123;
  wire       [2:0]    _zz_PcPlugin_logic_pcReg;
  wire                _zz_PcPlugin_logic_pcReg_1;
  wire                _zz_PcPlugin_logic_pcReg_2;
  reg        [2:0]    _zz_PcPlugin_logic_pcReg_3;
  wire       [2:0]    _zz_PcPlugin_logic_pcReg_4;
  wire                when_PcPlugin_l123;
  wire       [31:0]   WriteBackPlugin_logic_wb_baseNonAlu;
  wire       [31:0]   WriteBackPlugin_logic_wb_nonAlu;
  wire                WriteBackPlugin_logic_wb_extraWrites;
  wire       [31:0]   WriteBackPlugin_logic_wbLate_linkPc;
  wire       [5:0]    _zz_pipeline_ctrl5_down_Execute_RD_DATA;
  wire                _zz_pipeline_ctrl5_down_Execute_RD_DATA_1;
  wire                _zz_pipeline_ctrl5_down_Execute_RD_DATA_2;
  wire                _zz_pipeline_ctrl5_down_Execute_RD_DATA_3;
  wire                _zz_pipeline_ctrl5_down_Execute_RD_DATA_4;
  wire                _zz_pipeline_ctrl5_down_Execute_RD_DATA_5;
  reg        [5:0]    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6;
  wire                _zz_pipeline_ctrl5_down_Execute_RD_DATA_7;
  wire       [5:0]    _zz_pipeline_ctrl5_down_Execute_RD_DATA_8;
  wire                pipeline_ctrl4_up_forgetOne;
  wire                pipeline_ctrl3_up_forgetOne;
  wire                pipeline_ctrl2_up_forgetOne;
  wire                pipeline_skid1_down_forgetOne;
  wire                pipeline_skid1_up_forgetOne;
  wire                pipeline_ctrl1_up_forgetOne;
  wire                when_StageLink_l71;
  wire                when_StageLink_l71_1;
  reg                 pipeline_logic_all_2_rValid;
  reg        [31:0]   pipeline_skid1_down_PC_s2mBuffer;
  reg        [31:0]   pipeline_skid1_down_Fetch_NEXT_PC_PRED_s2mBuffer;
  reg                 pipeline_skid1_down_Fetch_PREDICTED_TAKEN_s2mBuffer;
  reg        [31:0]   pipeline_skid1_down_Fetch_WORD_s2mBuffer;
  wire                when_StageLink_l71_2;
  wire                when_StageLink_l71_3;
  wire                when_StageLink_l71_4;
  wire                when_CtrlLink_l219;
  wire                when_CtrlLink_l226;
  wire                when_CtrlLink_l230;
  wire                when_CtrlLink_l219_1;
  wire                when_CtrlLink_l226_1;
  wire                when_CtrlLink_l226_2;
  wire                when_CtrlLink_l219_2;
  wire                when_CtrlLink_l226_3;
  wire                when_CtrlLink_l219_3;
  wire                when_CtrlLink_l226_4;
  wire                when_CtrlLink_l226_5;
  `ifndef SYNTHESIS
  reg [39:0] pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string;
  reg [39:0] pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string;
  reg [39:0] pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string;
  reg [31:0] pipeline_ctrl3_up_SrcPlugin_SRC1_SEL_string;
  reg [31:0] pipeline_ctrl3_up_Decode_IMM_TYPE_string;
  reg [31:0] pipeline_ctrl3_down_Decode_IMM_TYPE_string;
  reg [39:0] pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string;
  reg [31:0] pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string;
  reg [31:0] pipeline_ctrl2_down_Decode_IMM_TYPE_string;
  reg [31:0] pipeline_ctrl3_down_SrcPlugin_SRC1_SEL_string;
  reg [39:0] pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string;
  reg [127:0] FetchPlugin_logic_iBus_a_payload_opcode_string;
  reg [119:0] FetchPlugin_logic_iBus_d_payload_opcode_string;
  reg [31:0] DecoderPlugin_logic_decoder_immType_string;
  reg [31:0] _zz_DecoderPlugin_logic_decoder_immType_string;
  reg [31:0] _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string;
  reg [31:0] _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1_string;
  reg [31:0] _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2_string;
  reg [39:0] _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string;
  reg [39:0] _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string;
  reg [39:0] _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string;
  `endif

  (* ram_style = "distributed" *) reg [31:0] RegFilePlugin_logic_regs [0:31];

  assign _zz_PcPlugin_logic_fetcher_predictedNext = (PcPlugin_logic_pcReg + 32'h00000004);
  assign _zz_SrcPlugin_logic_src_addSub = ($signed(pipeline_ctrl4_down_Execute_SRC1) - $signed(pipeline_ctrl4_down_Execute_SRC2));
  assign _zz_SrcPlugin_logic_src_addSub_1 = ($signed(pipeline_ctrl4_down_Execute_SRC1) + $signed(pipeline_ctrl4_down_Execute_SRC2));
  assign _zz_IntAluPlugin_logic_alu_sltResult_1 = pipeline_ctrl4_down_Execute_LESS;
  assign _zz_IntAluPlugin_logic_alu_sltResult = {31'd0, _zz_IntAluPlugin_logic_alu_sltResult_1};
  assign _zz_IntAluPlugin_logic_alu_shamt = pipeline_ctrl4_down_Execute_SRC2[4 : 0];
  assign _zz_IntAluPlugin_logic_alu_shiftLeft = (pipeline_ctrl4_down_Execute_SRC1 <<< IntAluPlugin_logic_alu_shamt);
  assign _zz_IntAluPlugin_logic_alu_shiftRightL = (pipeline_ctrl4_down_Execute_SRC1 >>> IntAluPlugin_logic_alu_shamt);
  assign _zz_IntAluPlugin_logic_alu_shiftResult = (pipeline_ctrl4_down_IntAluPlugin_SHIFT_ARITH ? IntAluPlugin_logic_alu_shiftRightA : IntAluPlugin_logic_alu_shiftRightL);
  assign _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET = ($signed(_zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET_1) + $signed(_zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET_2));
  assign _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET_1 = pipeline_ctrl3_down_PC;
  assign _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET_2 = pipeline_ctrl3_down_Decode_IMM;
  assign _zz_LsuPlugin_logic_dBus_cmd_payload_mask = (LsuPlugin_logic_lsu_sizeBytes <<< LsuPlugin_logic_lsu_byteOff);
  assign _zz_LsuPlugin_logic_lsu_loaded_1 = LsuPlugin_logic_lsu_byte;
  assign _zz_LsuPlugin_logic_lsu_loaded = {{24{_zz_LsuPlugin_logic_lsu_loaded_1[7]}}, _zz_LsuPlugin_logic_lsu_loaded_1};
  assign _zz_LsuPlugin_logic_lsu_loaded_3 = LsuPlugin_logic_lsu_half;
  assign _zz_LsuPlugin_logic_lsu_loaded_2 = {{16{_zz_LsuPlugin_logic_lsu_loaded_3[15]}}, _zz_LsuPlugin_logic_lsu_loaded_3};
  assign _zz_CsrPlugin_logic_csr_zimm_1 = pipeline_ctrl4_up_Fetch_WORD[19 : 15];
  assign _zz_CsrPlugin_logic_csr_zimm = {27'd0, _zz_CsrPlugin_logic_csr_zimm_1};
  assign _zz_CsrPlugin_logic_mcause = {28'd0, CsrPlugin_logic_csr_cause};
  assign _zz_MulPlugin_logic_mul_sum17 = ({17'd0,_zz_MulPlugin_logic_mul_sum17_1} <<< 5'd17);
  assign _zz_MulPlugin_logic_mul_sum17_2 = ($signed(_zz_MulPlugin_logic_mul_sum17_3) + $signed(_zz_MulPlugin_logic_mul_sum17_4));
  assign _zz_MulPlugin_logic_mul_sum17_1 = {{29{_zz_MulPlugin_logic_mul_sum17_2[34]}}, _zz_MulPlugin_logic_mul_sum17_2};
  assign _zz_MulPlugin_logic_mul_sum17_3 = {MulPlugin_logic_mul_ppLH[33],MulPlugin_logic_mul_ppLH};
  assign _zz_MulPlugin_logic_mul_sum17_4 = {MulPlugin_logic_mul_ppHL[33],MulPlugin_logic_mul_ppHL};
  assign _zz_MulPlugin_logic_mul_sumEnds = {{28{MulPlugin_logic_mul_ppLL[35]}}, MulPlugin_logic_mul_ppLL};
  assign _zz_MulPlugin_logic_mul_sumEnds_2 = ({34'd0,_zz_MulPlugin_logic_mul_sumEnds_3} <<< 6'd34);
  assign _zz_MulPlugin_logic_mul_sumEnds_1 = _zz_MulPlugin_logic_mul_sumEnds_2[63:0];
  assign _zz_MulPlugin_logic_mul_sumEnds_3 = {{32{MulPlugin_logic_mul_ppHH[31]}}, MulPlugin_logic_mul_ppHH};
  assign _zz_BitExtPlugin_logic_ex_one = (32'h00000001 <<< BitExtPlugin_logic_ex_sh);
  assign _zz_DecoderPlugin_logic_decoder_imm_1 = pipeline_ctrl2_up_Fetch_WORD[31 : 20];
  assign _zz_DecoderPlugin_logic_decoder_imm = {{20{_zz_DecoderPlugin_logic_decoder_imm_1[11]}}, _zz_DecoderPlugin_logic_decoder_imm_1};
  assign _zz_DecoderPlugin_logic_decoder_imm_3 = {pipeline_ctrl2_up_Fetch_WORD[31 : 25],pipeline_ctrl2_up_Fetch_WORD[11 : 7]};
  assign _zz_DecoderPlugin_logic_decoder_imm_2 = {{20{_zz_DecoderPlugin_logic_decoder_imm_3[11]}}, _zz_DecoderPlugin_logic_decoder_imm_3};
  assign _zz_DecoderPlugin_logic_decoder_imm_5 = {{{{pipeline_ctrl2_up_Fetch_WORD[31],pipeline_ctrl2_up_Fetch_WORD[7]},pipeline_ctrl2_up_Fetch_WORD[30 : 25]},pipeline_ctrl2_up_Fetch_WORD[11 : 8]},1'b0};
  assign _zz_DecoderPlugin_logic_decoder_imm_4 = {{19{_zz_DecoderPlugin_logic_decoder_imm_5[12]}}, _zz_DecoderPlugin_logic_decoder_imm_5};
  assign _zz_DecoderPlugin_logic_decoder_imm_6 = {pipeline_ctrl2_up_Fetch_WORD[31 : 12],12'h0};
  assign _zz_DecoderPlugin_logic_decoder_imm_8 = {{{{pipeline_ctrl2_up_Fetch_WORD[31],pipeline_ctrl2_up_Fetch_WORD[19 : 12]},pipeline_ctrl2_up_Fetch_WORD[20]},pipeline_ctrl2_up_Fetch_WORD[30 : 21]},1'b0};
  assign _zz_DecoderPlugin_logic_decoder_imm_7 = {{11{_zz_DecoderPlugin_logic_decoder_imm_8[20]}}, _zz_DecoderPlugin_logic_decoder_imm_8};
  assign _zz_pipeline_ctrl2_down_SrcPlugin_SRC2_RS2 = _zz_pipeline_ctrl2_down_SrcPlugin_SRC2_RS2_1[0];
  assign _zz_pipeline_ctrl2_down_SrcPlugin_SRC2_RS2_1 = (|{_zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH,((pipeline_ctrl2_up_Fetch_WORD & 32'h02000074) == 32'h00000030)});
  assign _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_2 = _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_3[0];
  assign _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_3 = (|{_zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH,{_zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_1,{((pipeline_ctrl2_up_Fetch_WORD & 32'h40003034) == 32'h40000030),_zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB}}});
  assign _zz_pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED = _zz_pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED_1[0];
  assign _zz_pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED_1 = (|{((pipeline_ctrl2_up_Fetch_WORD & 32'h00006018) == 32'h00006000),{((pipeline_ctrl2_up_Fetch_WORD & 32'h00007024) == 32'h00003000),((pipeline_ctrl2_up_Fetch_WORD & 32'h02007044) == 32'h00003000)}});
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT = _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT_1[0];
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h02007054) == 32'h00001010));
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH = _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH_1[0];
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h40003054) == 32'h40001010));
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD_1 = _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD_2[0];
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD_2 = (|{((pipeline_ctrl2_up_Fetch_WORD & 32'h00000030) == 32'h00000010),{_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD,((pipeline_ctrl2_up_Fetch_WORD & 32'h02000050) == 32'h00000010)}});
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH_1 = _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH_2[0];
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH_2 = (|_zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH);
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JAL = _zz_pipeline_ctrl2_down_BranchPlugin_IS_JAL_1[0];
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JAL_1 = (|_zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP);
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JALR = _zz_pipeline_ctrl2_down_BranchPlugin_IS_JALR_1[0];
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JALR_1 = (|_zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_1);
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_2 = _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_3[0];
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_3 = (|{_zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP,_zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_1});
  assign _zz_pipeline_ctrl2_down_LsuPlugin_IS_LOAD = _zz_pipeline_ctrl2_down_LsuPlugin_IS_LOAD_1[0];
  assign _zz_pipeline_ctrl2_down_LsuPlugin_IS_LOAD_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h00000038) == 32'h0));
  assign _zz_pipeline_ctrl2_down_LsuPlugin_IS_STORE = _zz_pipeline_ctrl2_down_LsuPlugin_IS_STORE_1[0];
  assign _zz_pipeline_ctrl2_down_LsuPlugin_IS_STORE_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h00000070) == 32'h00000020));
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_CSR = _zz_pipeline_ctrl2_down_CsrPlugin_IS_CSR_1[0];
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_CSR_1 = (|{((pipeline_ctrl2_up_Fetch_WORD & 32'h00001050) == 32'h00001050),((pipeline_ctrl2_up_Fetch_WORD & 32'h00002050) == 32'h00002050)});
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_ECALL = _zz_pipeline_ctrl2_down_CsrPlugin_IS_ECALL_1[0];
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_ECALL_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h20103050) == 32'h00000050));
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_EBREAK = _zz_pipeline_ctrl2_down_CsrPlugin_IS_EBREAK_1[0];
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_EBREAK_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h10103050) == 32'h00100050));
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_MRET = _zz_pipeline_ctrl2_down_CsrPlugin_IS_MRET_1[0];
  assign _zz_pipeline_ctrl2_down_CsrPlugin_IS_MRET_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h20003050) == 32'h20000050));
  assign _zz_pipeline_ctrl2_down_MulPlugin_SEL_MUL = _zz_pipeline_ctrl2_down_MulPlugin_SEL_MUL_1[0];
  assign _zz_pipeline_ctrl2_down_MulPlugin_SEL_MUL_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h0a000074) == 32'h02000030));
  assign _zz_pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT = _zz_pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT_1[0];
  assign _zz_pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT_1 = (|((pipeline_ctrl2_up_Fetch_WORD & 32'h08004064) == 32'h08004020));
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_1 = pipeline_ctrl3_down_Fetch_WORD[31 : 20];
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM = {{20{_zz__zz_pipeline_ctrl3_down_Decode_IMM_1[11]}}, _zz__zz_pipeline_ctrl3_down_Decode_IMM_1};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_3 = {pipeline_ctrl3_down_Fetch_WORD[31 : 25],pipeline_ctrl3_down_Fetch_WORD[11 : 7]};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_2 = {{20{_zz__zz_pipeline_ctrl3_down_Decode_IMM_3[11]}}, _zz__zz_pipeline_ctrl3_down_Decode_IMM_3};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_5 = {{{{pipeline_ctrl3_down_Fetch_WORD[31],pipeline_ctrl3_down_Fetch_WORD[7]},pipeline_ctrl3_down_Fetch_WORD[30 : 25]},pipeline_ctrl3_down_Fetch_WORD[11 : 8]},1'b0};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_4 = {{19{_zz__zz_pipeline_ctrl3_down_Decode_IMM_5[12]}}, _zz__zz_pipeline_ctrl3_down_Decode_IMM_5};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_6 = {pipeline_ctrl3_down_Fetch_WORD[31 : 12],12'h0};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_8 = {{{{pipeline_ctrl3_down_Fetch_WORD[31],pipeline_ctrl3_down_Fetch_WORD[19 : 12]},pipeline_ctrl3_down_Fetch_WORD[20]},pipeline_ctrl3_down_Fetch_WORD[30 : 21]},1'b0};
  assign _zz__zz_pipeline_ctrl3_down_Decode_IMM_7 = {{11{_zz__zz_pipeline_ctrl3_down_Decode_IMM_8[20]}}, _zz__zz_pipeline_ctrl3_down_Decode_IMM_8};
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL = 32'h0000107f;
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_1 = (pipeline_ctrl2_up_Fetch_WORD & 32'h0000207f);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_2 = 32'h00002073;
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_3 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h0000407f) == 32'h00004063);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_4 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h0000207f) == 32'h00002013);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_5 = {((pipeline_ctrl2_up_Fetch_WORD & 32'h0000107f) == 32'h00000013),{((pipeline_ctrl2_up_Fetch_WORD & 32'h0000603f) == 32'h00000023),{((pipeline_ctrl2_up_Fetch_WORD & _zz_pipeline_ctrl2_down_Decode_LEGAL_6) == 32'h00000003),{(_zz_pipeline_ctrl2_down_Decode_LEGAL_7 == _zz_pipeline_ctrl2_down_Decode_LEGAL_8),{_zz_pipeline_ctrl2_down_Decode_LEGAL_9,{_zz_pipeline_ctrl2_down_Decode_LEGAL_10,_zz_pipeline_ctrl2_down_Decode_LEGAL_11}}}}}};
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_6 = 32'h0000207f;
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_7 = (pipeline_ctrl2_up_Fetch_WORD & 32'h0000505f);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_8 = 32'h00000003;
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_9 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h0000707b) == 32'h00000063);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_10 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h0000607f) == 32'h0000000f);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_11 = {((pipeline_ctrl2_up_Fetch_WORD & 32'hfc00407f) == 32'h00000033),{((pipeline_ctrl2_up_Fetch_WORD & 32'hfe00007f) == 32'h00000033),{((pipeline_ctrl2_up_Fetch_WORD & _zz_pipeline_ctrl2_down_Decode_LEGAL_12) == 32'h00005013),{(_zz_pipeline_ctrl2_down_Decode_LEGAL_13 == _zz_pipeline_ctrl2_down_Decode_LEGAL_14),{_zz_pipeline_ctrl2_down_Decode_LEGAL_15,{_zz_pipeline_ctrl2_down_Decode_LEGAL_16,_zz_pipeline_ctrl2_down_Decode_LEGAL_17}}}}}};
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_12 = 32'hbe00705f;
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_13 = (pipeline_ctrl2_up_Fetch_WORD & 32'hfe00305f);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_14 = 32'h00001013;
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_15 = ((pipeline_ctrl2_up_Fetch_WORD & 32'hfe00507f) == 32'h0e005033);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_16 = ((pipeline_ctrl2_up_Fetch_WORD & 32'hbe00707f) == 32'h00000033);
  assign _zz_pipeline_ctrl2_down_Decode_LEGAL_17 = {((pipeline_ctrl2_up_Fetch_WORD & 32'hffefffff) == 32'h00000073),{((pipeline_ctrl2_up_Fetch_WORD & 32'hffffffff) == 32'h10500073),((pipeline_ctrl2_up_Fetch_WORD & 32'hffffffff) == 32'h30200073)}};
  assign _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2 = 32'h00006024;
  assign _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_1 = 32'h08006044;
  assign _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_2 = (pipeline_ctrl2_up_Fetch_WORD & 32'h00007024);
  assign _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_3 = 32'h00007000;
  assign _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_4 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h08005064) == 32'h00005020);
  assign _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_5 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h02003054) == 32'h00001010);
  initial begin
    $readmemb("rq_np_zicond_mulreg.v_toplevel_RegFilePlugin_logic_regs.bin",RegFilePlugin_logic_regs);
  end
  assign RegFilePlugin_logic_regs_spinal_port0 = RegFilePlugin_logic_regs[pipeline_ctrl3_down_Decode_RS1];
  assign RegFilePlugin_logic_regs_spinal_port1 = RegFilePlugin_logic_regs[pipeline_ctrl3_down_Decode_RS2];
  always @(posedge clk) begin
    if(RegFilePlugin_logic_write_doWrite) begin
      RegFilePlugin_logic_regs[pipeline_ctrl5_down_Decode_RD] <= pipeline_ctrl5_down_Execute_RD_DATA;
    end
  end

  always @(*) begin
    case(FetchPlugin_logic_buffer_reserveId_value)
      1'b0 : _zz_FetchPlugin_logic_fork_full = FetchPlugin_logic_buffer_inflight_0;
      default : _zz_FetchPlugin_logic_fork_full = FetchPlugin_logic_buffer_inflight_1;
    endcase
  end

  always @(*) begin
    case(pipeline_ctrl1_down_FetchPlugin_logic_ID)
      1'b0 : begin
        _zz_FetchPlugin_logic_join_ready = FetchPlugin_logic_buffer_inflight_0;
        _zz_pipeline_ctrl1_down_Fetch_WORD = FetchPlugin_logic_buffer_words_0;
      end
      default : begin
        _zz_FetchPlugin_logic_join_ready = FetchPlugin_logic_buffer_inflight_1;
        _zz_pipeline_ctrl1_down_Fetch_WORD = FetchPlugin_logic_buffer_words_1;
      end
    endcase
  end

  `ifndef SYNTHESIS
  always @(*) begin
    case(pipeline_ctrl3_down_IntAluPlugin_ALU_SEL)
      AluSel_ADD : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "ADD  ";
      AluSel_SHIFT : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "SHIFT";
      AluSel_SLT : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "SLT  ";
      AluSel_XOR_1 : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "XOR_1";
      AluSel_OR_1 : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "OR_1 ";
      AluSel_AND_1 : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "AND_1";
      default : pipeline_ctrl3_down_IntAluPlugin_ALU_SEL_string = "?????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl4_up_IntAluPlugin_ALU_SEL)
      AluSel_ADD : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "ADD  ";
      AluSel_SHIFT : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "SHIFT";
      AluSel_SLT : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "SLT  ";
      AluSel_XOR_1 : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "XOR_1";
      AluSel_OR_1 : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "OR_1 ";
      AluSel_AND_1 : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "AND_1";
      default : pipeline_ctrl4_up_IntAluPlugin_ALU_SEL_string = "?????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl3_up_IntAluPlugin_ALU_SEL)
      AluSel_ADD : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "ADD  ";
      AluSel_SHIFT : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "SHIFT";
      AluSel_SLT : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "SLT  ";
      AluSel_XOR_1 : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "XOR_1";
      AluSel_OR_1 : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "OR_1 ";
      AluSel_AND_1 : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "AND_1";
      default : pipeline_ctrl3_up_IntAluPlugin_ALU_SEL_string = "?????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl3_up_SrcPlugin_SRC1_SEL)
      Src1Sel_RF : pipeline_ctrl3_up_SrcPlugin_SRC1_SEL_string = "RF  ";
      Src1Sel_ZERO : pipeline_ctrl3_up_SrcPlugin_SRC1_SEL_string = "ZERO";
      Src1Sel_PC : pipeline_ctrl3_up_SrcPlugin_SRC1_SEL_string = "PC  ";
      default : pipeline_ctrl3_up_SrcPlugin_SRC1_SEL_string = "????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl3_up_Decode_IMM_TYPE)
      ImmType_NONE : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "NONE";
      ImmType_I : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "I   ";
      ImmType_S : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "S   ";
      ImmType_B : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "B   ";
      ImmType_U : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "U   ";
      ImmType_J : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "J   ";
      default : pipeline_ctrl3_up_Decode_IMM_TYPE_string = "????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl3_down_Decode_IMM_TYPE)
      ImmType_NONE : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "NONE";
      ImmType_I : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "I   ";
      ImmType_S : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "S   ";
      ImmType_B : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "B   ";
      ImmType_U : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "U   ";
      ImmType_J : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "J   ";
      default : pipeline_ctrl3_down_Decode_IMM_TYPE_string = "????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl2_down_IntAluPlugin_ALU_SEL)
      AluSel_ADD : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "ADD  ";
      AluSel_SHIFT : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "SHIFT";
      AluSel_SLT : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "SLT  ";
      AluSel_XOR_1 : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "XOR_1";
      AluSel_OR_1 : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "OR_1 ";
      AluSel_AND_1 : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "AND_1";
      default : pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_string = "?????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl2_down_SrcPlugin_SRC1_SEL)
      Src1Sel_RF : pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "RF  ";
      Src1Sel_ZERO : pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "ZERO";
      Src1Sel_PC : pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "PC  ";
      default : pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl2_down_Decode_IMM_TYPE)
      ImmType_NONE : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "NONE";
      ImmType_I : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "I   ";
      ImmType_S : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "S   ";
      ImmType_B : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "B   ";
      ImmType_U : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "U   ";
      ImmType_J : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "J   ";
      default : pipeline_ctrl2_down_Decode_IMM_TYPE_string = "????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl3_down_SrcPlugin_SRC1_SEL)
      Src1Sel_RF : pipeline_ctrl3_down_SrcPlugin_SRC1_SEL_string = "RF  ";
      Src1Sel_ZERO : pipeline_ctrl3_down_SrcPlugin_SRC1_SEL_string = "ZERO";
      Src1Sel_PC : pipeline_ctrl3_down_SrcPlugin_SRC1_SEL_string = "PC  ";
      default : pipeline_ctrl3_down_SrcPlugin_SRC1_SEL_string = "????";
    endcase
  end
  always @(*) begin
    case(pipeline_ctrl4_down_IntAluPlugin_ALU_SEL)
      AluSel_ADD : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "ADD  ";
      AluSel_SHIFT : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "SHIFT";
      AluSel_SLT : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "SLT  ";
      AluSel_XOR_1 : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "XOR_1";
      AluSel_OR_1 : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "OR_1 ";
      AluSel_AND_1 : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "AND_1";
      default : pipeline_ctrl4_down_IntAluPlugin_ALU_SEL_string = "?????";
    endcase
  end
  always @(*) begin
    case(FetchPlugin_logic_iBus_a_payload_opcode)
      A_PUT_FULL_DATA : FetchPlugin_logic_iBus_a_payload_opcode_string = "PUT_FULL_DATA   ";
      A_PUT_PARTIAL_DATA : FetchPlugin_logic_iBus_a_payload_opcode_string = "PUT_PARTIAL_DATA";
      A_GET : FetchPlugin_logic_iBus_a_payload_opcode_string = "GET             ";
      A_ACQUIRE_BLOCK : FetchPlugin_logic_iBus_a_payload_opcode_string = "ACQUIRE_BLOCK   ";
      A_ACQUIRE_PERM : FetchPlugin_logic_iBus_a_payload_opcode_string = "ACQUIRE_PERM    ";
      default : FetchPlugin_logic_iBus_a_payload_opcode_string = "????????????????";
    endcase
  end
  always @(*) begin
    case(FetchPlugin_logic_iBus_d_payload_opcode)
      D_ACCESS_ACK : FetchPlugin_logic_iBus_d_payload_opcode_string = "ACCESS_ACK     ";
      D_ACCESS_ACK_DATA : FetchPlugin_logic_iBus_d_payload_opcode_string = "ACCESS_ACK_DATA";
      D_GRANT : FetchPlugin_logic_iBus_d_payload_opcode_string = "GRANT          ";
      D_GRANT_DATA : FetchPlugin_logic_iBus_d_payload_opcode_string = "GRANT_DATA     ";
      D_RELEASE_ACK : FetchPlugin_logic_iBus_d_payload_opcode_string = "RELEASE_ACK    ";
      default : FetchPlugin_logic_iBus_d_payload_opcode_string = "???????????????";
    endcase
  end
  always @(*) begin
    case(DecoderPlugin_logic_decoder_immType)
      ImmType_NONE : DecoderPlugin_logic_decoder_immType_string = "NONE";
      ImmType_I : DecoderPlugin_logic_decoder_immType_string = "I   ";
      ImmType_S : DecoderPlugin_logic_decoder_immType_string = "S   ";
      ImmType_B : DecoderPlugin_logic_decoder_immType_string = "B   ";
      ImmType_U : DecoderPlugin_logic_decoder_immType_string = "U   ";
      ImmType_J : DecoderPlugin_logic_decoder_immType_string = "J   ";
      default : DecoderPlugin_logic_decoder_immType_string = "????";
    endcase
  end
  always @(*) begin
    case(_zz_DecoderPlugin_logic_decoder_immType)
      ImmType_NONE : _zz_DecoderPlugin_logic_decoder_immType_string = "NONE";
      ImmType_I : _zz_DecoderPlugin_logic_decoder_immType_string = "I   ";
      ImmType_S : _zz_DecoderPlugin_logic_decoder_immType_string = "S   ";
      ImmType_B : _zz_DecoderPlugin_logic_decoder_immType_string = "B   ";
      ImmType_U : _zz_DecoderPlugin_logic_decoder_immType_string = "U   ";
      ImmType_J : _zz_DecoderPlugin_logic_decoder_immType_string = "J   ";
      default : _zz_DecoderPlugin_logic_decoder_immType_string = "????";
    endcase
  end
  always @(*) begin
    case(_zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL)
      Src1Sel_RF : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "RF  ";
      Src1Sel_ZERO : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "ZERO";
      Src1Sel_PC : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "PC  ";
      default : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_string = "????";
    endcase
  end
  always @(*) begin
    case(_zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1)
      Src1Sel_RF : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1_string = "RF  ";
      Src1Sel_ZERO : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1_string = "ZERO";
      Src1Sel_PC : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1_string = "PC  ";
      default : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1_string = "????";
    endcase
  end
  always @(*) begin
    case(_zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2)
      Src1Sel_RF : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2_string = "RF  ";
      Src1Sel_ZERO : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2_string = "ZERO";
      Src1Sel_PC : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2_string = "PC  ";
      default : _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2_string = "????";
    endcase
  end
  always @(*) begin
    case(_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1)
      AluSel_ADD : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "ADD  ";
      AluSel_SHIFT : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "SHIFT";
      AluSel_SLT : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "SLT  ";
      AluSel_XOR_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "XOR_1";
      AluSel_OR_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "OR_1 ";
      AluSel_AND_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "AND_1";
      default : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1_string = "?????";
    endcase
  end
  always @(*) begin
    case(_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2)
      AluSel_ADD : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "ADD  ";
      AluSel_SHIFT : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "SHIFT";
      AluSel_SLT : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "SLT  ";
      AluSel_XOR_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "XOR_1";
      AluSel_OR_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "OR_1 ";
      AluSel_AND_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "AND_1";
      default : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_string = "?????";
    endcase
  end
  always @(*) begin
    case(_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3)
      AluSel_ADD : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "ADD  ";
      AluSel_SHIFT : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "SHIFT";
      AluSel_SLT : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "SLT  ";
      AluSel_XOR_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "XOR_1";
      AluSel_OR_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "OR_1 ";
      AluSel_AND_1 : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "AND_1";
      default : _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3_string = "?????";
    endcase
  end
  `endif

  assign PcPlugin_logic_predict_valid = 1'b0;
  assign PcPlugin_logic_predict_payload = 32'h0;
  assign pipeline_ctrl0_up_valid = 1'b1;
  assign pipeline_ctrl0_up_PC = PcPlugin_logic_pcReg;
  assign PcPlugin_logic_fetcher_predictedNext = (PcPlugin_logic_predict_valid ? PcPlugin_logic_predict_payload : _zz_PcPlugin_logic_fetcher_predictedNext);
  assign pipeline_ctrl0_up_Fetch_NEXT_PC_PRED = PcPlugin_logic_fetcher_predictedNext;
  assign pipeline_ctrl0_up_Fetch_PREDICTED_TAKEN = PcPlugin_logic_predict_valid;
  always @(*) begin
    FetchPlugin_logic_buffer_reserveId_willIncrement = 1'b0;
    if(pipeline_ctrl0_up_isMoving) begin
      FetchPlugin_logic_buffer_reserveId_willIncrement = 1'b1;
    end
  end

  assign FetchPlugin_logic_buffer_reserveId_willDecrement = 1'b0;
  assign FetchPlugin_logic_buffer_reserveId_willClear = 1'b0;
  assign FetchPlugin_logic_buffer_reserveId_willLoad = 1'b0;
  assign FetchPlugin_logic_buffer_reserveId_willOverflowIfInc = (FetchPlugin_logic_buffer_reserveId_value == 1'b1);
  assign FetchPlugin_logic_buffer_reserveId_willUnderflowIfDec = (FetchPlugin_logic_buffer_reserveId_value == 1'b0);
  assign FetchPlugin_logic_buffer_reserveId_willOverflow = (FetchPlugin_logic_buffer_reserveId_willOverflowIfInc && FetchPlugin_logic_buffer_reserveId_willIncrement);
  always @(*) begin
    FetchPlugin_logic_buffer_reserveId_valueNext = (FetchPlugin_logic_buffer_reserveId_value + FetchPlugin_logic_buffer_reserveId_willIncrement);
    if(FetchPlugin_logic_buffer_reserveId_willClear) begin
      FetchPlugin_logic_buffer_reserveId_valueNext = 1'b0;
    end
  end

  assign FetchPlugin_logic_buffer_reserveId_willUnderflow = (FetchPlugin_logic_buffer_reserveId_willUnderflowIfDec && FetchPlugin_logic_buffer_reserveId_willDecrement);
  assign FetchPlugin_logic_iBus_d_ready = 1'b1;
  assign FetchPlugin_logic_iBus_d_fire = (FetchPlugin_logic_iBus_d_valid && FetchPlugin_logic_iBus_d_ready);
  assign _zz_1 = ({1'd0,1'b1} <<< FetchPlugin_logic_iBus_d_payload_source);
  assign _zz_2 = ({1'd0,1'b1} <<< FetchPlugin_logic_iBus_d_payload_source);
  assign FetchPlugin_logic_fork_full = _zz_FetchPlugin_logic_fork_full;
  assign _zz_3 = ({1'd0,1'b1} <<< FetchPlugin_logic_buffer_reserveId_value);
  assign _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127 = 1'b1;
  assign _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_3 = _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_2;
  assign _zz_FetchPlugin_logic_fork_stream_valid = ((pipeline_ctrl0_up_isValid && (! _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_3)) && _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127);
  assign pipeline_ctrl0_haltRequest_CtrlLink_l127 = (((! _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_3) && (! _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_1)) && _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127);
  assign _zz_FetchPlugin_logic_fork_stream_valid_1 = (! FetchPlugin_logic_fork_full);
  assign FetchPlugin_logic_fork_stream_valid = (_zz_FetchPlugin_logic_fork_stream_valid && _zz_FetchPlugin_logic_fork_stream_valid_1);
  assign _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_1 = (FetchPlugin_logic_fork_stream_ready && _zz_FetchPlugin_logic_fork_stream_valid_1);
  assign FetchPlugin_logic_iBus_a_valid = FetchPlugin_logic_fork_stream_valid;
  assign FetchPlugin_logic_fork_stream_ready = FetchPlugin_logic_iBus_a_ready;
  assign FetchPlugin_logic_iBus_a_payload_opcode = A_GET;
  assign FetchPlugin_logic_iBus_a_payload_param = 3'b000;
  assign FetchPlugin_logic_iBus_a_payload_source = FetchPlugin_logic_buffer_reserveId_value;
  assign FetchPlugin_logic_iBus_a_payload_size = 2'b10;
  assign FetchPlugin_logic_iBus_a_payload_address = pipeline_ctrl0_down_PC;
  assign pipeline_ctrl0_down_FetchPlugin_logic_ID = FetchPlugin_logic_buffer_reserveId_value;
  assign FetchPlugin_logic_iBus_a_fire = (FetchPlugin_logic_iBus_a_valid && FetchPlugin_logic_iBus_a_ready);
  assign FetchPlugin_logic_join_bypass = (FetchPlugin_logic_iBus_d_fire && (FetchPlugin_logic_iBus_d_payload_source == pipeline_ctrl1_down_FetchPlugin_logic_ID));
  assign FetchPlugin_logic_join_ready = ((! _zz_FetchPlugin_logic_join_ready) || FetchPlugin_logic_join_bypass);
  assign pipeline_ctrl1_down_Fetch_WORD = (FetchPlugin_logic_join_bypass ? FetchPlugin_logic_iBus_d_payload_data : _zz_pipeline_ctrl1_down_Fetch_WORD);
  assign pipeline_ctrl1_haltRequest_FetchPlugin_l97 = (pipeline_ctrl1_up_isValid && (! FetchPlugin_logic_join_ready));
  assign FetchPlugin_logic_join_dbgFiring = pipeline_ctrl1_down_isFiring;
  assign FetchPlugin_logic_join_dbgPc = pipeline_ctrl1_down_PC;
  assign FetchPlugin_logic_join_dbgWord = pipeline_ctrl1_down_Fetch_WORD;
  assign pipeline_ctrl3_down_Execute_RS1_RAW = ((pipeline_ctrl3_down_Decode_RS1 == 5'h0) ? 32'h0 : RegFilePlugin_logic_regs_spinal_port0);
  assign pipeline_ctrl3_down_Execute_RS2_RAW = ((pipeline_ctrl3_down_Decode_RS2 == 5'h0) ? 32'h0 : RegFilePlugin_logic_regs_spinal_port1);
  assign RegFilePlugin_logic_forward_srcA_rd = pipeline_ctrl4_down_Decode_RD;
  assign RegFilePlugin_logic_forward_srcA_cheap = (pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD && (pipeline_ctrl4_down_IntAluPlugin_ALU_SEL == AluSel_ADD));
  assign RegFilePlugin_logic_forward_srcA_data = pipeline_ctrl4_down_Execute_ALU_FAST;
  assign RegFilePlugin_logic_forward_srcA_valid = ((pipeline_ctrl4_up_isValid && RegFilePlugin_logic_forward_srcA_cheap) && (RegFilePlugin_logic_forward_srcA_rd != 5'h0));
  assign RegFilePlugin_logic_forward_srcB_rd = pipeline_ctrl5_down_Decode_RD;
  assign RegFilePlugin_logic_forward_srcB_data = pipeline_ctrl5_down_Execute_RD_DATA;
  assign RegFilePlugin_logic_forward_srcB_valid = ((pipeline_ctrl5_up_isValid && pipeline_ctrl5_down_Execute_RD_WRITE) && (RegFilePlugin_logic_forward_srcB_rd != 5'h0));
  assign pipeline_ctrl3_down_Execute_RS1_DATA = (((RegFilePlugin_logic_forward_srcA_valid && (pipeline_ctrl3_down_Decode_RS1 != 5'h0)) && (pipeline_ctrl3_down_Decode_RS1 == RegFilePlugin_logic_forward_srcA_rd)) ? RegFilePlugin_logic_forward_srcA_data : (((RegFilePlugin_logic_forward_srcB_valid && (pipeline_ctrl3_down_Decode_RS1 != 5'h0)) && (pipeline_ctrl3_down_Decode_RS1 == RegFilePlugin_logic_forward_srcB_rd)) ? RegFilePlugin_logic_forward_srcB_data : pipeline_ctrl3_down_Execute_RS1_RAW));
  assign pipeline_ctrl3_down_Execute_RS2_DATA = (((RegFilePlugin_logic_forward_srcA_valid && (pipeline_ctrl3_down_Decode_RS2 != 5'h0)) && (pipeline_ctrl3_down_Decode_RS2 == RegFilePlugin_logic_forward_srcA_rd)) ? RegFilePlugin_logic_forward_srcA_data : (((RegFilePlugin_logic_forward_srcB_valid && (pipeline_ctrl3_down_Decode_RS2 != 5'h0)) && (pipeline_ctrl3_down_Decode_RS2 == RegFilePlugin_logic_forward_srcB_rd)) ? RegFilePlugin_logic_forward_srcB_data : pipeline_ctrl3_down_Execute_RS2_RAW));
  assign RegFilePlugin_logic_forward_prod_cheap = (pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD && (pipeline_ctrl4_down_IntAluPlugin_ALU_SEL == AluSel_ADD));
  assign RegFilePlugin_logic_forward_prod_blocks = (((pipeline_ctrl4_up_isValid && pipeline_ctrl4_down_Execute_RD_WRITE) && (pipeline_ctrl4_down_Decode_RD != 5'h0)) && (! RegFilePlugin_logic_forward_prod_cheap));
  assign pipeline_ctrl3_haltRequest_RegFilePlugin_l119 = (RegFilePlugin_logic_forward_prod_blocks && (((pipeline_ctrl3_down_Decode_RS1 != 5'h0) && (pipeline_ctrl3_down_Decode_RS1 == pipeline_ctrl4_down_Decode_RD)) || ((pipeline_ctrl3_down_Decode_RS2 != 5'h0) && (pipeline_ctrl3_down_Decode_RS2 == pipeline_ctrl4_down_Decode_RD))));
  assign RegFilePlugin_logic_exec_doWrite = ((pipeline_ctrl4_down_isFiring && pipeline_ctrl4_down_Execute_RD_WRITE) && (pipeline_ctrl4_down_Decode_RD != 5'h0));
  assign RegFilePlugin_logic_exec_dbgFiring = pipeline_ctrl4_down_isFiring;
  assign RegFilePlugin_logic_exec_dbgPc = pipeline_ctrl4_down_PC;
  assign RegFilePlugin_logic_exec_dbgInstr = pipeline_ctrl4_down_Fetch_WORD;
  assign RegFilePlugin_logic_exec_dbgRd = pipeline_ctrl4_down_Decode_RD;
  assign RegFilePlugin_logic_exec_dbgRdData = pipeline_ctrl4_down_Execute_RD_DATA_DBG;
  assign RegFilePlugin_logic_exec_dbgWrite = RegFilePlugin_logic_exec_doWrite;
  assign RegFilePlugin_logic_write_doWrite = ((pipeline_ctrl5_down_isFiring && pipeline_ctrl5_down_Execute_RD_WRITE) && (pipeline_ctrl5_down_Decode_RD != 5'h0));
  assign SrcPlugin_logic_select_rs1 = pipeline_ctrl3_down_Execute_RS1_DATA;
  assign SrcPlugin_logic_select_rs2 = pipeline_ctrl3_down_Execute_RS2_DATA;
  assign SrcPlugin_logic_select_imm = pipeline_ctrl3_down_Decode_IMM;
  assign SrcPlugin_logic_select_pc = pipeline_ctrl3_down_PC;
  always @(*) begin
    pipeline_ctrl3_down_Execute_SRC1 = SrcPlugin_logic_select_rs1;
    case(pipeline_ctrl3_down_SrcPlugin_SRC1_SEL)
      Src1Sel_ZERO : begin
        pipeline_ctrl3_down_Execute_SRC1 = 32'h0;
      end
      Src1Sel_PC : begin
        pipeline_ctrl3_down_Execute_SRC1 = SrcPlugin_logic_select_pc;
      end
      default : begin
        pipeline_ctrl3_down_Execute_SRC1 = SrcPlugin_logic_select_rs1;
      end
    endcase
  end

  assign pipeline_ctrl3_down_Execute_SRC2 = (pipeline_ctrl3_down_SrcPlugin_SRC2_RS2 ? SrcPlugin_logic_select_rs2 : SrcPlugin_logic_select_imm);
  assign SrcPlugin_logic_src_addSub = (pipeline_ctrl4_down_SrcPlugin_DO_SUB ? _zz_SrcPlugin_logic_src_addSub : _zz_SrcPlugin_logic_src_addSub_1);
  assign pipeline_ctrl4_down_Execute_ADD_SUB = SrcPlugin_logic_src_addSub;
  assign pipeline_ctrl4_down_Execute_LESS = (pipeline_ctrl4_down_SrcPlugin_CMP_UNSIGNED ? (pipeline_ctrl4_down_Execute_SRC1 < pipeline_ctrl4_down_Execute_SRC2) : ($signed(pipeline_ctrl4_down_Execute_SRC1) < $signed(pipeline_ctrl4_down_Execute_SRC2)));
  assign pipeline_ctrl4_down_Execute_EQ = ($signed(pipeline_ctrl4_down_Execute_SRC1) == $signed(pipeline_ctrl4_down_Execute_SRC2));
  assign IntAluPlugin_logic_alu_sltResult = _zz_IntAluPlugin_logic_alu_sltResult;
  assign IntAluPlugin_logic_alu_shamt = _zz_IntAluPlugin_logic_alu_shamt;
  assign IntAluPlugin_logic_alu_shiftLeft = _zz_IntAluPlugin_logic_alu_shiftLeft;
  assign IntAluPlugin_logic_alu_shiftRightL = _zz_IntAluPlugin_logic_alu_shiftRightL;
  assign IntAluPlugin_logic_alu_shiftRightA = ($signed(pipeline_ctrl4_down_Execute_SRC1) >>> IntAluPlugin_logic_alu_shamt);
  assign IntAluPlugin_logic_alu_shiftResult = (pipeline_ctrl4_down_IntAluPlugin_SHIFT_LEFT ? IntAluPlugin_logic_alu_shiftLeft : _zz_IntAluPlugin_logic_alu_shiftResult);
  always @(*) begin
    IntAluPlugin_logic_alu_result = pipeline_ctrl4_down_Execute_ADD_SUB;
    case(pipeline_ctrl4_down_IntAluPlugin_ALU_SEL)
      AluSel_ADD : begin
        IntAluPlugin_logic_alu_result = pipeline_ctrl4_down_Execute_ADD_SUB;
      end
      AluSel_SHIFT : begin
        IntAluPlugin_logic_alu_result = IntAluPlugin_logic_alu_shiftResult;
      end
      AluSel_SLT : begin
        IntAluPlugin_logic_alu_result = IntAluPlugin_logic_alu_sltResult;
      end
      AluSel_XOR_1 : begin
        IntAluPlugin_logic_alu_result = (pipeline_ctrl4_down_Execute_SRC1 ^ pipeline_ctrl4_down_Execute_SRC2);
      end
      AluSel_OR_1 : begin
        IntAluPlugin_logic_alu_result = (pipeline_ctrl4_down_Execute_SRC1 | pipeline_ctrl4_down_Execute_SRC2);
      end
      default : begin
        IntAluPlugin_logic_alu_result = (pipeline_ctrl4_down_Execute_SRC1 & pipeline_ctrl4_down_Execute_SRC2);
      end
    endcase
  end

  assign pipeline_ctrl4_down_Execute_ALU_RESULT = IntAluPlugin_logic_alu_result;
  assign IntAluPlugin_logic_alu_fast = pipeline_ctrl4_down_Execute_ADD_SUB;
  assign pipeline_ctrl4_down_Execute_ALU_FAST = IntAluPlugin_logic_alu_fast;
  assign BranchPlugin_logic_br_isCfi = ((pipeline_ctrl4_down_BranchPlugin_IS_BRANCH || pipeline_ctrl4_down_BranchPlugin_IS_JAL) || pipeline_ctrl4_down_BranchPlugin_IS_JALR);
  always @(*) begin
    BranchPlugin_logic_br_cond = 1'b0;
    case(pipeline_ctrl4_down_Decode_FUNCT3)
      3'b000 : begin
        BranchPlugin_logic_br_cond = pipeline_ctrl4_down_Execute_EQ;
      end
      3'b001 : begin
        BranchPlugin_logic_br_cond = (! pipeline_ctrl4_down_Execute_EQ);
      end
      3'b100 : begin
        BranchPlugin_logic_br_cond = pipeline_ctrl4_down_Execute_LESS;
      end
      3'b101 : begin
        BranchPlugin_logic_br_cond = (! pipeline_ctrl4_down_Execute_LESS);
      end
      3'b110 : begin
        BranchPlugin_logic_br_cond = pipeline_ctrl4_down_Execute_LESS;
      end
      3'b111 : begin
        BranchPlugin_logic_br_cond = (! pipeline_ctrl4_down_Execute_LESS);
      end
      default : begin
      end
    endcase
  end

  assign BranchPlugin_logic_br_take = ((pipeline_ctrl4_down_BranchPlugin_IS_JAL || pipeline_ctrl4_down_BranchPlugin_IS_JALR) || (pipeline_ctrl4_down_BranchPlugin_IS_BRANCH && BranchPlugin_logic_br_cond));
  assign BranchPlugin_logic_br_jalrTarget = pipeline_ctrl4_down_Execute_ADD_SUB;
  always @(*) begin
    BranchPlugin_logic_br_jalrAligned = BranchPlugin_logic_br_jalrTarget;
    BranchPlugin_logic_br_jalrAligned[0] = 1'b0;
  end

  assign BranchPlugin_logic_br_targetAligned = (pipeline_ctrl4_down_BranchPlugin_IS_JALR ? BranchPlugin_logic_br_jalrAligned : pipeline_ctrl4_down_Execute_BRANCH_TARGET);
  assign BranchPlugin_logic_br_seqNext = (pipeline_ctrl4_down_PC + 32'h00000004);
  assign pipeline_ctrl4_down_Execute_LINK_PC = BranchPlugin_logic_br_seqNext;
  assign pipeline_ctrl4_down_Execute_TAKE = BranchPlugin_logic_br_take;
  assign pipeline_ctrl4_down_Execute_TARGET_ALIGNED = BranchPlugin_logic_br_targetAligned;
  assign pipeline_ctrl4_down_Execute_BAD_TARGET = (pipeline_ctrl4_down_Fetch_NEXT_PC_PRED != BranchPlugin_logic_br_targetAligned);
  assign BranchPlugin_logic_br_cmdValid = (pipeline_ctrl4_down_isFiring && BranchPlugin_logic_br_isCfi);
  assign BranchPlugin_logic_act_mispredict = ((pipeline_ctrl5_down_isFiring && ((pipeline_ctrl5_down_BranchPlugin_IS_BRANCH || pipeline_ctrl5_down_BranchPlugin_IS_JAL) || pipeline_ctrl5_down_BranchPlugin_IS_JALR)) && ((pipeline_ctrl5_down_Fetch_PREDICTED_TAKEN != pipeline_ctrl5_down_Execute_TAKE) || (pipeline_ctrl5_down_Execute_TAKE && pipeline_ctrl5_down_Execute_BAD_TARGET)));
  assign BranchPlugin_logic_redirect_valid = BranchPlugin_logic_act_mispredict;
  assign BranchPlugin_logic_redirect_payload = (pipeline_ctrl5_down_Execute_TAKE ? pipeline_ctrl5_down_Execute_TARGET_ALIGNED : pipeline_ctrl5_down_Execute_LINK_PC);
  assign pipeline_ctrl0_throwWhen_PipelinePlugin_l74 = BranchPlugin_logic_act_mispredict;
  assign pipeline_ctrl1_throwWhen_PipelinePlugin_l74 = BranchPlugin_logic_act_mispredict;
  assign pipeline_ctrl2_throwWhen_PipelinePlugin_l74 = BranchPlugin_logic_act_mispredict;
  assign pipeline_ctrl3_throwWhen_PipelinePlugin_l74 = BranchPlugin_logic_act_mispredict;
  assign pipeline_ctrl4_throwWhen_PipelinePlugin_l74 = BranchPlugin_logic_act_mispredict;
  assign pipeline_skid1_throwWhen_PipelinePlugin_l55 = BranchPlugin_logic_act_mispredict;
  assign BranchPlugin_logic_act_dbgMispredict = BranchPlugin_logic_act_mispredict;
  assign pipeline_ctrl3_down_Execute_BRANCH_TARGET = _zz_pipeline_ctrl3_down_Execute_BRANCH_TARGET;
  assign LsuPlugin_logic_lsu_active = ((pipeline_ctrl4_up_isValid && (! pipeline_ctrl4_up_isCancel)) && (pipeline_ctrl4_down_LsuPlugin_IS_LOAD || pipeline_ctrl4_down_LsuPlugin_IS_STORE));
  assign LsuPlugin_logic_lsu_rspNow = (LsuPlugin_logic_lsu_rspGot || LsuPlugin_logic_dBus_rsp_valid);
  assign LsuPlugin_logic_dBus_cmd_fire = (LsuPlugin_logic_dBus_cmd_valid && LsuPlugin_logic_dBus_cmd_ready);
  assign LsuPlugin_logic_lsu_haltActive = (pipeline_ctrl4_up_isValid && (pipeline_ctrl4_down_LsuPlugin_IS_LOAD || pipeline_ctrl4_down_LsuPlugin_IS_STORE));
  assign pipeline_ctrl4_haltRequest_LsuPlugin_l92 = (LsuPlugin_logic_lsu_haltActive && (! LsuPlugin_logic_lsu_rspNow));
  assign LsuPlugin_logic_lsu_first = (LsuPlugin_logic_lsu_active && (! LsuPlugin_logic_lsu_latched));
  assign LsuPlugin_logic_lsu_liveAddr = pipeline_ctrl4_down_Execute_ADD_SUB;
  assign LsuPlugin_logic_lsu_snapSel = (! LsuPlugin_logic_lsu_latched);
  assign LsuPlugin_logic_lsu_addr = (LsuPlugin_logic_lsu_snapSel ? LsuPlugin_logic_lsu_liveAddr : LsuPlugin_logic_lsu_addrReg);
  assign LsuPlugin_logic_lsu_rawStore = (LsuPlugin_logic_lsu_snapSel ? pipeline_ctrl4_down_Execute_RS2_DATA : LsuPlugin_logic_lsu_storeDataReg);
  assign LsuPlugin_logic_lsu_byteOff = LsuPlugin_logic_lsu_addr[1 : 0];
  assign LsuPlugin_logic_lsu_shift = ({3'd0,LsuPlugin_logic_lsu_byteOff} <<< 2'd3);
  assign LsuPlugin_logic_lsu_loadShift = ({3'd0,LsuPlugin_logic_lsu_addrReg[1 : 0]} <<< 2'd3);
  assign switch_LsuPlugin_l138 = pipeline_ctrl4_down_Decode_FUNCT3[1 : 0];
  always @(*) begin
    case(switch_LsuPlugin_l138)
      2'b00 : begin
        LsuPlugin_logic_lsu_sizeBytes = 4'b0001;
      end
      2'b01 : begin
        LsuPlugin_logic_lsu_sizeBytes = 4'b0011;
      end
      default : begin
        LsuPlugin_logic_lsu_sizeBytes = 4'b1111;
      end
    endcase
  end

  assign LsuPlugin_logic_lsu_fullMask = 4'b1111;
  assign LsuPlugin_logic_lsu_storeData = (LsuPlugin_logic_lsu_rawStore <<< LsuPlugin_logic_lsu_shift);
  assign LsuPlugin_logic_dBus_cmd_valid = (LsuPlugin_logic_lsu_active && (! LsuPlugin_logic_lsu_cmdSent));
  assign LsuPlugin_logic_dBus_cmd_payload_write = pipeline_ctrl4_down_LsuPlugin_IS_STORE;
  assign LsuPlugin_logic_dBus_cmd_payload_address = (LsuPlugin_logic_lsu_addr & (~ 32'h00000003));
  assign LsuPlugin_logic_dBus_cmd_payload_mask = (pipeline_ctrl4_down_LsuPlugin_IS_STORE ? _zz_LsuPlugin_logic_dBus_cmd_payload_mask : LsuPlugin_logic_lsu_fullMask);
  assign LsuPlugin_logic_dBus_cmd_payload_data = LsuPlugin_logic_lsu_storeData;
  assign LsuPlugin_logic_lsu_word = (LsuPlugin_logic_lsu_rspGot ? LsuPlugin_logic_lsu_rspData : LsuPlugin_logic_dBus_rsp_payload_data);
  assign LsuPlugin_logic_lsu_shifted = (LsuPlugin_logic_lsu_word >>> LsuPlugin_logic_lsu_loadShift);
  assign LsuPlugin_logic_lsu_byte = LsuPlugin_logic_lsu_shifted[7 : 0];
  assign LsuPlugin_logic_lsu_half = LsuPlugin_logic_lsu_shifted[15 : 0];
  always @(*) begin
    LsuPlugin_logic_lsu_loaded = LsuPlugin_logic_lsu_shifted;
    case(pipeline_ctrl4_down_Decode_FUNCT3)
      3'b000 : begin
        LsuPlugin_logic_lsu_loaded = _zz_LsuPlugin_logic_lsu_loaded;
      end
      3'b001 : begin
        LsuPlugin_logic_lsu_loaded = _zz_LsuPlugin_logic_lsu_loaded_2;
      end
      3'b100 : begin
        LsuPlugin_logic_lsu_loaded = {24'd0, LsuPlugin_logic_lsu_byte};
      end
      3'b101 : begin
        LsuPlugin_logic_lsu_loaded = {16'd0, LsuPlugin_logic_lsu_half};
      end
      default : begin
      end
    endcase
  end

  assign pipeline_ctrl4_down_Execute_LOAD_DATA = LsuPlugin_logic_lsu_loaded;
  assign switch_LsuPlugin_l171 = pipeline_ctrl4_down_Decode_FUNCT3[1 : 0];
  always @(*) begin
    case(switch_LsuPlugin_l171)
      2'b00 : begin
        LsuPlugin_logic_lsu_nbytes = 3'b001;
      end
      2'b01 : begin
        LsuPlugin_logic_lsu_nbytes = 3'b010;
      end
      default : begin
        LsuPlugin_logic_lsu_nbytes = 3'b100;
      end
    endcase
  end

  assign LsuPlugin_logic_lsu_dbgMemValid = (pipeline_ctrl4_down_isFiring && LsuPlugin_logic_lsu_active);
  assign LsuPlugin_logic_lsu_dbgIsStore = pipeline_ctrl4_down_LsuPlugin_IS_STORE;
  assign LsuPlugin_logic_lsu_dbgAddr = LsuPlugin_logic_lsu_addr;
  assign LsuPlugin_logic_lsu_dbgSize = LsuPlugin_logic_lsu_nbytes;
  assign LsuPlugin_logic_lsu_dbgData = (pipeline_ctrl4_down_LsuPlugin_IS_STORE ? LsuPlugin_logic_lsu_rawStore : LsuPlugin_logic_lsu_loaded);
  assign CsrPlugin_logic_mstatusMpp = 2'b11;
  assign CsrPlugin_logic_mtval = 32'h0;
  assign CsrPlugin_logic_csr_addr = pipeline_ctrl4_up_Fetch_WORD[31 : 20];
  assign CsrPlugin_logic_csr_rs1Idx = pipeline_ctrl4_up_Fetch_WORD[19 : 15];
  assign CsrPlugin_logic_csr_zimm = _zz_CsrPlugin_logic_csr_zimm;
  assign CsrPlugin_logic_csr_isIllegal = (! pipeline_ctrl4_down_Decode_LEGAL);
  always @(*) begin
    CsrPlugin_logic_csr_mstatusRead = 32'h0;
    CsrPlugin_logic_csr_mstatusRead[3] = CsrPlugin_logic_mstatusMie;
    CsrPlugin_logic_csr_mstatusRead[7] = CsrPlugin_logic_mstatusMpie;
    CsrPlugin_logic_csr_mstatusRead[12 : 11] = CsrPlugin_logic_mstatusMpp;
  end

  always @(*) begin
    CsrPlugin_logic_csr_rdValue = 32'h0;
    case(CsrPlugin_logic_csr_addr)
      12'h300 : begin
        CsrPlugin_logic_csr_rdValue = CsrPlugin_logic_csr_mstatusRead;
      end
      12'h305 : begin
        CsrPlugin_logic_csr_rdValue = CsrPlugin_logic_mtvec;
      end
      12'h341 : begin
        CsrPlugin_logic_csr_rdValue = CsrPlugin_logic_mepc;
      end
      12'h342 : begin
        CsrPlugin_logic_csr_rdValue = CsrPlugin_logic_mcause;
      end
      12'h340 : begin
        CsrPlugin_logic_csr_rdValue = CsrPlugin_logic_mscratch;
      end
      12'h304 : begin
        CsrPlugin_logic_csr_rdValue = CsrPlugin_logic_mie;
      end
      default : begin
      end
    endcase
  end

  assign CsrPlugin_logic_csr_src = (pipeline_ctrl4_down_Decode_FUNCT3[2] ? CsrPlugin_logic_csr_zimm : pipeline_ctrl4_down_Execute_RS1_DATA);
  assign switch_CsrPlugin_l146 = pipeline_ctrl4_down_Decode_FUNCT3[1 : 0];
  always @(*) begin
    case(switch_CsrPlugin_l146)
      2'b01 : begin
        CsrPlugin_logic_csr_nextValue = CsrPlugin_logic_csr_src;
      end
      2'b10 : begin
        CsrPlugin_logic_csr_nextValue = (CsrPlugin_logic_csr_rdValue | CsrPlugin_logic_csr_src);
      end
      default : begin
        CsrPlugin_logic_csr_nextValue = (CsrPlugin_logic_csr_rdValue & (~ CsrPlugin_logic_csr_src));
      end
    endcase
  end

  assign CsrPlugin_logic_csr_writeEn = ((pipeline_ctrl4_down_CsrPlugin_IS_CSR && pipeline_ctrl4_down_isFiring) && ((pipeline_ctrl4_down_Decode_FUNCT3[1 : 0] == 2'b01) || (CsrPlugin_logic_csr_rs1Idx != 5'h0)));
  assign when_CsrPlugin_l180 = (CsrPlugin_logic_csr_writeEn && (CsrPlugin_logic_csr_addr == 12'h300));
  assign when_CsrPlugin_l180_1 = (CsrPlugin_logic_csr_writeEn && (CsrPlugin_logic_csr_addr == 12'h305));
  assign when_CsrPlugin_l180_2 = (CsrPlugin_logic_csr_writeEn && (CsrPlugin_logic_csr_addr == 12'h341));
  assign when_CsrPlugin_l180_3 = (CsrPlugin_logic_csr_writeEn && (CsrPlugin_logic_csr_addr == 12'h342));
  assign when_CsrPlugin_l180_4 = (CsrPlugin_logic_csr_writeEn && (CsrPlugin_logic_csr_addr == 12'h340));
  assign when_CsrPlugin_l180_5 = (CsrPlugin_logic_csr_writeEn && (CsrPlugin_logic_csr_addr == 12'h304));
  assign pipeline_ctrl4_down_Execute_CSR_RD_DATA = CsrPlugin_logic_csr_rdValue;
  assign CsrPlugin_logic_csr_exception = (pipeline_ctrl4_down_isFiring && ((pipeline_ctrl4_down_CsrPlugin_IS_ECALL || pipeline_ctrl4_down_CsrPlugin_IS_EBREAK) || CsrPlugin_logic_csr_isIllegal));
  always @(*) begin
    if(CsrPlugin_logic_csr_isIllegal) begin
      CsrPlugin_logic_csr_cause = 4'b0010;
    end else begin
      if(pipeline_ctrl4_down_CsrPlugin_IS_EBREAK) begin
        CsrPlugin_logic_csr_cause = 4'b0011;
      end else begin
        CsrPlugin_logic_csr_cause = 4'b1011;
      end
    end
  end

  assign CsrPlugin_logic_csr_doMret = (pipeline_ctrl4_down_CsrPlugin_IS_MRET && pipeline_ctrl4_down_isFiring);
  assign CsrPlugin_logic_csr_doRedirect = (CsrPlugin_logic_csr_exception || CsrPlugin_logic_csr_doMret);
  assign CsrPlugin_logic_redirect_valid = CsrPlugin_logic_csr_doRedirect;
  assign CsrPlugin_logic_redirect_payload = (CsrPlugin_logic_csr_exception ? CsrPlugin_logic_mtvec : CsrPlugin_logic_mepc);
  assign pipeline_ctrl0_throwWhen_PipelinePlugin_l74_1 = CsrPlugin_logic_csr_doRedirect;
  assign pipeline_ctrl1_throwWhen_PipelinePlugin_l74_1 = CsrPlugin_logic_csr_doRedirect;
  assign pipeline_ctrl2_throwWhen_PipelinePlugin_l74_1 = CsrPlugin_logic_csr_doRedirect;
  assign pipeline_ctrl3_throwWhen_PipelinePlugin_l74_1 = CsrPlugin_logic_csr_doRedirect;
  assign pipeline_skid1_throwWhen_PipelinePlugin_l55_1 = CsrPlugin_logic_csr_doRedirect;
  assign CsrPlugin_logic_csr_dbgTrap = CsrPlugin_logic_csr_exception;
  assign CsrPlugin_logic_csr_dbgCause = CsrPlugin_logic_csr_cause;
  assign CsrPlugin_logic_csr_dbgCsrValid = (pipeline_ctrl4_down_CsrPlugin_IS_CSR && pipeline_ctrl4_down_isFiring);
  assign CsrPlugin_logic_csr_dbgCsrAddr = CsrPlugin_logic_csr_addr;
  assign CsrPlugin_logic_csr_dbgCsrWrite = CsrPlugin_logic_csr_writeEn;
  assign CsrPlugin_logic_csr_dbgCsrWdata = CsrPlugin_logic_csr_nextValue;
  assign CsrPlugin_logic_csr_dbgCsrRdata = CsrPlugin_logic_csr_rdValue;
  assign MulPlugin_logic_mul_active = ((pipeline_ctrl4_up_isValid && (! pipeline_ctrl4_up_isCancel)) && pipeline_ctrl4_down_MulPlugin_SEL_MUL);
  assign MulPlugin_logic_mul_busy = (MulPlugin_logic_mul_counter != 3'b100);
  assign when_MulPlugin_l84 = (MulPlugin_logic_mul_active && MulPlugin_logic_mul_busy);
  assign MulPlugin_logic_mul_haltActive = (pipeline_ctrl4_up_isValid && pipeline_ctrl4_down_MulPlugin_SEL_MUL);
  assign pipeline_ctrl4_haltRequest_MulPlugin_l90 = (MulPlugin_logic_mul_haltActive && MulPlugin_logic_mul_busy);
  assign MulPlugin_logic_mul_first = (MulPlugin_logic_mul_active && (MulPlugin_logic_mul_counter == 3'b001));
  assign MulPlugin_logic_mul_second = (MulPlugin_logic_mul_active && (MulPlugin_logic_mul_counter == 3'b010));
  assign MulPlugin_logic_mul_third = (MulPlugin_logic_mul_active && (MulPlugin_logic_mul_counter == 3'b011));
  assign MulPlugin_logic_mul_capture = (MulPlugin_logic_mul_active && (MulPlugin_logic_mul_counter == 3'b000));
  assign MulPlugin_logic_mul_high = (pipeline_ctrl4_down_Decode_FUNCT3 != 3'b000);
  assign MulPlugin_logic_mul_rs1Signed = (pipeline_ctrl4_down_Decode_FUNCT3 != 3'b011);
  assign MulPlugin_logic_mul_rs2Signed = (! pipeline_ctrl4_down_Decode_FUNCT3[1]);
  assign MulPlugin_logic_mul_op1c = {(MulPlugin_logic_mul_rs1Signed && pipeline_ctrl4_down_Execute_RS1_DATA[31]),pipeline_ctrl4_down_Execute_RS1_DATA};
  assign MulPlugin_logic_mul_op2c = {(MulPlugin_logic_mul_rs2Signed && pipeline_ctrl4_down_Execute_RS2_DATA[31]),pipeline_ctrl4_down_Execute_RS2_DATA};
  assign MulPlugin_logic_mul_a1Lo = {1'b0,MulPlugin_logic_mul_op1[16 : 0]};
  assign MulPlugin_logic_mul_a1Hi = MulPlugin_logic_mul_op1[32 : 17];
  assign MulPlugin_logic_mul_a2Lo = {1'b0,MulPlugin_logic_mul_op2[16 : 0]};
  assign MulPlugin_logic_mul_a2Hi = MulPlugin_logic_mul_op2[32 : 17];
  assign MulPlugin_logic_mul_pBits = MulPlugin_logic_mul_product;
  assign pipeline_ctrl4_down_MulPlugin_MUL_RD_DATA = (MulPlugin_logic_mul_high ? MulPlugin_logic_mul_pBits[63 : 32] : MulPlugin_logic_mul_pBits[31 : 0]);
  assign BitExtPlugin_logic_ex_op = pipeline_ctrl4_down_BitExtPlugin_BEXT_OP;
  assign BitExtPlugin_logic_ex_shI = pipeline_ctrl4_down_Fetch_WORD[24 : 20];
  assign BitExtPlugin_logic_ex_shR = pipeline_ctrl4_down_Execute_RS2_DATA[4 : 0];
  assign BitExtPlugin_logic_ex_imm = (((((BitExtPlugin_logic_ex_op == 5'h06) || (BitExtPlugin_logic_ex_op == 5'h07)) || (BitExtPlugin_logic_ex_op == 5'h08)) || (BitExtPlugin_logic_ex_op == 5'h09)) || (BitExtPlugin_logic_ex_op == 5'h19));
  assign BitExtPlugin_logic_ex_sh = (BitExtPlugin_logic_ex_imm ? BitExtPlugin_logic_ex_shI : BitExtPlugin_logic_ex_shR);
  assign BitExtPlugin_logic_ex_one = _zz_BitExtPlugin_logic_ex_one;
  always @(*) begin
    BitExtPlugin_logic_ex_r = 32'h0;
    if(when_BitExtPlugin_l111) begin
      BitExtPlugin_logic_ex_r = ((pipeline_ctrl4_down_Execute_RS2_DATA == 32'h0) ? 32'h0 : pipeline_ctrl4_down_Execute_RS1_DATA);
    end
    if(when_BitExtPlugin_l112) begin
      BitExtPlugin_logic_ex_r = ((pipeline_ctrl4_down_Execute_RS2_DATA != 32'h0) ? 32'h0 : pipeline_ctrl4_down_Execute_RS1_DATA);
    end
  end

  assign when_BitExtPlugin_l111 = (BitExtPlugin_logic_ex_op == 5'h0);
  assign when_BitExtPlugin_l112 = (BitExtPlugin_logic_ex_op == 5'h01);
  assign pipeline_ctrl4_down_BitExtPlugin_BEXT_RD_DATA = BitExtPlugin_logic_ex_r;
  assign pipeline_ctrl2_down_Decode_RS1 = pipeline_ctrl2_up_Fetch_WORD[19 : 15];
  assign pipeline_ctrl2_down_Decode_RS2 = pipeline_ctrl2_up_Fetch_WORD[24 : 20];
  assign pipeline_ctrl2_down_Decode_RD = pipeline_ctrl2_up_Fetch_WORD[11 : 7];
  assign pipeline_ctrl2_down_Decode_FUNCT3 = pipeline_ctrl2_up_Fetch_WORD[14 : 12];
  assign pipeline_ctrl2_down_Decode_FUNCT7 = pipeline_ctrl2_up_Fetch_WORD[31 : 25];
  assign pipeline_ctrl2_down_Decode_LEGAL = (|{((pipeline_ctrl2_up_Fetch_WORD & 32'h0000005f) == 32'h00000017),{((pipeline_ctrl2_up_Fetch_WORD & 32'h0000007f) == 32'h0000006f),{((pipeline_ctrl2_up_Fetch_WORD & _zz_pipeline_ctrl2_down_Decode_LEGAL) == 32'h00001073),{(_zz_pipeline_ctrl2_down_Decode_LEGAL_1 == _zz_pipeline_ctrl2_down_Decode_LEGAL_2),{_zz_pipeline_ctrl2_down_Decode_LEGAL_3,{_zz_pipeline_ctrl2_down_Decode_LEGAL_4,_zz_pipeline_ctrl2_down_Decode_LEGAL_5}}}}}});
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD = ((pipeline_ctrl2_up_Fetch_WORD & 32'h0000004c) == 32'h00000004);
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP = ((pipeline_ctrl2_up_Fetch_WORD & 32'h00000048) == 32'h00000048);
  assign _zz_DecoderPlugin_logic_decoder_immType = {(|{_zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP,_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD}),{(|((pipeline_ctrl2_up_Fetch_WORD & 32'h00000034) == 32'h00000020)),(|{((pipeline_ctrl2_up_Fetch_WORD & 32'h00000050) == 32'h00000040),((pipeline_ctrl2_up_Fetch_WORD & 32'h00000024) == 32'h0)})}};
  assign DecoderPlugin_logic_decoder_immType = _zz_DecoderPlugin_logic_decoder_immType;
  always @(*) begin
    case(DecoderPlugin_logic_decoder_immType)
      ImmType_I : begin
        DecoderPlugin_logic_decoder_imm = _zz_DecoderPlugin_logic_decoder_imm;
      end
      ImmType_S : begin
        DecoderPlugin_logic_decoder_imm = _zz_DecoderPlugin_logic_decoder_imm_2;
      end
      ImmType_B : begin
        DecoderPlugin_logic_decoder_imm = _zz_DecoderPlugin_logic_decoder_imm_4;
      end
      ImmType_U : begin
        DecoderPlugin_logic_decoder_imm = _zz_DecoderPlugin_logic_decoder_imm_6;
      end
      ImmType_J : begin
        DecoderPlugin_logic_decoder_imm = _zz_DecoderPlugin_logic_decoder_imm_7;
      end
      default : begin
        DecoderPlugin_logic_decoder_imm = 32'h0;
      end
    endcase
  end

  assign pipeline_ctrl2_down_Decode_IMM_TYPE = DecoderPlugin_logic_decoder_immType;
  assign _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1 = {(|((pipeline_ctrl2_up_Fetch_WORD & 32'h0000002c) == 32'h00000004)),(|((pipeline_ctrl2_up_Fetch_WORD & 32'h00000064) == 32'h00000024))};
  assign _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL = _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_1;
  assign _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2 = _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL;
  assign pipeline_ctrl2_down_SrcPlugin_SRC1_SEL = _zz_pipeline_ctrl2_down_SrcPlugin_SRC1_SEL_2;
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH = ((pipeline_ctrl2_up_Fetch_WORD & 32'h00000054) == 32'h00000040);
  assign pipeline_ctrl2_down_SrcPlugin_SRC2_RS2 = _zz_pipeline_ctrl2_down_SrcPlugin_SRC2_RS2[0];
  assign _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB = ((pipeline_ctrl2_up_Fetch_WORD & 32'h02006054) == 32'h00002010);
  assign _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_1 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h00006034) == 32'h00002010);
  assign pipeline_ctrl2_down_SrcPlugin_DO_SUB = _zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_2[0];
  assign pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED = _zz_pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED[0];
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL = ((pipeline_ctrl2_up_Fetch_WORD & 32'h00007014) == 32'h00004010);
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2 = {(|{((pipeline_ctrl2_up_Fetch_WORD & _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2) == 32'h00006000),((pipeline_ctrl2_up_Fetch_WORD & _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_1) == 32'h00006000)}),{(|{_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL,{_zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB_1,_zz_pipeline_ctrl2_down_SrcPlugin_DO_SUB}}),(|{(_zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_2 == _zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_3),{_zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL,{_zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_4,_zz__zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2_5}}})}};
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1 = _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_2;
  assign _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3 = _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_1;
  assign pipeline_ctrl2_down_IntAluPlugin_ALU_SEL = _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_SEL_3;
  assign pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT = _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT[0];
  assign pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH = _zz_pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH[0];
  assign pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD = _zz_pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD_1[0];
  assign pipeline_ctrl2_down_BranchPlugin_IS_BRANCH = _zz_pipeline_ctrl2_down_BranchPlugin_IS_BRANCH_1[0];
  assign pipeline_ctrl2_down_BranchPlugin_IS_JAL = _zz_pipeline_ctrl2_down_BranchPlugin_IS_JAL[0];
  assign _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_1 = ((pipeline_ctrl2_up_Fetch_WORD & 32'h0000001c) == 32'h00000004);
  assign pipeline_ctrl2_down_BranchPlugin_IS_JALR = _zz_pipeline_ctrl2_down_BranchPlugin_IS_JALR[0];
  assign pipeline_ctrl2_down_BranchPlugin_IS_JUMP = _zz_pipeline_ctrl2_down_BranchPlugin_IS_JUMP_2[0];
  assign pipeline_ctrl2_down_LsuPlugin_IS_LOAD = _zz_pipeline_ctrl2_down_LsuPlugin_IS_LOAD[0];
  assign pipeline_ctrl2_down_LsuPlugin_IS_STORE = _zz_pipeline_ctrl2_down_LsuPlugin_IS_STORE[0];
  assign pipeline_ctrl2_down_CsrPlugin_IS_CSR = _zz_pipeline_ctrl2_down_CsrPlugin_IS_CSR[0];
  assign pipeline_ctrl2_down_CsrPlugin_IS_ECALL = _zz_pipeline_ctrl2_down_CsrPlugin_IS_ECALL[0];
  assign pipeline_ctrl2_down_CsrPlugin_IS_EBREAK = _zz_pipeline_ctrl2_down_CsrPlugin_IS_EBREAK[0];
  assign pipeline_ctrl2_down_CsrPlugin_IS_MRET = _zz_pipeline_ctrl2_down_CsrPlugin_IS_MRET[0];
  assign pipeline_ctrl2_down_MulPlugin_SEL_MUL = _zz_pipeline_ctrl2_down_MulPlugin_SEL_MUL[0];
  assign pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT = _zz_pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT[0];
  assign pipeline_ctrl2_down_BitExtPlugin_BEXT_OP = {1'b0,{1'b0,{1'b0,{1'b0,(|((pipeline_ctrl2_up_Fetch_WORD & 32'h08006064) == 32'h08006020))}}}};
  always @(*) begin
    case(pipeline_ctrl3_down_Decode_IMM_TYPE)
      ImmType_I : begin
        _zz_pipeline_ctrl3_down_Decode_IMM = _zz__zz_pipeline_ctrl3_down_Decode_IMM;
      end
      ImmType_S : begin
        _zz_pipeline_ctrl3_down_Decode_IMM = _zz__zz_pipeline_ctrl3_down_Decode_IMM_2;
      end
      ImmType_B : begin
        _zz_pipeline_ctrl3_down_Decode_IMM = _zz__zz_pipeline_ctrl3_down_Decode_IMM_4;
      end
      ImmType_U : begin
        _zz_pipeline_ctrl3_down_Decode_IMM = _zz__zz_pipeline_ctrl3_down_Decode_IMM_6;
      end
      ImmType_J : begin
        _zz_pipeline_ctrl3_down_Decode_IMM = _zz__zz_pipeline_ctrl3_down_Decode_IMM_7;
      end
      default : begin
        _zz_pipeline_ctrl3_down_Decode_IMM = 32'h0;
      end
    endcase
  end

  assign pipeline_ctrl3_down_Decode_IMM = _zz_pipeline_ctrl3_down_Decode_IMM;
  assign PcPlugin_logic_redirectFire = (|{CsrPlugin_logic_redirect_valid,BranchPlugin_logic_redirect_valid});
  assign _zz_when_PcPlugin_l123 = {pipeline_ctrl0_up_isFiring,{BranchPlugin_logic_redirect_valid,CsrPlugin_logic_redirect_valid}};
  assign _zz_PcPlugin_logic_pcReg = _zz_when_PcPlugin_l123;
  assign _zz_PcPlugin_logic_pcReg_1 = _zz_PcPlugin_logic_pcReg[0];
  assign _zz_PcPlugin_logic_pcReg_2 = _zz_PcPlugin_logic_pcReg[1];
  always @(*) begin
    _zz_PcPlugin_logic_pcReg_3[0] = (_zz_PcPlugin_logic_pcReg_1 && (! 1'b0));
    _zz_PcPlugin_logic_pcReg_3[1] = (_zz_PcPlugin_logic_pcReg_2 && (! _zz_PcPlugin_logic_pcReg_1));
    _zz_PcPlugin_logic_pcReg_3[2] = (_zz_PcPlugin_logic_pcReg[2] && (! (|{_zz_PcPlugin_logic_pcReg_2,_zz_PcPlugin_logic_pcReg_1})));
  end

  assign _zz_PcPlugin_logic_pcReg_4 = _zz_PcPlugin_logic_pcReg_3;
  assign when_PcPlugin_l123 = (|_zz_when_PcPlugin_l123);
  assign WriteBackPlugin_logic_wb_baseNonAlu = (pipeline_ctrl4_down_CsrPlugin_IS_CSR ? pipeline_ctrl4_down_Execute_CSR_RD_DATA : (pipeline_ctrl4_down_LsuPlugin_IS_LOAD ? pipeline_ctrl4_down_Execute_LOAD_DATA : (pipeline_ctrl4_down_BranchPlugin_IS_JUMP ? pipeline_ctrl4_down_Execute_LINK_PC : 32'h0)));
  assign WriteBackPlugin_logic_wb_nonAlu = (pipeline_ctrl4_down_MulPlugin_SEL_MUL ? pipeline_ctrl4_down_MulPlugin_MUL_RD_DATA : (pipeline_ctrl4_down_BitExtPlugin_SEL_BEXT ? pipeline_ctrl4_down_BitExtPlugin_BEXT_RD_DATA : WriteBackPlugin_logic_wb_baseNonAlu));
  assign WriteBackPlugin_logic_wb_extraWrites = ((1'b0 || pipeline_ctrl4_down_MulPlugin_SEL_MUL) || pipeline_ctrl4_down_BitExtPlugin_SEL_BEXT);
  assign pipeline_ctrl4_down_Execute_RD_WRITE = ((((pipeline_ctrl4_down_CsrPlugin_IS_CSR || pipeline_ctrl4_down_LsuPlugin_IS_LOAD) || pipeline_ctrl4_down_BranchPlugin_IS_JUMP) || pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD) || WriteBackPlugin_logic_wb_extraWrites);
  assign pipeline_ctrl4_down_Execute_RD_DATA_DBG = (pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD ? pipeline_ctrl4_down_Execute_ALU_RESULT : WriteBackPlugin_logic_wb_nonAlu);
  assign WriteBackPlugin_logic_wbLate_linkPc = pipeline_ctrl5_down_Execute_LINK_PC;
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA = {pipeline_ctrl5_down_BranchPlugin_IS_JUMP,{pipeline_ctrl5_down_LsuPlugin_IS_LOAD,{pipeline_ctrl5_down_CsrPlugin_IS_CSR,{pipeline_ctrl5_down_BitExtPlugin_SEL_BEXT,{pipeline_ctrl5_down_MulPlugin_SEL_MUL,pipeline_ctrl5_down_IntAluPlugin_ALU_WRITES_RD}}}}};
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_1 = _zz_pipeline_ctrl5_down_Execute_RD_DATA[0];
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_2 = _zz_pipeline_ctrl5_down_Execute_RD_DATA[1];
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_3 = _zz_pipeline_ctrl5_down_Execute_RD_DATA[2];
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_4 = _zz_pipeline_ctrl5_down_Execute_RD_DATA[3];
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_5 = _zz_pipeline_ctrl5_down_Execute_RD_DATA[4];
  always @(*) begin
    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6[0] = (_zz_pipeline_ctrl5_down_Execute_RD_DATA_1 && (! 1'b0));
    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6[1] = (_zz_pipeline_ctrl5_down_Execute_RD_DATA_2 && (! _zz_pipeline_ctrl5_down_Execute_RD_DATA_1));
    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6[2] = (_zz_pipeline_ctrl5_down_Execute_RD_DATA_3 && (! (|{_zz_pipeline_ctrl5_down_Execute_RD_DATA_2,_zz_pipeline_ctrl5_down_Execute_RD_DATA_1})));
    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6[3] = (_zz_pipeline_ctrl5_down_Execute_RD_DATA_4 && (! (|{_zz_pipeline_ctrl5_down_Execute_RD_DATA_3,{_zz_pipeline_ctrl5_down_Execute_RD_DATA_2,_zz_pipeline_ctrl5_down_Execute_RD_DATA_1}})));
    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6[4] = (_zz_pipeline_ctrl5_down_Execute_RD_DATA_5 && (! _zz_pipeline_ctrl5_down_Execute_RD_DATA_7));
    _zz_pipeline_ctrl5_down_Execute_RD_DATA_6[5] = (_zz_pipeline_ctrl5_down_Execute_RD_DATA[5] && (! (_zz_pipeline_ctrl5_down_Execute_RD_DATA_5 || _zz_pipeline_ctrl5_down_Execute_RD_DATA_7)));
  end

  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_7 = (|{_zz_pipeline_ctrl5_down_Execute_RD_DATA_4,{_zz_pipeline_ctrl5_down_Execute_RD_DATA_3,{_zz_pipeline_ctrl5_down_Execute_RD_DATA_2,_zz_pipeline_ctrl5_down_Execute_RD_DATA_1}}});
  assign _zz_pipeline_ctrl5_down_Execute_RD_DATA_8 = _zz_pipeline_ctrl5_down_Execute_RD_DATA_6;
  assign pipeline_ctrl5_down_Execute_RD_DATA = ((((_zz_pipeline_ctrl5_down_Execute_RD_DATA_8[0] ? pipeline_ctrl5_down_Execute_ALU_RESULT : 32'h0) | (_zz_pipeline_ctrl5_down_Execute_RD_DATA_8[1] ? pipeline_ctrl5_down_MulPlugin_MUL_RD_DATA : 32'h0)) | ((_zz_pipeline_ctrl5_down_Execute_RD_DATA_8[2] ? pipeline_ctrl5_down_BitExtPlugin_BEXT_RD_DATA : 32'h0) | (_zz_pipeline_ctrl5_down_Execute_RD_DATA_8[3] ? pipeline_ctrl5_down_Execute_CSR_RD_DATA : 32'h0))) | ((_zz_pipeline_ctrl5_down_Execute_RD_DATA_8[4] ? pipeline_ctrl5_down_Execute_LOAD_DATA : 32'h0) | (_zz_pipeline_ctrl5_down_Execute_RD_DATA_8[5] ? WriteBackPlugin_logic_wbLate_linkPc : 32'h0)));
  assign pipeline_ctrl5_down_ready = 1'b1;
  assign pipeline_ctrl4_up_forgetOne = (|pipeline_ctrl4_throwWhen_PipelinePlugin_l74);
  assign pipeline_ctrl4_up_cancel = (|pipeline_ctrl4_throwWhen_PipelinePlugin_l74);
  assign pipeline_ctrl3_up_forgetOne = (|{pipeline_ctrl3_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl3_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl3_up_cancel = (|{pipeline_ctrl3_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl3_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl2_up_forgetOne = (|{pipeline_ctrl2_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl2_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl2_up_cancel = (|{pipeline_ctrl2_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl2_throwWhen_PipelinePlugin_l74});
  assign pipeline_skid1_up_forgetOne = (|{pipeline_skid1_throwWhen_PipelinePlugin_l55_1,{pipeline_skid1_throwWhen_PipelinePlugin_l55,pipeline_skid1_down_forgetOne}});
  assign pipeline_skid1_up_cancel = (|{pipeline_skid1_throwWhen_PipelinePlugin_l55_1,{pipeline_skid1_throwWhen_PipelinePlugin_l55,pipeline_skid1_down_cancel}});
  assign pipeline_ctrl1_up_forgetOne = (|{pipeline_ctrl1_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl1_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl1_up_cancel = (|{pipeline_ctrl1_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl1_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl0_up_cancel = (|{pipeline_ctrl0_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl0_throwWhen_PipelinePlugin_l74});
  always @(*) begin
    pipeline_ctrl0_down_ready = pipeline_ctrl1_up_ready;
    if(when_StageLink_l71) begin
      pipeline_ctrl0_down_ready = 1'b1;
    end
  end

  assign when_StageLink_l71 = (! pipeline_ctrl1_up_isValid);
  always @(*) begin
    pipeline_ctrl1_down_ready = pipeline_skid1_up_ready;
    if(when_StageLink_l71_1) begin
      pipeline_ctrl1_down_ready = 1'b1;
    end
  end

  assign when_StageLink_l71_1 = (! pipeline_skid1_up_isValid);
  assign pipeline_skid1_down_ready = (! pipeline_logic_all_2_rValid);
  assign pipeline_ctrl2_up_valid = (pipeline_skid1_down_isValid || pipeline_logic_all_2_rValid);
  always @(*) begin
    if(pipeline_logic_all_2_rValid) begin
      pipeline_ctrl2_up_PC = pipeline_skid1_down_PC_s2mBuffer;
    end else begin
      pipeline_ctrl2_up_PC = pipeline_skid1_down_PC;
    end
  end

  always @(*) begin
    if(pipeline_logic_all_2_rValid) begin
      pipeline_ctrl2_up_Fetch_NEXT_PC_PRED = pipeline_skid1_down_Fetch_NEXT_PC_PRED_s2mBuffer;
    end else begin
      pipeline_ctrl2_up_Fetch_NEXT_PC_PRED = pipeline_skid1_down_Fetch_NEXT_PC_PRED;
    end
  end

  always @(*) begin
    if(pipeline_logic_all_2_rValid) begin
      pipeline_ctrl2_up_Fetch_PREDICTED_TAKEN = pipeline_skid1_down_Fetch_PREDICTED_TAKEN_s2mBuffer;
    end else begin
      pipeline_ctrl2_up_Fetch_PREDICTED_TAKEN = pipeline_skid1_down_Fetch_PREDICTED_TAKEN;
    end
  end

  always @(*) begin
    if(pipeline_logic_all_2_rValid) begin
      pipeline_ctrl2_up_Fetch_WORD = pipeline_skid1_down_Fetch_WORD_s2mBuffer;
    end else begin
      pipeline_ctrl2_up_Fetch_WORD = pipeline_skid1_down_Fetch_WORD;
    end
  end

  assign pipeline_skid1_down_forgetOne = (pipeline_ctrl2_up_forgetOne && (! pipeline_logic_all_2_rValid));
  assign pipeline_skid1_down_cancel = (pipeline_ctrl2_up_cancel && (! pipeline_logic_all_2_rValid));
  always @(*) begin
    pipeline_ctrl2_down_ready = pipeline_ctrl3_up_ready;
    if(when_StageLink_l71_2) begin
      pipeline_ctrl2_down_ready = 1'b1;
    end
  end

  assign when_StageLink_l71_2 = (! pipeline_ctrl3_up_isValid);
  always @(*) begin
    pipeline_ctrl3_down_ready = pipeline_ctrl4_up_ready;
    if(when_StageLink_l71_3) begin
      pipeline_ctrl3_down_ready = 1'b1;
    end
  end

  assign when_StageLink_l71_3 = (! pipeline_ctrl4_up_isValid);
  always @(*) begin
    pipeline_ctrl4_down_ready = pipeline_ctrl5_up_ready;
    if(when_StageLink_l71_4) begin
      pipeline_ctrl4_down_ready = 1'b1;
    end
  end

  assign when_StageLink_l71_4 = (! pipeline_ctrl5_up_isValid);
  always @(*) begin
    pipeline_ctrl0_down_valid = pipeline_ctrl0_up_valid;
    if(when_CtrlLink_l219) begin
      pipeline_ctrl0_down_valid = 1'b0;
    end
    if(when_CtrlLink_l226) begin
      pipeline_ctrl0_down_valid = 1'b0;
    end
  end

  always @(*) begin
    pipeline_ctrl0_up_ready = pipeline_ctrl0_down_isReady;
    if(when_CtrlLink_l219) begin
      pipeline_ctrl0_up_ready = 1'b0;
    end
    if(when_CtrlLink_l230) begin
      pipeline_ctrl0_up_ready = 1'b1;
    end
  end

  assign when_CtrlLink_l219 = (|pipeline_ctrl0_haltRequest_CtrlLink_l127);
  assign when_CtrlLink_l226 = (|{pipeline_ctrl0_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl0_throwWhen_PipelinePlugin_l74});
  assign when_CtrlLink_l230 = (|{pipeline_ctrl0_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl0_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl0_down_PC = pipeline_ctrl0_up_PC;
  assign pipeline_ctrl0_down_Fetch_NEXT_PC_PRED = pipeline_ctrl0_up_Fetch_NEXT_PC_PRED;
  assign pipeline_ctrl0_down_Fetch_PREDICTED_TAKEN = pipeline_ctrl0_up_Fetch_PREDICTED_TAKEN;
  always @(*) begin
    pipeline_ctrl1_down_valid = pipeline_ctrl1_up_valid;
    if(when_CtrlLink_l219_1) begin
      pipeline_ctrl1_down_valid = 1'b0;
    end
    if(when_CtrlLink_l226_1) begin
      pipeline_ctrl1_down_valid = 1'b0;
    end
  end

  always @(*) begin
    pipeline_ctrl1_up_ready = pipeline_ctrl1_down_isReady;
    if(when_CtrlLink_l219_1) begin
      pipeline_ctrl1_up_ready = 1'b0;
    end
  end

  assign when_CtrlLink_l219_1 = (|pipeline_ctrl1_haltRequest_FetchPlugin_l97);
  assign when_CtrlLink_l226_1 = (|{pipeline_ctrl1_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl1_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl1_down_PC = pipeline_ctrl1_up_PC;
  assign pipeline_ctrl1_down_Fetch_NEXT_PC_PRED = pipeline_ctrl1_up_Fetch_NEXT_PC_PRED;
  assign pipeline_ctrl1_down_Fetch_PREDICTED_TAKEN = pipeline_ctrl1_up_Fetch_PREDICTED_TAKEN;
  assign pipeline_ctrl1_down_FetchPlugin_logic_ID = pipeline_ctrl1_up_FetchPlugin_logic_ID;
  always @(*) begin
    pipeline_ctrl2_down_valid = pipeline_ctrl2_up_valid;
    if(when_CtrlLink_l226_2) begin
      pipeline_ctrl2_down_valid = 1'b0;
    end
  end

  assign pipeline_ctrl2_up_ready = pipeline_ctrl2_down_isReady;
  assign when_CtrlLink_l226_2 = (|{pipeline_ctrl2_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl2_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl2_down_PC = pipeline_ctrl2_up_PC;
  assign pipeline_ctrl2_down_Fetch_NEXT_PC_PRED = pipeline_ctrl2_up_Fetch_NEXT_PC_PRED;
  assign pipeline_ctrl2_down_Fetch_PREDICTED_TAKEN = pipeline_ctrl2_up_Fetch_PREDICTED_TAKEN;
  assign pipeline_ctrl2_down_Fetch_WORD = pipeline_ctrl2_up_Fetch_WORD;
  always @(*) begin
    pipeline_ctrl3_down_valid = pipeline_ctrl3_up_valid;
    if(when_CtrlLink_l219_2) begin
      pipeline_ctrl3_down_valid = 1'b0;
    end
    if(when_CtrlLink_l226_3) begin
      pipeline_ctrl3_down_valid = 1'b0;
    end
  end

  always @(*) begin
    pipeline_ctrl3_up_ready = pipeline_ctrl3_down_isReady;
    if(when_CtrlLink_l219_2) begin
      pipeline_ctrl3_up_ready = 1'b0;
    end
  end

  assign when_CtrlLink_l219_2 = (|pipeline_ctrl3_haltRequest_RegFilePlugin_l119);
  assign when_CtrlLink_l226_3 = (|{pipeline_ctrl3_throwWhen_PipelinePlugin_l74_1,pipeline_ctrl3_throwWhen_PipelinePlugin_l74});
  assign pipeline_ctrl3_down_PC = pipeline_ctrl3_up_PC;
  assign pipeline_ctrl3_down_Fetch_NEXT_PC_PRED = pipeline_ctrl3_up_Fetch_NEXT_PC_PRED;
  assign pipeline_ctrl3_down_Fetch_PREDICTED_TAKEN = pipeline_ctrl3_up_Fetch_PREDICTED_TAKEN;
  assign pipeline_ctrl3_down_Fetch_WORD = pipeline_ctrl3_up_Fetch_WORD;
  assign pipeline_ctrl3_down_Decode_RS1 = pipeline_ctrl3_up_Decode_RS1;
  assign pipeline_ctrl3_down_Decode_RS2 = pipeline_ctrl3_up_Decode_RS2;
  assign pipeline_ctrl3_down_Decode_RD = pipeline_ctrl3_up_Decode_RD;
  assign pipeline_ctrl3_down_Decode_FUNCT3 = pipeline_ctrl3_up_Decode_FUNCT3;
  assign pipeline_ctrl3_down_Decode_LEGAL = pipeline_ctrl3_up_Decode_LEGAL;
  assign pipeline_ctrl3_down_Decode_IMM_TYPE = pipeline_ctrl3_up_Decode_IMM_TYPE;
  assign pipeline_ctrl3_down_SrcPlugin_SRC1_SEL = pipeline_ctrl3_up_SrcPlugin_SRC1_SEL;
  assign pipeline_ctrl3_down_SrcPlugin_SRC2_RS2 = pipeline_ctrl3_up_SrcPlugin_SRC2_RS2;
  assign pipeline_ctrl3_down_SrcPlugin_DO_SUB = pipeline_ctrl3_up_SrcPlugin_DO_SUB;
  assign pipeline_ctrl3_down_SrcPlugin_CMP_UNSIGNED = pipeline_ctrl3_up_SrcPlugin_CMP_UNSIGNED;
  assign pipeline_ctrl3_down_IntAluPlugin_ALU_SEL = pipeline_ctrl3_up_IntAluPlugin_ALU_SEL;
  assign pipeline_ctrl3_down_IntAluPlugin_SHIFT_LEFT = pipeline_ctrl3_up_IntAluPlugin_SHIFT_LEFT;
  assign pipeline_ctrl3_down_IntAluPlugin_SHIFT_ARITH = pipeline_ctrl3_up_IntAluPlugin_SHIFT_ARITH;
  assign pipeline_ctrl3_down_IntAluPlugin_ALU_WRITES_RD = pipeline_ctrl3_up_IntAluPlugin_ALU_WRITES_RD;
  assign pipeline_ctrl3_down_BranchPlugin_IS_BRANCH = pipeline_ctrl3_up_BranchPlugin_IS_BRANCH;
  assign pipeline_ctrl3_down_BranchPlugin_IS_JAL = pipeline_ctrl3_up_BranchPlugin_IS_JAL;
  assign pipeline_ctrl3_down_BranchPlugin_IS_JALR = pipeline_ctrl3_up_BranchPlugin_IS_JALR;
  assign pipeline_ctrl3_down_BranchPlugin_IS_JUMP = pipeline_ctrl3_up_BranchPlugin_IS_JUMP;
  assign pipeline_ctrl3_down_LsuPlugin_IS_LOAD = pipeline_ctrl3_up_LsuPlugin_IS_LOAD;
  assign pipeline_ctrl3_down_LsuPlugin_IS_STORE = pipeline_ctrl3_up_LsuPlugin_IS_STORE;
  assign pipeline_ctrl3_down_CsrPlugin_IS_CSR = pipeline_ctrl3_up_CsrPlugin_IS_CSR;
  assign pipeline_ctrl3_down_CsrPlugin_IS_ECALL = pipeline_ctrl3_up_CsrPlugin_IS_ECALL;
  assign pipeline_ctrl3_down_CsrPlugin_IS_EBREAK = pipeline_ctrl3_up_CsrPlugin_IS_EBREAK;
  assign pipeline_ctrl3_down_CsrPlugin_IS_MRET = pipeline_ctrl3_up_CsrPlugin_IS_MRET;
  assign pipeline_ctrl3_down_MulPlugin_SEL_MUL = pipeline_ctrl3_up_MulPlugin_SEL_MUL;
  assign pipeline_ctrl3_down_BitExtPlugin_SEL_BEXT = pipeline_ctrl3_up_BitExtPlugin_SEL_BEXT;
  assign pipeline_ctrl3_down_BitExtPlugin_BEXT_OP = pipeline_ctrl3_up_BitExtPlugin_BEXT_OP;
  always @(*) begin
    pipeline_ctrl4_down_valid = pipeline_ctrl4_up_valid;
    if(when_CtrlLink_l219_3) begin
      pipeline_ctrl4_down_valid = 1'b0;
    end
    if(when_CtrlLink_l226_4) begin
      pipeline_ctrl4_down_valid = 1'b0;
    end
  end

  always @(*) begin
    pipeline_ctrl4_up_ready = pipeline_ctrl4_down_isReady;
    if(when_CtrlLink_l219_3) begin
      pipeline_ctrl4_up_ready = 1'b0;
    end
  end

  assign when_CtrlLink_l219_3 = (|{pipeline_ctrl4_haltRequest_MulPlugin_l90,pipeline_ctrl4_haltRequest_LsuPlugin_l92});
  assign when_CtrlLink_l226_4 = (|pipeline_ctrl4_throwWhen_PipelinePlugin_l74);
  assign pipeline_ctrl4_down_PC = pipeline_ctrl4_up_PC;
  assign pipeline_ctrl4_down_Fetch_NEXT_PC_PRED = pipeline_ctrl4_up_Fetch_NEXT_PC_PRED;
  assign pipeline_ctrl4_down_Fetch_PREDICTED_TAKEN = pipeline_ctrl4_up_Fetch_PREDICTED_TAKEN;
  assign pipeline_ctrl4_down_Fetch_WORD = pipeline_ctrl4_up_Fetch_WORD;
  assign pipeline_ctrl4_down_Decode_RD = pipeline_ctrl4_up_Decode_RD;
  assign pipeline_ctrl4_down_Decode_FUNCT3 = pipeline_ctrl4_up_Decode_FUNCT3;
  assign pipeline_ctrl4_down_Decode_LEGAL = pipeline_ctrl4_up_Decode_LEGAL;
  assign pipeline_ctrl4_down_SrcPlugin_DO_SUB = pipeline_ctrl4_up_SrcPlugin_DO_SUB;
  assign pipeline_ctrl4_down_SrcPlugin_CMP_UNSIGNED = pipeline_ctrl4_up_SrcPlugin_CMP_UNSIGNED;
  assign pipeline_ctrl4_down_IntAluPlugin_ALU_SEL = pipeline_ctrl4_up_IntAluPlugin_ALU_SEL;
  assign pipeline_ctrl4_down_IntAluPlugin_SHIFT_LEFT = pipeline_ctrl4_up_IntAluPlugin_SHIFT_LEFT;
  assign pipeline_ctrl4_down_IntAluPlugin_SHIFT_ARITH = pipeline_ctrl4_up_IntAluPlugin_SHIFT_ARITH;
  assign pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD = pipeline_ctrl4_up_IntAluPlugin_ALU_WRITES_RD;
  assign pipeline_ctrl4_down_BranchPlugin_IS_BRANCH = pipeline_ctrl4_up_BranchPlugin_IS_BRANCH;
  assign pipeline_ctrl4_down_BranchPlugin_IS_JAL = pipeline_ctrl4_up_BranchPlugin_IS_JAL;
  assign pipeline_ctrl4_down_BranchPlugin_IS_JALR = pipeline_ctrl4_up_BranchPlugin_IS_JALR;
  assign pipeline_ctrl4_down_BranchPlugin_IS_JUMP = pipeline_ctrl4_up_BranchPlugin_IS_JUMP;
  assign pipeline_ctrl4_down_LsuPlugin_IS_LOAD = pipeline_ctrl4_up_LsuPlugin_IS_LOAD;
  assign pipeline_ctrl4_down_LsuPlugin_IS_STORE = pipeline_ctrl4_up_LsuPlugin_IS_STORE;
  assign pipeline_ctrl4_down_CsrPlugin_IS_CSR = pipeline_ctrl4_up_CsrPlugin_IS_CSR;
  assign pipeline_ctrl4_down_CsrPlugin_IS_ECALL = pipeline_ctrl4_up_CsrPlugin_IS_ECALL;
  assign pipeline_ctrl4_down_CsrPlugin_IS_EBREAK = pipeline_ctrl4_up_CsrPlugin_IS_EBREAK;
  assign pipeline_ctrl4_down_CsrPlugin_IS_MRET = pipeline_ctrl4_up_CsrPlugin_IS_MRET;
  assign pipeline_ctrl4_down_MulPlugin_SEL_MUL = pipeline_ctrl4_up_MulPlugin_SEL_MUL;
  assign pipeline_ctrl4_down_BitExtPlugin_SEL_BEXT = pipeline_ctrl4_up_BitExtPlugin_SEL_BEXT;
  assign pipeline_ctrl4_down_BitExtPlugin_BEXT_OP = pipeline_ctrl4_up_BitExtPlugin_BEXT_OP;
  assign pipeline_ctrl4_down_Execute_RS1_DATA = pipeline_ctrl4_up_Execute_RS1_DATA;
  assign pipeline_ctrl4_down_Execute_RS2_DATA = pipeline_ctrl4_up_Execute_RS2_DATA;
  assign pipeline_ctrl4_down_Execute_SRC1 = pipeline_ctrl4_up_Execute_SRC1;
  assign pipeline_ctrl4_down_Execute_SRC2 = pipeline_ctrl4_up_Execute_SRC2;
  assign pipeline_ctrl4_down_Execute_BRANCH_TARGET = pipeline_ctrl4_up_Execute_BRANCH_TARGET;
  assign pipeline_ctrl5_down_valid = pipeline_ctrl5_up_valid;
  assign pipeline_ctrl5_up_ready = pipeline_ctrl5_down_isReady;
  assign pipeline_ctrl5_down_Fetch_PREDICTED_TAKEN = pipeline_ctrl5_up_Fetch_PREDICTED_TAKEN;
  assign pipeline_ctrl5_down_Decode_RD = pipeline_ctrl5_up_Decode_RD;
  assign pipeline_ctrl5_down_IntAluPlugin_ALU_WRITES_RD = pipeline_ctrl5_up_IntAluPlugin_ALU_WRITES_RD;
  assign pipeline_ctrl5_down_BranchPlugin_IS_BRANCH = pipeline_ctrl5_up_BranchPlugin_IS_BRANCH;
  assign pipeline_ctrl5_down_BranchPlugin_IS_JAL = pipeline_ctrl5_up_BranchPlugin_IS_JAL;
  assign pipeline_ctrl5_down_BranchPlugin_IS_JALR = pipeline_ctrl5_up_BranchPlugin_IS_JALR;
  assign pipeline_ctrl5_down_BranchPlugin_IS_JUMP = pipeline_ctrl5_up_BranchPlugin_IS_JUMP;
  assign pipeline_ctrl5_down_LsuPlugin_IS_LOAD = pipeline_ctrl5_up_LsuPlugin_IS_LOAD;
  assign pipeline_ctrl5_down_CsrPlugin_IS_CSR = pipeline_ctrl5_up_CsrPlugin_IS_CSR;
  assign pipeline_ctrl5_down_MulPlugin_SEL_MUL = pipeline_ctrl5_up_MulPlugin_SEL_MUL;
  assign pipeline_ctrl5_down_BitExtPlugin_SEL_BEXT = pipeline_ctrl5_up_BitExtPlugin_SEL_BEXT;
  assign pipeline_ctrl5_down_Execute_RD_WRITE = pipeline_ctrl5_up_Execute_RD_WRITE;
  assign pipeline_ctrl5_down_Execute_ALU_RESULT = pipeline_ctrl5_up_Execute_ALU_RESULT;
  assign pipeline_ctrl5_down_Execute_LINK_PC = pipeline_ctrl5_up_Execute_LINK_PC;
  assign pipeline_ctrl5_down_Execute_TAKE = pipeline_ctrl5_up_Execute_TAKE;
  assign pipeline_ctrl5_down_Execute_TARGET_ALIGNED = pipeline_ctrl5_up_Execute_TARGET_ALIGNED;
  assign pipeline_ctrl5_down_Execute_BAD_TARGET = pipeline_ctrl5_up_Execute_BAD_TARGET;
  assign pipeline_ctrl5_down_Execute_LOAD_DATA = pipeline_ctrl5_up_Execute_LOAD_DATA;
  assign pipeline_ctrl5_down_Execute_CSR_RD_DATA = pipeline_ctrl5_up_Execute_CSR_RD_DATA;
  assign pipeline_ctrl5_down_MulPlugin_MUL_RD_DATA = pipeline_ctrl5_up_MulPlugin_MUL_RD_DATA;
  assign pipeline_ctrl5_down_BitExtPlugin_BEXT_RD_DATA = pipeline_ctrl5_up_BitExtPlugin_BEXT_RD_DATA;
  always @(*) begin
    pipeline_skid1_down_valid = pipeline_skid1_up_valid;
    if(when_CtrlLink_l226_5) begin
      pipeline_skid1_down_valid = 1'b0;
    end
  end

  assign pipeline_skid1_up_ready = pipeline_skid1_down_isReady;
  assign when_CtrlLink_l226_5 = (|{pipeline_skid1_throwWhen_PipelinePlugin_l55_1,pipeline_skid1_throwWhen_PipelinePlugin_l55});
  assign pipeline_skid1_down_PC = pipeline_skid1_up_PC;
  assign pipeline_skid1_down_Fetch_NEXT_PC_PRED = pipeline_skid1_up_Fetch_NEXT_PC_PRED;
  assign pipeline_skid1_down_Fetch_PREDICTED_TAKEN = pipeline_skid1_up_Fetch_PREDICTED_TAKEN;
  assign pipeline_skid1_down_Fetch_WORD = pipeline_skid1_up_Fetch_WORD;
  assign pipeline_ctrl0_down_isValid = pipeline_ctrl0_down_valid;
  assign pipeline_ctrl0_down_isReady = pipeline_ctrl0_down_ready;
  assign pipeline_ctrl1_up_isValid = pipeline_ctrl1_up_valid;
  assign pipeline_ctrl1_down_isFiring = (pipeline_ctrl1_down_isValid && pipeline_ctrl1_down_isReady);
  assign pipeline_ctrl1_down_isValid = pipeline_ctrl1_down_valid;
  assign pipeline_ctrl1_down_isReady = pipeline_ctrl1_down_ready;
  assign pipeline_skid1_up_isValid = pipeline_skid1_up_valid;
  assign pipeline_skid1_down_isValid = pipeline_skid1_down_valid;
  assign pipeline_skid1_down_isReady = pipeline_skid1_down_ready;
  assign pipeline_ctrl2_down_isValid = pipeline_ctrl2_down_valid;
  assign pipeline_ctrl2_down_isReady = pipeline_ctrl2_down_ready;
  assign pipeline_ctrl3_up_isValid = pipeline_ctrl3_up_valid;
  assign pipeline_ctrl3_down_isValid = pipeline_ctrl3_down_valid;
  assign pipeline_ctrl3_down_isReady = pipeline_ctrl3_down_ready;
  assign pipeline_ctrl4_up_isValid = pipeline_ctrl4_up_valid;
  assign pipeline_ctrl4_up_isCancel = pipeline_ctrl4_up_cancel;
  assign pipeline_ctrl4_down_isFiring = (pipeline_ctrl4_down_isValid && pipeline_ctrl4_down_isReady);
  assign pipeline_ctrl4_down_isValid = pipeline_ctrl4_down_valid;
  assign pipeline_ctrl4_down_isReady = pipeline_ctrl4_down_ready;
  assign pipeline_ctrl5_up_isValid = pipeline_ctrl5_up_valid;
  assign pipeline_ctrl0_up_isFiring = ((pipeline_ctrl0_up_isValid && pipeline_ctrl0_up_isReady) && (! pipeline_ctrl0_up_isCancel));
  assign pipeline_ctrl0_up_isMoving = (pipeline_ctrl0_up_isValid && (pipeline_ctrl0_up_isReady || pipeline_ctrl0_up_isCancel));
  assign pipeline_ctrl0_up_isValid = pipeline_ctrl0_up_valid;
  assign pipeline_ctrl0_up_isReady = pipeline_ctrl0_up_ready;
  assign pipeline_ctrl0_up_isCancel = pipeline_ctrl0_up_cancel;
  assign pipeline_ctrl5_down_isFiring = (pipeline_ctrl5_down_isValid && pipeline_ctrl5_down_isReady);
  assign pipeline_ctrl5_down_isValid = pipeline_ctrl5_down_valid;
  assign pipeline_ctrl5_down_isReady = pipeline_ctrl5_down_ready;
  always @(posedge clk or posedge reset) begin
    if(reset) begin
      PcPlugin_logic_pcReg <= 32'h80000000;
      FetchPlugin_logic_buffer_reserveId_value <= 1'b0;
      FetchPlugin_logic_buffer_inflight_0 <= 1'b0;
      FetchPlugin_logic_buffer_inflight_1 <= 1'b0;
      _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_2 <= 1'b0;
      BranchPlugin_logic_br_cmdValid_regNext <= 1'b0;
      LsuPlugin_logic_lsu_cmdSent <= 1'b0;
      LsuPlugin_logic_lsu_rspGot <= 1'b0;
      LsuPlugin_logic_lsu_latched <= 1'b0;
      CsrPlugin_logic_mstatusMie <= 1'b0;
      CsrPlugin_logic_mstatusMpie <= 1'b0;
      MulPlugin_logic_mul_counter <= 3'b000;
      pipeline_ctrl1_up_valid <= 1'b0;
      pipeline_skid1_up_valid <= 1'b0;
      pipeline_logic_all_2_rValid <= 1'b0;
      pipeline_ctrl3_up_valid <= 1'b0;
      pipeline_ctrl4_up_valid <= 1'b0;
      pipeline_ctrl5_up_valid <= 1'b0;
    end else begin
      FetchPlugin_logic_buffer_reserveId_value <= FetchPlugin_logic_buffer_reserveId_valueNext;
      if(FetchPlugin_logic_iBus_d_fire) begin
        if(_zz_2[0]) begin
          FetchPlugin_logic_buffer_inflight_0 <= 1'b0;
        end
        if(_zz_2[1]) begin
          FetchPlugin_logic_buffer_inflight_1 <= 1'b0;
        end
      end
      if((_zz_FetchPlugin_logic_fork_stream_valid && _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_1)) begin
        _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_2 <= 1'b1;
      end
      if(pipeline_ctrl0_up_isMoving) begin
        _zz_pipeline_ctrl0_haltRequest_CtrlLink_l127_2 <= 1'b0;
      end
      if(FetchPlugin_logic_iBus_a_fire) begin
        if(_zz_3[0]) begin
          FetchPlugin_logic_buffer_inflight_0 <= 1'b1;
        end
        if(_zz_3[1]) begin
          FetchPlugin_logic_buffer_inflight_1 <= 1'b1;
        end
      end
      BranchPlugin_logic_br_cmdValid_regNext <= BranchPlugin_logic_br_cmdValid;
      if(LsuPlugin_logic_dBus_cmd_fire) begin
        LsuPlugin_logic_lsu_cmdSent <= 1'b1;
      end
      if(LsuPlugin_logic_dBus_rsp_valid) begin
        LsuPlugin_logic_lsu_rspGot <= 1'b1;
      end
      if(pipeline_ctrl4_down_isFiring) begin
        LsuPlugin_logic_lsu_cmdSent <= 1'b0;
        LsuPlugin_logic_lsu_rspGot <= 1'b0;
      end
      if(LsuPlugin_logic_lsu_first) begin
        LsuPlugin_logic_lsu_latched <= 1'b1;
      end
      if(pipeline_ctrl4_down_isFiring) begin
        LsuPlugin_logic_lsu_latched <= 1'b0;
      end
      if(when_CsrPlugin_l180) begin
        CsrPlugin_logic_mstatusMie <= CsrPlugin_logic_csr_nextValue[3];
        CsrPlugin_logic_mstatusMpie <= CsrPlugin_logic_csr_nextValue[7];
      end
      if(CsrPlugin_logic_csr_exception) begin
        CsrPlugin_logic_mstatusMpie <= CsrPlugin_logic_mstatusMie;
        CsrPlugin_logic_mstatusMie <= 1'b0;
      end
      if(CsrPlugin_logic_csr_doMret) begin
        CsrPlugin_logic_mstatusMie <= CsrPlugin_logic_mstatusMpie;
        CsrPlugin_logic_mstatusMpie <= 1'b1;
      end
      if(when_MulPlugin_l84) begin
        MulPlugin_logic_mul_counter <= (MulPlugin_logic_mul_counter + 3'b001);
      end else begin
        MulPlugin_logic_mul_counter <= 3'b000;
      end
      if(when_PcPlugin_l123) begin
        PcPlugin_logic_pcReg <= (((_zz_PcPlugin_logic_pcReg_4[0] ? CsrPlugin_logic_redirect_payload : 32'h0) | (_zz_PcPlugin_logic_pcReg_4[1] ? BranchPlugin_logic_redirect_payload : 32'h0)) | (_zz_PcPlugin_logic_pcReg_4[2] ? PcPlugin_logic_fetcher_predictedNext : 32'h0));
      end
      if(pipeline_ctrl1_up_forgetOne) begin
        pipeline_ctrl1_up_valid <= 1'b0;
      end
      if(pipeline_ctrl0_down_isReady) begin
        pipeline_ctrl1_up_valid <= pipeline_ctrl0_down_isValid;
      end
      if(pipeline_skid1_up_forgetOne) begin
        pipeline_skid1_up_valid <= 1'b0;
      end
      if(pipeline_ctrl1_down_isReady) begin
        pipeline_skid1_up_valid <= pipeline_ctrl1_down_isValid;
      end
      if(pipeline_skid1_down_isValid) begin
        pipeline_logic_all_2_rValid <= 1'b1;
      end
      if(pipeline_ctrl2_up_ready) begin
        pipeline_logic_all_2_rValid <= 1'b0;
      end
      if(pipeline_ctrl2_up_forgetOne) begin
        pipeline_logic_all_2_rValid <= 1'b0;
      end
      if(pipeline_ctrl3_up_forgetOne) begin
        pipeline_ctrl3_up_valid <= 1'b0;
      end
      if(pipeline_ctrl2_down_isReady) begin
        pipeline_ctrl3_up_valid <= pipeline_ctrl2_down_isValid;
      end
      if(pipeline_ctrl4_up_forgetOne) begin
        pipeline_ctrl4_up_valid <= 1'b0;
      end
      if(pipeline_ctrl3_down_isReady) begin
        pipeline_ctrl4_up_valid <= pipeline_ctrl3_down_isValid;
      end
      if(pipeline_ctrl4_down_isReady) begin
        pipeline_ctrl5_up_valid <= pipeline_ctrl4_down_isValid;
      end
    end
  end

  always @(posedge clk) begin
    if(FetchPlugin_logic_iBus_d_fire) begin
      if(_zz_1[0]) begin
        FetchPlugin_logic_buffer_words_0 <= FetchPlugin_logic_iBus_d_payload_data;
      end
      if(_zz_1[1]) begin
        FetchPlugin_logic_buffer_words_1 <= FetchPlugin_logic_iBus_d_payload_data;
      end
    end
    pipeline_ctrl4_down_PC_regNext <= pipeline_ctrl4_down_PC;
    BranchPlugin_logic_br_targetAligned_regNext <= BranchPlugin_logic_br_targetAligned;
    BranchPlugin_logic_br_take_regNext <= BranchPlugin_logic_br_take;
    pipeline_ctrl4_down_BranchPlugin_IS_BRANCH_regNext <= pipeline_ctrl4_down_BranchPlugin_IS_BRANCH;
    if(LsuPlugin_logic_dBus_rsp_valid) begin
      LsuPlugin_logic_lsu_rspData <= LsuPlugin_logic_dBus_rsp_payload_data;
    end
    if(LsuPlugin_logic_lsu_first) begin
      LsuPlugin_logic_lsu_addrReg <= LsuPlugin_logic_lsu_liveAddr;
      LsuPlugin_logic_lsu_storeDataReg <= pipeline_ctrl4_down_Execute_RS2_DATA;
    end
    if(when_CsrPlugin_l180_1) begin
      CsrPlugin_logic_mtvec <= (CsrPlugin_logic_csr_nextValue & (~ 32'h00000003));
    end
    if(when_CsrPlugin_l180_2) begin
      CsrPlugin_logic_mepc <= (CsrPlugin_logic_csr_nextValue & (~ 32'h00000003));
    end
    if(when_CsrPlugin_l180_3) begin
      CsrPlugin_logic_mcause <= (CsrPlugin_logic_csr_nextValue & 32'h0000000f);
    end
    if(when_CsrPlugin_l180_4) begin
      CsrPlugin_logic_mscratch <= CsrPlugin_logic_csr_nextValue;
    end
    if(when_CsrPlugin_l180_5) begin
      CsrPlugin_logic_mie <= (CsrPlugin_logic_csr_nextValue & 32'h00000888);
    end
    if(CsrPlugin_logic_csr_exception) begin
      CsrPlugin_logic_mepc <= pipeline_ctrl4_down_PC;
      CsrPlugin_logic_mcause <= _zz_CsrPlugin_logic_mcause;
    end
    if(MulPlugin_logic_mul_capture) begin
      MulPlugin_logic_mul_op1 <= MulPlugin_logic_mul_op1c;
    end
    if(MulPlugin_logic_mul_capture) begin
      MulPlugin_logic_mul_op2 <= MulPlugin_logic_mul_op2c;
    end
    if(MulPlugin_logic_mul_first) begin
      MulPlugin_logic_mul_ppLL <= ($signed(MulPlugin_logic_mul_a1Lo) * $signed(MulPlugin_logic_mul_a2Lo));
      MulPlugin_logic_mul_ppLH <= ($signed(MulPlugin_logic_mul_a1Lo) * $signed(MulPlugin_logic_mul_a2Hi));
      MulPlugin_logic_mul_ppHL <= ($signed(MulPlugin_logic_mul_a1Hi) * $signed(MulPlugin_logic_mul_a2Lo));
      MulPlugin_logic_mul_ppHH <= ($signed(MulPlugin_logic_mul_a1Hi) * $signed(MulPlugin_logic_mul_a2Hi));
    end
    if(MulPlugin_logic_mul_second) begin
      MulPlugin_logic_mul_sum17 <= _zz_MulPlugin_logic_mul_sum17[63:0];
      MulPlugin_logic_mul_sumEnds <= ($signed(_zz_MulPlugin_logic_mul_sumEnds) + $signed(_zz_MulPlugin_logic_mul_sumEnds_1));
    end
    if(MulPlugin_logic_mul_third) begin
      MulPlugin_logic_mul_product <= ($signed(MulPlugin_logic_mul_sumEnds) + $signed(MulPlugin_logic_mul_sum17));
    end
    if(pipeline_ctrl0_down_isReady) begin
      pipeline_ctrl1_up_PC <= pipeline_ctrl0_down_PC;
      pipeline_ctrl1_up_Fetch_NEXT_PC_PRED <= pipeline_ctrl0_down_Fetch_NEXT_PC_PRED;
      pipeline_ctrl1_up_Fetch_PREDICTED_TAKEN <= pipeline_ctrl0_down_Fetch_PREDICTED_TAKEN;
      pipeline_ctrl1_up_FetchPlugin_logic_ID <= pipeline_ctrl0_down_FetchPlugin_logic_ID;
    end
    if(pipeline_ctrl1_down_isReady) begin
      pipeline_skid1_up_PC <= pipeline_ctrl1_down_PC;
      pipeline_skid1_up_Fetch_NEXT_PC_PRED <= pipeline_ctrl1_down_Fetch_NEXT_PC_PRED;
      pipeline_skid1_up_Fetch_PREDICTED_TAKEN <= pipeline_ctrl1_down_Fetch_PREDICTED_TAKEN;
      pipeline_skid1_up_Fetch_WORD <= pipeline_ctrl1_down_Fetch_WORD;
    end
    if(pipeline_skid1_down_ready) begin
      pipeline_skid1_down_PC_s2mBuffer <= pipeline_skid1_down_PC;
    end
    if(pipeline_skid1_down_ready) begin
      pipeline_skid1_down_Fetch_NEXT_PC_PRED_s2mBuffer <= pipeline_skid1_down_Fetch_NEXT_PC_PRED;
    end
    if(pipeline_skid1_down_ready) begin
      pipeline_skid1_down_Fetch_PREDICTED_TAKEN_s2mBuffer <= pipeline_skid1_down_Fetch_PREDICTED_TAKEN;
    end
    if(pipeline_skid1_down_ready) begin
      pipeline_skid1_down_Fetch_WORD_s2mBuffer <= pipeline_skid1_down_Fetch_WORD;
    end
    if(pipeline_ctrl2_down_isReady) begin
      pipeline_ctrl3_up_PC <= pipeline_ctrl2_down_PC;
      pipeline_ctrl3_up_Fetch_NEXT_PC_PRED <= pipeline_ctrl2_down_Fetch_NEXT_PC_PRED;
      pipeline_ctrl3_up_Fetch_PREDICTED_TAKEN <= pipeline_ctrl2_down_Fetch_PREDICTED_TAKEN;
      pipeline_ctrl3_up_Fetch_WORD <= pipeline_ctrl2_down_Fetch_WORD;
      pipeline_ctrl3_up_Decode_RS1 <= pipeline_ctrl2_down_Decode_RS1;
      pipeline_ctrl3_up_Decode_RS2 <= pipeline_ctrl2_down_Decode_RS2;
      pipeline_ctrl3_up_Decode_RD <= pipeline_ctrl2_down_Decode_RD;
      pipeline_ctrl3_up_Decode_FUNCT3 <= pipeline_ctrl2_down_Decode_FUNCT3;
      pipeline_ctrl3_up_Decode_LEGAL <= pipeline_ctrl2_down_Decode_LEGAL;
      pipeline_ctrl3_up_Decode_IMM_TYPE <= pipeline_ctrl2_down_Decode_IMM_TYPE;
      pipeline_ctrl3_up_SrcPlugin_SRC1_SEL <= pipeline_ctrl2_down_SrcPlugin_SRC1_SEL;
      pipeline_ctrl3_up_SrcPlugin_SRC2_RS2 <= pipeline_ctrl2_down_SrcPlugin_SRC2_RS2;
      pipeline_ctrl3_up_SrcPlugin_DO_SUB <= pipeline_ctrl2_down_SrcPlugin_DO_SUB;
      pipeline_ctrl3_up_SrcPlugin_CMP_UNSIGNED <= pipeline_ctrl2_down_SrcPlugin_CMP_UNSIGNED;
      pipeline_ctrl3_up_IntAluPlugin_ALU_SEL <= pipeline_ctrl2_down_IntAluPlugin_ALU_SEL;
      pipeline_ctrl3_up_IntAluPlugin_SHIFT_LEFT <= pipeline_ctrl2_down_IntAluPlugin_SHIFT_LEFT;
      pipeline_ctrl3_up_IntAluPlugin_SHIFT_ARITH <= pipeline_ctrl2_down_IntAluPlugin_SHIFT_ARITH;
      pipeline_ctrl3_up_IntAluPlugin_ALU_WRITES_RD <= pipeline_ctrl2_down_IntAluPlugin_ALU_WRITES_RD;
      pipeline_ctrl3_up_BranchPlugin_IS_BRANCH <= pipeline_ctrl2_down_BranchPlugin_IS_BRANCH;
      pipeline_ctrl3_up_BranchPlugin_IS_JAL <= pipeline_ctrl2_down_BranchPlugin_IS_JAL;
      pipeline_ctrl3_up_BranchPlugin_IS_JALR <= pipeline_ctrl2_down_BranchPlugin_IS_JALR;
      pipeline_ctrl3_up_BranchPlugin_IS_JUMP <= pipeline_ctrl2_down_BranchPlugin_IS_JUMP;
      pipeline_ctrl3_up_LsuPlugin_IS_LOAD <= pipeline_ctrl2_down_LsuPlugin_IS_LOAD;
      pipeline_ctrl3_up_LsuPlugin_IS_STORE <= pipeline_ctrl2_down_LsuPlugin_IS_STORE;
      pipeline_ctrl3_up_CsrPlugin_IS_CSR <= pipeline_ctrl2_down_CsrPlugin_IS_CSR;
      pipeline_ctrl3_up_CsrPlugin_IS_ECALL <= pipeline_ctrl2_down_CsrPlugin_IS_ECALL;
      pipeline_ctrl3_up_CsrPlugin_IS_EBREAK <= pipeline_ctrl2_down_CsrPlugin_IS_EBREAK;
      pipeline_ctrl3_up_CsrPlugin_IS_MRET <= pipeline_ctrl2_down_CsrPlugin_IS_MRET;
      pipeline_ctrl3_up_MulPlugin_SEL_MUL <= pipeline_ctrl2_down_MulPlugin_SEL_MUL;
      pipeline_ctrl3_up_BitExtPlugin_SEL_BEXT <= pipeline_ctrl2_down_BitExtPlugin_SEL_BEXT;
      pipeline_ctrl3_up_BitExtPlugin_BEXT_OP <= pipeline_ctrl2_down_BitExtPlugin_BEXT_OP;
    end
    if(pipeline_ctrl3_down_isReady) begin
      pipeline_ctrl4_up_PC <= pipeline_ctrl3_down_PC;
      pipeline_ctrl4_up_Fetch_NEXT_PC_PRED <= pipeline_ctrl3_down_Fetch_NEXT_PC_PRED;
      pipeline_ctrl4_up_Fetch_PREDICTED_TAKEN <= pipeline_ctrl3_down_Fetch_PREDICTED_TAKEN;
      pipeline_ctrl4_up_Fetch_WORD <= pipeline_ctrl3_down_Fetch_WORD;
      pipeline_ctrl4_up_Decode_RD <= pipeline_ctrl3_down_Decode_RD;
      pipeline_ctrl4_up_Decode_FUNCT3 <= pipeline_ctrl3_down_Decode_FUNCT3;
      pipeline_ctrl4_up_Decode_LEGAL <= pipeline_ctrl3_down_Decode_LEGAL;
      pipeline_ctrl4_up_SrcPlugin_DO_SUB <= pipeline_ctrl3_down_SrcPlugin_DO_SUB;
      pipeline_ctrl4_up_SrcPlugin_CMP_UNSIGNED <= pipeline_ctrl3_down_SrcPlugin_CMP_UNSIGNED;
      pipeline_ctrl4_up_IntAluPlugin_ALU_SEL <= pipeline_ctrl3_down_IntAluPlugin_ALU_SEL;
      pipeline_ctrl4_up_IntAluPlugin_SHIFT_LEFT <= pipeline_ctrl3_down_IntAluPlugin_SHIFT_LEFT;
      pipeline_ctrl4_up_IntAluPlugin_SHIFT_ARITH <= pipeline_ctrl3_down_IntAluPlugin_SHIFT_ARITH;
      pipeline_ctrl4_up_IntAluPlugin_ALU_WRITES_RD <= pipeline_ctrl3_down_IntAluPlugin_ALU_WRITES_RD;
      pipeline_ctrl4_up_BranchPlugin_IS_BRANCH <= pipeline_ctrl3_down_BranchPlugin_IS_BRANCH;
      pipeline_ctrl4_up_BranchPlugin_IS_JAL <= pipeline_ctrl3_down_BranchPlugin_IS_JAL;
      pipeline_ctrl4_up_BranchPlugin_IS_JALR <= pipeline_ctrl3_down_BranchPlugin_IS_JALR;
      pipeline_ctrl4_up_BranchPlugin_IS_JUMP <= pipeline_ctrl3_down_BranchPlugin_IS_JUMP;
      pipeline_ctrl4_up_LsuPlugin_IS_LOAD <= pipeline_ctrl3_down_LsuPlugin_IS_LOAD;
      pipeline_ctrl4_up_LsuPlugin_IS_STORE <= pipeline_ctrl3_down_LsuPlugin_IS_STORE;
      pipeline_ctrl4_up_CsrPlugin_IS_CSR <= pipeline_ctrl3_down_CsrPlugin_IS_CSR;
      pipeline_ctrl4_up_CsrPlugin_IS_ECALL <= pipeline_ctrl3_down_CsrPlugin_IS_ECALL;
      pipeline_ctrl4_up_CsrPlugin_IS_EBREAK <= pipeline_ctrl3_down_CsrPlugin_IS_EBREAK;
      pipeline_ctrl4_up_CsrPlugin_IS_MRET <= pipeline_ctrl3_down_CsrPlugin_IS_MRET;
      pipeline_ctrl4_up_MulPlugin_SEL_MUL <= pipeline_ctrl3_down_MulPlugin_SEL_MUL;
      pipeline_ctrl4_up_BitExtPlugin_SEL_BEXT <= pipeline_ctrl3_down_BitExtPlugin_SEL_BEXT;
      pipeline_ctrl4_up_BitExtPlugin_BEXT_OP <= pipeline_ctrl3_down_BitExtPlugin_BEXT_OP;
      pipeline_ctrl4_up_Execute_RS1_DATA <= pipeline_ctrl3_down_Execute_RS1_DATA;
      pipeline_ctrl4_up_Execute_RS2_DATA <= pipeline_ctrl3_down_Execute_RS2_DATA;
      pipeline_ctrl4_up_Execute_SRC1 <= pipeline_ctrl3_down_Execute_SRC1;
      pipeline_ctrl4_up_Execute_SRC2 <= pipeline_ctrl3_down_Execute_SRC2;
      pipeline_ctrl4_up_Execute_BRANCH_TARGET <= pipeline_ctrl3_down_Execute_BRANCH_TARGET;
    end
    if(pipeline_ctrl4_down_isReady) begin
      pipeline_ctrl5_up_Fetch_PREDICTED_TAKEN <= pipeline_ctrl4_down_Fetch_PREDICTED_TAKEN;
      pipeline_ctrl5_up_Decode_RD <= pipeline_ctrl4_down_Decode_RD;
      pipeline_ctrl5_up_IntAluPlugin_ALU_WRITES_RD <= pipeline_ctrl4_down_IntAluPlugin_ALU_WRITES_RD;
      pipeline_ctrl5_up_BranchPlugin_IS_BRANCH <= pipeline_ctrl4_down_BranchPlugin_IS_BRANCH;
      pipeline_ctrl5_up_BranchPlugin_IS_JAL <= pipeline_ctrl4_down_BranchPlugin_IS_JAL;
      pipeline_ctrl5_up_BranchPlugin_IS_JALR <= pipeline_ctrl4_down_BranchPlugin_IS_JALR;
      pipeline_ctrl5_up_BranchPlugin_IS_JUMP <= pipeline_ctrl4_down_BranchPlugin_IS_JUMP;
      pipeline_ctrl5_up_LsuPlugin_IS_LOAD <= pipeline_ctrl4_down_LsuPlugin_IS_LOAD;
      pipeline_ctrl5_up_CsrPlugin_IS_CSR <= pipeline_ctrl4_down_CsrPlugin_IS_CSR;
      pipeline_ctrl5_up_MulPlugin_SEL_MUL <= pipeline_ctrl4_down_MulPlugin_SEL_MUL;
      pipeline_ctrl5_up_BitExtPlugin_SEL_BEXT <= pipeline_ctrl4_down_BitExtPlugin_SEL_BEXT;
      pipeline_ctrl5_up_Execute_RD_WRITE <= pipeline_ctrl4_down_Execute_RD_WRITE;
      pipeline_ctrl5_up_Execute_ALU_RESULT <= pipeline_ctrl4_down_Execute_ALU_RESULT;
      pipeline_ctrl5_up_Execute_LINK_PC <= pipeline_ctrl4_down_Execute_LINK_PC;
      pipeline_ctrl5_up_Execute_TAKE <= pipeline_ctrl4_down_Execute_TAKE;
      pipeline_ctrl5_up_Execute_TARGET_ALIGNED <= pipeline_ctrl4_down_Execute_TARGET_ALIGNED;
      pipeline_ctrl5_up_Execute_BAD_TARGET <= pipeline_ctrl4_down_Execute_BAD_TARGET;
      pipeline_ctrl5_up_Execute_LOAD_DATA <= pipeline_ctrl4_down_Execute_LOAD_DATA;
      pipeline_ctrl5_up_Execute_CSR_RD_DATA <= pipeline_ctrl4_down_Execute_CSR_RD_DATA;
      pipeline_ctrl5_up_MulPlugin_MUL_RD_DATA <= pipeline_ctrl4_down_MulPlugin_MUL_RD_DATA;
      pipeline_ctrl5_up_BitExtPlugin_BEXT_RD_DATA <= pipeline_ctrl4_down_BitExtPlugin_BEXT_RD_DATA;
    end
  end


endmodule
