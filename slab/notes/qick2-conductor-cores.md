# QICK II conductor: candidate cores measured

Branch `lab/qick2-conductor`; bench, scripts and raw results in `slab/sim/qick2_conductor/`
(`results/clocks.txt`, `results/fpga.txt`); RISC-Q changes as patches in
`slab/conductor/riscq-patches/`. Every number here is **measured** in this work unless it
is marked *estimated* or is in the section "RISC-Q's own numbers". Part: xczu49dr-ffvf1760-2-e
(ZCU216), Vivado 2024.1, Verilator 5.054.

## What was measured, and how

- **Bench.** One core on one-cycle block RAM (instructions and data) and a register block
  standing in for the QICK II interface: the result bits (`RES_POLL`, and `RES_WAIT`,
  which stalls the read until the result is valid and answers the clock after), a time
  counter, a command word with its time, an acknowledge. `rtl/cond_sys.sv`.
- **Routines** (C, `sw/bench.c`, GCC 15.2 and clang 23.1 at -O2):
  (a) 3 result bits select one of 8 commands (a `switch`);
  (b) 8 bits: syndrome table, parity, majority, two commands;
  (c) a loop that filters each result with a multiply, one command per pass.
- **Clocks per decision**: from the first clock the result is valid to the clock the
  core's store of the command is accepted, over 64 trials. Ranges are over the trials (the
  case taken in (a), the branch taken in (c)).
- **History dependence**: the same binary and the same result values run three ways
  (results 20-60 clocks apart; 100-300 apart; 6000 apart with a pseudo-random branchy loop
  between trials). A trial whose clocks differ between the runs depends on history.
- **FPGA**: out-of-context synthesis, placement and routing with `phys_opt` (scripts
  `syn/ooc.tcl`, `syn/queue.sh`), one job at a time. "core" = the core alone with its
  ports as OOC ports; "sys" = core + 16 KB block RAM + register block + helper block with
  registered I/O (`rtl/cond_top.sv`). fmax = 1 / (period − WNS) at the routed result.
- **Harness variants** (suffix): `_rr` registers the data request before anything decodes
  it; `_rrr` also registers the read data after the memory/register mux. Each costs one
  clock per load or store and is in the clocks below where named.

## Configurations

| Name | Core | Commit | Language | Licence | Notes |
|---|---|---|---|---|---|
| rq_pred_mul | RISC-Q | 243d814d | SpinalHDL → Verilog | MIT | as shipped: BTB + GShare, Zmmul |
| rq_nopred_mul | RISC-Q | 243d814d | SpinalHDL → Verilog | MIT | `pluginsNoPredict`, Zmmul |
| rq_nopred_nomul | RISC-Q | 243d814d | " | MIT | RV32I only |
| rq_np_mulreg | RISC-Q + patch 0002 | | " | MIT | multiplier operands registered (multiply 4 clocks) |
| rq_np_nofwd(_mulreg) | RISC-Q (their `aluNoFastForward`) | | " | MIT | no distance-1 forward |
| rq_np_short | RISC-Q + patch 0002 | | " | MIT | 5 stages (register read merged into decode) |
| rq_np_zicond / zbs / zbb / ext | RISC-Q + patch 0003 | | " | MIT | lab plugin; ext = all three |
| rq_np_zicond_mulreg, rq_np_ext_mulreg | RISC-Q + 0002 + 0003 | | " | MIT | the two combined |
| ibex_small | Ibex | fc139e93 | SystemVerilog | Apache-2.0 | RV32IMC, fast multiplier, no WB stage |
| ibex_maxperf | Ibex | fc139e93 | SystemVerilog | Apache-2.0 | single-cycle multiplier, branch target ALU, WB stage |
| ibex_small_zbb | Ibex | fc139e93 | SystemVerilog | Apache-2.0 | + RV32B balanced |
| pico_barrel / 2cyc / small | PicoRV32 | ef203c2b | Verilog | ISC | barrel shifter / two-cycle ALU / neither; fast mul + div |

Toolchains: GCC `-march=rv32i_zmmul` (RISC-Q), `rv32im` (Ibex, PicoRV32), plus `_zicond_zbs_zbb`
for the extension variants; clang `--target=riscv32-unknown-elf` with the same strings.
Both compilers accept every string and emit the instructions (checked in the disassembly).

## Clocks per decision (measured; GCC / clang)

First command; for (b) first and last command. `*` = history dependent.

| Config | (a) | (b) | (c) |
|---|---|---|---|
| rq_pred_mul | 15-24* / 24-31 | 28,35 / 30,34 | 16-22* / 17-23* |
| rq_nopred_mul | 15-24 / 24-31 | 28,35 / 30,34 | 17-21 / 18-22 |
| rq_nopred_nomul | 15-24 / 24-31 | 28,35 / 30,34 | 118-122 / 120-124 |
| rq_np_mulreg | 15-24 / 24-31 | 28,35 / 30,34 | 18-22 / 19-23 |
| rq_np_nofwd | 15-26 / 26-34 | 28,35 / 31,35 | 20-23 / 20-23 |
| rq_np_nofwd_mulreg | 15-26 / 26-34 | 28,35 / 31,35 | 21-24 / 21-24 |
| rq_np_short (5 stages) | 14-23 / 23-29 | 28,35 / 30,34 | 17-20 / 18-21 |
| rq_np_ext | 15-24 / 24-31 | 28,35 / 30,34 | 19 / 19 |
| rq_np_zicond_mulreg | 15-24 / 24-31 | 28,35 / 30,34 | 20 / 20 |
| rq_np_mulreg_rr | 16-26 / 26-33 | 30,39 / 32,38 | 19-23 / 20-24 |
| rq_np_mulreg_rrr | 18-29 / 29-36 | 33,44 / 35,43 | 21-25 / 22-26 |
| **rq_np_zicond_mulreg_rrr** | 18-29 / 29-36 | 33,44 / 35,43 | 23 / 23 |
| ibex_small | 10-16 / 17-21 | 24,30 / 27,31 | 14-15 / 14-15 |
| ibex_maxperf | 8-15 / 15-19 | 21,25 / 25,27 | 10 / 11 |
| pico_barrel | 33-60 / 60-76 | 93,115 / 105,119 | 47-48 / 47-48 |
| pico_2cyc | 34-62 / 61-77 | 93,115 / 105,119 | 48-49 / 48-49 |
| pico_small | 33-62 / 62-78 | 102,124 / 127,141 | 49-50 / 49-50 |

With the **helper registers** (below) the same decisions take, GCC / clang:

| Config | (a) | (b) |
|---|---|---|
| RISC-Q (every variant but nofwd and _rr/_rrr) | 6-10 / 5 | 14,21 / 14,18 |
| RISC-Q `_rr` | 7-11 / 6 | 16,25 / 16,22 |
| RISC-Q `_rrr` | 9-13 / 8 | 19,30 / 19,27 |
| rq_np_nofwd(_mulreg) | 6-11 / 5 | 14,21 / 14,18 |
| ibex_small | 6-10 / 5 | 11,17 / 13,17 |
| ibex_maxperf | 4-8 / 4 | 10,14 / 12,14 |
| PicoRV32 (all) | 19-35 / 15 | 38-45, 60-77 / 46-63, 60-77 |

((c) is arithmetic after the read and does not change.) Polling `RES_POLL` instead of the
stalling read adds 0 to about 15 clocks of phase jitter (e.g. rq_nopred_mul GCC (a) 18-35).

**Optional instructions** (measured, clocks):
- Zicond makes (c) branch-free: 19 for every trial with both compilers (17-21 / 18-22
  without), so the time no longer depends on the data either.
- Zbb `cpop` for parity/majority in (b) written with `__builtin_parity`/`__builtin_popcount`:
  RISC-Q GCC 45,53 → 19,31; clang 28,32 → 21,25. Ibex small GCC 29,36 → 14,23. Written with
  the hand-coded bit tricks of `bench.c` the compilers do not use Zbb/Zbs and nothing
  changes.
- Zbs: GCC uses `bexti` (2 per routine); no clock change in a/b/c.
- Divide vs Zmmul + soft division (libgcc, 48 signed/unsigned cases, all correct with both
  compilers): RISC-Q 39-780 clocks (no predictors), 39-505 (predictors); Ibex soft 20-398;
  Ibex maxperf hardware divider 7 or 42; PicoRV32 hardware 58 (GCC) / 87 (clang).
- C (compressed): RISC-Q has no C; with one-cycle BRAM it would only save memory. Zicsr/
  Zicntr: not assessed (the routines use the register block's time counter instead).

## History dependence (measured)

Only RISC-Q with its predictors: (a) GCC 3/64 trials (e.g. trial 50: 19 clocks plain,
24 after the disturbing loop); (c) 39/64 (GCC), 27/64 (clang), up to 5 clocks either way
(predictors also make some trials faster: 17 vs 22). Every other configuration, RISC-Q
without predictors included, gives identical clocks for every trial in all three runs.

## What an exact emulator must model

- **RISC-Q without predictors** — `model/rq_timing.py`, checked: every data-bus request
  clock agrees with the RTL on 40 random programs per variant (mixes of every class,
  back-to-back dependences, loops, jal/jalr, the extensions) and on the 30 benchmark runs
  per variant (plain, delayed, disturbed, polled, helper). The rules:
  1 clock per instruction; load/store + (response clock − request clock: 1, 2 with `_rr`,
  3 with `_rrr`); multiply +3 (+4 with mulreg); taken branch/jal/jalr +5 (+4 on rq_np_short); +1 when the previous
  instruction is a load, shift, slt*, xor/or/and(i), multiply, CSR or extension op and its
  rd equals the **rs1 or rs2 field** of this one (fields compared even when they hold
  immediate bits; with nofwd, add/sub/lui/auipc too); none after jal/jalr. Five numbers
  and one table: an instruction-set simulator plus a counter.
- **RISC-Q with predictors** — the BTB and GShare state (their sizes, index and hash, the
  update timing relative to the pipeline) and the history across trials; exact
  emulation means a bit-true copy of both tables. Not attempted: estimate days, and every
  predictor change in their repo breaks it.
- **Ibex** (no icache): fetch-FIFO and prefetch timing, multiplier/divider cycle counts
  per operand (the divider is data dependent: 7 or 42 measured), taken-branch and jump
  penalties per configuration. Not checked here against the RTL (*estimated*: similar size to RISC-Q's
  model, plus the prefetch buffer).
- **PicoRV32**: fixed cycles per instruction class (documented in its README); simplest,
  but 2-4 × slower per decision.

## FPGA results (measured, OOC routed; `results/fpga.txt`)

| Job | Target | fmax MHz | Met | LUT | FF | BRAM | DSP | Limiting path |
|---|---|---|---|---|---|---|---|---|
| core rq_pred_mul (as shipped) | 599.04 | 554 | no | 1592 | 1645 | 0 | 4 | ALU result |
| core rq_nopred_mul | 599.04 | 550 | no | 1811 | 1306 | 0 | 4 | forwarded operand into the multiplier DSP |
| core rq_nopred_nomul | 599.04 | 631 | yes | 1643 | 1055 | 0 | 0 | |
| core rq_np_nofwd | 599.04 | 544 | no | 1801 | 1393 | 0 | 4 | multiplier DSP |
| **core rq_np_mulreg** | 599.04 | **624** | yes (+67 ps) | 1811 | 1296 | 0 | 4 | ALU adder → result |
| core rq_np_nofwd_mulreg | 599.04 | 625 | yes (+68 ps) | 1761 | 1298 | 0 | 4 | ALU adder (no gain from dropping the forward) |
| **core rq_np_zicond_mulreg** | 599.04 | **610** | yes (+29 ps) | 1501 | 1288 | 0 | 4 | write-back → operand |
| core rq_np_ext / ext_mulreg | 599.04 | 540 / 541 | no | 2323 / 2293 | | 0 | 4 | Zbb clz/cpop/min-max result |
| core rq_np_short (5 stages) | 299.52 | 337 | yes | 1470 | 1095 | 0 | 4 | (not pushed) |
| helper block alone | 599.04 | 688 | yes | 173 | 110 | 0.5 | 0 | |
| sys rq_np_mulreg, direct harness | 599.04 | 449 | no | 2082 | 1663 | 4.5 | 4 | core address adder → harness decode → BRAM WE / helper |
| sys rq_np_mulreg_rr | 599.04 | 523 | no | 2024 | 1711 | 4.5 | 4 | BRAM clock-to-out → core load alignment |
| sys rq_np_zicond_mulreg_rr | 599.04 | 479 | no | 1824 | 1736 | 4.5 | 4 | same |
| **sys rq_np_mulreg_rrr** | 599.04 | **618** | yes (+51 ps) | 2152 | 1747 | 4.5 | 4 | write-back → operand |
| **sys rq_np_zicond_mulreg_rrr** | 599.04 | **604** | yes (+12 ps) | 1777 | 1736 | 4.5 | 4 | operand path |
| sys ibex_maxperf | 599.04 / 299.52 | 184 / 188 | no / no | 2874-2934 | ~1290 | 4.5 | 4 | decode → address → BRAM address (20 levels) |
| sys ibex_small | 299.52 | 211 | no | 2994 | 1234 | 4.5 | 1 | decode (16 levels) |
| sys pico_barrel | 299.52 | 369 | yes | 1649 | 1122 | 4.5 | 4 | multiplier input |

Findings:
- RISC-Q as shipped does not reach 599.04 MHz: the multiplier takes forwarded operands
  straight into its DSPs. Registering them (patch 0002, +1 clock per multiply) gives
  624 MHz core-only. Dropping the forward network or the predictors gains nothing more;
  the ALU adder is then the limit.
- In a system the core's data port must be registered on both sides: its address comes
  straight from the execute adder and its load data goes straight into alignment logic.
  With request and response registered in the harness (`_rrr`), the whole system routes at
  618 MHz (604 with Zicond): +2 clocks per load or store.
- The margins are thin (12-67 ps OOC); a full design may need floorplanning or one more
  register at the bus. *Estimated*, not built in the full design.
- Zicond costs nothing measurable; full Zbb does (541 MHz): its count/min-max results
  would need a second cycle to run at 599.04.
- Ibex does not reach 299.52 MHz in this harness (184-211 MHz; long decode-to-address
  paths), so it would run at 149.76 MHz. PicoRV32 reaches 299.52.

ns per decision at the clock each configuration meets (clocks measured × period), GCC:

| Config @ clock | (a) | (b) last | (c) | (a) with helper | (b) last with helper |
|---|---|---|---|---|---|
| rq_np_zicond_mulreg_rrr @ 599.04 | 30-48 | 73 | 38 | 15-22 | 50 |
| rq_np_mulreg_rrr @ 599.04 | 30-48 | 73 | 35-42 | 15-22 | 50 |
| rq_np_short @ 299.52 (core-only met; system *estimated*) | 47-77 | 117 | 57-67 | 20-33 | 70 |
| ibex_maxperf @ 149.76 | 53-100 | 167 | 67 | 27-53 | 93 |
| pico_barrel @ 299.52 | 110-200 | 384 | 157-160 | 63-117 | 200 |

At half rate the handoff to the 599.04 MHz side is a registered crossing: about + 1 core
clock each way (*estimated*, not built).

### riscv-formal fixes 0005/0006: measured cost (2026-12-12)

Same OOC flow, part, constraint and harness as the table above (`syn/ooc.tcl` unchanged,
sources staged as `syn/queue.sh` does); raw numbers in `results/fpga-riscq-fixes.txt`.
"0005" gates the decoder's side-effect flags with `LEGAL`; "0006" makes a misaligned taken
target trap (3:1 redirect select, PC carried to jumpAt for `mepc`).

| Build | sys `_rrr` WNS / WHS ps | sys fmax MHz | sys LUT / FF / DSP | core WNS ps | core fmax | core LUT / FF |
|---|---|---|---|---|---|---|
| original (0001-0004) | +12 / +42 | 603.5 | 1777 / 1736 / 4 | +29 | 609.8 | 1501 / 1288 |
| + 0005 | −9 / +44 | 595.9 | 1806 / 1735 / 4 | +18 | 605.7 | 1514 / 1288 |
| + 0005 + 0006 | **+14** / +43 | **604.2** | 1834 / 1774 / 4 | −6 | 597.0 | 1547 / 1320 |

- The original reproduces the recorded result exactly (+12 ps, 1777 / 1736; core +29 ps,
  1501 / 1288): the flow is deterministic, a re-run with identical inputs gives identical numbers.
- Placement noise: the same three system builds with the constraint moved by ∓9 ps
  (1.660 / 1.678 ns) give fmax 610.9 / 580.4 (original), 602.4 / 592.1 (+0005),
  604.6 / 594.9 (+0005+0006). The original alone spans 580-611 MHz across three nearly equal
  constraints, so the differences between the three builds (−9 to +14 ps) are inside the
  noise. No build has real margin at 599.04 MHz; the recorded +12 ps was a favourable placement.
- Cost: +57 LUT, +38 FF in the system (+29 LUT from 0005, +28 LUT and +39 FF from 0006),
  BRAM and DSP unchanged. Yosys had estimated +18 LUT, +31 FF.
- Worst paths: in the failing builds they are paths that were already critical (sys +0005:
  execute operand → branch `TAKE`; core +0005+0006: decode `RS2` → forward select → `SRC2`,
  5 levels, the same write-back → operand path that limits the original). The system build
  with both patches is limited by the ALU adder (`SRC1` → `ALU_RESULT`).
- 0006's new logic is not near critical: worst slack into the PC register (through the
  widened redirect) +62 ps (original +97), into `mepc` +83 ps (original +138).
- 0005 is visible: Vivado maps "flag AND `LEGAL`" onto the decode registers' synchronous
  reset pins, and `Fetch.WORD` → legality decode → R becomes a near-critical family: the
  worst path to the decode registers goes from +115 ps (original) to −8 ps (+0005) and +27 ps
  (+0005+0006), and it is the worst path of core +0005 (+18 ps) and of sys +0005+0006 at
  1.660 ns (+6 ps). If it ever limits, the gate can move one stage earlier (decode `LEGAL`
  into the skid) at no change in behaviour (*estimated*, not built).
- The cheaper `mepc` variant (`mepc = LINK_PC − 4` at jumpAt, `LINK_PC` is already there for
  the redirect) would drop the 32-bit PC register 0006 adds (about −30 FF) for a 30-bit
  decrement on `mepc`'s input (about +8 LUT and a carry chain on a path with +83 ps); it would
  not move the worst path. Not built (*estimated*), because 0006's logic is not what limits.

## Verification of RISC-Q (reproduced and independent)

- **Their lock-step** (`RvTestSim`, RVLS/Spike compares every retired instruction):
  43/43 riscv-tests and 7/7 of our ELFs (routines, both compilers, the division test) on
  every variant: as shipped, no predictors, mulreg, nofwd, nofwd_mulreg, short, full.
  Mutation check: SRL made arithmetic is caught; OR made XOR is not, because no program
  runs OR on overlapping bits — the lock-step checks only what the programs execute.
- **Extensions**: directed-random programs (`exttest/gen_exttest.py`: edge operands, every
  shift amount, dependent pairs, random mixes, ~15 000 instructions) pass lock-step for
  Zicond, Zbs, Zbb and all three. SpinalHDL's Spike fork lacks Zicond: patch
  `spike/0001-zicond.patch` adds it.
- **riscv-arch-test 3.10.0** on the generated Verilog in our bench, against Spike
  signatures (upstream Spike for B and Zicond): 43/43 I+M for every speed variant and
  rq_np_short; 26/26 Zbb+Zbs and 45/45 Zicond+I+M on rq_np_ext; 39/39 without M.
- **Toolchain**: `-march=rv32i_zmmul` works in GCC 15.2 (it selects the rv32i multilib) and
  clang 23.1 (links GCC's libgcc; there is no riscv32 compiler-rt in the distribution);
  soft division correct with both.
- **riscv-formal**: run on rq_np_zicond_mulreg through an RVFI plugin
  (`slab/formal/riscq/`, branch `lab/riscq-formal`). With misaligned accesses/targets and illegal
  words excluded, all RV32I and Zicond instruction checks and `ill unique causal pc_bwd reg
  liveness` pass at the standard depths, `pc_fwd` at cycle 20; the multiplications pass with
  riscv-formal's ALTOPS semantics patched in, the real-product checks did not finish. New
  findings: illegal words trap but can also write rd, access the data bus or send fetch past the
  handler; a misaligned branch/jump target does not trap. Patches 0005 (decoder gates the
  side-effect flags with LEGAL) and 0006 (misaligned target traps) fix both: with illegal words
  and misaligned targets allowed, all of the checks above pass, the planted-bug mutants are
  caught, and the fixed core passes the lock-step (43/43, 8/8 of our ELFs with the Zicond
  test) and riscv-arch-test (43/43, 45/45) runs. Vivado OOC (section "riscv-formal fixes
  0005/0006: measured cost"): system `_rrr` +14 ps with both patches (original +12, +0005 −9),
  +57 LUT, +38 FF; the differences are inside placement noise and 0006's redirect/`mepc` logic
  is not near critical.
- **Findings in RISC-Q** (not reported to them):
  1. Misaligned loads and stores neither trap nor work: `lw` at address+1 returns the
     aligned word shifted (0x00443322 for 0x44332211 / 0x88776655), a misaligned `sw`
     loses its upper bytes. The privileged spec allows trapping or handling, not
     silent wrong data. Their documents call misaligned access out of scope. Ibex splits
     the access; PicoRV32 traps.
  2. Performance only: the interlock compares the rs1/rs2 fields of every instruction,
     so an I/U/J-type whose immediate bits equal the previous rd waits a clock.

## Helper registers (any core)

`rtl/q2_helper.sv`: a plain request/grant/response slave (one outstanding access) beside
the result register; C header `sw/qick2_helper.h` (draft fragment of `qick2.h`). Masked
extract (pext), popcount, parity, majority, a 256 × 32 lookup table indexed by the
extracted bits, stalling reads of each (answer the clock after the result is valid; the
LUT one clock later), a stalling WAIT_UNTIL(time) write. Self-checking bench
`tb/tb_q2_helper.sv` (2212 checks, latencies included): passes in Verilator; the xsim run
(`syn/xsim_helper.sh`) waits for a free Vivado slot and has not run yet. It halves (a) and (b) on every core (table above) with plain
RV32I loads, and needs nothing from the compiler.

## Recommendation

1. **RISC-Q without predictors, multiplier operands registered, Zicond, at 599.04 MHz
   (ratio 1)**, with the data port registered on both sides and the helper registers.
   Measured: the system routes at 604 MHz OOC; decisions take 15-22 ns for (a) and
   38 ns for (c) with no dependence on history or data; a five-number model reproduces
   every clock; lock-step and arch tests pass. Risk: 12 ps of OOC margin (51 ps without
   Zicond) — the first thing to check in the full design. Add patches 0005/0006 (illegal
   instructions and misaligned targets trap cleanly; riscv-formal) once their OOC timing is
   rerun.
2. Predictors off: they make timing history dependent (up to 5 clocks) and gain no fmax.
3. Zicond on (free); Zbs and full Zbb off (Zbs gains nothing measurable; Zbb costs about
   70 MHz unless split over two cycles). Use the helper block for parity/popcount/table
   decoding instead: it halves (a) and (b) on any core and needs no compiler support.
4. Half rate is not better: the 5-stage RISC-Q at 299.52 MHz is 1.6× slower per decision,
   Ibex does not reach 299.52 in this harness, PicoRV32 is 4× slower.

## Not measured

- VexRiscv (optional) not built.
- Ibex and PicoRV32 timing models not written or checked (only RISC-Q's).
- In-design timing (beside the generator and tProc), only OOC.
- Systems not built: RISC-Q 5-stage at 299.52, any `_rrr` variant of Ibex/PicoRV32, and
  the zicond/zbb-only cores at 599.04 without mulreg.
- RISC-Q's own `PathAnalysis` tool not run; Vivado's path reports used instead.

## RISC-Q's own numbers (theirs, not reproduced in this form)

Their benchmark: core-only OOC at a 1000 MHz target, no `phys_opt`, fmax = 1/(period −
WNS): 590 MHz without multiply, ~508 MHz with; their comparison document lists 652 / 570 /
666 MHz for other configurations.
