# QICK II images K, L, N and P: board bring-up sheet

Image: `build/qick2_s3_bf1_chip_n35_2026-12-03_K-0x680BB8D2/` (written by
`firmware/qick2/q2.py deliver`), configuration `firmware/qick2/configs/s3-bf1-chip-n35.toml`,
source commit `c72ed50c` on `lab/qick2-top`. The step-3 image: DAC 00 carries a drive tone and a
readout tone, DAC 10 the bias line, ADC 20 the readout and a raw capture, the conductor
(RISC-Q, on the R clock) closes the loop. Timing met in Vivado 2024.1 (G WNS +0.101 ns, WHS
+0.010 ns). Not yet run on a board. The board tests are in `slab/board-tests/qick2/` (README
there: cabling, safety limits, arguments).

## What the image should report

| Item | Expected |
|---|---|
| UID (USR_ACCESS, `fw_uid_gpio`, system register) | `0x680BB8D2` |
| configuration hash (system register) | `0x835E8402` |
| system ID | `0x51325450` |
| clock plan | N = 35: reference 245.76 MHz, DAC 8601.6 MS/s, ADC 2150.4 MS/s |
| G (system time, players, generators) | 537.6 MHz: the time counter advances 537.6 M per second |
| R (readout, capture, conductor) | 268.8 MHz |
| converter PLLs | every tile locked |
| DAC latency | a DAC word for player time T leaves the fabric at T + 58 G |
| feedback loop | 234 G (435 ns) from the window's last ADC word to the drive pulse's first DAC word, at the program's default feedback time (simulation) |

Frequencies are not in this sheet: they are arguments of the scripts. Every frequency word,
grid and time follows the description's clocks, so the same scripts work at N = 35.

## Order

0. On the board: install `lab/qick2-top` (`pip install -e .`), copy the image directory, run as
   root from `slab/board-tests/qick2/`. Each script checks the sha256 of the .bit, .hwh and
   conductor programs against `build.json` before loading, and stops (ABORT) if the UID or the
   configuration hash read from the fabric differs.
1. `q2t00_identify.py --image DIR` (no output driven, no cabling). Pass: system ID, UID and
   configuration hash as above; every converter PLL locked; the system time rate within 0.2 %
   of 537.6 MHz (two reads 0.5 s apart on the host clock); the RF board cards the configuration
   expects; the raw capture starts within 4 G cycles of its time and returns ADC data that is not
   constant. Stop here if any check fails.
2. `q2t01_tone.py --image DIR --freq F` (DAC 00 through the fridge to ADC 20). Pass: the tone at
   its ADC alias (+/- 2 MHz at 2150.4 MS/s) at least 10 dB above the median floor; clip flag clear.
   Measures the delay from start time to onset: keep it (it sets `--woff-ns` for q2t04).
3. `q2t02_overlap.py --image DIR --freq1 F1 --freq2 F2`. Pass: both tones at least 10 dB above the
   floor while playing together; clip flag clear; tone 1's peak drops by at least 10 dB when only
   tone 2 plays.
4. `q2t03_conductor.py --image DIR --freq1 F1 --freq2 F2 --result 1`, then `--result 0`. Pass:
   program read back; DONE; two marks; four commands pushed; the tone the result chose plays after
   the result (>= 10 dB) and the other does not (>= 20 dB below it).
5. `q2t04_feedback.py --image DIR --freq-r FR --freq-q FQ` without `--thr` first (observe mode:
   I and Q of every window, no drive pulse), choose a threshold, then again with `--thr T`. Pass:
   conductor DONE; a result for every round; no late, overlapping or dropped window; system flags
   clear; no player late, overlap or lost-command flag; exactly one drive start per bit 1; the
   image's emulator, fed the measured bits, pushes the same number of words. The default feedback
   time is the window end + 198 G (368 ns at 537.6 MHz); `--tfb-ns` overrides it.

The scripts enforce the cold-sample limits (amplitude <= 0.05 of full scale, RF Out attenuation
att1 + att2 >= 30 dB, RF In attenuation >= 10 dB) and on exit hold every player and set the RF Out
attenuators to maximum.

## Known limitation (K and L): table writes during a run

In the player of both images (lab/qick2-player-build 75acd21b), a block-table write in the same
clock cycle as a start command for that block is a block-RAM read/write collision: the start
reads an undefined entry. The library cannot reach it: `load_tables` holds the player for the
whole load, commands arriving while it is held are dropped, and each write is acknowledged
before the release; the board tests load every table before their run. A user reaches it only
by writing the player's registers directly (`Player.mmio`, or `load_ops` without the hold) while
the player runs and starts arrive for that block, from Python pushes or from a conductor
program. The conductor itself cannot write tables (it only pushes command words). So: load
tables only with `load_tables`, before the run; a load during a run also stops that tone and
drops the conductor's pushes to it. Fixed in the player for later images (ff94b176).

## If a step fails, send back

- the script's result files (`board-test-results/<script>_<image>_<time>.json` and `.npz`) and its
  console output;
- for q2t00: the system registers it printed (it records them), and `dmesg | tail -50` if the
  load itself failed;
- for q2t01..q2t04: the arguments used (frequencies, attenuations, filters) and which cables were
  connected;
- `pip show qick` (version and location) and `git -C <clone> rev-parse HEAD` on the board.

A failure in q2t00 (UID, hash, PLLs, time rate) means the image or the clock setup is wrong and
nothing after it is meaningful. A missing tone in q2t01 with q2t00 passing points at cabling,
attenuation or the alias frequency first.

## Image L (the same sheet at 599.04 MHz)

`build/qick2_s3_bf1_chip_599MHz_2026-12-03_L-0x60904698/`: K's sources at N = 39 (commit
`88d6fe9a`, configuration `s3-bf1-chip.toml` with `place_directive = "ExtraTimingOpt"`). Same order,
scripts and pass criteria; the values that differ:

| Item | Expected |
|---|---|
| UID | `0x60904698` |
| configuration hash | `0x3B5CE3CF` |
| clock plan | N = 39: DAC 9584.64 MS/s, ADC 2396.16 MS/s |
| G / R | 599.04 MHz / 299.52 MHz (time rate within 0.2 % of 599.04 MHz) |
| q2t01 alias | at 2396.16 MS/s |
| q2t04 default feedback | window end + 198 G = 330 ns |

Timing margin 5 ps (G WNS +0.005 ns): met as built, with less margin than K (+0.101 ns at
537.6 MHz). Run K first; if K passes and L fails where K passed, report both.

## Image N (599.04 MHz, player with the same-cycle bypass)

`build/qick2_s3_bf1_chip_599MHz_2026-12-03_N-0x9406FF9C/`: commit `6a5abdb8` (player 9a09d900,
generator c940921d, floorplan pairs). Same order, scripts and pass criteria as L. UID `0x9406FF9C`,
configuration hash `0xA3158809`; clocks as L (G 599.04 MHz, DAC 9584.64 MS/s, ADC 2396.16 MS/s).
Timing margin +0.020 ns (G). The known limitation of K and L does not apply: in this player a
block-table write is seen by a start in the same cycle or later.

## Image P (537.6 MHz, on-chip averager and UltraRAM raw burst)

`build/qick2_s3_bf1_chip_n35_2026-12-04_P-0x25C3FD4D/`: commit `a0a81f79` on `lab/qick2-top`
(player file at 6a5abdb8 = image N's player 9a09d900, generator c940921d, floorplan pairs),
configuration `firmware/qick2/configs/s3-bf1-chip-n35-avg.toml`. Image K's channels and clocks
(N = 35: G 537.6 MHz, R 268.8 MHz, DAC 8601.6 MS/s, ADC 2150.4 MS/s) plus an averager `avg0`
(q2_avg, AW 15, UltraRAM, region 192) on ro0's trace, and the raw capture `cap0` as `q2_rawcap`
(32768 words in UltraRAM, read in pages of 4096). Timing met in Vivado 2024.1 (G WNS +0.043 ns,
WHS +0.010 ns). UID `0x25C3FD4D`, configuration hash `0xC4C9F9F9` (q2t00 reads both from the
fabric; the board reported exactly these on 2026-12-05).

First board run (2026-12-05, BF1 box): q2t00 .. q2t05 ran; every failure was in the scripts or
the host library, none in the fabric. Fixed on `lab/qick2-top` since (`slab/board-tests/qick2/README.md`):
the DAC_AVTT GPIO chip is found by its label (it was a fixed `/dev/gpiochip2`, absent on that
board's kernel) and checked before the bitstream loads; leads are sized from the measured
register-access cost and a start time already past is an ERROR; the DAC Nyquist zone is an
argument (`--zone`, default from the frequency); the ADC step attenuator is an argument
(`--dsa-db`) and goes to 27 dB, with the RF In amplifiers off, on exit; tones are detected
coherently over the whole pulse train against the noise measured before the start
(q2t03 now takes `--pulses`). Fabric facts the logs confirm: the capture's T0 is one G cycle
after an even start time (the RTL rule), the emulator's push counts equal the board's in
q2t04, q2t05's per-row |mean| grows linearly with the amplitude at a constant phase.

Calibration from that run: the start-to-onset delay q2t01 measures (now a coherent fit) is the
fabric's DAC latency (58 G = 108 ns, simulated and unchanged) plus the converters, cables and
fridge; with only the fridge path in the logs the converter part cannot be separated, so no
emulator constant was changed. The readout lead (Q2_RO_LEAD_G 38) and the feedback time
(Q2_S3_TFB) showed no late window or late start in q2t04. Still needed from a DAC-to-ADC
loopback on the box (a short cable, or the RFDC's internal loopback): the converter latency
(DAC and ADC pipelines and their FIFOs), which sets where a window must open after its pulse
(`--woff-ns`) and the true feedback round trip.

`build/qick2_s3_bf1_chip_n35_2026-12-04_P-0x25C3FD4D-sweep/` is the same image (bit, hwh,
description and the three programs byte for byte; `build.json` `from_delivery`) plus
`s3_sweep.hex` for q2t06 (step 6 below).

Same order and pass criteria as K (q2t00 .. q2t04; q2t00 also checks the averager's and the
raw capture's INFO), then:

5. `q2t05_avg.py --image DIR --freq-r FR` (default 8 rows from 0.005 to 0.02 of full scale, 32
   repetitions, round robin). Pass: conductor DONE; every row has exactly `--reps` windows;
   averager counters accepted = rows x reps, late / beyond rows / off 0; no SAT / LEN / ABORT
   flag; the result FIFO holds only the 2 x reps feedback results; system flags clear; the
   emulator's per-row counts equal. Look at: `|mean| per row` should grow linearly with the
   amplitude (it does in simulation, 1 : 2 : 3 : 4 for gains 6000 .. 24000), and `mean_I`,
   `mean_Q` (stored per row and bin) show the readout pulse's envelope across the window.
   On a late or "off" count: the shot period (`--period-us`) is too short for the program,
   or the averager was not configured (STATUS bit 0).
6. `q2t06_sweep.py --image DIR-sweep --freq-q FQ --freq-r FR --exp E` with E = `rspec`, `qspec`,
   `rabi`, `rabilen`, `t1`, `ramsey` (`--detune`) or `roamp`; rows from `--start --stop --steps`,
   drive shape from `--sigma-ns --flat-ns` (the arguments of the measurement side's q2x_exp.py).
   Pass: conductor DONE and its last MARK = rows x shots x reps; every row has shots x reps
   windows; averager counters and flags as step 5; neither player late nor with a lost command;
   the emulator's per-row counts equal. Compare the signal (principal axis) with q2x_exp.py on the
   same qubit: the same curve, at one shot per `--period-us` instead of about 100 shots/s.

Things that differ from K for software already written: a feedback window that is not the
last of its round must carry `TAG_BIT` (0x4000) in its tag (`q2_window(..., Q2_TAG_BIT | k)`);
a tag with bits 15 and 14 both 0 is an averaged window and no longer writes the result word.
`s3_reset.c` uses 0x8000 | ... and is unaffected.

Known in this image: q2_avg's STATUS bits 0 and 1 cross into the AXI clock from a gate, not a
register (Vivado CDC-10; fixed in the source after P). Effect: a STATUS read during a clear's
hand-over could see "clearing" low for one read. `avg_configure` and `avg_clear` poll the bit
and then read counters; a false early "done" would show as non-zero counts right after a clear.
The library (`avg_clear`) takes "done" only from two reads in a row.

## Image R (537.6 MHz, six-tone band-limited readout block)

`build/qick2_s3_bf1_chip_n35_mtbl6_2026-12-05_R-0xE7EE7309/`: commit `1a71b9f9` on
`lab/qick2-top`, configuration `firmware/qick2/configs/s3-bf1-chip-n35-mtbl6.toml`, no floorplan.
Image K's channels and clocks with the readout tone a six-tone band-limited block (q2_mtbl,
16 sets) and six readouts on ADC 20. Timing met in Vivado 2024.1 (G WNS +0.008 ns, WHS
+0.008 ns). No averager (q2t05 and q2t06 SKIP). Here the other generators wait for the block
(EXTRA_LAT 47: DAC latency 105 G, against 58 without a block); image S instead starts the
block's player 47 G earlier and keeps the DAC latency at 58 (`slab/notes/qick2-top.md`,
"Player lead"). Same order and pass criteria as K, with the
readout tone written to set 0 of the block's tone table (`pulse_freq_word`: tone 0 at the
frequency, gain 1/6 each).

## Image S (image R with the player lead)

`build/qick2_s3_bf1_chip_n35_mtbl6_2026-12-05_S-0x056793B0/`: commit `d22275f4`, the same
configuration as R. The readout block's player runs 47 G ahead (`Q2_LEAD_Q0_READOUT` 47 in
q2_build.h) and nothing else is delayed: DAC latency 58 G as in K and P, feedback time
Q2_S3_TFB 280. Timing met (G WNS +0.036 ns, WHS +0.008 ns). Same order and pass criteria as R.
For a program written by hand: a startAt for the readout block must reach it 47 G earlier than
one for another tone (its late flag says when it did not); the same T still gives the same DAC
time on every tone.

## Image T (image S with averagers on six readouts and deeper queues)

`build/qick2_s3_bf1_chip_n35_mtbl6_avg_2026-12-05_T-0x262F026E/`, configuration
`s3-bf1-chip-n35-mtbl6-avg.toml`: image S plus an averager on each of readouts 0..5 (aw 14,
UltraRAM), the raw capture (q2_rawcap, 32768 words), a start queue of 16 per player and a window
queue of 16 per readout. Timing met: G (RFDAC0_CLK) WNS +0.007 ns, R +0.063 ns, AXI +0.322 ns;
WHS +0.010 ns. Resources: 133.5k LUT (31 %), 192k FF, 199 BRAM tiles, 529 DSP, **UltraRAM 80 of 80**
(envelopes 16, raw capture 16, averagers 6 x 8). Delivered with the conductor programs
(s2_test, s3_reset, s3_avg, s3_sweep).

- Order and pass criteria as P for q2t00 .. q2t06 (all pass as dry runs on this image).
- The readout tone is the band-limited block, whose envelope memory is 512 words (0.95 us at
  N = 35). q2t05 and q2t06 shorten a longer readout pulse to that and move the window inside
  it, and say so in the result (`fit_readout`, defaults: window 674 ns from 238 ns). Give
  `--dur-r-ns` / `--read-us`, `--woff-ns`, `--window-ns` within 0.95 us to avoid the note.
- Sixteen starts can wait in a player and sixteen windows in a readout without loss (bench
  checked); with 8 / 4 (P, S) a deeper burst sets the lost-command or dropped flag.
- No DAC output options in T (q2t07 parts options, raw, dc are skipped); they are in build U2.
- The 0.95 us limit goes in U2: the readout block's envelope at 4096 words (7.6 us). The block
  keeps lanes 5 and 13 of each word only (two 32-bit block RAMs, `q2_mtbl_top` em5 / em13), so
  4096 words cost 8 RAMB36 against about 1 at 512 words, and no UltraRAM (the configurator had
  counted it as UltraRAM like a full-band generator's envelope, which made it look impossible
  next to the averagers). The block's bench is bit-exact at N = 12 (`MTBL_N=12 check_mtbl.py`,
  t6s16).

