# QICK II: fewer LUTs in the 16-channel image

Status: 2026-12-26. RTL, simulation, out-of-context (OOC) synthesis and routing. **No 16-channel image
has been built with these changes**, and nothing has run on a board. Before this: `qick2-slim-player.md`,
`qick2-stream-rtl.md`, `qick2-frames.md`.

## Short answer

- The three changed blocks save about 70k LUT over 16 channels and 4 readouts (estimate: routed OOC
  saving x count). The three-frame image was at about 54 % LUT, so about 38 % is expected.
- The price is about 576 DSP (27 % to about 40 %) and 72 block RAM tiles (47 % to about 54 %).
- Slack out of context: player better, generator the same, readout lower but still +0.6 ns (table).
- Every output word, cycle, register and default is unchanged, with the changes behind `SLIM` in the
  player and generator. The readout changed for every build.

## Measurements

xczu49dr, 1.860 ns (537.6 MHz), Vivado 2024.1. Parameters of the image: three frames, streaming, bits;
generator with 4096 envelope words. All rows are **routed out of context**, before and after with the same script.

| Block | LUT | FF | block RAM tiles | DSP | setup slack (ns) |
|---|---|---|---|---|---|
| Player, before | 5840 | 12328 | 11.5 | 0 | +0.119 |
| **Player, after** | **5093** | 12524 | 11.5 | 12 | **+0.156** |
| Generator, before | 4581 | 11341 | 8 | 67 | +0.418 |
| **Generator, after** | **1932** | 9546 | 12 | 82 | **+0.405** |
| Readout, before | 5348 | 6915 | 10.5 | 23 | +0.736 |
| **Readout, after** | **1539** | 5169 | 12.5 | 59 | **+0.616** |

Hold is met in every row. The worst paths after the change in the generator (sample counter to a register
enable) and the readout (time to `t_jump`) are in logic that was not touched, so those two slack differences are
placement, not the new arithmetic. Synthesis: player 5945 to 5157, generator 4707 to 2042, readout 5538 to 1650 LUT.

## What was done

**Generator, 2649 LUT each.** With q the quadrant, u and v the two table values (addresses swapped in odd
quadrants), dkq = q[0] ? dk : -dk and f(w) = floor((dkq w + 511 + q[0]) / 1024), exactly:
cos = (q1 ^ q0 ? -1 : 1)(u + f(v)), sin = (q1 ? -1 : 1)(v - f(u)). So the fold's negations and the
rounding go into the DSP that forms the correction, and the sign goes into the subtract of the next DSP. The
signed dk comes from one block RAM per two lanes. The lane phases ph + j f are one DSP per lane. The carrier
uses the same path. The DSP is instantiated (`cand_gen_dsp`): Vivado's inference left out its pipeline
registers and built the adders from LUTs (synthesis slack +0.106 instead of +0.609 ns).
`outsel` 1 is no longer built with `SLIM`; the player always writes 0, so no program can reach it.

**Readout, 3809 LUT each.** The same method in the readout's tone, plus the window sums in DSPs.

**Player, 747 LUT each.**

| Change | LUT per player (synthesis) |
|---|---|
| Delay lines in flip-flops; queued block numbers in LUT RAM with one read index; arrival compares as one magnitude compare and equalities; time copies as a delay chain; frame value, increment and pulse phase in one three-input adder | 296 |
| The 12 slot accumulators in DSPs, one cycle later (the snapshot had one cycle to spare) and the pulse word's own phase, gain and increment chosen together with a stream record's override | 383 |
| A timed slot write and a start share their time compares (`TS_CMD`); "last entry" decided from a stored flag | 109 |

One detail differs for a host, not for a program: a slot's step written over AXI while the block that uses it
is running takes effect as before relative to the accumulator, whose own update is a cycle later inside.
No output moves.

## Candidates, ranked

Savings are for the image. Done rows are routed OOC x count; the others are estimates.

| # | Candidate | LUT | Timing risk | Verification | State |
|---|---|---|---|---|---|
| 1 | Generator fold, Taylor step, lane phase in DSPs | 42.4k | low | low (bit model) | done |
| 2 | Readout tone and sums in DSPs | 15.2k | low | low (bit model) | done |
| 3 | Player: accumulators, compares, small arrays | 12.0k | low | medium | done |
| 4 | Own arbiter in place of the SmartConnect (5.7k) | ~4k | low | high (two clocks, widths, bursts) | not started |
| 5 | Player: command and record times compared in DSPs | ~4k | medium | medium | not started |
| 6 | Generator wave FIFO of our own (240 LUT each, 80 of them RAM) | ~2k | low | medium (exact latency) | not started |
| 7 | Generator register block (198 LUT, 558 FF each) as LUT RAM | ~2k | none | low | not started |
| 8 | One command merge for all channels instead of 16 | ~1.5k | high (one LUT drives all channels) | low | needs a decision: a host command would wait while the conductor sends one |
| 9 | Register splitter: one valid register and a one-hot select in place of five per region | ~0.4k | none | low | not started |
| 10 | Debug hub | 0.4k | none | none | not started; it is probably the DDR4 controller's |

## Tried or examined, and rejected

- Letting Vivado infer the add/subtract DSPs (above).
- A sign by XOR in front of the DSP: about 26 LUT per lane.
- The splitter's read select as an explicit tree of 4-way selects: 1883 LUT against 1376 (synthesis).
- The player's word tables and record buffers in block RAM: too many tiles, or a different read time.
- Times shorter than 48 bits: changes what happens to a very late command.
- The crossing from the conductor (1.8k in the report) is not large itself. About 1.5k of that is the merge in
  front of the 16 channels, which the tools count there (row 8). In the splitter's 3.3k, about half is its read select.

## Checks

All in simulation.

- Generator against its bit model, ten runs over the option sets: every word and latency equal. 22 mutants, all caught
  (`slab/sim/qick2_generator/mut_lean.py`).
- Readout against its bit model, configurations A, A0, B, B0, B2: bit-exact. 25 mutants, all caught.
- Player against the model's event traces, 358 cases on the default build and four slim ones, no failure; slim
  against default in lockstep, no difference; one to four and eight frames, 400 cases, no failure. 27 slim and 23
  frame mutants, all caught; three more for the shared time compares, all caught.
- Player with the generator against the emulator (`integ_check.py`), default and slim: all DAC words equal, latencies as before.
- Streaming bench: all nine runs pass. 40 mutants, all caught.
- Core bench: `s3-bf1-chip-stream2`, `s3-bf1-chip-n35-avg` and `s3-bf1-chip-frames`: all pass (short form).
- Python tests of `slab/tests`: 653 passed.

After the first report (no RTL change):

- The player's first mutant list: 12 of its 37 entries no longer matched the source (from before this work); repaired.
  36 caught. The other, "late compare on 8 bits of time", is equivalent, as `qick2-player-rtl.md` already found: a late start
  always follows an earlier late fault. Default build, 358 cases.
- Core bench in full length: `s3-bf1-chip-stream2` and `s3-bf1-chip-n35-avg` pass. `s3-bf1-chip-frames`, which had only been run in the
  short form, failed its readout checks: the bench's fixed start time for the readout case (165000) came before the end of its own
  table loads (189622, one more tone than the others), so every window was late, one more result than expected stayed in the FIFO,
  and the later FIFO checks were off by one. Bench schedule corrected (`run_core.py`); rerun in full: passes.
- Corner values, `GEN_CORNERS=<seed>` and `RO_CORNERS=<seed>` of the two `check_rtl.py`: all bit-exact.

| Corner | In the earlier runs | Now |
|---|---|---|
| Gain at +/- full scale | yes (two thirds of pulses) | yes, with 0, 1, -1 |
| I and Q at full scale together | generator: only +,+ on 2 % of samples; readout: about 1 % of samples, independent | every sign pair; readout inputs also with the signs that add up most (sum within 512 of 2^24), weights all at full scale |
| Negative frequencies | yes (random over 32 bits) | also -1, half the rate and one step either side, 0 |
| Phase wrap and table edges | wrap yes; edges by chance | one step around every octant and table step |
| Time counter wrap | readout 32-bit yes; generator no | generator 32-bit; readout 32-bit and 48-bit |
| Chirps | yes; the full-image options have none | extreme rates, with the DSP fold |
| Shortest spacing | 100 starts (generator), 60 windows (readout) on consecutive clocks | 280 and 400 |
| Output saturation (generator) | about 50 samples a run | about 3000 a run |

The generator's own time counter in `sg_b_top` was not run through its wrap; the wrap was driven at the core's time input.

## Second version: timing of the 16-channel image

Branch `lab/qick2-lean2`. **Not in a 16-channel image yet.** Read from the phys-opt checkpoints of the first version's two
16-channel builds (l1: place directive EarlyBlockPlacement, worst -0.093 ns, 96 endpoints failing; l2: ExtraNetDelay_high, -0.059 ns,
15 failing). Families of paths under +0.05 ns, requirement 1.860 ns:

| Family | l1 worst (failing) | l2 worst (failing) | Levels | Wire | Skew (ns) | Origin | Fix |
|---|---|---|---|---|---|---|---|
| Player: block word RAM to the successor's length | -0.045 (17) | **-0.059 (14)** | 1 | 45 % | -0.32 | before | no logic behind the RAM |
| Stream: ring read enable to the ring's RAMs | **-0.093 (3)** | +0.039 | 0 | 94 % | -0.29 | before | a copy per RAM |
| Player: block RAM to the stream index's enable | -0.058 (1) | none | 2 | 70 % | -0.40 | before | enable removed |
| Player reset to the stream channel | -0.056 (1) | none | 1 | 92 % | -0.27 | before | own copies |
| Reset synchroniser to the blocks' reset copies | -0.052 (3) | -0.001 (1) | 0 | 95 % | 0 | before | a copy per six blocks |
| Player: command words into LUT RAM | -0.033 (~7) | none | 0 | 84 % | -0.40 | before | none: skew |
| Generator: pulse word into an SRL | -0.027 (3) | none | 0 | 95 % | -0.35 | before | flip-flop in front |
| Player: descriptor index to schedule address | -0.023 | none | 4 | | | before, fan-out raised by the first version | own copy |
| Player: schedule address to its RAM | -0.019 (7) | +0.001 | 0 | 94 % | -0.22 | before | none: wire and skew |
| Player: slot write due to the slot base's enable | -0.019 (12) | none | 1 | 92 % | -0.27 | before | enable from a flip-flop |
| Player: command time to its compare flags | -0.006 (2) | +0.037 | 4-5 | 70 % | -0.19 | **first version** | none |
| Player: loop flag to the accumulator DSP's operation input | -0.003 (1) | none | 1 | 90 % | -0.37 | **first version** | none: skew |
| Player: accumulator DSPs to their sum | none listed | +0.006 | 6 | 57 % | -0.20 | **first version** | none |
| Generator: envelope RAM output to its register | -0.006 (7) | +0.039 | 0 | 95 % | -0.35 | before | none: skew |

So the first version's DSPs and block RAMs account for about three failing paths of 111; the rest are older paths, most of them wire plus 0.2 to 0.4 ns of skew.

**What sets the CLB count: flip-flops.** In l1, 48,703 CLBs hold 440k flip-flops (9.0 each) and 210k LUT cells (4.3 each); 15,000 CLBs hold flip-flops only.
The generators take 20,900 CLBs at 10.0 flip-flops and 2.9 LUTs each. The largest groups were the two delay lines beside the fold's DSPs
(3264 flip-flops a generator), which the first version had put in flip-flops to save LUTs.

Changes, all without a change of cycle, register or default:

1. Delay lines of four stages or more are SRLs between two flip-flops: generator and readout fold delays, the player's emitter tokens, horizon,
   faults and frame writes. The fault words' data fields lose their reset (they count only with their flag, which keeps it).
2. The slot steps live in the accumulator DSPs' own input registers, not in a table in front of them.
3. Slot bases are written a cycle later from registered enables and selects. They were copied into a second register for the snapshot before; that copy is gone.
4. The successor's length is two registers, one of them zero, joined in the adder's own LUTs.
5. Copies of the ring enable, the player's reset, the descriptor index and the reset synchroniser's last stage.

Routed out of context, 1.860 ns, same script:

| Block | LUT | FF | setup slack (ns) |
|---|---|---|---|
| Player | 5093 to 5197 | 12524 to 11212 | +0.156 to +0.179 |
| Generator | 1932 to 2441 | 9546 to 6839 | +0.405 to +0.375 |
| Readout | 1539 to 1792 | 5169 to 3929 | +0.616 to +0.604 |

Block RAM and DSP unchanged, hold met. The generator's worst path (address to a multiplier, two flags into one LUT) and the next ones are in logic
that did not change. For the image (estimate, saving x count): about 69k flip-flops less (440k to about 370k), about 11k LUT more, all of it LUT memory.
Routed slack of the changed families, before and after: length +0.288 to +0.307 (one level to none), slot base +0.285 to +0.404, schedule
address +0.279 to +0.299, accumulators' sum +0.161 to +0.179; the stream index has no such path any more. The length path keeps the block
RAM's 0.8 ns and its skew, so it gains only what the LUT and its wire cost.
The stream channel, the reset copies and the CLB count can only be judged in the image.

If the image still fails in the accumulators' sum: add two of the three in one register and the third with the slot base (about 130 LUT a player, not done).

Checks of the second version (simulated), all passing:

- Player: 358 cases on the default build and four slim ones, slim against default in lockstep, 400 cases with one to four and eight frames;
  33 slim, 23 frame, 3 shared-compare and 37 first-list mutants (one of these known to be equivalent, the rest caught). Seven slim mutants are new.
  `mutants.py` now also replays a slim mutant against the model when lockstep shows nothing: five change code that both players share, which
  lockstep cannot show. That holds for the first version's list too, so "all caught" there was not shown by lockstep alone.
- Player with generator against the emulator, default and slim: DAC words and latencies as before.
- Generator, ten runs, 22 mutants; readout, five configurations, 25 mutants; corner values of both.
- Streaming bench, nine runs, 44 mutants (four new).
- Core bench in full length: `s3-bf1-chip-frames`, `-stream2`, `-n35-avg`. Python tests: 653.

## Open

- The 16-channel build of the second version. DSP and block RAM columns add wire, which an OOC run does not show.
- Block RAM is now the fuller resource; interpolated envelopes and the result DMA should be planned against it.
