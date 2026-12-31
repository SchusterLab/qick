# Hardware reference

## Clocks

Everything derives from one number N and a reference of 245.76 MHz. G is the clock of players and generators and the unit of time; R = G/2 is the clock of the readouts.

{{gen clocks}}

One G cycle is 16 DAC samples. One R clock is 8 ADC samples. BF5 uses N = 36 and BFG1 N = 35.

## Limits

| | Number |
|---|---|
| Pulses, blocks, schedule entries per player | 256, 256, 4096 |
| Slots, loop levels | 4, 3 |
| Phase frames | 3 (1 to 8, by configuration); 2 without the `frames` option |
| Starts waiting in a player | 8 (up to 32, by configuration) |
| Shortest distance between two pulses of a tone | 1 G cycle |
| Shortest block that has a fixed next block or a loop | 6 G cycles |
| Longest pulse in one piece | the envelope memory: 4096 × 16 samples, 7.4 µs at N = 36. The library makes longer constant pulses of several; a shaped one that does not fit is refused |
| Templates, waiting windows, stored results per readout | 16, 4 (up to 128), 1024 |
| Weights | 1024 (256 to 4096), one per R clock |
| Result bits | 16 |
| Conductor memory | 16 KB |

## Latencies

In G cycles. An image's description file has its own values for the two marked *; those here are for BF5.

| From | To | Cycles | |
|---|---|---|---|
| a start command at the player | earliest pulse | 24 | rule |
| player time of a pulse | first sample leaves the logic* | 46 | simulated |
| a window command at the readout | start of the window* | 38 | rule |
| a lookup reads its bits | end of its block | 24 | rule |
| end of a window | conditional pulse, bits straight to the player | 54 | measured on BFG1 |
| end of a window | conditional pulse through the conductor, at the shortest | 198 | measured on BFG1 |

The converters and cables add to this. That part is found by measurement: the `tof` experiment gives the delay from pulse to window.

## Numbers and units

| Quantity | Format |
|---|---|
| DAC frequency | 32 bits, turns per DAC sample: f = word × f<sub>DAC</sub> / 2<sup>32</sup> |
| ADC frequency | 32 bits, turns per ADC sample; four times the DAC word |
| Phase, frames | 32 bits, one turn = 2<sup>32</sup> |
| Gain, envelope | 16 bits signed; sample = envelope × gain / 32768 |
| Pulse length | DAC samples, rounded up to 16 |
| Window length | ADC samples |
| Window sum | 48 bits: a tone of amplitude A (ADC units) over n samples gives \|I + jQ\| = 32 A n |
| Weight | 16 + 16 bits; the factor is (w<sub>r</sub> + j w<sub>i</sub>) / 2<sup>15</sup> |

A frequency above half the DAC rate is played in the second Nyquist zone; the library takes the zone from the frequency.

## Addresses

The logic sits in a 16 MB window at `0x4_0100_0000`, divided into regions of 64 KB.

| Region | Block |
|---|---|
| 0, 1, 2 | system, commands, conductor |
| 3, 4, 5 | streaming, result bits, feedback during a window (if built in) |
| 16 + 3k, 17 + 3k, 18 + 3k | tone k: player, generator, envelope |
| 128 + 2c, 129 + 2c | raw capture c: registers, data |
| 160 + r | readout r |

## Registers

Offsets within a region. The Python library is the usual way to all of these.

{{gen registers}}

## Commands

A command is 168 bits and goes to a tone or a readout, from the conductor or from the computer:

| Bits | Field |
|---|---|
| 31:0 | data |
| 79:32 | time T |
| 163:152 | index: block, slot, frame or template |
| 166:164 | operation |
| 167 | 1 |

| Operation | For a player | For a readout |
|---|---|---|
| 1 | start a block now | window with template *index* at T; data = tag << 16 \| sample shift |
| 2 | start a block at T | |
| 3, 4 | write a slot, now or at T | |
| 5 | write a phase frame | |
| 6 | write result bits | |
| 7 | prepare a frame for the next pulse that loads it | |
