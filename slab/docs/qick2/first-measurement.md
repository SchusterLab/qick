# First measurement

## On your own computer, no board

You need this repository, Python 3.11 or newer with NumPy, and the RISC-V compiler (xPack GCC, see `firmware/qick2/sw/build.sh`).

    git clone -b lab/qick2-docs https://github.com/SchusterLab/qick
    cd qick/slab/docs/qick2/examples
    python3 measurements.py

It prints

    pi pulse at gain 0.0796 (planted 0.0800), T1 42.7 us (40.0), Ramsey fringe 0.500 MHz (0.500)

The program made the tables, compiled the conductor's program and ran both in the emulator, with a simulated qubit on the readout. The noise is simulated as well, so the fits do not hit the planted numbers exactly. The sequences are ordinary dictionaries. This is T1:

    t1 = dict(ro=READOUT, reps=200, relax=5,
              seq=[gate("pi", 0.08), dict(type="delay", t=dict(sweep=[0, 120]), tag="wait")],
              steps=41, x=["time", "wait"])

In words: a π pulse, a delay that goes from 0 to 120 µs in 41 steps, then the readout (always the last thing in a shot). 200 averages, 5 µs of rest between shots; on a real qubit the rest is several T1.

## On a board, through labdev

A lab setup is used through labdev. The board runs the QICK board server, which stores images and loads one on request. Nobody needs a login on the board.

**1. Reserve the setup and load the image.** labdev knows the images on the board by name.

    bin/labdev reserve SETUP --until 2h
    bin/labdev submit SETUP qmeas.boardjobs:board_mode to=qick image=IMAGE

Loading reprograms the chip and restarts the converters, and the phase of the readout is different afterwards. Repeat the readout calibration after every load, also after going back to the old image. (Images with `tile_sync` keep the phase; this has not been measured yet.)

**2. Use a configuration of its own.** The names of the outputs are different, and gains and delays need new calibrations. Copy the setup's configuration under a new name, then set these:

| Value | On QICK II |
|---|---|
| `firmware` (of the setup, target `-`) | the image's name |
| readout and qubit channel | names in the image, for example `readout.tone`, `ro0`, `qubit.drive` |
| `trig_offset`, amplitudes | to be calibrated again |

    bin/labdev config label SETUP qick2 main
    bin/labdev config set SETUP qick2 - firmware IMAGE

**3. Run the usual experiments.** The order matters on a new image:

    bin/labdev submit SETUP qmeas.experiments:tof         --config qick2 --target q1
    bin/labdev submit SETUP qmeas.experiments:res_spec    --config qick2 --target q1
    bin/labdev submit SETUP qmeas.experiments:amp_rabi    --config qick2 --target q1
    bin/labdev submit SETUP qmeas.experiments:single_shot --config qick2 --target q1
    bin/labdev submit SETUP qmeas.experiments:t1          --config qick2 --target q1

**4. Go back.** Load the image that was there before, release the setup, and tell its users that the readout phase has changed.

## On a board, from a script

The same descriptions run with the board test `q2seq.py`, as root on the board, with an image directory made by `q2.py deliver`:

    python3 q2seq.py --image IMAGE_DIR --cfg description.json --out results/

The result is one `seq_<k>.npz` per description. See `slab/board-tests/qick2/README.md` for the attenuator options and for the tests that calibrate a qubit from nothing (`q2t30_cal.py`).

## When it does not work

| What you see | Likely reason |
|---|---|
| “QICK II backend: … is not made” | the experiment uses something this firmware does not have. Nothing was played |
| every point the same, small | the readout window misses the pulse: run `tof`, set `trig_offset` |
| fidelity fell after a load | the readout phase changed with the load: calibrate the angle and threshold |
| “no tone …; it has …” | an output's name from the old image is in the configuration |
| a run is repeated, or fails with a flag | something was late. The message names it; more `relax` or fewer windows per shot helps |
