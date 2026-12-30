# QICK II top: the configurator and the first builds on the ZCU216

Branch `lab/qick2-top`. Code in `firmware/qick2/`, library in `qick_lib/qick/qick2/top.py`,
board tests in `slab/board-tests/qick2/`, configurator tests in `slab/tests/test_qick2_top.py`.

This is the first QICK II design built directly as its own firmware (lab head, 12-01, IDEAS
A29), not grafted into the tProc v2 design: a small design with only the channels the BF1
setup needs, generated from one configuration file, built in steps. **Every number below
says whether it is measured or an estimate.** Results of each step are at the end.

## In one paragraph

You write a short text file that says which DAC channels you want, how many tones each one
carries, which ADCs to capture and whether to include the conductor. The configurator checks
it, prints how much of the chip it will use and where timing is at risk, and writes the whole
design: the Verilog that connects everything, the pin and timing constraints, the Vivado
build script, the address map and a description file that the Python library reads to know
what is in the image. A build of a small design takes a few hours of machine time; the
simulation of the generated design, from register writes to DAC samples, takes minutes.

## Commands

    cd firmware/qick2
    python3 q2.py schema                         # the configuration format, field by field
    python3 q2.py check    configs/s1-bf1ch.toml # every problem, each with what to do
    python3 q2.py estimate configs/s1-bf1ch.toml # resources and timing risk before a build
    python3 q2.py generate configs/s1-bf1ch.toml OUTDIR [--uid 0x...]
    python3 sim/run_core.py configs/s1-bf1ch.toml WORKDIR    # end-to-end simulation (xsim)
    vivado -mode batch -source OUTDIR/build_s1_bf1ch.tcl -tclargs 0x<UID> 8   # the build

`q2.py json CONFIG` prints the normalized configuration as JSON: that is what a web form
would send. The checks and the estimate are plain functions (`q2cfg.schema.normalize`,
`q2cfg.estimate.report`), so a web form calls the same code.

## The configuration (schema 1)

TOML for people, JSON for programs; both give the same dictionary. Example (step 1):

    name = "s1-bf1ch"
    [clocks]
    N = 39                        # the integer clock plan: G = 599.04 MHz
    [rf_board]
    present = true
    dac_slots = ["rf_out", "dc_out", "rf_out", "none"]
    adc_slots = ["rf_in", "none", "rf_in", "rf_in"]
    [[channels]]                  # one DAC
    name = "q0"
    dac = "00"
      [[channels.tones]]          # each tone: its own player and generator, summed on the DAC
      name = "drive"
      [[channels.tones]]
      name = "readout"
    [[captures]]                  # raw ADC capture
    name = "ro0"
    adc = "20"
    [conductor]                   # step 2
    memory_kb = 16

Fields (`q2.py schema` prints this list with defaults):

| Field | Meaning |
|---|---|
| `name` | build name, lower case, digits, `-` |
| `clocks.N` | tile PLL divider of the integer plan (35..40); B = 7.68 N MHz, DAC 32 B, ADC 8 B, G = 2 B, R = B. 39 is the measured point |
| `clocks.tile_sync` | RF converter multi-tile sync, default false: fabric clocks from the clock chip, every converter tile aligned to SYSREF after each load (`qick2-phase.md` section 5.1); N = 36 or 40 |
| `rf_board.present`, `dac_slots`, `adc_slots` | the QICK box and the card in each slot |
| `channels[]`: `name`, `dac`, `kind`, `tones[]` | a DAC; `kind` full-band (built) or band-limited / multi-tone (designed, refused with a hint) |
| `tones[]`: `name`, `envelope_words`, `kind`, `count`, `sets`, `band` | one tone player + one full-band generator; 4096-word envelope (8 UltraRAM). `kind = "multi"`: one player and `count` tones (2..16) from a table of `sets` (see "Multi-tone block"); `band = "limited"`: the tones summed at baseband, within ±430 MHz of the set's centre (see "Band-limited multi-tone block"); its envelope keeps two lanes per word in block RAM at any depth (4096 words: 8 RAMB36, no UltraRAM) |
| `captures[]`: `name`, `adc`, `words` | a raw ADC snapshot of up to 4096 words of 8 samples |
| `readouts[]`: `name`, `adc`, `kind`, `weight_clocks`, `templates`, `results` | a QICK II readout (full band built; `ddc` refused with a hint). Several on one ADC are allowed (a warning each: every one is its own q2_ro) |
| `conductor`: `core`, `memory_kb`, `helper` | the RISC-Q conductor (one per build: A26) |

Every check reports all problems at once, names the field, says what is wrong and what to
do. Examples of messages:

    channels[0].dac = '44': give the converter as two digits, DAC tile then block, e.g. dac = "00" ...
    captures[0].adc = '12': ADC tile 1 block 2 goes to ADC slot 1, which has no card (rf_board.adc_slots).
    channels: 21 full-band tones need 168 UltraRAMs for their envelopes; the device has 80 ...
              Many tones on one DAC: a multi-tone tone (kind = "multi", count = tones) shares one envelope and one player.

The 41 check cases are in `slab/tests/test_qick2_top.py`; `slab/tests/qick2_top_mutants.py`
removes each check in turn from a copy and confirms a test fails (35 of 35 killed after one
missing test was added; see the results).

## What is generated

For a configuration named `n`, into one directory (self-contained: the HDL is copied into
`src/`, so the directory records exactly what was built and Vivado's container can see it):

| File | What |
|---|---|
| `q2_core_n.sv` | all QICK II logic: system registers and time base, AXI split, command port, tone players, generators, envelope ports, summing stages, captures, conductor. This is what the simulation runs |
| `q2_top_n.sv` | pins, the block-design shell, the two clock buffers, the RF-board output gate, USR_ACCESS (UID), `q2_core_n` |
| `shell_n.tcl` | the block design `q2_shell`: Zynq PS, RF data converter, RF-board SPI/GPIO (`rfb_control`, copied verbatim from the stock RF-board design), `clk104_gpio`, `fw_uid_gpio`, `rfb_gate_gpio`, one AXI master port `M_AXI_Q2` |
| `n.xdc` | pins (the lab image's `ios.xdc` lines for the ports this design has) and timing constraints |
| `build_n.tcl` | project, synthesis, implementation (directives of the lab build recipe), reports, bitstream with the UID in USR_ACCESS |
| `sources_n.f` | the HDL list |
| `n.q2.json` | the description the library reads: clocks, address map, tones, channels, captures, card slots, flags, the configuration itself |
| `build.json` | UID, configuration hash, source commit and whether the tree was clean, Vivado version; after the build also the files' sha256 and the timing and utilisation |

**Why a SystemVerilog top with a small block design.** PYNQ needs a `.hwh`, which only a
block design produces, and its RF-data-converter and SPI drivers take their parameters from
it; the RF-board library code finds its IPs by name. So the PS, the RF data converter and
the RF-board IPs stay in a small block design, named exactly as in the stock RF-board
design. Everything QICK II is plain RTL generated from the configuration: no IP packaging,
no module references, no block-design regeneration when a channel is added, and the result
is readable and diffable. The library learns the QICK II part from `n.q2.json`, not from the
`.hwh`.

**Identity.** `CFG_HASH` (first 4 bytes of sha256 of the normalized configuration) is a
parameter of the RTL; the UID (sha256 of configuration and source commit, or given with
`--uid`) goes into USR_ACCESS at bitstream time. Both are readable through the system
registers; the library refuses an image whose registers disagree with its description.

## Clock plan

Integer plan, N = 39 (`slab/notes/clock-plan.md`): reference 245.76 MHz from the CLK104 into
DAC tile 2 and ADC tile 2 (as the stock design: they distribute it to the other tiles).

| Clock | Frequency | Source | Used by |
|---|---|---|---|
| DAC sample rate | 9584.64 MS/s | tile PLLs | DAC 00.. (16 samples per G clock) |
| ADC sample rate | 2396.16 MS/s | tile PLLs | ADC 20.. (8 samples per R clock) |
| G | 599.04 MHz | RF-DAC tile 0 output clock, BUFGCE_DIV /1 | players, generators, sums, time base, conductor |
| R | 299.52 MHz | the same clock, BUFGCE_DIV /2 | ADC interface, captures |
| AXI | 100 MHz | PS pl_clk0 | registers, envelope and program loading |

G and R come from one clock through two clock buffers in one clock-delay group, so they are
synchronous: the time base (in G) is read directly in R. No MMCM, so no added jitter.
DAC tile 2 has to run for the reference to be distributed; it is enabled at the same rate
with block 0 fed zeros. The AXI clock is unrelated to G and R; every crossing (two-flop
synchronisers, Gray-coded time, toggles with quasi-static data) is bounded by a
datapath-only maximum delay (5 ns into G/R, 10 ns out).

## Address map (step 2 build)

QICK II window at 0x4_0100_0000, 16 MB, 256 regions of 64 KB; region = address bits [23:16].
The shell's own IPs keep the stock addresses (RF data converter 0x4_0028_0000, RF-board IPs
0x4_0032_0000-0x4_0036_0000, `clk104_gpio` 0x4_0027_0000); `fw_uid_gpio` 0x4_0037_0000,
`rfb_gate_gpio` 0x4_0038_0000.

| Region | Address | Block | Registers |
|---|---|---|---|
| 0 | 0x4_0100_0000 | system | ID 0x51325450, VERSION, CFG_HASH, UID, CTRL (time zero, clear flags), STATUS, TIME (48-bit, G cycles), FLAGS (clip per channel), GCLK_KHZ, NTZ (`hdl/q2_sys.sv`) |
| 1 | 0x4_0101_0000 | command port | stage a 168-bit player command, choose the tone, push (`hdl/q2_cmd_sw.sv`) |
| 2 | 0x4_0102_0000 | conductor | run/hold, program loader, MARK, DONE, MODE, result stand-in (`hdl/q2_cond.sv`) |
| 16 + 3k | | tone k player | `qick2_player_axi` registers (tables, snapshot, flags) |
| 17 + 3k | | tone k generator | v6 map: envelope start address, write enable |
| 18 + 3k | | tone k envelope port | each write is one envelope sample {Q, I} |
| 128 + 2c | | capture c | arm, start time, length, status, T0 (`hdl/q2_capture.sv`) |
| 129 + 2c | | capture c data | the samples, two per 32-bit word |
| 160 + r | | readout r | templates, weights, status and first fault, result FIFO (`hdl/q2_ro.sv`) |
| other | | none | reads 0xDEADBEEF |

## Several tones on one DAC (the AC-Stark need)

Today one generator plays the readout tone and the drive of a chip, so they cannot overlap.
Neither the player nor the generator had a way to put several tones on one DAC, so the
configurator adds a **summing stage** (`hdl/q2_sum.sv`): each tone is its own player and
full-band generator; the K outputs are registered, added sample by sample with enough
headroom, saturated to 16 bits and registered again (two G clocks for any K). A sum beyond
full scale sets that channel's sticky clip flag (FLAGS bit = channel). The sum itself costs
about 400 LUT per extra tone (estimate). The real cost is the second generator: 51 DSP,
8 UltraRAM and about 7k LUT per tone (measured, routed out of context).

| Build | Tones | DSP | UltraRAM | LUT | Status |
|---|---|---|---|---|---|
| step 1 (1 channel, drive + readout) | 2 | 144 | 16 | 41k | estimate |
| step 4a (3 channels x 2 tones, 3 captures, conductor) | 6 | 436 | 48 of 80 | 111k (26 %) | estimate |
| step 4b (3 channels x 7 tones) | 21 | | 168 of 80 | | refused by the checks |

So 4a fits comfortably with full-band tones, and 4b does not: six readout tones per DAC need
a multi-tone block (one player, one envelope; built 2026-12-04, next section). The player estimate uses the
measured CHIRP = 1 player (9.4k LUT); the builds use CHIRP = 0, so it is pessimistic.

## Multi-tone block (`tones[].kind = "multi"`, `q2_mtone`)

The target is one chip on one DAC and one ADC: 1 drive tone plus 6 readout tones on the DAC,
6 readouts on the ADC, at N = 35. With a player and a generator per tone that is 7 players
(about 16.6k LUT per tone) per chip, so 3 chips do not fit (previous section). The block
plays N_T tones from **one** player: each tone has its own frequency, phase and gain, and all
of them follow the same pulses.

Files: `firmware/qick2/hdl/q2_mtone_top.sv` (the block), `q2_mtone.sv` (the AXI wrapper, with
the ports and registers of `axis_sg_b_v1`), the bench, model and mutants in
`slab/sim/qick2_mtone/`, and the core-level case `configs/s1-bf1ch-mt.toml` in
`sim/run_core.py`.

**Shared by all the tones of a block**
- the player (tables, slots, frames, loops, commands, flags), its command target and its
  AXI region;
- the wave-word FIFO and the issue stage, with v6's rules (copied from `sg_b_top`): start,
  length (nsamp clocks), periodic mode, phrst, and steady or zero output when idle;
- the envelope memory (one memory, one read; every core's read address is the same);
- the time base (sample counter, time zero, `TZ_FLAG`);
- the word's envelope address, gain, output mode (outsel) and steady flag;
- the stream port: the envelope and the tone table are loaded through the same
  START_ADDR / WE registers.

**Per tone**
- one entry in each of the NS tone sets: frequency word, phase word, gain (`sets`, a power
  of two, LUT RAM);
- one generator core (`cand_gen_core` of the generator, used as is, with ramps and
  sub-sample starts off): carrier, envelope product, gain and output;
- one gain product (word gain × table gain, 1 DSP) and one phase add.

A pulse picks its set with the low bits of its frequency word (`freq mod sets`). Tone k of
the pulse then plays with:
- `pinc_k = T[s][k].pinc`;
- `phase_k = T[s][k].phase + word phase`. The word phase is frame + pulse phase (the player
  leaves `f × t` to the generator), so a virtual Z or a frame step turns all the tones
  together;
- `gain_k = sat16((T[s][k].gain × word gain + 2^14) >> 15)`.

Each core adds `pinc_k × t_abs` itself, so every tone keeps its phase against absolute time,
exactly like a generator of its own. Its samples are bit for bit those of `axis_sg_b_v1`
with EXTRA_LAT = 4 given the word with pinc_k, phase_k and gain_k. The bench checks this, and
the configurator uses it for the latency (below).

Table layout: stream word w, counted from START_ADDR − 16 × env_words, is table word
`w = ((s << KW) | k) << 2 | f`, with KW = max(1, ceil(log2 N_T)) and f = 0 for pinc, 1 for
phase, 2 for gain (low 16 bits); f = 3 is unused. The description has the layout under
`tones[i].multi` (`table_base`, `kw`, `count`, `sets`). The library has
`Qick2Core.load_tone_set(tone, s, freqs_mhz, phases_deg, gains)` and
`set_freq_word(tone, s)`. A set is read when the word is issued, 4 clocks before its event,
so rewriting a set while it plays changes the next pulse that selects it.

**Latency.** The table read and the gain product put D_MT = 4 G clocks between the issue
stage and the cores: a registered table read, then the three DSP stages of the product (M
register, P register with the 2^14 rounding, then the shift and saturation). The time base
given to the cores is delayed by the same 4 clocks. A first version did the product and the
saturation in one clock and missed 1.860 ns by 0.94 ns out of context (the DSP unregistered
into a CARRY8 saturation). When an image has a multi-tone block, the configurator gives
every other generator EXTRA_LAT = 4. The DAC latency in the description and in
`Q2_DAC_LATENCY` then grows by 4 for every tone (the emulator models the players' pulses,
which do not change): 54 → 58 at the default pipeline and
58 → 62 with the step-3 options. Both were measured in the core bench (s1-bf1ch-mt: 58). The
feedback loop is 4 G longer (about 7.4 ns at N = 35). s3_reset.c places its window from
Q2_DAC_LATENCY, so it follows. (Until build R. From build S the block's player leads by the 4
clocks instead and nothing is delayed: see "Player lead" below.)

**Clip handling.** The block does not sum its tones. Each tone saturates only on its own
path: the gain product saturates to 16 bits, then the core's output `sat16(x·gain)`. The
block hands N_T words to the channel's summing stage `q2_sum`, together with the channel's
other tones (K = 7 for drive + 6). The sum there is exact (16 + ceil(log2 K) bits) and is
saturated once to 16 bits; any sample beyond full scale sets the channel's sticky clip flag
(system FLAGS bit = channel). Nothing wraps. To never clip, keep Σ|gain_k| ≤ full scale over
the tones that can play together (for example 1/7 each for 7 tones). Independent readout
tones rarely reach their peaks together, so a larger total gain usually plays without
clipping; the flag says when it did not.

**Limits** (all of them are choices that keep the block small):
- start and length are whole clocks (16 samples), as for every generator behind the v6 wave
  word (`axis_sg_b_v1` also ties the core's sub-sample start to 0). The run_core helper
  refuses records with sub ≠ 0;
- no frequency or gain ramps (chirps), no DC offset, no per-tone envelope or length;
- 2..16 tones per block, at most 8 tones summed on one DAC (q2_sum adds them in one clock);
- the frequency word of a pulse selects the set: its other bits are ignored.

**Verification (simulation, measured).**
- Block bench `slab/sim/qick2_mtone/check_mtone.py`: N_T reference generators (`sg_b_top`,
  EXTRA_LAT = 4) are given each word with the tone's values substituted. The block's
  outputs must equal theirs and the bit-exact model `mtone_model.py` (on top of the
  generator's `gen_model`). The bench covers isolated words, bursts, a table rewrite between
  runs, long words and every output mode. Configurations: t3s4 (N_T 3, NS 4), t6s16, t1s1
  and t2half (half-scale product). Tone-clocks compared: 20808, 48582, 6651 and 13458, with
  0 differences against both the generators and the model; D = 38 in every configuration.
- Mutants (`mutants.py`): 21 one-line edits, 19 caught. The 2 survivors are expected: nsamp = 0
  (65536 clocks) is not in the schedule, and taking the envelope address from another core
  is an equivalent edit.
- Core bench `sim/run_core.py configs/s1-bf1ch-mt.toml`: drive tone plus a three-tone block
  on DAC 00. The expected DAC words come from the player emulator's records with each tone
  substituted (`tone_exps`), summed with the drive and saturated. Every word was equal in both
  cases (the clip case saturates 6 samples, and the flag is set as expected), at a DAC
  latency of 58 = description; RESULT ok. The bench showed one thing to get right: the
  record's phase is `freq × tAbs + frame + phase`, while the word carries only frame + phase.
- Core bench on the prepared one-chip configuration (`s3-bf1-chip-n35-mt6.toml`: drive and
  6-tone block on DAC 00, bias, 6 readouts, capture, conductor on G/2): 56 checks ok, RESULT
  ok. DAC latency 62 = description; DAC 00's 7 tones equal in both cases (23 samples
  saturated in the clip case); readout 0 equal to its model. The feedback loop works with
  ro0: the bits follow the gains, and the drive is pushed exactly in the rounds with bit 1.
  The loop takes 234 G from the last ADC word to the DAC, the same as without a block. In the
  readout set the bench puts tone 0 at the readout frequency and silences the other five.
  Readouts 1-5 are generated and elaborated but not exercised.

**Out of context (measured, one run).** Settings:
- N_T = 6, NS = 16, N = 9 (a 512-word envelope in block RAM);
- the step-3 pipeline options (PIPE_IN 1, PIPE_PH 1, PIPE_DSP 2, PIPE_OUT 1);
- G at 1.860 ns (537.6 MHz), ExtraTimingOpt placement, phys_opt before and after routing
  (`slab/sim/qick2_mtone/run_ooc.sh`).

Results:
- **WNS +0.141 ns, WHS +0.019 ns.** The worst paths are inside a core's phase stage (lane 0,
  3 levels), the generator's own path. The block's table, gain and issue logic do not appear
  among the 30 worst.
- Resources: **58525 LUT** (49690 logic, 8435 SRL, 400 LUT RAM), **109729 FF**, 8 RAMB36 +
  96 RAMB18 (56 tiles), no UltraRAM, **312 DSP**.
- Per tone: 9.5-9.7k LUT, 17.8-18.1k FF, 16 RAMB18 (carrier tables) and 51 DSP in the core,
  plus 1 DSP for the gain product.
- Fixed part: about 1.2k LUT and 2.5k FF (issue stage, FIFOs, the tone table in 300 LUT of LUT
  RAM, 6 DSP), plus the envelope memory (8 RAMB36 at 512 words).
- The same run with one tone (N_T = 1): WNS +0.200 ns, WHS +0.019 ns; 10261 LUT, 19443 FF,
  8 RAMB36 + 16 RAMB18, 52 DSP. That is a generator's cost, and the 6-tone block is this plus
  5 × 9.65k LUT.

The saving is the players and the envelope memories, not the generator cores. A readout tone
in its own player and generator costs 19.5k LUT in build P (player 9.1k, generator 10.4k with
its wrapper and envelope). In the block it costs 9.6k: about half. The single-generator
estimate (7.2k LUT, measured without the pipeline options) is optimistic for that reason.


### Six readouts on one ADC

The configurator now accepts several full-band readouts on one ADC and gives a warning for
each: every readout is its own `q2_ro`, fed the same ADC words. It has its own LO lanes and
mixer, window records, weights, result FIFO and command target. In build P a `q2_ro`
(NW = 10) costs **5101 LUT, 6876 FF, 10.5 RAMB36 (6 + 9 RAMB18), 23 DSP** (measured, placed
and routed in the full design). Six cost about **30.6k LUT, 41k FF, 63 RAMB36 and 138 DSP**.
For 3 chips (18 readouts) that is 92k LUT, 22 % of the device.

- *Shared front end in full band.* Little can be shared. The ADC word is already shared,
  and the mixer is per tone by nature: 16 of the 23 DSP mix 8 real lanes with that tone's
  LO. The rest is per tone too: window records, weights, results, the port. Estimate: below
  10 % saved.
- *Shared front end through the converter's DDC* (readout kind `ddc`, candidate B in
  slab/notes/qick2-readout.md; designed and synthesized, not in the configurator). The
  RF-DC's NCO and decimation do the band shift once, and each tone works on one complex
  sample per clock: 11 DSP and about 1.3k LUT per tone (measured, synthesized, K = 8: 10.4k
  LUT, 88 DSP), plus its port (about 0.9k LUT, estimate). Six tones: about 14k LUT and 66 DSP
  (estimate), half the LUTs of 6 × `q2_ro`. The cost of this route:
  - the tones must lie in the DDC band (±123 MHz at decimation 8);
  - the raw capture and the averager then see the DDC output, not the full band;
  - the ADC tile runs in a different mode.

  It is the step to take if the 3-chip image runs short of LUTs.
- The conductor's result word had 16 bits, so a build had at most 16 readouts. It is now 32
  bits when a build has more than 16 readouts (section "Result word beyond 16 readouts"), so
  three chips with 6 readouts each (18) are accepted; the limit is 32.

**Estimates** (`q2.py estimate`, sums of per-block numbers; the block's numbers are the run
above):

| Build | LUT | FF | RAMB36 | URAM | DSP |
|---|---|---|---|---|---|
| 1 chip, the prepared configuration (3 players, drive and bias generators, a 6-tone block, 6 readouts, capture, conductor) | 146.5k (34.5 %) | 213k (25 %) | 204.5 (19 %) | 16 (20 %) | 619 (14.5 %) |
| 3 chips (the same three times: 9 players, 6 generators, 3 blocks, 18 readouts, 3 captures, one conductor) | 423k (99.4 %) | 618k (73 %) | 604.5 (56 %) | 48 (60 %) | 1849 (43 %) |
| 1 chip with the band-limited block (`s3-bf1-chip-n35-mtbl6.toml`; measured block numbers, latency equalisation counted) | 107k (25.2 %) | 133k (15.7 %) | 181.5 (17 %) | 16 (20 %) | 568 (13.3 %) |
| 3 chips with band-limited blocks | 304k (71.6 %) | 379k (44.5 %) | 535.5 (50 %) | 48 (60 %) | 1696 (40 %) |

With build P's in-design numbers in place of the single-generator estimate (10.4k LUT rather
than 7.2k), the 3-chip sum is about 427k LUT, 100 %. **The 3-chip BF1 image does not fit as
configured.** Steps that bring it down (estimates):
- a held-level bias kind in place of the three bias tones (designed above): -59k LUT;
- DDC readouts (candidate B) in place of 18 × `q2_ro`: -51k;
- band-limited readout tones (now built, section "Band-limited multi-tone block"): 20.0k LUT
  for 6 tones instead of 58.5k (measured out of context), -119k over 3 chips (rows above).

With the band-limited blocks the 3-chip estimate is 304k LUT (71.6 %). With build P's
in-design generator numbers (10.4k LUT rather than 7.2k for the 6 drive and bias generators)
it is about 323k (76 %). It fits on paper, but above the 70 % where placement got hard in
earlier builds. Adding the held-level bias kind would take it to about 245-265k (58-62 %).
Channelised readouts do not help at a 600 MHz span (section "Channelised readout"). The
full-rate block remains for tones that are not within ±430 MHz of each other.

The configuration for the one-chip build is prepared, not built:
`configs/s3-bf1-chip-n35-mt6.toml`. It has a drive tone (4096-word envelope) and a 6-tone
block (16 sets, 512-word envelope in block RAM) on DAC 00, the bias on DAC 10, and six
readouts plus a raw capture on ADC 20, with a conductor. N = 35, the step-3 generator pipeline
options and ExtraTimingOpt; `floorplan = "none"`, because neither plan has a region sized for
a six-tone block yet (the configurator warns when a plan meets a block). It generates cleanly, with these warnings: a block-RAM envelope, the DC
Out slot, and 5 shared-ADC readouts. Its DAC latency is 62 and its configuration hash
0xD06B72E1.

The same chip with the band-limited block is prepared too (not built):
`configs/s3-bf1-chip-n35-mtbl6.toml`. It is the same configuration with `band = "limited"`
on the 6-tone block, and it generates with the same warnings. Its DAC latency is 105,
`Q2_S3_TFB` is 327, and its configuration hash is 0x05ACFF6B. Core bench: 56 checks, RESULT
ok. Estimate: 107k LUT (25.2 %). The full-rate configuration's core bench was rerun after the
TFB change (it now gets 284): 56 checks, RESULT ok.

## Band-limited multi-tone block (`band = "limited"`, `q2_mtbl`)

The full-rate block costs one generator core per tone (9.6k LUT, 52 DSP). Readout tones of one
chip sit within a few hundred MHz of each other, so they can be made at a low rate, summed
there, and moved to the band once. That is this block: the same player interface, tone-set
table and library calls as `q2_mtone` (`tones[].band = "limited"` in the configuration), one
interpolator and one generator core per block.

Files: `firmware/qick2/hdl/q2_mtbl_top.sv` (the block), `q2_hb2x.sv` (half-band interpolator
by 2), `q2_mtbl_coef.svh` (coefficients and sine table, written by
`slab/sim/qick2_mtbl/coef.py`), `q2_mtbl.sv` (AXI wrapper, the ports of `axis_sg_b_v1`); the
model, bench, comparison and mutants in `slab/sim/qick2_mtbl/`; the core-level case
`configs/s1-bf1ch-mtbl.toml`; the prepared one-chip configuration
`configs/s3-bf1-chip-n35-mtbl6.toml`.

**Rate and band.** The baseband runs at 2 complex samples per G clock: fb = 1075.2 MS/s at
N = 35. Interpolation by 8 in three half-band stages brings it to the DAC rate (16 per G).
- 2× per G is the smallest ratio that holds a 600 MHz span: 1× (537.6 MS/s) would give
  ±215 MHz. 4× would double the baseband cost and buy a band the readout does not need.
- Passband |f − f_c| ≤ 0.4 fb = ±430 MHz (an 860 MHz span), ripple +0.0026 / −0.0009 dB.
- Image rejection 78.7 dB (the worst image of any passband tone, from the quantized
  coefficients).
- Stages (taps, Kaiser β, 18-bit coefficients): (55, 8.0), (19, 8.0), (15, 8.0). That is 14,
  5 and 4 coefficient pairs: 2·14·2 + 4·5·2 + 8·4·2 = 160 multipliers for I and Q.

**What a pulse plays.** Set s = freq mod sets, as in `q2_mtone`. Of the set's tones with a
non-zero table gain, the block takes the carrier f_c = (min f + max f) / 2 (unsigned 32-bit
words, 33-bit sum). If every gain is 0, f_c = f_0, and the baseband is 0 anyway. Tone k's
offset is d_k = f_k − f_c mod 2^32. For pulse sample m (absolute sample t + m, with t the
pulse's time base as a generator would see it):
- baseband, at m = 16 r + 5 and 16 r + 13 (two per clock):
  `S(m) = round(Σ_k g_k · exp(j (d_k (t + m) + ph_k)) / 2^15)`,
  with g_k and ph_k the table gain and phase, and the sine and cosine from a quarter-wave
  table (4096 × 16 bits, 14-bit phase);
- `x(m) = sat16(round(env(m) · S(m) / 2^15))`, a complex product with the envelope's lanes 5
  and 13;
- x is interpolated to every sample (zero-phase half-band stages: the grid samples pass
  through unchanged);
- the generator core plays it as its envelope with pinc = f_c, the word's phase and the
  word's gain.

So tone k's phase at a grid sample is `f_k (t + m) + ph_k + word phase`, mod 2^32. That is
exactly the rule of a standalone generator at f_k (and of `q2_mtone`). Between the grid
samples the phase is the interpolator's. The block keeps phase with absolute time like a
generator.

The NCO computes d_k (t + 5) once per pulse (a 32 × 32 product mod 2^32, 3 DSP per tone),
then adds 16 d_k per clock, and lane 1 adds 8 d_k. The output modes:
- outsel 0 as the generator;
- outsel 1 (oscillator only): the baseband takes env = full scale, and the core gets outsel
  0;
- outsel 2 gives the real part of the baseband without a carrier (different from
  `q2_mtone`, where each tone gives its envelope);
- outsel 3 gives 0.

**Model and bench.** `mtbl_model.py` is bit-exact. `check_mtbl.py` runs the block in xsim
against it, with the push delay and the time origin fitted once per segment, in 3
configurations: NT 3 / NS 4, NT 6 / NS 16 with PIPE_IN = PIPE_PH = 1, and NT 1 / NS 1. Each
covers isolated words (every outsel, hold and no hold, extreme gains, sets with every gain 0,
sets that span the passband, sets of random frequencies), back-to-back bursts of 1-4 clocks
(one pulse's filter tail runs into the next), a table rewrite, and long words.
- Result: **every output word equal to the model, in all 3 configurations** (7787, 9181 and 7242 clocks, 0 differences; DMAX 47, 47, 43).
- Mutants (`mutants.py`, one RTL edit each): 36, of which 35 are caught. The survivor is
  expected: the core's event one clock late only delays the whole block by a clock, which
  the check fits. The configurator takes the latency from the same formula, and the core
  bench compares it with the description. "Core event one clock early" is caught (the core
  then reads a word before it is written): that fixes the read-ahead boundary.
- `sim/run_core.py` on `configs/s1-bf1ch-mtbl.toml` (drive tone + 3-tone band-limited block
  on DAC 00): the expected DAC words come from the player emulator's records through
  `mtbl_model.from_records`, with the table written as the library writes it. Every word is
  equal (both cases, clip flag as expected), DAC latency 101 = description (54 + 47), RESULT
  ok. The prepared one-chip configuration `s3-bf1-chip-n35-mtbl6.toml` runs too: 56 checks,
  RESULT ok, DAC latency 105, the feedback loop 280 G from the last ADC word to the DAC (234
  without the block).

**Against the full-rate block** (`compare_full.py`: both models, the same table, envelope,
words and absolute time; the full-rate model is itself bench-checked against `q2_mtone`).
Six tones of gain 4000 at 1700 ... 2300 MHz (600 MHz span), flat envelope, Blackman-Harris
DFT over a 312-clock interior:

| f (MHz) | error (dBc) | amplitude (dB) | phase (deg) |
|---|---|---|---|
| 1700 | −83.7 | −0.0006 | −0.0002 |
| 1820 | −81.6 | −0.0007 | −0.0002 |
| 1940 | −76.4 | −0.0013 | −0.0024 |
| 2060 | −77.1 | −0.0012 | −0.0007 |
| 2180 | −83.8 | −0.0006 | +0.0005 |
| 2300 | −84.9 | −0.0005 | −0.0010 |

(The tones nearest the carrier are worst: there the baseband barely moves, so its rounding is
coherent with the tone.)

- Passband, two tones at f_c ∓ δ: the error is −76 to −96 dBc and ≤ 0.003 dB / 0.005° up to
  δ = 400 MHz, and −70.7 dBc at 430 MHz. Beyond the band it falls off as designed: −40 dBc at
  460 MHz, −17 dBc at 500 MHz (−1.4 dB).
- Largest spur away from the tones: −78.8 to −84 dBc for the band-limited block (images and
  table spurs), −90 dBc for the full-rate block.
- Per sample, B − A is at most 6 LSB (of tone amplitude 4000) in the interior. Above twice
  that, it lasts 75 samples at the start of a rectangular pulse and 63 at the end (8.7 ns,
  7.3 ns): the interpolator's step response.
- Shaped envelopes (Gaussian, the same six tones): rms(B − A) / rms(A) = −69 dB for σ ≥ 4 ns,
  and −53 dB at σ = 2 ns. At σ = 1 ns the envelope itself leaves the band (−17 dB).

So the band-limited block is not bit-exact with the full-rate one. The difference is −70 dBc
or less per tone within ±430 MHz, with phase errors below 0.01°.

**Effects to know**
- Edges are shaped by the interpolator: at a rectangular pulse edge B − A stays above twice
  its interior level for about 8 ns.
  The envelope is sampled at 2 points per clock (lanes 5 and 13); the other 14 lanes of an
  envelope word are not used.
- Back-to-back pulses with different sets: the tail of the previous pulse's baseband (a few
  baseband samples) is played at the new pulse's carrier during the first clock of the new
  pulse. Leave one idle clock between pulses of different sets where that matters.
- The baseband saturates silently at 16 bits (the channel's clip flag sees only the core's
  output). Keep Σ|g_k| × envelope ≤ full scale. The core's output and the channel sum
  saturate and flag as before.
- Hold (stdysel = 0): the core holds its last output sample, as a generator.

**Latency and equalisation.** The block adds DMAX = 2·LK + 43 − PIPE_IN − PIPE_PH G clocks
before its core (LK = ceil(log2 N_T)): 47 for 6 tones with the step-3 options (87 ns at
N = 35). The parts:
- carrier and offsets: 6 + LK;
- NCO, sine table, gains, sum and envelope product: 13 + LK;
- the half-band stages: 17 + 11 + 9;
- the 32-word ring the core reads by address: 3;
- less the core's envelope read-ahead, which is 16 + PIPE_IN + PIPE_PH clocks after its event.

The bench found that boundary: one clock less reads a stale word, and that mutant is caught.
It prints DMAX per configuration (47, 47, 43), and `schema.mtbl_lat` has the same formula.
With a band-limited block in the image, every generator path gets EXTRA_LAT = (largest block
latency) − (its own):
- a single generator: 47;
- a full-rate block: 43;
- the band-limited block: 0.

The DAC latency grows by the same 47: 105 with the step-3 options. So does the feedback loop
(280 G in place of 234 in the one-chip core bench, 87 ns more). `Q2_S3_TFB` (s3_reset.c's
conditional-pulse time) now includes the multi-tone latency. Without it the drive started 10
cycles before its push, and the bench flagged the player late. The extra latency of the other
generators costs about 2 × 256 SRL LUTs plus 256 FF each (a 47-deep, 256-bit delay; the
estimate counts it).

That was the state of build R. Ways to cut the latency:
- let the block's player issue its words 47 clocks early (a per-player issue lead), so that
  nothing else is delayed: **done for build S**, see "Player lead" below;
- compute the carrier and the offsets per set when the table is written, not per pulse
  (−8 clocks); not done, see below;
- shorter half-band stages, if 60 dB of image rejection is enough (−5 to −8 clocks).

### Player lead (from build S)

A multi-tone block's player runs `lead` = its block latency ahead of the other players (47 for
the 6-tone band-limited block with the step-3 options, 4 for a full-rate block;
`schema.player_lead`). Every generator has EXTRA_LAT = 0. What the configurator writes:
- the block's `qick2_player_axi` gets T_OFF = 20 + lead. The player's time restarts at T_OFF
  at every time zero (it takes only the zero crossing from the system time), so its time is
  system time + 15 + lead, where the others' is system time + 15;
- the block gets TZ_LOAD = 16 × lead. Its sample counter, loaded at time zero, then equals the
  others' counter for the same DAC sample, so the phase rule (frequency × sample counter + word
  phase) still holds;
- `tones[].player.lead` and `player.params.T_OFF` in the description, `timing.max_player_lead`,
  and `#define Q2_LEAD_<TONE>` in q2_build.h.

What changes for a user:
- **The same T gives the same DAC sample on every player.** A pulse at player time T leaves
  q2_core at T + Q2_DAC_LATENCY on every tone. Q2_DAC_LATENCY goes back to a plain generator's:
  58 with the step-3 options, against 105 in image R. Programs keep computing T = system time +
  Q2_PLAYER_OFFSET.
- **The block's commands need `lead` more notice.** A startAt must reach the block's player
  cnotice (24) cycles before T in *its* time, so lead (47) cycles earlier in system time than
  for another tone (about 87 ns at N = 35). A readout pulse queued later than that is late; the
  player raises its late flag and starts the pulse late. The emulator models this (`top_emu`:
  the block's commands arrive lead cycles later in its own time); `player_drv.min_lead_tproc`
  with the player's INFO T_OFF gives the larger minimum. s3_reset.c queues the next round's
  readout pulse a round ahead (about 300 G of notice), so it is unaffected.
- **Feedback.** A drive pulse on a plain generator is not delayed: the loop is 234 G again
  (280 G in image R), and Q2_S3_TFB is the conductor clock's s3_tfb (280 on G/2; it was 327).
- Times the block's player reports (first-fault time, trace) are in its own time,
  lead cycles ahead of the other players'.

Why the tones stay aligned to the sample: every player's time restarts at the same time-zero
edge, through identical crossings, and the paths from player to DAC are fixed pipelines. The
block's path is lead clocks longer, and its player is lead clocks ahead. The core bench checks
this. It compares each DAC's sum, drive tone plus block, sample by sample at one offset (58),
in the overlap, clip, conductor and loop cases. It also reads every player's time against the
system time (15 + lead).

A pulse whose issue falls in the lead cycles before a time zero is cut off on the block, as on
any player at a time zero. Before the first time zero, generator and player phase are only
defined up to the reset alignment, as before.

**The carrier at table-write time** was not built. Under the lead it would only shorten the
block's notice, by about 8 G (15 ns), and save a few LUTs of min/max tree. It needs a per-set
carrier and offset table, plus a small engine that recomputes a set's min and max after each
write (a write cannot be undone incrementally). It would also add a new hazard: a pulse
issued while the engine runs reads a stale carrier, so it would need a rule like the player's
table-write rule. That is not worth 8 G of notice.

**Out of context** (NT = 6, NS = 16, N = 9, step-3 pipeline options, 1.860 ns,
`run_ooc.sh`):
- **WNS +0.175 ns, WHS +0.020 ns.** The worst path is the carrier offset into the
  theta product (block), then the generator core's phase stage.
- **20005 LUT** (16573 logic, 2736 SRL, 696 LUT RAM), **30845 FF**, 24 RAMB36 + 18 RAMB18 (33
  tiles), no UltraRAM, **261 DSP**.
- Parts: the core 9.7k LUT and 51 DSP; the half-band stages 1.9k + 1.2k + 1.6k LUT (adder trees in
  the fabric) and 160 DSP; the rest 4.3k LUT and 50 DSP (issue, table, carrier, 6 NCOs and sine
  tables, sum, envelope product, ring).
- Per tone (from a 3-tone run of the same RTL with the trees in DSP slices: 13834 LUT, 21
  tiles, 412 DSP, against 15538, 33 and 433 for 6 tones): **0.57k LUT, 0.29k FF, 4 tiles (sine
  tables), 7 DSP**. Fixed part: about 16.6k LUT, 29.1k FF, 9 tiles, 219 DSP.
- Two earlier runs were steps on the way. With the adder trees in DSP slices (`use_dsp` on
  `q2_hb2x`) the block took 15.5k LUT and 433 DSP, but DSP-to-DSP tree paths missed by up to
  0.087 ns (3 tones: 0.009 ns). Before that, the envelope product missed by 0.197 ns.

**Comparison with the full-rate block** (6 tones, the same settings):

| 6 tones, 16 sets, N = 9 | full-rate `q2_mtone` | band-limited `q2_mtbl` |
|---|---|---|
| LUT | 58525 | 20005 |
| FF | 109729 | 30845 |
| block-RAM tiles | 56 | 33 |
| DSP | 312 | 261 |
| per tone (LUT / DSP) | 9.6k / 52 | 0.57k / 7 |
| WNS at 1.860 ns | +0.141 ns | +0.175 ns |
| clocks added before the core (the player's lead from build S; before, other generators' EXTRA_LAT) | 4 | 47 (2·LK + 43 − PIPE_IN − PIPE_PH) |
| DAC latency, step-3 options | 58 from build S (62 before) | 58 from build S (105 in image R) |
| band | any tone anywhere | within ±430 MHz of the set's centre |
| per-tone error against a standalone generator | 0 (bit-exact) | ≤ −76 dBc, ≤ 0.0013 dB, ≤ 0.0024° (6 tones over 600 MHz) |
| largest spur away from the tones | −90 dBc | −79 to −84 dBc (images ≥ 78.7 dB down) |
| pulse edges | as the envelope, per sample | the envelope at 2 points per clock, interpolated (about ±8 ns of ringing at a step) |
| outsel 2 | each tone's envelope | real part of the baseband |

A first version did the half-band rounding and the saturation in the clock after the adder
tree. Synthesis estimated −0.265 ns (the DSP output into a CARRY8 and the saturation). The
rounding add now has its own stage, which adds 1 clock per half-band stage.

### Channelised readout for six tones on one ADC (design and cost; not built)

The matching readout would share the front end: one full-rate mix of the ADC's 8 real
samples per R clock down to the block's band, a decimator, then per tone a low-rate mixer and
the existing integrator with its templates, weights and threshold.

**Rate.** The tones span up to 600 MHz, so the decimated band must be at least ±300 MHz
around the mix frequency. At the ADC's 2150.4 MS/s, complex after the mix, that means a
decimation of 2: 1075.2 MS/s, 4 complex samples per R clock, passband ±430 MHz with the same
half-band (55 taps) as the generator side.

**Cost, per tone.** q2_ro mixes 8 real samples per R clock with its LO: 16 real products (16
of its 23 DSP). The channelised tone mixes 4 complex samples with a complex LO: 4 complex
products, which is again 16 real products (12 with the 3-multiplier form). The rate halves,
but each sample doubles in width, so there is no saving per tone. Everything else is per
tone in both designs: window records, weights, threshold, result FIFO, port. The LO table
and the adders get smaller (4 lanes in place of 8): an estimated 0.5-0.8k LUT per tone.

**Cost, shared.** The mix: 16 DSP, and an 8-lane LO. The complex half-band decimator: 4
outputs per R clock × I and Q × 14 pairs = 112 DSP for 78 dB alias rejection (64 DSP for
about 60 dB with 31 taps). Plus about 3-5k LUT for delay lines and adders.

**Sum for 6 tones (estimate):**
- DSP: 128-144 + 6 × 19-23 ≈ 240-280, against 138 for 6 × q2_ro;
- LUT: about 4k + 6 × 4.4k ≈ 30k, against 30.6k for 6 × q2_ro (build P).

So **at a 600 MHz span the channelised readout saves nothing and costs about 100 more DSP.**
The saving starts only when each tone can work at fewer samples per clock: decimation 4
(±215 MHz) halves the per-tone mixer, and decimation 8 (±107 MHz) quarters it. Even then, a
fabric front end of 2-3 half-band stages costs 170-200 DSP. The front end pays only when the
converter does it: the RF-DC's DDC (candidate B in slab/notes/qick2-readout.md, 11 DSP and
about 1.3k + 0.9k LUT per tone at decimation 8, ±123 MHz), at the price of the band and of
NCO synchronisation. I did not build it. The RTL would cost more than the six q2_ro it
replaces at the asked span.

**How its results would differ from 6 × q2_ro** (bounded, not bit-exact):
- each tone's I and Q are scaled by the decimator's response at the tone's offset, H(δ_k):
  ±0.003 dB within ±430 MHz, and zero phase once its delay is accounted for. The delay is
  27 input samples, 13.5 output samples: windows land on a 2-sample grid, so a window's
  first sample can be off by one ADC sample unless the template's sub-sample start absorbs
  it;
- a signal that changes within ±27 ADC samples (±12.6 ns) of a window edge is smeared across
  the edge. A tone that is steady over the window and that margin gives H(δ_k) times the
  q2_ro result, plus rounding (the decimator's 16-bit output adds about −98 dBFS of noise);
- interferers more than ±645 MHz from the mix frequency are rejected by 78 dB before the
  integrator. q2_ro's boxcar window rejects them by only 53-67 dB (weights: more), so the
  channelised readout would be better there;
- window starts and lengths have 2-sample resolution (q2_ro: 1 sample).

**What the raw capture and the averager see.** The raw capture taps the ADC words before
the front end, so it keeps the full band, unchanged. The averager takes a readout's trace: one
complex sample per R clock (the sum of that clock's mixed samples). The channelised trace has
the same format, with H(δ_k) and the decimator's smearing in it, so q2_avg would not change.
If the front end were the converter's DDC instead, the raw capture would see the DDC's
output, not the full band.

### Result word beyond 16 readouts (`q2_cond` RW)

The conductor's result word held one bit per readout in 16 bits, so a build had at most 16
readouts, and 3 chips with 6 readouts each were refused. The word is now 32 bits when a build
has more than 16 readouts, and the readout limit is 32.
- `q2_cond` and `q2_cond_cdc` have a parameter RW (16 or 32). RES_POLL (0x08) and RES_WAIT
  (0x0C) return bits 15:0 as before, and the new RES_HI (0x10) returns bits 31:16 of the
  word last taken (0 when RW = 16). C: `q2_result_hi()` after `q2_wait_result()`.
- The collector indexes its accumulator with tag[IW−1:0] (IW = log2 RW): tags 0..31.
- The generator passes `.RW(32)` only when RW = 32, so builds with up to 16 readouts produce
  the same files as before. `Q2_RES_BITS` is in the C header, and `result_bits` is in the
  description (the emulator follows it).
- Cost: 16 more flip-flops in the CDC and the result register, a 32-bit accumulator in the
  collector, and one read mux input: under 100 LUT (estimate).
- Checked by `firmware/qick2/sim/run_cond_rw.sh` (the conductor runs `cond_rw_test.c` on 8
  results with random 32-bit words and marks both halves; RW = 32 and RW = 16). Both RESULT ok (16 marks each).
  Also by the configurator tests (33 readouts refused, at most 32) and run_core s3 and s3cg
  (unchanged files, RESULT ok).

## RF board and safety

The `rfb_control` hierarchy is the stock one; the RF-board pins pass through the lab's output
gate (`firmware/projects/slab_tprocv2_216/hdl/rfb_gate.v`): after an image load every RF-board
control output is high-impedance until software enables the gate (and the box's presence
lines say a box is there, or the bypass bit is set). The library's `QickBoxSoc` (which
`Qick2Soc` builds on) detects the box and opens the gate before touching the cards, as on the
lab tProc images. The bias DACs are not written at load (the library's default `bias_init =
"hold"`), but, as on every RF-board image, the library turns the bias switch on during
initialisation; that is unchanged from today.

Board-test limits for the cold sample on the fridge (`slab/board-tests/qick2/q2_harness.py`):
generator amplitude at most 0.05 of full scale, RF Out card attenuation att1 + att2 at least
30 dB, RF In card attenuation at least 10 dB (the BF1 RF In chain is overdriven by its
room-temperature amplifiers at low attenuation). Each script sets both cards' attenuators and
filters from its arguments, refuses values outside the limits (ABORT, before anything is
driven), and on exit holds every player and sets the RF Out attenuators to maximum.

**Readout phase depends on the path delay; choose phase and threshold on the board.** The
readout's mixer and the generator's tone both run on absolute time, so the phase at which a
readout pulse comes back is fixed by the total delay from player to window. In the bench
(DAC looped straight into the ADC, readout tone at 0.039 of the DAC rate, 0.156 cycles per
ADC sample) two more G cycles of DAC latency (52 -> 54, the summing-stage registers) turned
the returning pulse by 90 degrees: the template phase that gave I > 0 at 52 gave I < 0 at
54. On the fridge the cables, amplifiers and resonators add their own delay and phase, and
any firmware change that moves the DAC or ADC latency moves the phase again. So the
template phase and threshold are measured, never carried over: `q2t04_feedback.py` without
`--thr` plays the readout pulses with the loop open and prints I and Q per window; set the
template phase (or rotate in software) so the two states separate along I, and the
threshold between them, then close the loop with `--thr`. Re-do this after every new image.

## Readout (step 3)

`[[readouts]]` puts a QICK II readout (`qick2_readout_v1`, the full-band kind: all 8 ADC samples
of an R clock mixed and summed in the fabric, integration weights, 23 DSP; bit-exact to
`slab/sim/qick2_readout/ro_model.py`, `slab/notes/qick2-readout.md`) behind `q2_ro`
(`hdl/q2_ro.sv`), which adds what a build needs around it:

- **Windows are commands.** A window is a word on the same command bus as the tone players
  (target = the readout's index after the tones; the PS's command port and the conductor
  both reach it). The word carries the time T (system time, G cycles), a sample offset
  `sub` 0..3, a tag, and the number of a **template** written beforehand by software:
  frequency word, phase, length in samples, weights on and their first address,
  threshold. First ADC sample of the window: n0 = 4 T + sub. So the conductor pushes one
  word per window, and frequencies and thresholds stay in tables, as for the players.
- **Results** go two ways: a record {tag, sequence number, start clock, I, Q, bit, late,
  overlap} into a FIFO the PS reads (1024 deep by default), and the bit with its tag onto
  the result bus. In the core a collector builds the conductor's result word from the tag:
  tag[15] = 1 puts the bit into bit tag[3:0] and delivers the word; tag[15:14] = 01 puts it
  there with more windows to follow; tag[15:14] = 00 is an **averaged window** (tag[13:0] =
  row, for the averager) whose bit goes nowhere. One readout or several can feed one
  decision, and averaged windows can sit between a round's windows without touching its word.
  (Before 2026-12-04 every window's bit was written, tag[15] or not: a non-final feedback
  window now needs Q2_TAG_BIT, 0x4000.) `q2_ro` RMODE (0x5C) bit 0 keeps the results of
  tag[15:14] = 00 windows out of the FIFO (and NRES and LOST), so a long averaging run does
  not fill it.
- **Timing rules** are the readout's: a window reaching q2_ro less than 19 R clocks
  before its start (the readout's 17, plus 2 for q2_ro's registered take) starts late, one that overlaps the previous window starts after it,
  one that finds the queue (4 deep) full is dropped. Each sets the readout's sticky
  flag, the first fault is kept (kind, time, tag), and each also sets the readout's bit
  in the system FLAGS register (with the channels' clip flags), so one register says
  whether anything in the image broke a timing rule.
- **Time.** The readout runs in R with t_r = t_now / 2. For that q2_sys now starts time
  so that every R clock samples an even t_now (a time zero waits at most one G cycle
  more). Checked in the bench: every logged ADC word has an even system time.

## On-chip averaging and the UltraRAM raw burst (`readouts[].averager`, `q2_rawcap`)

The stage-1 blocks of `slab/notes/qick2-avgcap.md` (section 12 has their registers) are
configurator options:

```toml
[[readouts]]
name = "ro0"
adc = "20"
[readouts.averager]       # q2_avg on this readout's trace
aw = 15                   # table 2^AW entries (rows x bins); 10..16, default 15
rb = 12                   # row headers 2^RB; 4..12
mem = "ultra"             # or "block" (only with aw <= 12)

[[captures]]
name = "cap0"
adc = "20"
type = "q2_rawcap"        # raw burst in UltraRAM (default q2_capture, block RAM)
words = 32768             # 4096..65536; read through PAGE, 4096 words a page
```

- **Where.** `u_avg{k}` sits on readout k's trace (tr_valid / first / last / tag / I / Q from
  qick2_readout, now ports of `q2_ro`) and its decision events (`ev_dec`, 1 late, 2 overlap),
  through two R pipeline registers (`AVG_PIPE`) on every signal alike, so the event-to-first-
  sample distance is unchanged: EVD = 22 R clocks, measured in the bench on the real
  readout. Region 192 + k (`averagers[]` in the description: name avg{k}, regs, AW, RB, mem,
  entries, rows_max, evd). A `q2_rawcap` capture is a drop-in for `q2_capture` (same ports,
  registers plus PAGE at 0x20, INFO version 1 with the UltraRAM bit); the `pairs` floorplan
  leaves it out of the side pblock (X4..X5 has no UltraRAM) and leaves the averager free.
- **UltraRAM.** The xczu49dr has 80, all in column X0, rows 3..7. The schema adds envelopes,
  raw captures (2 per 4096 words) and averagers (2^AW / 4096 x 2 with mem = ultra) and refuses
  more than 80. Build P: 24 + 16 + 16 = 56. AW = 16 would be 72, with long cascades in one
  column; the default is 15 (32768 entries: 16 rows of 2048 bins, or 64 rows of 512).
- **Crossings.** The constraint file's AXI <-> G/R max-delay rules are clock to clock, so they
  cover q2_avg's and q2_rawcap's registers without new lines; q2_rawcap keeps q2_capture's
  `tg2_reg` names for the 2-G multicycle.
- **Library.** `Qick2Core.avg_configure(av, nbins, nrows, presum, shift)`, `avg_rows(av)` (each
  row read with the sequence-number protocol: header, entries, header again, retried when a
  window landed in between; returns counts and complex means), `avg_counters`, `avg_status`,
  `ro_avg_window(ro, tpl, t, p)`, `ro_skip_averaged_results(ro)`; `capture_read` reads page
  by page. The emulator counts averaged windows per row (`Result.avg`).
- **Conductor.** `q2_avg_window(ro, tpl, T, sub, p)` in `qick2.h`; `sw/s3_avg.c` is the
  pattern: shots round robin over the rows, each with an averaged window, the sweep repeated;
  the gain of a shot is written (`q2_slot`) only once the previous shot's start has passed,
  since a slot write is seen by every iteration the player enters afterwards.
- **Board test** `q2t05_avg.py` (dry-run capable) and `q2.py deliver` builds `s3_avg.hex`.

Experiment "trace against a parameter, per-parameter and round-robin averaging", from the PS
(the real-time version, for short shot periods, is the conductor's `s3_avg.c`; from the PS the
period must cover a few register writes, and the pushes are paced because the readout queues
only 4 windows):

```python
from qick.qick2 import top
q2 = ...                                     # Qick2Core of the image, as in the board tests
av, ro = "avg0", 0
q2.ro_template(ro, 1, pinc, 0, nsamp=1024, thr=(1 << 47) - 1, trace=True)
q2.avg_configure(av, nbins=32, nrows=len(blocks), presum=4, shift=10)   # 32 bins of 4 R clocks
q2.ro_skip_averaged_results(ro, True)
t = q2.time() + 200000
for rep in range(reps):                      # round robin: the whole sweep repeated
    for p, blk in enumerate(blocks):         # blocks[p]: the pulse for parameter value p
        for _ in range(per_value):           # per-parameter averaging: shots in a row
            while q2.time() < t - 2 * period:
                pass                         # stay at most two shots ahead
            q2.start_at(tone, blk, t)
            q2.ro_avg_window(ro, 1, t + woff, p)   # its trace summed into row p
            t += period
counts, mean, rows = q2.avg_rows(av)         # mean[p, bin]: complex average trace of row p
assert (counts == reps * per_value).all() and q2.avg_counters(av)["late"] == 0
```

## Envelope memory per tone, and what fits

`channels[].tones[].envelope_words` sets each generator's envelope memory (words of 16
samples, 512 bits wide). The width alone needs 8 UltraRAMs, so any depth up to 4096 costs
8 URAM; only 5 rows of 16 exist (80, column X0). Small envelopes fit elsewhere: up to 64
words in LUT RAM (about 300-600 LUTs, estimate), 128-512 words in block RAM (8 RAMB36). A
flat-top readout pulse needs only its edges in memory; the flat part plays from the
generator's constant mode. Such tones are not tied to the UltraRAM column (the tone-rows
floorplan places only UltraRAM tones).

- **As is**, the generator (`axis_sg_b_v1`, `sg_b_top.sv`) takes any depth N but builds
  the envelope as `MEMORY_PRIMITIVE("ultra")`: small depths save nothing. The configurator
  accepts 32..512 for estimates and refuses to generate them.
- **Needs a generator change** (generator agent's RTL): a memory-type parameter on that
  `xpm_memory_sdpram` ("block", "distributed"), keeping READ_LATENCY_B = 3 and ENV_LAT = 6
  so the timing and T_OFF stay as they are; to be checked there: byte-write on
  distributed RAM, and timing of the read path from block RAM / LUT RAM. The configurator
  passes it as soon as `sg_b_top.sv` has the parameter (`gen.generator_memory_option`).

Estimate (2026-12-01, `q2.py estimate` per-block numbers; readout counted as 6 full
readouts per chip, an upper bound for a 6-tone readout):

| Build | LUT | FF | RAMB36 | URAM | DSP |
|---|---|---|---|---|---|
| 1 chip: 1 drive (4096) + 6 readout tones (64 words), 1 readout x 6, conductor | 160.5k (38 %) | 181k (21 %) | 199 (18 %) | 8 (10 %) | 646 (15 %) |
| same with readout tones at 4096 words | 157k (37 %) | 181k (21 %) | 199 (18 %) | 56 (70 %) | 646 (15 %) |
| 3 chips, readout tones 64 words | 465k (109 %) | 523k (61 %) | 588 (54 %) | 24 (30 %) | 1930 (45 %) |
| 3 chips, readout tones 512 words | 454k (107 %) | 523k (61 %) | 732 (68 %) | 24 (30 %) | 1930 (45 %) |
| 3 chips, readout tones 4096 words | refused: 168 URAM needed | | | | |

So small envelopes solve UltraRAM but not logic: 21 tones with their own player and
generator (about 16.6k LUT per tone, measured in the step-1 build) do not fit the device.
The full BF1 setup needs the multi-tone channel kind (several readout tones from one
player and one generator) or fewer players per DAC.

**Static bias option (estimate only).** A channel kind that is one held 16-bit level per DAC
(written by the PS through a register and by the conductor through a command-bus target,
crossed to G as a quasi-static word, repeated on the 16 lanes): about 60 LUT and 120 FF,
no block RAM, URAM or DSP, against about 16.6k LUT, 20 RAMB36, 8 URAM and 51 DSP for the
tone at frequency 0 used now. It holds its level between pulses (the tone returns to 0).
It cannot hold through an image load: the DAC outputs 0 until software writes the level.
Combined with tones on one DAC it is one more input to the summing stage.

## Bias / flux line

On the BF1 box the chip's bias goes out of **DAC 10 through the DC Out card** (slot 1,
channel 0), not through the RF board's DAC11001 bias DACs (not used on BF1). In the
configuration it is a channel on `dac = "10"` with one tone; a tone at frequency 0 plays its
envelope times its gain as a level, so steps, flux pulses and slow ramps are pulses. The
configurator warns (not refuses) that the slot holds a DC Out card. Limit: the generator
returns to 0 between pulses (the player sets "zero when idle"), so a static level is a
repeating program and the output is 0 after an image load until a program plays. A
generator hold (the baseband build option of the candidate generator) is not exposed yet.
The real-time DAC11001 bias player (`qick2_bias_player_v1`, `lab/qick2-bias`) is not in
these builds: BF1 does not use those DACs; putting it in is a top-level splice between the
shell's bias SPI pins and the output gate (no block-design change), listed as next.

## The conductor's programs

A program is C built with the standard RISC-V GCC (`sw/build.sh OUT SRC KB -I<build dir>`),
against `sw/qick2.h` (registers, `q2_push`, `q2_start_at`, `q2_window`, `q2_wait_result`)
and the build's generated `q2_build.h` (tone and readout indices by name, the player time
offset, the conductor's RAM size). The top 2 KB of its RAM hold a **parameter block** (64
words) the PS writes before a run (`Qick2Core.cond_params`), so one program serves the
simulation and the fridge with different numbers.

`sw/s3_reset.c` (active reset) takes every time from one start time T0 read once: round i at
T0 + i PERIOD, its window WOFF later, its conditional drive pulse TFB after the round's
start. The outputs then do not depend on how fast the conductor runs, and a result that is
too late for TFB shows as the drive player's late flag (the strict-timing rule) instead of a
moved pulse.

`s3_sweep.c` (from 2026-12-05): the first experiments on a qubit timed by the fabric, every
number from the parameter block (host side `qick.qick2.sweep`, board test `q2t06_sweep`):
resonator spectroscopy (the readout's frequency word from a slot, one readout template per row
with the matched demodulation word), qubit spectroscopy (the drive's frequency from a slot), Rabi
against gain or length (slots 0 and 1), T1 (the readout's start), Ramsey (a two-pulse drive block
whose second pulse takes its start offset from slot 3 and its phase, DPH x (length + wait), from
slot 2) and a readout trace against the readout gain. Rows x shots x reps round robin, one shot
per PERIOD, averaged on chip. The slot rule is kept by waiting for the previous shot's readout
start; this also keeps at most two starts and two windows pending. Checked: the emulator for every
kind (each shot's pulses, phases, frequencies, templates and times against `Sweep.plan`; a mutant
without the wait gives every shot the last value and fails), and the core bench (case "sweep":
the length and delay kinds, DAC words bit-exact, the averager against its model). Against the
Python-timed experiments of the first board run (about 100 shots/s: a lead of 12 ms per batch
of 4 shots) the rate is set by the period, i.e. by the qubit's relaxation.

### Frequencies, phases and units

- A pulse's frequency word is per DAC sample (f = word x fs_DAC / 2^32), its phase a 32-bit
  fraction of a turn (2^32 = 360 degrees), added to freq x (samples since time zero) + frame:
  `player_drv.compile_pulses` documents every field's unit, checked against the generator's bit
  model. The measurement side assumed the turn fraction and its Ramsey fringe came out right.
- The readout's word is per ADC sample. Two words rounded separately (`freq_word`,
  `ro_freq_word`) are different frequencies by up to a few tenths of a hertz each; the
  demodulated phase then turns with the time since time zero, by hundreds of degrees across a
  sweep. `qick.qick2.top.matched_words` / `Qick2Core.matched_freq_words` and `ro_word_for` give
  the readout word of exactly the generator's frequency: on the integer clock plan (DAC 32 B,
  ADC 8 B) it is 4 x the generator word mod 2^32, in any Nyquist zone of either converter (for
  the zone-2 readout of the first board run this is the measurement side's -4 x the word of
  fs - f). With a non-integer rate ratio p / q the generator word is rounded to a multiple of q.
  The scripts and `qick.qick2.sweep` use them; `slab/tests/test_qick2_top.py` checks that the
  phase difference is zero at every G cycle up to 2^40 and that separately rounded pairs drift.

### Queue depths

What the board showed (first run): a fifth pending window was dropped, a ninth pending startAt
was lost. Both are the RTL's: the readout's record queue is `qick2_ro_tone` QD = 4 (q2_ro passed
4), the player's start-command queue is `qick2_player` CMDQ = 8 (the wrapper did not pass it).
The description's player `params.FIFO` = 32 is the pulse-record FIFO to the generator, which is
not a command limit; it misled. Descriptions now carry `tones[].player.start_queue` and
`readouts[].window_queue`, `qick.qick2.top.queue_limits` reads them (8 and 4 for older ones)
and `pace` gives each shot of a list the time after which it can be pushed.

Configurator fields (build T uses start queue 16 and window queue 16): `player.start_queue` (8, 16, 32) and
`readouts[].window_queue` (2..16, 32, 64, 128), both left out of the normalized configuration
at their defaults (hashes unchanged). Cost:
- windows: the record queue is a LUT RAM of 215-bit records, 16 deep whatever QD (QD <= 16),
  so 16 windows cost nothing; 64 need a 64-deep RAM, about 150 LUT more per readout (estimate
  from the RAM primitives, not synthesised). The readout bench (`slab/sim/qick2_readout/
  check_rtl.py`, `RO_QD`) is bit-exact against the model with QD 4, 16 and 64.
- starts: every slot of the player's start queue has its own time countdown, comparators and
  block word, and the head select spans them. Out-of-context synthesis of `qick2_player_axi` at
  599.04 MHz (Vivado 2024.1, synthesis only, measured): CMDQ 8: 9.10k LUT, 11.8k FF, WNS -0.003 ns
  (the build's routed players meet at 537.6 MHz); 16: 11.1k LUT, 13.4k FF, WNS +0.082 ns;
  64: 23.3k LUT, 23.4k FF, WNS -0.718 ns. So 16 costs about 2k LUT per player and keeps timing;
  64 would cost 14k LUT per player (42k for three) and misses timing by 0.7 ns: it needs a
  different queue (a sorted RAM or two levels), not a parameter. 32 is untried (about 6k LUT
  per player by the same slope). The player bench has not been run with CMDQ > 8 (the
  configurator warns).
- For most programs the conductor keeps the queues short (s3_sweep.c holds at most two of
  each); the limits matter for shots pushed from Python, which `pace` handles.

## Emulator of the image (`qick.qick2.top_emu`)

`Q2Emu(desc)` reads the same description file as the board library and runs the same
inputs: per-tone tables, readout templates, PS commands and the conductor's .hex with its
mode and parameter block. Tone players are the reference emulator (record for record equal
to the RTL); the conductor is a functional RV32IM + Zicond interpreter with the q2_cond
register map and a cycle model (used only for TIME reads; `run_aligned` puts the first MARK
where the board or the RTL put it, after which a program in the T0 style is exact); windows
follow the readout's rules; I, Q and the bit come from a measurement model (on the fridge:
the measured bits; in the bench: the readout's bit model on the logged ADC words).

## Command register slices (`conductor.cmd_slice`, 12-20)

x16-ref (16 tones, 4 readouts, conductor) failed by -0.064 ns (1079 endpoints) on
`u_ccdc/seen_reg_rep__11 -> u_player3/cw_reg[91]`: 1 LUT, 92 % route. The conductor's
command after `q2_cond_cdc` (`m_tvalid = tog_r2g != seen`) drives the merge for every target
combinationally (`c_sel = c_tvalid & c_onehot`, a 168-bit 2:1 mux per target, and the ready
OR back), and the player's input register `cw` was the first register after it, across the
device.

`[conductor] cmd_slice = true` puts a `q2_axis_skid` (W = 168) per command target between the
merge and the target (`mg_*` -> `pc_*`), each with its own reset copy `gr_k<n>`. Every output
of the slice is a register (m_tvalid, m_tdata and s_tready); m_tready reaches only registers;
full throughput (one beat per G with m_tready = 1, no bubble after a stall). A player's
s_cmd_axis_tready is constant 1, so its slice keeps only the output entry (168 + 2 FF);
a readout's keeps both. The slices are not in any pblock, so Vivado can put each one between
the crossing and its target: the long route splits in two. No max_fanout or keep hint was
added: Vivado already replicates `seen` (the `_rep` cells), and the fanout of c_tvalid into
the merge LUTs is unchanged; the change is that those LUTs now end on a free-placed register.

Latency (measured, `sim/run_core.py` on s3-bf1-chip with and without the option, every check
ok both ways): every command reaches its player exactly 1 G later (PS and conductor; 36 of 36
arrivals); a readout window 0 or 1 R later (PS words at either phase), and a conductor (G/2)
window always 1 R later, because the crossing hands the word over at a fixed R phase and the
extra G then misses an R edge. Command times keep their meaning: player time offset, DAC
latency, ro_bit_to_push and the s3_reset loop total (234 G) are unchanged; the room between
the conditional push and its start (38 G there, 42 G without generator pipeline options)
shrinks by 1. Programs use leads of 400 G and more. The description carries
`timing.cmd_slice_clocks = 1` (only with the option) and `conductor.cmd_slice`; the
emulator adds 1 G to every player arrival and to readout windows (2 G for a conductor on
G/2). run_core.py now checks both latencies against the emulator (push to arrival, push to
record). The bench's cpush -> arr is 1 G less than the emulator's push -> arrival on G/2
(7 against 8 without the slice): a probe convention, harmless while commands are on time.

Estimate: + 16 x (4 LUT, 170 FF) + 4 x (172 LUT, 339 FF) for x16-ref: 297.9k -> 298.7k LUT
(70.0 -> 70.2 %), 346.1k -> 350.2k FF (40.7 -> 41.2 %). (The estimate is below the build's
76.9 % LUT and 54.1 % FF; the same increments put the build near 77.1 % and 54.6 %.)
Unit bench `sim/run_axis_skid.sh` (random stalls on both sides, order, no loss or duplicate,
hold while stalled, s_tready never following m_tready within a clock, 2000/2000 and 500/500
beats in the full-throughput phases, reset with words inside; it fails on three mutants:
combinational ready, skid data dropped, ready not early).

## Timing practice carried over from the player build (`lab/qick2-player-build`)

- The player RTL is that branch's tip (7c2ef275), file for file: the command countdown split
  into a 16-bit low part and a high part, `rA <= 1` registered, the emitter pipeline's ends
  out of SRLs (replay 358 cases equal; routed OOC with its AXI wrapper at 599.04 MHz,
  +0.053 ns). Its tProc-time converter is built with ratio 1/1 here, two registers (no
  tProc in this design).
- Host-written tables: the player's commit is taken 4 clocks after its synchroniser, and
  the generated constraints carry its `set_bus_skew` bounds (cells filtered with
  `IS_SEQUENTIAL`). The same rule now applies to this design's own loaders: q2_ro
  (template, weight) and q2_cond (program word, PS result) take their word CDLY = 4 clocks
  after the two-flop synchroniser, so the quasi-static data (AXI-to-G/R maximum delay
  5 ns) is settled at the take even when data and toggle leave in the same cycle.
- No lookup table depends on a run-time value (no divider can appear).
- In the grafted tProc design the player's expander/dispatcher paths failed first in a
  crowded 599.04 MHz region. This design is far smaller (one chip: about 10 % of the LUTs);
  the step-1 build's worst paths decide whether the players need a pblock away from the
  DAC-clock datapath or one more pipeline stage (latency allows one: it moves T_OFF).

### Rules for G and R (from the step-3 builds)

- **One clock root, set in the XDC.** G and R (BUFGCE_DIV /1 and /2 of the DAC tile clock)
  get `CLOCK_DELAY_GROUP` and `USER_CLOCK_ROOT` in the constraints, on the buffer output
  nets. A `CLOCK_DELAY_GROUP` attribute written on the HDL nets is lost in synthesis (the
  clock utilisation report shows no group); without it Vivado rooted G and R in different
  regions and every G-R path carried 1.25 ns of skew.
- **G to R:** register to register, no logic between the clocks (time copies through two G
  registers per consumer; command words held in G until R acknowledges, under a 2-G
  multicycle that the RTL honours and the bench asserts).
- **R to G:** the G register loads only at G edges that are R edges (`g_redge`), and is
  named `*_r2g`; the constraints give every path from R into `*_r2g` registers two G
  periods. Even with one root the /1 and /2 buffers differ by about 0.4 ns, and a plain
  one-G hop from R to G needed hold detours that made it fail (-0.059 ns, 4 endpoints).
  `g_redge` itself comes from G only: a G toggle that R samples at every R edge always
  reads the same value, which reaches G through a static synchroniser (false path), so
  no per-cycle R-to-G path is left.

### Conductor clock (`conductor.clock`)

`"G/2"` (the default) runs the conductor on R (299.52 MHz at N = 39); `"G"` keeps it on G.
On G/2, `q2_cond_cdc` carries time (two G registers, then R: the conductor reads the system
time at each R edge, even values), results (G toggle and word, R registers, one R pulse)
and commands (R output register latched with a toggle, taken into `*_r2g` registers at R
edges, offered to the merge in G, acceptance toggled back). The C header gives
`Q2_COND_CLK_DIV` and `Q2_S3_TFB`; the emulator takes the clock from the description.
Measured in the step-3 bench (s3_reset.c, G cycles at the q2_core ports):

| conductor | bit at conductor | bit to push | default TFB | start - push | loop total |
|---|---|---|---|---|---|
| G | 28 | 53 | 248 | 66 | 201 |
| G/2 | 28 | 110 | 280 | 42 | 234 |

The bit-to-push time doubles because the program (RES_WAIT, ack, branch, staging six
words, PUSH) runs at half the rate. With TFB 248 the G/2 conductor left 10 G between push
and start, less than the player's notice, and the pulses started late: the default TFB is
per clock. Minimum loop (estimate: start - push down to about 32 G, the command delay plus
the player's 24-G notice): about 165 G (275 ns) on G, about 224 G (374 ns) on G/2.

### Time copies into R and reset copies (build K)

Build I showed the G-to-R time copies (`tg2` -> `t_r`, `t0`, `t_jump`, `t_c`) failing by up to
0.068 ns with -1.17 ns of G-to-R clock skew: `u_ro0` and `u_cap0` sit in X5Y2, far from the
G/R root (X2Y4), where the /1 and /2 buffers differ most. `tg2` now loads only at G edges that
are R edges (`g_redge`) and holds two G periods; the constraints give that step two G periods
(`set_multicycle_path 2 -setup -start` from `*tg2_reg*` to R). The value is one G older, so the
compensation grows by one (`q2_ro` and `q2_cond_cdc` + 5, `q2_capture` + 3): R sees the same
times as before (time-jump bench on both R phases, captures and loop unchanged).

Build I also had 43 paths from the reset synchroniser (`g_rs`) to the players' `t_now` at
-0.145 ns with 1.5 ns of route: one net reached every block. Each block now has its own
registered, dont_touch copy (`gr_sys`, `gr_cmd`, `gr_cond`, `gr_core`, `gr_p<i>`, `gr_g<i>`,
`gr_ro<k>`); every block leaves reset one G later, all together.

### Clock plan N = 35 for the first fridge image

Single builds at 599.04 MHz land within about +-0.1 ns of zero from placement alone (H -0.039,
I -0.172 with fewer failing groups in the RTL), so the first image goes to N = 35: DAC
8601.6 MS/s, ADC 2150.4 MS/s, G 537.6 MHz, R 268.8 MHz, 0.191 ns more G period
(`configs/s3-bf1-chip-n35.toml`). The RF data converter accepts it (block design validated:
PLLs on the 245.76 MHz references, DAC tiles 0-2 at 8.6016 GS/s, ADC tile 2 at 2.1504 GS/s,
output clocks 537.6 and 268.8 MHz). Every latency is in G or R cycles, so the description's
timing, the C header and the emulator are unchanged in cycles; frequencies, words and the board
tests' times follow the description's clocks. A 6.5-7.05 GHz readout band stays inside one ADC
zone (6451.2-7526.4 MHz); the configurator warns because the lower edge is 48.8 MHz away,
inside its 50 MHz guard (accepted for the first image).

### Generator pipeline options (`[generator]`)

`pipe_in`, `pipe_ph`, `pipe_out` (0 or 1) and `pipe_dsp` (0..3, one bit per multiply) are the
generator's PIPE_* build parameters (`lab/qick2-generator` 6e41b8d7), one setting for every
tone so that tones summed on one DAC stay aligned. Each adds one G cycle after the issue
stage: the DAC latency (`timing.dac_latency`, `Q2_DAC_LATENCY`) grows by `Q2_GEN_PIPE`; the
player's time offset and T_OFF do not change. The loop total, measured from the window's last
ADC word, does not change either, because `s3_reset.c` places its window at Q2_DAC_LATENCY + 16
after the readout pulse: with 3 added cycles it measured 233 G on G/2 (234 before) and 202 G on G
(201), within the 1 G of R-phase alignment. The added cycles come out of the room between the
push and the start (42 -> 38 G on G/2, 66 -> 64 G on G), and the round trip from the readout
pulse's start grows by them. The step-3 bench fails if
the DAC latency it finds differs from the description, and turns the loopback readout
template by 16 RO_F per added cycle so that the bits still follow the gains. Build H uses
pipe_in, pipe_ph and pipe_out (the groups that failed in build F: zc_f -> f1, ph2 -> th,
y -> dout) and pipe_dsp = 2 (ia1 -> DSP, still failing in build G): DAC latency 58. Measured in
steps 1-3 with these options: loop total 234 G on G/2 and 201 G on G, push-to-start room 38 and
62 G. `q2_sum` (same commit) now registers the sum straight from its last plain register and
saturates in the next clock, with the clip flag registered per lane first (its pulse one clock
later; it only feeds the sticky flag); the data latency stays PIPE + 2.

### Player bug fixed before build I (lab/qick2-player-build f8f73abc)

With several queued commands due in one cycle, the player took the queued record's block from
the lowest slot index. That is wrong when the due slots wrap from 7 to 0 or the queue is full:
the trace block and the first-fault block were wrong; started commands were not affected. Found
by the new same-time replay cases; fixed at the same logic depth (replay 362 cases). Builds up to
H (and an I with player 1d7e32a3) carry the bug; the top takes the fix at `60d61dc3`.

### Block-table writes and starts (player 75acd21b)

Since lab/qick2-player-build 0ac437b3 a start command reads its block's table word from the
command port (through the RAM's output register), so a block-table write in the cycle before an
arrival of the same block is seen one cycle earlier than before. Rule: do not write a block's
table in the cycle before (or of) its start command; tables are loaded before runs
(`Qick2Core.load_tables`, through AXI and the player's loader), never during one. The step-3
bench logs any such pair (`tblrace`, with its kind: same cycle or cycle before) and fails on it. `sim/run_tblrace_neg.py` proves the check catches both kinds: it forces writes of the started block in
the cycle of each start, then in every cycle but the start; on step 1 each run reported 4 races of its kind.

Reachability on the images (K and L, player 75acd21b; checked 2026-12-03): the player found that
the same-cycle case is a block-RAM read/write collision (undefined entry), fixed in ff94b176. Block-
table writes reach the player only through its AXI COMMIT register, which the hold does not gate;
commands are dropped at the player's input while it is held (`cv <= tvalid && !prst` in
qick2_player_axi.sv). `load_tables` / `Player.load` hold the player for the whole load and wait
for every commit's acknowledge before the release, so no library call and no board test can make
a write meet a command. Only direct register writes while the player runs (Player.mmio, load_ops
without the hold) can, with starts from Python pushes or a conductor program; the conductor cannot
write tables. Documented in `top.py`, `player_drv.load_ops` and the bring-up sheet; no rebuild.

From build M (player 9a09d900) the rule is: a block-table write in cycle w is seen by a start of
that block in cycle w or later (the written word bypasses the RAM on a same-cycle collision). The
bench keeps a shadow of each block table (every bt_we) and compares the word each start took
(`wq_r` at `cw2_v`, three cycles after the start at the port; a word with X bits counts as wrong)
with the latest entry, a write in the start's own cycle included. `sim/run_tblrace_neg.py` forces
writes of a changed word, merged with the loader's (which keeps priority): in each start's cycle
and in every other cycle, every start must read the new word; with the player's bypass forced
off, the check must report the stale reads. On step 1 (M's sources): same 4/4 read the new word,
before 4/4, nobypass 4/4 caught. A first version of these forced runs replaced the write port
from time zero, so the tables were never loaded and X compared equal to X: vacuous; fixed by the
merge and the X rule.

### Nyquist zones of declared bands

`channels[].band_MHz` and `readouts[].band_MHz` (optional, [low, high] MHz) are checked
against the converters' zone edges n fs / 2 at the chosen clock plan; an edge inside a band
or within `zone_guard_MHz` (default 50) gives a warning naming the edge and the clocks.N
values that avoid it. At N = 39 the ADC's edges are 5990.40 and 7188.48 MHz; at N = 36
(the 552.96 MHz fallback) 6635.52 MHz, which splits a 6.5-7.05 GHz readout band; N = 35
(8601.6 MS/s, G 537.6 MHz, ADC 2150.4 MS/s, zone 6451.2-7526.4) keeps such a band in one
zone but 48.8 MHz from the edge, inside the default guard, and buys about 0.19 ns.
Noted, not built.

### What the step-3 tone-row build taught (routed checkpoint, measured)

- **G and R did not share a clock root.** The `CLOCK_DELAY_GROUP` attribute written on the
  HDL nets did not survive synthesis (the clock utilisation report lists no delay group);
  Vivado rooted G at X2Y4 and R at X4Y2, which put 1.25 ns of skew on every G-R path and is
  most of why G to R failed at -0.776 ns on a 1.669 ns budget. The constraints now set
  `CLOCK_DELAY_GROUP` and `USER_CLOCK_ROOT` (X2Y4, `gen.CLOCK_ROOT`) on both buffer
  outputs.
- **Crossings are register to register.** The readout and the capture take system time
  from their own two G registers (the readout's copy carries t_now + 4, so it reads t_now
  / 2 + 1 at each R edge, exact because t_now steps by one per G while it runs; a time jump
  resets the readout as before). A multicycle on free-running time would be wrong: nothing
  holds it for two G. The readout's command word is taken in R one R clock after its
  toggle was registered in R, and is held in G until the take is acknowledged, so the
  constraints give `g_w` a 2-G multicycle that the RTL honours; the bench asserts it (a
  change while pending, or a take less than 2 G after a change, is an error). Its template
  is read in the next R clock from the taken word (the table is written and read in R: no
  exception). The window lead is 19 R clocks (was 17). The result bit and tag go to G
  through one register each before use (the one failing R-to-G endpoint, -0.095 ns, was
  the toggle compare feeding the result's enables directly).
- **Template race flag.** A template written while a window is between its push and its
  template read may use either version; the readout sets STATUS[11] (sticky, cleared with
  BADCMD) when that happens. Write templates while no window is being issued.
- **Conductor.** Its worst paths were the push target's compare through the command
  merge into the software port's FIFO read and the 168-bit enables (5 levels), and the
  pending-response flags in the data RAM's write enable. The push now writes a push
  register and an output register takes it when empty, with the target decoded one-hot
  (one more G of push latency); the software port reads its FIFO only when its outputs are
  empty (registered terms only); and the grant has no pending-state terms (one access is
  outstanding, so a request never meets one; the bench asserts it). The RISC-Q core's own
  paths (branch to PC enable, multiplier counter to PC) are left to the placement test.
- **Tone rows.** Each row was about half full (LUT 44-54 %, FF 29-36 %), no failing path
  crossed rows, and the tone-internal paths still failed at -0.41 ns (median 1.3 ns of
  route on 4-5 levels), against -0.11 ns without rows in step 1. The next build leaves
  placement to Vivado (`floorplan = "none"`) as the control.

## Steps and results

Every number is measured (simulation: `sim/run_core.py CONFIG WORKDIR`, xsim 2024.1 on the
generated q2_core; builds: Vivado 2024.1 reports) unless marked estimate.

**Step 1 (`s1-bf1ch`: DAC 00, drive + readout tone, raw capture on ADC 20).**
Simulation: tone players, summing stage and generators bit-exact against the emulator and
the generator's bit model (22/22 DAC words in the overlap and clip cases, 14 saturated
samples flagged as clip), clip flag, capture start (T0 = asked + 2 G after the R
alignment), late capture, player - system time 15 G, DAC latency T + 52 G.
Build (UID 0x92F5C318, sources at commit `ab9c423e`): wall time 10720 s (shell 284 s,
synthesis 42 min, implementation 2 h 4 min); routed G 599.04 MHz WNS -0.111 ns (848
failing endpoints), WHS +0.010 ns; R +0.414 / +0.041 ns; AXI +1.092 / +0.012 ns. **Timing
not met**; the failing paths are inside the players and generators (dispatcher payload
mux, ring adders, generator lane adders), 75-83 % routing delay, clock skew -0.005 ns:
placement spread, the same kind the grafted build met. One post-route phys_opt changed
nothing; the polish rounds were stopped (session restart) before the first finished.
Not delivered.

**Step 2 (`s2-bf1ch-cond`: + conductor).** Simulation: a 94-word C program pushes the 4
words it means (player_drv encodings), 9075/9075 DAC words equal, marks and status read
back. Not built separately (step 3 contains it).

**Step 3 (`s3-bf1-chip`: one BF1 chip: DAC 00 drive + readout, DAC 10 bias, readout with
weights and capture on ADC 20, conductor).** Simulation, all checks ok:
- readout: 19 window records equal the commands; 10 results from the FIFO equal the
  readout's bit model (I, Q, start clock, sequence, bit, late, overlap) including a late,
  an overlapping and a dropped window; first fault, sticky flags, system FLAGS bit, clear;
  result times = last word + 12 R; every R edge samples an even system time;
- closed loop (`sw/s3_reset.c`, DAC looped back to the ADC in the bench): 8 rounds, the
  bits follow the readout pulse's gain (1,0,1,1,0,0,1,0), a drive pulse exactly in the
  rounds with bit 1, 3870/3870 DAC words equal, no player late flag, conductor DONE;
- latency (G cycles at the q2_core ports): last ADC word of the window to the bit in the
  conductor 27; bit to the startAt leaving the conductor 53 (the program, then the output
  register); push to the first DAC word 121, of which the program's fixed TFB left 67 G
  of the start ahead of the push; total 201 G = 336 ns from the window's last sample to
  the conditional pulse's first (before the 2026-12-02 crossing fixes: 26, 52, 123, 71);
- time jumps landing on both G phases of R reset the readout; a window queued for the old
  time gives no result; template-race flag (STATUS[11]) set when a table write meets a
  window in flight (injected), clear after clean writes;
- emulator (`qick.qick2.top_emu`, same description file, program and templates; the
  readout's bit model on the bench's ADC words as the measurement): the 28 pushes, every
  bit and I/Q, every pulse (time, frequency, phase, gain, length) equal to the RTL. Its
  conductor cycle model puts pushes 6-17 G early; outputs do not depend on it (T0 style).

Estimate for step 3 (`q2.py estimate`, per-block measured numbers summed): 64.9k LUT
(15.3 %), 76k FF, 98.5 RAMB36, 24 URAM (30 %), 243 DSP.

Builds of step 3 (Vivado 2024.1 reports, measured):

| build | placement | wall | G WNS / failing | G->R | R->G | R | AXI | WHS (G) |
|---|---|---|---|---|---|---|---|---|
| 0x2A4FC3AF (`f406af34`) | tone rows | stopped after route, ~4.2 h | -0.422 / 9988 | -0.776 | -0.095 | +0.323 | +1.400 | 0.000 |
| 0x79F57738 (`e827cd2e`) | none | 1.74 h (synth 18 min, impl 84 min) | -0.334 / 8563 | +0.053 | -0.059 (4) | +0.432 | +2.297 | +0.008 |
| 0xBA40FB2C (`a21604bd`, conductor on G/2, R->G at R edges) | none | 1.93 h (shell 1 min, synth 11 min, impl 54 min, polish 3 rounds 47 min) | -0.192 / 2512 | +0.020 | +0.776 | +0.348 | +2.171 | +0.001 |
| 0x50FA5757 (`9dcd955f`, F + zero-latency copies) | none | stopped in polish; to post-route phys_opt 2.26 h (synth 15 min, impl 2.0 h) | -0.221 / 4020 | +0.042 | +0.683 | +0.161 | +2.072 | +0.002 |
| 0x3BDB49DA (`8ba404d6`, G + generator pipe_in/ph/out 1, pipe_dsp 2, q2_sum split, dont_touch copies) | none | 2.89 h (synth 21 min, impl 1.68 h, polish 3 rounds 47 min) | -0.039 / 136 | +0.002 | +0.790 | +0.098 | +1.169 | +0.007 |
| 0x2FCA94A9 (`b9f3419c`, H + generator fc1f652d, player 60d61dc3) | none | polish stopped; 70 min to post-route phys_opt | -0.172 / 1177 | -0.068 (10) | +0.966 | +0.199 | +1.965 | +0.002 |
| 0x98D8B8CE (`64ab1c12`, I + generator 7c94e665, player 75acd21b) | none | 2.42 h (synth 11 min, impl 56 min, polish 3 rounds 76 min) | -0.017 / 2 | +0.024 | +0.723 | +0.284 | +1.496 | +0.010 |
| 0x680BB8D2 (`c72ed50c`, J + time copies at R edges, reset copies; N = 35, G 537.6 MHz) | none | 52 min (synth 10 min, impl 38 min, no polish) | +0.101 / 0 | +0.170 | +1.013 | +0.474 | +2.351 | +0.010 |
| 0x60904698 (`88d6fe9a`, K's RTL at N = 39, place ExtraTimingOpt) | none | 1.83 h (shell 1 min, synth 11 min, impl 55 min, polish 1 round 40 min) | +0.005 / 0 | +0.061 | +1.168 | +0.405 | +3.664 | +0.009 |
| 0xC40F4E07 (`991de8d3`, L + player 9a09d900, generator f143fb40; place ExtraTimingOpt) | none | 2.32 h (shell 1 min, synth 10 min, impl 57 min, polish 3 rounds 71 min) | -0.023 / 29 | +0.003 | +1.035 | +0.346 | +3.232 | 0.000 |
| 0x9406FF9C (`6a5abdb8`, M + generator c940921d TZ_FLAG = 1, time-zero copies; floorplan pairs, ExtraTimingOpt) | pairs | 57 min (shell 1 min, synth 12 min, impl 41 min, no polish) | +0.020 / 0 | +0.140 | +0.812 | +0.231 | +1.659 | +0.007 |

The second is after post-route phys_opt (polish skipped below -0.25 ns); 68.4k LUT (16.1 %),
87.6k FF, 89.5 RAMB36, 24 URAM. G and R are rooted together (X2Y4, delay group q2_gr).
Its failing G paths are spread over every 599 MHz block, all within 0.25-0.33 ns: the
conductor's RISC-Q core (fetch word to CSR registers, branch to PC; worst -0.334), the
players (accumulator, command time from the time converter, t_now fan-out; -0.333), the
summing stage (-0.300) and the generators (phase to lane, -0.25). The four R-to-G
endpoints are single register-to-register hops routed at about 2 ns (0.4 ns of positive
skew from the /1 and /2 buffers, hold detours). Not delivered.

Polish of that routed checkpoint (measured; the recipe in the player build's notes: phys_opt
AggressiveExplore, then rounds of place -post_place_opt, phys_opt, route -tns_cleanup,
phys_opt):

| stage | WNS (ns) | TNS (ns) | failing endpoints | wall from start |
|---|---|---|---|---|
| start | -0.334 | -793.1 | 8567 | 0 |
| phys_opt | -0.334 | -793.1 | 8567 | 3 min |
| round 0 | -0.348 | -784.4 | 8535 | 33 min |
| round 1 | -0.340 | -744.4 | 8216 | 51 min |

Stopped during round 2 (coordinator's call): polish does not recover a design whose failing
paths are spread at -0.25 to -0.33 ns over every block; it trims TNS by about 6 % and moves
WNS by a few ps either way. That supports the rule of polishing only when WNS > -0.25 ns.
The fix has to be in the RTL (the zero-latency register copies, the conductor on G/2).

Build 0xBA40FB2C (build F: the conductor on R behind `q2_cond_cdc`, R-to-G registers loaded
only at R edges, otherwise as the control build; measured): 68.6k LUT, 89.2k FF, 89.5 RAMB36,
24 URAM. Before polish WNS -0.212 ns (TNS -146); polish round 0 took it to -0.192 ns, rounds 1
and 2 changed nothing; G TNS -122 ns over 2512 endpoints (control: -793 ns, 8563). The R-to-G
crossings now have +0.776 ns and the conductor has left the failing list (R +0.348 ns).
Worst slack per block, control -> F: conductor -0.334 -> none failing; players -0.333 /
-0.314 / -0.320 -> -0.190 / -0.153 / -0.192; summing stage -0.300 -> -0.103; generators about
-0.25 -> -0.116 / -0.134 / -0.125. What remains is inside the players (command-queue head
arithmetic `cq_hd`, ring to emitter, `sbase`) and the generators' output registers, the
paths the zero-latency copies (build G) address. Not delivered (timing not met).

Build 0x50FA5757 (build G: F plus generator 494ba58f and player f0244a7b, the zero-latency
register copies; measured after post-route phys_opt, polish stopped since F showed it gains
about 0.02 ns): 71.3k LUT, 90.9k FF, 88 RAMB36, 24 URAM. G WNS -0.221 ns, TNS -296 ns, 4020
failing endpoints: worse than F before polish (-0.212, -146). Worst per block: players -0.221 /
-0.221 / -0.213 (command-queue head from i1[v] and cqn_r, i1[xs] -> sbase_r, rst_d/prst ->
acc_r), summing stage -0.195 (add, saturation and clip OR in one clock), generators -0.202 /
-0.180 / -0.138 (ia1 -> DSP, y -> dout). F's ph2 -> th and zc_f -> f1 groups left the list.
Copies marked keep that survived: each player 25 of 25, each generator 302 / 301 / 300 of 302
(one last_hl copy missing in two generators, one dact_o copy in the third). qzT_r (unloaded in
this configuration) and rcl/rnl/rch/rnh (only with SR != 0) are not counted. So the copies
held, and G being no better than F is a real result. Per instance F -> G (post-route):
generator 8.22k -> 8.68k LUT (+5.5 %), 12.0k -> 12.8k FF, SRL 826 -> 952; player wrapper
8.65k -> 9.19k LUT (+6 %), 10.1k -> 10.2k FF. The generator commits between F's copy and G's
(order-2 gain ramp, modulation input, envelope-memory module) and the copies themselves added
logic on paths of the same depth. Not delivered.

Build 0x3BDB49DA (build H; measured): 75.0k LUT, 115.3k FF, 88 RAMB36, 24 URAM, 180 DSP.
Post-route phys_opt -0.054 ns (TNS -5.0); polish round 0 -0.039, rounds 1-2 no change. G TNS
-2.0 ns over 136 endpoints, every one within 0.04 ns. Worst per block: players -0.039 / -0.035 /
-0.036 (117 endpoints over some 20 small groups: rst_d -> acc_r, fmnz_r -> R[S], cq_lo -> cs_r,
hm_r -> base_r, block-RAM and LUT-RAM reads), generators -0.035 / -0.001 / -0.018 (issue
stage: n_vr -> c_g / c_w, lastc_c -> tcnt), u_sys -0.012 (1). Summing stage +0.059, R->G
+0.790, G->R +0.002, R +0.098. Every dont_touch copy survived (generators 302 + 6976 PIPE_IN
copies each, players 25 each). Per instance F -> G -> H: generator 8.2k -> 8.7k -> 10.2k LUT,
12.2k -> 12.8k -> 19.8k FF (the pipeline options); player wrapper 8.6k -> 9.1k -> 8.9k LUT.
Not delivered (timing not met; also carries the player's queued-record bug, f8f73abc).

Build I (0x2FCA94A9; measured after post-route phys_opt, polish stopped): G -0.172 ns, TNS -52,
1177 failing, mostly players spread over X2..X5 (pr.endp -> busy_r, g_rs -> t_now, t_now ->
tA_r) and the generator issue stage; G->R time copies -0.068 ns with -1.17 ns of G-to-R skew in
X5Y2. Its RTL had fewer failing groups than H's, so the step from -0.039 to -0.172 is placement.

Build J (0x98D8B8CE; measured): 76.8k LUT, 118.6k FF, 88 RAMB36, 24 URAM. Post-route -0.020 ns;
polish rounds -0.015, -0.051, -0.017, and the build kept the last (now fixed: it keeps the
best). G WNS -0.017 ns, TNS -0.019 ns, 2 failing endpoints, both in u_player2 (didx_r -> p_1_out
-0.017, cd_r -> condC_r -0.002); every other block positive: players +0.009 / +0.033, generators
+0.044 / +0.023 / +0.011, readout +0.064, summing +0.081. G->R +0.024, R->G +0.723, R +0.284,
WHS +0.010. Copies: generators 13 n_vr, 5 act_c / lastc_c, all PIPE_IN copies; players 25.
Per instance: generator 10.5k LUT, 20.9k FF; player wrapper 9.1k LUT, 11.1k FF. Not delivered
(timing not met by 0.017 ns).

Build 0x680BB8D2 (build K, N = 35: G 537.6 MHz, R 268.8 MHz, DAC 8601.6 MS/s, ADC 2150.4 MS/s;
measured): timing met. G WNS +0.101 ns, R +0.474, G->R +0.170, R->G +1.013, AXI +2.351, WHS
+0.010 ns; every net routed. 76.1k LUT (17.9 %), 117.6k FF, 88 RAMB36, 24 URAM. Worst G paths in
the players (+0.101 / +0.106 / +0.116) and generator 2 (+0.145). CDC report identical to build
J's (quasi-static AXI crossings); 4 input ports without input delay, as in every build.
Delivered: `build/qick2_s3_bf1_chip_n35_2026-12-03_K-0x680BB8D2/` in the main checkout (bit,
hwh, description, header, constraints, reports, SHA256SUMS). Not yet run on a board.
Redelivered with `q2.py deliver` (same bit and hwh) so that build.json carries the `files` and
`sha256` entries and the directory has `s2_test.hex` and `s3_reset.hex`; all five board tests
pass in `--dry-run` against it. Bring-up sheet: `slab/notes/qick2-k-bringup.md`.

**Placer directives on one netlist (J's synthesized design, N = 39, measured).** Three new
implementation runs of J's synth_1 with J's other settings, each followed by the polish that
keeps its best round. The spread is the measurement: the same netlist, different placements.

| place directive | place + route | G after route (WNS / TNS / failing) | G final | R | G->R | R->G | AXI | WHS | limiting blocks (final) |
|---|---|---|---|---|---|---|---|---|---|
| EarlyBlockPlacement (build J) | 56 min | -0.020 | -0.017 / -0.019 / 2 | +0.284 | +0.024 | +0.723 | +1.496 | +0.010 | u_player2 |
| ExtraTimingOpt | 45 min | -0.066 / -0.306 / 16 | +0.006 / 0 / 0 (polish round 0, 26 min) | +0.343 | +0.040 | +0.857 | +0.410 | +0.009 | u_gen1 +0.006, u_gen2 +0.008, players +0.018 |
| AltSpreadLogic_high | 62 min | +0.002 / 0 / 0 | +0.002 (no polish) | +0.367 | +0.002 | +0.760 | +1.953 | +0.006 | u_player1 +0.002, u_player0 +0.007, u_gen1 +0.009 |
| ExtraNetDelay_high | 55 min | -0.013 / -0.103 / 14 | +0.006 / 0 / 0 (polish round 0, 24 min) | +0.118 | +0.026 | +0.569 | +1.057 | +0.007 | u_gen0 +0.006, players +0.007-0.008 |

Final G WNS spans -0.017 to +0.006 ns (0.023 ns); after route -0.066 to +0.002 ns (0.068 ns).
Three of four placements meet at 599.04 MHz, none by more than 6 ps: the design sits at the
edge, and which block limits moves with the placement (players, generator DSP chains). The
polish closed both negative runs in its first round. Build L (K's RTL at N = 39) uses
ExtraTimingOpt: tied with ExtraNetDelay_high on G, better on R and G->R, shorter run.

Build 0x60904698 (build L, N = 39: G 599.04 MHz, R 299.52 MHz, DAC 9584.64 MS/s, ADC 2396.16 MS/s;
measured): timing met in every group. After route G -0.010 ns (TNS -0.064); polish round 0 to
G +0.005 ns, WHS +0.009 ns, pulse width +0.003 ns; R +0.405, G->R +0.061, R->G +1.168, AXI +3.664;
every net routed. 76.8k LUT (18.1 %), 117.9k FF, 88 RAMB36, 24 URAM, 180 DSP. Worst paths per
block: u_player0 +0.005 (Slen_r -> D_succ_r), u_player2 +0.016, u_player1 +0.021, u_gen1 +0.024,
u_gen0 +0.026, u_gen2 +0.030. CDC report identical to K's. The margin is 5 ps, inside the
measured placement spread: the image meets timing as built; another run of the same sources could
miss. Delivered: `build/qick2_s3_bf1_chip_599MHz_2026-12-03_L-0x60904698/` (q2.py deliver; the
five board tests pass in `--dry-run` against it). Not yet run on a board.

Build 0xC40F4E07 (build M: L's configuration with player 9a09d900 and generator f143fb40, N = 39,
ExtraTimingOpt; measured): **timing not met; not delivered.** After route G -0.097 ns (TNS -6.34);
polish rounds -0.043, -0.075, -0.023 (the best, round 2, kept): G WNS -0.023 ns, TNS -0.246, 29
failing endpoints, WHS 0.000 ns (met, no margin); R +0.346, G->R +0.003, R->G +1.035, AXI +3.232;
every net routed. 77.3k LUT, 119.6k FF. Failing endpoints by block (100 worst paths): u_player2 17
(-0.022), u_player1 7 (-0.023), u_player0 3 (-0.013), u_gen1 1 (-0.005), u_gen0 1 (-0.003);
generator 2 +0.003. Against L: the generators' DSP chain (L's u_gen +0.024..+0.030) is no longer
among the worst paths; the players went from +0.005..+0.021 to -0.013..-0.023. Several failing
player paths end in the logic 9a09d900 added: bmemC -> wq_r / wst through the same-cycle bypass
mux (-0.005, -0.004), bwy2 -> wst (-0.009), bmem -> SlenD_r (-0.013), i2.bwd -> tad_r (-0.013);
the rest are the players' usual groups (bF_r self-loop -0.023, pmem -> ep.r.inc -0.022,
hl_r -> c_cmd_r -0.018, cq_room_r -> hdB_r/hdT_r) and system time -> generator tz_tog (-0.005).
OOC margins (+0.085 player, +0.205 generator) did not carry into the full design at this placement.

**Light floorplan "pairs" on build L's netlist (experiment, measured).** L's synthesized design,
ExtraTimingOpt, one loose pblock per player + generator pair (two clock-region rows X0..X3 each:
tone 0 X0Y4:X3Y5 at the clock root and DAC 00, tone 1 X0Y2:X3Y3, tone 2 X0Y6:X3Y7 by DAC 10),
readout + capture in X4Y2:X5Y3 (ADC 20) and the summing stage in X4Y4:X5Y5; nothing else
constrained. The pair blocks are filled 25-32 % (LUT), 7 % (DSP: a generator is 51 DSP48E2), 25-50 %
(UltraRAM). Result after route, no polish needed: G +0.029 ns (L: -0.010 after route, +0.005 final),
TNS 0, WHS +0.010; R +0.380 (L +0.405), G->R +0.086 (+0.061), R->G +0.800 (+1.168), AXI +0.438
(+3.664), AXI->G +3.257, G->AXI +1.140. Worst per block (3000 worst paths): players +0.044 / +0.065 /
+0.049 (L +0.005 / +0.021 / +0.016), generators +0.042 / +0.029 / +0.051 (L +0.026 / +0.024 /
+0.030), readout +0.089, capture +0.143. The 100 worst paths: 98 inside generator DSP chains (2.4 %
wire), 2 fabric paths (74.5 % wire); L: 86 DSP-chain (1.8 % wire), 14 fabric (69.7 %, worst +0.005);
M: 100 fabric (74.8 %). So keeping each pair together removed the fabric (wire-dominated) paths from
the top 100 and moved the limit into the generators' DSP chains, which generator f143fb40 regroups.
Gain on G +0.024 ns against L (+0.039 after route): below the 0.05 ns bar, so not yet a configurator
choice. Run time 41 min place and route. (An earlier estimate here that one row X0..X3, 360 DSP,
cannot hold a generator was wrong: the generator is 51 DSP48E2; the 459 counted DSP sub-primitives.)

Build 0x9406FF9C (build N: M's player 9a09d900, generator c940921d with the time-zero flag
copies, floorplan pairs, ExtraTimingOpt; N = 39; measured): **timing met in every group, no polish
needed.** G WNS +0.020 ns, TNS 0, WHS +0.007 ns, pulse width +0.003 ns; R +0.231, G->R +0.140,
R->G +0.812, AXI +1.659, AXI->G +3.103, AXI->R +2.833, G->AXI +1.115, R->AXI +2.931; every net
routed. 77.3k LUT, 118.5k FF, 88 RAMB36, 24 URAM. Worst per block (100 worst paths): u_gen2 +0.020,
u_player0 +0.023, u_player1 +0.025, u_player2 +0.025, u_gen1 +0.044, u_gen0 +0.045. Against M (same
player, no floorplan, generator f143fb40): G -0.023 -> +0.020 (+0.043), the players -0.013..-0.023 ->
+0.023..+0.025, the generators' time-zero paths gone. Against L (+0.005): +0.015. Wire share of the 100
worst paths 56.8 % (49 fabric paths at 68.5 %, 51 DSP-chain paths at 45.7 %; M: 100 fabric at
74.8 %). Delivered: `build/qick2_s3_bf1_chip_599MHz_2026-12-03_N-0x9406FF9C/` (q2.py deliver; the five
board tests pass in `--dry-run`). Not yet run on a board.

The configurator now has this as `floorplan = "pairs"` (q2cfg/gen.py `pairs_plan`), derived rather
than written for this configuration: bands of two clock-region rows across X0..X3 (board.CR_ROWS,
PAIR_COLS), each tone's pair in the free band nearest its DAC tile's row (board.dac_row; ties toward
the clock-root row), UltraRAM tones only in bands with UltraRAM (board.URAM_ROWS); readouts and
captures in X4..X5 at the ADC tiles' rows, summing stages in X4..X5 at the DAC tiles' rows (at least
two rows, widened toward the root). For s3-bf1-chip it gives the experiment's regions (plus the bias
channel's summing stage u_sum1 in pb_sum, unconstrained in the experiment). Up to 4 pairs, 3 with
UltraRAM envelopes; a configuration that does not fit stops `generate`.

Build 0xD8126444 (build Q: image N's sources at 6a5abdb8 and configuration, N = 39, pairs,
ExtraTimingOpt, generator c940921d, with one change: the player files of lab/qick2-player-build
19756a78, PIPE 12, all defaults; measured): **timing met, not delivered** (the bar was N's margin).
G WNS +0.007 ns, WHS +0.007; R +0.291, G->R +0.050, R->G +0.739, AXI +1.985, AXI->G +1.332,
AXI->R +2.994, G->AXI +1.169, R->AXI +2.815; every net routed. 77.5k LUT, 120.7k FF, 88 RAMB36, 24
URAM. Worst per block (100 worst paths): u_player2 +0.007 (cd_r -> bmem address, 2 levels),
u_ccdc +0.011, u_sys +0.012, u_player0 +0.015, u_ro0 +0.015, u_sum0 +0.025, u_player1 +0.026,
u_gen1 +0.032. Of build 14's failing endpoints only the wrapper's ncmd is among the 100 worst
(+0.015); tad_r, bF_r / bFa_r, fs_q and wlm_r are not (N had ncmd +0.033 and tad_r +0.038 there;
O had bF_r +0.008 and tad_r +0.013). Against N +0.020 / O +0.004 / build 14 -0.032: +0.007. One
run; the differences between N, O and Q (0.016 ns) are within what placement alone moves, so Q
shows the player changes close build 14's groups but not that they raise the margin. N stays
the 599.04 MHz image.

Build 0x25C3FD4D (build P, configuration s3-bf1-chip-n35-avg: image K's channels at N = 35 with
an averager on ro0 (AW 15, UltraRAM) and cap0 as q2_rawcap (32768 words); commit a0a81f79, player
file at 6a5abdb8 (image N's 9a09d900) through `generate --src-at`, generator c940921d, every source
other than q2_ro / q2_capture / q2_avg / q2_rawcap byte-identical to N's; floorplan pairs,
ExtraTimingOpt; measured): **timing met in every group, delivered.** G WNS +0.043 ns (K +0.101),
WHS +0.010; R +0.184 (K +0.474), G->R +0.111 (+0.170), R->G +1.126 (+1.013), AXI +1.713 (+2.351),
AXI->G +3.057 (+2.881), AXI->R +1.677 (+2.927), G->AXI +0.956 (+0.581), R->AXI +3.247 (+3.071);
every net routed. Worst per block, G (100 worst paths): u_gen0 +0.043, u_player2 +0.047, u_player1
+0.052, u_ccdc +0.078, u_player0 +0.090 (K: players +0.101..+0.116, u_gen2 +0.145). New blocks
(get_timing_paths per block): u_avg0 +0.184 (R, sh_r -> vQ2 set pin: the R group's worst path),
u_cap0 +0.403 from (R, into the UltraRAM cascade), +0.270 to (G time copy); u_ro0 +0.127, u_cond
+0.727. Resources 78.8k LUT (K 76.1k), 122.5k FF (117.6k), 81 RAMB36 (88: q2_capture's block RAM
went to UltraRAM), 56 URAM (24), 184 DSP (180). CDC: all 683 crossings that touch u_avg0 or u_cap0
are under the max-delay (or false-path) rules; two CDC-10 in u_avg0 (STATUS bits 0 and 1 formed
by a gate before the AXI synchroniser), fixed in the source after P (registered in R; q2_avg bench
3 configurations pass) and handled in the library (two clear reads). Delivered:
`build/qick2_s3_bf1_chip_n35_2026-12-04_P-0x25C3FD4D/` (q2.py deliver, with s3_avg.hex); the six
board tests pass in `--dry-run`. Not yet run on a board.

Build 0xE7EE7309 (build R, configuration s3-bf1-chip-n35-mtbl6: one BF1 chip, the six readout
tones in a band-limited block on DAC 00 beside the drive tone, six full-band readouts and the raw
capture on ADC 20, bias on DAC 10, conductor on G/2; commit 1a71b9f9, latency equalised: drive and
bias generators EXTRA_LAT 47, DAC latency 105; floorplan none, ExtraTimingOpt; measured): **timing
met in every group, delivered.** 71 min (synthesis 13 min). G WNS +0.008 ns after route
(post-route phys_opt from -0.017; no polish round needed), WHS +0.008; R +0.275, G->R +0.082,
R->G +1.120, AXI +1.093, AXI->G +3.102, AXI->R +2.757, G->AXI +0.890, R->AXI +2.866; every net
routed. Worst per block, G (100 worst paths): u_player1 (the block's player) +0.008 (51 of the
100), u_player0 +0.048, u_player2 +0.056, u_gen1 (q2_mtbl) +0.066 (16), u_ro4 +0.082, u_ro2
+0.085, u_gen0 +0.089, u_gen2 +0.094. Floorplan: none. The pairs plan would put the six readouts
(30.5k LUT, 138 DSP) in the four side-column clock regions beside ADC 20 and give the block one
two-row band. Build K met at N = 35 with no floorplan (+0.101).
Resources: 115.3k LUT (27.1 %), 165.1k FF, 165.5 RAMB36 tiles, 16 URAM, 505 DSP, against the
estimate of 107.0k LUT, 133.3k FF, 181.5 tiles, 16 URAM and 568 DSP:
- block 20.5k LUT, 32.1k FF, 24 + 18 RAMB, 261 DSP (estimate 20.1k / 30.8k / 33 tiles / 261);
- generators 11.0k LUT each (estimate 7.2k + 0.5k delay; build P's were 10.4k, and the 47-deep
  delay is the +0.55k);
- players 9.25-9.30k each (estimate 9.44k);
- readouts 5.08k each (estimate 5.65k), 23 DSP each as estimated;
- outside q2_core (shell) 8.1k (estimate 6.0k), AXI split, command port, system and conductor
  crossing 3.8k (estimate 0.6k).
The estimate's generator row is the stale one (its source predates build P); with P's generator
it would be 113.5k. CDC: one CDC-10 in u_cmd (o_valid -> ov_s), as in P. Delivered:
`build/qick2_s3_bf1_chip_n35_mtbl6_2026-12-05_R-0xE7EE7309/`. Board tests pass in `--dry-run`
(q2t00-q2t04; q2t05 skips: no averager), q2t04 also with six readout frequencies (1800-2300 MHz).
They needed changes for a multi-tone readout tone: the tone tests write the block's tone set 0
(`q2_harness.pulse_freq_word`), and q2t04 fits the readout pulse to the block's 512-word
envelope (952 ns at N = 35; it was 2000 ns). Not yet run on a board.

Build 0x056793B0 (build S, the same configuration with the player lead, commit d22275f4: the
block's player T_OFF 67, its generator TZ_LOAD 752, every EXTRA_LAT 0, DAC latency 58,
Q2_S3_TFB 280; floorplan none; measured): **timing met in every group, delivered.** 72 min. G
WNS +0.036 ns, WHS +0.008; R +0.272, G->R +0.057, R->G +1.122, AXI +1.588, AXI->G +2.957,
AXI->R +2.209, G->AXI +1.028, R->AXI +3.140. 114.2k LUT (26.8 %), 164.2k FF, 16 URAM, 505 DSP:
the drive and bias generators 10.45k LUT each (R: 11.0k; the 47-deep delay is gone, as the
estimate expected), the block 20.5k, players 9.21-9.28k, readouts 5.07-5.09k. Core bench before
the build: DAC latency 58 in every case, loop 234 G; mutants of T_OFF (66, 68, 20), TZ_LOAD
(736, 753, 0) and the drive generator's EXTRA_LAT (1) all fail it. Delivered:
`build/qick2_s3_bf1_chip_n35_mtbl6_2026-12-05_S-0x056793B0/`; board tests pass in `--dry-run`
(q2t00-q2t04, q2t04 with three readout frequencies; q2t05, q2t06 skip: no averager).

### Time zero at the generators (generator option TZ_FLAG, c940921d)

Build M's two generator failures were the shared 48-bit "time is zero" compare of t_now inside each
generator (u_sys t_now -> tz_tog, 4 levels, 1.13 ns of wire). q2_sys now keeps NZ registered,
dont_touch copies of t_now == 0 (`t_zero`), one per generator, updated on the same edge as t_now
from the cause rather than a compare of the next value: 1 after reset and a time zero, unchanged
while t_now holds (hold, before the first R-aligned step), and on a step 1 only when t_now wraps
from all ones (2^48 G cycles, about 5.4 days at 599.04 MHz). Each generator takes its copy with
TZ_FLAG = 1 (only when the generator source has the option). Simulation (measured): unit bench
`sim/run_q2sys_tz.sh`, 1281 G cycles through reset, 4 time-zero requests and 2 wraps, every copy
equal to t_now == 0; a mutant without the wrap term fails it (2 cycles). Bench steps 1-3 in both
conductor modes, time jumps on both G phases of R included: probe output (DAC words, generator
time-zero edges 4 / 4 / 4 / 21 / 21) byte-identical to the same sources without the flag, and 0
cycles where a generator's flag differs from t_now == 0.

### Player PIPE (`player.pipe`, player c657644e)

The player's PIPE (12, or 13: one more emitter stage after the pulse RAM, for M's pmem -> ep.r.inc
paths) changes no time the outside sees: DAC latency, the player time offset and T_OFF stay. It
changes the model's Cfg.pipe (a record emitted at t is in the dispatcher's FIFO from t + pipe), so
which programs raise late / underrun flags. The configurator field sets it (defparam on the player
inside qick2_player_axi, whose ports and parameters do not carry PIPE), the description carries
timing.player_pipe, and the emulator builds each player model with it. At 12 nothing changes
(configuration hash and generated sources identical; the description gains player_pipe = 12).
Simulation of c657644e at PIPE 12 (measured): steps 1-3 in both conductor modes pass, probe output
(DAC words, time-zero edges) byte-identical to the same sources with player 9a09d900; forced
table-write runs: same 4/4 and before 4/4 read the new word, nobypass 4/4 caught. At PIPE 13 (`[player]
pipe = 13`, defparam): step 3 passes, every player reports PIPE 13 in xsim, and the probe output is
identical to PIPE 12 except the configuration-hash register read (the configuration differs).
