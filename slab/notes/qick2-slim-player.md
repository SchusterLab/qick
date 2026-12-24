# QICK II: a player and generator with half the LUTs

Status: 2026-12-23. RTL, simulation, out-of-context (OOC) place-and-route, and one full 16-channel
image that meets timing. Not run on a board. Background: `qick2-one-image.md` (branch `lab/qick2-usecases`),
`qick2-player-rtl.md`.

## Short answer

- **One channel (player + generator) falls from 17,477 to 9,636 LUT, routed OOC: 7,841 less (45 %).**
  The one-image plan needed about 4k less.
- Slack improves: player +0.067 to **+0.178 ns**, generator +0.226 to **+0.372 ns** (routed OOC at
  1.860 ns, 537.6 MHz, same tool settings).
- **The full 16-channel image (`x16-slim`) meets timing: setup +0.000 ns, hold +0.010 ns, bus skew
  met.** It uses 190k LUT (44.7 %); the reference had 328k (77.0 %) and missed by 0.167 ns.
- **There is no setup margin.** The router ended at -0.013 ns and the last optimisation step closed it.
  Another build of the same design could miss by a little.
- The one-image plan with 16 channels: about 245k LUT, 58 % (est), against 382k (90 %) before.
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

## Full image: x16-slim against x16-ref

Same configuration, build script and constraints; only the player and generator sources and their
parameters differ. **The tool versions differ too:** the reference was built with Vivado 2026.2, this
one with 2024.1, so part of the timing change could be the tool. The areas are far enough apart that
this does not matter there.

| | x16-ref | x16-slim |
|---|---|---|
| Setup WNS | -0.167 ns, 3884 failing endpoints | **+0.000 ns, none failing** |
| Hold WHS | +0.010 ns | +0.010 ns |
| Bus skew, worst of 74 bounds in x16-slim | +0.557 ns | +0.797 ns |
| LUT | 327,605 (77.0 %) | **190,188 (44.7 %)** |
| FF | 467,294 (54.9 %) | 410,103 (48.2 %) |
| RAMB36 | 414.5 (38.4 %) | 414.5 (38.4 %) |
| URAM | 72 (90 %) | 72 (90 %) |
| DSP | 912 (21.3 %) | 1,168 (27.3 %) |
| Player 0 / generator 0, LUT | 9,233 / 8,901 | 5,126 / 4,448 |

Worst setup paths, all on the 537.6 MHz clock:

| Slack | Path | Levels | Wiring |
|---|---|---|---|
| +0.000 ns | player 5, horizon compare (`hz[0].H` to `hz[9].le`) | 4 | 77 % |
| +0.007 ns | generator 8, output register (`y` to `dout`) | 3 | 82 % |
| +0.009 ns | player 1, block table to next block's length | 0 | 46 % |
| +0.011 ns | player 8, start time compare (`tk` to `cq_due3`) | 3 | 75 % |

- The reference's failing path is not among the 100 worst.
- Most of these delays are wiring. To gain margin, give the horizon compare one more register, or
  loosen the placement regions, which are still sized for the larger channel. Neither was tried.
- Every net is routed. Synthesis warns that the conductor's register file has no initial contents;
  the earlier image g1 gives the same warning from the same source.

The option is `[player] slim = true` (`q2cfg`). It sets `SLIM`, `PASS = 0` and `T_OFF` 11, and moves
the constants that programs and the emulator read: player time is system time + 6 (was 15), and the
DAC word for player time T leaves at T + 45 (was 54). It cannot be combined with ramps or `pipe = 13`.

Bench of the whole core before the build (`run_core.py`, DAC words against the emulator):

| Configuration | Result |
|---|---|
| x16-slim without readouts and conductor, 16 tones | ok, all 32 comparisons equal, latency 45 |
| Two channels, readout, averager, conductor with command slices, slim | ok |
| Two channels with a multi-tone block, six readouts, conductor, slim | ok |
| Two channels, not slim, with and without averager | ok |

The bench cannot run x16 with its readouts: it expects a second tone on one DAC. The full x16
combination of readouts and conductor was therefore not simulated.

## 16 channels in the one-image plan

| | LUT | DSP |
|---|---|---|
| One-image plan with four single-tone readouts, not slimmed (est) | 382k (90 %) | 2966 (69 %) |
| Slimming, measured in the full image | -137k | +256 |
| **One-image plan, slimmed (est)** | **245k (58 %)** | **3222 (75 %)** |
| With the plan's additions 30 % larger or smaller (est) | 228k-261k (54-61 %) | |

- The plan's additions (streaming, memory controller, interpolation, about 55k LUT) are code-level
  estimates. The plan's image has not been built.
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

- x16-slim has not been on a board, and must not be put on one yet.
- No second build, so the spread of the setup slack from build to build is unknown.
- `slim` with ramps or `pipe = 13` was never simulated; the configurator refuses it.
