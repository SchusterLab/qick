# QICK II streaming hardware: pulse records from the PL DDR4 into every tone player

Status: 2026-12-24. RTL, simulation, routed out-of-context (OOC) timing and a two-channel test image.
The first image has run on a board (below); the conductor's streams (section 5) have not. Design and limits: `qick2-one-image.md`, section 2. Off by default
(`STREAM = 0`, no `[player] stream`): the default player passes its old benches unchanged.
Labels: **measured** (board), **simulated**, **routed** or **synthesis** (tool results), **est**.

**Run on a board 2026-12-24** (q2t17, all parts pass; see `slab/NOTEBOOK.md`).

## Short answer

- 16 channels each play 1e5 random gates at one per 3.7 ns, bit-exact against the emulator, no flag
  (simulated, with memory stalls at least as bad as measured).
- All record formats, mixed segments, loops, branches, reopened streams and late data match the emulator
  cycle for cycle. Data that is late always flags.
- Streaming adds **786 LUT per channel** (routed: 5700 with, 4914 without) and 749 LUT once for the
  reader: 13.3k LUT for 16 channels, against 14.4k estimated.
- Timing, routed OOC: player with streaming +0.118 ns at 537.6 MHz; reader +0.835 ns at 333 MHz.
- The two-channel image `g1-bfg1-stream` is built and meets setup (+0.076 ns), hold (+0.010 ns) and all bus skew
  limits. It passed q2t17 on a board.

## 1. How it works

| Part | File | Job |
|---|---|---|
| Reader | `firmware/qick2/hdl/q2_stream_rd.sv` | serves the channels in turn, 1 KB per burst, up to 4 bursts on their way per channel; holds the table of stream addresses (16 per channel) |
| Channel | `firmware/qick2/hdl/q2_stream_ch.sv` | 16 KB ring between the memory clock and the player clock; unpacker: one record per clock, every format |
| Player, `STREAM = 1` | `firmware/ip/qick2_player_v1/src/qick2_player.sv` | stream blocks, header and record queues, overrides, underrun report |
| Core block | `firmware/qick2/hdl/q2_stream.sv` | the parts above plus the PS registers |

- **Blocks.** A block entry has six more bits: "is a stream block", "opens a stream", and which one. Each
  iteration of a stream block plays one segment. Its header gives the length and the pulse count.
- **Opening** drops everything read so far and starts the new stream behind the bursts still on their
  way. Neither clock domain is reset, so nothing can be lost between them.
- **Overrides** per record: phase added; gain set and phase added; or the frame increment replaced.
- **Late data.** A header or record that comes too late sets the sticky underrun flag. Player registers
  0x6C to 0x7C hold which record, and when. The pulse still plays, late, and the late flag says so.
- **Ready.** A channel is ready with 2 KB in its ring, or the whole stream if that is shorter.
- **Horizon register** (task from the slim note): the player's horizon compare has one more register, in
  every build. Its results are the same cycle for cycle (section 2).

Rules for programs:
- A start command must name a table block. A stream block is reported as missing.
- One block cannot both open a stream and be a stream block.
- A stream starts on a 1 KB boundary. Its length is a whole number of 8-byte words.
- A stream entry must not be rewritten while it is being opened.
- A word that should be a header and is not stops that channel until its next open, with a flag.
- A stream cut off in the middle of its last segment leaves the player waiting for those records. Nothing
  flags that until the next header is due. The driver writes only whole segments.

**Different from the design note:** the rings use block RAM (4 per channel), not UltraRAM, because
UltraRAM has one clock. That is +64 block RAMs for 16 channels and no UltraRAM.

## 2. Simulation

`slab/sim/qick2_stream/run.sh WORKDIR full`. The RTL of player, channel and reader runs against a memory model
with random latency and stalls. Every pulse, boundary and flag is compared with the emulator. Stalls "1" are
at least as bad as measured (waits up to 4.0 us on one channel; 3.1 us measured). Stalls "2" are worse, up to 6.8 us.

| Suite | Length run | Result |
|---|---|---|
| 1e5 gates at 3.7 ns, 1 channel | 0.38 ms, all 1e5; stalls 1 and 2 | exact, no flag |
| 1e5 gates at 3.7 ns, 16 channels | 0.41 ms, all 1.6e6 | exact, no flag; longest wait 4.7 us |
| Random programs: every format, mixed per segment, loops, repeats, overrides, empty segments; 1, 3 and 16 channels | 120 cases, 10.6 ms, 107k pulses | exact, never waits for data |
| Branches into arms with their own streams, heads of 16 to 4096 cycles and more; 1 and 2 channels | 48 cases, 3.2 ms, 616k pulses | exact; short heads flag, long heads clean |
| The same with 16 channels branching at once | 6 cases, 1.1 ms, 954k pulses | exact; clean with heads of 4096 cycles and more |
| Memory stands still for up to 78 us, or streams opened too late; 1 and 3 channels | 33 cases, 3.3 ms | 96 late headers and 2643 late records, all flagged; then goes on correctly |
| Stream opened again while its data still arrives; 1 and 3 channels | 32 cases, 3.6 ms, 39k pulses | exact, no flag, nothing of the old stream played |
| Faulty programs: missing pulses, wrong order, a word that is no header, a start command on a stream block | 36 cases, 3.7 ms | reported as in the emulator |

**Heads after a branch** (simulated, model with the measured memory): 5.7 us always sufficed on one channel,
7.6 us with 16 branching at once. The RTL ran clean with heads of 4096 cycles (7.6 us) or more. Heads of
16 and 64 cycles always flagged.

**A hole in the bench, found with a mutant.** The emulator takes the arrival times of headers and records from
the RTL. A header that the RTL lost therefore looked like one that was late, and passed. The bench now limits
how long the player may wait. The suites were run again after that change; the 1e5-gate runs also count
their pulses, so they did not depend on it.

**Mutants** (`mutants.py`): 33 of 33 caught. In the first run 6 of 32 were not: three showed cases the suites did not reach, one
showed the hole above, and two change nothing (dropped; the file says why).

**Horizon register.** The old player benches pass in the default, slim and slim without chirps builds (358 of
358 each). In lockstep, the player before and after shows no difference in five configurations.

**Core bench** (`firmware/qick2/sim/run_core.py`, configuration `s3-bf1-chip-stream`): passes. Two tones play all three
formats from the memory at once through the whole core: 682 pulses, all 1102 DAC words equal.
The generator plays whole clocks only, so a FULL64 record with a sub-clock offset sets the "unsupported" flag,
as it does for table pulses.

## 3. Size and timing (routed OOC, xczu49dr, 1.860 ns player clock, 3.000 ns memory clock)

| Block | LUT | FF | RAMB36 | Setup | Hold |
|---|---|---|---|---|---|
| Player, slim, no streaming (`qick2-slim-player.md`) | 4914 | 10467 | 11.5 | +0.178 ns | met |
| Player, slim, with streaming and its channel | 5700 | 11941 | 15.5 | +0.118 ns | +0.007 ns |
| Difference per channel | **+786** | +1474 | +4 | | |
| Reader, 17 clients | 749 | 1331 | 1 | +0.835 ns | +0.036 ns |

| | Estimate (`qick2-one-image.md`) | Now |
|---|---|---|
| Streaming, 16 channels | +14.4k LUT, 16 UltraRAM | **+13.3k LUT**, 65 RAMB36 (16 x routed channel + reader) |
| Controller and distribution | +16.5k LUT, 26 RAMB36 | **+16.0k LUT**, 25.5 RAMB36 (routed, in the two-channel image: controller 10.4k, SmartConnect 5.6k) |

The controller and SmartConnect do not grow with the number of channels: the reader has one port to them.

## 4. The test image `g1-bfg1-stream`

The blocks of `g1-bfg1` (drive on DAC 12, readout tone on DAC 00, ADC 20) with slim players and streaming.

| | |
|---|---|
| Setup / hold / bus skew | +0.076 ns / +0.010 ns / met, no violation (routed) |
| Worst setup path | the "clear flags" pulse from the system registers to the readout: not in streaming |
| Size | 57.8k LUT (13.6 %), 96 RAMB36, 48 UltraRAM, 168 DSP |
| Clock crossings of streaming | all constrained; at least 1.4 ns of slack between memory and player clock |
| Memory controller | same pins and same settings as the benchmark image that ran on a board |
| Source commit | in the bundle's `build.json`; the simulations above ran on the same RTL |

Program addresses: the PS sees the PL memory at 0x5_0000_0000 (4 GB). Software: `stream_drv.Streams` writes streams
and their addresses, `Qick2Core.load_tables(stream=, opens=)` loads the tables.

**Board test** `slab/board-tests/qick2/q2t17_stream.py` (passed on a board 2026-12-24):

| Part | What it shows |
|---|---|
| `play` | both tones play 1e5 random gates per shot at 3.7 ns, 20 shots: every pulse counted, no flag, no read error |
| `pattern` | the captured phases near the end of a 20,000-gate stream follow the sequence |
| `underrun` | a stream started before its data can be there sets the flag |

Injected faults (a dropped gate, swapped gates, a missing flag) each fail the dry run. `pattern` cannot see a shift of the
whole sequence by a whole number of gates, because that looks like cable delay; `play` counts the pulses.

## 5. Streams from the conductor (`[conductor] stream = true`)

Off by default; needs `[player] stream`. The conductor gets the stream registers at 0x1000_0200 (`sw/qick2.h`):

| Call | What it does |
|---|---|
| `q2_stream_set(client, idx, base_kb, words)` | writes one of the client's 16 stream addresses. Returns when the entry is in the table: a block started afterwards opens the new stream |
| `q2_stream_open(idx)`, `q2_stream_word()`, `q2_stream_ready()` | the conductor's own stream (client `Q2_STREAM`): 64-bit words in order, without the unpacker |

So each shot can play a sequence the conductor picks, from as many as the 4 GB hold. Do not change an entry while a block that
opens it is starting. The PS can still write the table; the two do not check each other.

`sw/s3_stream.c` is the example and the test: for every shot and tone it draws a sequence at random, takes its address from a
directory it reads through its own stream, and starts it while the shot before still plays. Checks (simulated):

| Check | Result |
|---|---|
| `cond_bench.py`: `q2_cond` with the reader and a memory with stalls, random table writes, opens and reads | equal to the model; 9 of 9 mutants caught |
| `run_core.py`, case `cstream`: the whole core with two tones | every DAC word equals the emulator's |
| Board test `q2t18_condstream` | dry run only so far |

## 6. A fault found after the first image

**A stream block whose next block is Stop** left the player waiting for a stream header. The tone played everything right,
but raised the underrun flag at the next command. Found by the core bench (the commands of the case above); fixed in
`qick2_player.sv`, with a new suite `stop` in `bench.py` and a mutant. The image `g1-bfg1-stream` that ran on the board has
the fault. There, end a streamed sequence with a short block from the tables, as q2t17 does.

## 7. Not done

- Interpolation is a separate item. Eight frames: `qick2-frames.md`. Readout bits to the players: `qick2-bits.md`.
- 16 channels with streaming (`x16-stream`) have no image that meets timing; see section 8.
- The memory benchmark measured a reader wired straight to the controller. The image has a SmartConnect in
  between, shared with the PS. It adds latency that has not been measured.
- The PS memory has not been measured.

## 8. 16 channels: one failed build, two trial placements, one routed

All with streaming, frames, readout bits, slim players and four readouts. LUT, CLB and timing are measured by the tool;
build 1 and trial 2 have been routed.

| | `x16-slim` (no streaming, frames, bits) | build 1 | trial 1 | trial 2 |
|---|---|---|---|---|
| LUT | 190k (44.7 %) | 253k (59.6 %) | 243k (57.2 %) | 239k (56.2 %) |
| Flip-flops | 410k (48 %) | 612k (72 %) | 462k (54 %) | 499k (59 %) |
| CLBs occupied | 87.7 % | 99.3 % | 97.7 % | 98.2 % |
| Setup after placement, ns | -0.055 | -0.442 | -0.468 | -0.166 |
| Setup after physical optimisation, ns | +0.012 | -0.171 | -0.144 | **-0.036** (11 endpoints) |
| Setup routed, ns | +0.000 | -3.2 at worst, stopped | - | **-0.068**, 494 endpoints |

- Build 1 had three optional generator pipeline stages switched on (`pipe_in`, `pipe_ph`, `pipe_dsp`), about 110k flip-flops
  in all. They are off now.
- Trial 1 also moved the generator's delay lines to shift registers: 40k fewer flip-flops, 8k more LUTs. Trial 2 has them as
  flip-flops again, and registers the stream reader's outputs once more on the way to the tones, one copy of the ring data per
  four tones, and no reset in the player's queue write enable. The two trials differ in all of these, so the gain is not
  attributed to one of them.
- **Occupied CLBs do not follow flip-flops or control sets** (7.3k, 6.9 % of the limit): 150k fewer flip-flops moved the
  figure by 1.6 points. The placer spreads the logic out. Between `x16-slim` and the trials it rises with LUTs.
- Not in the trials: a separate enable register for the ring RAMs (`ren`), for the worst path of trial 1.

**Trial 2 routed** (a test of routability: its RTL lacks `ren`). All 648,708 nets routed, no overlaps left. Setup -0.068 ns
(TNS -12.1), hold +0.003 ns, all 97 bus-skew bounds met (smallest margin 0.594 ns). A further post-route optimisation changed
nothing. The router took about 7 h on a loaded machine. So 98 % occupied CLBs do not stop the design from routing.

- The failing paths are thin and everywhere: every player has some, player 13 most (85). Largest families: player time to its
  offset copies (`t_now` to `tk`, `tvl_r`, `tA_r`), start-time compares (`tk` to `cq_*`, `th_z`), and the boundary decision
  (`aF_r`). The worst ones are 72 to 91 % wiring.
- Congestion, level 5 (32x32) southward on long wires, before and after routing, in the middle of the device
  (X32-55, Y221-276): player 1 (45 %), top-level nets and registers (15 %), stream block (13 %), player 3 beside it. Smaller
  regions, level 3 to 4: players 15, 10, 11, 13, and player 7 against the memory controller.

### What could be removed

LUTs, 16 channels, against trial 2 (239k). *Image*: counted in the placed trial 2. *Synthesis*: difference of two
synthesis-only runs of the player at 537.6 MHz, one tone, times 16; no such variant was simulated. *Estimate*: as said.

| Change | Per tone | Saves | Source |
|---|---|---|---|
| 12 channels with everything | 11,488 | **46.0k** | image (average generator 4448, player 6707, stream channel 333; shared splitter not counted) |
| No streaming | 440 in the player | **29.7k** | 7.0k synthesis + 6.6k stream block, 10.4k memory controller, 5.7k SmartConnect, all image |
| No frames ledger (back to two frame registers) | 1003 | **16.0k** | synthesis; 966 per tone, 15.5k, by routed runs of one tone |
| No frames and no streaming | 1452 in the player | 45.9k | as above |
| 4 frames per tone | 592 | 9.5k | synthesis |
| 2 frames per tone, with ledger | 821 | 13.1k | synthesis |
| 3 frames per tone (now the default, `frame_count`) | 696 | 11.1k | synthesis; 190 of it from the rewritten frame logic, which eight frames get too |
| 8 frames without rates | 464 | 7.4k | synthesis |
| 4 frames without rates | 742 | 11.9k | synthesis |
| 8 frames on 8 of the 16 tones, none on the others | - | 8.0k | half of the 16.0k; not an option today (`frame_count` sets a number of 1 to 8) |
| 2 parameter slots, not 4 | 865 | 13.8k | synthesis; U1, U2, U12, U24 use slots, so sweeps of more than two parameters per tone would go |
| 3 slots | 457 | 7.3k | synthesis |
| 4 frames and 2 slots | 1209 | 19.3k | synthesis |
| 2 loop levels, not 3 | 399 | 6.4k | synthesis |
| No lookups | 85 | 1.4k | synthesis; feedback needs them |
| No readout bits to the players | 31 | 1.4k | 0.5k synthesis + 0.9k `q2_bits`, image |
| Record queue of 16, not 32 | 77 | 1.2k | synthesis |
| Two readouts, not four | - | 10.3k | image (5137 each) |

- An earlier figure for streaming, 29k, was routed runs of one tone (786 LUT) times 16, the reader, and the measured memory path; the one for
  frames, 15k, was the routed 966 times 16. The products are not image measurements. Check: the player grew from 5126 LUT in `x16-slim` to
  6707 here, 1581 for frames, streaming and bits together; the synthesis differences give 1483.
- Nothing was found in the generator that no kept use case needs: `SLIM` removed it. Its size is the 16 lanes of phase, sine and
  envelope arithmetic.
- 90 % occupied CLBs would need about 201k LUT (estimate: a line through `x16-slim` and trial 1). Only 12 channels, or
  no streaming with a second item, gets there.

### Full builds, 2026-12-25 and 26

**b4 meets timing** after further polish rounds: setup 0.000 ns (no failing endpoint, no margin), hold +0.006 ns, bus skew +0.525 ns at worst, no
routing error. The others miss setup only. *b3 and b4 differ only in the
player's RTL (below)*; both use the place directive `EarlyBlockPlacement`.

| Build | Frames | Setup WNS / TNS, routed | Failing endpoints | Hold | Remark |
|---|---|---|---|---|---|
| b2 | 8 | -0.059 ns; **-0.036** after the second polish round | - | +0.003 ns | stopped after 22 h, in the third round; bus skew of the polished design not reported |
| b3 | 3 | -0.305 / -281 ns | 4116 | +0.003 ns | stopped in post-route optimisation |
| b4 | 3 | -0.058 / -6.3 ns; polished -0.038, -0.010, -0.019; from the -0.010 state again -0.019, **0.000** | 475; **0** | +0.006 ns | **met**: commit 44e8b4630, `x16-frames3` |
| p1 | 3 | -0.090 / -22 ns | 712 | +0.006 ns | b3's netlist, `ExtraNetDelay_high` |
| p4 | 3 | -0.080 / -3.1 ns | 160 | +0.002 ns | b4's netlist, `ExtraNetDelay_high`; stopped in its first polish round |

**What failed in b3** (after physical optimisation, before routing: 2089 endpoints, -107 ns; b2: 823, -21.6 ns):

- Clock skew, a matter of placement: median -0.11 ns (b2: -0.15), up to -0.39 ns in a player spread over six clock regions. 1691
  of the 2089 (b2: 789 of 823) would pass without it.
- The record FIFO's times `R[S]`: 437 endpoints, -24.8 ns (b2: 34, -1.1 ns). Synthesis gave them 5 logic levels, in b2 2 or 3, from the same
  source. Whether the per-channel frame count or the smaller number of frames tipped synthesis was not separated.
- The compare of held timed slot writes (`th_z`): the worst path (-0.219 ns, skew -0.385), but only 9 endpoints.

**Changes to the player** (outputs in every cycle as before): the FIFO registers take the arriving record whenever they are free, without
its flags; held writes are compared in eight parts, a register, then joined; the queue head's readiness has a register; the limit
for very late starts takes two stages. About 1.8k LUT for the image. All suites and mutants pass.

**Place directives**, b3's netlist, after physical optimisation, not routed:

| Directive | WNS | TNS | CLB |
|---|---|---|---|
| `EarlyBlockPlacement` (b3) | -0.219 | -107 | 96.8 % |
| `ExtraNetDelay_high` | **-0.160** | **-4.8** | 98.1 % |
| `ExtraTimingOpt` | -0.222 | -136 | 97.6 % |
| `AltSpreadLogic_high` | -0.258 | -43 | 97.5 % |

One run each; other seeds would scatter. Before routing `ExtraNetDelay_high` with the new RTL looked best of all (-0.044, -0.5 ns), and still
routed worse than b4: timing before routing did not predict the result.

**The last 10 ps.** 31 endpoints failed in ten families, mostly wire. From that state post-route `phys_opt_design` changed nothing (five directives
and explicit options), rerouting only the failing nets gave -0.012 ns with 24 endpoints, wider rerouting broke hold, placing only the
failing cells anew gave -0.175 ns. Full rounds (`place_design -post_place_opt`, optimise, route) scatter by some 10 ps, and the fifth closed. The
checkpoint was reopened in a new session: same constraints, all reports repeated. The image occupies 97.9 % of the CLBs (54 % of the
LUTs, 57 % of the registers). Not run on a board.

## 9. First 16-channel image on a board: the interconnect was three times too slow

`x16-bfg1` (`x16-frames3` with 20 mA DACs), 2026-12-27. Identity, chosen sequences (q2t18) and combined readout bits
(q2t20: feedback after 100 and 112 ns, as in the emulator) pass on 16 channels. Streaming at full rate failed: 16 channels at one
byte per 3.7 ns need 4.3 GB/s and ran dry after 7 to 11 KB each. No pulse was lost; they came late and were flagged.

**Cause.** The SmartConnect between reader, PS and DDR4 controller switches 32 bytes per cycle of its `aclk` pin. The generator had put
the PS clock there: 100 MHz x 32 B = 3.2 GB/s for all channels together. The benchmark's generator sat directly on the
controller, so it did not show this, and two channels at 0.27 GB/s each never needed more.

| Check on the board | Predicted at 3.2 GB/s | Seen |
|---|---|---|
| 1 byte per 5.6 ns on 16 channels (2.9 GB/s), 1e5 gates | clean | clean |
| 1 byte per 3.7 ns, rings filled first, 45000 gates | clean | clean |
| The same, 90000 gates | dry after about 62600 | dry after 60392 |

Measured directly (q2t17 `rate`, all 16 channels asking for more than there is): 3.199 GB/s.

**Fix.** `aclk` is the memory's clock (333 MHz: 10.7 GB/s, above what the memory gives), `aclk1` the PS clock. The build stops if the generated
interconnect switches on another clock. q2t17 has a part `rate` that measures the path on a board. **Every streaming image built before
this fix has the limit**; with up to 11 channels at one byte per 3.7 ns, or all 16 at one per 5.6 ns, it does not matter.

**After the fix, on the board** (`x16-bfg1b`, 669a4f43b): 16 channels at 1 byte per 3.7 ns (4.3 GB/s), 100000 gates each, clean; q2t17 `rate` 6.815 GB/s,
the same as the benchmark without an interconnect (6.9). Setup 0.000 ns, hold +0.001 ns, all bus-skew checks met.
