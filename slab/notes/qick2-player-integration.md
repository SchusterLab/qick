# QICK II tone player beside the tProc (proposal section 8, step 3)

Status: 2026-11-29. The player, an AXI-Lite/AXI-stream wrapper, a block-design
option and a Python driver are in place. A simulation bench runs tProc-port command words
through the wrapper and player into candidate B's generator (`sg_b_top`). It matches the
emulator sample for sample, and the flags read back agree. **Nothing has been built in
the full design.** That is deliberate: the generator's in-design timing is being fixed
first, and builds run one at a time. The block design is generated but not yet
validated in Vivado. The tProc is not modified.

| What | Where |
|---|---|
| Wrapper (SystemVerilog): AXI-Lite tables/flags, tProc command port, wave words out | `firmware/ip/qick2_player_v1/src/qick2_player_axi.sv` |
| Verilog top for the block design (module reference) | `firmware/ip/qick2_player_v1/src/axis_qick2_player_v1.v` |
| Block design option | `firmware/projects/slab_tprocv2_216/make_bd.py --sg-b --player` |
| Driver: pulse list -> tables, register loads, command words, read-back | `qick_lib/qick/qick2/player_drv.py` |
| Table word layouts (shared by the driver and the benches) | `qick_lib/qick/qick2/player_layout.py` |
| Bench: tProc port -> player -> generator, against the emulator | `slab/sim/qick2_player/tb_integ.sv`, `integ_check.py` |

## Connection (channel 0)

```
tProc m0_axis (168 b) -> axis_cdcsync_v1_0 -> [player s_cmd_axis] player [m_wave_axis] -> axis_sg_b_v1_0 s1_axis
PS AXI-Lite (ps8_0_axi_periph, new port) -> player s_axi (tables, reset, flags, first fault)
tProc t_clk, t_time_abs -> player (time zero; as axis_sg_b_v1's TIME_ZERO = 1)
```

The tProc's existing **wave port 0** carries the commands; it is its widest timed
output, 168 bits. The data port is 8 bits in the stock design, and the trigger ports
are single bits. The port is already crossed to the generator clock by
`axis_cdcsync_v1_0` and released at the tProc's scheduled time, so the tProc program
times its commands with its usual timed instructions. With `--player`, `make_bd.py`
removes `sg_translator_0` and `axis_register_slice_4`, which sat between the crossing and
the generator: the player's time offset assumes no register slice. Other channels are
unchanged.

**Today's programs keep working on channel 0.** A word with conf bit 15 clear is
today's wave word. It is passed to the generator with `sg_translator`'s mapping. A word
with conf bit 15 set is a player command. Do not mix the two in one time window: the
player does not see passed words. A passed word in the cycle of a player pulse is
dropped and sets *wave lost*.

## Command word (the tProc's wave registers)

| Field | Bits | Meaning |
|---|---|---|
| conf[15] | 167 | 1: player command |
| conf[14:12] | 166:164 | op: 1 start (at arrival + cnotice), 2 startAt (at T), 3 slot (now), 4 slotAt (for iterations starting at or after T, rule 20), 5 frame, 6 result bits |
| conf[11] | 163 | startAt / slotAt only: T is in tProc time (converted by the wrapper) |
| conf[10:0] | 162:152 | block, slot or frame index (conf[11] too for the other ops) |
| freq | 31:0 | value (slot, frame); result bits: write mask [15:0], values [31:16] |
| phase, env[15:0] | 63:32, 79:64 | T = {env[15:0], phase}: player time in cycles, or tProc time with conf[11] |

`player_drv.cmd_start`, `cmd_start_at`, `cmd_slot`, `cmd_slot_at`, `cmd_frame` and
`cmd_bits` build the words. `tproc_wave_regs` splits a word into the values for the
tProc's wave registers.

## Time

Player time is aclk cycles since tProc time zero, plus T_OFF. aclk is the generator
clock, 599.04 MHz. At time zero the player is reset; its tables are kept. The generator's
sample counter restarts at the same time zero (TIME_ZERO = 1, TZ_LOAD = 0), and the two
crossings are the same three-flop structure. **T_OFF = P_OUT + 1 + D**, where D is the
generator's issue delay from a word reaching its FIFO to its first sample. With that
value the generator's counter at a pulse's first sample is 16 x the player's start
cycle, and its phase rule (frequency x counter + word phase) gives the player's start
phase, with word phase = frame + pulse phase. D is measured by the bench:
**D = 4, T_OFF = 20** for this tree's `axis_sg_b_v1` and for the generator branch's
latest (results table). `make_bd.py` sets T_OFF = 20; re-measure when
the generator changes.

**tProc time (branch `lab/qick2-player-build`).** A startAt or slotAt with conf[11] set
carries a tProc time Tp. The wrapper converts it to **player time ceil(NUM Tp / DEN)**,
NUM / DEN = aclk / t_clk = 39 / 28 on the standard clock plan (4 / 3 on the integer
plan), in `qick2_tconv` (digit-serial division by DEN's odd part, then the multiply and a
remainder table: 8 cycles; `tb_tconv.sv`, 2e5 values per ratio, 0 wrong). T_OFF is
not added: the player's start cycle S issues at generator cycle S, and the player's
time zero is tProc time zero, so a pulse at tProc time Tp starts at the first generator
clock at or after Tp. Every command now takes the same pipeline: `CMD_LAT` = 10 cycles
from the port to the player (read-only register INFO = {CMD_LAT, KE, CNOTICE, T_OFF},
TPRATIO = {DEN, NUM}). `player_drv.tproc_to_player`, `cmd_start_at(..., tproc=True)`.

Latency (xsim, `integ_check.py`, the tProc port through `axis_cdcsync_v1` at 39 / 28,
three phases of t_clk against aclk, measured):

| From | To | aclk cycles | ns |
|---|---|---|---|
| tProc port, `start` command | its pulse's first DAC word | 91.5 - 92.0 | 152.7 - 153.6 |
| tProc port, today's wave word (passed) | its first DAC word | 43.5 - 44.4 | 72.6 - 74.1 |
| `startAt` tProc time Tp | first DAC word | 37.0 - 37.5 | 61.7 - 62.6 |
| tProc port | arrival at the player (beyond T_OFF + ceil(39 Tp / 28)) | 12 - 13 | |

The "first DAC word" is the generator's output port, so these include the generator's
pipeline; on the board the RF-DAC's latency adds to every path alike. The difference
start - wave word, about 48 cycles, is what `slab/board/player_ch0_check.py` expects. A
startAt needs its command at the port at least about (T_OFF + CNOTICE + CMD_LAT +
crossing) aclk cycles before Tp (`player_drv.min_lead_tproc`, an estimate: about 45
tProc cycles); later, it is played late and sets *late*.

## Register map (AXI-Lite, 32-bit words)

0x00 CTRL (bit 0: hold the player in reset; set after aresetn), 0x04 SEL (table: 0 pulse,
1 schedule, 2 block, 3 lookup target, 4 slot step, 5 depths), 0x08 ADDR, 0x0C COMMIT,
0x10 SNAP, 0x14 STATUS (commit pending, snapshot pending), 0x20-0x3C DATA0-7 (the
staged word, least significant first). Snapshot, valid once STATUS bit 1 is clear:

- 0x40 FLAGS: late, overlap, stale, underrun, command lost, **slot late**, wave lost,
  unsupported, flags valid, first-fault valid, **first fault is a slot write**,
  first-fault kind, address valid, running.
- 0x44: first-fault block or slot, current block, commands queued.
- 0x48: first-fault address.
- 0x4C/0x50: first-fault cycle. 0x54/0x58: flags cycle. 0x5C/0x60: player time.
- 0x64: wave words sent. 0x68: command words received.

`player_drv.Player(mmio).load(tables)`, `.release()` and `.snapshot()` drive it.

## What the v6 wave word cannot carry

The generator plays whole clocks from the start clock. A pulse with a sub-clock start
or a ramp is played as a whole-clock, unramped pulse, and the sticky *unsupported* flag
is set. Duration is rounded up to whole clocks (nsamp = ceil(dur / 16)). The bench
builds whole-clock pulses only. The generator branch has sample-resolution starts and
ramps as build options of B, behind a different word; connecting them is the next step
of this integration. (Ramps: done for QICK II on 2026-12-20, see "Ramps to the DAC" below.)

## Bench results (xsim 2024.1, measured)

`python slab/sim/qick2_player/integ_check.py WORK [GEN_FW]`. The program is built with
the driver: a pulse list compiled to one block (4 pulses: back to back, a virtual Z on
frame 1, a phase offset, the first pulse's gain from slot 0), played 3 times per start.
The tables are loaded through the wrapper's AXI-Lite port, the envelopes through the
generator's s0_axis. These arrive on the tProc port:

1. a slot write;
2. a start;
3. result bits;
4. a timed slot write for the third iteration;
5. a timed second start;
6. after them, one of today's wave words.

The bench runs twice. The first run, with T_OFF = 0, measures D. The second, with the
measured T_OFF, must match. Expected samples: the emulator's pulse records through
candidate B's bit model (`numerics.cand_rtl_output`).

| Case | Generator | Pulses | DAC words equal | Samples differing | Flags read back | First fault | Counts |
|---|---|---|---|---|---|---|---|
| integ_seq (timed write in time: gains 20000, 20000, 9000) | this tree | 24 | 60/60 | 0 | none, as the emulator | none | agree |
| integ_late (timed write 1 cycle late: gains 20000, 20000, 20000) | this tree | 24 | 60/60 | 0 | late, slot late, as the emulator | a slot write, slot 0, cycle as the emulator | agree |
| integ_seq | generator branch, 3a4f2ac8 / b013cafe (`GEN_FW`) | 24 | 60/60 | 0 | none | none | agree |
| integ_late | generator branch, same | 24 | 60/60 | 0 | late, slot late | as the emulator | agree |

What the columns mean:

- **Counts:** wave words sent and command words received, read back. The generator's
  FIFO reads equal the pulses plus the one passed word (25).
- **Samples:** the passed word's samples lie outside the compared window. Only its issue
  is checked.
- **D:** 4 for both generators. The branch's DAC output comes 2 clocks later (word
  offset 31 against 29), which is its URAM change, after the issue point. So T_OFF = 20
  holds for both.
- **First attempt:** the passed word was placed 10 cycles after the second pass's last
  pulse. It collided with that pulse's wave word, because words leave at the start
  cycle, not P_OUT ahead. The wrapper dropped it and set *wave lost*, as designed. The
  bench now sends it 40 cycles after.

## Open points

- tProc time to player time: done on `lab/qick2-player-build` (Time, above). The
  assembler does not emit tProc-time commands yet; a program builds them with
  `player_drv` and `add_raw_pulse`.
- Clock crossings (`lab/qick2-player-build`): the project declares aclk, t_clk and the
  AXI clock asynchronous, so the crossings are untimed. The staged word, SEL and ADDR
  are quasi-static (held while COMMIT is pending); the commit is taken 4 aclk cycles
  after its synchroniser, and `timing_standard-sgb-player.xdc` bounds their bus skew
  (1.6 ns, under that margin), and the snapshot's (5 ns).
- Sample-resolution starts and ramps: the generator branch's build options need a wider
  word. Then CHIRP = 1 and the sub-clock offset pass through. Ramps: done (below, the
  240-bit word). Sub-clock starts: still open (SR = 1 costs about 4 k LUT per generator
  and a second envelope read port).

## What carries over to a QICK II design without the tProc (2026-12-01)

The lab head's direction (2026-12-01): QICK II is built as its own design from a
configurator, not grafted into the tProc v2 lab design. From `lab/qick2-player-build`:

Reusable as is:

- **Player timing work** (`qick2_player.sv`, equivalent RTL, no wrapper dependence): the
  command countdown split into a 16-bit low part and a high part stepped on a registered
  "low is zero" (the 49-bit decrement was the worst path, +0.015 ns OOC); phase A's
  `rA <= 1` registered beside rA; the emitter pipeline's ends kept out of SRLs. Checked by
  the replay against the model (358 cases, 0 failures), the in-RTL split-counter checks and
  `tb_split.sv` (commands up to 2^18 cycles ahead). OOC routed at 599.04 MHz with the
  wrapper, CHIRP = 1: WNS +0.053 ns, WHS +0.014 ns (was +0.015 / +0.031 for the player
  alone before the split).
- **Crossing discipline for host-written tables**: stage the word, address and select in
  the AXI domain, hold them while COMMIT is pending, take the commit in the fast domain
  `CDLY` (4) cycles after its two-flop synchroniser, and bound the bus skew of the
  quasi-static bits below that margin (`set_bus_skew` 1.6 ns at 599 MHz; 5 ns for the
  snapshot read). `report_cdc` then shows only these quasi-static crossings (CDC-1/4,
  "unknown circuitry", expected) and the synchronisers (CDC-3). With asynchronous clock
  groups the paths are otherwise untimed; set_bus_skew is not overridden by the groups.
  Lesson: filter the bus-skew endpoints with `IS_SEQUENTIAL` (a name regexp also matches
  the LUTs named after a register and Vivado warns "not a valid endpoint"; harmless).
- **Constant-ratio time conversion** (`qick2_tconv`), if a QICK II design keeps two time
  bases: ceil(NUM T / DEN) digit-serially, 8 cycles for 39/28. Lesson from the first OOC
  run (-4.9 ns): a function of a run-time value (`ctab(rem)`) is synthesised as a
  divider; make such tables constants.
- Driver pieces: `player_drv` (tables, command words, `Player` read-back, `info()`).

Specific to the tProc v2 graft, not reusable: the command word in the tProc's 168-bit
wave port (op/idx in conf, T in phase/env) and the pass-through of today's wave words;
idx bit 11 as the tProc-time flag; `axis_cdcsync_v1` in front of the player and the
`CMD_LAT` path built around it; `make_bd.py --player` (removing `sg_translator_0` and
the register slice); the board script's A/B comparison with the tProc.

## Ramps to the DAC: the 240-bit wave word (QICK II, 2026-12-20)

**The gap.** The player has had frequency and gain ramps since the seventh RTL round (CHIRP
build parameter, three ramp ends), and the generator core has had them as a build option
(cand_gen_core RAMPS), but nothing connected the two: qick2_player_axi wrote the 160-bit v6
wave word, which has no ramp fields, into axis_sg_b_v1, whose sg_b_top built the core with
RAMPS = 0. Every QICK II image had CHIRP = 0 players; a CHIRP = 1 player would only have set
'unsupported' and played the ramps flat. The board tests trusted the player parameter alone
(q2_qubit.has_ramps read CHIRP and took a missing key as "ramps"), so a CHIRP = 1 image would
have run q2t12 and failed it.

**Design.** One opt-in configuration field, `[player] chirp = true` (absent or false: left out
of the normalized configuration, so every existing configuration keeps its hash and generates
the same files byte for byte; checked in `test_player_chirp_absent_keeps_hash_and_hdl`):

- **Word.** The wave word grows to 240 bits, the v6 word plus `grate` [191:160] (signed GW+RF
  = 32 bits, 16 fractional, gain LSB per sample) and `frate` [239:192] (PW+RF = 48 bits, 16
  fractional, frequency LSB per sample), exactly the player's `ps_grate` and `ps_frate`. The
  unused v6 bits (43) could not hold the 80 ramp bits. A pass-through tProc word leaves the
  ramp bits zero.
- **Player.** `qick2_player_axi` parameter `RAMP_WORD` (0 default; the word width follows):
  with 1 it writes the ramp fields and only a sub-clock start sets 'unsupported'. The
  configurator sets `CHIRP = 1, RAMP_WORD = 1` together. The tProc-design wrapper
  (`axis_qick2_player_v1.v`) is unchanged.
- **Generator.** `axis_sg_b_v1` / `sg_b_top` parameter `RAMPS` (0 default): the FIFO is 240
  bits wide, the issue stage registers frate and grate with the other word fields, and the core
  is built with RAMPS = 1 and gain order 1 (GORD = 1: the player's ramp is linear; order 2
  would add about 3.5 k LUT for nothing). SR and BB stay 0 (whole-clock starts). The core's
  ramp-end report (q) is left unconnected: the player computes the frame itself, so its 8
  DSP are trimmed. The rules are those of the player model and emu/samples.py:
  phase(n) = floor(((R ((phase + f n) mod 2^32) + frate tri(n)) mod 2^48) / R),
  gain(n) = sat16(floor((g R + grate n) / R)), R = 2^16.
- **Latency.** The ramped core is 2 G later (one more prepare stage, one more lane stage;
  gen_model LATENCY ramps1 - base, measured again below). Treated like a pipeline option:
  `schema.RAMP_CLOCKS = 2`, `timing.gen_ramp_clocks` in the description and `Q2_GEN_RAMPS`
  in q2_build.h (both only with the option), Q2_DAC_LATENCY / `timing.dac_latency` + 2 for the
  whole image. T_OFF and the player time offset do not change (the extra stages sit after the
  issue stage). The closed loop keeps its numbers as with the pipeline options (window at
  Q2_DAC_LATENCY + 16; measured 234 G on G/2 with and without ramps).
- **Multi-tone blocks have no ramps** (the rule): q2_mtone / q2_mtbl have no ramp inputs, so
  their players stay CHIRP = 0 (frate, grate, ramp end dropped at the table read, no flag),
  their wave word stays 160 bits, the description says `generator.ramps = 0`, and the schema
  warns. Their cores are not 2 G later, so their players lead 2 G less
  (`schema.player_lead`: block latency - RAMP_CLOCKS), and they meet the ramped tones at the
  DAC.
- **Description.** Per tone `player.params` has CHIRP and RAMP_WORD, `generator.ramps` is 0
  or 1 (only in images built with the option; a missing key means no ramps). A tone plays
  chirps when both say so (`q2_qubit.has_ramps`; `ramps_raise_unsupported` for the CHIRP = 1
  on the v6 word case). The emulator follows: `Q2Emu.tone_ramps`; a CHIRP = 0 tone runs the
  player model on tables with the ramps removed (pulses flat, frames as without the ramp end),
  a CHIRP = 1 tone before a generator without ramps keeps the frames, plays flat and records
  `Result.unsupported`.
- **Cost (estimate).** Per tone: player CHIRP = 1 (+994 LUT, +1005 FF, +18 DSP, +1 RAMB18
  over CHIRP = 0, measured at synthesis) and the generator's ramps (about +8.5 k LUT, +11.5 k
  FF, by difference of the generator's 4th and 5th out-of-context runs). The estimate used the
  CHIRP = 1 player numbers for every image until now; CHIRP = 0 players are now counted as that
  run less the synthesis difference.

**Benches (xsim 2024.1, measured).**

- `slab/sim/qick2_player/integ_check.py WORK` (tProc port -> qick2_player_axi -> sg_b_top),
  new ramp cases: the bench's program with a chirp (toFrameStart), a falling chirp with a
  falling gain ramp and a rising gain ramp into saturation, 18 of 24 pulses ramped:
  integ_seq_ramps and integ_late_ramps 60/60 DAC words equal to the ramp rules, 0 samples
  differing, flags and first fault as the emulator, 'unsupported' clear; DAC latency with
  ramps - without = 2. The same program on the v6 word (CHIRP = 1, RAMPS = 0): flat samples
  60/60 and 'unsupported' set. The cases without ramps and the crossing cases unchanged (all
  ok). (The bench had not been run since sg_b_envmem.sv was split out; its source list now
  includes it.)
- `firmware/qick2/sim/run_core.py configs/s3-bf1-chip-chirp.toml` (every tone ramped: the
  drive program with a toFrameStart chirp and a falling chirp + gain ramp, the readout-like and
  bias pulses a chirp with a rising gain ramp, saturating in the clip case): RESULT ok, DAC
  words equal in both cases on both channels at offset 60 = description's dac_latency (58
  without the option: same bench, RESULT ok), T_OFF consistent, 'unsupported' and the other
  player flags clear, loop 234 G.
- `run_core.py configs/s1-bf1ch-mtbl-chirp.toml` (ramped drive tone and a band-limited block
  without ramps on one DAC): RESULT ok, both at offset 56 (= 54 + 2): the block's reduced lead
  is right.
- toFrame is not in the core bench (its frame step depends on absolute time and the bench's
  player model runs from an offset t0); chirp_check.py covers it through the player RTL.

**Not done.** No Vivado run: the timing of a full design with ramped generators is unknown.
Out of context the ramped core had +0.090 ns at 599.04 MHz with sample resolution as well
(+0.169 ns without either); the CHIRP = 1 player +0.053 ns with its wrapper. g1 (CHIRP = 0)
closed at +0.020 ns at 537.6 MHz.
