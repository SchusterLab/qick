# How it works

## Time

One counter runs through the whole chip: the number of **G cycles** since time zero. One G cycle is 1.81 ns at N = 36 (see [clocks](hardware.md#clocks)). Every pulse, window and command names its time on this counter.

- Pulses start on whole G cycles and last a whole number of them. One cycle is 16 DAC samples.
- Windows start on even G cycles (the readout's clock, R, runs at half the rate of G) and can be shifted in steps of one ADC sample.
- The **phase of a tone is its frequency times the absolute time**, plus the pulse's own phase. Two pulses at the same frequency are therefore coherent whatever was played between them, and nothing needs a phase reset.
- The readout's carrier follows the same rule. Its frequency word is exactly the generator's times the ratio of the sample rates, so the readout phase does not drift from shot to shot.

## Player: blocks

A player has three tables.

{{svg player}}

**Pulses.** Up to 256 different pulses: frequency, phase, gain, envelope, length, phase frame. A pulse is a kind of pulse, not an occurrence.

**Schedule.** Up to 4096 entries of the form “pulse *p*, *n* cycles after the block's start”.

**Blocks.** Up to 256. A block is a range of schedule entries, a length, a number of repeats, and what comes next:

| Next | Meaning |
|---|---|
| `Stop()` | the player waits for a new command |
| `Fixed(b)` | block *b* follows, without a gap |
| `Loop(level, count, body, exit)` | back to `body` until `count` is reached, then `exit`; three nested levels |
| `Lookup(bits, targets)` | up to four result bits choose one of up to 16 blocks |

A block without entries is a delay. A readout pulse, a gate sequence, a wait and a decision are all blocks, and a whole shot can be a chain of them that needs one command from outside.

**Why one pulse per cycle is possible.** The player prepares pulses a few cycles ahead of their times and stores them in a short queue. The limit is one pulse per cycle for every tone at once, for as long as the tables or the stream last. This was proved for the model of the player and checked in the firmware's simulation.

### Slots: numbers that change

Four **slots** per player hold numbers that a pulse can use for its gain, phase, frequency, length or time shift. The conductor writes a slot between shots, or a loop steps it by a fixed amount. So a sweep changes one number and not the tables.

### Frames: virtual Z gates

A **phase frame** is a phase added to every pulse that names it. A pulse can add to its frame or set it; a virtual Z gate is an addition of 90° and costs no time. A tone has 3 frames by default and up to 8 when built so, for a qubit with several transitions or an output that drives several modes. A frame can also turn at a constant rate.

### Streaming: sequences longer than the tables

With streaming built in, a block can take its pulses from the board's 4 GB memory instead of the schedule table. A record is 1 to 8 bytes. All channels together can use 6 GB/s, which is enough for 16 channels each playing a random gate every 3.7 ns at one byte per gate.

## Readout

A readout integrates **windows**. Each window follows one of 16 templates: frequency, phase, length, weights and threshold.

{{svg readout}}

- Windows wait in a queue (4 by default, 16 in the BF5 image) and may follow each other without a gap.
- The results of the last 1024 windows are kept until the computer collects them. A longer run is divided into parts.
- **Weights** are the optimal linear filter: one complex number per R clock, up to 1024 (3.7 µs) unless built larger.
- A **trace** (the signal along the window) is made of short windows one right after the other. A shot holds as many as the queue takes, and they move along from shot to shot. Sequence descriptions always work this way. An image with an averager can also store and average whole traces on the chip; board tests and programs of your own can use that.
- Several readouts can listen to one ADC, one for each tone that is multiplexed.

## Trigger outputs

A trigger output is a player with pins in place of its generator. A record says which of up to 8 pins are high and for how long, in steps of one G cycle. So triggers have blocks, loops, slots and branches exactly as pulses do, and a trigger and a pulse with the same time leave the logic in the same cycle. The converter adds its own delay to the pulse; how much has not been measured yet.

## Conductor

The conductor is a RISC-V processor (RV32IM) with 16 KB of memory. It runs C compiled with an ordinary compiler. The hardware appears as registers behind one header, `qick2.h`.

It has only the slow work: which shot, which sweep point, what follows from a result. Its commands say *when* something is to happen and are sent ahead of time, typically a few microseconds. Its own speed then has no influence on when pulses play. In the general measurement program it needs about 0.4 µs for each window it sends (measured).

## Feedback

{{svg shot}}

There are two paths from a result to a pulse:

| Path | From the window's end to the conditional pulse | Use it for |
|---|---|---|
| Through the conductor | 198 cycles, 368 ns (measured) | anything a program can compute |
| Straight to the players (`bits` option) | 54 cycles, 100 ns (measured) | a branch on up to four bits, a parity or a majority of several readouts |

Both were measured on BFG1, where a cycle is 1.86 ns. The conductor's number is the shortest possible, for a program that does nothing else.

On the direct path the player does the whole decision: the block that waits ends in a `Lookup`, which reads the bits 24 cycles before the block's end. Each readout can have a second threshold, so one window can tell three states apart.

**Both branches must take the same time.** If the π pulse is skipped, the next pulse must still come when it would have come. In a `Lookup` this means two targets of equal length, one of them empty.

## Flags: nothing goes wrong quietly

Each part checks its own timing. A fault sets a flag that stays set until it is cleared, and the time and place of the first one are kept.

| Flag | Meaning |
|---|---|
| late | a pulse, block or command came after its time. It was played as soon as possible |
| overlap | a pulse started while the last one of the same tone was still playing. The new one wins |
| stale | a decision came before its result bit had been written |
| underrun | the player reached data that was not there (tables or stream) |
| command lost | more than 8 starts were waiting |
| unsupported | something this image was built without |
| clip | the sum of the tones of one DAC exceeded full scale |
| readout | a window was late, overlapped or was dropped, or a result was lost |

The measurement entry checks the flags and the time of every window after each run, and repeats a run with a fault.
