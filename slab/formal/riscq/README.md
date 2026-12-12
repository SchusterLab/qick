# riscv-formal on the RISC-Q conductor core

riscv-formal (github.com/YosysHQ/riscv-formal, commit `c992aa6`, 2026-07-16) run against the
RISC-Q configuration chosen for the QICK II conductor (`slab/notes/qick2-conductor-cores.md`):
**`rq_np_zicond_mulreg`** = RISC-Q `243d814d` + patches 0001-0004 of
`slab/conductor/riscq-patches/`, no branch predictors, Zmmul with registered multiplier operands,
Zicond. Tools: OSS CAD Suite 2026-11-28 (Yosys 0.71+140, SBY, bitwuzla, boolector).

The checks found that illegal instructions trap but also act, and that a misaligned
branch/jump target does not trap. Patches 0005 and 0006 (same directory) fix both; the fixed
core passes every check below with illegal words and misaligned targets allowed
("Fixed core"). A draft bug report for the RISC-Q authors is at the end (not sent).

## RVFI port

RISC-Q has no RVFI port and no riscv-formal support (nothing in the repository or its
documents). `RvfiPlugin.scala` adds one as a plugin, so the core is generated with an `rvfi_*`
output bundle (`RvfiGen` writes `rq_np_zicond_mulreg_rvfi`). The plugin only reads existing
payloads and plugin signals; it drives nothing the core uses. Diffing the generated Verilog
against the configuration as measured (`ConductorGen`), every line of the measured core is
present unchanged; the RVFI variant adds the `rvfi_*` logic and four pipeline registers that carry
existing payloads one stage further (`Decode.RS1/RS2` into execute, `PC` and `Fetch.WORD` into
write-back).

- Retirement at `regWriteAt` (= jumpAt) on `down.isFiring`: nothing flushes or halts that stage,
  and it is where the register file is written, so `rd_wdata` is the value actually written.
- `rs1/rs2_rdata`: the operands registered into execute (after the forward network), reported
  only for instruction formats that read the register.
- `pc_wdata`: the CSR plugin's redirect target on a trap or `mret`, else
  `TAKE ? TARGET_ALIGNED : pc+4`. It is the core's own intended successor, so `pc_fwd`/`pc_bwd`
  check that fetch really goes there.
- Memory: the data bus's word address, byte masks, store data and load word, in riscv-formal's
  `RISCV_FORMAL_ALIGNED_MEM` convention (a load reports `rmask = 1111`: the core reads the word).
- `trap` = the CSR plugin's exception (ecall, ebreak, illegal), and with patch 0006 the
  branch unit's misaligned-target trap (`Execute.LATE_TRAP`, `pc_wdata` = mtvec); `intr = 0` (the trap target is in
  `pc_wdata`, so no discontinuity needs excusing); `mode = M`, `halt = 0`.

Size (non-blank, non-comment lines): `RvfiPlugin.scala` 125 (of which about 90 are mechanical:
bundle, payload declarations and copies, generator), `wrapper.sv` 142 (instantiation 60, bus-protocol assumptions 20,
fairness 15, optional environment restrictions 40), `checks.cfg` 24, the two Zicond instruction
models (riscv-formal has none) derived from `insn_and.v` by changing the encoding and one
expression. The decisions that took thought, not wiring: the retirement stage, the `rs` masking,
where `pc_wdata` comes from, and the bus environment (TileLink ids for fetch, the
single-outstanding data bus).

## Environment

Both buses are free inputs constrained only by their protocols (`wrapper.sv`): fetch responses
only for outstanding TileLink Gets (2 source ids, any order, at least a clock later, any
instruction word, any `a_ready`); data-bus responses only for an accepted command, at least a
clock later, any data, any `cmd_ready`. Power-up: every register and the register file start
free, except `mtvec`/`mepc` (no reset) whose bits [1:0] start at 0, the only values their WARL
writes produce. `RISCQ_FAIRNESS` (liveness only) bounds every wait to fewer than
`RISCQ_FAIR_WAIT` clocks (default 2).

Variants built by `setup.sh` (all use the same core and wrapper):

| Variant | Extra assumption |
|---|---|
| `raw` | none (built; superseded by `aln`/`leg`, which separate the two kinds of failure) |
| `leg` | `RISCQ_ASSUME_NO_ILLEGAL`: the only trapping words retired are ecall, ebreak, 0 |
| `aln` | `RISCQ_ASSUME_ALIGNED`: no misaligned load/store address, no taken branch/jump to a target with bit 1 set |
| `alnleg` | both: the main run, to look past the findings below |
| `memaln` | `RISCQ_ASSUME_ALIGNED_MEM`: no misaligned load/store address only (the run on the fixed core: illegal words and misaligned targets allowed) |
| `memaltops` | `memaln` with the ALTOPS multiply (below) |

Depths are those of riscv-formal's VexRiscv/picorv32 examples: insn 20, reg 15/30,
pc_fwd 10/30, pc_bwd 10/30, liveness 1/10/30, unique 1/10/30, causal 10/30, ill 20.
Extra checks (not riscv-formal's): `trapclean` (an instruction that retires with `trap = 1`
writes no register and makes no memory access; depth 20), `liveness60w4` (liveness with waits
of up to 3 clocks and a 50-clock window), and `reg_abc`/`pc_fwd_abc` (`reg`/`pc_fwd` unchanged
but with the `abc bmc3` engine). A fifth variant, `altops`, is `alnleg` with riscv-formal's
`RISCV_FORMAL_ALTOPS` multiply semantics patched into a copy of the core (below).

## Results (2026-12-12)

Wall time of the main run (`alnleg`, 12 jobs): every check except `reg`, `pc_fwd`, `liveness`
and the multiplications finished within 4 min; `liveness` (after the fairness bound was
corrected from 3 wait clocks to 1, see below) 27 s; the follow-up runs (abc, ALTOPS, reduced
depths) within the next 2 h; runs still open after 2 h 10 min were stopped ("no result" below).

Instruction checks: the RV32I list of riscv-formal plus `mul mulh mulhsu mulhu czero_eqz
czero_nez` (43). Consistency: `reg pc_fwd pc_bwd liveness unique causal ill`. Shared machine,
load average 80-200 on 64 cores, at most 16 solver jobs at nice 10. Times are per check.

`alnleg` (both restrictions):

| Check | Result | Time |
|---|---|---|
| 37 RV32I instruction checks (ALU, shifts, loads, stores, branches, jal, jalr, lui, auipc) | **pass** | 6-31 s each |
| `czero_eqz`, `czero_nez` | **pass** | 12 s, 9 s |
| `mul`, `mulh`, `mulhsu`, `mulhu` (real products) | **no result**: stopped after 2 h 10 min (bitwuzla), 36 min (boolector); at check cycle 12 instead of 20, stopped after 1 h 48 min | |
| `mul`, `mulh`, `mulhsu`, `mulhu` in `altops` | **pass** | 9-12 s each |
| `ill`, `unique`, `causal`, `pc_bwd` | **pass** | 10, 25, 36, 30 s |
| `reg` | **pass** with `abc bmc3` (`reg_abc`); smtbmc/bitwuzla no result, stopped after 2 h 10 min; smtbmc passes at check cycle 20 and 25 | 938 s; 32 s, 354 s |
| `pc_fwd` | **pass at check cycle 20** (smtbmc); at the standard 30 **no result**: smtbmc/bitwuzla stopped after 2 h 10 min, `abc bmc3` after 36 min | 1287 s |
| `liveness` (waits <= 1 clock) | **pass** | 27 s |
| `liveness60w4` (waits <= 3 clocks, 50-clock window) | **pass** | 124 s |
| `trapclean` | **fail**: the all-zero word issues a data-bus read (finding 1) | 128 s |

Without the restrictions:

| Variant | Check | Result | What the counterexample shows |
|---|---|---|---|
| `aln` | `reg` | **fail** | an illegal word traps and also writes rd (finding 1) |
| `aln` | `insn_beq/bltu/jal` | **fail** | an illegal word traps and also redirects fetch away from the handler, to a misaligned address; the next branch/jump there should trap (finding 1) |
| `aln` | `trapclean` | **fail** | an illegal word (STORE-FP opcode) writes rd and stores on the bus (finding 1) |
| `leg` | 6 branches, `jal`, `jalr` | **fail** | taken branch/jump to a target with bit 1 set retires without a trap (finding 2) |
| `leg` | `lh lhu lw sh sw` | **fail** | misaligned access retires without a trap (finding 3) |
| `leg` | `lb lbu sb` | pass | |

The multiplier: the instruction checks with real 32 x 32 products did not finish (the solver
has to prove the core's four-partial-product multiplier equal to `*`; riscv-formal provides
`RISCV_FORMAL_ALTOPS` for exactly this, but RISC-Q has no alternative-ops mode). `setup.sh`
therefore builds `altops`: in a copy of the core the product register is loaded with
riscv-formal's alternative result, `(rs1 +/- rs2) ^ mask`, in the half the instruction selects
and its complement in the other half, from the core's own captured operands; decode, operand
capture and forwarding, the 4-clock latency and halts, the high/low select and write-back are
the core's. All four pass. (The multiplier is not what makes `reg`/`pc_fwd` hard at cycle 30:
with its product register cut to a free value they were still open after 50 min.) What that leaves unproven is the arithmetic of the partial-product
tree itself: `mularith/mul_arith.sby` (the generated expressions against the 33 x 33 signed
product, combinationally) gave no result in 1 h 20 min. The arithmetic is covered by the lock-step and
riscv-arch-test runs of the conductor note (simulation), not formally.

Sanity checks (`mutate.sh`, planted bugs in a copy of the core, `alnleg` environment):
OR computed as XOR (the mutation the lock-step tests did not catch) fails `insn_or` and
`insn_ori`; rs2 never taking the distance-2 forward fails `reg`; in `altops`, returning the
wrong half of the product fails `insn_mul` and `insn_mulhu`. A cover run of `insn_add`
reaches `check && spec_valid && !trap` at step 20 (first retirement at step 6), so the checks
are not vacuous.

## Findings in RISC-Q

1. **Illegal instructions trap but also act** (real core bug, new). The decoder minimises each
   control signal with every illegal encoding as a don't-care (`DecoderPlugin`:
   `spec.build(instr, encodings)`; its comment says illegal words get the defaults, they do not).
   `CsrPlugin` traps on `!LEGAL`, but nothing gates the other controls, so depending on the word
   an illegal instruction also writes rd, issues a load or a store on the data bus, or, because
   the branch unit redirects one stage after the trap redirect and wins, sends fetch somewhere
   other than `mtvec` (the handler never runs). Words that do this include `div/divu/rem/remu`
   (what `-march=rv32im` code contains), Zbb/Zbs words, words in the compressed quadrants,
   STORE-FP, and `0x00000000` (issues a read of address `rs1+0`). Reproduction on the core as
   measured (no RVFI plugin): `repro/tb_illegal.v` (Icarus Verilog from the OSS CAD Suite, run
   beside the generated `.v` and its register-file `.bin`), output `repro/demo-output.txt`, e.g.
   `div x1,x0,x8` (`028040b3`) traps with x1 overwritten (5 -> 0); `00142027` stores x1 to the
   bus and fetch continues at 0x00142000 instead of the handler; `00000861` jumps to pc+16.
   Compiled code with the right `-march` contains none of these words, so the conductor only
   meets them by executing data, corrupted memory, or code built for the wrong ISA string; a
   stray store from such a word could reach a QICK II register. A fix would gate the side-effect
   controls (rd write, load/store, branch/jump, CSR) with `LEGAL` at decode, or suppress the
   jumpAt redirect of a trapped instruction. Fixed by patch 0005 (below); not reported to RISC-Q.
2. **No trap on a misaligned branch/jump target** (spec deviation, new). A taken branch, `jal`
   or `jalr` whose target has bit 1 set retires normally and the next fetch request carries the
   misaligned address; with IALIGN = 32 the ISA requires an instruction-address-misaligned
   exception. `repro/tb_illegal.v +insn=0060006f` (`jal x0,+6`). Reachable from compiled code
   only through a corrupted pointer. Fixed by patch 0006 (below).
3. **Misaligned loads/stores neither trap nor work** (known, see the conductor note):
   confirmed formally (`lh lhu lw sh sw` fail in `leg`).
4. `mtvec`, `mepc`, `mcause`, `mscratch`, `mie` have no reset. On the FPGA they power up 0, so a
   trap before software writes `mtvec` goes to address 0. Modelled as above; not a finding of the
   checks.

Liveness: with waits of up to 3 clocks on every bus handshake the standard 20-clock window is
exceeded (a refill after a taken branch stacked with fetch and data-bus waits); with the same
waits the next instruction always retires within 50 clocks (`liveness60w4`), so this is latency,
not a hang.

## Fixed core (patches 0005, 0006)

- **0005** (`DecoderPlugin` + registrations, 22 lines added, 4 removed): a plugin can register
  a decoded control flag as legality-gated; the decoder then drives it as
  `minimised_term && LEGAL`. Registered: `ALU_WRITES_RD` (IntAlu), `IS_BRANCH IS_JAL IS_JALR
  IS_JUMP` (Branch), `IS_LOAD IS_STORE` (Lsu), `IS_CSR IS_MRET` (Csr), `SEL_MUL` (Mul),
  `SEL_BEXT` (BitExt). These are the flags every rd write, bus access, PC redirect, CSR write and
  multiplier/extension write-back is enabled from; operand selects and immediates stay
  ungated (they do nothing without an enable). `LEGAL` is itself a decoder output, so the gate
  is one AND per flag at decode, before the decode register.
- **0006** (`BranchPlugin`, `CsrPlugin`, `RegFilePlugin`, 37 lines added, 8 removed): at jumpAt a
  taken transfer whose target has bit 1 set raises `LATE_TRAP` instead of jumping: the redirect
  goes to `mtvec` (a 3:1 select on the redirect payload instead of 2:1, every input registered),
  younger stages are flushed as for a mispredict, the link register write of `jal`/`jalr` is
  suppressed (and its forward), and one stage later `CsrPlugin` writes `mepc` = the
  instruction's PC, `mcause` = 0 (instruction address misaligned), `MPIE` = `MIE`,
  `MIE` = 0, as for its other traps. Costs one 32-bit register (the PC carried to that stage).

Regenerated with `gen_rtl.sh WORKDIR fix` (0001-0006): `rq_np_zicond_mulreg.v` sha256
`0790a7b6ea74c96d528711eb4ed67602c2959a899e9c3031ad235d901377a21d`,
`rq_np_zicond_mulreg_rvfi.v` `04b9ce1e9e668844526c8e7bec5cb151a1c86ed118aa9755b7cf8477dfeae2cd`.
The RVFI plugin for the fixed core reports `LATE_TRAP` (above); `RvfiPlugin_pre0006.scala` is the
one used for the original core.

Formal, `memaln` (illegal words and misaligned branch/jump targets allowed; only misaligned
loads/stores, finding 3, excluded), same depths and engines as above (`results/status-fixed.txt`):

| Check | Result | Time |
|---|---|---|
| 37 RV32I instruction checks, including all branches, `jal`, `jalr` | **pass** | 6-33 s each |
| `czero_eqz`, `czero_nez` | **pass** | |
| `mul mulh mulhsu mulhu` in `memaltops` | **pass** | 5-8 s each |
| `ill`, `trapclean` (failed on the original core) | **pass** | 8 s, 7 s |
| `unique`, `causal`, `pc_bwd` | **pass** | 19, 25, 19 s |
| `liveness`, `liveness60w4` | **pass** | 30 s, 76 s |
| `reg` (`reg_abc`) | **pass** | 579 s |
| `pc_fwd` at check cycle 20 | **pass** | 573 s |

The longest check took 579 s. Real-product multiply checks and `pc_fwd` at cycle 30 were not
rerun (no result on the original core, above). Mutants on the fixed core (`MAIN=memaln
ALT=memaltops mutate.sh`): OR as XOR fails `insn_or`/`insn_ori`, no rs2 forward fails `reg`,
swapped product half fails `insn_mul`/`insn_mulhu`: all caught.

Simulation of the fixed core:
- `repro/tb_illegal.v` (`repro/demo-output-fixed.txt`): every word of the original reproduction,
  and `jal x0,+6`, now traps to the handler with x1 unchanged, with no store and no stray fetch.
- RISC-Q's lock-step (`RvTestSim`, RVLS/Spike every retired instruction, `RISCQ_PREDICT=none
  RISCQ_MUL_REG=1 RISCQ_ZICOND=1`): 43/43 riscv-tests; bench routines A, B, C with GCC 15.2
  and clang (`-march=rv32i_zmmul_zicond`), the division test, and the Zicond directed-random
  program of `exttest/gen_exttest.py` (seed 1): 8/8 (the division test needs
  `RISCQ_MAXCYC=5000000`; the default 200 000 cycles end it early).
- riscv-arch-test 3.10.0 against Spike signatures (`slab/sim/qick2_conductor/archtest/run.sh`):
  43/43 I+M (Zmmul), 45/45 Zicond+I+M; the original core gives the same on this machine.

Not checked for the fixed core: `mcause`/`mepc`/`mstatus` after the new trap (the CSR checks
were not run and the reproduction reports only x1); misaligned-target traps in simulation
beyond the reproduction (riscv-arch-test 3.10.0 has its misalignment tests in the privileged
suite, not run).

Cost, measured (2026-12-12) with the conductor note's Vivado 2024.1 OOC flow, unchanged
(`slab/sim/qick2_conductor/syn/ooc.tcl`, xczu49dr-2, 599.04 MHz; numbers in
`slab/sim/qick2_conductor/results/fpga-riscq-fixes.txt`, discussion in the note's section
"riscv-formal fixes 0005/0006: measured cost"):

| Build | system (`_rrr`) WNS | fmax MHz | LUT / FF / DSP | core alone WNS | LUT / FF |
|---|---|---|---|---|---|
| original (0001-0004) | +12 ps | 603.5 | 1777 / 1736 / 4 | +29 ps | 1501 / 1288 |
| + 0005 | −9 ps | 595.9 | 1806 / 1735 / 4 | +18 ps | 1514 / 1288 |
| + 0005 + 0006 | +14 ps | 604.2 | 1834 / 1774 / 4 | −6 ps | 1547 / 1320 |

The original reproduces the recorded +12 ps exactly. Moving the constraint by ∓9 ps spreads
the original over 580-611 MHz, so the three builds are not distinguishable: none has real
margin at 599.04, with or without the fixes. 0006's widened redirect and `mepc` are not near
critical (+62 ps into the PC register, +83 ps into `mepc`); the failing builds' worst paths
are pre-existing ones (operand → `TAKE`, decode `RS2` → forward select). 0005 is visible:
Vivado puts the `LEGAL` gate on the decode registers' synchronous reset pins, and that path
family goes from +115 ps to about 0 to +30 ps. Yosys had estimated +18 LUT, +31 FF; Vivado
gives +57 LUT, +38 FF in the system. `mepc = LINK_PC − 4` instead of the carried PC would
save about 30 FF and not move the worst path (*estimated*, not built).

## Not covered

- CSR checks (`csrw`, `csr_ill`, `csrc_*`) and the RVFI CSR ports; ecall/ebreak/mret/fence have
  no riscv-formal instruction model; `ill` checks only the all-zero word (hence `trapclean`).
- Bus checks (`bus_imem`, `bus_dmem`: that the fetched word is the word memory holds) and
  interrupts (the core takes none).
- Bounded proofs only: each instruction check covers instructions retiring at cycle 20 after
  reset, `reg`/`pc_bwd`/`causal` at cycle 30, `pc_fwd` only at cycle 20 (30 did not finish);
  nothing beyond that depth.
- The multiplier's arithmetic (see above).

## Running

    source /path/to/oss-cad-suite/environment
    ./gen_rtl.sh /tmp/rq orig                 # clones RISC-Q, applies 0001-0004, adds RvfiPlugin, generates
    ./gen_rtl.sh /tmp/rq fix                  # the same with 0001-0006 (the fixed core)
    git clone https://github.com/YosysHQ/riscv-formal /tmp/rf && git -C /tmp/rf checkout c992aa6
    ./setup.sh /tmp/rf /tmp/rq/riscq-orig/conductor_rtl/rq_np_zicond_mulreg_rvfi.v
    ./run.sh /tmp/rf alnleg 12 all trapclean_ch0 liveness60w4_ch0 reg_abc_ch0 pc_fwd_abc_ch0   # summary.txt
    ./run.sh /tmp/rf altops 4 insn_mul_ch0 insn_mulh_ch0 insn_mulhsu_ch0 insn_mulhu_ch0
    ./run.sh /tmp/rf leg 4 insn_lw_ch0 insn_jal_ch0                  # any subset
    ./mutate.sh /tmp/rf                                              # sanity mutants
    # fixed core: setup.sh on /tmp/rq/riscq-fix/conductor_rtl/rq_np_zicond_mulreg_rvfi.v, then
    ./run.sh /tmp/rf memaln 12 all trapclean_ch0 liveness60w4_ch0 reg_abc_ch0
    MAIN=memaln ALT=memaltops ./mutate.sh /tmp/rf
    python3 vcdrvfi.py /tmp/rf/cores/riscq_aln/checks/reg_ch0/engine_0/trace.vcd   # read a counterexample

`gen_rtl.sh` prints sha256 sums; the files used here were
`ce78016d...bc68a` (`rq_np_zicond_mulreg.v`) and `cb01edee...bc83e8`
(`rq_np_zicond_mulreg_rvfi.v`) for the original core; the fixed core's are above. Per-check
status lines of the runs are in `results/` (`status-fixed.txt` for the fixed core).

## Draft bug report for the RISC-Q authors (not sent)

> **Illegal instructions trap but also execute side effects; misaligned jump targets do not trap**
>
> Found with riscv-formal (RVFI added as a plugin) on RISC-Q `243d814d`, a configuration
> without branch predictors; the decoder code involved is shared by every configuration.
>
> 1. `DecoderPlugin` builds each control signal with `spec.build(instr, encodings)`, which
>    minimises it with every encoding outside `encodings` as a don't-care. `CsrPlugin` traps
>    on `!LEGAL`, but the other controls are not gated, so an illegal word can, depending on
>    its bits, write rd, issue a load or store on the data bus, or redirect fetch (the branch
>    unit's redirect, one stage after the trap's, wins and the handler never runs).
>    Minimal reproduction (program: set `mtvec`, `x1 = 5`, the word, handler stores x1):
>    - `028040b3` (`div x1,x0,x8`, on a core without a divider): traps, x1 = 0 at the handler;
>    - `00142027` (STORE-FP): stores x1 to 0x00142000 and fetch continues there, no handler;
>    - `00000861` (compressed quadrant): jumps to pc+16, no trap taken;
>    - `00000000`: traps, but first issues a load from `rs1 + 0`.
>
>    Fix: drive the side-effect flags (`ALU_WRITES_RD`, `IS_BRANCH/JAL/JALR/JUMP`,
>    `IS_LOAD/STORE`, `IS_CSR/MRET`, `SEL_MUL`, and any extension's write-back select) as
>    `term && LEGAL` in the decoder (patch 0005 here, 22 lines). With it the four words trap
>    cleanly and riscv-formal's checks pass with illegal words allowed.
> 2. A taken branch/`jal`/`jalr` to a target with bit 1 set retires and fetch requests the
>    misaligned address (`0060006f`, `jal x0,+6`), where IALIGN = 32 requires an
>    instruction-address-misaligned exception. Patch 0006 traps at the branch unit's redirect
>    stage (mepc = the jump's PC, mcause = 0).
> 3. Known and documented by you as out of scope: misaligned loads/stores neither trap nor are
>    split.
>
> Reproduction bench: `repro/tb_illegal.v` (Icarus Verilog, `+insn=<hex>`), riscv-formal
> setup: this directory.
