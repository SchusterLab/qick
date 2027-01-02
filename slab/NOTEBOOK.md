# Notebook

Running log for the lab fork. Newest entry first. Record dead ends as well as
results, and say where each number came from.

## 2027-01-01: the experiments library on hardware

Branch `lab/qick2-api`. First runs of `qick.qick2.experiments` on boards, through labdev (`Labdev` runner; about 3 s beyond the play time per run).
BF5 (image bf5-trig, bitstream unchanged): every template, a condition, and trains of 1 and 2 modes. BFG1 (x16-slim): readout levels, Rabi, T1, Ramsey.
Calibrations agree with those made by the board tests the day before.

Found by using it: a 502 from the central server lost a run (now waited out); a setup calibrated on a board could not be simulated (the simulator now has its
own readout calibration); rabi on the e-f transition needed the pi pulses around it (`before=`, `after=`); `reset_check` started the next shot 5 us after the
last, so "g" was whatever the readout left; a notebook showed no picture when no average arrived during the run. The board server sends a run's output while it
runs (`run_live`), which is what the preview needs.

## 2026-12-23 (evening): full 16-channel image with the slim channel meets timing

Branch `lab/qick2-slim-player`, `firmware/qick2/configs/x16-slim.toml`, UID 0x7CCFACAA, source
6b178e776. Local Vivado 2024.1, 8 threads, 3 h 50 min. Note: `slab/notes/qick2-slim-player.md`.

- WNS +0.000, WHS +0.010 ns, bus skew +0.797 ns worst; LUT 190,188 (44.7 %), FF 410,103, RAMB36
  414.5, URAM 72, DSP 1,168. x16-ref: -0.167 ns, 77.0 % LUT (built with 2026.2).
- No setup margin: -0.013 ns after routing, closed by the post-route optimisation. Worst path:
  player 5, horizon compare.
- `[player] slim` added to the configurator: player offset 6 (was 15), DAC latency 45 (was 54).
- `run_core.py` read three numbers from the default timing table instead of the build's: fixed. Its
  start time is now later with many tones (16 tones did not finish loading in time), and its
  block-table check allows for the slim player's later read.
- Not on a board.

## 2026-12-23: tone player and generator with half the LUTs (`SLIM`)

Branch `lab/qick2-slim-player`. Note: `slab/notes/qick2-slim-player.md`. All measured numbers are
out of context, 1.860 ns, Vivado 2024.1.

- Routed, per channel: 17,477 LUT (player 8568, generator 8909) to 9,636 (4914, 4722). WNS player
  +0.067 to +0.178 ns, generator +0.226 to +0.372 ns. +16 DSP per channel.
- Largest savings: 48-bit countdowns replaced by compares against registered times; the sine
  table's correction in one DSP per lane; no wait for ramp products with CHIRP = 0 (P_OUT 15 to 6);
  short shift registers kept as flip-flops.
- The x16 reference's failing path (aF_r to rAhz_r): +0.108 to +0.806 ns.
- 16 channels of the one-image plan: 382k LUT to about 257k (60 %, est). DSP becomes the fullest
  resource, 75 % (est).
- Faults found on the way: a start over 0.12 s late on arrival could have waited instead of starting (found while adding the
  side-by-side bench, fixed); its first fix read the times just before time 0 as very late
  (202 of 358 replays failed, fixed); a signed compare lost its sign through a concatenation (fixed).
- Dead end: `gen_check.py` no longer elaborates (generator ports changed earlier); `integ_check.py`
  used instead.
- Configurator option and full image: see the entry above.

## 2026-12-20: step 4 (BF1 box) on the AWS Vivado engine; per-player bus-skew bounds

Branch `lab/qick2-top`. First QICK II builds off the lab build machine, Vivado 2026.2 on the
lab's AWS engine (one build per instance, about 2 h each, run in parallel). Configurations in
`firmware/qick2/configs/s4*-bf1-box.toml`.

- s4a (U2 + drive and readout tones on DAC 01 and 02, full-band readouts on ADC 22 and 21; the six
  chip-1 averagers moved to block RAM, aw 12, to free UltraRAM; estimate 48 % LUT, 80 % URAM):
  WNS -0.012 ns, WHS +0.009 (measured). Failing paths in a tone player (u_player5).
- s4b (s4a + six drive tones on DAC 00 as a full-band multi-tone block; estimate 61 % LUT):
  WNS -0.127 ns.
- s4a variants: place ExtraNetDelay_high: implementation failed; AltSpreadLogic_high: -0.080 ns;
  player PIPE 13 (s4ap): WNS +0.015, WHS +0.007 ns, met.
- s4ap's bus-skew report: -0.930 ns on the player wrapper's AXI-to-G bound. The violating pair
  compared player 2's crossing with player 0's: one `set_bus_skew` pattern matched every
  u_playerN, so Vivado took them as one bus. The bound is meant within one wrapper. Earlier
  images (3 players) happened to meet it. Fixed in q2cfg/gen.py: one pair of bounds per player.
  Not delivered; s4ap rebuilt with the fix.
- Scaling estimate (configurator, not built): all 16 DACs x (drive + readout) + 16 readouts:
  150 % LUT and 109 % block RAM with 512-word envelopes; with 4096-word envelopes only 10 full-band
  tones fit the 80 UltraRAMs. Each full-band tone is ~20 k LUT (generator 10.5 k + player 9.1 k).

## 2026-12-06: image U2 on BF1 -- causes of the two faults, script and library fixes (no build)

Build U2 met timing (RFDAC0_CLK WNS +0.015 / WHS +0.007 ns, rclk +0.029, AXI +0.540; crossings
+1.017 and +0.027) and was delivered; the measurement project ran it on BF1 (q2t00..q2t05 and
q2t08 pass once patched; dither 8 removes the floor here too). Two faults and four script problems:

1. q2t06 sweep with the band-limited readout block: no readout signal. Cause: library/script.
   A multi-tone block takes its frequencies from tone sets; a pulse's frequency word only selects
   the set (word mod sets). q2t06 passed the matched generator word of the readout frequency, so
   the pulse selected an arbitrary set the script never wrote (zero gain): every counter right,
   I and Q noise. q2t05 worked because the harness's `pulse_freq_word` writes set 0. The core
   bench missed it: its sweep case used the bench's own pre-written set and checked counts and
   bit equality with the model, never that the readout carried signal. Fixed: `Sweep.readout_words`
   and `readout_freq_rows` (one set per row for rspec, at most `sets` rows); the bench's sweep case
   silences set 0 and lets the library write it through the vectors, and checks the median
   demodulated trace magnitude (about 2.5e6 when the tone plays, threshold 5e5). A negative run
   with the old behaviour fails the check.
2. Windows dropped "after the first dac_options call". Cause: q2t07's held row. `board.ahead()`
   already returns a system time; `held()` added `q2.time()` to it, so its 200 windows were
   scheduled at about twice the current system time. They sat at the head of the readout's
   window queue until then, and every averaged window pushed behind them was dropped (ro0 set)
   -- the first option rows, which followed the held row. The partial third row is the moment
   system time reached the held windows. Not the options path. The raw-capture part had the same
   bug. Fixed; the held row now checks that every window returned; the fake window raises on any
   window or capture time more than 2 s ahead (and starts its time at 5 s, so a doubled time shows
   in a dry run; the old script fails the dry-run test).
3. RF In switch-on: `Q2Board.rf_in_settle` after `enable_rf`, once per port: short captures every
   0.25 s until the rms changes by < 3 % twice (at least 1 s), limit `--rf-settle-s` (6 s, a note
   if not settled; a fixed wait without a capture on that ADC).
4. Defaults: amplitude 0.04 (limit 0.05 kept), pulses to fill the capture (at most 96, 11.4 us);
   a note with the amplitude or pulses that would reach 9 standard errors when a tone is weak.
5. q2t08: the amplitude limit through `board.gain_word` (so `--unsafe-limits` applies); `--freq`
   up to fs (second zone directly); tolerance 6 x the per-pulse phase noise from the measured SNR
   (sigma / (sqrt(2 Nw) |z|)), plus a check that the tolerance is below half the slip step and that
   no pulse is nearer the slip step than 0.
6. q2t05: the measured arrays saved (`*_measured.npz`) before the emulator comparison, which runs
   in a forked process with `--emu-timeout-s` (60 s; 0 skips). The emulator steps the conductor's
   busy-wait loops instruction by instruction, so long periods take minutes; it is not made faster.

## 2026-12-05 (evening): build U missed timing; U2 restructured and queued; long readout envelope; start-slip check

Branch `lab/qick2-top`. Notes: `slab/notes/qick2-dac-floor.md` section 6, `slab/notes/qick2-k-bringup.md`
(image T), `slab/board-tests/qick2/README.md`.

- Build U (T plus the DAC output options) missed timing: G WNS -0.070 ns over 120 endpoints after
  the implementation run, -0.007 ns over 22 after the polish rounds. The failing endpoints, all
  listed from the checkpoints: 78 in the sum stages' round14 output stage, 23 in q2_dacopt
  (ramp step, dither add), 16 in players (their known near-critical paths), 3 other.
- Fixed structurally, bit-exact and with the same DAC latency: round14 as a bit operation (q's
  odd bit cleared on a tie, saturation compares on the sum itself); the dither term registered a
  clock ahead; the ramp's next values registered every clock. The last one needs two clocks per
  ramp step: the shortest ramp step is now 2 G (HALF 0 and 1 play as 2), the only behaviour
  change. Bench 39 segments bit-exact; mutants rerun (two survived the first rerun, round14's
  -32764 edge and the two-clock minimum; segments added for both, then killed).
- The readout block's envelope (band-limited block) at 4096 words: 8 RAMB36, no UltraRAM. The
  configurator counted it as UltraRAM like a full-band envelope; now `board.tone_env_cost`.
  Block bench bit-exact at N = 12. In U2 (readout pulses up to 7.6 us).
- U2 queued behind the two stock-firmware builds (the job waits for every lock job queued
  before it), with the options' out-of-context check first under the same lock.
- `q2t08_startslip.py`: the B29 start-slip check (carrier inside the envelope, single-shot phase
  of every pulse over many starts, 1 to 4 pulses per shot). Dry run passes; with `--dry-slip` (a
  modelled B29 slip) it fails as it should. QICK II has no asynchronous FIFO between a timed
  command and a pulse's start (details in the script's docstring).

## 2026-12-05: QICK II build T (averagers on six readouts, deeper queues); DAC output options, small-gain floor script

Branch `lab/qick2-top`. Notes: `slab/notes/qick2-dac-floor.md`, `slab/notes/qick2-top.md`.
The stock-firmware side of the floor campaign is on `lab/dac-zero-crossing` (another agent).

- Build T (`configs/s3-bf1-chip-n35-mtbl6-avg.toml`): image S plus an averager on readouts 0..5
  (aw 14, UltraRAM), the raw capture kept, start queue 16 per player, window queue 16 per readout.
  Met timing (G WNS +0.007 ns, WHS +0.010 ns), UltraRAM 80 of 80, 133.5k LUT; delivered as
  `qick2_s3_bf1_chip_n35_mtbl6_avg_2026-12-05_T-0x262F026E`. q2t00 .. q2t07 pass as dry runs on it
  after q2t05/q2t06 learned to fit the readout pulse into the band-limited block's 0.95 us
  envelope memory (`q2_harness.fit_readout`).
- Start queue 16 checked by the player replay bench with a deep-queue case (`--deep 8,12,16`):
  passes at CMDQ 16; at CMDQ 8 the 12- and 16-start cases lose commands, as they should.
- Core bench (`run_core.py`): the readout case now queues QD + 1 windows (the window queue of
  the configuration, was a fixed 4) and reads every result; the sweep check took off the player lead twice (a record's
  time is already the startAt time), which failed only on images with a band-limited block.
- DAC output options (`q2_dacopt.sv`, `q2_sum.sv` OPT; configuration `channels[].output_options`):
  offset, dither, raw codes, round14. Bench `slab/sim/qick2_dacopt/check.py` RESULT ok, 13 of 13
  mutants killed. First version of round14 rounded ties away from zero; that biases a tone's
  amplitude by +0.66 codes, so it is ties to even now.
- Sign-symmetry audit of the QICK II datapath from the bit models (`symmetry.py`): every stage
  odd-symmetric except exact ties (DC below 1e-3 LSB); gain 0 and envelope 0 give exactly 0. The
  only sizeable asymmetry is a 14-bit converter dropping the two low bits (-1.5 codes DC), which
  is 50 times too small for the reported floor.
- `qick.qick2.rfdc_dac` (decoder mode, settings read-out) and board script `q2t07_floor.py`
  (dry runs on P-sweep and on generated U pass).
- Build U (T plus output options on both channels): core bench passes (options off: words
  bit-exact); queued under the lock as UID 0x2D766A84 (commit b539a5f1). Estimate: 126.9k LUT,
  UltraRAM 80 of 80, options +7.7k LUT.

## 2026-12-05: QICK II image P on the board; script fixes, sweep program, player lead, image R

Branch `lab/qick2-top`. Notes: `slab/notes/qick2-k-bringup.md` (image P, image R),
`slab/board-tests/qick2/README.md`, `slab/notes/qick2-top.md` ("Player lead").

- Image P ran q2t00 .. q2t05 on the BF1 box (the measurement side). The board reported UID
  0x25C3FD4D and configuration hash 0xC4C9F9F9, as delivered. Every failure was in the scripts
  or the library:
  - the DAC_AVTT GPIO path `/dev/gpiochip2` is upstream code; on that board's kernel the
    expander (label `0-0020`) is `gpiochip1`. Now found by label and checked before the
    bitstream loads (candidate for `UPSTREAM-LOG.md`);
  - one register write costs about 90 us there and a table load about 19 ms, so starts armed
    37-220 us ahead had passed: the harness now measures the access cost at start-up and sizes
    leads from it, and a passed start or capture time is an ERROR (`LateError`);
  - zone-2 operation (a readout band above fs/2 = 4300.8 MHz) needed an override: `--zone`
    now, default from the frequency; the frequency words already worked in any zone;
  - the 12-pulse spectral test integrated 1.43 us of tone in a 15.2 us capture and failed on
    SNR (128 pulses passed): tones are now detected coherently over the train against the noise
    before the start (q2t03 too, which had reported FAIL with its logic passing).
  Re-analysed with the new detector, the board's q2t01 captures pass for 12 pulses as well as
  128, and q2t02's "tone 2 only" capture shows tone 1 below the threshold (absent).
- Nothing in the logs shows the fabric differing from simulation: capture T0 is one G after
  the start (the RTL rule); q2t04's push counts equal the emulator's; q2t05's per-row |mean|
  is linear in the amplitude at a constant phase. The converter and cable part of the
  start-to-onset delay cannot be separated from the fabric's 58 G without a DAC-to-ADC loopback
  on the box (a cable, or the RFDC's internal one); no emulator constant was changed.
- `s3_sweep.c` + `qick.qick2.sweep` + `q2t06_sweep`: per shot a drive pulse (gain, length or
  delay from the row), the readout, an averaged window with the row; rows x shots x reps round
  robin, every number from the parameter block. Emulator tests per kind; a mutant without the
  slot-write wait gives every shot the last gain and fails them. Delivered for P as
  `build/qick2_s3_bf1_chip_n35_2026-12-04_P-0x25C3FD4D-sweep/` (`q2.py deliver --add-programs`;
  the bitstream, .hwh and the other programs byte for byte).
- Second board run (the measurement side, image P, shots timed from Python): resonator and qubit
  spectroscopy, Rabi, T1 and Ramsey on a qubit agree with the stock firmware on the same qubit;
  no fabric fault. What it found:
  - a fifth pending window is dropped and a ninth pending start lost: the RTL's QD = 4 (readout
    record queue) and CMDQ = 8 (player start queue), not the description's player FIFO 32 (the
    pulse-record FIFO). Descriptions now state both (`start_queue`, `window_queue`);
    `queue_limits` and `pace` in `qick.qick2.top`; configurator fields `player.start_queue` and
    `readouts[].window_queue` prepared (not built). The readout bench passes bit-exact with
    QD = 4, 16 and 64 (the queue's LUT RAM now sized from QD above 16);
  - the readout phase drifted between sweep points until the readout word was derived from the
    generator word: `matched_words` / `ro_word_for` (readout word = 4 x generator word on the
    integer plan, exact in any zone), used by the scripts and the sweep wrapper; a test checks
    the pair is phase-stationary and that separate rounding drifts;
  - `compile_pulses` documents every field's unit: phase is a 32-bit turn fraction (from the
    generator's bit model; their Ramsey confirmed it);
  - `s3_sweep.c` and `q2t06_sweep` now cover their experiments (spectroscopy of both tones, Rabi,
    T1, Ramsey with the phase-advanced second pulse through a start-offset slot), with their
    argument names, at one shot per period instead of about 100 shots/s.
- Player lead: a block with latency starts its player earlier instead of delaying every other
  generator; DAC latency 58 G with the band-limited block (was 105). Core bench (mtbl6): ok.
- Image R (`s3-bf1-chip-n35-mtbl6`, the equalised scheme, no floorplan) met timing: G WNS
  +0.008 ns, 115.3k LUT against the estimate's 107.0k (generators 11.0k each against the
  estimate's 7.2k; shell and glue 11.9k against 6.6k).
- Image S (R's configuration with the player lead, commit d22275f4) met timing: G WNS +0.036 ns,
  DAC latency 58, 114.2k LUT (the drive and bias generators lost R's 47-deep delay: 10.45k
  each). Delivered `build/qick2_s3_bf1_chip_n35_mtbl6_2026-12-05_S-0x056793B0/`; board tests
  pass in `--dry-run`. Before the build, mutants of the lead (T_OFF 66, 68, 20; TZ_LOAD 736,
  753, 0; drive EXTRA_LAT 1) all fail the core bench.
- Start-queue cost (out-of-context synthesis of the player at 599 MHz): CMDQ 8 9.1k LUT,
  16 11.1k (+2k, WNS +0.08 ns), 64 23.3k (+14k, WNS -0.72 ns). 16 is cheap; 64 needs a different
  queue design, so the configurator accepts 8, 16 and 32. 16 windows per readout cost nothing
  (the record RAM is 16 deep already).
- Core bench, case "sweep" (s3_sweep.c in the RTL): shots, averaged rows, MARK and the DAC words
  equal the emulation. It found two things the Python emulators did not:
  - the generators play whole G clocks (axis_sg_b built with SR = 0): a 40-sample pulse plays 48.
    The sweep wrapper and q2t06 now take lengths in whole clocks; compile_pulses says so;
  - at a period of 800 G every shot was late in the RTL although the emulator's conductor model
    kept up: the minimum shot period is now 2000 G (3.7 us) in `qick.qick2.sweep`
    (MIN_PERIOD_G); with it the whole core bench passes (RESULT ok). Qubit experiments use periods of hundreds of us, so this costs nothing there.

## 2026-12-05: QICK II band-limited multi-tone block `q2_mtbl`, result word to 32 readouts (IDEAS A29)

Branch `lab/qick2-top`. Notes: `slab/notes/qick2-top.md`, sections "Band-limited multi-tone
block", "Channelised readout" and "Result word beyond 16 readouts".

- Band-limited block: the tones of a set made at complex baseband, 2 samples per G clock
  (1075.2 MS/s at N = 35), summed, times the envelope (lanes 5 and 13), interpolated by 8 in
  three half-band stages (55/19/15 taps, 18-bit coefficients: ripple +0.0026/−0.0009 dB within
  ±430 MHz, image rejection 78.7 dB), and mixed by one generator core at the set's centre
  frequency (min + max of the tones with gain != 0, halved). It has the same player interface,
  tone-set table and library calls as `q2_mtone`. Tone k's phase at the grid samples is
  f_k (t + m) + table phase + word phase, as for a standalone generator.
- Bit-exact model and xsim bench: 3 configurations, 24 210 clocks, 0 differences. Mutants: 36,
  35 caught, 1 expected survivor. Core bench `s1-bf1ch-mtbl`: every DAC word equal to the
  emulator's records through the model, DAC latency 101 = description.
- Against the full-rate block (both models, the same words and time): six tones over 600 MHz
  differ by −76 to −85 dBc per tone, ≤ 0.0013 dB, ≤ 0.0024°. The passband holds −70.7 dBc at
  430 MHz. The largest spur is −79 to −84 dBc (full-rate: −90). Edges ring for about 8 ns.
- On the way:
  - the core's envelope read-ahead is PD + 2 + EA = 16 + PIPE_IN + PIPE_PH clocks after its
    event, not EA. Found with the bench: event delays 1-8 clocks shorter than first written
    all passed, 9 shorter read stale words. The mutant "one clock early" now fails;
  - synthesis showed −0.265 ns on the half-band rounding after the adder tree, so it now has
    its own stage (+3 clocks);
  - the routed run showed −0.197 ns on the outsel-1 envelope choice feeding the DSP directly,
    so the envelope product now has registered operands and M and P stages (+2 clocks);
  - with the half-band adder trees in DSP slices, DSP-to-DSP paths missed by up to 0.087 ns
    (6 tones; 0.009 ns with 3), at 15.5k LUT and 433 DSP. The trees in the fabric meet
    timing for about 4.5k more LUT.
- Latency 2·LK + 43 − PIPE_IN − PIPE_PH G clocks before the core: 47 for 6 tones with the
  step-3 options (87 ns). The configurator equalises: every generator path gets EXTRA_LAT =
  largest − own. The DAC latency grows by 47, and so does s3_reset.c's feedback time
  (`Q2_S3_TFB` now includes the multi-tone latency; without it the conditional drive started
  10 cycles before its push in the one-chip bench).
- OOC, routed, 6 tones, 16 sets, N = 9, step-3 options, 1.860 ns: WNS +0.175 ns, WHS +0.020 ns;
  20.0k LUT, 30.8k FF, 33 block-RAM tiles, 261 DSP. The full-rate block is 58.5k LUT, 56
  tiles, 312 DSP. Per tone 0.57k LUT and 7 DSP (9.6k and 52 full-rate).
- Channelised readout (6 tones on one ADC, shared front end): design and cost only. At a 600
  MHz span the decimation can only be 2, so each tone still makes 16 real products per R clock
  (4 complex in place of 8 real). The shared mix and decimator add about 130 DSP. Estimate:
  about 30k LUT (the same as 6 × q2_ro) and about 100 more DSP. Not built.
- Result word: `q2_cond` RW = 32 when there are more than 16 readouts (RES_HI at 0x10,
  `q2_result_hi()`), limit 32. Unit bench RW = 32 and 16 RESULT ok. run_core s3 and s3cg
  RESULT ok (files unchanged for 16 or fewer readouts). Shared-ADC warning test added. The
  configurator mutation check now kills both the shared-ADC and the floorplan warnings (18
  older survivors remain, the same as before).
- Estimates (measured block numbers, latency equalisation counted): 1 chip 107k LUT
  (25.2 %, was 146.5k); 3 chips 304k (71.6 %, was 423k), about 323k (76 %) with build P's
  generator numbers.
- One-chip configuration with the new block prepared, not built:
  `configs/s3-bf1-chip-n35-mtbl6.toml`: hash 0x05ACFF6B, DAC latency 105. Core bench 56
  checks, RESULT ok, loop 280 G (234 without the block). The full-rate one-chip bench was
  rerun after the TFB change: 56 checks, RESULT ok.

## 2026-12-04: QICK II multi-tone block `q2_mtone` (IDEAS A29); player 19756a78 in lab/qick2-top

Branch `lab/qick2-top`. Notes: `slab/notes/qick2-top.md`, section "Multi-tone block".

- Player lab/qick2-player-build 19756a78 (RTL) copied in. run_core s1, s2, s2cg, s3, s3cg, avg pass
  (16, 21, 21, 53, 53, 65 checks); table-race negatives as expected; slab/tests pass.
- Multi-tone block: one player's wave words play N_T tones (2..16), each with frequency, phase and
  gain from a table of NS sets (the pulse's frequency word picks the set), sharing start, length,
  envelope and output mode. Tone k is bit for bit `axis_sg_b_v1` at EXTRA_LAT = 4 (block bench:
  four configurations, 89 499 tone-clocks, 0 differences against reference generators and the
  model; 21 mutants, 19 caught, 2 expected survivors).
- First version took 2 clocks (table read, product and saturation in one clock) and missed
  1.860 ns by 0.94 ns out of context. With the product in three DSP stages (D_MT = 4) the routed
  OOC run (6 tones, 16 sets, N = 9) gives WNS +0.141 ns, WHS +0.019 ns; 58.5k LUT, 110k FF, 56
  block-RAM tiles, 312 DSP (9.6k LUT per tone, 1.2k fixed). Images with a block give every other
  generator EXTRA_LAT = 4; the DAC latency grows by 4 (core bench: 58 at the default pipeline).
- Core bench with a block (`configs/s1-bf1ch-mt.toml`): every DAC word equal to the emulator's
  records with each tone substituted, both cases, clip flag as expected. On the way: the word's
  phase is frame + pulse phase (the generator adds f t), the emulator record's phase includes
  f tAbs; the substitution has to use the former.
- Several full-band readouts on one ADC allowed (each its own `q2_ro`: 5.1k LUT, 23 DSP in build
  P). One chip with 6 readout tones and 6 readouts estimates at 34.5 % LUT; three chips at 99.4 %
  (about 100 % with build P's generator numbers): they do not fit as configured. Options listed in
  the notes (held-level bias, DDC readouts, band-limited readout tones). 18 readouts also exceed
  the conductor's 16-bit result word.
- Prepared, not built: `configs/s3-bf1-chip-n35-mt6.toml` (DAC latency 62, hash 0xD06B72E1). Its
  generated core passes the full core bench (56 checks: DAC words of the 7 summed tones, readout,
  conductor, feedback loop at 234 G, time jumps).

## 2026-12-04: QICK II image P (averager and UltraRAM raw burst) delivered; build Q (player 19756a78 at 599.04 MHz) met but not delivered

Branch `lab/qick2-top` (merged `lab/qick2-avgcap`). Notes: `slab/notes/qick2-top.md` (averaging
section, builds P and Q), bring-up `slab/notes/qick2-k-bringup.md` (image P).

- Two bugs in lab code, fixed. `q2_capture` started one R clock late: it now compares START - 2,
  T0 = START (even) or START + 1 (odd); a run with the old file fails both capture checks (+2 G).
  The result collector wrote every window's bit into the conductor's word: averaged windows
  (tag[15:14] = 00) now leave it alone; with the old collector (`Q2_RESMASK_NEG=1`) the
  averaging case's result words are 0, 0, 0 instead of 2, 2, 2. Behaviour change: a non-final
  feedback window needs `Q2_TAG_BIT` (0x4000).
- Simulation, xsim of the generated core (measured): averaging configuration 65 checks ok; s3,
  s3cg 53 each; s2, s2cg 21; s1 16. The averaging case: readout trace equal to ro_model (273
  samples), EVD 22 measured on the real readout (ev_dec to first trace sample, late and overlap),
  averager counters, 4 headers and 32 entries equal to avg_model bit for bit, rows' mean |I|
  1 : 2.00 : 3.00 : 4.00 for gains 6000 .. 24000, RMODE FIFO, the emulator.
- Found on the way: `q2_slot` is seen by every iteration the player enters afterwards, so a
  conductor queuing several shots ahead gives them all the last gain (rows 1..3 of the first
  run were empty). `s3_avg.c` writes a shot's gain only after the previous shot's start.
- Build P (0x25C3FD4D, N = 35): G +0.043 ns (K +0.101), R +0.184 (q2_avg is its worst path),
  every group met; 78.8k LUT, 56 URAM. Delivered; six board tests pass in --dry-run. Vivado
  CDC flagged two gated STATUS bits in q2_avg (CDC-10); fixed in the source after P.
- Build Q (0xD8126444, N's sources and configuration, player 19756a78): G +0.007 ns, every group
  met, build 14's player endpoints gone from the 100 worst but the wrapper's ncmd (+0.015). Below
  N's +0.020, so not delivered; N stays the 599.04 MHz image. One run each.
- AW 15 rather than 16 for the averager: 16 would need 72 of the 80 UltraRAM, all in one column.

## 2026-12-04: QICK II stage 1 built: averager `q2_avg` and URAM raw burst `q2_rawcap` (branch `lab/qick2-avgcap`, IDEAS A31)

Stage 1 of `slab/notes/qick2-avgcap.md` (section 8.3) as two standalone blocks, with
models, xsim benches, mutants and out-of-context implementation. Not yet in an image, not
on a board. Interface for the top and the library: the note's section 12.

- `firmware/qick2/hdl/q2_avg.sv`: sums the readout's trace by (row p = tag[14:0], bin) into
  I, Q, I^2+Q^2 (saturating 40/40/64 bit), per-row count and sequence number. Matches
  `avg_model.py` bit for bit in three bench configurations (measured).
- `firmware/qick2/hdl/q2_rawcap.sv`: `q2_capture` with its memory in R-clock UltraRAM, a
  PAGE register and R-side host reads; same ports and registers. Matches `raw_model.py`.
- Mutants: 19 of 19 (q2_avg), 10 of 10 (q2_rawcap). The two q2_avg survivors of the first
  run were bench gaps (P never reached saturation in the narrow widths; an X log crashed
  the compare instead of failing it), fixed.
- Out of context at 299.52 MHz on the xczu49dr (measured): q2_avg AW = 16: WNS +0.370 ns,
  2229 LUT, 3312 FF, 4 DSP, 32 URAM, 7.5 block-RAM tiles. q2_rawcap AW = 15: WNS +0.886 ns,
  231 LUT, 858 FF, 16 URAM.
- Found: `q2_capture` (lab/qick2-top) starts one R clock late. Its compare sees the time two
  G clocks late, so T0 = START + 2 or + 3 rather than the first R clock at or after START.
  Its T0 register is right. `q2_rawcap` compares with START - 2. Lab code; not upstream.
- Found: the raw burst in URAM is not a parameter change of `q2_capture`. UltraRAM has
  one clock, and the 64 KB data region holds only 4096 words.
- Found: Vivado synthesis rejects a `string`-typed parameter passed to xpm's
  `MEMORY_PRIMITIVE` (Synth 8-281 inside xpm_memory.sv), though xsim accepts it; pass the
  number (1, 2, 3).

## 2026-12-03: QICK II capture for whole experiments at full duty (branch `lab/qick2-avgcap`, IDEAS A31)

Dave: today's capture is short and cannot stream, so the duty cycle is poor; he wants a
whole experiment, with per-parameter and round-robin averaging, at full duty without
software reloads (example: single-photon emission in time versus a parameter). Later inputs:
reduction before the network is fine; about 1 s of raw is enough; readout needs at most
about 100 MS/s; keep a full-rate burst for scope-like use; add a streaming-analysis mode (an
averaged power spectrum); check against SMuRF-style readout. Design note only:
`slab/notes/qick2-avgcap.md`. Nothing built, simulated or run on a board.

- Four paths on one front end per ADC: raw burst; decimated complex stream (CIC order 5 /8
  then 96-tap FIR /3: 89.6 MS/s at N = 35, 99.84 at N = 39; 76 dB alias rejection in the
  floating-point model `slab/sim/qick2_avgcap/decim_filter.py`); accumulation into a
  (parameter, bin) table; an analysis stage feeding the same table.
- Board fact corrected: the ZCU216 PL DDR4 as the stock preset builds it is 32-bit,
  MT40A1G8WE-075E, 2666 MT/s, AXI 256 bit (read from the `.hwh` of the 2026-11-26 lab tProc
  build; its timing summary shows the 333.27 MHz user clock), so 10.67 GB/s peak, not the
  19-21 GB/s assumed in `readout-limits.md` section 6. 4 GiB addressed.
- Sizes (`sizing.py`): example 1 (2 us, 11.16 ns bins, 1000 points) is a 3.6 MB table, so
  DDR4, merge traffic at most 1.44 GB/s; at 100 points it fits 10 URAM. 1 s of raw is 4.30 /
  4.79 GB, so 4 GiB holds 1.0 / 0.90 s; 1 s of the decimated stream is 358-399 MB.
- The readout's per-clock boxcar gives only about -16 dB alias rejection whatever FIR
  follows (model); fine as a cheap first source, not as the final front end.
- Item 3 (sweeps): linear sweeps of frequency, amplitude and delay are expressible today in
  player tables (slots stepped by three loop levels). Windows still need one conductor push
  per shot. There is no parameter field and no averager.
- Proposed first step for the one-chip image: an on-chip averager on the readout's trace
  output, with p in the tag and late windows skipped, plus a URAM raw burst. 1-3 DSP,
  16-32 URAM (est).

## 2026-12-03 QICK II top: build N met at 599.04 MHz, delivered

Build N (UID 0x9406FF9C; player 9a09d900, generator c940921d with time-zero flag copies, floorplan pairs, ExtraTimingOpt): G +0.020 ns after route with no polish, every group at or above 0 (R +0.231, G->R +0.140, R->G +0.812, AXI +1.659, WHS +0.007). 57 min. +0.043 against M (same player), +0.015 against L. Delivered with q2.py deliver; board tests pass in dry-run. Build O (player c657644e) queued behind it.

## 2026-12-03 QICK II top: player c657644e, player.pipe field; build N queued

Build N (UID 0x9406FF9C, 6a5abdb8: player 9a09d900, generator c940921d TZ_FLAG = 1, floorplan pairs, ExtraTimingOpt) queued. Player c657644e: steps 1-3 both modes pass, byte-identical to 9a09d900, forced runs as expected. `player.pipe` field added (12/13; description and emulator follow). The build after N uses c657644e at PIPE 12.

## 2026-12-03 QICK II top: time-zero flag copies, floorplan choice pairs

Generator c940921d (TZ_FLAG) with q2_sys's registered t_now == 0 copies, one per generator: unit bench (reset, time zeros, two wraps) passes and catches a wrap mutant; steps 1-3 in both modes byte-identical to the sources without the flag, time-zero edges included, flag never differs from t_now == 0. `floorplan = "pairs"` added to the configurator, regions derived from the device layout, converter tiles and clock root. Next 599.04 MHz build waits for the player commit.

## 2026-12-03 QICK II top: pairs floorplan on L's netlist

One loose pblock per player + generator pair (two rows X0..X3), readout/capture and sum next to the root: G +0.029 ns after route without polish (L +0.005 final). Players gain about +0.04 ns each; the 100 worst paths are now generator DSP-chain paths (2.4 % wire) instead of fabric paths. +0.024 ns: below the 0.05 ns bar for a configurator choice.

## 2026-12-03 QICK II top: build M did not meet timing

Build M (UID 0xC40F4E07, player 9a09d900, generator f143fb40, N = 39, ExtraTimingOpt): after route G -0.097 ns; best polish round -0.023 ns, 29 failing endpoints (27 in the players, 2 generator tz_tog from system time), WHS 0.000. Not delivered. Generator DSP paths gone from the worst list; player paths worse than L, several through 9a09d900's new bypass, SlenD and early target-address logic.

## 2026-12-03 QICK II top: build M sources and simulation

Player 9a09d900 and generator f143fb40 (coordinator-confirmed). Steps 1-3 pass in both conductor modes at N = 39 (22/22 starts read the latest block entry in step 3); probe output (DAC words included) byte-identical to the same set with generator 7c94e665. Block-table check rewritten for the new rule; forced runs: same and before read the new word 4/4, nobypass caught 4/4 (a first, vacuous version of the forced runs was found and fixed).

## 2026-12-03 QICK II top: same-cycle table write on K and L, reachability

Player 75acd21b (K, L): a block-table write in the cycle of a start of that block collides in the block RAM (player agent; fixed in ff94b176). Not reachable through the library or the board tests (the load holds the player, held players drop commands, commits are acknowledged before release); reachable only by direct register writes while the player runs. Known-limitation section added to the bring-up sheet; docs in top.py and player_drv.

## 2026-12-03 QICK II top: build L met at 599.04 MHz, delivered

Build L (K's RTL, N = 39, place ExtraTimingOpt, UID 0x60904698): after route G -0.010 ns, polish round 0 to +0.005 ns; every group at or above 0 (R +0.405, G->R +0.061, R->G +1.168, AXI +3.664, WHS +0.009, pulse width +0.003). 1.83 h. Delivered with `q2.py deliver` next to K as the 599.04 MHz image; board tests pass in dry-run. The margin is inside the measured placement spread.

## 2026-12-03 QICK II top: placer directives on J's netlist; build L started

Three placements of J's synthesized netlist at N = 39 (599.04 MHz), with best-round polish: ExtraTimingOpt +0.006 ns, AltSpreadLogic_high +0.002, ExtraNetDelay_high +0.006 (J: -0.017). Final spread 0.023 ns, after route 0.068 ns; the limiting block moves between players and generator DSP chains. A run launched with `-to_step route_design` cannot be opened with `open_run`; the script opens its routed checkpoint. Build L (K's RTL, N = 39, ExtraTimingOpt, UID 0x60904698, commit 88d6fe9a) queued behind the series. Table in `slab/notes/qick2-top.md`.

## 2026-12-03 QICK II top: delivery command, K redelivered, bring-up sheet; directive series started

The first delivery of K lacked the conductor programs and build.json's `files`/`sha256` entries, which the board harness requires. New `q2.py deliver` writes them; K redelivered with it (same .bit and .hwh), and all five board tests pass in dry-run against the delivered directory. q2t04's default feedback time is now in G cycles (330 ns would have left 7 G of margin at 537.6 MHz). Bring-up sheet: `slab/notes/qick2-k-bringup.md`. Directive series on J's synthesized netlist (ExtraTimingOpt, AltSpreadLogic_high, ExtraNetDelay_high) running detached.

## 2026-12-03 QICK II top: build K meets timing at N = 35; delivered

Build K (0x680BB8D2, `c72ed50c`, G 537.6 MHz): G WNS +0.101 ns, WHS +0.010, every clock group positive, 52 min. Delivered to `build/qick2_s3_bf1_chip_n35_2026-12-03_K-0x680BB8D2/`. Board test next (q2t01..q2t04 with the BF1 setup).

## 2026-12-03 QICK II top: build J result; polish keeps its best round

Build J (0x98D8B8CE): post-route -0.020 ns (TNS -0.16); polish rounds -0.015, -0.051, -0.017; the build kept the last round (-0.017, NOT_MET). The generated build script now writes `polish_best.dcp` whenever a round improves and reopens it at the end if the last round is worse (from the next build after K). Build K started.

## 2026-12-02 QICK II top: build I result; K prepared (N = 35, time-copy and reset fixes)

Build I (0x2FCA94A9) after route: G WNS -0.172 ns, TNS -52, 1177 failing (players -0.17 across X2..X5, generator issue stage -0.12, G->R time copies -0.068 with -1.17 ns skew); polish stopped. Build J (0x98D8B8CE) started 22:12. Build K: J's RTL plus R-aligned time copies with a 2-G multicycle and per-block reset copies, at N = 35 (G 537.6 MHz). Block design validated at N = 35. Steps 1-3 at N = 35, both conductor modes: RESULT ok, time jumps on both R phases, DAC latency 58, loop 234 / 201 G.

## 2026-12-02 QICK II top: negative runs of the table-write check

`firmware/qick2/sim/run_tblrace_neg.py` (not in the pass set): forced block-table writes of the started block in the cycle of each start, and in the cycle before; step 1 with H's options reported 4 `same` and 4 `before` races (caught). The pass run still reports none.

## 2026-12-02 QICK II top: build I restarted; generator 7c94e665 and player 75acd21b in (build J)

Build I (0x2FCA94A9) was killed by a session restart during placement; restarted 20:55 in a fresh directory, detached (setsid). Copied generator `7c94e665` and player `75acd21b` for build J. New player rule: no block-table write in the cycle before (or of) a start of the same block; documented in `Qick2Core.load_tables` and the notes, and the step-3 bench fails on it (`tblrace`). Steps 1-3, both conductor modes: RESULT ok, no table race, no X after the first DAC word, no X reads, DAC latency 58, loop 234 / 201 G.

## 2026-12-02 QICK II top: player 60d61dc3 for build I (queued-record bug fix)

Switched build I's player from `1d7e32a3` to `60d61dc3` before I started: it fixes the queued record's block when several commands are due in one cycle (slots wrapping 7 -> 0 or a full queue; trace and first-fault block wrong, starts unaffected). Notes: "Player bug fixed before build I".

## 2026-12-02 QICK II top: build H result; generator fc1f652d and player 1d7e32a3 in (build I)

Build H (0x3BDB49DA): G WNS -0.039 ns after polish (post-route -0.054), 136 failing, TNS -2.0 ns; not delivered. Copied generator `fc1f652d` and player `1d7e32a3` (zero latency; the player's slot accumulators lose their reset). The bench now logs X DAC words (`!==` instead of `!=`, which had hidden them) and fails on any after the first defined word: 38/76 X words at start-up, before reset, in H's sources and I's alike; none after. Register reads with X: 0. Steps 1-3, both conductor modes: RESULT ok, DAC latency 58, loop 234 / 201 G.

## 2026-12-02 QICK II top: dont_touch copies in; build H started

Build G stopped in polish; its post-route numbers are its result (G -0.221 ns, 4020 failing). Its keep copies did survive (corrected count: players 25/25, generators 300-302/302); the generator and player grew about 5-6 % in LUTs from F to G. Copied generator `b85470c4` and player `ff0568e0` (dont_touch added). Step-3 simulation: RESULT ok, DAC latency 58, loop 234 G. Build H regenerated and started.

## 2026-12-02 QICK II top: build G routed; H adjusted

Build G (0x50FA5757) after route: G WNS -0.221 ns, TNS -296, 4020 failing (F before polish: -0.212, -146). Failing: player command-queue head and sbase, accumulator clears (rst_d/prst -> acc_r), the summing stage (d_r -> dout/clip, -0.195 ns, 82 paths), generator ia1 -> DSP and y -> dout. H changed before it started: pipe_dsp = 2 added (DAC latency 58), `q2_sum` add and saturation split (same data latency). Steps 1-3 in both conductor modes: RESULT ok, DAC latency 58, clip flag and saturated sums equal to the model.

## 2026-12-02 QICK II top: player 78d5371f, generator 6e41b8d7 and its pipeline options

Copied the player at `78d5371f` and the generator at `6e41b8d7`. New `[generator]` table: pipe_in, pipe_ph, pipe_dsp, pipe_out, passed to every generator; `timing.dac_latency` and `Q2_DAC_LATENCY` follow (new `Q2_GEN_PIPE`), and the step-3 bench now fails if the DAC latency differs from the description. `configs/s3-bf1-chip.toml` sets pipe_in = pipe_ph = pipe_out = 1 for build H. Steps 1-3 with these options, conductor on G/2 and on G: all RESULT ok; DAC latency 57 in every case (54 + 3); tones summed on one DAC equal to the model at one offset (alignment unchanged); T_OFF unchanged. Loop total 233 G on G/2, 202 G on G (the window follows Q2_DAC_LATENCY); push-to-start room 38 and 64 G (was 42 and 66).

## 2026-12-02 QICK II top: build F (conductor on G/2) and polish result

Polish of the control build stopped after round 1 (-0.334 -> -0.340 ns, 8567 -> 8216 failing): it does not recover a design failing everywhere at -0.25..-0.33 ns. Build F (0xBA40FB2C, conductor on R, R-to-G at R edges): G WNS -0.192 ns, 2512 failing (control 8563), R-to-G +0.776, R +0.348, WHS +0.001; 1.93 h. Timing not met; the remaining paths are inside the players and the generators. Build G (F plus the zero-latency copies) started 10:06.

## 2026-12-02 QICK II top: zero-latency generator and player fixes taken in

Copied the generator from `lab/qick2-generator` at `494ba58f` and the player from `lab/qick2-player-build` at `f0244a7b` (copies at named commits; see CHANGES). The generator brings `sg_b_envmem.sv` and the `ENV_MEM` parameter, so the configurator now lists the new source and no longer refuses small envelopes. Steps 1-3 rerun in both conductor-clock modes (s1, s2, s2cg, s3, s3cg): all RESULT ok; push, mark and loop lines identical to the run before the copy. Build G (= build F plus these copies) queued behind build F.

## 2026-12-02 (later): conductor clock option, R-to-G rule, Nyquist-zone check (branch `lab/qick2-top`)

- `conductor.clock` = "G/2" (default) or "G". On G/2 the conductor runs on R behind
  `q2_cond_cdc` (registered crossings). Step-3 bench, s3_reset.c: bit to push 110 G (53 on G);
  with the G default TFB (248) only 10 G were left before the start and the pulses started
  late, so TFB is per clock (280 on G/2: start - push 42, loop 234 G = 391 ns; G: 66, 201 G).
  Emulator, readout, time-jump and race checks pass in both modes; steps 1-2 pass.
- R to G: `*_r2g` registers load only at R edges (`g_redge`, from G only), 2-G multicycle.
  This replaces the four one-G hops that failed in the control build (r_ph, r_ack, result
  toggle and tag).
- Nyquist-zone check of declared bands (warning, names the clocks.N values that avoid it).
  The 552.96 MHz fallback (N = 36) puts an ADC edge at 6635.52 MHz, inside a 6.5-7.05 GHz
  readout band: not to be built.
- Polish on the control build's routed checkpoint: see below when done.

## 2026-12-02: QICK II top, step-3 timing analysis and the fixes (branch `lab/qick2-top`)

The step-3 one-chip build with tone-row pblocks (UID 0x2A4FC3AF) was stopped after routing:
G WNS -0.422 ns (9988 failing endpoints), G to R -0.776 ns (565 of 578), R to G -0.095 ns
(1), R +0.323, AXI +1.400 (routed checkpoint, measured). Path classes from the 3000 worst G
paths and 578 G-to-R paths (`report_timing` on the checkpoint):
- G to R: Vivado rooted G at X2Y4 and R at X4Y2. The `CLOCK_DELAY_GROUP` attribute on the
  HDL nets was lost in synthesis, so every G-R path carried 1.25 ns of skew. The
  constraints now set the delay group and `USER_CLOCK_ROOT` on both buffers.
- Conductor (the worst class): the push target's compare through the command merge into the
  software FIFO's read side and the 168-bit enables; pending-response flags in the RAM
  write enable. Fixed with a push register plus an output register with a one-hot target,
  a registered FIFO read in `q2_cmd_sw`, and no pending terms in the grant (one access is
  outstanding; asserted in the bench).
- Tone rows: half full (LUT 44-54 %), no path between rows failing, tone-internal paths at
  -0.41 ns (step 1 without rows: -0.11 ns). Next build: `floorplan = "none"` as the control.
Readout and capture crossings are now register to register (time through two G registers
per consumer; the command toggle registered in R, the word under a 2-G multicycle the RTL
honours and the bench asserts; template read R to R; result toggle, bit and tag through a G
register). Window lead 19 R (was 17); loop latencies: bit at the conductor 27 G (was 26),
bit to push 53 (52), total unchanged at 201 G. New bench cases: time jumps landing on both G
phases of R (readout resets, the window queued for the old time gives no result, the next
one is right) and the template-race flag (STATUS[11]; injected at the in-flight clock,
clean AXI writes leave it clear). The 552.96 MHz fallback (DAC 8847.36 MS/s, FB 36 / M 1;
ADC 2211.84 MS/s, FB 36 / M 4, R = G/2) is inside the RFDC PLL limits (xrfdc driver, QICK
`valid_sample_rates`, the hwh of the current build); not yet put through Vivado.

Control build (`floorplan = "none"`, commit `e827cd2e`, UID 0x79F57738): 6247 s wall; G WNS
-0.334 ns (8563 failing endpoints), WHS +0.008; G to R +0.053 (fixed); R to G -0.059 (4
endpoints); R +0.432; AXI +2.297. Without the rows the players and generators did better
(-0.33 / -0.25 against -0.41 / -0.42), but every 599 MHz block now fails by 0.25-0.33 ns,
the conductor's RISC-Q core worst. Not met; not delivered.

## 2026-12-01: QICK II top from the configurator, steps 1-3 (branch `lab/qick2-top`)

The configurator (`firmware/qick2/q2.py`: one TOML file -> SV top, block-design shell,
constraints, address map, build script with the UID, description JSON, C header) now
builds a one-chip BF1 design with everything in it: drive + readout tone on DAC 00, bias on
DAC 10 (DC Out), readout with weights and a raw capture on ADC 20, conductor (RISC-Q) with a
closed feedback loop. Details and every number: `slab/notes/qick2-top.md`.

- Step-3 simulation (measured): all checks ok, including the closed loop (bits follow the
  readout pulse's gain, drive pulse exactly on bit 1, 3870/3870 DAC words equal) and the
  image emulator `qick.qick2.top_emu` run from the same description and program (28
  pushes, bits, I/Q and pulses equal). Loop latency 201 G cycles (336 ns) from the
  window's last ADC word to the conditional pulse's first DAC word: 26 readout to
  conductor, 52 program, 123 push to DAC.
- Step-1 build (measured): 10720 s wall; G 599.04 MHz WNS -0.111 ns, 848 failing
  endpoints, WHS +0.010 ns. Not met; inside players and generators, routing-dominated.
  Polish was interrupted. Next: the step-3 image with a placement region for players and
  generators (and the build script's automatic polish rounds); 552.96 MHz only as fallback.
- Found and fixed on the way: the readout core keeps its own decision time from reset, so a
  time zero left every window 18974 R clocks off (q2_ro now resets it on a time jump);
  loaders now take their word 4 clocks after the synchroniser (the player build's rule);
  the RF data converter refuses a DAC tile fed through a disabled tile (tiles on the clock
  path are now enabled); the shell's QICK IP is copied into the build directory.

## 2026-11-30: board-test runbook and scripts (branch `lab/board-tests`)

Dave will run the board tests himself ("I'll run the board tests", IDEAS A25). Everything under
"Needs a board" in `IDEAS.md` now has a script in `slab/board-tests/`, ordered in `README.md` so the
no-cable tests and the ones that unblock the most come first: identify (each image), late flag, stale
push, lost push, then candidate-B generator against v6 on DAC tile 0. Each script checks the image's
sha256 against the manifest, loads it, reads the UID from `fw_uid_gpio` and stops before running
anything if it differs; it may only touch the generators and readouts it names, and writes a JSON result
(inputs, checks with expected values and rules, measured values, versions, firmware) plus a plot and the
raw arrays.

Nothing ran on hardware. Checked offline only: every script under `--dry-run` against mock
configurations (`mock/soccfg_<image>.json`, a real ZCU216 tProc v2 configuration with each image's
`.hwh` parameters) and a simulated board (`bt_fake.py`); 50 offline tests in
`slab/tests/test_board_tests.py`, including one failure scenario per test that must turn its result to
FAIL/ABORT/SKIP, the fake's methods against the real QickSoc/RFDC/tProc/RFQickSoc216V1 signatures, and
(with `QICK_BUILD_DIR`) the manifest sha256s and the mock configurations against the three images' files.

Found while writing them (all offline):
- Triggering a readout needs `declare_readout()` even when nothing reads it (the v2 compiler refuses
  "RO channel 0 is triggered but never declared").
- A literal data-memory address in `write_dmem` must fit 11 bits (assembler: "16376 is bigger than
  1023"); the feedback test uses address 1000.
- The phase-slope delay fit needs the edge estimate to resolve whole turns when the frequency step is
  coarse (150 MHz steps put a 3.34 ns delay at exactly 180 degrees per step); fixed in t04.
- On this image a pulse every generator clock cannot be exercised: one tProc wave port dispatches at most
  once per 3 tProc cycles (6.98 ns = 4.2 generator clocks). t04 tests gapless bursts of 5 and 8 clocks.

Not runnable here: the F7 DC-offset variant (no DAC DC-offset control in the RF data converter or either
generator); the F1 card inventory with `rfbox={'probe': True}` (lab/box-detect library not merged); the
A21 update-mode, hold-at-start and cut-frame checks (lab/qick2-bias library); pin states during a load
(scope procedure only).

## 2026-11-30: image 2026-11-30_standard-sgb: the candidate-B generator meets timing (branch `lab/box-firmware`)

One full build of `make_bd.py --variant standard --sg-b` at commit `a1efa428` (the merge
of the generator fix below), same recipe as `2026-11-29_standard-r31`, no polish passes.
Measured from the routed checkpoint: WNS +0.003 ns, WHS +0.010 ns, 0 failing endpoints.
Per clock (WNS / WHS, ns): RFDAC0 +0.003 / +0.011 (r31 +0.003 / +0.007), RFDAC2 +0.031 /
+0.011, RFADC2 +0.067 / +0.010, core clock +0.178 / +0.027, PL0 +0.894 / +0.011.
Utilization against r31: LUT 161417 (+1551), FF 274674 (+2770), block RAM 949.5 tiles
(−87), URAM 9 (+8), DSP 2218 (−32). Against the failed 2026-11-29_standard-sgb: block RAM
−63 tiles, URAM +8, LUT −388. UID `0x3C0EDC33`, written to USR_ACCESS in the bitstream
(checked). Bit sha256 in the manifest. Not run on a board. The generator's latency is 2
clocks longer than in the 2026-11-29 image; the driver reads it as `latency_vs_v6` 2.
Post-place it was −0.435 ns; post-place phys_opt brought it to +0.001 and the router
held it.

## 2026-11-30: parametric envelopes from the gain ramps; segment order 1/2/3 (branch `lab/qick2-generator`)

Chains of SR + RAMPS pulse starts with outsel 1 play piecewise-linear envelopes with no
envelope memory: gapless, phase-coherent, exact on every knot. Bit-exact in the model
(19 chains, 161 knots) and in xsim (`full` and `bb`, 403/403 words, random envelope memory).
Linear segments: error peak about −12 dB per doubling of N (−36 dBc at N = 8). Quadratic
segments need 4-6 times fewer segments than linear, cubic 1.3-1.8 times fewer than
quadratic (model). Recommendation: segment order as a build parameter, 2 by default. The
hardware numbers are estimates. Scripts `param_env.py` and `param_order.py`; details in
notes/qick2-generator.md §11. The full image with the fixed generator met timing on
`lab/box-firmware` (2026-11-30_standard-sgb).

## 2026-11-29: axis_sg_b_v1 in-design timing fix (branch `lab/qick2-generator`)

The first full image with the block (`lab/box-firmware`, `2026-11-29_standard-sgb`) missed
the generator clock by 0.165 ns over 1198 endpoints. From its routed checkpoint: 509 in
the block (rounding-constant LUT into a DSP C port 224, sine-table RAM address 89, RAM
outputs 37, lane adds 104, output mux 23), 662 in the stock v6 generators 1-3 on the same
clock (their known near-critical paths with longer routes: victims), 27 elsewhere. The
block used 72 block-RAM tiles because the drop-in kept v6's envelope memory (64 RAMB36);
the URAM envelope existed only in the feasibility top `cand_gen.sv`.

Changed: envelope in UltraRAM (8 URAM, PS writes through an async FIFO), carrier-table
address and output registers (+2 clocks), registered DSP constant, fold registers kept,
rotate amounts per lane (SR). Bit-exact in all six configurations (`check_rtl.py`); drop-in
against v6: +2 clocks, 169 pulse words within 2 LSB16. Out of context, the drop-in itself:
8175 LUT, 11443 FF, 9 tiles (18 RAMB18), 8 URAM, 51 DSP, WNS +0.117 ns, WHS +0.039.
`run_compare.py` lost `--override_timeunit` (it froze the XPM FIFO model in reset).
Details: notes/qick2-generator.md §10. Also carried over from `lab/box-firmware`: the
`proj.tcl` top fix and `OUT_TIME 1` in `add_sg_b`.

## 2026-11-29: revision 31 images (held-push fix + late-dispatch flags) (branch `lab/box-firmware`)

Commit c9b24e08, tProc coreRevision 31 (LATE_FLAG 1, FIFO_GUARD 8, checked in
the .hwh), PMOD0 triggers, same recipe, no polish:
- `2026-11-29_standard-r31` (UID 0x22DB0931): WNS +0.003, WHS +0.007 (routed
  +0.003). LUT 159866, FF 271904, Block RAM 1036.5, DSP 2250. bit sha256
  `d24e985c...`.
- `2026-11-29_standard-intclk-r31` (UID 0x81B0CE30): WNS +0.011, WHS +0.009.
  Per clock: DAC0 599.04 +0.011, ADC2 +0.072, DAC2 +0.214, tProc time
  449.28 +0.025, core +0.550. LUT 161024. bit sha256 `40937d31...`.

Cost of the late-dispatch flags, measured on the routed designs (revision 30
image of the same variant against revision 31; `report_utilization -cells
qick_processor_0`, and the worst setup path ending in a `DISPATCHER`
register per clock):

| | tProc LUT r30 / r31 | tProc FF r30 / r31 | dispatcher worst, time clock, r30 / r31 |
|---|---|---|---|
| standard (time clock DAC2 430.08) | 12370 / 13818 (+1448) | 11651 / 11869 | +0.082 / +0.007 ns |
| intclk (time clock 449.28) | 12868 / 14337 (+1469) | 12138 / 13464 | +0.049 / +0.025 ns |

The out-of-context estimate was +0.237 ns at 449 MHz and about 1600 LUTs:
the LUT figure holds; in the full design the slack is a tenth of it. In
both r31 images the worst dispatcher path is the new per-port compare
(`time_abs_m1_r` -> `TRIG_PORT[n].trig_t_eq_r`); in r30 it was
`time_en_r` -> a wave FIFO (intclk) and `QPROC_CTRL/time_st` -> `m_axis_tvalid_r`
(standard). Both met, with little margin. Not run on a board.

## 2026-11-29: candidate-B generator in a full image: two fixes to the `sg_b` option (branch `lab/box-firmware`)

`lab/qick2-generator` (c6c10fe1) merged; `make_bd.py` without `--sg-b` gives
byte-identical standard, compact and standard-intclk block designs. The
option had only been built out of context. In the full project it failed
twice, both times without a wrong bitstream:
1. Synthesis ran with `-top axis_sg_b_v1`: the module-reference sources sit
   in `sources_1` before the block design exists, and automatic top
   selection picked the generator. Implementation then stopped in IO
   placement (526 ports for 408 pins). `proj.tcl` now names `d_1_wrapper`
   as top (no effect on the other variants: their top was already the
   wrapper).
2. `qick_processor_0/t_time_abs_o` exists on the IP only with `OUT_TIME = 1`
   (or DEBUG > 2); the RTL drives it regardless. Without it the net had no
   source, the block design grounded the generator's `t_time_abs`
   (BD 41-759) and opt_design stopped on Opt 31-67 (a `tz_prev` LUT in
   `sg_b_top` with an unconnected input). `add_sg_b` now sets
   `CONFIG.OUT_TIME {1}`. A full build had to be run to find either.

The image (commit f2c4991b, UID 0xDDD62A3B, `standard-sgb`: the revision 31
standard image with `axis_sg_b_v1` on generator 0) does not meet timing:

| Clock | without (`2026-11-29_standard-r31`) | with sg_b, routed |
|---|---|---|
| RFDAC0 (full-speed generators) | met (+3 ps on the earlier standard builds) | -0.165 ns, 1198 failing endpoints, TNS -75.9 |
| RFDAC2 | met | -0.055 ns, 12 endpoints |
| RFADC2 | met | +0.052 |
| others | met | met |

Post-place estimate -0.695 (RFADC2, readout input from the RF data
converter: congestion), post-place phys_opt -0.199, routed -0.172,
post-route phys_opt -0.165; WHS +0.006. The failing DAC0 paths are inside
the new block (lane-to-lane: `G_lane[10].th_reg` -> `G_lane[10].ib_reg`
RAM address; at placement `G_lane[9].ib_reg` RAM output -> `G_lane[12]`
SRL, no logic, 1.3 ns of route) and also in the stock `axis_signal_gen_v6_3`
on the same clock, so the whole DAC0 region is crowded. Alone (out of
context) the block closed at +169 ps; in a design at 94 % Block RAM its RAMs
land away from the logic that reads them.

Resources, whole routed design (with / without): LUT 161805 / 159866 (+1939),
FF 272180 / 271904 (+276), Block RAM 1012.5 / 1036.5 tiles (-24), DSP 2218 /
2250 (-32). Per block: `axis_sg_b_v1_0` LUT 7967, FF 10508, 72 Block RAM
tiles, 51 DSP against `axis_signal_gen_v6_0` LUT 6428, FF 10874, 96 tiles,
83 DSP.

One polish round (`polish.tcl`: post-place re-place, phys_opt, re-route) was
stopped during its re-route at -0.26: with about 1200 failing endpoints in one
region, further rounds of the same kind are unlikely to close. Kept as a
record image, `2026-11-29_standard-sgb` (bit sha256 in the manifest), marked
timing not met (1203 failing setup endpoints): not for use on a board. Closing it needs the block itself
changed (registered RAM outputs, or pblocks keeping each lane's RAMs with
its logic), or Block RAM freed elsewhere.

## 2026-11-29: standard image with the held-push fix, revision 30 (branch `lab/box-firmware`)

Started before the late-flag merge and delivered as is (commit 2a51eb7e,
UID 0x3A82C78D, `2026-11-29_standard-r30`): routed WNS -0.006, post-route
phys_opt 0.000 (TNS 0, no failing endpoint), WHS +0.010. LUT 158137, FF
272374, Block RAM 1036.5, DSP 2250. bit sha256 `e14c2665...`. Met with no
margin; superseded by the revision 31 image. Not run on a board.

## 2026-11-29: tProc triggers on PMOD0; 2026-11-28b images (branch `lab/box-firmware`)

tProc trigger outputs 0-4 now also reach PMOD0 pins 0-4, OR-ed with the
`pmod_led_gpio` bits already on those pins and not behind `rfb_gate` (the
PMOD header is on the ZCU216). The OR is module `hdl/pmod_trig.v`
(combinational, one gate per pin).

| PMOD0 pin | Package pin | xdc name | Drives |
|---|---|---|---|
| 0 | G15 | PMOD_LED1 | gpio bit 1 OR trig 0 |
| 1 | G16 | PMOD_LED3 | gpio bit 3 OR trig 1 |
| 2 | H14 | PMOD_LED5 | gpio bit 5 OR trig 2 |
| 3 | H15 | PMOD_LED7 | gpio bit 7 OR trig 3 |
| 4 | G13 | PMOD_LED0 | gpio bit 0 OR trig 4 |
| 5-7 | | PMOD_LED2/4/6 | gpio only |

A start input on PMOD1_0 was not done: its pin L17 is already an output
(`pmod_bits_gpio` dout1), so it would mean taking a GPIO bit away and adding
an input path into the tProc start.

Builds (commit d577ca70, coreRevision 29, same recipe, no polish, no CASC-31):
- `2026-11-28b_standard` (UID 0x275C051E): WNS +0.007, WHS +0.010 after
  post-route phys_opt (routed -0.013). LUT 158655, FF 272113, Block RAM
  1036.5 (95.97 %), DSP 2250. bit sha256 `534c3490...`.
- `2026-11-28b_compact` (UID 0x166A882B): WNS +0.012, WHS +0.010. The first
  implementation segfaulted; resumed from the synthesised design. LUT
  158264, Block RAM 1022.5 (94.68 %). bit sha256 `e9fbf238...`.
They supersede the 2026-11-28 pair. Not run on a board.

## 2026-11-29: integer clock plan as a `make_bd.py` option; first image (branch `lab/box-firmware`)

Option `clocks = "integer"` (variant `standard-intclk`; default variants keep
the RF-board design's clocks). Plan H3/2' of `slab/notes/clock-plan.md`
(branch `lab/clock-plan`) at N = 39, B = 7.68 N = 299.52 MHz: DAC tile 0
32 B = 9584.64 MS/s, tiles 1-3 16 B = 4792.32 MS/s (x4 interpolation), ADC
8 B = 2396.16 MS/s; full-speed generators 2 B = 599.04, interpolated
generators and readouts B = 299.52, tProc time 1.5 B = 449.28, core B/2 =
149.76 MHz. All tile PLLs FBDIV 39, reference divider 1 (from the .hwh).
`clk_core` is fed by the ADC tile 2 clock: DIVCLK 1, MULT 4.5 (VCO 1347.84),
/9 core, /3 time. tProc waveform outputs 4-15 cross from the time clock to
the tiles 1-3 clock through a new `axis_cdcsync_v1` (`axis_cdcsync_t2i`,
N 12; a few cycles more latency on those paths); outputs 0-3 still cross in
`axis_cdcsync_v1_0`, its slave side now on the time clock. New `rst_time`
resets the time domain. All crossings stay declared asynchronous
(`timing_standard-intclk.xdc`). 16 B / 32 B per tile with IMR mode was not
done: I did not find the RFDC 2.6 parameter for IMR, so `int_dac_mult`
accepts 16 only.

TIME_SYNC_PERIOD 3, checked against `qproc_ctrl.sv`: the time-reset counter
runs on t_clk and the common period of G, I, R and T is 3 T cycles (G 4,
I and R 2, T 3), and C (1 per 3 T) divides it.

MMCM reset. UG572: an MMCM whose input clock stops must be reset to relock.
Stock, `clk_core` is reset by `rst_dac2` (PL reset only), so a DAC tile 2
sample-rate change leaves `locked` low and `rst_core` holds the tProc in
reset until the next bitstream load. Fed from ADC tile 2 the same holds for
an ADC tile 2 rate change. New `hdl/mmcm_relock.v` on pl_clk0 pulses the
MMCM reset for 16 cycles once `locked` has been low for 2^16 cycles (655 us),
and repeats while it stays low; `locked` already gates `rst_core` and now
`rst_time` (dcm_locked). Only in the integer option; the default design has
the same problem and would take the same module. The generator and readout
domain resets (`rst_dac2`, `rst_adc2`) do not re-assert after a tile restart
either; not changed.

Library reading of the .hwh, off board (`QickMetadata` with pynq stubbed,
tile frequencies from the .hwh): `t_clk_i` traces to ADC tile 2 at 449.28
and `c_clk_i` at 149.76 (multipliers 1.5 and 0.5 through clk_wiz);
`time_sync_period` 3; every generator and readout traces to the right tProc
port through `axis_cdcsync_t2i` (trace_back knows `axis_cdcsync_v1`); DAC
tiles 1-3 fabric 299.52, out 299.52; ADC 299.52. Nothing misread. The MMCM
input range [177.8, 355.6] MHz now becomes ADC tile 2's `outclk_limits`.
`fs_mult` = 39 on every tile, so frequency matching between generators and
readouts is integer (`fdds_div` = OutDiv x interpolation or decimation). Not
checkable off board: the PLL settings the library reads from xrfdc at run
time.

Build (commit 2a51eb7e, coreRevision 30: held-push fix, no late flag; UID
0x04060244), same recipe, no polish: WNS +0.018 ns, WHS +0.010 ns at the
first route. Per clock, against the note's estimates for N = 39:

| Domain | Clock | Estimate | Routed |
|---|---|---|---|
| G, full-speed generators | DAC0 599.04 | +3 ps | +18 ps |
| R, readouts | ADC2 299.52 | +128 ps | +90 ps |
| I, interpolated generators | DAC2 299.52 | | +113 ps |
| T, tProc time | clk_out2 449.28 | -55 ps | +49 ps |
| C, tProc core | clk_out1 149.76 | +2164 ps | +464 ps |

T was estimated short and met, so N = 38 was not needed. Block RAM 1036.5
tiles (95.97 %, as standard), LUT 159625, FF 271822, DSP 2250. bit sha256
`971b3dbf...`. Not run on a board; superseded by the revision 31 build below
when that is done.

Machine: one out-of-context synthesis failed with "Badly-structured
IEEE-1735 file ... cannot be decrypted" on `microblaze_v11_0_vh_rfs.vhd`.
The generated copy had the right size and one byte different from the
Vivado install (0xF2 for 0x72, bit 7, at offset 5496783). Restored from the
install and resumed; the other generated IP sources compared equal to
another build's. A silent single-bit flip on this machine would also
explain the earlier "librdi_*.so is corrupt" and segfault crashes. No EDAC
memory controller is registered (`/sys/devices/system/edac/mc` is empty),
so ECC errors, if any, are not visible.

## 2026-11-28: held dispatcher push survives a core reset; fixed (coreRevision 30, merged as 31; branch `lab/box-firmware`)

Found by the Lean model of the dispatcher queue (`lab/lean-pilot`,
`slab/notes/lean-pilot.md`, result 4). In `qproc_dispatcher.sv` the push
registers `c_fifo_{trig,data,wave}_push_r` (and the entry they carry) were
reset only by `c_rst_ni`. The push reaches a queue one enabled core cycle after
the instruction (`push_s = push_r` while `core_en`), so a push is held whenever
the core stops or pauses in that cycle, and the core pauses on a nearly full
queue in that state.

Which reset the library asserts (`drivers/tproc.py`, `qproc_ctrl.sv`):
`stop()` (TPROC_CTRL bit 3) stops core and time, no reset; `reset()` (bit 6)
and `start()` (bit 2) both pass through the core-reset states of the control
state machine (`core_rst`: core pipeline restart, queues flushed via
`flush_i`, time reference and lost-push flags cleared; `start()` also resets
time). `clear_tproc_counter`, which the lab `prepare_round` calls, is
`reset()`. `c_rst_ni` is the port reset from `rst_core`, asserted only by a PL
reset (bitstream load); no library call reaches it. So the queues were flushed,
but the held push was not, and it entered the new program's empty queue in the
first run cycle, ahead of everything, with the old program's absolute time.

Reached by today's library: yes, by an aborted acquisition (interrupt, timeout,
`start_readout` cleaning up a running job) followed by the next program, when
the stopped program was paused on a nearly full queue, which is where a long
program spends most of its time. `run()` calls `stop()`, then `prepare_round`
calls `reset()`, then `start()`. A program that ended normally sits in its end
loop with nothing held, so ordinary rounds do not reach it.

The lost readouts of the 2026-11-25 report are probably not this: that loss
recurred in every repetition of one program (about 255 of 300, 511 / 2 of a
trigger queue, cured by `wait(0)` every 32 triggers), while a held push puts at
most one entry in one queue per restart. The same program lost 14.7 % on the
2024 image (rev 21) and nothing on the rev-29 image (11-26), and both have the
held push. It can produce the other symptom of that report ("the next program's
data were shifted"): a held readout-trigger entry delays the next program's
triggers until time reaches the old stamp, or adds an edge. The 11-25 entry
explained that shift by a dropped trigger clear and the arm-before-reset order,
inferred and not seen on hardware; both mechanisms need a stopped program.

Fix: clear the three push registers on `core_rst` (6 lines). Nothing else in
the path had the same omission: the core pipeline registers that drive
`port_we` clear on `restart_i = core_rst`, the queues flush on `core_rst`, the
output registers clear on the time reset, and the entry data registers are
harmless once the push is gone. coreRevision 29 -> 30 so the image says it has
the fix; the assembler accepts 30 (`ASM_REVISIONS`), test
`test_lab_revisions_compile` covers 28-30 (58 tests pass).

xsim, `slab/verify/tproc-queue/sim/run.sh` (copied from `lab/lean-pilot`),
N = 500 at 1 us, stopped at 30 us while paused, restarted:

| Sources | held at stop | first run cycle | restarted run, 20 us |
|---|---|---|---|
| before (rev 29) | trigger push port 10, time 120844 | STALE push into port 10, time 120844, time_abs 48 | 0 readout-trigger edges, 29 pin edges |
| after (rev 30) | the same | nothing pushed | 29 readout-trigger edges, 29 pin edges, 0 lost |
| late flag, no held-push fix | the same | STALE push, as before | 0 readout-trigger edges; REG9 0x009, no late flag |
| merged (rev 31) | the same | nothing pushed | 29 readout-trigger edges, 29 pin edges; REG9 0x009 |

`slab/sim/fifo_overflow/run.sh` (the 11-25 cases n300, n300_nostall_restart,
n500, w500, loop2000) gives identical RESULT lines before and after (600/600,
538/600 with 244 lost when TPROC_CFG = 0x800, 2000/2000 in the loop).
`slab/sim/time_sync` simulates `qproc_ctrl` only and is unaffected.

Merged with `lab/tproc-late-flag` (late-dispatch flags, FIFO read-enable
fix for the double dispatch), which had also taken coreRevision 30 for its
own change. Two builds with this fix alone (rev 30) were already running, so
the merged IP is coreRevision 31 and the assembler accepts 30 and 31 (61
tests pass). The late flag does not catch the held push: the old entry keeps
its old absolute time, the new program's time starts at 0, so the entry waits
at the head and leaves on time by the new clock (the "late flag, no held-push
fix" row; the flag was clear while the next program's triggers were held
up). On the merged sources: that branch's vector replay (`lake exe latesearch
vectors 400 11`, `sim/run_disp.sh`, `sim/compare.py`) 400 of 400 runs agree
with the model (202 late, 198 on time); its kept cases 15 of 15 agree (12
late, 3 on time); the stale-push bench as in the table.

Candidate for an upstream pull request (upstream has the same code); not
proposed.

## 2026-11-28: library matched to the lab RF-board image (branch `lab/box-detect`, with `lab/box-firmware` merged in)

`lab/box-firmware` (builds `slab_tprocv2_216rfb_2026-11-28_standard` / `_compact`) is merged into `lab/box-detect`,
and the detection defaults now name the blocks that image has, instead of placeholders: gate and presence are both
`rfb_gate_gpio` (channel 1: enable, presence bypass; channel 2: present, FANFAILn, OVERTEMPn, outputs enabled) and
the build UID is `fw_uid_gpio`; the manifest's `uid` field identifies a build.
- New options: `probe` (also `rfbox=True`): slot probe through the bypass when the presence lines say no box;
  `bare_outputs`: leave the gate open with the bypass on a bare board, for the tProc triggers on SPARE0-4.
- The description warns when a box's fan or temperature alarm line is low, and says if the firmware reports the
  outputs disabled after the library opened the gate.
- The fake models the gate's logic (enable AND (present OR bypass)). 265 lab tests pass. Nothing run on a board:
  the presence pins (AT10, AR10) were matched to the schematic by name only, so the first box test should compare
  the default against `rfbox={'probe': True}`.

## 2026-11-28: QICK box detection, one class for both boxes and eval boards (branch `lab/box-detect`)

Dave's decision: one ZCU216 firmware (the QICK-box, RF board v2 variant) on boxes and bare eval boards, and one
library class that detects the box and its cards. Design, evidence and a board checklist:
[notes/box-detection.md](notes/box-detection.md). Not run on a board; 52 off-board tests in
`slab/tests/test_box_detect.py` against a new bus-level fake (`FakeRfBoardHW`), with the library's own card and
chip drivers running over it under a pynq stand-in.

- Entry point: `QickSoc.__new__` returns `qick.qickbox.QickBoxSoc` when the `.hwh` has the RF-board control IPs,
  so users keep writing `QickSoc(...)`. In a box it is a full `RFQickSoc216V1` (plus rfbox's Pyro methods); without
  one it behaves as `QickSoc`.
- Presence test: the library reads one register (`GPIO >> 4`) and takes 0, which a floating line low also gives,
  for a DC In card. The probe here reads nine MCP23S08 registers with dummy bytes 0x00 and 0xFF, requires the
  datasheet reset pattern (IPOL, GPINTEN, INTCON 0; ID pins inputs; unimplemented IOCON bits 0), then confirms
  with a DEFVAL write-then-read (no external effect while GPINTEN = 0) and restores it. No write to an expander
  output, attenuator, bias DAC or bias switch happens before that; the tests check the order on the bus log.
- Firmware gate (requested by Dave during the work; the firmware side is a parallel task): presence input read
  first with the gate closed and trusted alone; else open the gate, probe, close again without a box; stock images
  without a gate fall back to the probe. Names are placeholders, configurable.
- Eval-board pins: the rfbv2 image drives all of its ADCIO/DACIO outputs from bitstream load (no tristate, a
  2 MHz clock always running), so the probe only toggles lines already driven. UG1390 puts these pins on header
  strips of the XM650/XM655 cards; what else connects to them was not established (pin figure not readable).
- Found: `RFQickSoc216V1` links a readout on ADC tile 0 to the wrong card and fails on tile 3; QickBoxSoc links
  them to no card.
- Also: `soc['fw_identity']` on every QickSoc (optional `fw_id_gpio` word, lab build by manifest hash or ID).

## 2026-12-11: weighted-buffer default weights in release 0.2.450.2 (branch `lab/release-0.2.450.2`)

Board check of the release on r31: a resonator sweep came back scrambled; the
same library on the stock image was normal, and the earlier lab images showed
the same thing, so it is the weighted buffers, not the tProc. The release had
upstream's default weights and no correction (the lab's fix, 2d4abdcb9, was on
the `lab/dac-zero-crossing` line and was left out of the release). Upstream's
default multiplies by -j/2 and the floor adds about -1/2 on I and Q per sample;
with signals of a few LSB per sample that offset is comparable to the signal,
so the magnitude depends on the signal's phase, which changes with frequency
and between loads. The memory word format of the weighted buffer is the same
as the plain buffer's (32-bit I and Q sums); nothing is misread. The "averaged"
result of the other lab library is not a separate hardware average: the
library computes it from the same per-shot words as `get_raw()`, with the
correction `(y + 0.5)/0.5` applied; applying that correction to the release's
words gives the same sweep shape.

That correction is itself not exact: the weight 32766 is a hair under one half,
so `floor(x*32766/65536)` is `x/2 - 1` for positive even `x` and `x/2` for
negative even `x`, an offset that depends on the sign of each sample (bit
model: errors up to about 0.5 LSB, 0.26 at zero mean with 1.5 LSB noise).
Release default now `(0, -32768)`: `floor(-x/2)`, mean offset exactly 1/4 when
the noise is about 1 LSB rms or more, corrected as `(y + 0.25)/(-0.5)`.
Decimated data go through the same multiplier and are corrected the same way.
Offline end-to-end test against the bit model (`test_weighted_readout_e2e.py`).
Not yet run on a board.

## 2026-12-11: release 0.2.450.2 prepared (branch `lab/release-0.2.450.2`, not tagged)

Library for the `standard-r31` image: `main` + `lab/box-firmware` (10df6e64) +
`feat/lib-fixes-combined` (ba32a4c7). Conflicts only in this file and
`CHANGES.md` (both sides kept). The reset-before-arm change was identical on
both sides. Missing after the merges: nothing opened the RF-board output gate
(the code was only on the `lab/dac-zero-crossing` lineage, bundled with the
weighted-default change); ported the gate part alone to `rfboard.py`, with an
off-board test.

Checked offline: r31 `.hwh` has `qick_processor_0` COREREVISION 31,
`TIME_SYNC_PERIOD` 28, `FIFO_GUARD` 8, `LATE_FLAG` 1, `PMEM_AW` 13, and
`rfb_gate_gpio` (dual axi_gpio, 2 outputs, 4 status inputs); the tProc
driver's `_init_config` on those parameters gives `time_sync_period` 28,
`queue_flags` and `late_flags` true, and a config built with them compiles
programs and refuses an off-grid phase reset. A stock rev-27 RF-board
config, the testbench config and a rev-21 copy construct and compile with
all three features off. The bit and hwh sha256s match the manifest.

Late flag in xsim of the lab tProc (r31 sources, `slab/sim/fifo_overflow`
bench with a `final_delay` setting; one readout config, pulse and trigger
per shot, 40 shots): `final_delay` 0 and 0.05 us set the trigger and wave
late flags (register 9 = 0x00c42809), 0.2 us and above clean. So on r31 a
short `final_delay` that used to play the next shot's first entries late
without notice now raises `RuntimeError` every round. Stated in the release
notes. Not run on a board.

## 2026-11-28: one ZCU216 firmware, on the RF-board design (branch `lab/box-firmware`)

Dave's decision: the lab has one ZCU216 image, the QICK-box (RF board v2)
variant, used on boxes and on bare ZCU216 boards. `make_bd.py` now starts from
`qick_tprocv2_216_rfbv2_standard` (the eval design plus `rfb_control` with 3
`axi_quad_spi`, 4 more `axi_gpio`, `qick_vec2bit`s, `qick_time_tagger` with its
DMA, and an eleventh readout); `ios.xdc` is that design's. All lab changes are
kept (2024.1, weighted buffers 1.3 with the weight DMA and switch, now 11 ports,
`TIME_SYNC_PERIOD` 28, `FIFO_GUARD` from the IP source). The library's names
(`rfb_control`, `brd_sel_gpio`, `attn_spi`, `filter_spi`, `bias_spi`,
`bias_gpio`) are unchanged.

Variants are named presets in `make_bd.py` (`--list`); each build writes
`bd_2024-1_<variant>.tcl`, and `make_bd.py --info build.json` describes it.

Block RAM. Synthesis of the RF-board design with the hand-made sizes of the
11-26 weighted-large build (PMEM_AW 14, N_BUF 14 and N_WGT 14 on readouts 0
and 1): 1071.5 of 1080 tiles (99.2 %), against 1012.5 on the eval design. The
extra comes from the eleventh readout (weighted buffer about 26 tiles, a third
`axis_dyn_readout` 16) and the time tagger (12 tiles and 1 URAM). Per IP (out
of context synthesis): tProc 119.5 tiles at PMEM_AW 14, generator v6_0 96,
v6_2 64, mixmux8 64, v6_3 48; weighted buffer 43.5 at N_BUF/N_WGT 14/14, 26 at
12/13, 23 at 10/13. No timing closure is plausible at 99 % (the eval build met
timing at 93.75 % only with the full recipe), so `standard` drops N_WGT to 13
on readouts 0 and 1 and PMEM_AW to 13, and keeps 16384-sample decimated
buffers on readouts 0 and 1; `compact` also takes N_BUF to 13 there.

UltraRAM is unused (0 of 80; 1 in the time tagger). Every large memory here is
dual-clock (tProc program/data memory: AXI write, core read; envelope tables:
AXI write, DAC-clock read; readout buffers: ADC write, AXI read; weights: AXI
write, ADC read), while URAM has one clock for both ports, so moving any of
them needs a clock-domain crossing in front of the memory, plus ram_style
"ultra" and output pipelining. The tProc program memory (72 bits wide, 16384
words = exactly 4 URAM) is the first candidate. Not done.

Output gate (Dave): every FPGA output to the RF-board connectors (bank 84/87
ADCIO/DACIO: SPI clocks, data and selects, board selects, bias DAC lines, the
2 MHz sync and the tProc spare triggers SPARE0-4, 27 pins) goes through an
OBUFT in `hdl/rfb_gate.v`. Enabled = `sw_en & (present | bypass)`, registered;
high-impedance after configuration. `rfb_gate_gpio` channel 1 (outputs,
reset 0): bit 0 `sw_en`, bit 1 `bypass`; channel 2 (inputs): bit 0 `present`,
bit 1 `FANFAILn_1V8`, bit 2 `OVERTEMPn_1V8`, bit 3 outputs enabled. The PMOD
headers and the CLK104 mux select stay ungated: they are on the ZCU216 itself
and the eval image drives them too. Presence: the RF main board schematic
(2024-05 and 2024-08 revisions, published on the QICK s3df page)
connects ADCIO_04 = `FANFAILn_1V8` and ADCIO_05 = `OVERTEMPn_1V8` from its fan
controller (MAX6643, 4.7 k pull-ups to 3.3 V) through an SN74AXC4T774
translator, so the box drives both high unless an alarm is raised; the stock
design does not use them. Pins AT10 (L10N) and AR10 (L10P) of bank 84 (pin
names from Vivado's package data; the ADCIO-to-pin pairing follows the stock
xdc), LVCMOS18 with PULLDOWN, so a bare board reads 0. `present` = either line
high, so one alarm does not drop the gate. Simulated (xsim, unisim OBUFT):
outputs Z after reset, Z with enable on a bare board, driven with either line
high or with bypass, Z with bypass alone. Not checked on hardware; whether an
XM655 or other card on a bare board connects anything to ADCIO_04/05 was not
checked.

Firmware identity (Dave, last version): the logic carries only a UID, in the
bitstream's USR_ACCESS word (`BITSTREAM.CONFIG.USR_ACCESS`, set by `build.tcl`
just before `write_bitstream`, so it changes no logic), read by a
USR_ACCESSE2 into `fw_uid_gpio` (channel 1: the UID; channel 2 bit 0:
DATAVALID). UID = first 4 bytes of sha256 of the compact JSON of {variant,
options, source commit}. `build.json` next to the .bit/.hwh has the rest. A
read-only build-information ROM behind AXI was written and simulated first,
then dropped at Dave's request.

Builds (commit b81a36b2, both variants in parallel, recipe as on 11-25:
EarlyBlockPlacement, AggressiveExplore phys_opt/route, post-route phys_opt):
- `standard` (UID 0x7D86A1B2): routed WNS -0.034, post-route phys_opt +0.008.
  write_bitstream then stopped on DRC CASC-31: phys_opt had put the output
  register of a two-RAMB36 depth cascade (generator `axis_sg_int4_v2_1`
  envelope memory) into the cascade while the two halves sat at
  RAMB36_X5Y47/X5Y48, either side of a clock-region boundary. New
  `fix_casc.tcl` moves such a pair to the nearest free adjacent pair in one
  clock region (here X0Y56/X0Y57; only 40 RAMB36 sites were free) and
  re-routes incrementally: WNS +0.012, WHS +0.010, DRC clean. Block RAM
  1036.5 tiles (95.97 %), URAM 1, LUT 158290 (37.2 %), DSP 2250 (52.7 %).
- `compact` (UID 0x131DF35A): WNS +0.013, WHS +0.006 with no repair. Block
  RAM 1022.5 (94.68 %), LUT 158105.
`standard` is the lab image. In both .bit files the AXSS register write
(type-1 header 0x3001A001) carries the UID. Not run on a board; DATAVALID
behaviour of USR_ACCESSE2 on this part is from the library guide only.

The machine (load about 90) crashed several Vivado runs: two out-of-context
syntheses with "librdi_*.so is corrupt", the top synthesis on exit (tcmalloc
abort), and one implementation in timing analysis (segfault). Each relaunch
of the same run succeeded; the libraries were not changed.

## 2026-11-28: late-dispatch flag, model first (branch `lab/tproc-late-flag`)

Dave's requirement: an output not delivered at its scheduled time must raise
a flag. The branch was made from `lab/lean-pilot`; `lab/box-firmware` has no
tProc change, so it was not merged. The note is `slab/notes/tproc-late-flag.md`.

- **On time.** The pop is decided on the comparator registered from
  time_abs_r = T + 1. Outputs then change at time_abs = T + 4 for trigger,
  data and wave ports (xsim). An entry needs its port_we at least 10 t_clk
  before T, and a port pops at most once per 3 t_clk.
- **Late mechanisms.** The search on the upstream rules found, and kept as
  checked examples: pushed too late, closer than the pop rate, behind a
  later entry, core paused, time stopped, time jumped, tready. Also the stale
  push after a restart, which the flag does not catch: the entry is "on
  time" in the new frame.
- **New upstream bug: double dispatch.** The trigger/data FIFO read enable is
  `time_en_r`, so a pop followed by time_en low dispatches the entry twice.
  Seen in xsim: two data tvalids for one entry. Fixed (read enable 1).
- **RTL.** `LATE_FLAG`: a per-port registered equality against a shared
  time_abs_r - 1, sticky per-type flags and the first late port in register 9
  (bits 13:11, 23:16). coreRevision 30. The library raises per round.
- **Proved.** The flag is set if and only if some dispatch since reset was
  late; no double dispatch with the fix; in the core + dispatcher model every
  accepted entry is queued or left through a dispatch, every dispatch is on
  time or flagged, and every non-accepted push sets the lost flag.
- **First vector replay.** 400 random runs from the model against the RTL in
  xsim: 4718 pops, cycle-exact agreement in all 400, flags included. The
  whole-processor bench reads REG9 = 0x009 on an on-time program.
- **OOC timing at 449 MHz.** The dispatcher alone, stock sizes:
  WNS +0.237 ns against +0.253 ns upstream, with +1597 LUTs and +103
  registers. The worst path is unchanged.
- **Off-board testing of programs.**
  - QickEmu exists only on upstream `fusesoc-hog`. It runs a port of the
    upstream tProc with the double-dispatch bug and no lab flags, and it
    models no AXI read data, so it cannot report the flag yet.
  - The lab xsim bench of the whole processor runs the real RTL in about 16 s
    per program and reads REG9 as the board would.
  - Real asm_v2 loops at 0.2 us read 0x009 (clean). At 0.1 us the 10-instruction
    body takes about 24.5 core cycles against a 21.5-cycle period, and the
    flag sets after about 69 iterations, with nothing lost. At 0.01 us and
    unrolled at 0.003 us the flag sets too.
  - A fast check needs a core timing model; it is estimated, not built.
- **Not done.** No Vivado build (another agent folds this in); the stale
  push_r fix.

## 2026-11-28: Lean pilot on the dispatcher queue (branch `lab/lean-pilot`)

A known-answer test of verification-guided development (Lean model and
random search with `plausible`, proofs) on the 11-25 queue overflow. The
note is `slab/notes/lean-pilot.md` and the code `slab/verify/tproc-queue/`.
Lean 4.36.0 was installed with elan in `~/.elan`.

- Upstream's pause logic is proved lossless in the model, which agrees with
  the 11-25 simulation. The model cannot explain the board loss either.
  The search finds the TPROC_CFG[11] = 1 loss, median 25 draws at depth 8
  (9 cycles after shrinking), but not at depth 512 with default sizes.
- Lab fix proved: no loss for any `FIFO_GUARD`, any depth ≥ 8; the flag is
  always set on a loss; nothing dispatched early. The in-flight pushes need
  G ≥ 1 with XPM and G ≥ 2 with the behavioural FIFO. The clamp to 5 is
  XPM's `PROG_FULL_THRESH` range, not latency, which corrects the 11-25
  entry's "at least 5 to cover the pushes in flight". Both latencies were
  read from the sources (xpm_fifo.sv 2024.1), not measured.
- New: the dispatcher's push register survives a core reset (cleared only
  by `c_rst_ni`). Stopping and restarting the core while a push is held
  replays the old program's entry, with its old time stamp, into the new
  program's queue. The search found it unprompted (median 10 draws, 3
  cycles). It is confirmed in xsim on the real sources
  (`slab/verify/tproc-queue/sim/run.sh`): a readout-trigger entry with time
  120844 entered the new run's queue at time 48, and the new run gave 0
  readout-trigger edges in 20 us against 29 pin edges. It affects upstream
  and the lab fix. Not fixed yet; the fix is clearing `push_r` on
  `core_rst`.

## 2026-11-30: tone player: the overlap rule (branch `lab/qick2-player`)

The lab head: "overlapping pulses should raise an error (probably a good property for
the prover)". The coordinator asked for the rule in the model and in Lean first, with the
RTL only on paper: another agent is editing `qick2_player.sv` for timing on
`lab/qick2-player-build`. No RTL file was touched and no Vivado was run.

- Statement: a pulse is one start record covering t_abs .. t_abs + dur - 1. Two pulses
  of one tone overlap when the later one starts before the earlier one's end.
  - A zero gap is legal.
  - A stop or branch does not cut a pulse.
  - Idle and hold samples are not pulses; a flat-top is one pulse.
  - Ramp segments are pulses, abutting.
  - Slot-sourced extents are taken at the compiler's bounds.
- Output: newer wins. A start ends whatever is playing, the cut pulse is not resumed, and
  nothing is summed. This is the generator's own rule, so it costs no hardware, and it
  keeps the overlap compare out of the dispatcher's start decision.
- Static check `staticOK` (Lean) and `static_check` (emulator), called by
  `compile_pulses`.
- Proved:
  - `overlap_clear_plays_all`: with the flag clear, every pulse plays all its samples;
  - `cut_sets_overlap`;
  - `static_no_overlap`: accepted tables have no overlap on any path of the block graph,
    for any slot values in bounds.
- Searched: `lake exe player overlap 20000 SEED` for 6 seeds (120,000 runs). Accepted
  programs never show an overlap fault before a late fault, flag ⇔ cut, and `owner`
  agrees with `played`. Counts are in `qick2-player-model.md`, "The overlap rule".
- Emulator:
  - the trace file was re-exported with `played` and `staticOK`, and is otherwise
    identical;
  - 8 new tests; 30 pass.
- RTL on paper: the compare already exists at stage FSD (`tabs < busy_r`), and nothing
  needs adding. Recommended: drop `OVERLAP_OK`.
  - In run 3's synthesis and routed reports no path touches `busy_r`. The synthesis list
    goes down to +0.181 ns.
  - So the +15 ps margin is not at risk.
- Dead end: the first test assumed the check reports every overlapping pair. It compares
  consecutive entries only, which is enough by monotonicity but reports only the first
  pair.

## 2026-11-30: conductor study: FPGA results (branch `lab/qick2-conductor`)

OOC place-and-route on the ZCU216 part (`slab/sim/qick2_conductor/results/fpga.txt`).

- RISC-Q as shipped: 554 MHz core-only; the multiplier takes forwarded operands straight
  into its DSPs. With the operands registered (+1 clock per multiply): 624 MHz; with
  Zicond as well: 610. Removing the forward network gains nothing; full Zbb drops to 541.
- In a system the data port must be registered both ways (address from the execute
  adder, load data into alignment): 449 MHz direct, 523 with the request registered, 618
  (604 with Zicond) with request and response registered, at +2 clocks per load/store.
  Margins 12-67 ps OOC.
- Ibex reaches only 184-211 MHz in the same harness (fails 299.52); PicoRV32 369 MHz.
- Recommendation in the note: RISC-Q without predictors, multiply operands registered,
  Zicond, ratio 1 at 599.04 MHz, registered data port, helper registers: 15-22 ns for
  routine (a), 38 ns for (c), timing reproduced exactly by the model.

## 2026-11-30: conductor study: RISC-Q variants, extensions, helper registers (branch `lab/qick2-conductor`)

Note `slab/notes/qick2-conductor-cores.md`. All measured in Verilator; FPGA jobs queued.

- RISC-Q variants generated from patches (`slab/conductor/riscq-patches/`): multiply
  operands registered (multiply +4 instead of +3), no distance-1 forward, 5 stages
  (register read in decode), and a Zicond/Zbs/Zbb plugin. Each passes RISC-Q's RVLS
  lock-step (43/43 riscv-tests + 7/7 of our ELFs) and riscv-arch-test 3.10.0 (43/43 I+M;
  Zbb+Zbs 26/26, Zicond 2/2 on the extension build). Directed-random extension programs
  pass lock-step after adding Zicond to SpinalHDL's Spike fork (patch kept).
- Clocks per decision: the speed variants cost 0-3 clocks; the 5-stage one saves 1 (taken
  branch +4 instead of +5). Zicond makes routine (c) branch-free and constant (19).
- Helper registers (`rtl/q2_helper.sv`, `sw/qick2_helper.h`): masked extract, popcount,
  parity, majority, 256-entry table, stalling reads and wait-until-time on a plain
  request/grant bus. Halve (a) and (b) on every core (RISC-Q (a) 15-24 -> 6-10 clocks).
  Self-checking bench passes in Verilator (the xsim run is still waiting for a Vivado slot).
- Timing model extended (variant table, extensions, helper block): exact on 40 random
  programs and 30 benchmark runs for each of five variants.
- RISC-Q misaligned loads/stores neither trap nor work (silent wrong data).

## 2026-11-29: conductor core candidates measured in simulation (branch `lab/qick2-conductor`)

Bench `slab/sim/qick2_conductor/` (Verilator 5.054): one core on one-cycle block RAM and a
register block (result bits, a stalling RES_WAIT read, command word with a time). Routines
in C (`sw/bench.c`): (a) 3 bits, 8-way switch, one command; (b) 8 bits, table, parity,
majority, two commands; (c) loop with a multiply, one command per pass. Clocks from
result valid to the command store, measured. Each binary is run three ways on the same
result values (results 20..60 or 100..300 clocks after the acknowledge, or 6000 with a
pseudo-random branchy loop between trials); a trial whose clocks differ between the runs
is history dependent.

- History dependent: only RISC-Q with its predictors (BTB + GShare): up to 5 clocks, in 3
  of 64 trials of (a) with GCC and 27 to 39 of 64 of (c). RISC-Q without predictors,
  Ibex (no icache, no predictor) and PicoRV32: none, in every routine and compiler.
- Clocks (GCC; clang mostly 2 to 9 more on (a)): RISC-Q 15-24 / 28 and 35 / 17-21; Ibex
  maxperf 8-15 / 21 and 25 / 10; Ibex small 10-16 / 24 and 30 / 14-15; PicoRV32 33-62 /
  93-102 and 115-124 / 47-50. RISC-Q without Zmmul pays libgcc's `__mulsi3` in (c): 118-122.
- RISC-Q verification reproduced here: their `RvTestSim` passes 43/43 (rv32ui + the four
  rv32um multiplies) with RVLS/Spike lock-step on, after building Spike (SpinalHDL fork)
  and RVLS without root. The lock-step catches a mutated SRL (made arithmetic) at once
  but not an OR made XOR, because no program ran OR on overlapping bits: it checks only
  what the programs execute.
- riscv-arch-test 3.10.0 on the generated Verilog in this bench (no Scala), against Spike's
  signatures: 43/43 (I + mul) for the four RISC-Q configurations (39/39 without M). The
  suite's macros pad with `c.nop` under `.option rvc`; on a core without C that misaligns
  the code, so the runner uses a copy with `norvc`.
- Soft division (libgcc, both compilers, `-march=rv32i_zmmul`; GCC picks the rv32i multilib
  and clang links the same libgcc): 48 signed/unsigned cases correct, 39 to 780 clocks
  depending on the operands. Ibex's divider: 7 or 42; PicoRV32's: 58 (measured here).
- Timing model `model/rq_timing.py` (RISC-Q, no predictors): every data-bus request clock
  agrees with the RTL on 40 random programs and the 24 benchmark runs. Found on the way: the
  interlock compares the rs1/rs2 fields of every instruction, so an I/U/J-type whose
  immediate bits equal the previous rd stalls one clock (performance only).
- Synthesis queued (one Vivado job at a time, after the other agents' builds).

## 2026-11-30: emulator: vectorised measurement and batched feedback shots (branch `lab/qick2-emulator`)

The coordinator's follow-on: sweeps of 10^6 windows in seconds, and feedback runs not
dominated by the Python callback. Note: `slab/notes/qick2-emulator.md`.

- `measure_all(W, ctx)`: every window of a run without feedback as one structured array
  (record fields, last cycle, bit, valid-from, slot snapshot). Loop indices come from
  index slots (a slot stepped by 1 at a level). 10^6 windows: 5 s (measured, load
  about 150; per window in Python: 31 s).
- `run_shots(n, until)`: independent shots, up to 1024 at once in C, one model call per
  round. Seeding rule: shot k of seed S draws from the stream of seed (S, k), a
  counter-based hash stream (or `default_rng((S, k))`), so a shot is identical to its
  one-shot run. 10^5 RB shots with active reset: 14 s (measured, load about 150),
  about the bit-stream speed; the callback is no longer the cost.
- Differential: batched vs one-shot on random feedback systems (`diff.py shots`), and
  `measure_all` vs per window, all backends: 0 differing (counts in the note).
- Bugs found by the shots differential: the one-shot C lockstep path numbered windows in
  measurement order, the Python one in creation order (C now numbers at creation); and
  feedback (lockstep) runs did not measure a window started before `until` that ends at
  or after it, while runs without feedback did (both lockstep loops now measure it).
- Dead ends: a numpy Generator per shot cost 0.6 s per 10^4 shots and fresh C engines
  per shot 0.5 s; replaced by counter-based streams and engines reset in place.

## 2026-11-29: fast emulator of the QICK II sequencer (branch `lab/qick2-emulator`)

The lab head's requirement: a fast emulator that simulates the processor faithfully and
efficiently. Built on `lab/qick2-player` with `lab/qick2-bias` merged (conflicts only in
the three log files, resolved by keeping both sides). Note: `slab/notes/qick2-emulator.md`.

- Package `qick.qick2.emu`: event-driven tone-player engine (pure Python and a C99 core
  through ctypes, compiled on first use; Python chosen automatically when no compiler),
  closed-form loop iterations (exact, mod 2^64 arithmetic), a system layer (tones,
  readout stand-ins with fixed result latency, result-bus feedback in lockstep in C,
  measurement hook, bias stand-in), bit-exact generator samples.
- Timing description `qick_lib/qick/qick2/qick2_timing.json` with `qick.qick2.timing`,
  a generated SV package, and a test that the RTL, reference, driver and bias defaults
  agree with it (they do).
- Differential tests, all 0 differing (measured): 100,000 Lean-generated programs, 10,000
  long random programs (103 M cycles), the 300 RTL-replayed traces and 36 examples,
  directed cases for every fault kind.
- Speeds (measured, loaded machine, one core): 10^5 RB shots with active reset and 100
  gates in 10 to 20 s (C, reference about 20 min, estimated from its rate); a 10^9-cycle
  2D sweep in 1 to 18 s; 1 s waits in microseconds; reference 6,000 to 470,000 cycles/s.
- Dead ends and bugs found while building:
  - closed-form bound on the iteration index one too large (phase D reads it one cycle
    after the closing boundary), found by the long random set; fixed.
  - C lockstep driven from Python was slower than pure Python (ctypes call per cycle);
    the lockstep loop moved into C.
  - C core first kept slot snapshots in malloc'd blocks and the FIFO as a shifted array:
    replaced by a ring buffer with inline snapshots (speed-up not measured separately).

## 2026-11-29: tone player: slot-late flag, third ramp end, CHIRP option, beside the tProc (branch `lab/qick2-player`)

The coordinator's direction (his rule choices; the lab head can overrule them): flag a
slot write too late for its iteration; a three-way ramp end if it costs no DSP; DSP as a
build parameter; integration beside the tProc as the first conductor; kE lower only if
the margin holds. No full-design build: the generator's in-design timing comes first,
and builds run one at a time.

- Rule 20. The coordinator's implicit definition ("the next iteration start of the block
  using that slot") flags writes sent early on purpose, and it cannot tell which pass a
  write is for. So the deadline is explicit: `slotAt s v T`, applied at T - kE. It is
  late (flagged at arrival, applied at once) if T < arrival + kE or if a write of the
  slot is already held. The untimed write stays and is never late.
- Checks:
  - model, spec, proofs;
  - search with 6 seeds x 5000 x 2: 0 failures, 11,108 late timed writes, all flagged;
  - emulator and tests (21);
  - RTL replay: 353 cases identical;
  - mutants: 36 of 37 caught.
- Dead ends:
  - The search RNG had a fixed seed, so repeated runs drew the same programs. Seeds are
    now an argument.
  - `Spec.idealS` compared pulses after a chain fault (1 in 3,000 draws). It was a
    spec bug, now fixed.
  - Mutant "arrival due now not queued" was caught only by chance in the old traces;
    a directed example now catches it.
- Third ramp end (continuous at the starting frequency) on the existing products;
  CHIRP parameter.
- The lab head's rule for the phase after a chirp: "what the phase would have been if
  the starting frequency had been running the whole time, i.e. sin(w0 (t - t0))".
  - It is the coherent ramp end, which is the default everywhere (the driver now
    forwards `frate`/`grate`/`rampEnd`).
  - Proved: `coherent_keeps_frame`, `chirp_start_phase`. Emulator test.
  - `chirp_check.py`, through the player RTL and the generator branch's core with
    ramps: a later w0 pulse equals an uninterrupted w0 tone in 64/64 samples. The DAC
    matches the bit model in 70/70 words for all settings. The two frame-moving ends
    differ in 64/64 samples.
  - The chirp starts at the coherent w0 phase in every setting.
- Out-of-context synthesis (synthesis only, measured):

  | Build | WNS | LUT | FF | DSP |
  |---|---|---|---|---|
  | CHIRP = 1 | +0.046 ns | 10,522 | 11,253 | 21 |
  | CHIRP = 0 | +0.071 ns | 9,528 | 10,248 | 3 |
  | KE = 14 | +0.013 ns | 10,401 | 11,261 | 21 |

  Against last round's +0.071 ns / 9,777 / 10,835 / 21:
  - The three-way ramp end costs no DSP.
  - Chirp off goes to 3 DSP, not the estimated 13: the 13 already held ramp products.
  - kE stays 16. At 14 the synthesis margin of 13 ps would not survive routing (41 ps
    lost last round).
- Place and route, out of context, CHIRP = 1 (measured, one run at a time after the
  readout job):
  - Run 1 routed at -0.073 ns (122 endpoints) in four groups: block RAM -> 48-bit
    successor add; the new hold counter's xs - 1; slot-index fan-out; the dispatcher's
    330-bit record enables.
  - Run 2 (`max_fanout` on the record valids) was worse at synthesis (-0.075 ns) and
    was stopped.
  - Run 3, after the fixes, routed at **+0.015 ns, WHS +0.031 ns**: 9,444 LUT,
    10,859 FF, 21 DSP, 12.5 BRAM. The fixes: the record payload moved to its own
    LUT-RAM FIFO (records leave in arrival order); the successor length in fabric; the
    hold counter counts one higher; `max_fanout` on `e5`.
  - Equivalent RTL: replay 358 cases identical; CHIRP = 0 replay of the chirp-free
    cases identical.
  - New examples `ex_slot_at_kE1`/`kE2` catch the held-write mutant directly.
- Integration:
  - `qick2_player_axi`: AXI-Lite tables and flags; the tProc's wave port 0 as its
    command port, conf bit 15 marking player commands, today's words passed through;
  - `make_bd.py --sg-b --player`;
  - `qick.qick2.player_drv`;
  - bench `integ_check.py`, tProc port -> player -> `sg_b_top`: 2 cases x 24 pulses,
    60/60 DAC words equal, flags and first fault read back as the emulator, with this
    tree's generator and the generator branch's latest; D = 4, T_OFF = 20.
- Dead ends, bench:
  - xsim ran for 12 minutes without output: a hang in the bench. The AXI-Lite tasks
    waited for the slave's one-cycle bvalid/rvalid after it had already passed. The
    tasks now sample it at the accepting edge. A watchdog and progress lines were
    added.
  - The passed word was first placed where it collided with a pulse's wave word:
    dropped and flagged *wave lost*, as designed.

## 2026-11-29: QICK II readout: baseline, candidates, prototype bit-exact and out of context (branch `lab/qick2-readout`)

The coordinator's brief: redesign the readout from scratch, today's blocks as the
baseline, with the generator study's method. Details in `notes/qick2-readout.md`.

- Baseline (measured, routed lab build of 2026-11-27, hierarchical utilisation):
  `axis_dyn_readout_v1` 157 DSP = FIR 122 + mixer 16 + 8 DDS 16 + control 3;
  `axis_pfb_readout_v4` 221 DSP = polyphase FIRs 128 + FFT 21 + 8 outputs x 9.
- Observation: the integrated result does not need the decimating FIR; a window sum is
  itself a full-rate matched filter. The FIR adds soft edges and far stopband only.
- Built `qick2_readout_v1`: full-rate absolute-time LO (the generator's carrier
  tables), lane sum, per-clock complex weights, 48-bit accumulators, threshold bit,
  window records with late, overlap and dropped flags and a first-fault latch.
  Full band (L = 8 real) 23 DSP; converter DDC (L = 1 complex) 11 DSP per tone.
- xsim: bit-exact against `ro_model.py` in configurations A, A0, B, B0, B2 (measured).
  Mutants: first campaign 11 of 13 caught. One miss was a harness defect (X values
  crashed the checker instead of failing it; fixed). The other needed a threshold exactly
  at I (added). Rerun: 13 of 13 caught.
- Out of context at 307.2 MHz, synthesis (measured): A WNS +1.191 ns, 4876 LUT, 23 DSP;
  B with 8 tones WNS +1.223 ns, 10408 LUT, 88 DSP.
  A placed and routed (measured): WNS +0.954 ns, WHS +0.025 ns, 4750 LUT, 5445 FF,
  23 DSP, 5 BRAM tiles. 299.52 MHz follows (period 84 ps longer; not run).
- Latency, last input word to result bit: 12 clocks (39.1 ns) for A, 10 (32.6 ns) for B
  (pipeline, checked in the bench). Today about 0.3 us (estimate).
- Numerics (model): gain error below 1 ppm, phase offset 3 urad (shared with the
  generator's carrier), rounding noise as predicted; boxcar windows reject far
  interferers 30-50 dB less than today's FIR, tapered weights recover it.
- Found upstream: `ctrl_dyn_ro_v1.sv` stalls its configuration queue for 2^32 cycles
  when a word has nsamp <= 2 (xsim reproduction; the library always sends 3).

## 2026-11-29: tone player, expander and dispatcher: timing met at 599.04 MHz (branch `lab/qick2-player`)

The coordinator's direction (his rule choices; the lab head can overrule them): split
the player into an expander with no absolute time in its decisions and a dispatcher
that starts resolved records on time; every notice "K cycles ahead"; then a fourth
synthesis pass and one full run with a relaxed gate; then the chirp ramp-end change.

- Built: model rule 19 (Lean Model, Spec, Proofs, Break, Gen, Main; emulator; tests)
  and the RTL rewritten on one clock. Leads (cycles / ns): kE 16 / 26.7, K = dlead =
  cnotice 24 / 40.1, word read 8 / 13.3, pipeline 12 / 20.0, lmin 6 / 10.0, lookup
  block >= 8 / 13.3. Minimum gap after a branch 0; fixed chains gapless. Feedback, bit
  to DAC word: 64 cycles / 106.8 ns (fifth version 53 / 88.5).
- Checks: `player search 3000` 0 failures, incl. new "no flag-free run differs from the
  intended schedule" (1666 + 374 flag-free runs, 0 differing); (c) searched, no longer
  proved (`every_cycle` was about the old machine). Replay 346 cases identical (also with
  commands 9 early); gen_seq bit-exact; 16 emulator tests pass.
- Synthesis only (xczu49dr-2, measured): s1 -1.445, s2 -0.237, s3 -0.556 (two self-made
  regressions: dur - 1 in front of a multiplier, the fifth version's lesson again; a
  block-RAM output written straight into LUT RAM), s4 +0.074 ns (decisions of phases A
  and B registered a cycle ahead, legal by rule 18; short-notice flag merged a stage
  later in the same cycle's order).
- Place and route of s4, once, niced, alone (phys_opt with replication): -0.132 after
  placement, -0.050 after phys_opt, **-0.014 ns after routing** (5 endpoints, one path:
  arriving command's time minus kE + 1 into the queue slot, 49-bit subtract, not a
  recurrence). 9,418 LUT, 11,208 FF, 13 DSP, 12.5 BRAM tiles. 594 MHz as placed.
- Chirp `toFrame` now continuous at the FINAL frequency (q = floor(frate tri(dur)/R) -
  dF (t_abs + dur)); model, emulator (new rf = 16 down-chirp test), RTL (two more
  products); traces re-exported; replay identical.
- That path fixed (x formed at the input register), then the final RTL (with the chirp)
  placed and routed once more: **WNS +0.030 ns, WHS +0.030 ns, 0 failing endpoints at
  599.04 MHz**; 9,185 LUT, 11,205 FF, 21 DSP (+8 for the chirp products), 12.5 BRAM
  tiles. Post-synthesis +0.071 ns.
- New searched property (Main `searchMisc`): every late start is preceded by a late
  fault of another record at an earlier cycle (9186 late starts, 0 not preceded); it
  settles the 8-bit late-compare mutant as observationally equivalent (argument in the
  RTL note). The compare is kept: it is the spec's definition and the only check of a
  dispatcher that starts late without a gap.
- Mutants (final RTL, about 90 min niced): 32 of 33 caught after retargeting five that hit dead or
  check-only logic (or did not compile) and adding `ex_cmd_clears_counters` for the loop-counter
  clear; the 33rd (8-bit late compare) is observationally equivalent by the searched property.
- Dead end: the first mutant run (on the s3 commit) was stopped after 10 of 32 to run
  the place and route alone; the run on the final RTL replaces it.

## 2026-11-29: tone player, half-rate control; three synthesis-only runs (branch `lab/qick2-player`)

The coordinator's direction (his rule choices; the lab head can overrule them): the
control at half rate, two schedule entries per slow cycle, one clock domain or a
phase-locked half clock, at most one block boundary per slow cycle, leads in fast cycles,
close the uncaught notice mutant; up to three synthesis-only runs, one full run only with
0.3 ns to spare.

- Built: model rule 18 and time-stamped commands (`startAt`, notice 6, `short` record at
  arrival when less) in Lean (Model, Spec, Proofs, Break, Gen, Main) and the emulator;
  RTL rewritten on `clk2` (phase-locked half clock; argued over a clock enable in the RTL
  note) with a fast-clock serialiser. New Lean theorems `startCmd_rdy`,
  `short_at_arrival`, `pair_notice` (6 suffices for either parity; 5 does not).
- Leads (fast cycles / ns): decision 8 / 13.4, notice 6 / 10.0, minimum block (fixed,
  loop) 6 / 10.0, time-offset 6 / 10.0, iteration >= 2 / 3.3. Feedback: bit to DAC 53
  cycles / 88.5 ns (was 48 / 80.1); gen_check offset 45 (was 41).
- Replay: 345 cases identical (93 runs with `startAt`, 106 short records, 268 events two
  cycles apart); gen_seq bit-exact; 15 emulator tests pass; `player search 20000` 0
  failures.
- Synthesis only (xczu49dr-2, measured): h1 -1.515 / h2 -1.198 / h3 -0.964 ns on clk2;
  h3 22,207 LUT, 13,023 FF, 13 DSP, 26 BRAM tiles, serialiser +0.330 ns, fast clock
  -0.061 ns (a ramp DSP path). Gate not met, so no full run. Dead end noted: the
  pair's event decision is 15 LUT levels; next would be to decide it a pair ahead.
- Mutants: 25 of 26 caught (about 1.5 h, niced). Not caught: "odd-cycle decision's lead
  counted from the even cycle" (`dlc` D_LEAD - 2 instead of - 1). Equivalent, by
  argument not proof: the end is always decision + 8, so of the same parity, and for an
  odd decision the odd readiness (dlc <= 1) is reached in the same pair either way.

## 2026-11-29: tone player, one-port tables and fixed notice; three synthesis-only runs (branch `lab/qick2-player`)

The coordinator's direction after the 2.3 ns miss (his rule choice; the lab head can
overrule it): one registered read port per table, a minimum block length so successors
are fetched during the block, lookup reads after the decision with whatever lead that
needs, shallow registered decisions; synthesis-only iterations (up to three) gated on
<= 7 logic levels before one full run.

- **Model**: rule 17 (`Cfg.lmin` = 4: a fixed or loop link is taken no earlier than lmin
  cycles after the last iteration was entered; shorter is late), dlead default 7.
  Proofs: the dense-chain theorem now needs fixed blocks at least lmin long and carries
  "went = base". `player search 20000`: 0 failures. Emulator: the same rule; the table
  builder refuses short fixed/loop blocks. Tests 13 pass (new: minimum block length).
- **RTL**: four one-port BRAM tables; block-table port shared by fixed slots and
  command-word reads into a store by id; registered cnt+1; parallel sums; the
  entry-time decision taken a cycle later (hence D_LEAD 7, not 6). Leads: command
  notice 5 (8.3 ns), D_LEAD 7 (11.7 ns), L_MIN 4 (6.7 ns), slot wait 4 (6.7 ns).
- **Checks**: replay 336 cases identical at command lead 5 and 9; mutants 21 of 22 caught; not caught: "command started before
  its word is read" (no case has a word still unread at the command's time; a bound on
  block-table port steals against the 5-cycle notice is open);
  candidate B bit-exact (gen_seq).
- **Synthesis only** (measured, post-synthesis): s1 7.9k LUT, WNS -1.73 ns, 14 levels
  (successor loop test through the counters); s2 8.2k LUT, -1.06 ns, 11 (ramp product
  out of the DSP registers fixed); s3 8.5k LUT, 7.1k FF, 14 DSP, 12 BRAM tiles, 0 URAM,
  **-0.86 ns, 12 levels** (35-bit slack and elapsed-time sums behind the "entered"
  select; 48-bit command compares against t). Over the 7-level gate after three
  iterations, so no place and route. Reports stay in the scratch directory (they carry
  the hostname).
- **Dead end**: 6-level paths already miss by ~0.6 ns at this stage, so reaching 7 levels
  would not close 599 MHz by itself. View recorded in the RTL note: run the control
  stage at half the generator clock with two entries per cycle.

## 2026-11-29: tone player, control counters, lookup width, first out-of-context run (branch `lab/qick2-player`)

The coordinator asked for two things: control arithmetic no deeper than about 6 levels,
and a lookup-width parameter. Then one out-of-context run.

- **Model** (two new rules, plus `lw`):
  - an entry with a time-offset slot starts no earlier than tlead = 4 cycles after its
    iteration is entered;
  - a lookup bit counts if written since the iteration was entered (it was: since its
    scheduled start; this differs only for a late iteration);
  - `lw` (0..4) is the lookup width; with lw = 0 a lookup stops the chain.
  The proofs were rebuilt. The search (20000 draws) has 0 failures.
- **Emulator and tests.** The emulator follows the model; traces were re-exported. A new
  test covers the time-offset lead. The sweep test's minimum delay is now 3.
- **RTL changes:**
  - relative counters (`r = D - t - 1`, `el = t - base`, `rel = el - snap`) and per-candidate
    precomputation;
  - block RAM for the schedule (streamed, 4 entry copies in the block word) and the pulse
    table;
  - slot snapshot in 2 stages;
  - pipelined products (P_OUT 16);
  - `LW` parameter.
- **Replay and mutants.** The replay of 320 runs at LW 4/2/0 plus 15 examples, with
  commands 2 and 7 ahead, is all identical. All 17 mutants were caught. The
  stream-queue mutant needed a new example, `ex_stream_wait`; random runs never fill the
  queue.
- **Generator check:** 768/768 bit-exact, offset 41.
- **Out-of-context run (measured, after synthesis only):** 137k LUT, 77k FF, 14 DSP,
  14 BRAM tiles, 0 URAM; **WNS -2.323 ns.**
  - The block table (an array of structs) was built from 70k FF, not LUT RAM.
  - The worst path is the serial phase chain A -> B -> C into the stream queue (13 LUT
    levels), not arithmetic.
  - Stopped at opt_design. Placing that would take hours and measure the wrong design.
- **Next:** the block table as a plain vector; flatten the phase chain into registered
  flags and final muxes. Then rerun.
- The run used `scratchpad/ooc`, which the generator agent had used before. Its
  `vivado.log` there was overwritten; its `.rpt` files are intact.

## 2026-11-29: tone player, fixed decision lead and registered tables (branch `lab/qick2-player`)

The coordinator chose this (the lab head can overrule it). A lookup is now decided
`dlead` cycles before the block's scheduled end. It uses result bits written in
[iteration start, decision]. If any bit is missing, stale is set at the decision; if the
decision itself is late, late is set. Fixed links are unchanged.

- **Model.** The decision is a new phase D, with `ready` for the boundary. `tri` gets a
  compiled closed form through a proved `@[csimp]` lemma, so exports with 32-bit slots
  now run. Changed files: Model, Spec, Proofs, Break (new examples) and Gen/Main (random
  dlead from 1 to 4; RTL exports have no start command before cycle 2).
- **Search.** 20000 draws with 0 failures (numbers in the model note).
- **Emulator and tests.** Both follow the model; the trace file was re-exported. The
  active-reset test now expects the decision at 37, and a test was added for the edge
  case (written at 37 counts, at 38 is stale).
- **RTL.** D_LEAD = 3, the smallest value that reads each table in its own stage:
  result bits to target address, then the target table, then the block table. No table
  is read and used in one cycle:
  - entry words carry a copy of the pulse's time offset;
  - block words carry copies of their first two entries;
  - the schedule has two read ports;
  - successors are read when a block is entered;
  - the queued command words are read ahead.
  A command must arrive 2 cycles before its time.
- **Replay.** 334 cases (four configurations, including D_LEAD = 5 and SW = 32), with
  commands 2 and 7 cycles ahead: all identical. The generator check is unchanged
  (768/768 bit-exact). 13 of 13 mutants were caught.
- **Cost.** 3 cycles (5.0 ns at 599 MHz) from result valid to the conditional pulse.
- **Logic depth (estimates, not measured).** The table stages are about 3 levels each
  and the successor reads about 6-7. The critical path is now the control stage's 48-bit
  time arithmetic, about 12-16 levels.
- **Resources.** The block table now needs 7 read ports, about 5.9k LUT in distributed
  RAM.

## 2026-11-29: QICK II tone player in SystemVerilog, simulation (branch `lab/qick2-player`)

Proposal section 8 step 2. Note: `slab/notes/qick2-player-rtl.md`. xsim only; no synthesis.
- `firmware/ip/qick2_player_v1/src/qick2_player.sv`: one tone, the model's rules cycle for
  cycle. Control stage = model cycle t; start record, all records, flags and first fault at
  t + 6. Schedule (synchronous, read one entry ahead) and pulse values (2-cycle read) are
  registered memories; block table (with a copy of each block's first entry), lookup
  targets and each pulse's time-offset field are asynchronous, because the model enters a
  looked-up block and starts its first entry in the cycle of the decision.
- Replay (`slab/sim/qick2_player/replay.py`), record for record and flag for flag:
  320 Lean-model runs in 4 build configurations (13,751 records, 7,875 starts, 160 with a
  flag) and 11 worked examples from the emulator (RB with a pulse on every clock for
  10,000 cycles, active reset, nested sweep, chirps, flagged-when-due cases): all identical.
  Same cases with every start command sent up to 7 cycles ahead with its time: all identical.
- Mutants: eight one-line bugs in the RTL, replayed on 170 cases: seven caught at once
  (7 to 35 failing cases each). The eighth, the late compare on 8 bits of time, passed
  everything: a pulse late by a multiple of 256 with no earlier fault never occurred. A
  directed example (`ex_late_256`: an entry pushed back exactly 256 cycles by the previous
  entry's time-offset slot, inside the block) now catches it; the RTL passes it.
- Differences found: none in the final replay. The model note's rule 5 said bits valid in
  [base, D]; the model (and now the RTL) read them when the end is taken, so [base, t]:
  note corrected. The export gained a mode with fixed build parameters and one start per
  cycle (default export unchanged). The model cannot export slot durations near 2^32
  (unary `tri` overflows the stack): the wide configuration uses SW = 12.
- Into candidate B (`gen_check.py`, `cand_gen_core` behind a whole-clock adapter):
  back-to-back pulses, four frequencies, a virtual Z, a phase offset: 768 of 768 samples
  bit-exact against emulator records x `numerics.cand_rtl_output`, 31 cycles from control
  stage to DAC word. A pulse at sub-clock offset 5, 40 samples: 48 samples differ, as the
  generator plays whole clocks. B has no ramps (not compared). What it needs for sample
  resolution and ramps, with estimates: the note's table.
- Estimated (from the code) ~4.5k LUT, ~4.5k FF, ~13 DSP, 5 BRAM/URAM per tone. The
  one-cycle lookup chain is long (rough 20-30 levels): the model's same-cycle lookup rule
  probably cannot run at 600 MHz; options (decision lead, prefetched successors, slower
  clock) are listed as an open point.

## 2026-11-29: QICK II tone player, rules model and emulator (branch `lab/qick2-design`)

Proposal section 8 step 1, including section 2a (ramps; slots stepped per loop level).
Write-up: `slab/notes/qick2-player-model.md`. No hardware.
- Lean 4.36 model of one tone player (`slab/verify/qick2-player/`): pulse table, schedule
  with per-entry times, blocks with repeats, loop levels and next = stop / fixed / lookup
  on up to 4 result bits / counted loop; frames; slots = base + per-level accumulated
  steps; per-sample frequency and gain ramps; sticky late / overlap / stale / underrun
  with the first fault latched. Rules the proposal leaves open are chosen and listed
  (15 of them) in the note.
- Proved (no sorry): flags exactly summarize the faults in the log; never early; at most
  one start per cycle; a dense self-linked block starts a pulse on every cycle for ever
  with no flag; the run depends only on loaded tables and inputs so far; start phase and
  every sample of a ramp, with the per-clock additions equal to the closed form; slot
  value = base + sum step x counter.
- Searched against an independent "intended schedule" (20000 draws each of clean-biased and fault-injecting tables: 16885 fault-free schedules with no flag and identical starts, 22117 faulty with a flag at most 10 cycles after the intended fault, 0 failures; 2000 dense 1000-cycle runs with a start every cycle; 270030 pulses in the phase test).
- Found by a diagnostic on the search: late block ends and late commands were flagged
  only when they resolved, so a block waiting on an entry far past its end, or a command
  behind an endless chain, was silent indefinitely. Now flagged when due.
- Python emulator `qick.qick2.player_emu` replays 300 exported model runs record for
  record; worked examples: 10000-cycle RB-like sequence with a pulse every clock, active
  reset by lookup with no conductor, nested delay x frequency sweep with no commands, chirp
  against the closed form.

## 2026-11-29: bias player built and simulated (branch `lab/qick2-bias`)

Dave approved the bias player for current and future hardware. Built for today's box in
simulation only (xsim 2024.1; no synthesis, no board): `firmware/ip/qick2_bias_player_v1/`,
model `qick.qick2.bias_emu`, bench `slab/sim/bias_player/`. Note section 7.

- Grid: 8 DAC slots of 1.339 us plus a readback slot that carries both frames of a read at
  13.44 MHz (FSDO = 0 allows 15 MHz on read): **16.07 us, 62.2 kHz per DAC**, not the 12.05 us
  of the design. Without readback 10.71 us. One bus per DAC is a parameter change (2.08 us
  with a 56-T slot, kept under the DAC's default 0.5 MHz update rate).
- 17 cases pass; DAC updates (496), registers, flags and first faults agree exactly with the
  model. Measured at the DAC models: SYNC high 111.6 ns between slots, every SPI minimum met
  (tightest: read-out SCLK high/low 37.2 ns against 33 ns). Two deliberate RTL bugs and one model bug are caught.
- Rules I had to choose: a DAC is driven only after adoption (readback or supervisor
  declaration), so reset sends nothing; reset waits for a frame in flight; stop freezes,
  program end lets ramps finish; handing the bus to Linux invalidates every DAC; grid counted
  from the player's reset, with its absolute phase readable.
- Estimated 7.3k FF, 3k LUT, 1 BRAM36 from the code (FFs dominated by per-DAC registers;
  LUTRAM would cut it). Timing at 430 MHz not tried; the 44/48-bit stages will want splitting.
- Library, three separate commits, unit-tested against a fake SPI, not run on a board:
  CONFIG1 = 0x000E00; `send_m` waits for `IPISR.DTR_Empty`; bias start-up holds the present
  code of a configured DAC (`bias_init='zero'` restores 0 V).
- Dead end: `slab/sim/bias_player/numbers.py` shadows the standard `numbers` module for any
  script run from that directory (numpy fails to import); `cases.py` drops its own directory
  from `sys.path`.

## 2026-11-29: real-time control of the 20-bit bias DACs (branch `lab/qick2-bias`)

Dave (IDEAS A21): the bias DACs are used only as DC sources set from software; they should be
rampable in real time. Desk study, no board: `slab/notes/qick2-bias-realtime.md`, arithmetic
in `slab/sim/bias_player/numbers.py`. Sources: the TI DAC11001A data sheet (SLASEL0B, read in
full), sheet 4 of the public main-board schematic (900 dpi), the public `qick_rf216_v2.hwh`,
the rfbv2 block design, and the library.

- Today: Linux drives `axi_quad_spi`, with SCLK 100 MHz / 16 = 6.25 MHz (from the hwh) and 32-bit
  frames of 5.12 us. All eight DACs share one bus through 8:1 bus switches (S0-S2); LDAC is
  grounded and CLR is a constant 1. Python latency was not measured.
- The output stage is the real limit: 49.9 ohm plus the DG469 into 1.0 uF at each SMA, a 3 kHz
  filter with tau = 53.5 us. The slope is limited by the amplifier current into 1 uF (about
  10-30 V/ms; the current was not found). Switch off, or SWEN undriven (4.7 k pull-down), grounds
  each output through about 100 ohm.
- Proposed: a bias player on the tProc timing clock. 26.88 MHz SCLK, 36-SCLK slots, 8 DAC slots
  plus 1 service slot, giving 83 kHz per DAC on a 12.05 us grid (747 kHz if one DAC gets every
  slot); ramps by addition; clip and slew limits that only Linux can set; hold on stop; a frame
  only when the code changes. Estimated cost: about 1.5k LUT, 2.5k FF, 2-4 BRAM.
- Covered: flux sweeps, slow ramps, modulation to about 300 Hz (1 kHz with calibration),
  drift feedback. Not covered: kHz-100 kHz raster lines and simultaneous updates. Those
  became ten hardware requests.
- Found: the library sets LDACMODE = 1 although LDAC is grounded (the data sheet asks for 0);
  `spi.send_m` does not wait for the frame before raising chip select. Both are in
  UPSTREAM-LOG as B22 and B23.

## 2026-11-29: QICK II proposal, draft 2 (branch `lab/qick2-design`)

`slab/notes/qick2-proposal.md`. Written after reading Sandia's Octet papers
(arXiv:2207.14357, 2305.02311, 2104.00759; gateware not public), FIREQ
(arXiv:2608.29399; firmware repository private, only .bit/.hwh public), and the
Zurich Instruments and Qblox sequencer documentation. Changes from draft 1: the
unit is a tone with its own player (no channel grouping by qubit); three tables
per tone (pulse, schedule, block); frame registers; branch by lookup on a result
bus; channel kinds as build parameters; tProc v2 as the first conductor on the
ZCU216. Nothing built.

## 2026-11-29: QICK II generator, baseline and candidates (branch `lab/qick2-generator`)

Dave asked for the generators to be designed from scratch, with today's as the baseline.
Note: [notes/qick2-generator.md](notes/qick2-generator.md). Files: `sim/qick2_generator/`.

**Baseline (measured on the 2026-11-27 routed checkpoint)**
- `sg_v6`: 83 DSP, ~6.2 k LUT, 32 RAMB36 of DDS tables plus 16-64 for the envelope.
- `int4`: 91 DSP. `mixmux8`: 176 DSP, 64 RAMB36.
- The generators use 1509 of the build's 2049 DSPs. Sixteen full-speed v6 channels would
  need more block RAM than the part has.
- Worst generator path (+3 ps): the per-lane `pinc*i` adds.

**Baseline (simulated in xsim)**
- The v6 control block plays 2-cycle pulses back to back and hangs on 1.
- The int4 block hangs on 2: its count compare reads the previous word's `nsamp`.
  That is where the library's minimum of 3 comes from.

**Baseline (model)**
- The product path reaches only half of full scale: −6 dB range and SINAD for every
  arbitrary pulse.
- Both bit-slice floors bias the output by −0.5 to −1 LSB16. That is far too small to
  explain the 0.0023 FS floor seen on RF boards.

**Candidate B** (stateless: phase from absolute time, own quarter-wave tables with a LUT
Taylor correction, 3 DSPs per lane, URAM envelope, pulse table)
- RTL matches the numpy model bit for bit over 640 words, with a new pulse on every
  cycle.
- One out-of-context run at 599.04 MHz, niced on a loaded machine: 51 DSP, 6.7 k LUT,
  14 RAMB36, 8 URAM. WNS −132 ps (77 endpoints), all in the Taylor partial-product stage;
  the fix (an extra pipeline stage) is known and was not run.
- A first run mapped the DSP cascade badly and was stopped after synthesis.
- Third run, with the correction ROM in LUTs and the Taylor product split over one more
  cycle: still bit-exact, 51 DSP, 7.3 k LUT, 8.0 k FF, 10 RAMB36, 8 URAM, WNS +9 ps,
  latency 27 cycles. Not yet the +100 ps target.
- Added an estimates-only scaling section: 24 and 32 lanes, a device with about 2,250
  DSPs, and the option of a lower rate with the converter's interpolation and NCO.

**Recommendation**: prototype B. Candidate A (today's datapath with a new issue stage)
is the fallback.

**Sample resolution, ramps and baseband (Dave: sample-resolution start and length required; chirps wanted)**
- `gen_model.py` first, then `cand_gen_core` rewritten as event-driven, with three build
  options:
  - SR: sample-resolution start and duration, a second pulse state for two pulses in one
    clock, a banked envelope with per-bank addresses and a rotate, and the true
    last-sample hold;
  - RAMPS: frequency and gain ramps in the player model's convention, exact, plus the
    ramp-end report q;
  - BB: baseband, gain-exact landing.
- xsim: six configurations bit-exact over 960 clocks (lane offsets, 10 ns stepped by one
  sample, shared clocks, dense, chirps, landing). Two RTL bugs were found and fixed.
- One OOC run with SR + ramps: 59 DSP, 20.0 k LUT, 26.6 k FF, **+90 ps** (target 100,
  measured).
  - The envelope mapped to BRAM because of the write mode (fixed in source, not run).
  - Worst paths: the quadrant fold pulled into the DSP, and the rotate select fan-out.
- Latency 30 / 33 / 35 cycles (base / SR / SR + ramps) from command. The drop-in now
  matches v6 with EXTRA_LAT = 0.

**Drop-in block for the ZCU216 (Dave: build what can be tested now)**
- Fourth OOC run, with the correction add split and `Phi` held in 4 copies: bit-exact,
  51 DSP, 7.2 k LUT, 8.4 k FF, 10 RAMB36, 8 URAM, **WNS +169 ps** (measured), latency 28.
- `firmware/ip/axis_sg_b_v1`: B behind v6's ports (AXI-Lite, s0 envelope load, s1
  160-bit wave word, m_axis). It adds the tProc time-zero event over a toggle
  synchroniser, and an output delay that makes its latency equal to v6's.
- xsim, the same envelope and 11 wave words through v6 (ideal DDS model) and through B:
  - same latency; pulse words within 2 LSB16, mean +0.93 (v6's floors);
  - exactly 2× with full scale;
  - v6's idle "last value" is the second-to-last word's sample, a v6 bug.
- `make_bd.py --sg-b` (written, not built) puts it on channel 0. Driver `AxisSgB`, asm
  entries, and `slab/tests/test_sg_b_driver.py` (passes; a program compiles identically
  for v6 and B).

## 2026-11-29: QICK II sequencer, design draft 1 (branch `lab/qick2-design`)

Dave's direction: design the best core we can, without backwards compatibility as a constraint, to last. Draft:
[notes/qick2-sequencer.md](notes/qick2-sequencer.md). Per-channel schedule players, RISC-V conductor(s) programmed in
C with the standard toolchain, one time base, sticky late/lost flags, declarative sequences as the user layer, a
Lean model as the reference for emulator and firmware. A proposal only; nothing built.

## 2026-11-29: readout chain timing limits and trace capture (branch `lab/readout-limits`)

Dave: many very fast readouts may hit buffer overflows or timing issues; and
later, what an "oscilloscope mode" would take. Reading of the RTL and library
for the stock and lab ZCU216 tProc v2 designs, plus an xsim bench of the
buffers' capture FSMs (`slab/sim/readout_limits/`, ideal clocks 430.08 /
307.2 MHz, trigger through the 2-flop synchroniser). Full write-up:
`slab/notes/readout-limits.md`. Nothing run on a board.

Simulated (`avg.sv`, `buffer.sv`):
- A trigger while a window is open is ignored: the open window keeps exactly
  L samples and its start; the second trigger leaves no entry and no flag.
- Minimum spacing of rising edges L + 4 readout cycles (decimated L + 2). At
  13.57 readout cycles for L = 10 (19 tProc cycles) every other trigger is
  lost, because the readout-clock spacing alternates 13/14: the safe rule is
  L + 5.
- Memory full: both memories wrap and overwrite from address 0, silently
  (20 windows into 16 entries; 100 samples into 64).
- Latency: window sample 0 is 3 readout cycles after the readout edge following
  the trigger's tProc edge, at all 28 phases of the common period.
- A trigger held high 100 cycles gives one window.

Read, not simulated: the streamer's overflow test precedes the DMA (an
overwrite during the transfer is missed) and uses readout 0's size for every
channel; `read_input` never checks the input port's "new" bit; readout
configurations are not checked against open windows; the feedback FIFO path is
independent of the host DMA; the DDR4 writer can drop samples under
back-pressure (broadcasters without tready). Logged as B14-B18 in
`UPSTREAM-LOG.md`.

Traces today: decimated buffer 13.3 us (ro 0, 1), 26.7 or 107 us (PFB
outputs); MR buffer 3.33 us at 2457.6 MS/s, ro 0 or 1 only; DDR4 buffer 4 GB,
one readout at a time, one record per arming. `acquire_decimated` averages
across rounds in software, one program run per round (estimated 1-3 ms on the
board, 10-30 ms through Pyro). No multi-channel streaming-to-RAM firmware
exists in this repository or on any upstream branch (searched all 19).

Estimates to measure on a board first: streamer loop time (sets the
sustained readout rate), `acquire_decimated` time per round, feedback latency,
and whether any trigger phase is metastable on a given build (sweep the
trigger time by single tProc cycles and look for a one-sample spread).

## 2026-11-28: frequency-planning module `qick.freqplan`

Dave asked for library functions that say where images land, which bands
alias into the readout band, and which frequency ranges are bad, without
making the library hard to use. Added `qick/freqplan.py` (stdlib only, works
from a saved `QickConfig`): `gen_images`, `ro_aliases`, `check_freq`,
`bad_ranges` + `describe`, `compare_plans`. Results are plain dicts; every
issue says whether it rests on exact arithmetic or an estimate. Usage and
limits in `slab/notes/freqplan.md`; 18 tests in `slab/tests/test_freqplan.py`.

The physics and default margins (±50 MHz at Nyquist edges, ±10 MHz at narrow
spurs) are those of the clock-plan study (branch `lab/clock-plan`). Checked
against `clock_plan.py` on today's plan (testbench config, tProc core set to
215.04 MHz): identical masks in 3-6 GHz and 0.05-1 GHz after allowing for two
slips found in the study script (one clock harmonic beyond `--harm-max`
counted; `aliases()` misses h - k fs for harmonics above the ADC rate). In
5-8.5 GHz `freqplan` gives 63.0 % clean against the study's 56.5 %: it checks
only the generator's own DAC tile and only images below 10 GHz.

New finding from the model: in the study's family (DAC fs = 4 x ADC fs) the
DAC image fs_dac - f lands exactly on the readout's digital frequency for
every f. It is coherent with the tone (a fixed IQ offset, like a leak), so it
is reported as `info` and not counted as bad, but the readout's analog filter
should still reject fs_dac - f.

Measured example used as a test: ADC at 2457.6 MS/s, 6950 MHz appears at
422.8 MHz, and so do 5338.0 and 7795.6 MHz.

Follow-up (quieter output): `describe()` now lists only exact-arithmetic
ranges (warning, error) and counts the estimated spur locations in one line
(`detail=True` lists them); `estimates=False` on `check_freq`/`bad_ranges`
keeps only exact issues. Clock harmonics are counted to order 5 per clock by
default (`harm_order`; 0 = the study's rule): no measurement says which are
visible, and an ideal square wave's n-th harmonic is 1/n of the fundamental.
5-8.5 GHz on the testbench config: 68.4 % clean (57.8 % with every harmonic to
3 GHz), 92.6 % ignoring estimates. The two clock-plan slips are now fixed on
`lab/clock-plan`.

## 2026-11-28: clock-plan study corrected

Two slips in `slab/tools/clock_plan.py`, found while cross-checking it against
the new `qick.freqplan` module (branch `lab/freq-check`): one clock harmonic
above `--harm-max` was counted, and aliases h - k fs of harmonics above the
ADC rate were missed. Fixed; Tables 7-11 and 13 of `slab/notes/clock-plan.md`
regenerated. Today's plan: 67.3 / 94.6 / 56.5 % -> 61.5 / 96.5 / 59.0 % clean
(0.05-1, 3-6, 5-8.5 GHz); N39+N37 and N39+N37+N38 unchanged; recommendation
unchanged. Added to the note: in every family plan (DAC fs = 4 x ADC fs) the
DAC image fs_dac - f folds onto the readout frequency for every f; coherent,
so a fixed IQ offset, but the analog filter before the ADC must reject it,
and the XM655 card has no high-pass that would.

## 2026-11-28: clock-plan study for a future ZCU216 firmware

- Question (Dave): which clocks make the generator, readout and tProc
  domains integer or small-rational multiples, with several plans selectable
  from software to move the bad frequencies.
- Result: one family from the stock 245.76 MHz reference, changing only the
  tile PLL feedback divider N:
  - B = 7.68 N MHz; DAC 32 B, ADC 8 B, G 2 B, R = I = B;
  - tProc T = 1.5 B, C = B/2;
  - primary N = 39 (DAC unchanged, ADC 2396.16 MS/s, T 449.28 MHz), alternates
    N = 37 and 38;
  - common period 3 tProc cycles instead of 28.
- Note and tables: [notes/clock-plan.md](notes/clock-plan.md). Script:
  `slab/tools/clock_plan.py` (stdlib + numpy).
- Datasheet values: DS926, PG269, UG1437, TI datasheets and the embeddedsw
  `rfdc` driver, fetched from the web. The DS926 URAM table rendered badly:
  check its column mapping against the PDF.
- Found while reading:
  - The `clk_core` MMCM is fed by DAC tile 2 and reset only by `pl_resetn0`.
  - So `configure_sample_rates()` on DAC tile 2 may leave the tProc core in
    reset (untested).
  - The full-speed generator clock (WNS +3 ps), not the tProc, limits timing
    in the 2026-11-27 build.
- Not done: any build or measurement.

## 2026-11-28: lab version numbers and release notes in the package

At Dave's request, lab releases are numbered `<upstream>.<lab>`: the first is
`0.2.450.1`, the same library code as the earlier tag `slab-0.2.450-1`. The lab
number lives in `qick_lib/qick/LAB_VERSION`, so upstream's `VERSION` stays
untouched and syncs do not conflict; `__init__.py` and `setup.py` append it
(checked: `qick.__version__` and the built wheel both read `0.2.450.1`). Dave
also asked that the library always ship with a description of the firmware it
goes with: release notes (`LAB_RELEASE.md`) and a manifest of lab firmware
builds with their sha256s (`lab_firmware.json`) are package data, read with
`qick.lab_release`; `identify(bitfile)` names the build a file came from.
Counter rule chosen: it restarts at 0 on each new upstream number (the sync
script does this), so `.0` always means unreleased. Not yet done: the firmware
itself does not carry the version (a constant register or the bitstream's
USR_ACCESS word would let the library read it from the loaded image).

Variants (Dave: a main lab version plus variants people can customise):
firmware variants are named presets of the lab design generator, on `main`;
code variants are `variant/<name>` branches that merge `main` in and label
their version `+<name>` through `qick_lib/qick/LAB_VARIANT`. Rules in
`slab/README.md`.

## 2026-11-27: rfbox 0.3, deterministic filter settings (branch `lab/rf-driver`)

Asked for directly: filter settings must be deterministic. Against the fake
box only. 68 tests in `slab/tests/test_rfbox.py`, 203 in `slab/tests/` pass;
both files parse with the 3.8 grammar.

- Explicit form `{hpf: step|null, lpf: step|null}` is canonical, accepted
  everywhere and reported everywhere. Frequency requests are resolved by one
  rfbox rule ("never narrower": high-pass highest corner at or below the
  lower edge, low-pass lowest corner at or above the upper edge, lower band
  preferred in overlaps as far as the result stays monotone). This replaces
  the nearest-step rule of 0.1/0.2. Checked on a 2.5 MHz grid from 0.5 to
  20 GHz: monotone, never narrower, round trip for every step the rule picks.
  Ten overlap steps are reachable only in the explicit form.
- The users' high-pass fc 5.9 (step 26, 5.97 GHz under 0.2) resolves to step
  25 (5.71 GHz) under the new rule. To keep the state, store
  `{hpf: 26, lpf: null}`.
- `spec_hash` is now `h2:` on the canonical form, and the old hash is
  `spec_hash_v1`. `apply` returns the canonical description.
- The missing `filter_read` in one instrument reply: in `get()`, all the
  fields of a port were read inside one `try`, so a failing GPIO expander
  read (amplifier or rail pin) dropped the filter and every later field of
  that port. This was reproduced on the fake with an injected GPIO read fault
  and is fixed: each field is read on its own. No code path skips a filter
  step when the state is unchanged or a section maps to bypass, and a test now
  covers both. A filter that reads back registers that do not decode gives
  `value: null` (the client's `filter_read: None`); that is the chip not
  answering, not a missing block.
- qick 0.2.432-0.2.447 write bypass for every frequency-form filter request
  (`_freq2step` matches the table's `bypass` entry first). The measurement side
  saw the registers stay at bypass on a box running 0.2.436; I then checked the
  released PyPI packages one by one (0.2.431 fine, 0.2.432 first faulty, 0.2.447
  last faulty, 0.2.449 fine). The 0.2.436 version commit is in this fork's
  history (87045790).

## 2026-11-27: rfbox 0.2, from the measurement side's integration against `slab-rfbox-0.1` (branch `lab/rf-driver`)

Against the fake box only. 59 tests in `slab/tests/test_rfbox.py`, 194 in
`slab/tests/` pass; both files parse with the Python 3.8 grammar. The tag
`slab-rfbox-0.1` is left where it was.

- The identity and `get()` carry `rfbox_version` ("0.2") and `rfbox_sha256`
  (of the file as loaded). The mixin has `rfbox_version()`.
- `labdev_*` and every `rfbox_*` call except `set` / `apply` / `apply_safe`
  now raise on failure. In 0.1, `labdev_ro_off` returned the refusal dict,
  which is truthy. The note has the full table of which calls return data and
  which raise.
- `adc_dsa` accepts any value in 0-27 dB and rounds it as qick_rf did;
  `record=True` gives requested, applied and read. `clear_flags` takes a list
  of blocks.
- Filters: on the users' box the filters did not act and may not answer, and
  the strict readback refused at the filter step. Strict stays the default;
  `filter_verify: false` per channel lets the write stand with a warning and
  marks it written-not-verified in `get()`. `filter_probe` gives raw register
  reads with the selects used. Every filter step records the band, state and
  nominal corners written, because older libraries (0.2.360, 0.2.436) choose
  states with different code than rfbox's table.
- `soc_class` (and the board server's RF soc class) wraps every `rfb_*`
  method in the rfbox lock and invalidates what rfbox remembers writing.
- Field numbers from the users (old driver, their setup) recorded in the note
  under "Measured on hardware by the users".

## 2026-11-27: rfbox, a front-end driver for the QICK box (branch `lab/rf-driver`)

Against the fake box only; nothing here has run on a board. 43 tests in
`slab/tests/test_rfbox.py`, 178 in `slab/tests/` pass. Note:
`slab/notes/rfbox-driver.md` (API, readback per chip, upstream hazards with
file:line, loopback checklist, migration table from the measurement side's
`qick_rf.py`).

- `qick/rfbox.py` replaces both the board server's RF code and the
  measurement side's `board_side/qick_rf.py` (same description format and
  hash; every qick_rf function has an rfbox equivalent). It works from
  `adc_cards` / `dac_cards`, chains and chip objects, which 0.2.360 and 0.2.450
  both have; the `rfb_*` port methods, `adc_chains` and the raw filter setter
  are 0.2.4xx only.
- Read from the library, not measured: the card constructor's nested
  `init_filter` selection means only chain 0 of each card gets its 31.75 dB
  attenuator write while selected; `add_MCP` writes the GPIO defaults
  mirrored (DC In power-downs written 0); the RF Out rails are shared by
  ports 0/2 and 1/3 and `enable_rf` switches the rail before the
  attenuators; filter and RF-ADC attenuator `rfb_*` calls clear every ADC's
  interrupts. Full list in the note.
- Corrections to the round-3 board server RF code: the RF Out rail pin is
  readable (same expander as the RF In rails); the constructor does not leave
  every attenuator at 31.75 dB; RF In `att` does not need `amp: true` (that was
  the `rfb_*` call's limitation); a DSA whose current value is unknown is now
  raised first, not last; readout ports follow the ADC name as the library
  does (round 3 used `rf.adcs[name].index`; equal on a ZCU216).
  `test_ro_map_uses_converter_index` became `test_ro_map_port_follows_the_name`,
  `att` alone left the refusal list, the stuck-switch test uses the fake's
  `stuck` set, and bias readbacks compare within the DAC11001 LSB.
- Fake (`qick/rfbox_fake.py`): what it takes from measurement (DSA 0 dB
  after a load, amplifier left on through start-up, DSA reads back integer
  dB) and what is a model (the over-range threshold) is listed in its
  docstring.
- Open for the hardware people: whether the GPIO defaults write lands; whether
  attenuator writes with the card deselected land anywhere; which RF Out
  channels really share a rail; ID of an empty slot (0 or 15); DSA readback
  during over-voltage; whether the AXI bias switch can be read.

## 2026-11-26: first runs of the lab images on a board; larger-memory weighted build

Builds (Vivado 2024.1, same recipe as 11-25, source `main` at the tag
`slab-0.2.450-1`; the size changes were made in the build copy and are not yet
in `make_bd.py`):

- Weighted, larger memories: tProc `PMEM_AW` 14; weighted buffers 0 and 1 with
  `N_BUF` 14 and `N_WGT` 14; buffers 2-9 `N_WGT` 13. Meets timing (setup
  +0.009 ns, hold +0.010 ns), block RAM 93.75 %. Bitstream sha256 `9f3cec75...`.
- Plain buffers (`axis_avg_buffer` 1.2, `N_BUF` 15 on readouts 0 and 1,
  `PMEM_AW` 14, no weights): routed 0.062 ns short on setup (134 endpoints).
  Three polish passes on the routed checkpoint (`place_design
  -post_place_opt`, `phys_opt_design`, `route_design`, `phys_opt_design`)
  went -0.015, then -0.193 and -0.010, then +0.003 ns: meets timing (setup
  +0.003 ns, hold +0.008 ns), block RAM 88.1 %, finished 11-27 02:08.
  Bitstream sha256 `a004d9c4...`. Not run on a board. Placement-preserving
  steps (fanout optimisation, retiming, re-route) did not move the last
  0.010 ns; only another re-placement round did, so each round is a new draw.
- `N_WGT` 14 on all ten readouts (program memory 4096): fits in 94.8 % block
  RAM (my earlier estimate of over 99 % was wrong) and routed 0.028 ns short
  on setup (56 endpoints). Not polished.

Board runs, done by the measurement side on a ZCU216 that normally runs a
2024 custom image (tProc rev 21, qick 0.2.420, Pyro server from a Jupyter
cell). I did not have access to the board; these are their reported results.

1. Library tag `slab-0.2.450-1` on the board (Python 3.8.2) and client with
   the unchanged 2024 image: their reference measurements matched, and the
   board description differed only by new keys. Before this I compared the
   2024 hardware description statically against the tagged drivers (block
   versions, required parameters) and found nothing missing.
2. The 11-25 weighted image (`e20611d4...`): loaded first time by restarting
   the server with the new bitfile, 33-36 s. Default weights measured at
   -88.6 degrees from unit weights (fit +-3 degrees) with per-sample noise
   0.50 of stock, as the simulation predicts (-90 degrees, half scale). A
   single non-zero weight gave a decimated trace non-zero at that sample only.
   A program with 300 readouts per repetition and no hold lost nothing (the
   2024 image lost 14.7 % on the same program).
3. The larger-memory weighted image: sizes read back as built; 16384-sample
   traces and streams of 750 and 2000 readouts per repetition with no stale
   data.
4. Back to the 2024 image: description identical to before (0 differences).

Not checked on the board: window sum against the accumulated value on one
shot, minimum trigger spacing, the lost-push flags read directly
(`soc.check_tproc_queues()`), and the DAC outputs during a load.

Start-up differences of the newer library that were checked on the board
first and were harmless there: `libi2c.so` and `libsensors.so` load at import;
the library reads the DAC_AVTT rail and would switch it if the image's output
current mode asked for it (both images 20 mA mode, rail 2.475 V, no switch);
the reference-clock equality check. `BOARD=ZCU216` comes from the Jupyter
service's environment and is empty in a plain root shell: a service that
starts QickSoc must set it.

## 2026-11-26: board server, third round: from the engine side's client run (branch `lab/board-server`)

All against the fake board; additive on the wire. 78 tests in
`slab/tests/test_boardserver.py` (133 in `slab/tests/`) pass.

- Fake fixed to match the firmware: on a weighted readout the accumulated
  value is now the 32-bit sum of its window's weighted samples (it was
  unweighted); `fake-w` is now tProc revision 29 with 8192 weights, `fake-w27`
  keeps revision 27 / 1024 weights; `fake-rf` gained ADC block 23 (its DC In
  port 7 had no converter block) and a generator on the DC Out card.
- Readouts are mapped to ports through `rf.adcs[name].index`, as
  `RFQickSoc216V1` does, not through the name's digits.
- `capabilities` were only in `welcome`, so a client kept the ones of the image
  loaded when it connected. They are now also in `image_loaded`, `config`
  and `state`.
- ADC flags as per-block lists, with `flags_latched_before` (read before the
  request changes anything) and `flags_after_change`; `rf_clear_flags`.
- Filters decoded with the library's ADMV8818 table (copied: that module needs
  pynq); the request "as written" when the registers do not decode.
- Per-image limits table (bias ranges, attenuation floors, DC In gain
  ceiling) enforced on every `rf_set` (`rf_limit`).
- DC Out: the library can power a channel up (`rfb_set_gen_dc`) but has no
  `rfb_*` call to power it down; the server calls `DacDcChain216.disable()`.
- Confirmed from the library: every load of an RF image writes all eight bias
  outputs to 0 V and enables them (`BiasDAC11001.__init__`, then
  `rfb_enable_bias`). Now stated in the reset record as data.

## 2026-11-26: board server, second round: RF cards, idle_after, image changes (branch `lab/board-server`)

Requested by the engine side, which wrote its own stdlib client, so every
change only adds fields or requests. **Nothing has run on a board; the RF
code on the real path (`rf.LibraryRfHw` over `RFQickSoc216V1`) is unverified.**
68 tests in `slab/tests/test_boardserver.py` (123 in `slab/tests/`) pass on
the lab PC, Python 3.12.

- Loads carry a `load_id` (also in the log lines and `current_image`) and the
  `previous` image; `image_mismatch` names the loaded image; `jobs_queued`
  lists job, submitter, ref.
- `run.idle_after: false` leaves the outputs as the program left them at a
  normal end; errors, cancels, time limits and queue-bound stops still idle.
- The note said queued jobs are rebuilt after a load; the code never did.
  Fixed the other way round: a job that names no image and reaches the head of
  the queue after an image change is not run (`image_changed`), and a
  `run.image` load cancels such queued jobs and lists them. Clients should
  always send `run.image`.
- Checked the client's decimated result against the library: the test runs
  `acquire_decimated` itself on a FakeSoc and compares arrays for the three
  documented shapes. It matched without code changes.
- RF cards. Read from the library: the PE43705 attenuators are write-only (the
  server reports what it last wrote and who wrote it); amplifier switches, DC
  In gain, filter registers and bias setpoints read back. The RF-ADC step
  attenuator and the ADC over-range/over-voltage flags are not in the `rfb_*`
  methods; I added them as the engine side asked (they measured on a ZCU216
  with RF cards that the RF-ADC attenuator is 0 dB after a load and the ADC is
  over range with the RF In amplifier on and nothing playing). Their approach
  (`qubit-measurement` `board_side/qick_rf.py`) is credited in `rf.py`.
- `rf_set` orders the settings itself: attenuation raised and amplifiers off
  first, then filters, then attenuation lowered and amplifiers on, the RF-ADC
  attenuator lowered last, then bias, then the idle flag check. This differs
  from the engine side's fixed order (RF-ADC attenuator first) only when the
  attenuator is lowered; after this server's safe state it starts at 27 dB, so
  lowering it to the working value is a gain increase and now comes last.
- Around every load (on by default, `--no-rf-safe-on-load` turns it off): all
  readout amplifiers off and read back before reprogramming (refused with
  `rf_safe_failed` otherwise), and after the load every RF-ADC attenuator to 27
  dB or the image's safe-state file value, amplifiers off unless the file says
  otherwise, flags cleared and read. Everything read back is in
  `reset.rf`. On the fake (amplifier state survives a load, RF-ADC attenuator
  back to 0) the over-range flag is set after a load without the procedure and
  never with it.
- Found while reading `rfboard.py`/`hardware.py` (not measured):
  `SwitchControl.add_MCP` writes output i's default on pin 3-i while `set_bits`
  uses pin i. For the DC In card the "powered down" default therefore does not
  reach PD0/PD1. Within the window inside `RFQickSoc216V1.__init__` between the
  bitstream download and `_rfb_config`, an amplifier left on by the previous
  image is on while the RF-ADC attenuator is at 0 dB. Both are in the install
  note's measurement list.
- Weights: a fake image with a weighted buffer; a `weights=` array survives
  dump_prog -> server -> `load_weights` bit for bit, and the fake's decimated
  data equals `model.weighted()` of the trace.

## 2026-11-26: board server version 1, against a fake board only (branch `lab/board-server`)

Implemented the server sketched in `slab/notes/board-server-protocol.md`
(now rewritten to match what was built), plus the image store and
`load_image` that the sketch had reserved. **Nothing has run on a board.**
51 tests in `slab/tests/test_boardserver.py` (106 in `slab/tests/` with the
older ones) pass with Python 3.12 on the lab PC; the board-side modules are
only syntax-checked for 3.8 (`ast` `feature_version`), no 3.8 interpreter was
run.

- The fake replaces only the QickSoc/pynq layer (`FakeSoc`): the server, the
  drain, the job store and the real backend's run sequence are the code under
  test. Its ring buffers really get overwritten when the drain lags, so the
  overrun tests check delivered data, not just flags.
- Bug found by that fake in my first drain: when the program finished during a
  transfer, the after-transfer check was skipped and one overwritten shot was
  delivered as data. Fixed (the check now always runs, with the counter capped
  at the last shot); the test that found it checks every shot is delivered
  correctly or reported lost, exactly once.
- `DataStreamer` now uses the same drain loop. Behaviour change for
  `acquire()` users: it also raises when the ring was lapped during a transfer
  (before, that data was returned silently), and it uses each readout's own
  ring length. Checked only on the fake.
- Choices that differ from the sketch: threads rather than asyncio; `ack` has
  no reply; any `run` client may cancel any job (logged); a `read` token only
  authenticates for role `read`; `fetch` takes `from_event` as well as
  `from_seq`; events carry `eseq`; `dropped` entries say whether the chunk had
  already been sent; `run.reduce` is still reserved; tokens are not stored
  hashed (an HMAC challenge needs the key).
- Not measured (list in `slab/notes/board-server-install.md`): the real
  backend at all, DAC outputs during `load_image`, load duration, drain rate
  against shot rate, idle outputs, memory over a long run.

## 2026-11-26: weighted readout buffer simulated against a numpy model (branch `lab/weighted-buffer-sim`)

Question from the measurement side: what exactly does `axis_weighted_buffer`
v1.3 compute, so optimal-filter weights can be designed without guessing.
Simulation only, nothing on a board. Summary and usage in
`slab/notes/weighted-readout.md`; bench in `slab/sim/weighted_buffer/`.

- Bench: the whole IP in xsim (AXI-Lite registers, weight stream as
  `load_weights` sends it, both buffers, read-back streams), N_AVG 13, N_BUF
  12, N_WGT 13 and 14. The DSP macro is Xilinx's simulation model generated
  from the `.xci` (upgraded rev 3 to rev 6 in 2024.1; Automatic pipelining
  gives 4 registers A1, A2, M, P, although `matched_filter.vhd` says
  `DSP_LATENCY = 3`; the mismatch only moves which sample opens the window).
  The N_WGT 13 cases were repeated on the post-synthesis netlist (DSP48E2 and
  block RAM primitives); same results.
- Formula, bit-exact on 2304 extreme pairs and random data: with `wI` = column
  0 (lower 16 bits) and `wQ` = column 1, `y_I = (I*wQ + Q*wI) >> 16`,
  `y_Q = (Q*wQ - I*wI) >> 16`, i.e. `y = (I + jQ)(wQ - j wI) / 2**16`,
  floored. Not `x * (wI + j wQ)` as the column names suggest: the library
  default `(32766, 0)` multiplies by -j/2 (90 degree rotation), not by a real
  0.49997. To multiply by `conj(h)` load `(h.imag, h.real)`.
- Window: weight n on window sample n, exactly `length` samples, sample 0 one
  readout clock after the trigger's rising edge at the IP. Each trigger
  restarts at weight 0; past 2**N_WGT the index wraps. After the window the
  decimated buffer sees `w[length..length+2]` and then `w[0]`.
- Triggers need a spacing of at least length + 4 readout cycles; at length + 3
  or less the accumulated buffer silently skips triggers and misweights. 300
  windows at length + 4: 300 identical, correct entries. A trigger held high
  longer than length + 4 cycles restarts the weights.
- No wrap with |w| <= 32766 at full-scale I and Q; only (-32768, -32768) x
  (-32768, -32768) wraps. Floor bias -0.5 LSB per non-zero-weight sample on I
  and Q alike: -768 +- 11 at N = 1536, -4096 +- 25 at N = 8192.
- Reload and partial load at an address work. In RTL simulation they did not
  at first: xsim mis-connects the 13-bit start address to the 32-bit VHDL port
  `DW_ADDR_REG` (a load at 128 landed at 0). Synthesis connects the low bits
  (Synth 8-689) and the netlist loads correctly, so `run.sh` zero-extends the
  port in its simulation copy only.
- With gaps in tvalid the weights misalign (tvalid delayed 7 cycles, data 9).
  The lab's readouts should give continuous tvalid (not simulated).
- Not checked: hardware, DMA/driver path, trigger timing relative to the tProc,
  edge counting, the m2 port.

## 2026-11-25: lab ZCU216 build with the overflow fix meets timing; survey of upstream branches

- Built `slab_tprocv2_216` from `lab/tproc-overflow` (`bad1a662`) in Vivado
  2024.1 with place directive `EarlyBlockPlacement`, `AggressiveExplore` for
  phys-opt and route, and post-route phys-opt. Result without any manual
  step: WNS +0.003 ns, WHS +0.010 ns, 2 h 38 min for implementation. Merged
  the branch into `main`. Not yet run on a board.
- Upstream's open pull request 446 (`fusesoc-hog`) rewrites the firmware tree
  (FuseSoC cores, Hog projects, `firmware/projects` removed) and its tProc
  notes mention a revision 29 with a different meaning (a QP2 flag). Our
  library detects the lab firmware by the `FIFO_GUARD` parameter, not by the
  revision number, so the two cannot be confused, but the number will need
  changing when that branch lands.
- Upstream has no public QICK-II or Versal branch. The Harvey Mudd / HRL work
  that puts the RISC-Q core in front of QICK's generators is public at
  `github.com/juliacygong/HRL_clinic`.

## 2026-11-25: tProc v2 dispatcher queue overflow (branch `lab/tproc-overflow`)

Report: on a ZCU216 with stock tProc v2 firmware and library 0.2.450, a shot with
N = 300 readouts (`send_readoutconfig`, `pulse`, `trigger(ros=[ch], pins=[0])`,
microsecond spacing) put only about 255 readouts per repetition into the
accumulated buffer, contiguous; the next program's data were shifted too; a
`wait(0)` every 32 triggers fixed it.

Queue use per operation (tProc v2, one 512-entry queue per port, usable 511):
a `trigger` takes 2 entries (set and clear) in the queue of each trigger port
it drives, so `ros=[ch], pins=[0]` takes 2 in port 10's queue and 2 in port 0's;
a `pulse` takes 1 entry per waveform in its generator's wave queue (a pulse
built from several waveforms takes several); a `send_readoutconfig` takes 1 in
the readout's wave queue. With N = 300 the two trigger queues need 600 entries
each, the wave queues 300. 511 / 2 = 255.5 triggers is the reported count:
the trigger queue filled and everything pushed after that was dropped until
`wait_auto` let it drain.

Simulation (`slab/sim/fifo_overflow/`, xsim, qick_processor configured like the
stock design: 20 trigger, 16 wave, 1 data port, FIFO_DEPTH 9, t_clk 430.08 MHz,
core 215.04 MHz; N = 300, 2 repetitions, 2 us spacing):

| Sources | TPROC_CFG | readout triggers out | lost pushes | REG9 |
|---|---|---|---|---|
| rev 21 (stock 2024-09 design), before this change | 0 | 600 / 600 | 0 | n/a |
| this fork before this change | 0 | 600 / 600 | 0 | 0x009 |
| this fork before this change | 0x800 (no pause) | 538 / 600 | 244 trigger | 0x009 (no flags) |
| this change | 0 | 600 / 600 | 0 | 0x009 |
| this change | 0x800 (no pause) | 538 / 600 | 244 trigger | 0x109 (trigger flag); 0x009 after the next start |

With this change and the pause on, no queue was ever full (full cycles 0;
26511 before the change) and nothing was lost for N = 500 unrolled (2000
trigger pushes) and N = 2000 in a tProc loop (8000 trigger and 4000 wave
pushes, 2000 / 2000 readout triggers out); the core was paused for 44538 and
328182 core cycles and resumed each time.

The register-transfer logic pauses the core correctly whenever bit 11 of
TPROC_CFG is 0 (the library never sets it), in the rev-21 sources as well as
current ones. So the hardware loss matches a queue that does not pause the core,
but the cause of the missing pause was not reproduced in simulation. Candidates
not checked: timing of the combinational path from 37 full flags to the enable
of the whole core, or a board bitstream that differs from the sources (read
`soc['tprocs'][0]['revision']` on the board). The docstring for TPROC_CFG[11]
had the polarity backwards (1 means do not pause); `tfifo_full` is part of
`some_fifo_full`.

Change: the pause now comes from a registered almost-full flag (`FIFO_GUARD`
free entries, default 8, at least 5 to cover the pushes in flight), which also
takes the long combinational path out; sticky lost-push flags per queue type
are in register 9 and the library raises after each round when one is set.

Next program shifted: the accumulated buffer's write address is reset by the
library (`config_avg` stops the capture FSM and loads the address; `enable_buf`
starts it), not by the tProc. `prepare_round` armed the buffers before resetting
the tProc, and a stopped tProc keeps its trigger outputs and queued entries. A
program whose trigger-clear was dropped leaves the readout trigger high; the
re-armed buffer then captures one window at address 0 at once, and every later
measurement lands one address late. `slab/sim/avg_rearm/` shows it with
`avg.sv`: arm-then-reset gives 6 writes for 5 triggers, reset-then-arm gives 5.
`prepare_round` now resets the tProc first. This is inferred from the sources
and that simulation; it was not seen on hardware. The streamer also reads
`shots x reads_per_shot` entries per shot counted by the tProc, so in a run that
loses triggers it reads past the buffer's write pointer and returns old data;
the new error stops that run instead.

## 2026-11-24: bare `reset_phases()` at the top of the body (branch `lab/phrst-grid`)

- From user feedback: the common case is one call at the start of `_body`.
  `reset_phases()` now defaults to every declared generator that supports a
  reset and every declared tProc-configured readout; channels that can't be
  reset are skipped unless named. `ros` takes a list; a readout's reset is a
  copy of its only readout config with phrst set (`<config>_phrst`), or of
  the one named in the dict form.
- Firmware (read, not simulated): in `ctrl_dyn_ro_v1.sv` and `ctrl_sg_v6.sv`
  a reset zeroes a time counter `cnt_n`, and each config's phase is
  `freq * cnt_n + phase`. So configs sent later without phrst keep the reset.
- `AveragerProgramV2(align=None)` is now the default: pads the initial and
  end-of-shot delays only on firmware with a period and only if the shot or
  a subroutine has a phase reset. The reference programs for "period present,
  no resets" (`slab/tests/data/phrst_grid_golden_period.json`) were compiled
  with the library at `3684d545`, before any of this work; the existing
  no-period reference files regenerated from it identical.
- Kept the round-up of the reference time after `reset_phases()` to the next
  tick: without it a plain loop of a reset and on-grid delays drifts off the
  grid (seen in a test), and `round_up_to_sync_tick()` would stop giving
  legal times after a reset. Cost: at most one period per reset.
- 48 off-board tests pass. Not run on a board.

## 2026-11-24: helpers for phase resets on legal ticks (branch `lab/phrst-grid`)

- `reset_phases(gens=[...], ros={ch: config}, t=None)`: resets the named
  generators (built-in "phrst" waveform) and readouts (a readout config with
  `phrst=1`; a bare reset would also retune the readout) on one legal tick.
  With `t=None` that is the first tick at which the named channels are free,
  according to the library's timestamps; an explicit `t` is rounded up. The
  reference time then moves past the resets, rounded up to the grid. Without
  a period: issued at `t` and the reference moves past the resets.
- `AveragerProgramV2(..., align=True)`: initial delay and end-of-shot delay
  chosen so the loops start and every shot ends on the grid. A swept
  end-of-shot delay becomes its max value. No effect without a period.
- `delay(..., align=True)` now lengthens the delay so the reference time
  after it is on the grid (before: the delay was rounded to a multiple of the
  period, which is the same when the reference was already on the grid).
- `phase_reset_times()`: what the checker sees, also on firmware without a
  period. `TimeGrid` now always runs; without a period it only records and
  never raises, and the reference programs still compile identically.
- Usage note: `notes/phase-reset-usage.md`. The examples in it were compiled
  off-board; not run on a board.

## 2026-11-24: library schedules phase resets on legal ticks (branch `lab/phrst-grid`)

- The tProc v2 driver reads `TIME_SYNC_PERIOD` into
  `tprocs[0]['time_sync_period']`, 0 when the firmware lacks it.
- With a period above 1 the v2 compiler (`TimeGrid` in `asm_v2.py`) follows
  the reference time through the macros, modulo the period, and refuses a
  phase reset (generator pulse or readout configuration) that is not at a
  multiple of the period from time zero. The error gives the time in cycles
  and us and the nearest legal times. Nothing is moved.
- Loops: a loop that runs more than once and holds a reset must move the
  reference time by a multiple of the period per iteration. Swept delays and
  swept reset times must have start and step on the grid. `resync()`, raw
  TIME instructions other than `inc_ref` with a literal, and subroutines,
  labels and jumps (unless every change of the reference time in the program
  is a multiple of the period) make the time unknown, and a later reset is
  refused.
- Not checked: time changes made from the PC (`time_update`, `time_usr`),
  waveforms edited at run time (`write_wmem` setting the reset bit), raw
  `WPORT_WR` instructions, and periodic-mode pulses keeping a generator busy.
- Helpers: `time_sync_period_us()`, `round_up_to_sync_tick(t)`,
  `delay(..., align=True)` and `delay_auto(..., align=True)`.
- `AveragerProgramV2` with its default delays (1 us initial delay) is not on
  the grid; per-shot resets need `initial_delay=round_up_to_sync_tick(...)`
  and the final delay done with `align=True`. A reset sent once before the
  loops needs nothing else.
- Off-board tests: `slab/tests/test_phrst_grid.py`, 29 passing, on the saved
  testbench config. The reference programs for "no period, no change" were
  compiled with the library on `main` before the change. Not run on a board.

## 2026-11-25: lab ZCU216 build meets timing in Vivado 2024.1

Setup slack 0.000 ns, hold 0.000 ns, no failing endpoints, no routing errors
("All user specified timing constraints are met"). Sources: commit 91387476.
Not loaded on a board.

What it took, starting from the default run's -0.075 ns:

| Tried | Worst setup slack |
|---|---|
| Strategies Performance_Explore, ExplorePostRoutePhysOpt, ExtraTimingOpt | -0.33, -0.33, -0.10 |
| Post-route phys_opt on the default run | -0.074 |
| DONT_TOUCH on the FIFO reset registers | -0.565 |
| Four overlapping pblocks, one per converter-tile group | -0.753 |
| place_design directives: AltSpreadLogic low/medium/high, ExtraNetDelay low/high, ExtraPostPlacementOpt, WLDrivenBlockPlacement | -0.07 to -0.27 |
| place_design -directive EarlyBlockPlacement, AggressiveExplore phys_opt and route | -0.018 |
| ... then place_design -post_place_opt, route_design, phys_opt_design twice | 0.000 |

- The failing paths were never one slow piece of logic: about 900 endpoints
  across 174 kinds of path, all short by 0.05-0.075 ns, 85-95% routing delay.
- The naive floorplan pulled the tProc apart (it talks to every generator);
  its 430 MHz and core clocks then failed by 0.6-0.75 ns.
- `place_design -post_place_opt` unroutes what it moves: judge timing only
  after the following `route_design`.
- Margin is zero. Any change to the design will need the same treatment, and
  the result should be the reference for incremental implementation.
- The stock design under the same strategies reached -0.033 ns (not polished).

## 2026-11-24: first firmware builds in Vivado 2024.1

Both builds: default implementation strategy, about 3 hours each, bitstream
written, setup timing missed slightly, hold timing met.

| Design | Worst setup slack | Failing endpoints | Block RAM |
|---|---|---|---|
| Stock `qick_tprocv2_216_standard` (plus the PFB type rename) | -0.100 ns (599.04 MHz generator clock) | 568 | 81% |
| `slab_tprocv2_216` | -0.075 ns (generator and 430.08 MHz tProc clocks) | 903 | 88% |

- The failing paths in the lab build are in the full-speed generators
  (`axis_signal_gen_v6`), the `axis_cdcsync` crossings and the tProc. None are
  in the weighted buffers or the new weight-loading path.
- Whether upstream's 2023.1 build of the stock design meets timing is not
  known: the shipped bitstream comes with no timing report.
- The library's `trace_dma` finds `axi_dma_wgt` / `axis_switch_wgt` port n for
  each of the ten buffers in the lab build's `.hwh`, and reads
  `TIME_SYNC_PERIOD` = 28 and `N_WGT` = 13. Checked off-board with a stand-in
  for `pynq`; not loaded on a board.
- A first attempt hung for two hours: a run left in the "running" state by a
  failed build makes `launch_runs` start nothing. `reset_run` on every run
  that is not complete before launching.
- Next: other implementation strategies to close timing.

## 2026-11-24: readout phase against frequency (referral from the measurement project)

- Read `ctrl_sg_v6.sv`, `ctrl_dyn_ro_v1.sv`, `axis_cdcsync_v1` and the stock
  ZCU216 tProc v2 block design, and analysed stored labdev runs 306 and 314.
- Findings, evidence and proposed tests are in
  [notes/readout-phase.md](notes/readout-phase.md).
- Simulated the reset path with the real HDL in Vivado 2024.1's simulator
  (`slab/sim/reset_path/`). It reproduces the 28 and 7 offsets exactly and
  puts the reset-path part of the residual at about 15 ns of 151 ns.
- Not done: any measurement on hardware.

## 2026-11-24: phase reset made deterministic (design and first firmware change)

- Tried and dropped: a block that holds reset words until the next legal
  tick. It makes the phase repeatable but delays the reset-carrying pulse by
  0 to 65 ns, differently on each run. Dave prefers hardware that does
  nothing automatically, with software scheduling resets on legal ticks.
- Done: `TIME_SYNC_PERIOD` option in `qproc_ctrl` so time zero always falls
  on the same slot of the 28-cycle clock pattern; simulated in
  `slab/sim/time_sync/` (1 slot with the option, 28 without, 200 starts).
- Options considered for keeping clocks integer-related instead (slower
  tProc, or lower DAC and ADC rates through `dac_sample_rates` /
  `adc_sample_rates`) were set aside: they cost tProc resolution or DAC
  frequency reach. Details in `notes/readout-phase.md`.
- Vivado: the lab machine has 2024.1 only (licence cap). The stock ZCU216
  tProc v2 project creates and validates there with the 2023.1 version check
  bypassed. One block fails to synthesise (`axis_pfb_readout_v4`: its FFT
  code declares `BOOLEAN_VECTOR`, which clashes with VHDL-2008); renaming the
  type fixes that block. Full build result pending.

## 2026-11-24: fork brought up to date

- The fork (`SchusterLab/qick`) was last pushed in August 2024 and its `main`
  was 2227 commits behind upstream and 3 ahead (lab commits from January 2022).
- Merged upstream `main` at `b2abda7b` (version 0.2.450) into `main`. The tree
  was taken from upstream as is; the three old lab commits are obsolete (see
  `CHANGES.md`). No history was rewritten.
- Branch model, install instructions and the sync script are in `README.md`.
- Off-board check: `pip install -e .` in a fresh Python 3.12 venv works and
  `import qick` succeeds without `pynq` (measured here).

### Found while setting up

- `firmware/testbench/qick_testbench/soccfg.json` is stale. It was written by
  library 0.2.367, and `print(QickConfig(path))` with 0.2.450 raises
  `KeyError: 'dac_power'` in `QickConfig.description()` (measured here, after
  the expected version-mismatch warning). Not yet checked whether the
  testbench itself still runs with it.
- The repository has no tests that run without a board. The only CI test is
  `test_zcu111.yml`, which runs the demo notebooks on a self-hosted ZCU111.

### Candidate first projects (not started)

- An off-board test suite: build and compile programs against saved
  configurations for each board and compare with known-good output. This would
  let changes be checked on any machine and in ordinary CI.
- Refresh or regenerate the stale testbench configuration above.

## 2026-12-20: s4ap meets everything; delivered. Program defaults by position. x16-ref target

s4ap rebuild with the 4.0 ns per-player bus-skew bound (AWS j43ac3cbe33b7011a, UID 0x74C8C483,
2.55 h): WNS +0.002 ns, WHS +0.009 ns, all 46 bus-skew constraints met (least slack 0.618 ns).
Delivered with `q2.py deliver`; all nine QICK II board tests pass in dry-run against it.

The dry-run found a real fault first. q2t04 failed in its emulator step ("readout ro0: template 0
was not written"). s3_reset.c and s3_avg.c chose their readout by name (`Q2_RO_RO0`), and the
scripts choose by position (readout 0, the first averager's readout). On s4ap readout 0 is ro_p15
and the readout named ro0 is readout 2, so on the board s3_reset would have sent its windows to a
readout the script had not set up. The generated q2_build.h now has `Q2_DEF_DRIVE`, `Q2_DEF_READ`
(channel 0's first and last tones), `Q2_DEF_RO` (readout 0) and `Q2_DEF_AVG_RO`, and the two
programs default to them. Images where channel 0 is q0 and readout 0 is ro0 (all earlier ones)
compile to the same programs. The header is software only (no RTL or bitstream change). s4ap was
redelivered with the regenerated header. The first delivery never left this machine and is kept
aside as superseded. A test (`test_program_defaults_follow_position`) covers it.

x16-ref (`configs/x16-ref.toml`): the lab head's target, one full-rate tone on every one of the 16
DACs with four readouts. The estimate is 70.0 % LUT, 43.4 % BRAM, 90 % URAM and 29.2 % DSP.
`test_reference_target_fits` keeps it valid and inside the device. Its first build has been
submitted to the AWS engine to find where timing breaks.

Measured in the routed s4ap (utilization_hier): a candidate-B generator is 10.4k LUT, as estimated.
A tone player with PIPE 13 and its AXI wrapper is 11.4k LUT, against the estimate's 9.4k (measured
out of context without PIPE 13). At 11.4k, x16-ref would be about 78 % LUT, not 70 %: inside the
80 % test limit, but with little room. The x16-ref build will give its own figure; the player is
the block to slim.

s4ap on BF1 (measurement side, 2026-12-20 19:51-20:00 UTC, warm fridge, U2 arguments plus higher
amplitude): identify, feedback (q2t04), averager (q2t05), tone (q2t01 at amp 0.5, 1024 pulses),
overlap and conductor (q2t02/q2t03 at --freq1 6750) all PASS. Every late, overlap, lost-command,
clip and system flag is clear in every run. The only failures are signal-to-noise on the warm
feedline, which is about 10-15 dB weaker than on 12-06: q2t01 at U2's amp 0.1; q2t02/03 at 3586 MHz,
outside the RF In bandpass; and q2t08's single-pulse calibration shot at 5.3 sigma against 6, while
all its slip checks pass. q0flux (DAC 10) was held in every run; the RF/DC board read-back after the
runs matches the one before. As on U2, loading the library set DAC_AVTT to 3.0 V and the stock
reload restored 2.482 V. s4ap behaves on the board as in simulation. Repeat q2t01/q2t08 at U2
amplitudes when the fridge is cold.

## 2026-12-20: BFG1 test images (QICK II g1, RISC-Q bfg1-q2); DAC output mode

Dave suggested BFG1 for the firmware qubit tests: BF1 is warm and nobody is measuring the BFG1
sample. Its wiring, from the measurement side: a ZCU216 with no RF board. The readout tone is on DAC 00
(zone 2, IF about 5.8 GHz, up-mixed to K band), the drive on DAC 12, and the readout on ADC 20; the other
DACs are unknown and stay off. The stock image there is in 20 mA mode with DAC_AVTT at 2.475 V, and they
asked that it stay so.

Found on the way: no QICK II image so far set the RF-DAC output mode. They took the IP's default
(VOP), while the stock and lab tProc designs set DAC_VOP_Mode 0 (20 mA). That is why the library
raised DAC_AVTT to 3.0 V on every QICK II load on BF1. The RISC-Q builds are VOP too. New config field
`dac_power = "20mA"` (left out: VOP, so existing configurations keep their hash and hardware). RISC-Q
lab branch: `RISCQ_DAC_VOP=0`. The harness gains `--keep-avtt` (stop before loading if the image would
change DAC_AVTT) and records DAC_AVTT before and after the load.

Harness and script changes for a board without an RF board: card set-up is a recorded no-op;
`--max-amp` sets the amplitude limit (hf-readout's q2 gains are 0.15 readout and 0.63 pi);
q2t06 takes `--drive-tone`/`--read-tone` by name and gives each DAC its own Nyquist zone. All seven
q2t06 experiments pass in dry-run on g1 with q2's numbers. The library and scripts parse as Python 3.8
(the BFG1 board runs 3.8.2).

Builds on the AWS engine: g1-bfg1 (j81ecff438545df8e, UID 0x573538B0, about 12 % LUT) and RISC-Q
bfg1-q2 (one core, j7a80a3cb3c447795). The board side goes through the bfg1 Remote Control session
on the BFG1 PC (asked via qubit-measurement, yap #3898). hf-readout runs the stock reference set before
and after.

g1-bfg1 built (AWS j81ecff438545df8e, UID 0x573538B0): WNS +0.020 ns, WHS +0.009 ns, all 12 bus-skew
constraints met, DAC_VOP_Mode 0 in the .hwh (20 mA). Delivered (`.work/qick2-box/deliver-g1`).
q2t00 and q2t06 (rspec, qspec, rabi, t1, ramsey with q2's numbers) pass in dry-run against the delivery.
Waiting for BFG1 board access (Dave, the bfg1 session).

## 2026-12-20: QICK II g1-bfg1 on qubit q2 (BFG1), first runs

Run by the bfg1 agent through labdev's board_run:
- q2t00 passes every check except "QICK box detected", which is expected because BFG1 has no RF board.
- rspec, qspec and rabi PASS on every fabric check. q2 is weak, as it is with stock (no fit there either): no clear dip or line, and the rabi minimum is near amplitude 0.63, which matches stock's pi gain.
- T1 to 600 us seemed to hang. It was the emulator self-check after the shots (31 rows x 322k G cycles in Python on the ARM cores). Fixed: q2t06 `--emulate auto` skips it above 1.5 M cycles, and the harness now line-buffers stdout (95ba6090c). This goes into the next g1 bundle.

Open: in the x86 dry run the emulator predicted zero counts for T1 rows with waits beyond about 630 us, so check the emulator's run horizon ('until') for long waits.

x16-ref AWS build (j55ac9dedbfe5008d, on lanthanum's engine) is still running after 6 h, now in post-route phys_opt at WNS -0.064 ns (TNS -23.6, WHS +0.006); the worst path is in player 3 (RFDAC0_CLK). I'm leaving it to finish (up to 3 more hours) for the utilization and timing picture of the full 16-channel target. At -0.064 ns it won't be delivered; next is player pipelining or floorplanning for the 16-channel case.

x16-ref result (j55ac9dedbfe5008d, 6.6 h on lanthanum's engine): WNS -0.064 ns (1079 failing endpoints), WHS +0.006, bus skew met. LUT 76.9 %, FF 54.1 %, BRAM 38.4 %, URAM 90 %, DSP 21.4 %. The whole 16-channel target places and routes and comes within 64 ps. The worst path is the conductor command after the CDC fanning out to every player (u_ccdc seen -> u_player3 cw, 1 LUT, 92 % route). Fix under way: an optional per-target AXI-Stream register slice after the merge. Not delivered.

## 2026-12-20: command register slices for x16-ref (`conductor.cmd_slice`)

The x16-ref failure (-0.064 ns, u_ccdc seen -> u_player3 cw, 92 % route) is the conductor's
command crossing the device combinationally from q2_cond_cdc through the merge to every
target. New option `[conductor] cmd_slice = true`: a register slice `q2_axis_skid` (two-entry
skid buffer, all outputs registered, full throughput) per target after the merge, free-placed,
own reset copy each. Off (absent or false): every configuration generates the same HDL, XDC,
timing and hash as before (all 19 compared; s4ap 0x9436B00C). Set in x16-ref only.

- Unit bench `sim/run_axis_skid.sh`: RESULT ok (order, no loss or duplicate, hold, registered
  ready, full throughput 2000/2000 and after a stall 500/500, reset); three mutants fail it.
- `sim/run_core.py` on s3-bf1-chip without and with the option: RESULT ok both. Player
  arrivals exactly +1 G (36/36), readout records +0/+1 R (conductor windows on G/2 always
  +1 R: fixed R phase out of the crossing). Loop total 234 G unchanged, start - push 38 G
  (one G of that room now goes to the slice). The emulator models both; run_core.py now
  checks push-to-arrival (players) and push-to-record (readouts) against it.
- Estimate x16-ref: 70.0 -> 70.2 % LUT, 40.7 -> 41.2 % FF (+0.8k LUT, +4.1k FF).
- x16-ref generates, checks, and its q2_core compiles in xvlog. Rebuild is Dave's.

x16-ref rebuild with command slices (a81859ad5, config hash 0x7035DC1A, UID 0xD2B5BACB) submitted as AWS job j5b69e0782dd0ae7d. The previous build took 6.6 h; this one is expected to be similar, since a full-chip place and route at 77 % LUT takes that long.

## 2026-12-20: QICK II readout phase changed between runs: each run reloaded the bitstream

Every board-test run built `Qick2Soc(bit)` = `QickSoc(download=True)`, so each run downloaded
the image again, although the board server had loaded it once (its log shows one load; the
runs' output shows `loading <image> ...` every time). A download restarts every converter tile;
without multi-tile sync the DAC and ADC latencies change in whole samples, and at 5.8 GHz one DAC
sample is 243 deg, one ADC sample 251 deg. Generator and readout both take phase from absolute
time with matched words, so nothing else in the per-run path moves it (time zero, start
alignment, template phase, conductor clock checked; table in `notes/qick2-phase.md`).

- Harness `--load auto` (default): attach without download when PYNQ's recorded bitstream has the
  build's sha256; result records `bitstream: attached/downloaded`. One phase per server load now.
- `QickBoxSoc` rfbox option `restart_adc` (False when attaching): the box set-up's ADC tile
  restart would otherwise change the ADC latency per run on RF-board images.
- `q2t10_phase.py`: phase of a continuous tone from raw captures, demodulated against absolute
  time like a readout window; groups load 0 / zone toggle / tile restart / reloads; `--ref` across
  runs; `--require-reproducible` for an MTS image. Dry run and tests pass (144).
- Firmware fix designed, not built: MTS on DAC tiles 0-2 and ADC tile 2, SYSREF 7.68 MHz
  (integer with every clock), fabric clock from the tile (measure) or PL_CLK via `mts_clk_div`
  and an integer MMCM (M 35, G /2, R /4), `XRFdc_MultiConverter_Sync` with a fixed target
  latency. Interim option: a same-frequency loopback reference on spare blocks of the same tiles.
- Needs a board: q2t10 procedure in `notes/qick2-phase.md` section 7 (run 1 confirms the fix,
  run 2 the cause). The serve bundle must be rebuilt for the harness change and the new entry.
- Later, found on the board: in a run started by the board server PYNQ 2.7 records nothing
  (`PL.bitfile_name` empty): its `Device` falls back to a private PL server per process when no
  global one serves the device, so the server's download is recorded in the server's process
  only and auto still downloaded. Fix: the server passes `QICK_SERVE_LOADED_*` (sha256, load id)
  for its own loads; the harness compares them with `build.json`, records its copy of the build in
  its own PYNQ state (`Device.reset`, what PYNQ does after a download) and attaches. Rejected: a
  shared PL server for the device (changes PYNQ for every process on the board; a stale socket
  breaks later ones) and bypassing `Overlay.is_loaded` (leaves `PL.*` empty for drivers that read
  it). Tests on a stand-in for PYNQ 2.7 (per-process record, real child process): 150 -> 154 pass.

## 2026-12-20: fits in q2t06 and a calibration chain (q2t09_qubit)

Why: q2t06 printed per-row I, Q and the principal-axis signal with no fit. On a real qubit a Rabi pi
amplitude read off noisy printed rows came out about 3x the fitted value, and T1/Ramsey then ran
with a ~3 pi pulse. Reading parameters off rows by eye is now unnecessary and the chain refuses to
go on without a significant fit.

- `q2_fit.py` (numpy only, Python 3.8): variable projection (linear parameters solved exactly, a
  grid over the nonlinear ones refined by Nelder-Mead; for a frequency the least-squares
  periodogram, which does not lock onto a harmonic). Errors from the chi2 curvature. Significance:
  dchi2 over a constant >= 50, sigma = max(residual scatter, adjacent-bin scatter of the averaged
  traces), plus range checks (centre inside the rows, width resolved, pi inside the scan, T1 not
  beyond 3x the waits). Threshold from noise-only trials: the 99.9th percentile of dchi2 was 11 to
  46 over the models at 15 to 48 rows (few rows and residual-based sigma give the heavy tail).
  Rabi in amplitude fixes the phase at amplitude 0; Ramsey searches only near `--detune` and gives
  both qubit-frequency candidates.
- q2t06: `FIT` line per run, `fit` in the result, fit curve on the plot. `run()` is the reusable body.
- q2t09_qubit: rspec -> (qspec) -> rabi -> t1 -> ramsey in one session, each fit fed forward,
  periods from 5 x the T1 guess, rows within the program's caps (rspec 15, others 48), drive pulse
  within the envelope memory. Registered in make_serve_bundle for the next g1 bundle.
- Dry run: `top_fake` averager entries were drawn once per word, so a negative sum's high and low
  words disagreed and rows read as +-2^32 / n (the dry-run rows were garbage, not just noise). Now
  one draw per entry, and `plant_rows` adds a planted response; q2t06's `fake_qubit` plants a
  resonator, qubit line, Rabi, T1 and Ramsey so `q2t09 --dry-run` exercises the whole chain.

## 2026-12-20: qubit tests across the QICK II features (q2t11..q2t14)

The lab head asked to exercise the firmware on a qubit beyond Rabi/T1/Ramsey. Four board tests,
each with fits and a physics check, dry-run capable (all pass on deliver-g1 with the BFG1 qubit's
parameters):
- Two new conductor programs. `s3_rows.c`: every row of an averaged sweep names its drive block,
  up to four slot values, a frame reset and its readout time, so one run interleaves different
  sequences with reference rows g/e (rows become populations). Shots start on multiples of 2^ALIGN
  G cycles (1024), so a ramp's toFrame update repeats exactly from shot to shot. Rows are packed in
  6 words: the stack shares the top 2 KB of the conductor RAM with the parameter block, and 60 rows
  of 8 words would have been overwritten (the emulator showed a window with template 0).
  `s3_shots.c`: single shots with up to 15 readout rounds and conditional pulses, tones and times
  from the parameter block (s3_reset.c takes channel 0's tones at build time, which on g1 are both
  the drive, and at most 255 rounds). Host side `qick.qick2.rows` (RowSweep, Shots); deliver.py adds
  both programs; `deliver-g1-qubit` = deliver-g1 + the two programs (`q2.py deliver --add-programs`).
- q2t11_envelopes: Rabi for Gaussian, flat, Hann, DRAG and gain-ramp triangle; rotation area (pi
  amplitude x envelope area) equal across shapes; DRAG pair X90-Y180 / Y90-X180 crossing in beta.
- q2t12_chirp: adiabatic passage plateau vs Rabi oscillation; phase after a far chirp with rampEnd
  coherent (unchanged) and toFrame (the player model's shift, 101.8 deg at the defaults).
- q2t13_frames: virtual-Z phase sweep (frame increment = pulse phase, period 360 deg); frame-made
  detuning = physical detuning in Ramsey.
- q2t14_reset: feedback latency from the emulator (170 G = 316 ns from the end of integration to
  the earliest conditional pulse on g1, conductor at G/2) and optionally from the board's late flag;
  single-shot histogram with a two-Gaussian fit and the template rotated onto I; active reset with
  1..3 rounds; conditional pi.
- Dry runs: `q2_qubit.QubitSim`, a three-level transmon driven by the pulses as the player model
  resolves them (`block_events`, checked equal to `player_emu.Player`), through q2t06's dispersive
  readout; `top_fake.FakeWindow.ro_model` plants single-shot results.
- Image limits found: g1's players are built with CHIRP = 0 (frequency and gain ramps are not
  passed to the v6 wave word): q2t12 SKIPs on g1 and the triangle in q2t11 comes from a table. The
  readout tone is a single generator (no tone sets: no multi-tone readout) and its player has
  CHIRP = 0 too (no readout chirp; the readout window's demodulation word is fixed per template).

## 2026-12-20: QICK II chirps end to end (`[player] chirp = true`)

- Found while adding the option: a CHIRP = 1 player alone plays no ramps. qick2_player_axi fed
  axis_sg_b_v1 the 160-bit v6 word (no ramp fields; the player sets 'unsupported' and plays flat)
  and sg_b_top built the core with RAMPS = 0. q2_qubit.has_ramps read only CHIRP (a missing key
  counted as ramps): fixed first (needs `generator.ramps` too; q2t12's skip decision is
  `ramp_plan`, tested without a board; with --assume-ramps a CHIRP = 0 player raises no flag).
- The path: 240-bit wave word (v6 + grate [191:160] + frate [239:192]); qick2_player_axi
  `RAMP_WORD`, axis_sg_b_v1 / sg_b_top `RAMPS` (core RAMPS = 1, GORD = 1), both default 0.
  Configurator `[player] chirp`: every single tone CHIRP = 1 + RAMP_WORD + generator RAMPS;
  multi-tone blocks have none (schema warning) and lead 2 G less; DAC latency + 2
  (`gen_ramp_clocks`, `Q2_GEN_RAMPS`). Description `generator.ramps`; emulator `tone_ramps`.
  Estimate: ramped players and generators rows (+8.5 k LUT, +11.5 k FF per generator est.; +18
  DSP per player); CHIRP = 0 players now counted without the ramp DSPs.
- Benches (xsim): integ_check ramp cases bit-exact, latency + 2, 'unsupported' clear (set on the
  v6 word); run_core s3-bf1-chip-chirp RESULT ok at 60 (58 without), s1-bf1ch-mtbl-chirp RESULT
  ok at 56 (block lead - 2). Details: `slab/notes/qick2-player-integration.md`, "Ramps to the DAC".
- New configs: g1-bfg1-chirp (to build), s3-bf1-chip-chirp and s1-bf1ch-mtbl-chirp (bench cases).
  No Vivado run yet: full-design timing with ramped generators is the open risk.

2026-12-21: g1-bfg1-chirp built (AWS j1ea6bdbcf923be36): WNS +0.017 ns, WHS +0.010 ns, bus skew met, 20 mA. Delivered with programs s3_rows and s3_shots; q2t00 and q2t11-q2t14 dry-runs pass. It's the first QICK II image with frequency and gain ramps reaching the DAC. Waiting for it to be put in BFG1's image store.

x16-ref rebuild with command slices (j5b69e0782dd0ae7d, 6.1 h): the fan-out path is gone, but WNS is -0.167 ns (WHS +0.010). The worst path is now inside a tone player (u_player11: aF_r -> rAhz_r, 4 LUT levels, 79 % route) at about 77 % LUT, so this is congestion. Next: an analysis of the worst paths across players (player pipe 13, per-player placement) before another 6 h build.

2026-12-21, QICK II feature tests on a qubit (g1-bfg1-chirp, through labdev, submitted by this agent). Pulse
envelopes: five shapes give the same rotation per pulse area within 1.3 %. Chirps: adiabatic rapid passage
inverts at 0.99 and is flat above the Landau-Zener threshold (fit 0.040 vs predicted 0.044); phase continuity
modes match the player model. Frames: frame increment and pulse phase agree; a frame-made Ramsey detuning
matches a physical one. Active reset: the board side is clean (no late conditional pulse, pushes as planned)
but the run timed out at 1 h; the latency scan only collected the late flag under check=True and so never
found a TFB (fixed 8e6c786aa, bisection, timings printed). Open: the emulator replay of the board's measured
bits gives far fewer pushes than the board (4 vs 22) while the fake run agrees, also with MARK near the 32-bit
wrap; the test now keeps the emulator inputs on a mismatch. Images now go on the board through labdev's
notebook route (board_put file=... sha256=...); the manifest's sha256 block must be regenerated with a new
bundle (first attempt refused on the bundle hash).

2026-12-21, QICK II RB and stress tests (q2t15_rb, q2t16_stress; dry runs only, nothing on a board yet).
Conductor-streamed RB (s3_rbseq): no table limit on length (default up to 55000 Cliffords, about 1e5 gates).
Emulator: one tone pushes a Clifford start every 190 ns against 157 ns needed for back-to-back 80 ns gates
(short by 1.21x); the smallest clean gap is 31 G (58 ns). Against the 4 ns gate requirement: the player from
its own tables plays one gate per 2 G (3.7 ns) and even one per G with no fault (player model); one conductor
start per gate gives one gate per 190 ns (47x short), one start per Clifford one gate per 99 ns (25x short).
Several tones streamed by the one conductor cost more per push (two tones: about 2.3x the single-tone time
per push), so per-tone streaming does not reach all channels. The recovery is now the inverse of the net
rotation as one pulse, computed in fixed point by the conductor (matches the host bit for bit in the
emulator). Found on the way: the conductor's product table was 8-bit while it holds 32 x index (to 736),
so its Clifford recovery was wrong for most products; now 16-bit, and the emulator checks the conductor's
blocks and recovery words against the host's copy.

2026-12-21, board runs of the stress, RB and reset tests (g1-bfg1-chirp3, emulation off on the board). Active
reset through the conductor works: one round brings the excited population to the readout floor for both
preparations; more rounds do not improve it; feedback latency 198 G after the window end (emulator 170 G).
Queue stress: repeated readouts are clean down to 422 G spacing on the board, against 358 G in the emulator.
An intentional result-FIFO overflow leaves a sticky lost flag that clear_flags does not clear and that
persists into later runs until the image is reloaded (to fix: a FIFO/flag reset at run start). 1025 and 1088
windows both gave 1025 results, with full/lost not raised at 1024/1025 as the description predicts (check
whether the PS drains during the run). The cmdq part played one pulse for 7..16 starts (test or player: open).
RB: the player plays 2 G gates from its tables; a conductor start costs 390 ns on the board against 190 ns in
the emulator (conductor model 2x optimistic: open), so streamed RB at full rate runs late and paced RB still
shows late flags. This supports in-player random sequencing (lab/qick2-randseq).

2026-12-21, use cases against the QICK II architecture (`slab/notes/qick2-usecases.md`, branch
lab/qick2-usecases): 24 use-case families with requirements on rate, granularity, length,
channels, decision latency, per-gate data, waveform memory, result bandwidth, coordination and
sync; verdicts against the player/conductor architecture; seven emulator checks
(`slab/sim/usecases/usecases.py`, all pass: QEC-like cycle with conditional reset on 4 ancillas,
cross-channel feed-forward from 47 G, 16 independent Ramsey sweeps, 10^4-pulse XY-4 at 2 G,
a sweep inside a 1000-gate sequence, 16 tones a pulse every cycle, random sequence limited by
the 4096-entry schedule). Main finding: the built images do not wire readout bits to the
players' result bus, so feedback goes through the conductor (374-435 ns measured) instead of
the model's ~90 ns. Gaps G1-G15 and seven decisions for the lab head listed.

2026-12-21, deterministic Stark phases on many mode frames (`slab/notes/qick2-phasetrack.md`):
recommended a phase group per build-time set of tones (M frames, every pulse adds constant +
rate x duration increments to all of them, the block after the dispatchers so it sees started
pulses in true order whatever the branches). Model `qick.qick2.phase_engine`; check
`slab/sim/usecases/phasetrack.py`: M = 12 on 1 tone and on 3 tones with a conditional
sideband, repeat until success and a swept-length sideband; the pulse list equals the replayed
circuit and 638/638 and 678/678 frames are exact; mutants (no rate, 3-cycle lag, no "before")
caught; compile-time tracking along the bit-0 path wrong for 587/600 reads.

2026-12-21, phase group revised to the multimode measurement code's needs
(`slab/notes/qick2-phasetrack.md`): reference M = 8 (est 1.3k LUT, 4 RAMB36, no DSP), signed
vectors with a diagonal, a rate per frame added every cycle (no multiplier, holds in gaps),
per-shot preload and rates, a software offset on chosen reads, snapshot readback with an offline
predictor (`PhaseGroup.resolve`). The rate x duration term is now a build option, off. New check
`slab/sim/usecases/phasetrain.py`: 7 modes, 2800 pulses per shot at 55.8 ns, ordered, random order,
and with a mid-train conditional pulse; every phase within 0.004 degree of an independent
floating-point ledger; five wrong ledgers caught. `phasetrack.py` still passes. No RTL yet.

2026-12-21, one image per board (`slab/notes/qick2-one-image.md`): a fixed architecture with
sequences streamed from board memory (1, 4 or 8 bytes per pulse), readout bits to every player, 8
frames per tone, constant and interpolated envelopes; no phase group, random generator or hardware
ramps. Model `qick.qick2.stream`, checks `slab/sim/usecases/streaming.py` (6/6): 1e5 random gates at
3.7 ns on 16 channels, non-repeating trains with precomputed phases, branches with frame updates,
arms with their own streams (5.7 us table head). 16 channels underrun above about 6.3 GB/s from the
PL memory (modelled, not measured on a board). Use cases: 11 pass, 11 with a limit, 2 fail. Estimate
93 % LUT with 16 channels, 73 % with 12. Dead end: a memory model that charged every refresh missed
while idle made branches look far worse than they are; stalls now end when they would have.

2026-12-23, PL DDR4 benchmark image (lab/qick2-ddr-bench; built and simulated, nothing on a board yet). Every
streaming figure assumes 6.3 GB/s from the ZCU216's PL DDR4, scaled from published tests of other boards. The
image puts 16 stream readers with modelled rings, the conductor and a writer directly on the stock memory
controller and measures rate, latency, gaps, ring level and data errors. Simulation: 95 of 95 checks, every
counter against a scoreboard or an injected fault. Bugs it caught on the way: ring free space computed with a
truncated and then an unsigned term. Build: setup +0.193 ns, hold +0.010 ns, bus skew met, 5.5 % LUT. A first
build had the controller's narrow-burst option on, unlike the stock images; rebuilt, and the packaging now
compares the controller's settings. Next: run `q2ddr_bench` on a board, then put the measured rate and
stalls into the streaming model. See `notes/qick2-ddr-bench.md`.

## 2026-12-23: PL DDR4 measured on a board (branch `lab/qick2-ddr-bench`)

The benchmark image ran on a ZCU216 in 72 s with no wrong data. 6.9 GB/s sustained, 6.0 GB/s usable by 16 paced
streams with writes going on, longest wait 3.1 us. The streaming design assumed 6.3 (planning on 5.7) and about 5 us.
Latency under load is 1.0-1.2 us, twice the assumed 0.5. Table in `slab/notes/qick2-ddr-bench.md`.

## 2026-12-23: streaming hardware (branch `lab/qick2-stream`)

RTL that plays pulse records from the PL DDR4 into every tone player: shared burst reader, 16 KB ring and unpacker per
channel, stream blocks in the player (`STREAM`, off by default). Simulated bit-exact against the emulator: 1e5 random
gates at 3.7 ns on 1 and on 16 channels, all formats, branches, reopened streams, late data. 786 LUT per channel and 749
for the reader, routed out of context; 13.3k for 16 channels against 14.4k estimated. Two-channel image
`g1-bfg1-stream`: setup +0.076 ns, hold +0.010 ns, bus skew met. Nothing has run on a board.

What went wrong on the way:
- A mutant that lost a header passed. The bench takes arrival times from the RTL, so lost data looked like late data. It
  now limits how long the player may wait.
- The first "late" cases never emptied the ring: 12,000 one-byte gates fit in 16 KB.
- The core bench first started its streams before they were loaded, then used sub-clock offsets the generator does not play.
- The board test's first "wrong order" fault was a shift by one gate, which looks like cable delay. It now swaps gates.
- The dry runs of `q2t10_phase` and `q2t08_startslip` fail on a busy machine: they check start times against the real
  clock. The base branch does it too (16 runs each: `q2t10` 16 failed there and 15 here, `q2t08` 3 and 6).

The measured memory lengthens the head after a branch to 7.6 us when 16 channels branch at once. Next: run `q2t17_stream` on
a board; let the conductor write stream addresses. See `notes/qick2-stream-rtl.md`.

## 2026-12-24: streaming on a board (branch `lab/qick2-stream`)

Image `g1-bfg1-stream`, test q2t17, on a ZCU216. **Play**: 20 shots of 1e5 random gates at 3.7 ns on both tones at once;
the players counted all 4,000,040 pulses, no late, stale, underrun or lost-command flag, no read error. **Underrun**: flagged
with its time when the data could not be there. **Pattern** (20000 gates of 119 ns, the last 110 captured, 3000 plays averaged
because the tone is far below the receiver noise in one capture): 110 of 110 gates in the right quadrant, 4.2 deg scatter,
so the right records play at the right times at the end of a long stream. The first run of the pattern part failed for lack
of averaging, not for a fault. At 3.7 ns itself the order is checked in simulation; on the board only counts and flags.

## 2026-12-24: conductor streams, eight frames, result bits (branch `lab/qick2-stream`)

Three options for the one-image design, each off by default and simulated against the emulator on the whole core:
`[conductor] stream` (the conductor writes stream addresses and reads a stream itself), `[player] frames` (eight phase frames
with rates, set, prepared values, updates without a pulse, readback) and `[player] bits` (readout bits, a second threshold and
parity or at-least-n of them to every player). Notes: `qick2-stream-rtl.md` 5, `qick2-frames.md`, `qick2-bits.md`. Board tests
q2t18, q2t19, q2t20: dry run only.

- **Fault in the first streaming image** (the one that ran on a board): after a stream block whose next is Stop, the player
  still waited for a stream header, so the next command raised a false underrun flag. The stage-1 benches always followed
  such a block with another one. Fixed, with a bench suite and a mutant. On the old image, end a stream with a table block.
- The frames cost 966 LUT per tone, not the 150 estimated: rates and prepared values are most of it.
- The first dry-run fault of q2t19 for a wrong frame passed: with the frames in cyclic order, a shift by one looks like delay.
  The order is random now.
- A core-bench case ran with too little lead for the conductor (34 commands per shot); its late flags looked like a
  frame fault at first.
- The emulator had the readout bits at the players 3 G too early, seen only where the decision came at the very limit (4 of
  64 rounds). The time of every bit is compared now. Simulated latency from window end to conditional pulse: 56 G for a
  direct bit, 60 G for a derived one, against 198 G measured through the conductor.
- **The emulator's conductor is too fast**: a slot write in a loop takes 130 G in the RTL, 98 G in the emulator (its cycles per
  instruction are a rough model: a taken branch costs 6 clocks, not 3, a multiply 4, not 2). This may be most of the
  198 against 170 G seen on the board. `slab/sim/qick2_conductor/model/rq_timing.py` has the exact costs. Not changed here;
  the new board tests leave room for it.

## 2026-12-24: conductor streams, frames and direct feedback on a board (branch `lab/qick2-stream`)

Image `g1-bfg1-branch` on a ZCU216, two tones.

| Test | Result |
|---|---|
| q2t20 feedback without the conductor | from the end of the last window to the conditional pulse: **54 G (100 ns)** on a result bit, one or two thresholds; **60 G (112 ns)** on parity, majority, any or all of three windows. As the emulator. Every branch went the way the measured I values ask for. Converters and cable not included. The run is marked failed for a wrong expectation in the test: six different outcomes occurred where it wanted exactly five; all six are possible with noise. Corrected |
| q2t18 streams chosen by the conductor | pass: 3 x 20000 shots, a new random sequence per shot and tone, 82 million gates per tone at 3.7 ns, counts exact, no flag |
| q2t19 eight frames | pass: frames read back bit for bit after 20000 shots with new values every shot (three seeds); captured pulses in all frames have the predicted phases, none more than 45 deg off |
| q2t17 streaming | pass again on this image |

With the conductor in the loop the same feedback took 374 to 435 ns.

## 2026-12-24: qubit tests for streaming and direct feedback (branch `lab/qick2-qubit-tests`)

Two board tests for `g1-bfg1-branch`, dry runs only. Checks: `slab/tests/test_qick2_qubit.py`.

- **q2t21_rb**: randomized benchmarking with all sequences in the PL memory. The conductor only takes the next one from a
  list, so its speed no longer limits the gate rate, which is what made q2t15 late. The memory is read back and every
  sequence multiplied out before anything plays. Planted 1.0e-3 per gate plus T1 and T2: comes back within its error.
- **q2t22_reset**: reset decided in the drive player on a direct bit, 1 to 4 rounds. The planted fractions come back in all 18 rows.
- Every planted fault fails its test: swapped gates, wrong recovery, missing pulse, inverted threshold, the two ways swapped.
- The readout's "lost" flag that `clear_flags` leaves set (seen after q2t16) has a clear bit of its own: bit 1 of the
  readout's CTRL register. The new tests use it and stop if a flag stays set.
- `g1-bfg1-branch` has the fix for a stream block followed by Stop (fda359483 is in its source commit). The RB blocks still end
  with a short table block, so they would also run on the older image.
- First faults of the tests themselves: the fit with a free end value gave a tiny error bar when the sequences were too short
  (now "not resolved"), and the excited fraction of a row without a single e shot came out at the search limit (now 0 with
  a one-sided error).
- DRAG sign: the dry-run transmon of `q2_qubit.py` drives with eps a^+, but a generator that plays Re[env exp(+j theta)] drives
  with conj(eps) a^+. The best beta of the simulation therefore has the opposite sign from a real qubit's. Found by
  calculation, not measured; the crossing that q2t11 measures on a qubit is right either way. Not changed here.

## 2026-12-24: three levels in the RB and reset tests (`--ef-freq`, branch `lab/qick2-qubit-tests`)

- Why: two readout clouds do not mean two levels. If f lies in the e cloud, an f population looks like e, a ge pi pulse does not move it,
  a reset cannot remove it, and an RB curve ends below 1/2.
- Pi pulses before the readout (none; ge; ef ge) move g, e or f into the g cloud: three rows give three populations. A
  readout that shows g as e without changing the state lowers their sum below 1, so it cannot be taken for f. A fourth row (ge ef ge)
  gives the error of the ef pulse.
- An f population at rest is itself enough for an RB curve to end low: with a fixed rate e -> f from heating, driving the qubit keeps
  e near 1/2 instead of its small value at rest, and f rises with it. The end is then the same for every gate spacing; leakage in the
  pulses gives an end that falls with the spacing. The second set (`--idle-ns`) tells them apart. In RB, g - e ends at 0 in either case.
- Reset: the likelihood of every pattern of bits in up to five readouts separates the causes because they repeat differently: f stays,
  a misread does not, a transition changes all later readouts. Dry runs with each cause planted alone: it comes back, the others stay
  at zero (`test_reset_mechanisms`, `test_rb_three_levels`).
- After a 1, pi ge then pi ef: e goes to g in one round, f in two.
- The first version of q2t22 kept only the last readout of a row, so such questions could not be answered from its shots. With
  `--ef-freq` every readout is stored.

## 2026-12-24: 16 channels with streaming, trial placements

Build 1 of `x16-stream` stopped: routing congestion. Two trial placements, no second build. Setup after physical
optimisation went from -0.171 to -0.036 ns, but 98 % of the CLBs are still occupied (`x16-slim`, which met timing: 88 %).
Numbers and what was changed: `slab/notes/qick2-stream-rtl.md`, section 8. The stream benches (short), the conductor-port
bench and 647 Python tests pass with the changes; two new mutants for the ring enable are caught.

## 2026-12-25: 16 channels with streaming, a routed trial

Trial 2 of `x16-stream` routes completely: setup -0.068 ns (494 endpoints, all over the players, mostly wiring), hold and bus skew
met. Not a delivery: it misses setup and lacks the ring RAMs' own enable. Full build from the current RTL started. The
conductor-port bench passes with the ring enable (14 runs, 0 problems). What frames, streaming, slots and fewer
channels would save, measured: `slab/notes/qick2-stream-rtl.md`, section 8.

## 2026-12-25: the number of phase frames is a setting per channel

`frame_count`, 1 to 8, default 3, for the image and per channel. Frame k and its rate keep their numbers at every count. A
frame a channel lacks is refused by name in the library, the compiler and the emulator; the player does not alias it onto another one
but reads 0, updates nothing and sets `unsupported`. Three frames save 506 LUT per tone against eight (synthesis, same RTL).
Rules, checks and costs: `slab/notes/qick2-frames.md`. A 16-channel image with three frames everywhere (`x16-frames3`) is being built.

## 2026-12-26: 16 channels, three frames: 0.06 ns short after shortening player paths

The first build with three frames missed setup by 0.305 ns. Shorter paths in the player (same timing at the outputs) brought the same flow to
-0.058 ns, 475 endpoints; hold and bus skew met. Place directive `ExtraNetDelay_high` looks best. Diagnosis, table and builds:
`slab/notes/qick2-stream-rtl.md`, section 8.

## 2026-12-26: about 30 % fewer LUTs for the 16-channel image, measured per block

Sine arithmetic of the generator and readout, and the player's slot accumulators, moved into DSP blocks. Routed out of context:
generator 4581 to 1932 LUT, readout 5348 to 1539, player 5840 to 5093, slack about the same or better except the readout (+0.74 to
+0.62 ns). About 70k LUT less for the image (estimate). Outputs and cycle counts unchanged. No 16-channel build yet. `slab/notes/qick2-lean.md`.

## 2026-12-26: second version of the lean blocks, for the timing of the 16-channel image

The failing paths of the first version's 16-channel builds after phys-opt (0.06 to 0.09 ns short) are nearly all older paths of the player and stream channel,
mostly wire and clock skew. The CLB count is set by flip-flops. Changed: long delays as SRLs, slot steps in the DSPs, no logic behind the
block word RAM, copies for far wires. Routed out of context: player 12524 to 11212 flip-flops, generator 9546 to 6839, readout 5169 to
3929; slack within 0.03 ns or better. Not in an image yet. `slab/notes/qick2-lean.md`.

## 2026-12-26, evening: a 16-channel image with streaming and three frames meets timing

`x16-frames3` (4 slots, streaming, readout bits, 4 readouts) from commit 44e8b4630: setup 0.000 ns, hold +0.006 ns, bus skew met, routing clean, no
constraint changed. There is no margin, and it took five polish rounds; the build with fewer LUTs (`lab/qick2-lean`) is running to get some. Not on a board
yet. `slab/notes/qick2-stream-rtl.md`, section 8.

## 2026-12-27: 16 channels on a board; the memory path was limited to 3.2 GB/s

`x16-bfg1` (20 mA DACs) meets timing and runs on a board: identity, chosen sequences and combined readout bits pass. 16 channels streaming at one gate
per 3.7 ns ran dry: the interconnect in front of the DDR4 controller switched on the PS clock (100 MHz). Fixed in the generator, with a check in the
build and a rate measurement in q2t17; the image is being built again. `slab/notes/qick2-stream-rtl.md`, section 9.

## 2026-12-27, afternoon: 16 channels stream at the full rate on a board

The image with the interconnect on the memory clock (`x16-bfg1b`, commit 669a4f43b) meets setup (0.000 ns), hold (+0.001 ns) and bus skew, and passes on
the board: identity, 100000 gates on each of 16 channels at one byte per 3.7 ns, underrun flags, chosen sequences, phase frames at the default rate and
combined readout bits. Memory path measured at 6.8 GB/s (3.2 before).

## 2026-12-28: the slim 16-channel image meets timing and runs on a board

`x16-slim-bfg1` (lean player, generator and readout, same features and programs as `x16-bfg1b`; commit d902159af) meets setup (+0.001 ns), hold (+0.008 ns)
and bus skew. 85 % of the CLBs instead of 98 %, 42 % of the LUTs instead of 54 %, 41 % of the DSPs instead of 27 %. On a board it passes the same tests as
`x16-bfg1b` (identity, 16 channels at the full rate, 6.85 GB/s, chosen sequences, frames, readout bits) and the reset that reads until g.

What closed it: a fresh placement (`ExtraNetDelay_high`) with 80 ps more setup uncertainty on the fast clocks, taken off again before physical
optimisation and routing (`set_clock_uncertainty -setup 0.080`, then 0). Two placements without it stopped at -0.040 and -0.057 ns, and further rounds of
physical optimisation and rerouting on them did not move: a placement that is short by that much is better thrown away than repaired.

## 2026-12-27: scans for a better reset by readout (branch `lab/qick2-qubit-tests`)

The branch has `lab/qick2-stream` merged, so the qubit tests run on the 16-channel image. Two new board tests, dry runs only so far:
- **q2t23_readout** takes two readouts per shot at every combination of readout frequency, amplitude and window. It gives the separation, the
  transitions driven by the readout, and what a reset with that readout would leave. The first estimator (second readout after a clear first one)
  missed part of the decays, because a shot that changes inside the first window is not chosen; the likelihood of all bit patterns does not.
- **q2t24_ef** fits frequency and amplitude of the e-f pulse from 1 and 5 pulses in a row.
- First board run of both: q2t24 found the e-f amplitude 14 % below pi amplitude / sqrt 2, the default of `--ef-amp`: calibrate it. q2t23 took f to lie in the
  e cloud; on that sample f moves towards g at other readout frequencies, and the ranking was wrong. With `--ef-freq` g, e and f are now three clouds of
  their own (`q2_levels.three_clouds`), also in what a reset would leave; dry runs plant an f cloud near g.
- **A fourth level.** On a warm qubit the reset with ge and ef pulses kept leaving more than the three-level model says. In late rounds a clear e reading,
  followed by both pulses, was mostly followed by e again: a state that no pulse moves. With h (third excited state) in the model the misfit of all bit
  patterns halves and an odd "error of the ge pulse after a decision" goes away. `q2t24_ef --fh-freq` calibrates the f-h pulse, `q2t22_reset --fh-freq` adds it to
  the reset and h to the analysis.
- **Order matters after a misread.** On a board the f-h pulse calibrates cleanly, but the reset with all three pulses gains little: ge, ef, fh in a row
  take a g that was read as e to h, and it needs three rounds to come back; levels above h stay too (a thermal ladder at one temperature describes the
  populations). An exact search over all rules based on the bits so far (offline, with the fitted model) gives a simple one: a 1 that follows a 0 gets
  only the ge pulse, any other 1 all pulses. `q2t22_reset --history` has it: the player remembers the last bit by the block it is in (two chains of
  decisions), no conductor code and no added latency. Up to 10 rounds now (`--rounds`; the final readout's result bit moved from 4 to 15). Dry runs with
  planted misreads: the new rule leaves less; a player that forgets the last bit is caught by the pulse count.
- **Correction: those were not misreads.** On a board the rule above brings nothing. In rows without pulses an e that follows two g readings is followed by
  e again in about nine of ten cases, and a ge pulse clears only about half of them: the readout lifts g for real, often by more than one level. The
  model with single steps had put these jumps into its misread parameter.
- **Read until it is clearly g (`q2t25_until`, the lab head's idea).** A strict threshold accepts only a clear g and the rounds end there; a clear e gets
  pulses, in turn ge / ef ge / fh ef ge, or drawn; between the two (the second threshold) the qubit is only read again, since a pulse would excite a g. The
  conductor decides (`sw/s3_until.c`), so every shot has its own number of rounds and the experiment starts when the qubit is ready. The host rebuilds the
  whole plan (windows, tags, times, pulses) from the results and refuses a run that differs. Checks after the reset separate what it left from what the
  checks themselves excite. Dry runs, emulator and two planted faults pass.
- First board run: the reset works from rest, e, f and h with every window and pulse as the results ask for. With a shorter round every run was refused:
  the readout tone started late. The program sent the next readout's start after the decision, 414 G after the window's end; that is too short on a board
  (629 G was enough) and the emulator had not shown it: its conductor is faster than the real one (as in q2t04). Now the start goes out before the
  decision, because a readout follows in any case; only the tag of its window depends on the result.
- With that change the shorter rounds run clean on the board: no late start, every window and pulse as the results ask for. Drawn pulses need more rounds
  than pulses in turn from the higher levels, and are not better in what is left, so in turn stays the default.
- **Shots that never read g.** About one in a hundred gives up after 25 rounds and still reads excited in the readouts after it: probably above h, where no
  pulse acted. `q2t24_ef --hi-freq` calibrates h to the next level; `q2t25_until --hi-freq` adds it as a fourth pulse in the turn. A transmon model through
  the three measured lines predicts the line and that it moves with charge by a few MHz, so the calibration fits two lines and their split. The step after
  that moves by tens of MHz: no single pulse covers it.
- **A gentler readout confirms (`--confirm-freq`).** The last readout before the experiment is the one whose own excitation nobody corrects. After a clear
  g one readout at a frequency that excites less must agree. f lies nearer to g there, so its axis is turned from e towards f (`--confirm-turn`). The block
  after a decision is then not known in advance: its start is sent after the decision, 800 G after the window's end.
- **Result of the read-until-g reset on a board.** With four pulses in turn it ends in the same place from rest, e, f and h. What the next readout then
  shows is mostly what that readout excites itself: with a weaker one (`--gentle-for check`) it shows less, while the estimate of what the reset left stays
  the same within the uncertainty of the fit. That uncertainty now comes from the clouds' centres and widths, not from the number of shots. A confirming
  readout brought no consistent gain and doubles the time: off by default.
- **Read g where the resonator stays empty.** Two readout settings can separate g from e equally well and still excite the qubit very differently. On the line that
  the resonator has with the qubit in e, a qubit in g keeps few photons, and what is lost from g per readout is then ordinary heating within the errors. The price: f
  lies near g there, and e itself is moved more often. So the reset reads where e and f both stand clear of g, and the readout after it, which only
  asks "is it still g", uses the e line (`--confirm-freq F --gentle-for check`). `q2t23_readout`'s ranking is for the reset alone and does not show this;
  compare the "lost from g" column. The raw loss contains the heating between the two readouts: subtract it before comparing.
- **The readout pulse may end before the window (`--read-early-ns`, `q2t23_readout --woffs-ns --read-extra-ns`).** What is played later than the signal's travel time
  before the window's end is never seen but still excites. A window that starts as soon as the signal arrives and a pulse that ends 0.3 us before it kept the
  separation, took 1 us off a 4.6 us pulse, and the reset left less in fewer microseconds.

## 2026-12-28 Qutrit benchmarking (`lab/qick2-qubit-tests`)

- `q2t27_qutrit`: every qutrit Clifford is at most six half pulses on g-e and e-f (5.25 on average) and a diagonal gate that costs no time. Each pulse is one stream record
  whose frame increment holds the diagonal gates and the light shifts; two phase frames of the drive keep the two transitions' phases. This uses streams, frames and the conductor
  in one experiment. Dry run: the emulator plays the pulses and phases that are in the memory, and with only decoherence planted the result is the calculated limit.
- **Tuning with the benchmark needs the couplings.** One value scanned alone gives a biased result: the four light-shift phases and two amplitudes act together (equal shifts on both
  transitions cost nine times what opposite ones do). The curvature follows from the group, so it is computed and only the position of the maximum is fitted. A curvature fitted
  to the data was too uncertain to be of use.

## 2026-12-29 Real-time tracking of frequency and charge parity (`lab/qick2-qubit-tests`)

- `q2t28_track` with the conductor program `s3_track.c`: a shot ends in a reset by reading whose first readout is the outcome; from it the conductor moves its estimates and writes the next
  pulse's frequency into a slot. The log is in the conductor's RAM (`cond_read`), because the result FIFO holds only 1025. It runs on a qubit, all stages, no flags. Results are not recorded here.
- A wait longer than 65535 G (122 us) must be split over blocks: a pulse's start is 16 bits.
- **A parity probe must be a quarter turn of the present splitting.** The splitting drifts, so a fixed probe length can become blind without any flag. The test now refuses one that sees less than half.
- **Do not bin correlations by the time between two shots** when a shot's duration depends on its outcome (reset by reading): a narrow bin selects outcomes. By shot distance it is clean.

## 2026-12-28 Feedback during a measurement: the loop (`lab/qick2-follow`)

- The readout's trace (one demodulated point per R clock while a window is open) is all that a feedback loop needs: no new stream and no command per
  update. `q2_follow_loop` filters it and gives a slot value (steer a drive) and two bits (answer a jump). Design and delays:
  `notes/qick2-follow.md`. RTL equals its exact model; not in an image yet.
- After a fire the filter must be preset and stand still until the answer shows in the record; otherwise one jump is answered several times.
- **In the core, the library and the emulator.** `[follow] loops`; registers, log, slot writes into the players, bits through `q2_bits`. The whole core equals the
  models to the DAC words. A sample reaches the players as bits after 36 G and as a slot value after 54 G.
- The dry run of the board test found a design mistake that neither the loop's bench nor its model could: with only the state bit in use a crossing still restarted
  the filter, so the state never stayed up. Bench and model agreed because both did it. Now a crossing restarts the filter only when the "fired" bit is on.
- `run_core.py` treats a tone as the readout only when it is the second on its channel: use the `s3-bf1-chip` configurations there, not the BFG1 ones. `Q2_FOLLOW=1` runs the
  feedback case alone, which is much shorter.

## 2026-12-28 Feedback during a measurement: on a board (`lab/qick2-follow`)

- `x16-slim-bfg1-follow` closed at +0.010 ns with 110 ps of margin while placing (the run with 80 ps was stopped at -0.091 ns after its first repair). Setup and hold were met but one bus skew was not
  (a player's register word, 4.45 of 4.0 ns): `route_design` does not repair a bus skew by itself. Unrouting the two slow address nets and routing them again with `-delay` fixed it and
  changed nothing else. **A build must count bus skew in what it calls met**; the delivery tool did refuse it.
- `q2t26_follow` passes on the board. The first runs found three things that the dry run could not: a target table that was too long (the dry run did not load the tables; it does now), a round that ended
  before its last level, and the state bit, which needs `bits_config(second=True)` (note `qick2-follow.md`). No change of the image.

## 2026-12-28 Configurator (`lab/qick2-configurator`)

- **Size:** the block sums miss what routing adds, and slices fill before LUTs. The verdict scales the sums by the one 16-channel image built
  from today's blocks and orders builds by LUT % + FF %: 86 closed (after misses), 111 closed only after repeated repairs. One point per class,
  so it is a guide, and it says nothing about timing.
- **Several qubits per chip:** one player per qubit that plays its gates and its readout tone, with the readout in phase frame 1. A separate multi-tone readout
  block per chip made 4 chips x 3 qubits too big (122); without the blocks it is 78. Checked in the emulator (independent gates, common readout, readout phase unaffected by
  the gates' virtual phases). Not checked: the DAC sum's headroom with several tones at once, and crosstalk between tones on one line.

## 2026-12-29 Many qubits at the same time, mixed experiments (`lab/qick2-lanes`)

- `q2t29_lanes`: every qubit has one player and one readout and steps through its own list; all sequences of a shot end at one common readout. T1, Ramsey, echo and benchmarking are all streams (a sparse record has
  the gate, the time to the next and an added phase), so the conductor (`s3_lanes.c`) has one mechanism and knows nothing about experiments. The player's tables hold six gates and the readout pulse.
- 12 qubits: a run of 1000 shots needs 2.8 s with 2.4 ms between shots, against 12 times that one after the other. Dry run: pulse by pulse in the emulator, planted values come back, exchanged or
  stretched sequences are seen. Not yet on a board.
- The dry run found a mistake: the closing block (8 G) after a stream still ran when the same player's readout was due, which then was 6 G late, with the flags. Leave at least that much (`TAIL`). With
  a separate readout tone (`q2t21_rb`) it cannot happen.
- Frequencies of tones that share a DAC need a check of all images and mixing products before the qubits are grouped.

## 2026-12-29 Core simulation with three tones on a channel (`lab/qick2-lanes`)

- The one-chip simulation of the 12-qubit BF1 image (three players and three readouts on one DAC and one ADC) reported "loop decisions" as failed. The firmware was right: `s3_reset.c` reads out with the
  channel's last tone, here tone 2, and `run_core.py` looked for tone 1. The check now takes both tones as `q2_build.h` does. On the saved output of the same run the loop's pushes, results, DAC words
  and emulator comparison agree; the third player's own registers had not been read in that run, so the loop case is simulated again. That run passes, the third player's flags and pulse count included.
- The printed split of the loop latency used results of a later case; now only the loop's own windows (ADC to bit at the conductor 28 G, bit to command 110 G, command to DAC 96 G, together 234 G).
- `Q2_CASES=loop,ro,...` runs only these cases after the players' own. They do not depend on each other, so a long run can be split and its parts run side by side. Exception: `race` uses the readout case's templates and brings it along. Without it everything runs, with
  the same stimulus as before.
- A partial run clears the sticky system flags first: the clip case sets one on purpose, and in a full run only the readout case clears it, so the first loop-only run reported a flag that was not the loop's.

## 2026-12-29 The 12-qubit BF1 image is built (`bf1-four-chips`, UID 0x17BB4627)

- Both placements closed: 80 ps of margin while placing gave setup +0.009 ns, hold +0.010 ns (delivered), 110 ps gave +0.005 and +0.007. All bus skews met, no routing errors, in both.
- The report's CDC-13 count is three times that of the 16-channel image because there are 12 readouts for 4: the same template memories, with the same delay constraints.
- Not yet on a board. The one-chip simulation passes, and `q2t29_lanes` passes as a dry run on the delivered files.
- The dry runs with a real-time clock (`q2t10`, `q2t17`) miss their start times when many tests run at once: at most about five parts side by side, and with `PYTHONPATH` at the branch's `qick_lib`.

## 2026-12-29 No amplitude limits

- The lab head: no amplitude can damage the sample or the electronics. The board tests had default limits (0.05 of full scale, 30 dB of output attenuation, 0.22 for the readout); they are gone. The DAC supply rule (2.5 V in 20 mA mode) is a separate matter and stays.

## 2026-12-29 Board tests for images without raw capture and averager (`lab/qick2-cal`)

- The images `bf5` and `bf1-four-chips` have neither. Before: 6 tests stopped with a traceback on both, others because the channels of `bf5` have different numbers of phase frames, and several would have
  played on channel 0 by default. Now every test runs or says in one sentence what is missing, and with several drive channels it plays only on tones that were named (a guard under
  `load_tables`, not only in each test).
- `q2t30_cal`: level, readout and qubit frequency, pi amplitude, Ramsey, T1, single shots, from one I + jQ per shot. `s3_cal.c` takes rows of drive block, readout block, template and delay. Up to 1000 shots
  per run (the result memory holds 1024), 16 frequencies per run (templates).
- Qubit frequency scan: with a coherent 5 us pulse and 0.5 MHz steps the fitted centre was 0.24 MHz off, with an error of 0.03 to 0.05: the power-broadened line is not a Lorentzian and has only a few points. A second,
  finer scan at a quarter of the amplitude follows now; then the centre is right within 0.04 MHz.
- Dry runs on the delivered files, planted values against found: `bf5` f_r +0.350 MHz: 0.356(7), f_q +3.3000: 3.2989(10), pi amplitude 0.230: 0.2298(5), T2* 12 us: 12.0(9), T1 40 us: 41.0(1.7).
  `bf1-four-chips`, two qubits: all planted values back too. Six and three other seeds pass. A start to the wrong player, late commands and exchanged qubits are seen.
- The sign of the Ramsey correction (qubit = drive + detuning - fringe) rests on the simulated qubit's phase convention, as in `q2t29_lanes`. On a board: run `ramsey` twice, the second time the offset must be near zero.
- `q2t28_track`: the parts slope and lock failed in some dry runs, because the qubit's planted wander (4 kHz) did not average out over four runs. Slope takes 32 shorter runs and counts the scatter between them in its error, lock takes 12 runs and its limit follows the measured wander. 31 of 32 seeds pass (one slope stays below three standard errors and says so); with the loop off lock still fails, 3 of 3.
- Not on a board.

2026-12-29 q2t30_cal: with the pulse values expected on BF5 the finer qubit scan (step 0.45 MHz, about three turns on
resonance) came back 0.25 MHz off with an error bar of 0.03, and for some seeds saw no line at all. It now has twice
the points, and a third scan at 1/16 of the amplitude follows, also when the second saw nothing. The third scan is
within 0.01 MHz of the planted frequency in 16 of 16 dry runs (three pulse strengths). Not run on a board.

## 2026-12-29 Tile sync as a build option (`lab/qick2-sync`)

- `[clocks] tile_sync = true`: G and R come from the clock chip through a divider that starts on SYSREF and one MMCM, and the library aligns all converter tiles to the same SYSREF after every load. Without
  the option all 39 configurations generate the same files as before, byte for byte.
- The simulation found a mistake in the plan: with N = 35, 37 or 39 the MMCM locks in one of two phases of G and four of R, with 38 in two of R. Only N = 36 and 40 have a single one, so the option refuses the others.
- The converter IP silently ignores the sync setting unless tile 0 and block 0 of each tile are on. The generator switches them on, and the shell script now stops if a setting was not taken.
- A bench with wrong versions of the clock tree (divider not aligned, clocks released too early, and so on) catches each of them. The library's error paths run against simulated converters.
- Built for BF5 (`bf5-sync`, N = 36): both placements meet setup, hold and bus skew (WNS +0.000 and +0.009), and the core simulations pass with the new resets. Not on a board. Open points: section 5.1 of `slab/notes/qick2-phase.md`.

2026-12-29 setup `bf5-trace`: `bf5` with an averager (time traces averaged on chip), a raw capture and tile sync. The first BF5 images left
them out because the averager's table was in UltraRAM, of which 90 % is used; in block RAM (4096 entries, 24 blocks) everything fits (34 % of the block RAM).

2026-12-29 `bf5-trace` in simulation and dry runs: the averaging case failed because of the bench (run alone it loaded no pulse tables, and it took tone 1 for the readout, which
is a coupler tone here). `s3_avg` and `q2t05_avg` played only on channel 0 (DAC 20 on BF5): the readout tone is an argument now, by default the image's readout tone. An amplitude
scan stopped at 0.05 and `q2t09` refused a given pi amplitude above it, a leftover of the old limits: a scan now reaches 2.5 times the given pi amplitude. All tests that need an
averager or a capture pass as dry runs on this image, except `q2t02` and `q2t03`, which need two tones on one channel.

2026-12-30 `bf5-trace` is built: setup +0.008 ns, hold +0.007 ns, bus skew met, after two polish rounds (the second placement ended at -0.024). Eight board tests pass as dry runs on the delivered files. Not on a board.

## 2026-12-13: board server QICK <-> RISC-Q switch (lab/riscq-switch)

- Branch from `lab/box-detect`: its `qick/boardserver/` is identical to
  `lab/qick2-top`'s (the newest board-server code), without the QICK II work.
- `load_image(kind='riscq'|'qick')`, the supervised RISC-Q child, the
  personality record and name-server entries: `slab/notes/riscq-switch.md`.
- Measured here (offline): 226 tests pass (`test_boardserver`, `test_rfbox`,
  `test_box_detect`, new `test_riscq_switch` with fake child / fake registry and
  a stand-in `riscq.board.server` run as a real subprocess).
- Found: `qick.boardserver` has no Pyro or name-server code at all, so the QICK
  name-server entry is only made when `ns.qick_uri` is configured.
- RF-board pins vs RISC-Q constraints: no pin overlap; risk is the unused-pin
  default (from memory: weak pull-down) taking the bias switch and bias-DAC
  clear low and asserting two chip selects. Details and the read-back list in
  the note. Nothing run on a board.

## 2026-12-20: qick-serve: AVTT check, image kinds, bundles and run entries, proxy

- Branch `lab/qick-serve-v1` (from `lab/riscq-switch`). Features ported as
  ideas from the abandoned `qick.serve` package (`lab/qick-serve`) into
  `qick.boardserver`; nothing of the old package is imported. Protocol: the
  "qick-serve additions" section of `slab/notes/board-server-protocol.md`.
- DAC_AVTT: refusal before anything is touched (no RF procedure, no idle);
  `allow_avtt` lets `QickSoc` change the rail as before. Choice: a
  fabric-only image (kind not `tproc`) whose rail differs is refused even with
  `allow_avtt`, because `pynq.Overlay` never changes the rail.
- Image kinds: every non-tproc kind (including `riscq`) is programmed as plain
  fabric; the RISC-Q personality switch stays as it was and separate.
- Runs: one subprocess per request, exclusive like a load (`begin_exclusive`
  gained `info` and `ignore_label`: the caller's own queued jobs do not block
  and run after). Output files are sent after the board is released, as
  numbered `run_output` frames (4 MiB), then `run_done`. `cancel` with the run
  id stops a run. The job queue and chunk stores were not reused (built
  around tProc rounds and acks).
- Proxy: `call` with an allow-list file; changing calls take the board
  exclusively for the call. "Held by another client" = another client's
  queued job, a running job, a run, a load; no reservation request.
- Measured here (offline, fake board only): `test_boardserver.py` 81 -> 116
  tests, `test_riscq_switch.py` 18 unchanged, all pass. Nothing run on a
  board; `read_dac_avtt()` and the `pynq.Overlay` path are untested.
- Later the same day: on PYNQ 2.7 a run's process could not see the server's
  load. PYNQ 2.7's `Device` falls back to a private PL server per process
  when no global one serves the device (`pynq/pl_server/device.py`
  `Device.__init__`; the stock `pl_server` service serves only the XRT
  device), so `PL.bitfile_name` is empty in the child and a test downloads
  again (new converter latencies, new readout phase). The server now passes
  `QICK_SERVE_LOADED_*` (store paths, sha256, load id) in the run's
  environment when it loaded the image itself; the test compares sha256 with
  its build and sets its own process's PL record (`Device.reset`) before
  constructing with `download=False`. Chosen over a shared PL server (would
  change PYNQ's behaviour for every process on the board, and a stale socket
  breaks later ones) and over bypassing `Overlay.is_loaded` (would leave the
  record empty for drivers that read `PL.*`). 389 -> 390 tests, all pass.

## 2026-12-06: first board run of the line-2 candidate image (standard-zc)

- Start-slip fix (upstream log B29) and DAC dither stage (B9) both pass on a board in the candidate next line-2 default: no slipped start in 112, floor gone with 9-bit dither, noise unchanged, an ordinary resonator sweep equal in shape to stock.
- A reported "integrated readout fault" was a false alarm: the test read raw accumulated values, which skip the library's correction of the weighted buffer's constant offset (B31); at small signal the offset is as large as the signal. Lesson: say in the library that raw reads of a weighted buffer are uncorrected.
- Latency did not move with the crossing fix (0.15 ns), against a simulated 2 ns. Open. The lab images share about 15 ns of extra latency against stock that is not in the generator, the stage or the crossing.
- Not yet run: the library defaults decided today (dither on for RF, free-running phase reference, explicit grid padding), the explicit time-zero phase reference, and the line-1 image.
- Build tooling: a failed build left processes holding the build lock, so the line-1 rebuild sat queued for nine hours while reported as running. New launcher and waiter on the build branches.

## 2026-12-11: QICK II U2 image re-run with the fixed library

The U2 image (UID 0xCAB6AB05) re-run on BF1 with `lab/qick2-top` db1f467f, the library fixes made after the 12-06 run (multi-tone readout set written in the sweep, readout window time, RF In settle, q2t05 and q2t08 fixes), with no board-side patches. Every test that failed or errored on 12-06 for library reasons now passes:
- q2t05 short (2 us readout) and long (4 us, presum 16): 800 of 800 accepted (long errored on 12-06).
- q2t06 Rabi and resonator spectroscopy: counts complete, no late entries, no saturation.
- q2t07 transfer with DAC output options: passes (failed on 12-06 with empty rows). The sign-dependent step at 6809.4 MHz is present (+19 codes); the options change it: offset 64 removes it, an 8-bit dither nearly so, offset 0 or 8192 and 14-bit rounding do not.
- q2t08 start slip at amplitude 0.5: one phase cluster in every start, 0 of 160 at the slip step. At amplitude 0.05 it fails only on signal-to-noise (tolerance wider than half the slip step), with no slip seen; same as 12-06.
- RF In settle worked every time (first capture about 21 LSB, settled about 390 by the third).

## 2026-12-12: QICK II candidate-B generator against the stock generator on a board

Image `2026-11-30_standard-sgb` (the lab standard design with `axis_sg_b_v1` on generator 0) against r31 (same design, stock `axis_signal_gen_v6` on generator 0), library 0.2.450.2, one load each on BF1. The new generator matches the old one on everything measurable here; it does not beat it:
- resonator sweep through generator 0: same shape and scale within load-to-load scatter;
- linearity, no dither: both have the small-gain floor (the new generator's floor is slightly lower at registers 1-2 only, the same from 4 up); at the large end both within +0.1 to +0.5 % of linear;
- start coherence: no hard slips on either; partial counts (12 and 6 of 84) are within the load-to-load spread seen before;
- spurs: not measurable through the fridge (noise floor 17-20 dB below the carrier); needs a loopback or longer integration.
So on hardware the new generator's case rests on what it costs and enables (fewer DSP per channel, sample-resolution timing, chirps, absolute-time phase), not on output quality, which is the same. The small-gain floor is in the DAC, so it needs the dither stage with either generator.

## 2026-12-30 Pyro front of the board server (`lab/boardserver-pyro`)

- The board server can serve its loaded soc to old Pyro clients as well, so a board no longer has to choose between the two servers. A per-call lock is not enough (one `acquire()` is hundreds of calls
  around a background readout), so a Pyro client holds the board from its first hardware call until it disconnects or makes no call for 60 s. Rules and reasons: `slab/notes/board-server-protocol.md`.
- `QickSoc.start_readout` waits for the previous readout loop to stop. With a lock around both that is a deadlock (the test hangs without the front's own stop); the front ends the old readout first.
- A client killed inside `poll_data` is not noticed by Pyro, whose thread is waiting in the call and not reading the socket. The front looks at the socket itself.
- On the fake board `acquire`, `acquire_decimated` and `run_rounds` through Pyro work, and the first two give exactly the board server's results. Not run on a board, nor on Python 3.8 or PYNQ.

## 2026-12-30 Pyro front merged with the serving round (`lab/boardserver-pyro`, `lab/qick-serve-v1` merged in)

- The front was built on a branch without the server that is in use (`run`, `call`, image kinds, restart). Merged; both sides' behaviour kept. Conflicts where one side had to win:
  the GPIO expander lookup raises when the chip is not found (this branch) rather than warn and write to `/dev/gpiochip2`; `RFQickSoc216V1` keeps the bias voltages at a load (`bias_init='hold'`),
  where the server in use wrote 0 V.
- The front gives the readout thread the hardware lock, so a `call` of `poll_data`, or of `start_readout` over a running readout, would have hung the server. Both have their own path now; removing either
  makes a test hang.
- Tested on the fake board: stock image with a Pyro client, QICK II image with a `run`, stock image with a new Pyro client, twice in a row.
- Board server and Pyro tests also pass on Python 3.8.20 with NumPy 1.21.6 (a conda-forge environment on a PC, not PYNQ). Still not run on a board.
- Known from a board: a server started without `/etc/environment` and `/etc/profile.d/*.sh` sourced fails every load with "No Devices Found" (`XILINX_XRT` missing).

## 2026-12-30 First run of the board server with the Pyro front on a board (BF5)

- Started as one more choice of the board's existing daemon, with the DAC supply pinned at 2.5 V and `--keep-dac-avtt` (the usual image there asks for 3.0 V). Up in 13 s, supply unchanged at 2.49 V.
- Unchanged experiment code through Pyro gave the same results and the same job times as with the stock Pyro server on the same image: readout separation and fidelity, feedback in the tProc, T1, a swap calibration.
- The readout phase moved at the start, as at every start on this board (no tile sync in that image).

## 2026-12-30 Pulse tuning in the QICK II calibration (q2t30: drag, fine)

- A drive line that saturates makes half the pi amplitude the wrong 90 degree pulse, so the two amplitudes are now found separately, from trains of pulses.
- Checked on the simulated transmon only, with three strengths of saturation: DRAG 0.46 to 0.53 ns where 0.47 is ideal (sign wrong, see the entry on it below: -0.47); planted amplitudes come back within 1 %. Then on a qubit (BF5): the DRAG scans agree at 1, 2 and 8 pairs, with the slope of the theory, but the zero lies several ns away from the ideal value, so the scan range must be wide.

## 2026-12-30 labdev's experiments on QICK II

- labdev's experiments all hand a description of the sequence to one function, so the backend is that function for QICK II: the experiments stay as they are.
- What a shot does is data, not a program: per sweep point a list of timed events (start a block, open a window, decide on a bit) that one small conductor program plays. Pulses closer than
  2 us are one block of the player, so the conductor's speed does not limit the gate rate.
- On the emulator and a simulated qubit: Rabi, T1, Ramsey, a resonator scan, active reset, heralds, readout windows, simultaneous pulses, 300 pulses in a shot, 401 points.
- Then on a qubit (BF5) through labdev: its Rabi, T1, Ramsey, echo, single-shot, heralded-shot, active-reset and randomized-benchmarking experiments ran as they are, no run with a timing fault. About 6 s per acquisition go to starting a process on the board.

## 2026-12-30 A process that stays between acquisitions

- An entry of a board-server image can have `keep_s`: its process waits for the next run of the same entry, image and load instead of ending, and `q2seq`/`qexp` take part. The board server
  starts it, hands it the next command, and ends it before a load or restart, after the idle time, and with a run that times out or is cancelled. Every run still sets all of the program, tables
  and converter settings again, so other work on the board in between does no harm.
- Tested on the fake board and in the dry run: the data are the same as from new processes. On BF5 a benchmarking run of 30 acquisitions fell from 245 s to 81 s; one acquisition on the board from 7.4 s to 1.7 s.
- A cancelled run used to end without switching anything off, because Python leaves at SIGTERM: the conductor could play on. The harness now stops as after Ctrl-C, with every player held.

## 2026-12-30 Traces and readout weights for labdev's experiments on QICK II

- Traces need no raw capture and no averager in the image: the bins are readout windows one right after the other (the readout chains them without a gap, coherent), 16 in a shot, moved along from
  shot to shot. A trace of N bins takes N / 16 times the shots, which an image with an averager would save.
- Weights use the readout's own weight memory (one per 8 ADC samples, 1024 at most), in labdev's columns and scale; a reset can decide on a weighted result.
- Checked on the emulator and the simulated qubit only.

## 2026-12-30 Trigger outputs in QICK II

- A trigger output is a tone player with pins in place of the generator, so triggers have blocks, loops, slots, branches and flags without a second
  scheduler. Note: `slab/notes/qick2-triggers.md`.
- The pins change in the clock in which a DAC word of the same player time leaves the core. What the RF-DAC adds after that is not measured.
- Output registers in the I/O blocks would have had 0.03 ns between pins instead of 0.23 ns, and setup timing passed; only the pulse-width report
  showed that these banks need a clock period of 8 ns or more. Worth reading that report for any output at G.
- A branch in a player needs its result bit written after its block began. A bit written earlier counts as stale (as designed); the first version
  of the bench had it wrong.
- Next: a full build and a scope: offset to a DAC pulse, jitter, rise time.

## 2026-12-30 Readout windows from a player (experiment)

- A slim player's records, turned into window commands, play blocks of windows without the conductor: zero gap, down to every even G cycle, sums equal to one long
  window. This needs a second word port into the readout; through the conductor's port windows shorter than 3 clocks are lost in long series.
- The price is a player per readout: 1852 to about 6100 LUT. Stripping what windows do not use saves 3 % of the player: the sequencer is what costs.
- Recommendation: keep the conductor's windows; for traces, try a repeat count in the window command (not built). `slab/notes/qick2-readout-player.md`.

## 2026-12-30 The simulated transmon had the wrong sign of DRAG

- `q2_qubit.QubitSim` put the drive's complex amplitude on a^+ where the DAC's wave, Re[z exp(+j w t)], belongs on a. That is a transmon with the opposite anharmonicity: its ideal DRAG came out as
  +0.47 ns, and the right value is -0.47 ns (Q = drag x dI/dt, alpha -200 MHz). Found when another group's six-level calculation gave the other sign; settled by integrating the real waveform in the
  laboratory frame.
- Nothing on a board was wrong: the scan finds DRAG by measurement, and pulses, phases and frequencies do not use the simulation. A new test drives the e-f line of the simulated transmon, which is below g-e.

## 2026-12-30 BF5 image with trigger outputs met timing

- `setups/bf5-trig.toml`, UID 0xB10FFDBC, source 43ac89dd2: WNS +0.017, WHS +0.010 ns, bus skew met, 0 routing errors; clock to pad 2.8 to 3.2 ns against a bound of 4. LUT 30.6 %, FF 31.1 %,
  URAM 90 %, DSP 24.1 %. All cases of the core bench pass on it (trig, readout, conductor, loop, bits, frames, streams, race).
- `q2t31_trig.py`: the test for a scope on the PMOD connector (pins one at a time, then pulses with a DAC pulse at the same player time). The simulated board now answers the pins' level register.
- On BF5 the same evening, no pin raised: identity, single shot, T1, active reset and benchmarking work as with `bf5`. The pins wait for a scope.

## 2026-12-31 Storage-mode trains on BF5 at amplitude 0

- `q2t32_trains.py`: 7 modes x 400 cycles, 2800 pulses a shot, every pulse adds its row to 7 phase frames; four players of one DAC at once. Digital check: counts, flags, frames against the exact sum.
- Fixed order and palindrome (tables): no fault down to 8 G (14.5 ns) per pulse. Random order (streams, 7 records of 8 bytes a pulse): 14.5 ns on one player, 18.1 on two, 32.6 on four; below that the memory
  is too slow and late and underrun flags are raised.
- Soak: 60000 shots of each train at 80 and 43 ns on four players, 4.0e9 pulses: none lost, frames exact.
- Not seen by this test on a board: the order of the pulses, and the RF.
- `shots` of a loop is a 16-bit number: more than 65535 needs an outer loop.

## 2026-12-31 flat_top with DRAG in the sequence compiler

- `qick.qick2.seq`: pulse style `flat_top` (length in all, may be swept; Gaussian ramps; `drag` in ns on the ramps only, zero on the flat part). Gain is the amplitude of the flat part.
- Used on BF5 for photon transfer between qubit, cavity and storage: frequencies and lengths as with the stock firmware; no fault in any run. Numbers stay in the lab's notebook.

## 2026-12-31 Trains at real amplitude on BF5

- `train` items in `qick.qick2.seq`: a tone's pulses in a given order, one per slot, each adding its row of a phase matrix to the phase frames. One cycle is one block with a repeat count, so thousands of cycles fit;
  frame 0 is set back to zero afterwards (other pulses of the tone inherited its phase before). `at` starts a train on another tone at the same time.
- On the device: two storages in turn at 80 and 43 ns a pulse, up to 4032 pulses; palindrome and a drawn order; two and three storages at once. No late, lost or stale pulse in any run. Numbers stay in the lab's notebook.
- A train that is turned round every n cycles (180 degrees added, order reversed) cancels a wrong amplitude but not a wrong phase step, so it is the sensitive test for the phase steps.
- `q2t29_lanes`: `gap_ns` (a rest after every gate), `half_only` (no 180 degree gates), `pi_phase_deg`. On a line that saturates, a short pi pulse has another phase than the half pi pulses. Trains of only one kind do not show it;
  half pi, n x [pi, -half pi, -half pi], half pi with a swept phase does (the fringe moves by twice the offset per block).

## 2026-12-31 Experiments for people: first draft of an API for QICK II

- `qick.qick2.experiments` (guide `slab/notes/qick2-experiments.md`): templates (17: resonator to benchmarking and swap trains) with live preview and analysis, a small language they are written in, programs in one line
  (every step returns the program so far; a chain never changes, so a beginning can be reused), and underneath the sequence description agents and labdev already use. Nothing new in the firmware or the board program.
- The lab head's points that set the shape: a human-usable API before distribution; preview, run data and analysis easy to specify; most work is done from templates, so a broad set of them comes first; one-line programs.
- `simulate()`: the image's emulator plus one simulated qubit. Every template returns what is planted there (tests). Nothing has run on a board through this layer yet.
- Found by building the guide from running code: a parabola whose optimum lay outside the scan was called trusted and would have been applied. Now refused, as is a cosine over less than half a period.
- Emulator: `Player.run` passes over cycles in which nothing can happen (waits between shots). A 41-point Ramsey: 60 s before, 2 s now. Same log, flags and final state as stepping every cycle on 240 random cases with faults
  and waits; not used when a player has streams.
- Open: reading several qubits in one program (compiler and board program have one final readout), other conditions than one pulse after its measurement, traces, labdev, a run on a board.

12-31: Experiments API, timing. One rule now: every tone keeps its own time (two tones of one DAC too), `p.sync()` brings them together, `p.wait(t)` is a sync and then a wait; `p.together()` is gone. The lab head's decision: simultaneous is the default, order is asked for, and the picture catches what was forgotten (a qubit driven during its own readout also gives a warning). Made in the compiler (`seq.py`, `'clocks': True`; descriptions without it are played as before), which works per sweep point, so waits of several lines can be swept at once. New `offsets` in the setup hold a tone back by a fixed time (cables), what `gen_t0` did in v1. Offsets between DAC tiles still change at each load until an image with tile sync is in use.

12-31: Conditions. A pulse can depend on any earlier measurement of the shot, for 1 or 0, any number of times and on any tone (`'if'` in the description, `p.if_`), and `r.where(name='g')` sorts shots afterwards. `s3_seq.c` has op 5 for it and now collects results whenever it waits: the collector holds one result only, so a second outcome before the first was read would have been lost. Found by a test: the conductor waits for an outcome and sends nothing else meanwhile, so a pulse due soon after was late; what is due within 1500 G is now sent before the wait, and every conditional block is given 250 G (the emulator: late at 100, fine at 150). Bundles on boards carry the old program: make them again before using `p.if_` there.

12-31: The lab's own v2 programs (private repository) rewritten in the experiments language as the test of it: 97 of 99 classes, 153 cases play on the emulator. What they asked for and is now made: `p.behind`, `turn`, `p.phase_steps`, traces, `readout_pulse`, `flat=`, `detune=`, lengths from 0, `p.add` of anything, `setup.add`, scans that set an instrument. Open: trains over two tones.
The compiler now works out when the conductor sends each block (`behind_time`) and lets a conditional pulse wait longer where it could not keep up; 60 random programs with conditions then played without a late flag on the emulator. The costs per block are the emulator's plus margin, not measured on a board.

2027-01-01: Experiments API, first test with an agent that had never seen it: eight programs from the guide alone, on the simulator. All eight right in the end. What had gone wrong without a word: `s4.swap().on(s5)` on one shared tone plays in turn, and a simulated result of lines the simulated qubit cannot notice looks like data. Both warn now. It had no way to see times as text and read the compiler's rows instead: `times()` gives every pulse's start, end, gain, phase and frequency, as a table and as a list. Also new: a `with` program has `simulate` and `run`, `r.excited(name)`, `setup.tones`, `setup.inputs`, `setup.set('q2.readout', {..})`, a third demo mode on its own tone.
Documentation moved next to the code, so that it ships with it: `README.md` (getting started, people), `AGENTS.md` (agents; `CLAUDE.md` points there), `guide.md` (was `slab/notes/qick2-experiments.md`), `reference.md` (generated, a test compares). `test_qick2_docs.py` runs every example.
Second agent, ten programs from `AGENTS.md`: all right, no library source opened, timing checked with `times()`. What it found: a one-line program written before a calibration played the old gain at the new frequency. Now every program takes calibrated values from the setup when it is compiled, however it was written; numbers put in by hand stay. Also: rabi proposes the half pi gain with the pi gain, two axes of one name are refused, `*` marks what changes in a sweep, `q1.readout.freq` works. A third agent read the first eight programs without any documentation and described them correctly; it could not be sure that `.on(x)` meant "at the same time", so that is now `.beside(x)` (`.on` still works). `AGENTS.md` has a section on how to read a program.

2027-01-01: Image `bfg1-pair` described: BFG1 with three tones on DAC 12 (qubit pulses, two drives up to 4.3 GHz in zone 1, any distance apart, 5 to 50 us), one readout. A pi pulse, two 20 us drives with the frequency of one swept, and the readout play on its emulator. The library sends a description with each labdev job (required there from 4 January).

2027-01-01: Simulated qubit: pulses of several tones that overlap in time were applied one after the other, and all with the first tone's envelope memory. Found because two far-detuned drives moved the qubit. Overlapping drives now add sample by sample, each from its own memory. Earlier simulated results with overlapping tones near the qubit, or with a second tone near it, are not to be trusted; results with one drive tone, and what the emulator checked (times, gains, phases), are not affected.
`experiment.collect('RUN')` reads a run back from labdev, also of a job that was cancelled: the finished values of the outer scan.

2027-01-01: First use by somebody else on a board (BF5): a qubit calibrated from nothing. Their seven notes, all done: DRAG fitted as a repeating valley, and searched wide with 2 pairs, then close with 8; the resonator fitted in I and Q, which also holds for a dip beside a peak; new template `readout_frequency` (g and e, furthest apart); `apply()` with nothing to apply only says so; proposals printed with enough digits and the change; `relax=` in `run` and `simulate` everywhere; `q.pulses.NAME` as a path; RB drawn as decays; errors of derived values in `r.err`.
