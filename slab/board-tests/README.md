# Board tests: runbook

## First session on a QICK box with cold chips

The box this was written for is a ZCU216 with RF board v2: RF In cards in ADC slots 0, 2 and 3, RF Out
cards in DAC slots 0 and 2, DC Out in DAC slot 1. Its measurement server runs the stock image on upstream
qick 0.2.450 in the PYNQ virtual environment (Python 3.8). The lab images are built from the stock
RF-board design (`qick_tprocv2_216_rfbv2_standard`), so they should have its channel layout. `start`
records the stock image's sha256 and T00 records the lab image's layout, so the first session shows
whether the two agree. The lab images' layout:

| Lab-image channel | Converter | Card |
|---|---|---|
| generators 0-3 (on sgb, generator 0 is the new generator B) | DAC tile 0, blocks 0-3 (DAC 00-03) | RF Out, DAC slot 0, chains 0-3 |
| readout 0 / 1 / 2 | ADC 20 / 22 / 10 | RF In: slot 2 chain 0 / slot 3 chain 0 / slot 0 chain 0 |

Every feedline in the site file (below) is driven from DAC slot 0, so the lab images reach it as it is
cabled. A feedline read on ADC 21 (the measurement image's PFB readouts) is not reachable: the lab
images have no readout on ADC 21, and a test given that feedline stops (ABORT) before anything is
written. Feedline A (DAC 00 -> ADC 20, generator 0 -> readout 0) is the default.

Nothing here has run on a box. Every step was dry-run offline against a byte-level model of the cards
(bt_fake.FakeBox).

### Site file

Everything specific to the box and the cryostat lives in one local file, `site.json` beside the scripts
(or `--site FILE`, or `$BOARD_TEST_SITE`). It is git-ignored; the repository has only
`site.template.json`, whose fields it explains. **Never commit `site.json`, and never put names, hosts,
paths or measured values in the template, the README or the notebook: the repository is public.** Fill
it in from the measurement side:

- `server_unit`: the measurement server's systemd unit, and `stock_bit`: the stock `.bit` it loads (its
  `.hwh` beside it, under the board's notebook directory);
- `feedlines`: per feedline, the DAC that drives it and the ADC that reads it;
- `level`: the measured power at the chip at generator gain 1 and a reference RF Out attenuation (every
  calibration you have; the scripts use the highest, so their estimate is an upper bound), and, if
  known, the attenuation from the fridge input to the chip;
- `operating_point`: the measurement's own RF Out, RF In and RF-ADC attenuators and the highest
  generator gain it uses;
- `compression_gain`: the gain above which the received tone stops rising;
- `exclude_MHz`: bands no test tone and no DAC image of one may enter (qubits, resonators);
- `sweep_MHz`: where the sweep looks for a test frequency (clear of those bands, images included).

The scripts read nothing else from the measurement and never contact its server or its name server.

### The session, in order

As root, from `slab/board-tests`, with `PYTHONPATH` set as in "Libraries":

1. **In the measurement:** set every bias output to 0 V, or note the values (step 2 refuses nonzero
   setpoints unless you pass `--allow-nonzero-bias`). Close any notebook that holds a `QickSoc`. Then
   stop the server: `sudo systemctl stop <server_unit>`. Leave the stock image loaded. The Pyro name
   server is shared with other cryostats: leave it running. The scripts never touch it, and `start`
   does not count it as a process using the board.
2. **`python3 box_session.py start`** loads nothing. It refuses if the server's unit is still active
   (`systemctl is-active`, read only) or another process uses qick. It attaches to the running stock
   image and reads the box: card IDs, amplifier and rail pins, every filter's registers, the eight bias
   setpoints (read only) and the RF-ADC attenuators. It saves `box_start_<time>.json`. Then it makes the
   box safe for loads: every RF In amplifier off, and every RF Out attenuator at 31.75 dB (8 per card,
   both cards).
3. **`python3 run_all.py --board box --path fridge`** runs step 2, then:
   - the no-cable tests on r31 and sgb (T00, T05 `--expect box`, T01, T02, T03, T10 `--no-loopback`);
   - the fridge tests T04, T10, T06 on feedline A (section "Through the fridge");
   - step 4.

   It never runs the intclk image, T07, T08, T09 or T11 on a box. Expect 11 lab-image loads and
   30-40 min (an estimate). T04 asks you to move feedline A's fridge input cable from DAC 00 to DAC 01
   and back (no combiner is known to be at the rack); while it is on DAC 01, DAC 01's own cable (feedline
   B's drive) is unplugged and left open.
4. **`python3 box_session.py end`** loads the stock image with a plain `QickSoc`, which writes nothing to
   the cards. It puts back the recorded filters, rails, amplifiers and RF-ADC attenuators, then reports
   the bias setpoints. It does not start the server. It ends by printing:

       The measurement side must restart its engine and re-apply attenuators and filters itself.

5. **Start the server:** `sudo systemctl start <server_unit>`. Its `RFQickSoc216V1` constructor writes 0 V
   to all eight bias outputs and switches them on. It also writes 31.75 dB to chain 0 of each card. Then
   the measurement side restarts its engine and sets its biases, attenuators and filters again.
   Attenuators cannot be read back, so `end` leaves them at 31.75 dB (or at the values of
   `--restore-att FILE`).

**What could disturb the cold chips.**

| Path to the chips | What is known | Source |
|---|---|---|
| Bias outputs | Every image load disconnects them. In a lab image the gate leaves the switch enable (SWEN) undriven. Its 4.7 kΩ pull-down opens the DG469 switches, and each output falls to 0 V through about 100 Ω (τ ≈ 50-100 µs into a high impedance). The DAC11001 setpoints survive the load, because the box powers them. A stock load does the same, and the server's constructor then writes 0 V and closes the switch. **So any nonzero bias goes to 0 V at the first load: this is why `start` refuses.** Nothing in these scripts writes a bias DAC or the switch: the offline tests check every byte sent. | `qick2-bias-realtime.md` (lab/qick2-bias), `rfb_gate.v`, `rfbox-driver.md` (lab/box-detect) |
| RF Out, during a load | **Unknown.** No one has scoped a DAC output while a bitstream is replaced (board-server checklist item 2). The cards keep their attenuators and rails through a load: with no card selected, the select lines' pull-downs hold. `start` therefore puts all 16 RF Out attenuators at 31.75 dB first. A transient then reaches each line at least 63.5 dB below the card's maximum. The rails stay on. | `qick2-hardware-review.md` (lab/qick2-hardware), `rfbox-driver.md` |
| RF Out, during the tests | Only generators 0 and 1 play, and only through the chains a test sets up. Chains 2 and 3 share those chains' rails and stay at 31.75 dB. The channel guard refuses any program on another generator. The drive is capped (below). | `bt_box.py`, `bt_harness.py` |
| RF In | After a load the RF-ADC attenuator reads 0 dB, and an RF In amplifier that is on then overdrives the ADC. Both were measured. This risks the ADC, not the chips. `start` switches every RF In amplifier off before the first load. Switching an amplifier sends a step toward the fridge output line. Its size is unknown, but it has to pass the cryogenic amplifier backwards. | `rfbox-driver.md` |
| Box supplies | While a lab image's gate is closed (from the load until a fridge test opens it), the 2 MHz sync clock for the box's switching regulators stops and they free-run. Their spur family moves. The bias outputs are disconnected then anyway. | `qick2-hardware-review.md` |
| Feedline drive | At or below the measurement's operating point: its RF Out attenuators, generator gain 0.1 at most (0.2 for the compression step), against a measurement range of up to `gain_max`. The cap is the operating point's level at the chip; anything above needs `--above-operating-point`. No tone and no DAC image of a tone enters `exclude_MHz`. The sweep drives the `sweep_MHz` range for about 10-30 s per fridge test. | "Through the fridge" |
| Power cycle | Avoid one. At power-up the DAC11001s come up at code 0, which is the -10 V end. The switch-enable pull-down keeps the outputs disconnected, but no one has tested this. | `qick2-hardware-review.md` |

Ctrl-C or an error at any point still runs the restore: the tProc stops, the amplifier goes off, the
attenuators go to 31.75 dB and the readable state is put back. This is tested offline for every way a
fridge test can end. If a script dies outright (killed, power), run `box_session.py end`.

**Getting back to the stock image:** `box_session.py end` (step 4), then start the server (step 5).
If `end` fails, starting the server alone also loads the stock image if the server loads its image at
start. In that case set the RF In amplifiers and the RF-ADC attenuators yourself, as `box_start_*.json`
records them under `before`.

**Libraries.** The scripts need this branch's library. The box's own qick 0.2.450 in the PYNQ virtual
environment must stay as it is, because the server uses it. So do not `pip install` into that
environment. The board reaches GitHub over https: clone the branch and put its library first on the
path for the test commands only, with the PYNQ environment's Python 3.8 (the scripts and the library
parse as Python 3.8; an offline test checks the scripts):

    git clone -b lab/board-tests https://github.com/SchusterLab/qick slab-qick
    export PYTHONPATH=$PWD/slab-qick/qick_lib      # in the root shell that runs the scripts
    cd slab-qick/slab/board-tests
    cp site.template.json site.json                # then fill it in (git-ignored)

Every result file records the qick version and path it used. A script started with the wrong library
stops at once (ABORT: "not the lab library").

| What runs | Library | With the wrong library |
|---|---|---|
| measurement server, stock image | upstream 0.2.450 (as installed) | this branch also handles the stock image: its `rfboard.py` and `drivers/hardware.py` are identical to upstream 0.2.450 |
| these scripts on r31, intclk, sgb; `box_session.py` | this branch (`lab/board-tests` = `lab/box-firmware` + the tests) | upstream: ABORT before anything is loaded |
| r31 / intclk with upstream `QickSoc` directly (not these scripts) | — | Loads. The late and lost-push flags in tProc register 9 are never read, so late or lost dispatches pass silently |
| sgb with upstream `QickSoc` directly | — | Upstream has no driver for `axis_sg_b_v1`, so generator 0 is left out of `soc.gens` and the generator numbers shift: index 0 becomes the v6 on DAC 01 (from reading `qick.py`; not run) |
| any lab image with `RFQickSoc216V1` (upstream or this branch) | — | The gate is closed after the load, so every card write goes nowhere. Card IDs read the idle data line, so slots show as empty or as "DC In". `rfb_set_bias` appears to work, but the outputs stay disconnected. Nothing in either library opens the gate. These scripts open it themselves through `rfb_gate_gpio` and never build `RFQickSoc216V1` (except T11, which is not for a box with cold chips) |

Correction to the brief: the gate-aware library code (box detection, `rfbox={'probe': ...}`) is on
`lab/box-detect`, not `lab/box-firmware`. `lab/box-firmware`'s library has the manifest and the UIDs
only. Neither is needed here.

**Confirm before the first session:**

- the site file, field by field, with the measurement side (in particular the level calibration and the
  excluded bands);
- that the kept RF In band-pass passes the sweep range. If the sweep finds no strong flat stretch, give
  `--rfin-filter bypass` (put back at the end) or a `--sweep` inside the pass band, still clear of
  `exclude_MHz`;
- the bias values in use, and that 0 V for the session is acceptable;
- that unplugging feedline B's drive from DAC 01 for a few minutes (T04) is acceptable.

---

These tests cover every item in `slab/IDEAS.md` under "Needs a board". `IDEAS.md` and
`UPSTREAM-LOG.md` are on `main`, and the B numbers below refer to `UPSTREAM-LOG.md`. None of the tests
has run on hardware yet. Each test is one command. It prints each check as it goes and writes one result file to
`./board-test-results/`, which you can send back unchanged.

Everything here has been checked offline only, with `--dry-run` against saved configurations and a
simulated board (`bt_fake.py`), and by `slab/tests/test_board_tests.py`. So the first run on a board
is also the first test of the scripts' assumptions about real hardware. Where a script does something
the dry run cannot check, the test's section says so.

## Before the first run

1. **Library on the board.** The scripts need this branch's library: the manifest, the late-flag helpers
   and the `AxisSgB` driver. Clone the branch and set `PYTHONPATH` to its `qick_lib`, as in "Libraries"
   above. On a spare bare board, `pip install git+https://github.com/SchusterLab/qick@lab/board-tests` also
   works, but it replaces the board's installed qick, so never do that on a board with a running
   measurement server. The scripts live in `slab/board-tests/`.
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

- **Nothing precious attached (bare board).** On a bare ZCU216, no qubit, cryostat line or amplifier
  input may be connected to any DAC or ADC port. On a QICK box with a cryostat, follow "First
  session on a QICK box with cold chips": `box_session.py start` first, and the RF tests only with `--board box --path fridge`.
- **Loopback levels.** Loopback cables go straight from a DAC port to an ADC port. A 10 dB attenuator
  inline is allowed and changes nothing, because every result is a ratio or a time. The largest
  output any test plays is gain 0.5 (-6 dB from full scale). That is below the ADC's full scale, so a
  direct cable is safe. T07 uses a known pad on purpose, as part of the calibration.
- **RF tests on a box only through the fridge path.** On a QICK box the DAC and ADC ports pass through
  the RF-board cards. A plain loopback run (no `--path fridge`) does not configure them, so use a bare
  ZCU216 for the loopback versions of T04, T06, T07 and T10. With `--board box --path fridge` the cards
  are set up and restored by `bt_box.py`.
- **Box guard.** On a box (presence lines high), every test except T05 stops right after the UID check
  if `box_session.py start` has not left a record in `--out`.
- **Bare-board headers.** On a bare ZCU216, keep the ADCIO/DACIO headers unconnected. T05 writes the
  RF-board gate's enable bit and checks that the gate refuses it.
- **PMOD0.** Only `t04 --scope` uses PMOD0 pin 0, a 3.3 V trigger.
- **Bias outputs (T11, box only).** They can drive ±10 V. The script refuses settings above 1 V
  (2 V for the step), and refuses to run at all without `--bias-outputs-free`. Connect nothing to them
  except a high-impedance scope probe. **Never on a box whose chips are cold.**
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
| T12 zero crossing | r31 or sgb (offset, dither, square parts: zc) | bare (box for `atten`, `dc`) | 1 loopback cable as T06; `dc`: the DC output to a DMM and a scope | none; `dc`: DMM, scope | `quick`: about 10 min, `all`: about 40 min (estimates) |
| T09 rate override | r31, then intclk | bare (not a box with cold chips) | none | none | 3 min |
| T04 / T10 / T06 through the fridge | sgb / r31 / r31 | box (`--board box --path fridge`) | RF Out → fridge input; fridge output → RF In. T04: the fridge input cable moved from DAC 00 to DAC 01 and back (`--cabling swap`, default), or a two-way combiner (`--cabling combiner`) | none | about 6 / 4 / 3 min (estimates) |
| `box_session.py start` / `end` | stock | box | none | none | 1 / 2 min |

**Loopback only, no instrument:** T04, T06, T10. **Spectrum analyser:** T07. **Oscilloscope
(optional):** T04 `--scope`, T11 `--scope`. **No cabling at all:** T00, T01, T02, T03, T05, T08, T09,
and T10 `--no-loopback`.

The times are for the test itself. Each script also loads its image at the start, which takes 10-30 s.

`python3 run_all.py --safe --board bare` runs every test that needs no cabling, in order: T00 on each
image; T01, T02, T03, T05 and T10 `--no-loopback` on r31; T01 on sgb and intclk; T08 on intclk. It
then prints a summary table and writes `run_all_<time>.json`. T09 also needs no cabling, but it is
left out unless you add `--with-rate-override`, because it may need a power cycle afterwards. Without
`--safe`, the loopback tests follow and ask for cables as they go. `--board box` runs the box plan
instead ("First session on a QICK box with cold chips"). T11 is added only with `--bias-outputs-free`. On a box, extra
fridge arguments go in `--fridge-args "..."`.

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

### 11a. T12 zero crossing: `python3 t12_zero_crossing.py --image r31 --parts quick`

- **Purpose:** find the cause of the small-gain floor (B9, F7), and test the fixes. The hypotheses,
  the prediction of each for every part, the fixes and the run order are in
  `slab/notes/dac-zero-crossing.md`.
- **Cabling:** as for T06: generator `--gen` (default 1) into readout `--ro` (default 0).
- **What it does:**
  - fits y = k (g + F sign g) + c to the transfer curve (signed gains on a log grid, long
    averaging) under one change per part;
  - prints one verdict line per hypothesis.
- **Checks:** clean references (no pulse, previous-shot leakage) and a usable fit (linearity at large
  gain, noise, uncertainty of F). The verdicts are information.
- **What it puts back:** the decoder mode, QMC offset, RF-ADC attenuator and zc stage.
  - `--board box --parts atten` leaves the RF Out attenuators at the first `--att-steps` setting.
    Run `box_session.py end` afterwards.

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

## Through the fridge: `--board box --path fridge` (T04, T10, T06)

For each fridge test the signal goes from an RF Out card through the cryostat feedline into an RF In
card. Every criterion is **relative**, because the path gain is unknown and has resonators in it. T04
compares generator B with v6 at the same settings, interleaved. T06 compares against its own
large-gain slope, and T10 against its own windows. `bt_box.py` does the following, in order, before
the test proper.

1. **Site file and power cap.** Everything below comes from the site file ("Site file" above); without
   one the test stops (ABORT) before anything is loaded onto the cards. The feedline (`--feedline`,
   default `default_feedline`) fixes the generator and readout. The power at the chip is estimated from
   the measurement side's calibration, with the highest calibration value, so it is an upper bound:

       P_chip <= cal_dBm_at_gain1 + 20 log10(gain) - (att1 - ref1) - (att2 - ref2)

   - `att1`, `att2` are `--rfout-att`, by default the operating point's; `ref1`, `ref2` the attenuation
     at which the calibration was made.
   - The drive starts at `--drive-gain` (default 0.1); the compression check also plays twice that.
   - The cap at the chip, `--max-chip-dbm`, defaults to the operating point's level (`gain_max` at the
     operating point's RF Out attenuation). The test stops before writing anything if the step would
     exceed it. With `fridge_input_to_chip_dB` in the site file the cap is also printed at the fridge
     input.
   - Anything above the operating point stops the test (ABORT) unless `--above-operating-point` is given:
     a cap above it, a step gain above `gain_max`, less RF Out attenuation, less RF In attenuation.
   - Every program the test runs must declare its gains, and the harness refuses any program above the
     cap.
2. **Checks before writing.** The script opens the RF-board gate and reads the box. It checks:
   - the bias setpoints equal the `start` record;
   - the generators sit on an RF Out card;
   - the readout sits on an RF In card.

   It prints the set-up and waits for Enter (`--yes` skips the wait).
3. **Set-up.** The order is reducing first, so no step drives harder than the final state:
   1. RF-ADC attenuator 27 dB, RF In amplifier off, RF In attenuator 31.75 dB, all 8 RF Out
      attenuators of the card 31.75 dB.
   2. Filters, if `--rfin-filter` or `--rfout-filter` is given. The default keeps the measurement's
      filters.
   3. RF Out rails on, the test chains' attenuators to `--rfout-att`, RF In attenuator `--rfin-att`
      (default: the operating point), RF In amplifier on.
   4. The ADC over-range flags must be clear at idle. Then the RF-ADC attenuator goes to `--dsa`
      (default: the operating point).
4. **Frequency.** With `--fridge-freq` given, the script only checks that frequency. Otherwise it
   sweeps `--sweep` (default: `sweep_MHz` of the site file) with the feedline's generator. No tone is
   played, in the sweep or in any test, whose frequency f or DAC image (fs - f, and `image_sum_MHz` -
   f) falls in `exclude_MHz`, unless `--allow-band`; a `--fridge-freq` there stops the test before
   anything is written. Candidates must be:
   - strong (within 6 dB of the 90th percentile);
   - flat (within 1 dB of a running median);
   - away from the DAC Nyquist edge (±150 MHz) and the ADC zone edges (±60 MHz).

   If the kept RF In band-pass removes the sweep range, no candidate is strong; then give
   `--rfin-filter bypass` (put back at the end) or another `--sweep`.

   The candidate nearest the middle is then checked over ±10 MHz in 0.5 MHz steps. It needs less than
   1 dB level change and less than 5° of phase off a straight line, i.e. no resonance there. Otherwise
   the next candidate is tried.
5. **Delay.** The rising edge of a short pulse in a 3 µs window gives the path delay. Every test window
   moves by it.
6. **Compression.** The script plays the drive at ×0.5, ×1, ×2 and ×1 again; the steps must be
   6.02 ± 0.3 dB both ways. The receive chain (two room-temperature amplifiers) compresses before the
   card at high drive, so if a drive fails, the script halves it and tries again, down to gain 0.01. It
   reports every drive tried and uses the highest that passes; only if none passes does the test stop
   (ERROR, "fridge path unfit").
7. **SNR.** The per-shot SNR at that drive is recorded against `--snr-min-db` (default 20 dB). The
   RF-ADC attenuator stays at the operating point unless `--dsa-min` allows lower (6 dB steps; it
   changes only the level at the ADC, whose over-range flags are checked). Below 10 dB the test stops
   (ERROR, "fridge path unfit").
8. **At the end, however it ends:**
   - tProc stopped, RF-ADC attenuator 27 dB, RF In amplifier off;
   - RF In and test-chain RF Out attenuators 31.75 dB;
   - filters, pins and RF-ADC attenuator back to what the test found (checked by reading them);
   - bias setpoints checked unchanged;
   - gate closed.

What changes in each test on this path:

- **T04:** points at f0 ± `--span`/2 (default 60 MHz, 21 points), minus excluded ones.
  - With `--cabling swap` (the default), B is measured first on the feedline's own cabling; then the
    script asks you to move the fridge input cable to v6's output (DAC 01, unplugging that output's
    own cable for the duration), and finally back, so the cabling ends as found. The reseat check
    repeats B.
  - With `--cabling combiner`, both generators are measured at every point, and their order alternates
    from point to point.
  - Delay 3.339 ± 0.4 ns, as on the loopback.
  - Coherence: with a combiner, the spread of the B - v6 phase difference over 10 interleaved runs must
    be below 1°. The per-generator spreads are information, because the path itself drifts.
  - Amplitude B/v6 within ±1.5 dB (`--amp-tol-db`). Chains 0 and 1 have their own attenuators, and
    those alone are accurate to ±(0.3 dB + 7 %).
  - Amplitude tracking: B/v6 the same at g, g/2 and g/4 within 0.3 dB. This is a double ratio, so the
    path and the chain cancel.
  - Envelope and bursts as on the loopback, averaged over 10 rounds (30 for tracking). No time-zero
    reloads.
- **T10:** the streamer and round parts are unchanged. The feedback and phase windows move by the path
  delay. The phase part looks at single samples: if their SNR through the fridge is below 20 dB (likely
  at the operating point), its checks become information; `--dsa-min` lowers the RF-ADC attenuator for
  them.
- **T06:** gains above the cap (twice the drive used) are dropped. Linearity is judged on
  the top three octaves that remain. The floor in gain-register units is the result, as on the
  loopback.

Examples:

    python3 t04_sgb_vs_v6.py --board box --path fridge                     # sweep, cable moved
    python3 t04_sgb_vs_v6.py --board box --path fridge --fridge-freq 7700 --cabling combiner
    python3 t06_output_floor.py --board box --path fridge --drive-gain 0.05
    python3 t10_readout_timing.py --board box --path fridge --feedline B


---

## Files

| File | What it is |
|---|---|
| `bt_harness.py` | shared harness: image check, UID check, channel guard, result files, analysis helpers |
| `bt_fake.py` | simulated board for `--dry-run` and the offline tests. Its scenarios (`--fake NAME`, combined with `+`) each break one thing. `FakeBox` models the RF board's chips at the level of the SPI bytes |
| `bt_box.py` | QICK box: read, set up and restore the cards through the library's drivers (no bias writes), the site file, the power cap and operating point, the excluded bands, the fridge-path characterisation |
| `site.template.json` | the fields of the site file; copy to `site.json` (git-ignored) and fill in |
| `box_session.py` | start and end of a session on a box |
| `mock/soccfg_<image>.json` | offline configurations, made by `mock/make_mock_cfg.py` from a real ZCU216 tProc v2 configuration plus each image's `.hwh` parameters. They have generators 0-3 and readouts 0-2 only. Replace them with T00's dumps once they exist |
| `t00_identify.py` ... `t12_zero_crossing.py` | one script per test |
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
| box without a `start` record | ABORT, right after the UID check |
| nonzero bias at `start` | ABORT, no record and no writes; with `--allow-nonzero-bias` the session runs and never writes a bias |
| the server's unit still active, or another qick or Pyro process at `start` | ABORT (a Pyro name server is not counted) |
| fridge: B without its delay, or 6 dB low | T04 fails |
| fridge: receive chain compressing early | PASS at the highest linear drive, which is reported |
| fridge: `--rfin-att 20 --above-operating-point` (the card compresses at every drive) | ERROR "fridge path unfit", after the compression search fails |
| fridge: resonances everywhere, or `--fridge-freq` on a resonance | ERROR, after the flatness check fails |
| fridge: anything above the operating point without `--above-operating-point` (gain, cap, RF Out or RF In attenuation) | ABORT before anything is written |
| fridge: `--fridge-freq` with the tone or its DAC image in an excluded band | ABORT before anything is written; with `--allow-band`, the flatness check still runs |
| fridge: a feedline on an ADC the image lacks | ABORT |
| T11 without `--bias-outputs-free` | ABORT |

They also check:

- **the site file:** the template has every field and no values, `site.json` is git-ignored, a missing
  or unfilled file stops the test; the power estimate, the operating-point defaults, the excluded bands
  and their images; T04's default cabling is `swap`; the name server is never counted and the scripts
  call `systemctl` only for `is-active`; `end` ends with the reminder; every script parses as Python 3.8;
- **the channel guard** refuses a program that uses another generator, and the gain cap refuses a program
  above it;
- **the full box session** (start, T04, T10, T06 through the fridge, end). The box must end exactly as
  `start` found it, and the fake box must have seen no bias-DAC write and no bias-switch write. For
  every way a fridge test can end, the restore must have run;
- **the chip protocols are the library's.** `bt_box` drives the real `qick.drivers.hardware` classes. On
  a PC without pynq that file is executed with two imports stubbed for the duration only, and a test
  checks that nothing stays stubbed;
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
- `RFQickSoc216V1` construction on a box;
- on a box: the real SPI timing and levels, whether the cards hold their state through a load, the
  real path, the level calibration in the site file (the cap rests on it), and what the outputs do during
  a bitstream load;
- that the box's stock image is the upstream `qick_tprocv2_216_rfbv2_standard` layout (rfb_control
  hierarchy, generators on DAC tile 0). `start` records its sha256.
