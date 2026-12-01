# Board tests: runbook

These tests cover every item in `slab/IDEAS.md` under "Needs a board". `IDEAS.md` and
`UPSTREAM-LOG.md` are on `main`, and the B numbers below refer to `UPSTREAM-LOG.md`. None of the tests
has run on hardware yet. Each test is one command. It prints each check as it goes and writes one result file to
`./board-test-results/`, which you can send back unchanged.

Everything here has been checked offline only, with `--dry-run` against saved configurations and a
simulated board (`bt_fake.py`), and by `slab/tests/test_board_tests.py`. So the first run on a board
is also the first test of the scripts' assumptions about real hardware. Where a script does something
the dry run cannot check, the test's section says so.

## Before the first run

1. **Library on the board.** On the board, install this branch's library in the Python that runs QICK.
   It has to be this branch: it has the late-flag driver and the `AxisSgB` driver.

       pip install git+https://github.com/SchusterLab/qick@lab/board-tests

   Alternatively, clone the repository and run `pip install -e .` on this branch. The scripts live in
   `slab/board-tests/`.
2. **Images.** Copy the three image folders onto the board, each holding its `.bit` and `.hwh`. They
   are in the lab build directory, under `build/` of the lab checkout:

       ~/qick-images/slab_tprocv2_216rfb_2026-11-29_standard-r31/
       ~/qick-images/slab_tprocv2_216rfb_2026-11-30_standard-sgb/
       ~/qick-images/slab_tprocv2_216rfb_2026-11-29_standard-intclk-r31/

   For another location, use `--images-dir DIR` or set `QICK_IMAGES`. Each script checks the sha256 of
   both files against the manifest before it loads anything.
3. **Root.** Run the scripts as root, as PYNQ requires, for example from a Jupyter terminal on the
   board:

       cd slab/board-tests
       python3 t00_identify.py --image r31

4. **Rehearse.** Any script runs without a board if you add `--dry-run`. It then uses simulated
   numbers and says so.

## What every script does

- **Before loading.** Checks the image files' sha256 against `qick/lab_firmware.json`.
- **Load and identify.** Loads the image with `QickSoc` and reads the firmware UID from `fw_uid_gpio`.
  If the UID is not the manifest's, it stops (ABORT) before any program runs or any output changes.
- **Channel guard.** Uses only the generators and readouts named in the test. Any program that touches
  another channel is refused before it is loaded.
- **Result files.** Writes these to `./board-test-results/`, or to `--out DIR`:
  - `<test>_<image>_<time>.json`: inputs, firmware (UID read, sha256s, tProc revision), library
    versions and commits, every check with its value, expected value and rule, the measured values,
    and summaries of the raw data;
  - `.png`, a plot;
  - `.npz`, the raw arrays.
- **Status and exit code.**

  | Status | Code | Meaning |
  |---|---|---|
  | PASS | 0 | every required check passed |
  | FAIL | 1 | a required check failed |
  | ERROR | 2 | the script or the board failed |
  | ABORT | 3 | wrong image or file; nothing was run |
  | SKIP | 4 | the test does not apply here |

  Checks printed as `info` are recorded but do not decide the result.
- **Operator steps.** When the script needs a cable moved, it says exactly what to do and waits for
  Enter. `--yes` skips the waits.

## Safety: read once

- **Nothing precious attached.** No qubit, cryostat line or amplifier input may be connected to any
  DAC or ADC port during these tests.
- **Loopback levels.** Loopback cables go straight from a DAC port to an ADC port. A 10 dB attenuator
  inline is allowed and changes nothing, because every result is a ratio or a time. The largest
  output any test plays is gain 0.5 (-6 dB from full scale). That is below the ADC's full scale, so a
  direct cable is safe. T07 uses a known pad on purpose, as part of the calibration.
- **Use a bare ZCU216 for the RF tests (T04, T06, T07, T10 loopback).** On a QICK box the DAC and ADC
  ports pass through the RF-board cards, which these scripts do not configure. Their amplifiers and
  attenuators would be in an unknown state.
- **Bare-board headers.** On a bare ZCU216, keep the ADCIO/DACIO headers unconnected. T05 writes the
  RF-board gate's enable bit and checks that the gate refuses it.
- **PMOD0.** Only `t04 --scope` uses PMOD0 pin 0, a 3.3 V trigger.
- **Bias outputs (T11, box only).** They can drive ±10 V. The script refuses settings above 1 V
  (2 V for the step). Connect nothing to them except a high-impedance scope probe.
- **T09 runs last.** It can leave the PL needing a power cycle, which does no harm.

## Equipment per test

| Test | Image | Board | Cabling | Instrument | Time |
|---|---|---|---|---|---|
| T00 identify | each | bare or box | none | none | 1 min per image |
| T01 late flag | r31 (also sgb, intclk) | bare or box | none | none | 1 min |
| T02 stale push | r31 | bare or box | none | none | 1 min |
| T03 lost push | r31 | bare or box | none | none | 1 min |
| T04 new vs old generator | sgb | bare | 1 loopback cable, moved twice | none (optional scope ≥ 4 GHz: `--scope`) | 10 min |
| T05 presence and gate | any | bare, then box | none | none | 1 min |
| T10 readout timing | r31 (also intclk) | bare | none, then 1 loopback cable | none | 5 min |
| T06 output floor | r31 (also sgb `--gen 0`) | bare | 1 loopback cable | none | 5 min |
| T07 noise floor | r31 | bare | DAC to analyser; then through a known pad to the ADC; then a 50 Ω terminator | spectrum analyser, pad, terminator | 10 min |
| T08 clock plan | intclk | bare | none (a terminator on the ADC input is better) | none | 3 min |
| T11 bias | r31 | box | none (scope probe for `--scope`) | optional scope | 3 min |
| T09 rate override | r31, then intclk | bare or box | none | none | 3 min |

**Loopback only, no instrument:** T04, T06, T10. **Spectrum analyser:** T07. **Oscilloscope
(optional):** T04 `--scope`, T11 `--scope`. **No cabling at all:** T00, T01, T02, T03, T05, T08, T09,
and T10 `--no-loopback`.

The times are for the test itself. Each script also loads its image at the start, which takes 10-30 s.

`python3 run_all.py --safe --board bare` runs every test that needs no cabling, in order: T00 on each
image; T01, T02, T03, T05 and T10 `--no-loopback` on r31; T01 on sgb and intclk; T08 on intclk. It
then prints a summary table and writes `run_all_<time>.json`. T09 also needs no cabling, but it is
left out unless you add `--with-rate-override`, because it may need a power cycle afterwards. Without
`--safe`, the loopback tests follow and ask for cables as they go. With `--board box`, T11 is added.

## Connector names

The library prints each channel's connector, and T00 writes that printout into its result file. The
mock configuration has:

| Channel | Converter | Connector |
|---|---|---|
| generator 0 (B on sgb) | DAC tile 0 block 0 | `0_228` on JHC1 |
| generator 1 (v6) | DAC tile 0 block 1 | `1_228` on JHC2 |
| readout 0 | ADC tile 2 block 0 | `0_226` on JHC7 |

The default test frequencies are 400-1000 MHz. If your breakout's baluns do not pass that band, set
`--fmin/--fmax` (T04) or `--freq` (T06, T07, T10) to a band they do pass.

---

## The tests, in run order

### 1. T00 identify: `python3 t00_identify.py --image r31` (then `--image sgb`, `--image intclk`)

- **Purpose:** check that the right image is loaded and is what the manifest says.
- **Cabling:** none. Nothing is driven; the only program is an empty count loop.
- **Checks:**
  - file sha256s match the manifest;
  - UID matches: r31 `0x22DB0931`, sgb `0x3C0EDC33`, intclk `0x81B0CE30`, with DATAVALID set;
  - every RF tile is locked and in state 15;
  - the tProc is revision 31, with `LATE_FLAG` and `FIFO_GUARD 8`;
  - `TIME_SYNC_PERIOD` is 28 (intclk: 3);
  - the tProc time clock is 430.08 MHz (intclk: 449.28) ±0.01;
  - register 9 reads `0x...9`;
  - generator 0 is `axis_signal_gen_v6`, or on sgb `axis_sg_b_v1` with `latency_vs_v6 = 2` and
    `COMPAT_HALF`;
  - the RF-board gate is not enabled after load;
  - an empty 1000-shot program counts to 1000, with no flag afterwards.
- **Also records:** the presence word, read only, and the full board configuration.
- **Failure would mean:**

  | Failure | Meaning |
  |---|---|
  | UID or sha256 | the wrong file or image |
  | tiles not locked | a clock problem; nothing else is worth running |
  | revision or flags missing | the library cannot see the lab tProc |
  | empty program does not count | the tProc is not running |

- **Please send back** the three T00 result files. Their `measured.soccfg` replaces the mock
  configurations in `mock/`.

### 2. T01 late flag: `python3 t01_late_flag.py --image r31`

- **Purpose:** check that the sticky late-dispatch flags (A2, F9) set exactly when a timed
  instruction leaves its queue late.
- **Cabling:** none. Only readout 0's trigger port is used, internally.
- **Checks:**

  | Case | Expected |
  |---|---|
  | triggers in time order | `0x00000009` |
  | second trigger earlier than the first | late `trigger`, first late at `('trigger', 10)`, i.e. readout 0's trigger port; about `0x008A0809` |
  | trigger one tProc cycle wide (set and clear one cycle apart; the limit is one dispatch per port per 3 cycles) | late `trigger` |
  | the first case again | clean: start clears the flags |
  | `run_rounds()` | raises `RuntimeError` mentioning "late" |

- **Prints:** "Readout time ... appears to conflict" warnings from the library. These are expected,
  because the out-of-order case is meant to conflict.
- **Information only:** a loop of triggers at shrinking spacing, 1 µs down to 0.01 µs. The first
  spacing that goes late measures how fast the core issues timed triggers. There is no prediction
  for it.
- **Failure would mean:**
  - a flag missing in a late case: the flag logic is broken in hardware;
  - a flag in the control: false alarms, which would make every acquisition raise;
  - no clear on start: stale errors would be reported.

### 3. T02 stale push: `python3 t02_stale_push.py --image r31`

- **Purpose:** check that a program stopped while the tProc is paused on a full queue leaves nothing
  behind for the next program (held-push fix, revision 30/31; UPSTREAM-LOG B1 on main).
- **Cabling:** none.
- **What it does:** runs 10 cycles. In each, program A is a 20 ms loop of readout-0 triggers 1 µs
  apart, which keeps the queue nearly full and the core paused. Python stops it after 2 ms. Program
  B, 20 triggers and a 20 ms tail, then runs to the end.
- **Pass:** register 9 = `0x00000009` after every B.
- **Limit:** the test can only show that the bug is absent, and only because the late flag exists.
  Without the fix, the stale entry from A would make B's triggers late. That was simulated, not
  measured.
- **Failure would mean:** the fix is not in the bitstream, or another path leaves stale entries.
  Either way, aborted acquisitions would corrupt the next one.

### 4. T03 lost push: `python3 t03_lost_push.py --image r31`

- **Purpose:** check that the lost-push flags report a dropped timed instruction, and that the
  default pause loses nothing.
- **Cabling:** none.
- **Checks:**
  - 300 triggers 1.5 µs apart with the default settings: nothing lost;
  - the same with TPROC_CFG bit 11 set (no pause on full): lost `trigger`, about `0x...109`. In xsim,
    244 of 600 pushes were lost this way;
  - bit 11 is cleared again afterwards.
- **Failure would mean:**
  - lost with the pause on: the guard does not work;
  - no flag with the pause off: the flags are not wired.

### 5. T04 new generator against old: `python3 t04_sgb_vs_v6.py --image sgb`

- **Purpose:** compare `axis_sg_b_v1` (generator 0) with `axis_signal_gen_v6` (generator 1, the same
  DAC tile and clocks): amplitude, timing, phase coherence, envelope, and back-to-back pulses (A12).
  This is the first test of the new generator.
- **Cabling:** one coax cable. Start from **generator 1's DAC output (DAC tile 0 block 1) to readout
  0's ADC input (ADC tile 2 block 0)**. The script asks you to move the DAC end to generator 0's
  output (tile 0 block 0), and later back to generator 1. Moving one cable takes the cable and the ADC
  out of the comparison.
  - `--cabling combiner`: both outputs through a 2-way combiner, no moving. The paths' length
    difference then adds to the measured delay; give it with `--path-skew-ns` if known.
- **Checks:**

  | Check | Expected | Rule |
  |---|---|---|
  | amplitude B/v6, mean over 21 frequencies from 400 to 1000 MHz | 0 dB (COMPAT_HALF=1: B scaled like v6) | ±0.5 dB; every frequency within 1 dB |
  | extra delay of B, from the slope of the phase difference against frequency | 2 generator clocks = 3.339 ns | ±0.4 ns |
  | the same, from the pulse edges | agrees with the slope value | within 1.5 ns |
  | phase over 10 repeats, each generator | constant | spread below 1° |
  | Gaussian pulse: \|B\| against \|v6\| shifted by the measured delay | same shape | correlation ≥ 0.99; peak ratio 0 ± 0.5 dB |
  | 16 back-to-back const pulses of 8 and 5 generator clocks, alternating gain, dispatched every 3 tProc cycles | no late flag on either generator; B's trace matches v6's | correlation ≥ 0.95 |
  | reseat (v6 measured before and after the moves) | repeats | 0.3 dB and 5° |

  The pulses are dispatched every 3 tProc cycles because that is the fastest one tProc wave port can
  dispatch.
- **Prints:** "pulse time ... appears to conflict" warnings from the library during the bursts. These
  are expected, because the pulses are queued in the generator on purpose.
- **Information only:**
  - **3-clock burst:** the tProc cannot keep up with 5 ns pulses, so both generators should show the
    same gaps.
  - **Time zero:** B's phase with only the readout reset, after 2 bitstream reloads. It should be
    constant, or step by exactly one generator clock of phase: the synchroniser question in
    `notes/qick2-generator.md` §8.
- **Not testable on this image: a pulse every generator clock.** In this image the tProc feeds the
  generator, and one wave port dispatches at most once per 3 tProc cycles (6.98 ns, about 4.2
  generator clocks). The densest test possible is gapless back-to-back pulses of 5 or more clocks.
  A pulse every clock needs the QICK II player, and no image has it.
- **Oscilloscope variant (optional):** `--scope` plays identical pulses on generators 0 and 1
  together, with a trigger on PMOD0 pin 0. Read the delay and amplitude ratio off the scope and type
  them in. Expected: 3.34 ns and 0 dB. Needs a scope of at least 4 GHz.
- **Failure would mean:**

  | Failure | Meaning |
  |---|---|
  | delay not 3.34 ns | the latency in the driver (`latency_vs_v6`) is wrong, so programs that mix B and v6 channels will be misaligned |
  | amplitude off by 6 dB | the `COMPAT_HALF` scaling is wrong |
  | phase spread | B does not hold its phase |
  | bursts don't match | B's queueing differs from v6's |

### 6. T05 presence and gate: `python3 t05_box_presence.py --expect bare` (on a box: `--expect box --toggle-gate`)

- **Purpose:** check that the lab image detects a QICK box RF board and keeps the RF-board control
  outputs high-impedance until enabled, and that it refuses to enable them on a bare ZCU216 (F1).
- **Cabling:** none. On a bare board, keep the ADCIO/DACIO headers unconnected.
- **Checks on a bare board:**
  - presence word `0b0000`;
  - writing enable without bypass leaves "enabled" at 0;
  - the gate is closed at the end.
- **Checks on a box:**
  - presence word `0b0111`: present, FANFAILn high, OVERTEMPn high;
  - not enabled after load;
  - with `--toggle-gate`: enable reads 1, disable reads 0.

  Enabling drives the RF-board select and SPI lines at their idle levels. On a box, the library does
  the same before using the RF board.
- **Not covered: the card inventory.** The comparison between default detection and
  `rfbox={'probe': True}` needs the `lab/box-detect` library, which is not merged here. That branch's
  own checklist is in its `notes/box-detection.md`.
- **Failure would mean:**
  - on a bare board, enable accepted: the gate logic or the presence pulldowns are wrong. On a bare
    board, this is the case where outputs would drive the eval headers;
  - on a box, presence not seen: the RF board would be treated as absent.

### 7. T10 readout timing: `python3 t10_readout_timing.py --image r31` (no-cable part only: `--no-loopback`)

- **Purpose:** measure the readout limits in `notes/readout-limits.md` (A10).
- **Cabling:** none for the first two parts. The script then asks for one cable, generator 1's DAC
  output to readout 0's ADC input.
- **Parts:**

  | Part | What it does | Expected | Rule |
  |---|---|---|---|
  | streamer | `acquire()` of 0.1 µs windows at 2, 1, 0.5 and 0.3 µs shot periods, recording which overflow and the transfer interval | about 0.5 ms loop; about 10 M readouts/s (estimates) | 2 µs and 1 µs clean; the faster rates are information |
  | rounds | 20 rounds of `acquire_decimated()` | 1-3 ms per round (estimate) | below 10 ms |
  | feedback | window 1 with a pulse, window 2 without; `read_input()` at a time d after window 2 ends, swept in 2-cycle steps to 300 ns, 3 repeats. The latency is the smallest d that returns window 2's value | 70-90 ns (estimate) | a transition is found and the repeats agree within 2 tProc cycles; the value is the result |
  | trigger phase | the trigger stepped one tProc cycle at a time over one time-sync period (28 cycles on r31) against a fixed pulse, 20 shots per step | the edge does not move from shot to shot (simulation) | no step moves by more than one readout sample; at most 4 of 28 steps move at all. Notes: some builds jitter one readout cycle at 1 phase in 7 |

- **Least checked part: feedback.** It is the most complex program here, with a `wait`,
  `read_input` and two `write_dmem` at address 1000. If it reports "not distinguishable", look at the
  plot before believing the hardware is at fault.
- **Failure would mean:**
  - overflow at 1 µs: the streamer is much slower than estimated, and long fast experiments will lose
    data;
  - jittering phases beyond the notes: readout windows are not deterministic.

### 8. T06 output floor: `python3 t06_output_floor.py --image r31`

- **Purpose:** measure the output floor at small gain (B9: about 75 gain-register units, 0.0023 of
  full scale), with the DAC decoder in its present mode and then in the other mode, to test the
  mid-scale-transition hypothesis (F7). Also reads back the DAC settings: decoder mode, output
  current, datapath, inverse sinc, Nyquist zone and mixer.
- **Cabling:** one cable, generator 1's DAC output to readout 0's input.
- **What it does:** sweeps the gain register over 0, 1, 2, 4, ... 16384, with 2000 averages per point
  and a phase-reset const pulse. The output is projected on the large-gain phase. The floor is the
  median over gains 1-32 of (output/k - gain), in gain-register units.
- **Pass (the measurement is good enough):**
  - linearity at gains ≥ 1024 within 1 %;
  - noise at gain 0 below 5 units;
  - decoder mode read back, set and restored.

  The floor values in each mode are the result. Information check: the max-linearity floor is below
  a third of the max-SNR floor.
- **Not runnable on any image: the DC-offset variant of F7.** The RF data converter has no DAC DC
  offset, and neither generator type can add one.
- **Can only be checked on a board:** whether the `xrfdc` build on the board exposes `DecoderMode` as
  a settable property. If it does not, the test reports the settings as unreadable and fails.
- **Bare board or box:** B9 was seen on an RF-board ZCU216, that is, through a QICK box. If a bare
  board shows no floor in either decoder mode, that is itself the finding: the floor is in the
  RF-board path. Measuring through the box needs the RF-board library to set the RF Out and RF In
  chains, and this script does not do that.
- **Failure would mean:** linearity or noise failing means the measurement cannot resolve the floor.
  Raise `--reps` or shorten the cable path.

### 9. T07 noise floor and unit conversion: `python3 t07_noise_floor.py --image r31 --pad-db 20`

- **Purpose:** calibrate readout counts in dBm against a spectrum analyser and a known pad, then
  check the terminated ADC noise density (H5, B13).
- **Guided steps:**
  1. DAC output (generator 1) to the analyser. A CW tone plays at 600 MHz, gain 0.5; type the
     analyser's reading. Or give it as `--analyser-dbm`.
  2. The same output through the pad into readout 0's input.
  3. A 50 Ω terminator on the ADC input.
- **Pass:**
  - noise density at the ADC input between -155 and -140 dBm/Hz;
  - flat within 3 dB over the central 80 % of the band.

  The bounds are wide because they come from data-sheet estimates. The implied ADC full scale
  (expected -3 to +5 dBm) is information: it assumes a full-scale sine reads 2^15 readout units.
- **Failure would mean:** the counts-to-dBm conversion, or the ADC front end, is not what the gain
  budget assumes. That is the B13 question.

### 10. T08 integer clock plan: `python3 t08_clock_plan.py` (image intclk; run `t00_identify.py --image intclk` first)

- **Purpose:** check that the integer-plan image locks and runs at every plan N = 35-39, measure how
  long a change takes, and list the ADC spurs (C1).
- **Cabling:** none. A terminator on readout 0's ADC input gives a cleaner spur list.
- **What it does:** for N = 38, 37, 36, 35 and back to 39, sets every tile to its rate: DAC tile 0 at
  245.76·N, DAC tiles 1-3 at 122.88·N, ADC tiles at 61.44·N Msps.
- **Pass, for each N:**
  - the change is accepted;
  - every tile is locked and in state 15 within 2 s;
  - the rates read back within 1 kHz;
  - the tProc runs a 1000-shot loop within 2 s afterwards.
- **Records:** the call, lock and restart times. There is no measured prediction for them. The
  MMCM's relock circuit acts within about 0.66 ms; most of the measured time will be Python.
- **Information only (spurs):** peaks 25 dB above the noise in decimated captures across 0-1.2 GHz,
  each marked as explained or not by a predicted line. The predicted lines are multiples of 149.76
  MHz, fs/4 = 599.04 MHz and the Nyquist edge 1198.08 MHz. Measured at N = 39 only: after a plan
  change the library still has the N = 39 frequencies.
- **Failure would mean:**
  - no lock at some N: that plan is unusable;
  - tProc not running after a change: the relock circuit does not recover the MMCM, so plans could
    only be changed with a reload.

### 11. T11 bias outputs: `python3 t11_bias.py --image r31` (QICK box only)

- **Purpose:** check the bias DAC setpoint readback, measure today's software update rate, and,
  with `--scope`, the output step into the 1 µF filter (A21).
- **Cabling:** none. For `--scope`, a high-impedance probe on bias output `--bias-ch`.
- **What it does:**
  1. Checks that the RF board is present, then enables the RF-board gate.
  2. Builds the stock RF-board library object on the loaded image (`RFQickSoc216V1`, no second
     download). This initialises every card as the stock library does; the bias DACs may go to 0 V.
  3. Runs the checks below.
  4. Sets the bias to 0 V and closes the gate again.
- **Checks:**
  - readback equals the setpoint within 1 LSB (19.07 µV) for 0, ±0.1 V and 0.05 V. This reads the
    register, not the connector;
  - median time per `rfb_set_bias` call below 5 ms (estimate 0.1-1 ms).
- **With `--scope`:** type the 10-90 % rise time of a 0 to 1 V step. Information only: a pure RC
  gives 118 µs.
- **Skipped here (lab/qick2-bias library absent):** update mode `0x4e00`, hold-at-start and cut
  frames. Pin states during a bitstream load have no script either. To check them, put a scope on
  SWEN, SYNCn and an output while running `t00_identify.py`, which loads the image.
- **Failure would mean:**
  - readback differs: the SPI read path is broken;
  - slow calls: today's software ramps are slower than planned.

### 12. T09 rate override (last): `python3 t09_rate_override.py --image r31`, then `--image intclk`

- **Purpose:** find out whether changing the rate of the tile that clocks the tProc leaves the tProc
  core in reset (UPSTREAM-LOG B11).
- **Cabling:** none.
- **r31:**
  - **Change:** lowers DAC tiles 1-3 to 6635.52 Msps.
  - **Predicted:** the tProc is stuck, stays stuck after the rate is restored, and runs again after a
    bitstream reload. The script does the reload.
- **intclk:**
  - **Change:** lowers the ADC tiles to 2334.72 Msps (N = 38).
  - **Predicted:** the relock circuit recovers the tProc, both after the change and after restoring.
- **Pass:** the behaviour matches the prediction for the image, and the tProc runs at the end. A
  mismatch is a finding about B11 or about `mmcm_relock`, not a broken board. The result file records
  which.
- **If the board stops answering,** power-cycle it. A register access to a block whose clock stopped
  can hang the processor.

---

## Files

| File | What it is |
|---|---|
| `bt_harness.py` | shared harness: image check, UID check, channel guard, result files, analysis helpers |
| `bt_fake.py` | simulated board for `--dry-run` and the offline tests. Its scenarios (`--fake NAME`) each break one thing |
| `mock/soccfg_<image>.json` | offline configurations, made by `mock/make_mock_cfg.py` from a real ZCU216 tProc v2 configuration plus each image's `.hwh` parameters. They have generators 0-3 and readouts 0-2 only. Replace them with T00's dumps once they exist |
| `t00_identify.py` ... `t11_bias.py` | one script per test |
| `run_all.py` | runs the tests in order |
| `slab/tests/test_board_tests.py` | the offline tests: see below |

## What the offline tests cover

Every script is run with `--dry-run` on every image it applies to:

- its programs compile against the image's configuration;
- its analysis runs on simulated data;
- it must PASS.

Each fake scenario must turn the right script to FAIL, ABORT or SKIP, naming the right check:

| Scenario | Expected result |
|---|---|
| wrong UID | ABORT, before any program is loaded |
| flags never set | T01 and T03 fail |
| stale entry | T02 fails |
| B without its 2-clock delay, or 6 dB low | T04 fails |
| gate enables without a box | T05 fails |
| B11 absent | T09 fails |
| slow streamer | T10 fails |
| wrong image or no box | SKIP |

They also check:

- **the channel guard** refuses a program that uses another generator;
- **the fake matches the board classes.** The fake's methods and their parameter names are compared
  with the real `QickSoc`, RF data converter, tProc and `RFQickSoc216V1` classes, imported in a
  separate process with pynq stubbed. Every QickSoc method the programs reached is checked to exist;
- **the images.** With `QICK_BUILD_DIR` pointing at the lab build directory, the manifest's sha256s
  are checked against the image files, and the mock configurations against each `.hwh`: tProc
  revision 31, `LATE_FLAG`, `FIFO_GUARD`, `TIME_SYNC_PERIOD`, generator types and memory sizes,
  `fw_uid_gpio` and `rfb_gate_gpio`.

What the dry run cannot check:

- register access through pynq: the GPIO reads, `queue_flags` and `tproc_cfg`;
- `xrfdc` properties: `DecoderMode` and the other DAC block settings;
- real tile restarts;
- the real loopback latency and levels;
- `RFQickSoc216V1` construction on a box.
