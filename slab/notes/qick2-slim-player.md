# QICK II: a player and generator with half the LUTs

Status: 2026-12-23. RTL, simulation and out-of-context (OOC) place-and-route. Not built in a full
image, not run on a board. Background: `qick2-one-image.md` (branch `lab/qick2-usecases`),
`qick2-player-rtl.md`.

## Short answer

- **One channel (player + generator) falls from 17,477 to 9,636 LUT, routed OOC: 7,841 less (45 %).**
  The one-image plan needed about 4k less.
- Slack improves: player +0.067 to **+0.178 ns**, generator +0.226 to **+0.372 ns** (routed OOC at
  1.860 ns, 537.6 MHz, same tool settings).
- **16 channels: about 257k LUT, 60 % (est)**, against 382k (90 %) before. The 75-80 % target is met
  with about 62k LUT to spare. Whether the full image meets timing is not known until it is built.
- No use case in the one-image list is lost. What goes is listed below; no player command reaches it.
- Everything is behind the parameter `SLIM`, default 0. The default build is unchanged in function.
  Its size moves slightly at synthesis: player 9100 to 9318 LUT, generator 9294 to 9325, mostly shift
  registers (the delay-line attributes); synthesis slack +0.198 and +0.480 ns. It was not routed again.

## Measurements

Part xczu49dr, 1.860 ns, Vivado 2024.1, parameters of the 16-channel reference (`CHIRP = 0`; envelope
512 words, `N = 9`). The reference image itself was built with 2026.2. URAM is 0 in every row.

| Run | Stage | LUT | of which SRL | FF | CARRY8 | RAMB36 | DSP | WNS (ns) |
|---|---|---|---|---|---|---|---|---|
| Player, baseline | synthesis | 9100 | 937 | 11812 | 459 | 11.5 | 0 | (+0.188) |
| Player, step 1 | synthesis | 5417 | 613 | 8832 | 340 | 11.5 | 0 | (+0.288) |
| Player, step 2 | synthesis | 4953 | 106 | 10739 | 338 | 11.5 | 0 | (+0.209) |
| Generator, baseline | synthesis | 9294 | 1140 | 13221 | 669 | 16.5 | 51 | (+0.480) |
| Generator, step 1 | synthesis | 5244 | 874 | 8943 | 381 | 16 | 67 | (+0.637) |
| Generator, step 2 | synthesis | 4860 | 490 | 11087 | 381 | 16 | 67 | (+0.637) |
| **Player, baseline** | **routed** | **8568** | 511 | 11789 | 459 | 11.5 | 0 | **+0.067** |
| **Player, final** | **routed** | **4914** | 74 | 10467 | 343 | 11.5 | 0 | **+0.178** |
| **Generator, baseline** | **routed** | **8909** | 891 | 13177 | 669 | 16.5 | 51 | **+0.226** |
| **Generator, final** | **routed** | **4722** | 428 | 11043 | 381 | 16 | 67 | **+0.372** |

WNS in brackets is a synthesis estimate, not routed timing. Hold is met in all routed runs. The final
player also has a small fix made after step 2 (starts very late at arrival, below).

Where the baseline's LUTs were (synthesis): in the player, the start queue's counters and selects
about 1.9k, the input stage 0.95k, slot accumulators and snapshot sums 1.2k, snapshot ring 0.5k, held
slot writes 0.45k, record delay lines about 0.6k. In the generator, the sine table's correction
products and adders about 2.9k, quadrant folds 1.1k, small sine ROM 0.6k, output select 0.4k.

## What changed

**Same function, fewer LUTs**

| Where | Change |
|---|---|
| Player, times | Start times are compared with registered times. Before, every queue slot and held slot write had its own 48-bit countdown |
| Player, queue | Times also in LUT RAM, read at the head, in place of 8-way selects |
| Player, tables | Snapshot ring in LUT RAM; the pulse payload is written once, early, not carried along with the start time |
| Player, slots | One adder per accumulator |
| Player, `CHIRP = 0` | The pipeline no longer waits for the ramp products: P_OUT is 6, not 15. A start command reaches the DAC 9 cycles (17 ns) sooner |
| Generator | Both correction products and their rounding in one DSP per lane (+16 DSP per channel) |
| Both (step 2) | Short delays stay in flip-flops. A shift register costs a LUT per bit; flip-flops are plentiful |

**Removed with `SLIM = 1`**

| Removed | Who notices | Use cases |
|---|---|---|
| Today's tProc wave words through the player (`PASS = 0`); they are dropped and set "unsupported" | anyone who drives a channel with old tProc v2 pulses instead of player commands | none |
| Generator: envelope-only and zero output, hold of the last sample, periodic replay, phase reset | the same; the player never asks for them | none (long flat pulses, U21, use long player pulses as before) |
| Read-back of the player's table data registers | debugging only | none |

**Already absent in the reference build:** hardware gain and frequency ramps (`CHIRP = 0`; U19 uses
interpolated envelopes instead, and U14 and U16 where they ramp). `SLIM` also works with `CHIRP = 1`.
The phase group and the random-entry block are not in this RTL, so there was nothing to remove; the
one-image total does not include them.

**Kept:** loops, lookups, slots, timed slot writes, start queue depth, sub-clock flagging and every
fault flag.

**Rules for using it**
- A `SLIM` generator needs `PASS = 0` on its player wrapper: it would play old wave words wrongly.
- With `CHIRP = 0`, `T_OFF` is 11 instead of 20. The DAC then plays at the same system time as before.
- Player time must count during the last 4 cycles of reset.
- A start more than about 2^26 cycles (0.12 s) late is flagged late as before. If a chain of blocks
  ever caught up from there, the point where it does could differ.

## The reference build's failing path

The 16-channel reference failed at -0.167 ns inside player 11, from the boundary decision to the
"time left is zero" flag of the next block (`aF_r` to `rAhz_r`: 4 levels, 78 % wiring). The OOC
baseline has the same path as its second worst.

| Path (routed OOC) | Baseline | Final |
|---|---|---|
| `aF_r` to `rAhz_r` | +0.108 ns, 6 levels | **+0.806 ns**, 3 levels |
| Worst path into `rAhz_r` | +0.108 ns | +0.543 ns |
| Snapshot ring read (baseline's worst) | +0.067 ns | +0.370 ns |

Yes, the change helps it: the flag is now worked out for each candidate block first, and the decision
only selects. The final version's worst path is the fault time stamp (+0.178 ns), a subtraction that
can take one more register if needed. The reference had 4444 failing endpoints, including some in
other players, two generators and the converter crossing; those come from a crowded device, and only
a full build shows how many go away.

## 16 channels

| | LUT | DSP |
|---|---|---|
| One-image plan with four single-tone readouts, not slimmed (est) | 382k (90 %) | 2966 (69 %) |
| Slimming, 16 x measured difference | -125k | +256 |
| **One-image plan, slimmed (est)** | **257k (60 %)** | **3222 (75 %)** |
| With the plan's additions 30 % larger or smaller (est) | 240k-273k (56-64 %) | |
| 16-channel reference as built, slimmed (est) | 202k (47 %) | 1170 (27 %) |

- The saving per channel is measured OOC; the total is an estimate. The plan's additions (streaming,
  memory controller, interpolation, about 55k LUT) are code-level estimates.
- The saving was measured with 512-word envelopes. Nine channels of the reference use 4096 words in
  UltraRAM; the logic changed here is the same, but that build was not run.
- **DSP is now the fullest resource**, because of cubic interpolation (2048 est).

## Checks

| Check | Result |
|---|---|
| Player against the model and the emulator, default build | 358/358 cases, 22157 records, no difference |
| The same on `SLIM = 1`; and with starts sent early | 358/358 each |
| `SLIM = 1, CHIRP = 0`, cases with their ramps removed; and with starts sent early | 358/358 each |
| Default and `SLIM` player side by side (new, `replay.py --lock`): block words written at run time, starts up to 2^30 cycles late | 68.7k cycles, 16.7k pulse starts, no difference |
| Player with the whole generator (`integ_check.py`), default and `SLIM` | every DAC word equal, with and without ramps, three clock phases |
| Generator against its bit model, default, DSP correction only, and slim | bit-exact, same latency |
| DSP correction against the two separate products, every input | no difference |
| Start queue 16 deep, `SLIM` | 3/3; at depth 8 it reports lost commands, like the default |
| Mutants of the `SLIM` code | 8 of 8 caught |

The side-by-side bench came last. While adding it, a real fault was found in the first slim version:
a start already more than 0.12 s late on arrival could have waited instead of starting. Fixed.

`gen_check.py` (step 4 of `run.sh`) does not elaborate: it uses generator ports that changed before
this work. `integ_check.py` covers the same ground and now runs in `run.sh`.

## Not done

- The image generator (`q2cfg`) has no option for this yet. It needs `SLIM`, `PASS = 0` and `T_OFF`
  11 on players and `SLIM` on generators, and the core co-simulation has P_OUT = 15 written in.
- No full image build. The next step is the 16-channel reference with `SLIM` on.
