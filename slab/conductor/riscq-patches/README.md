# Lab changes to the RISC-Q core (measurement copy)

The RISC-Q repository (MIT licence, "Copyright (c) 2026 RISC-Q contributors";
github.com/Wu-Quantum-Application-System-Group/RISC-Q) is not vendored here. These are
patches against its commit `243d814dc2bdb323dbca891f6c6a263d18ab853f` (2026-11-02), used
by the conductor measurements (`slab/notes/qick2-conductor-cores.md`). The patches keep
RISC-Q's licence; files they add carry the same MIT terms.

| Patch | What |
|---|---|
| 0001 | `RvTestSim`: `RISCQ_PREDICT=none\|btb\|full` selects the predictor set; an argument containing `/` is run as an ELF path; a store to 0x1000001C (the bench's DONE) ends a run; `RISCQ_MAXCYC`; the parameters below from `RISCQ_MUL_REG`, `RISCQ_EXECUTE_AT`, `RISCQ_ZICOND`, `RISCQ_ZBS`, `RISCQ_ZBB` (RISC-Q's own `RISCQ_ALU_NO_FASTFWD` already exists) |
| 0002 | `RiscqParam.mulRegOperands`: `MulPlugin` registers its operands before the DSP multiplies (latency 4 instead of 3), taking the forward network out of the multiplier's first stage. `RiscqParam.allowMergedRegRead`: lets `executeAt` be `decodeAt + 1` (register read merged into decode; a 5-stage pipeline) |
| 0003 | `execute/BitExtPlugin`: Zicond, Zbs and Zbb (RV32) behind `withZicond`, `withZbs`, `withZbb`; one extra write-back source, nothing in the forward or PC loops. `RiscqProbe` adds the extensions to the ISA string given to Spike |
| 0004 | `riscq.conductor.ConductorGen`: writes the measured configurations (`rq_{pred,nopred}_{mul,nomul}`, `rq_np_{mulreg,nofwd,nofwd_mulreg,short,zicond,zbs,zbb,ext,zicond_mulreg,ext_mulreg}`) |
| 0005 | `DecoderPlugin`: side-effect control flags (rd write, branch/jump, load/store, CSR/mret, mul and extension write-back selects) are driven as `term && LEGAL`, so an illegal instruction only traps (found by riscv-formal: the minimised decode let illegal words write rd, access the bus or redirect fetch). `slab/formal/riscq/` on branch `lab/riscq-formal` |
| 0006 | `BranchPlugin`/`CsrPlugin`: a taken branch/jump to a target with bit 1 set traps (instruction address misaligned, mcause 0, mepc = its PC) instead of fetching the misaligned address |
| spike/0001 | For RVLS lock-step of Zicond: `czero.eqz`/`czero.nez` added to SpinalHDL's Spike fork (`SpinalHDL/riscv-isa-sim` at `924941a37ba7e591a1e87542cc0466262f476a4e`, BSD licence), which has Zbb and Zbs but not Zicond. Rebuild Spike and RVLS after applying |

Use (on a machine with the RISC-Q toolchain: JDK 21, mill 1.1.0, Verilator):

```bash
git clone https://github.com/Wu-Quantum-Application-System-Group/RISC-Q.git ext/riscq
cd ext/riscq && git checkout 243d814dc2bdb323dbca891f6c6a263d18ab853f && git submodule update --init
git apply ../../slab/conductor/riscq-patches/*.patch     # not spike/; 0001-0004 = as measured
CONDUCTOR_OUT=conductor_rtl mill runMain riscq.conductor.ConductorGen
```

Verilator 5.054 needs `SPINAL_VERILATOR_FLAGS="-Wno-UNOPTPUBLIC -Wno-fatal"` (and lz4/zlib
headers for the FST writer) for RISC-Q's SpinalSim benches; RVLS needs Spike from
SpinalHDL/riscv-isa-sim and builds without `-lboost_regex` (header-only boost).
