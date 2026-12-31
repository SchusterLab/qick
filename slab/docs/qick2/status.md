# Status and plans

As of 30 December 2026. **Measured** means on a board; **simulated** means the firmware's own code in simulation, or the emulator that is checked against it.

## What works

| Feature | State |
|---|---|
| Calibration, T1, Ramsey, benchmarking, single shot | measured on two boards, also with labdev's unchanged experiments. Echo on one |
| Active reset through the conductor | measured |
| Branches on result bits in the player, second threshold | measured |
| Several tones on one DAC, phase frames, streaming | measured |
| Readout weights, traces made of short windows | measured |
| Drive that follows a running measurement (`follow`) | the logic measured on a board; not yet on a qubit |
| Averaged traces on the chip, together with converter sync (`bf5-trace`) | built, not yet loaded |
| Digital trigger outputs | simulated; an image for BF5 is built and met timing, runs on BF5 with the pins held low; pins not yet measured with a scope |
| Ramps of frequency and gain | simulated; not in the `slim` images |

## What is missing

| | |
|---|---|
| Trigger inputs | next: start a shot from another instrument, or use an outside signal as a result bit |
| Readouts scheduled like pulses | tried in simulation. It works, but a readout grows from 1,900 to 6,100 LUT, and with one window per shot nothing is gained. Not planned as the default |
| Several boards (XCOM) | Later. It needs hardware we do not have yet |
| Results straight to memory | planned; today 1024 windows are kept per run |
| Digital mixers of the converters | not used |

## Known limits

- The readout phase changes with every load of an image without `tile_sync`.
- A conductor that sends many windows per shot needs 0.4 µs for each.
- The emulator counts too few cycles for the conductor (170 instead of 198 in the feedback path). Leave a margin, and trust the board's flags.
- An experiment that uses phase resets or a digital mixer is refused.

## More detail

The design notes, with reasons and test results, are in `slab/notes/qick2-*.md`: `qick2-player-model.md` (the player's exact rules), `qick2-readout.md`, `qick2-generator.md`, `qick2-bits.md`, `qick2-triggers.md`, `qick2-readout-player.md`, `qick2-frames.md`, `qick2-follow.md`, `qick2-stream-rtl.md`, `qick2-top.md` (configuration, address map, builds) and `qick2-emulator.md`.
