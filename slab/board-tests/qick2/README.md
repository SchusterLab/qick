# QICK II board tests (configurator images)

For the images built by `firmware/qick2` (`slab/notes/qick2-top.md`). None has run on
hardware; all are checked offline with `--dry-run` (`slab/tests/test_qick2_top.py`).

## Before the first run

1. On the board, install this branch's library (`pip install -e .` in a clone of
   `lab/qick2-top`): it has `qick.qick2.top` and the lab `QickBoxSoc`.
2. Copy the delivered build directory to the board (`build/<name>/` of the lab checkout, written
   by `firmware/qick2/q2.py deliver`: `q2_<name>.bit`, `.hwh`, `<name>.q2.json`, `build.json` with
   the checksums, and the conductor programs `s2_test.hex`, `s3_reset.hex`, and `s3_avg.hex` on an
   image with an averager).
3. Run as root from `slab/board-tests/qick2/`. Any script runs without a board with
   `--dry-run` (simulated numbers, said so in the result).

Each script checks the sha256 of the .bit and .hwh against `build.json`, loads the image, and
stops (ABORT) if the UID or the configuration hash read from the fabric differs from the
description. Results go to `./board-test-results/` as in `../README.md`.

## The fridge (BF1 box)

The first target is the BF1 QICK box through the fridge feedline. The scripts set both cards'
attenuators and filters from their arguments every time and refuse, before driving anything:
amplitude above 0.05 of full scale, RF Out attenuation att1 + att2 below 30 dB, RF In
attenuation below 10 dB (the RF In chain is overdriven by the room-temperature amplifiers at low
attenuation). `--unsafe-limits` lifts this and is recorded. On exit every player is held and the
RF Out attenuators go to maximum. Frequencies are arguments (`--freq`, MHz); there is no
default on a board.

| Script | Image | What it shows | Cabling |
|---|---|---|---|
| `q2t00_identify.py --image DIR` | any | files, UID, configuration hash, PLLs locked, time base at the description's G clock, box and cards as configured, captures return data | none |
| `q2t01_tone.py --image DIR --freq F` | step 1 | one tone out of DAC 00 through the fridge into the ADC 20 capture: peak at its ADC alias, >= 10 dB over the floor; delay from start time to onset | BF1 wiring |
| `q2t02_overlap.py --image DIR --freq1 F1 --freq2 F2` | step 1 | drive and readout tone at the same time on one DAC (the AC-Stark case): both peaks; one peak goes when its tone is off; no clip | BF1 wiring |
| `q2t03_conductor.py --image DIR --freq1 F1 --freq2 F2 [--result 0/1]` | step 2 | the conductor's C program plays both tones, waits for a result, starts the tone the result chooses | BF1 wiring |
| `q2t04_feedback.py --image DIR --freq-r FR --freq-q FQ [--thr T]` | step 3 | closed loop: readout pulse, window, its bit to the conductor, drive pulse only on bit 1 (active reset). Without `--thr`: observe mode (I, Q of every window, no pulse played) to choose the threshold. Checks results, timing flags, one drive start per bit 1, and the image's emulator fed the measured bits | BF1 wiring |
| `q2t05_avg.py --image DIR --freq-r FR [--rows R --reps N]` | step 3 with an averager (`readouts[].averager`, image P) | on-chip averaging: the conductor (`s3_avg.c`) sweeps the readout amplitude over R rows, round robin N times, each shot's trace summed by (row, bin) in `q2_avg`, with a feedback round around each sweep. Checks per-row counts = N, averager counters and flags, the FIFO holds only the feedback results (RMODE), system flags, the emulator's per-row counts; stores the mean trace per row | BF1 wiring |

Example (step 1 on the fridge, attenuations at the script defaults, 0.02 of full scale):

    python3 q2t00_identify.py --image ~/qick2-images/s1-bf1ch
    python3 q2t01_tone.py --image ~/qick2-images/s1-bf1ch --freq <readout MHz> --adc-filter <fc>,<bw>
