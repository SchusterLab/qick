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
| Ramps of frequency and gain | simulated; not in the `slim` images |

## What is missing

| | |
|---|---|
| **Digital triggers** | Being built. A trigger output will be a player whose records switch pins instead of making samples. Triggers then have blocks, loops, slots and branches like pulses. Inputs, to start a shot from another instrument, come after that |
| Readouts scheduled like pulses | An experiment. Today the conductor sends every window. If a player did it, readouts could be part of blocks. The question is what this costs in logic for each readout |
| Several boards (XCOM) | Later. It needs hardware we do not have yet |
| Results straight to memory | planned; today 1024 windows are kept per run |
| Digital mixers of the converters | not used |

## Known limits

- The readout phase changes with every load of an image without `tile_sync`.
- A conductor that sends many windows per shot needs 0.4 µs for each.
- The emulator counts too few cycles for the conductor (170 instead of 198 in the feedback path). Leave a margin, and trust the board's flags.
- An experiment that uses phase resets or a digital mixer is refused.

## More detail

The design notes, with reasons and test results, are in `slab/notes/qick2-*.md`: `qick2-player-model.md` (the player's exact rules), `qick2-readout.md`, `qick2-generator.md`, `qick2-bits.md`, `qick2-frames.md`, `qick2-follow.md`, `qick2-stream-rtl.md`, `qick2-top.md` (configuration, address map, builds) and `qick2-emulator.md`.
