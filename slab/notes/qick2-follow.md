# QICK II: feedback during a measurement

Status: 2026-12-28. The loop's arithmetic is written and checked in simulation (`q2_follow_loop`). Not done: registers and log, the way
into the players, the generator (`[follow]`), library, emulator, image. Nothing here has run on a board. Labels: **simulated**, **est**.

## What it is for

The use case that failed in `qick2-usecases.md` (U13): the drive follows a measurement that is still running. The lab head asked for both kinds,
in one block:

- **Steer.** The filtered signal sets a drive's amplitude, phase or frequency. Example: a Rabi oscillation held in step with a reference.
- **Answer a jump.** The qubit is watched all the time; when it changes state a pulse goes out.

## How

A long window with `trace = 1` already puts out one demodulated I + jQ per R clock (3.7 ns). The window is the gate: no command per
update. A loop takes that trace and does, per sample: choice of I or Q, multiplication with a cosine (optional, the reference of a Rabi
oscillation), one-pole filter with time constant 2^K R clocks. Every D samples (at least 16):

- a value U0 + (KP e + KI sum e) >> SH, held between two limits, goes into one slot of one player. The player plays short pulses back to back
  with that slot as gain, phase or frequency; the phase stays continuous because it follows from absolute time.
- two bits, "fired since the last update" and the state with hysteresis, enter `q2_bits` as those of one more readout. A block that ends in a
  decision plays the pulse or does not. Updates and blocks have one common period, so every block finds a fresh bit.

After a fire the filter restarts at a value of choice and stands still for HOLD samples, until the answer shows in the record. Without this one jump is
answered several times.

## Delay

| Part | G cycles | |
|---|---|---|
| Loop, sample to bits / to value | 14 / 34 | simulated |
| Readout up to the trace, crossing to G, player, generator | about 100 | est from the bits path (`qick2-bits.md`) |
| Converters, cables, and half an update period | setup | est 0.2 to 0.3 us |

So about 0.3 to 0.5 us around the loop, est. What that allows (`slab/sim/qick2_follow/sim_*.py`, simplified qubit):

- A 1 MHz Rabi oscillation, weakly measured, keeps 0.44 to 0.48 of its contrast for 40 us at 40 % detection efficiency (0.70 to 0.71 at 80 %);
  without feedback it is gone. An ideal loop (0.05 us) would reach 0.57 (0.81).
- With a readout that separates the states at 3 (d')^2 per us and T1 = 221 us, jumps answered at once keep the qubit in e 97.5 % of the time;
  at 10 per us 99 %. The simulation has no excitation by the readout itself.

## Checks (simulated)

`python slab/sim/qick2_follow/follow_bench.py WORKDIR`: the RTL against the exact model `follow_model.py`, random settings, 92 windows per
run, three runs: 6.9k updates and 34k fires equal; 24 of 24 mutants caught.
