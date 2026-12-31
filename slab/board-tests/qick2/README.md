# QICK II board tests (configurator images)

For the images built by `firmware/qick2` (`slab/notes/qick2-top.md`). Image P ran q2t00..q2t05
on the BF1 box on 2026-12-05 (`slab/notes/qick2-k-bringup.md`); the fabric behaved as simulated
and the scripts were then fixed as below. All are checked offline with `--dry-run`
(`slab/tests/test_qick2_top.py`).

## Before the first run

1. On the board, install this branch's library (`pip install -e .` in a clone of
   `lab/qick2-top`): it has `qick.qick2.top` and the lab `QickBoxSoc`.
2. Copy the delivered build directory to the board (`build/<name>/` of the lab checkout, written
   by `firmware/qick2/q2.py deliver`: `q2_<name>.bit`, `.hwh`, `<name>.q2.json`, `build.json` with
   the checksums, and the conductor programs `s2_test.hex`, `s3_reset.hex`, and `s3_avg.hex` and
   `s3_sweep.hex` on an image with an averager). `q2.py deliver --add-programs OLD NEW` copies an
   older delivery byte for byte and adds the programs it lacks (as `..._P-0x25C3FD4D-sweep`).
3. Run as root from `slab/board-tests/qick2/`. Any script runs without a board with
   `--dry-run` (simulated numbers, said so in the result).

Each script checks the sha256 of the .bit and .hwh against `build.json`, loads the image, and
stops (ABORT) if the UID or the configuration hash read from the fabric differs from the
description. Results go to `./board-test-results/` as in `../README.md`.

## The fridge (BF1 box)

The first target is the BF1 QICK box through the fridge feedline. The scripts set both cards'
attenuators and filters from their arguments every time. There are no limits on amplitude or attenuation: no amplitude can damage
the sample or the electronics (the lab head, 2026-12-29). `--max-amp` sets a limit for a run that wants one. At RF In attenuation
below 10 dB the room-temperature amplifiers overdrive that chain and the data are wrong. On exit every player is held and the
RF Out attenuators go to maximum, every RF In amplifier is switched off and every ADC step
attenuator goes to 27 dB. Frequencies are arguments (`--freq`, MHz); there is no default on a
board.

Arguments every script shares (since the first board run):

- `--zone 1|2`: the DAC's Nyquist zone. Frequencies are RF frequencies anywhere below the DAC
  rate (8601.6 MS/s on the N = 35 images); the default zone is 2 when a tone is above fs/2 (the
  RFDC's mixed mode), else 1. A readout above fs/2 needs only its RF frequency (`--freq`). The ADC side
  needs no zone: the readout's frequency word and the detection take the alias.
- `--dsa-db D`: the ADC's built-in step attenuator, 0..27 dB, default 20 (the BF1 box's stock
  setting); 27 dB on exit.
- `--lead-ms T`: how far ahead start times are put. By default the harness measures the cost of
  one register access at start-up (`Qick2Core.io_cost`; about 90 us on the BF1 board, a table
  load about 19 ms) and sizes every lead from it (`Q2Board.ahead`). A start or capture time that
  had already passed when everything was written stops the test with ERROR `LateError ... increase
  the lead`, never an empty capture analysed as data (a capture's late bit does the same in
  `capture_read`).
- Readout words are matched to the generator word they demodulate (`Qick2Core.ro_word_for`,
  `matched_freq_words`): on the integer clock plan the readout word is exactly 4 x the generator
  word, so the readout phase of a tone does not drift with time or between sweep points (two
  words rounded separately drifted by hundreds of degrees over a sweep on the board).
- Queue limits: each player holds 8 pending startAt commands and each readout 4 pending windows
  on images up to S (one more is dropped: the player's `cmd_lost`, the readout's "dropped").
  `qick.qick2.top.queue_limits(desc)` gives them (`tones[].player.start_queue`,
  `readouts[].window_queue` in newer descriptions) and `pace(shots, limits)` the earliest push
  time of each shot of a list. The description's `params.FIFO` (32) is the player's pulse-record
  FIFO, not a command limit.
- Tone tests (q2t01..q2t03) detect coherently (`q2_harness.tone_in_capture`): the capture starts
  `--pre-ns` (1 us) before the start time; the samples before it give the noise sigma; the tone's
  amplitude is the mean of the capture demodulated at the tone over the whole `--pulses` train
  (12 by default, 1.43 us), at the offset within 2 us that maximises it (the onset, reported); it
  must be at least 6 standard errors (sigma / sqrt(samples)). The numbers are in the result.

| Script | Image | What it shows | Cabling |
|---|---|---|---|
| `q2t00_identify.py --image DIR` | any | files, UID, configuration hash, PLLs locked, time base at the description's G clock, box and cards as configured, captures return data | none |
| `q2t01_tone.py --image DIR --freq F` | step 1 | one tone out of DAC 00 through the fridge into the ADC 20 capture: detected (>= 6 standard errors); delay from start time to onset; player not late | BF1 wiring |
| `q2t02_overlap.py --image DIR --freq1 F1 --freq2 F2` | step 1 | drive and readout tone at the same time on one DAC (the AC-Stark case): both detected; tone 1 drops by >= 10 dB or below threshold when it is off; no clip | BF1 wiring |
| `q2t03_conductor.py --image DIR --freq1 F1 --freq2 F2 [--result 0/1]` | step 2 | the conductor's C program plays both tones, waits for a result, starts the tone the result chooses: detected, the other not (or >= 20 dB weaker) | BF1 wiring |
| `q2t04_feedback.py --image DIR --freq-r FR --freq-q FQ [--thr T]` | step 3 | closed loop: readout pulse, window, its bit to the conductor, drive pulse only on bit 1 (active reset). Without `--thr`: observe mode (I, Q of every window, no pulse played) to choose the threshold. Checks results, timing flags, one drive start per bit 1, and the image's emulator fed the measured bits | BF1 wiring |
| `q2t05_avg.py --image DIR --freq-r FR [--rows R --reps N]` | step 3 with an averager (`readouts[].averager`, image P) | on-chip averaging: the conductor (`s3_avg.c`) sweeps the readout amplitude over R rows, round robin N times, each shot's trace summed by (row, bin) in `q2_avg`, with a feedback round around each sweep. Checks per-row counts = N, averager counters and flags, the FIFO holds only the feedback results (RMODE), system flags, the emulator's per-row counts; stores the mean trace per row | BF1 wiring |
| `q2t06_sweep.py --image DIR --freq-q FQ --freq-r FR --exp E [--start A --stop B --steps N] [--shots S --reps N]` | step 3 with an averager | the first qubit experiments timed by the fabric: one program (`s3_sweep.c`, host side `qick.qick2.sweep`) for resonator spectroscopy (`rspec`), qubit spectroscopy (`qspec`), Rabi (`rabi`, `rabilen`), T1 (`t1`), Ramsey with a phase-advanced second pulse (`ramsey --detune`) and readout trace against amplitude (`roamp`); arguments as the measurement side's `q2x_exp.py` (Gaussian drive `--sigma-ns`, `--flat-ns`). Per shot the drive, the readout, an averaged window with the row; rows x shots x reps round robin, one shot per `--period-us`. Checks shots reported, per-row counts, averager counters and flags, players not late and no lost command, the emulator's counts; stores per row I, Q, the signal on the principal axis and the mean trace. Fits each experiment (`q2_fit.py`, numpy only): rspec Lorentzian on \|z\| and on the principal axis (centre, fwhm), qspec Lorentzian, rabi cosine with the phase fixed at amplitude 0 (pi amplitude = half period), rabilen cosine, t1 exponential, ramsey damped cosine searched near `--detune` (T2*, both qubit-frequency candidates); errors from the chi2 curvature; 'significant' only when dchi2 over a constant is at least 50 (noise from the residuals or the averaged traces, whichever is larger) and the parameters lie inside what the rows determine. One `FIT` line per run, the fit in the result (`fit`) and on the plot. Dry run: a planted qubit (`fake_qubit`) | BF1 wiring |
| `q2t09_qubit.py --image DIR --freq-q FQ --freq-r FR [--qspec] [--t1-guess-us T1 --t2-guess-us T2] [--pi-amp A]` | step 3 with an averager | qubit calibration chain in one session: rspec -> (qspec) -> rabi -> t1 -> ramsey, each a q2t06 sweep (by import) with its fit fed forward: readout frequency from a significant rspec fit (else kept, noted), drive frequency from qspec, pi amplitude from rabi (the chain stops with FAIL if the Rabi fit is not significant or pi lies beyond the scanned range, unless `--pi-amp`), Ramsey with pi/2 = pi amplitude / 2. Ranges: rspec `--rspec-span` (<= 15 rows), rabi 0 .. `--rabi-max` (default the amplitude limit), T1 waits to 5 x `--t1-guess-us`, Ramsey to 3 x `--t2-guess-us` with `--detune` 5 fringes over that; period >= the shot + 5 x T1 guess; shots per row `--reps-<step>`. Drive pulse <= the tone's envelope memory (1.9 us on g1). One result: per-step checks and fits prefixed with the step, `chain` (what each step used and fed forward), `calibration` | BF1 wiring |
| `q2t11_envelopes.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--parts drag rabi] [--shapes ...]` | step 3 with an averager; conductor program `s3_rows.hex` (built here from `firmware/qick2/sw` when the image lacks it and the RISC-V GCC is present) | envelope paths on a qubit. rabi: one run per shape (Gaussian table, flat, Hann table, DRAG complex table, triangle from gain ramps on a flat envelope; `tri_table` on a player without ramps), amplitude 0 .. 2.2 x the shape's expected pi amplitude; each Rabi fit's pi amplitude x envelope area (the rotation area) must agree across shapes within 3 sigma or `--area-tol` (5 %). drag: X90-Y180 and Y90-X180 against beta (`--beta-range`, one complex envelope per beta), straight lines through both cross at the optimal beta (slopes differ by >= 5 sigma, crossing inside the range, P there 0.5 +- 0.15); the Rabi part then uses it. Every run has reference rows g (no drive) and e (Gaussian pi) so rows are populations | BF1 wiring |
| `q2t12_chirp.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--parts arp continuity]` | a drive player built with ramps (CHIRP = 1): SKIP on g1 (CHIRP = 0) unless `--assume-ramps` | arp: a Hann-shaped chirp over --freq-q +- `--span-mhz` against amplitude inverts on a plateau above 3 a0 (Landau-Zener scale from `--pi-amp`: mean P >= 0.8, spread <= 0.25) while the same pulse unchirped oscillates (spread >= 0.5). continuity: X90 - far chirp (+50 MHz, does not drive) - X90(phi): with rampEnd coherent the fringe phase equals the no-chirp one, with toFrame it moves by what the player model computes (ramp step on a 2^18 grid and shots aligned to 1024 G cycles, so the frame update repeats every shot), each within 3 sigma + 3 deg | BF1 wiring |
| `q2t13_frames.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--t2-guess-us T2]` | step 3 with an averager; `s3_rows.hex` | frames on a qubit. phase: X90 - 1 us - X90 with the second pulse advanced 0 .. 720 deg by a frame increment (virtual Z) and, interleaved, by the pulse phase: both cosines have a period of 360 deg (free fit) and the same phase. detune: Ramsey 0 .. 3 x T2 guess with a frame-made detuning (frame advanced as a drive at f + detune would be) and a physical one (both pulses at f + detune): same fringe frequency within 3 sigma or 1 %. Frames start at 0 every shot (s3_rows' row flag) | BF1 wiring |
| `q2t14_reset.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--parts latency histogram reset condpi] [--latency-scan]` | step 3; conductor program `s3_shots.hex` (tones by name, any number of shots, up to 15 readout rounds per shot) | measurement-based feedback. latency: the image emulator's earliest conditional pulse after the end of integration (and with `--latency-scan` the board's: smallest TFB without a drive-player late flag). histogram: g and e shots, template phase turns e - g onto +I, two-Gaussian fit gives threshold, separation, assignment errors; the threshold goes into the template. reset: final P(e) after 0..3 reset rounds (pi when the bit is 1) for g and e preparations: one round halves the e row and leaves <= 0.15 (corrected), more rounds no worse. condpi: pi only when the bit is 0: g, pi/2 and e rows all end in e (>= 0.8 corrected). Per run: a result per round in order, no late/overlap/drop, pushes = one drive start per bit asking for one, drive player never late, the emulator with the measured bits puts the pulses where the plan says | BF1 wiring |
| `q2t07_floor.py --image DIR --freq F [--parts transfer,phase,freq,zone,decoder,dsa,options,raw,dc]` | step 3 with an averager (P-sweep, T); parts options, raw, dc need `channels[].output_options` (build U) | small-gain output floor and zero crossings (`slab/notes/qick2-dac-floor.md`): the tone under test on a log grid of gain words of both signs (0 included), read by the averager with the rows round robin, fit A = k g + s k sign(g) + c with s the sign-dependent step in codes and its error from `--batches`; per part the same at tone phases 0/90/180/270, other frequencies (fs/4, fs/8), zones 1/2, decoder max SNR / max linearity (`qick.qick2.rfdc_dac`), two ADC attenuations, DAC offsets, dither, round14; raw-code square waves read through the raw capture (steps across 0 against elsewhere, the RF-DAC's two low bits); on the bias channel ramps, small steps and holds for an external instrument (`--dc-source`). One verdict line per hypothesis | BF1 wiring |
| `q2t08_startslip.py --image DIR --freq F [--pulses-per-shot 1 2 3 4] [--starts N]` | any image with a raw capture | start-slip check (the one that found stock bug B29): the carrier inside the envelope (pulse frequency 0), so a pulse one G clock late shows as a carrier phase step of 360 frac(F / G) degrees (choose F near (k + 1/2) G); single-shot phase of every pulse of every start against its scheduled start, over --starts starts with a time zero before each, for odd and even numbers of pulses per shot. Expectation: one cluster in every start. Checks every phase within a tolerance from the measured SNR (6 x the per-pulse phase noise, below half the slip step), no pulse nearer the slip step than 0, no late flag, tone detected; `--freq` up to fs (second zone); stores the start x pulse table | BF1 wiring |
| `q2t21_rb.py --image DIR --freq-q FQ --freq-r FR --pi-amp A --t1-us T1 --t2-us T2 [--idle-ns I] [--gate NAME AMP PHASE DRAG]` | streams from the conductor (`g1-bfg1-branch`); `sw/s3_rbstream.c` | randomized benchmarking with every sequence computed on the PS, checked in the PL memory and streamed at a fixed gate rate. Six gates with their own amplitude, phase and DRAG; exact recovery; g and e shots in between; a second set with idle time after each gate. Error per Clifford and per gate with errors, the coherence limit for T1 and T2, and the difference. `--ef-freq F`: populations of g, e and f at every length, leakage per gate and per time. Any late, stale, underrun or lost flag, missing pulse or moved window discards its run and fails the test | BF1 wiring |
| `q2t22_reset.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--rounds 4] [--latency-g 60] [--ringdown-ns 400]` | readout bits to the players (`g1-bfg1-branch`); `sw/s3_rounds.c` | active reset decided in the drive player on a direct result bit, 1 to 10 rounds, from g and e, against the same readouts without reset. `--ef-freq F`: what the leftover is made of (f at rest, wrong decisions, misreads, transitions driven by the readout, pulse errors), and reset with a ge and an ef pulse at several thresholds. `--history`: only the ge pulse after a 1 that follows a 0, else all pulses. Threshold from g and e shots; latency used; excited fraction left, with errors. The number of drive pulses must equal what the measured bits ask for | BF1 wiring |
| `q2t23_readout.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--freqs-r ..] [--amps-r ..] [--windows-ns ..] [--woffs-ns ..] [--read-extra-ns ..] [--ef-freq F --ef-amp AE]` | readout bits to the players; `sw/s3_rounds.c` | which readout to use: at every combination of frequency, amplitude, window, window start and pulse end the separation of the clouds, the transitions that the readout drives (two readouts per shot), and what a reset with it would leave. Populations at rest from all points together | BF1 wiring |
| `q2t24_ef.py --image DIR --freq-q FQ --freq-r FR --pi-amp A --ef-freq F [--ef-amp AE] [--fh-freq F --fh-amp A]` | readout bits to the players; `sw/s3_rounds.c` | frequency and amplitude of the e-f pi pulse (with `--fh-freq`: of f-h): 1 and 5 pulses in a row over amplitude and frequency, one fit | BF1 wiring |
| `q2t25_until.py --image DIR --freq-q FQ --freq-r FR --pi-amp A [--ef-freq F --ef-amp AE] [--fh-freq F --fh-amp A] [--hi-freq F --hi-amp A] [--confirm-freq F --confirm-turn DEG] [--g-sigma 0 1] [--random]` | readout bits to the players (second threshold); `sw/s3_until.c` | reset by reading until the qubit is clearly in g, decided by the conductor: clear g ends the rounds, clear e gets pulses (in turn or drawn), anything between is read again. Rounds needed, e cloud in the readouts after it, and what the reset left, from rest, e, f and h | BF1 wiring |
| `q2t27_qutrit.py --image DIR --freq-q FQ --freq-r FR --pi-amp A --ef-freq F --ef-amp AE --t1-us T --t2-us T [--tune ge_ge ge_ef ef_ge ef_ef amp_ge amp_ef] [--light-shift A B C D]` | Randomized benchmarking of a qutrit (g, e, f): 216 Cliffords as half pulses on two transitions, streamed one record per pulse, phases in two hardware frames. `--tune` finds the light-shift phases and amplitudes together first |
| `q2t28_track.py --image DIR --freq-q FQ --freq-r FR --pi-amp A --ef-freq F --ef-amp AE [--fh-freq .. --fh-amp .. --hi-freq .. --hi-amp ..] [--stages levels slope lock noise freq split parity steer]` | conductor program `sw/s3_track.c` | the conductor follows the qubit's frequency (Ramsey probes) and its charge parity (Ramsey between two high levels) shot by shot and sets the next pulse's frequency; planted frequency error, contrast tracked against fixed, parity jump rate, drive steered by the parity | BF1 wiring |
| `q2t29_lanes.py --image DIR --lanes FILE.json [--only NAME ..] [--exp t1 ramsey echo rb] [--slice-min M]` | conductor program `sw/s3_lanes.c`; one player for a qubit's gates and readout, or a tone of its own for the readout (`setups/bf5.toml`; `setups/bf1-four-chips.toml`) | many qubits at the same time, each with its own random order of benchmarking, T1, Ramsey and echo sequences; followed in time | not yet on a board |
| `q2t30_cal.py --image DIR --drive-tone T --freq-q FQ --freq-r FR [--steps level rspec qspec rabi ramsey t1 shots] [--lanes FILE] [--write-lanes FILE]` | conductor and a readout; no raw capture, no averager; `sw/s3_cal.c` | calibrates a qubit from nothing out of the readouts' integrated results: received level and noise (tone on and off), readout and qubit frequency, pi amplitude, exact frequency and T2*, T1, single-shot angle, threshold and fidelity. Each step hands its value to the next. Dry run only |
| `q2t31_trig.py --image DIR [--trig NAME] [--pins ..] [--steps levels pulses] [--tone T --freq F]` | trigger outputs; a scope on the PMOD connector | each pin held high in turn, then pulses at a fixed period, with a DAC pulse at the same player time if a tone is named: level, edges, jitter, offset between pin and RF pulse. Know what is connected first | not yet on a board |
| `q2t32_trains.py --image DIR --tones T .. [--parts loop palindrome random] [--slots G ..] [--modes 7] [--cycles 400]` | eight phase frames, streams | Trotter trains over many storage modes with the phase of every mode kept in hardware, in fixed, symmetric and random order, at ever shorter slots; counts, flags and frames against the exact sum. Amplitude 0 by default | BF5: no fault down to 14.5 ns slots (12-31) |

## Images with many tones, no raw capture and no averager

`setups/bf5.toml` (gates on `qubit.drive`, the readout pulse on `readout.tone`) and `setups/bf1-four-chips.toml` (one player per qubit for gates and readout).

- **No DAC is driven by default.** With more than one drive channel a test stops until it is told what to play: `--drive-tone` and `--read-tone`, `--tone` or `--channel`; the tests
  that run every player (`q2t17`, `q2t18`, `q2t19`) take `--tones NAME .. | all | none`, and run the others at amplitude 0. The line `will drive DAC ..` comes before anything plays, and every
  player that is not named is held. With one drive channel the old defaults stay.
- Skipped, with the reason: `q2t01`, `q2t02`, `q2t03`, `q2t08`, `q2t10` (raw capture); `q2t05`, `q2t06`, `q2t07`, `q2t09`, `q2t11`, `q2t12`, `q2t13`, `q2t15` (averager); `q2t26` (follow). `q2t17` leaves its
  part `pattern` out, `q2t19` its part `phase`, `q2t16` the gate stream.
- The programs of `q2t03`, `q2t04` and `q2t05` are built for channel 0 (`--channel 0`).
- Where one player plays gates and readout, the tests with two players (`q2t14`, `q2t16`, `q2t20` to `q2t28`) take two tones of the same DAC, for example `--drive-tone chip1.q0 --read-tone chip1.q1`.
- `q2t23` and `q2t25` need a window that fits the readout tone: `--window-ns 500 --woff-ns 220` with 512 envelope words.

A readout tone of its own, first the level and the readout frequency (only the readout's DAC is driven), then the qubit:

    q2t30_cal.py --image IMG --steps level rspec --freq-r FR --amp-r 0.04
    q2t30_cal.py --image IMG --steps level --freq-r FR --level-amps 0.02 0.05 0.1 --level-ref DBFS AMP
    q2t30_cal.py --image IMG --drive-tone qubit.drive --freq-q FQ --freq-r FR --t1-us T1 --write-lanes lanes.json
    q2t29_lanes.py --image IMG --lanes lanes.json

One player per qubit, several qubits one after the other (`start.json`: `{"lanes": [{"name": "c1q0", "tone": "chip1.q0", "readout": "chip1.r0", "f_q": .., "f_r": .., "read_us": 2.0,
"window_ns": 1500}, ..]}`; what is missing comes from the arguments):

    q2t30_cal.py --image IMG --lanes start.json --only c1q0 c1q1 --write-lanes lanes.json

`level` prints |I + jQ| per sample, the tone's amplitude at the ADC in LSB (|I + jQ| = 32 x amplitude x samples) and as a fraction of full scale (32768), and the noise. `--write-lanes` keeps the
other lanes of the file; it writes a guess for T2 echo (`t2e_guess`).


Example (step 1 on the fridge, attenuations at the script defaults, 0.02 of full scale):

    python3 q2t00_identify.py --image ~/qick2-images/s1-bf1ch
    python3 q2t01_tone.py --image ~/qick2-images/s1-bf1ch --freq <readout MHz> --adc-filter <fc>,<bw>
    python3 q2t07_floor.py --image ~/qick2-images/<P-sweep> --freq <readout MHz> --parts transfer,phase,decoder
    python3 q2t06_sweep.py --image ~/qick2-images/<P-sweep> --exp t1 --start 0 --stop 200 --steps 21 \
        --freq-q <qubit MHz> --freq-r <readout MHz> --amp-q <pi amplitude> --sigma-ns <sigma> --reps 200
    python3 q2t09_qubit.py --image ~/qick2-images/<image> --freq-q <qubit MHz> --freq-r <readout MHz> \
        --amp-r <readout amplitude> --read-us <readout us> --sigma-ns <sigma> --max-amp <limit> --t1-guess-us <T1>
    python3 q2t11_envelopes.py --image ~/qick2-images/<image> --freq-q <qubit MHz> --freq-r <readout MHz> \
        --pi-amp <pi amplitude> --sigma-ns <sigma> --amp-r <readout amplitude> --read-us <readout us> --max-amp <limit>
    (q2t12_chirp.py, q2t13_frames.py and q2t14_reset.py take the same qubit and readout arguments)
