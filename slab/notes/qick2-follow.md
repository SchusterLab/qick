# QICK II: feedback during a measurement

Status: 2026-12-28. Written and simulated from the registers to the DAC words: `[follow] loops = 1` or `2` in a configuration, library
(`Qick2Core.follow_config`, `follow_log`), emulator (`Q2Emu.follow`), board test `q2t26_follow` (dry run). Image `x16-slim-bfg1-follow` (one loop, setup +0.010 ns,
hold +0.006 ns, bus skew met, 84 % of the CLBs) passes that test on a board (2026-12-28, readout line of a ZCU216). Labels: **measured**, **simulated**, **est**.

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
  decision plays the pulse or does not. A player takes a bit only if it was written since its block began (else its `stale` flag), so a block
  must contain an update: use blocks of the update's length with a fixed phase to it, or, for the state bit, of two updates. In a block of two
  updates the second overwrites the first: "fired" can be lost that way, the state cannot.

After a fire (only with the "fired" bit on; the state alone tracks a level) the filter restarts at a value of choice and stands still for HOLD samples, until the answer shows in the record. Without this one jump is
answered several times.

## Delay

| Part | G cycles | |
|---|---|---|
| Sample at the ADC port of the fabric to the bits at the players | 36 | simulated, whole core |
| The same to a new slot value (loop 1: one more) | 54 | simulated, whole core |
| Player and generator, to the DAC port of the fabric | about 60 (bits: `qick2-bits.md`) | est |
| Converters, cables, and half an update period | setup | est 0.2 to 0.3 us |

So about 0.3 to 0.5 us around the loop, est. What that allows (`slab/sim/qick2_follow/sim_*.py`, simplified qubit):

- A 1 MHz Rabi oscillation, weakly measured, keeps 0.44 to 0.48 of its contrast for 40 us at 40 % detection efficiency (0.70 to 0.71 at 80 %);
  without feedback it is gone. An ideal loop (0.05 us) would reach 0.57 (0.81).
- With a readout that separates the states at 3 (d')^2 per us and T1 = 221 us, jumps answered at once keep the qubit in e 97.5 % of the time;
  at 10 per us 99 %. The simulation has no excitation by the readout itself.

## Use

```python
q2.bits_config(direct=[1], second=True)      # the state bit goes the way of a window's second bit: without second=True it stops at q2_bits
q2.ro_template(ro, 0, word, phase, nsamp, trace=True)
q2.follow_config(0, ro, every=32, k=6, tag=0x8000, tag_mask=0x8000, steer=dict(player="drive", slot=0, u0=.., lo=.., hi=.., sp=.., ki=.., sh=..))
q2.follow_config(0, ro, every=32, k=6, tag=0x8000, tag_mask=0x8000, answer=dict(high=.., low=.., state_bit=1))
q2.follow_log(0)            # y, value, fired, state of the last window's first 512 updates; fires
```

The two loops write their slots one G cycle apart. If a command for the player arrives in exactly that cycle the first value waits, and the second
replaces it: with two loops on one player, one update of the first can be lost (the next one comes D samples later).

## On a board (measured)

`q2t26_follow` on a readout line with attenuators and a cold amplifier chain, tone at 0.22 of full scale, filter 3.8 us, an update every 0.24 us:

- steer: the tone's own amplitude is taken to 0.6 of the open value while the window is open; all 503 logged values are those of the control law, bit for bit;
- answer: the state bit follows the jumps between two levels, and the drive plays in exactly the blocks whose decision saw a 1; crossings are counted and the loop rests after each;
- the filter must be long enough for the line: at 0.24 us (the test's default, meant for a cable) the noise was 0.8 of the signal.

Found there: the state bit goes the way of a window's second bit, and `q2_bits` passes those only with CTRL bit 31 (`bits_config(second=True)`). The first run had it off: the log
showed the right states, the drive got no bit, played nothing and raised `stale`. The emulator did not know the gate; it does now, and `follow_config` refuses a state bit without it.
The older tests of the image (identity, streams, frames, bits) pass too.

## Checks (simulated)

- One loop: `python slab/sim/qick2_follow/follow_bench.py WORKDIR`: the RTL against the exact model `qick_lib/qick/qick2/follow.py`, random settings, three
  runs of 92 windows, every update and fire equal; every planted mistake in the RTL caught.
- Whole core: `Q2_FOLLOW=1 python firmware/qick2/sim/run_core.py ../configs/s3-bf1-chip-follow.toml WORKDIR`: one window over a readout tone that jumps between
  levels. One loop steers the drive's gain, the other's state bit decides what every block of the drive plays. Slot values, bits and their times, counters, log,
  flags and every DAC word equal the models'. Without `Q2_FOLLOW` the same bench also runs every older case (readout, conductor, averager, sweep, streams, frames, bits): all pass.
- `slab/tests/test_qick2_follow.py`: without the option the hash and the HDL are unchanged; wrong settings are refused; registers; the board test's dry run and
  its planted faults.

Alone the loop needs 886 LUT, 695 FF, 3 DSP and half a block RAM and has 1.2 ns to spare in R (routed out of context, before the cosine table moved into LUTs).

## Board test

`q2t26_follow` needs only the readout tone coming back (a cable, or a device's readout line). The loop holds the received amplitude at a chosen level by
steering the readout tone itself, then follows jumps of the level and gates the drive's pulses.
