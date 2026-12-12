# Formal pilot: `ctrl_sg_v6` (axis_signal_gen_v6 control block)

Two generic theorems about the control block `firmware/ip/axis_signal_gen_v6/src/ctrl_sg_v6.sv`,
proved with open tools on the unmodified RTL, for the original (upstream `b2abda7b`) and the
short-pulse fix (`84d0fd661`, branch `feat/fw-sg-v6-short-pulse`, end the pulse at
`cnt_nsamp_r <= 2` instead of `== 2`).

## Running

Needs YosysHQ OSS CAD Suite (yosys with the bundled `slang` plugin, sby, bitwuzla, abc).
Used: release `2026-11-28` (`oss-cad-suite-linux-x64-20261128.tgz`, Yosys 0.71+140, SBY v0.71-7).

    OSS_CAD=/path/to/oss-cad-suite ./run_all.sh          # the fast tasks
    OSS_CAD=/path/to/oss-cad-suite ./run_all.sh --slow   # also the unstrengthened PDR / k-induction

`get_rtl.sh` (called by `run_all.sh`) extracts both versions of the RTL from git into `rtl/`,
renamed `ctrl_sg_v6_orig` / `ctrl_sg_v6_fix`; nothing else in them changes. Each line printed
is a task, its expected result and its result. Single task: `sby -f thm1.sby fix_kindstr`.
Counterexample waveforms are in `<task>/engine_0/trace*.vcd`.

## Environment for both theorems

Inputs are free on every clock: `fifo_empty_i` and all 160 bits of `fifo_dout_i` (any nsamp,
mode, outsel, stdysel, phrst, frequency, phase, address, gain). No FIFO model, so the results
hold for any source behind the ports. Reset (`rstn = 0`) on the first clock only. Default
parameters (`N = 16`, `N_DDS = 16`).

## Theorem 1, "never hangs" (`thm1_never_hangs.sv`)

The block accepts a word while `fifo_rd_en_o = 1` (READ_ST). Let `n` be the nsamp field
(`fifo_dout_i[143:128]`) on the last clock the block was accepting. In every reachable state
after reset, for every input sequence:

- (a) `fifo_rd_en_o` is never low for more than `max(n,2) - 1` consecutive clocks;
- (b) every low run lasts exactly `max(n,2) - 1` clocks.

So a word of nsamp `n` occupies the block for exactly `max(n,2)` clocks, after which it accepts
again; the constant K beyond the pulse is 0. Inputs during the pulse do not matter (CNT_ST
ignores them), so "if no new input arrives" is not needed.

| Task | Block | Engine | Result |
|---|---|---|---|
| `fix_kindstr` | fix | k-induction, depth 2, with 3 invariants on the internal counter | **proved** (unbounded) |
| `fix_kind` | fix | k-induction, depth 20, no invariants | induction fails (needs depth ~65536) |
| `fix_pdr`, `fix_ric3`, `fix_suprove` | fix | IC3/PDR engines, no invariants | no result (stopped after 33, 14, 14 min) |
| `orig_kind`, `orig_pdr` | original | same | **fails at step 3** |
| `fix_cover` | fix | cover | nsamp 0, 1, 2 words complete; nsamp 0xffff starts |

Counterexamples on the original: smtbmc picks the all-zero word (nsamp 0), pdr the word with
only bit 128 set (nsamp 1); accepted on the clock after reset, the counter wraps (0 -> 0xffff,
or 1 -> 0) and the block is still busy on the second clock, where the bound is 1.

The invariants (`STRENGTHEN`, hierarchical references into the DUT, proved, not assumed): the
state is READ_ST or CNT_ST; in CNT_ST, if `n >= 2` then `cnt_nsamp_r >= 2` and
`cnt_nsamp_r + low = n`, else `low = 0` and `cnt_nsamp_r = n`.

## Theorem 2, "the fix equals the original outside the bug condition" (`thm2_miter.sv`)

Miter of `ctrl_sg_v6_orig` and `ctrl_sg_v6_fix` on the same clock, reset and inputs.
Assumption: every word the block starts to play has nsamp >= 2 (on each clock where the block
leaves READ_ST, i.e. `fifo_rd_en_o = 1` and the FIFO is not empty or the last loaded word is
periodic, `fifo_dout_i[143:128] >= 2`; the periodic bit is rebuilt from the ports). This is the
condition stated in the fix's commit message (the library sends 3 or more). Claim: all seven
output ports (`fifo_rd_en_o`, `dds_ctrl_o` all 16 lanes, `mem_addr_o`, `gain_o`, `src_o`,
`stdy_o`, `en_o`) are identical on every clock after reset.

| Task | Engine | Result |
|---|---|---|
| `restr_kindstr` | k-induction, depth 1, with "every register equal" invariants | **proved** (unbounded) |
| `restr_kind` | k-induction, depth 12, no invariants | induction fails |
| `restr_pdr` | abc pdr, no invariants | no result (stopped after 25 min, frame 9) |
| `free_bmc` | bmc, no assumption | **fails at step 3**: word with nsamp 1, `fifo_rd_en_o` differs |
| `restr_cover` | cover | a word plays (`en_o`, gain 0x1234) and a periodic word restarts |

Modelling choice: the registers the RTL does not reset (the phase multiplier pipeline) power up
as 0 in both copies (`zinit -all`), as on the FPGA; with free power-up values the two copies
start with different garbage in those registers and differ for a few clocks after reset.
The invariant set (`STRENGTHEN`) asserts that every flop of the original equals the same flop
of the fix (the list is every `reg`/`logic` flop of the RTL), that the state is READ_ST or
CNT_ST, and that the fix's counter is >= 2 while counting. It is checked on every clock,
including the power-up clock.

Sanity check run once by hand (not in `run_all.sh`): with the fix mutated to `<= 3`, the
restricted miter fails at step 3, so the assumption does not make the theorem vacuous.

## Results and cost (pilot, 2026-12-12)

Wall times on a shared, heavily loaded 64-core machine (load average about 90); the first
number is from the development runs, the second from a clean `run_all.sh`, which includes
yosys/slang start-up under load.

| Task | Result | Wall |
|---|---|---|
| thm1 `fix_kindstr` | proved, k-induction depth 2 | 0.9 s / 9.2 s |
| thm1 `orig_kind` / `orig_pdr` | fails at step 3 (nsamp 0 / nsamp 1) | 0.8 s / 6.5 s; 1.0 s / 6.9 s |
| thm1 `fix_kind` (no invariants, depth 20) | induction step fails | 9.3 s |
| thm1 `fix_pdr` / `fix_ric3` / `fix_suprove` (no invariants) | no result | stopped at 33 / 14 / 14 min |
| thm2 `restr_kindstr` | proved, k-induction depth 1 | 46.5 s / 25.8 s |
| thm2 `free_bmc` | fails at step 3 (nsamp 1) | 3.2 s / 12.8 s |
| thm2 `restr_kind` (no invariants, depth 12) | induction step fails | 94 s |
| thm2 `restr_pdr` (no invariants) | no result | stopped at 25 min |

Property code (non-blank, non-comment lines): `thm1_never_hangs.sv` 51 (of which DUT
instantiation and wires 15, environment and observer 14, the two assertions 2, invariants 10,
covers 6); `thm2_miter.sv` 73 (instantiation 20, environment 13, assumption 1, assertions 7,
invariants 25, covers 2); sby files 30 + 35.

What needed manual work:
- Front end. Yosys's own `read_verilog -sv` parses the RTL (typedef enum, `always_comb`), but
  not hierarchical references, which the invariants need; the slang plugin in the suite does.
- Invariants. No unbounded engine proved either theorem as stated. Theorem 1 needs the relation
  between the observer's run length and the block's 16-bit down counter (3 lines). Theorem 2
  needs register correspondence: every flop equal in both copies, plus "counter >= 2 while
  counting" for the fix. The equality list is mechanical (every flop of the RTL); the k-induction
  attempts with only the 8 "hidden" registers stalled in the solver.
- slang keeps the per-lane phase arrays as memories with free initial contents, which `zinit`
  does not touch, so the equality invariants failed at power-up until `memory_map` was added.
- Registers without reset (the multiplier pipeline) need a power-up model for the miter
  (`zinit -all`, all zero as on the FPGA).
- The miter invariants must hold on the power-up clock too; guarded by "after reset" they let
  induction start from a pre-reset state with unequal copies.
- No abstraction of wide counters was needed; bitwuzla handled the 32-bit datapath and the
  16-bit counters directly.
