# Sequence descriptions

A sequence description is a dictionary: the readout, the items of a shot in order, what is swept, and how often. It is the form labdev's experiments use. Frequencies are in MHz, times in µs, phases in degrees, gains as a fraction of full scale.

## The whole description

| Key | Meaning |
|---|---|
| `ro` | the readout, below. It always comes last in a shot |
| `seq` | list of items: pulses, delays, extra measurements, a reset |
| `steps`, `x` | points of the sweep; which value the x axis is, e.g. `["pulse", "pi", "gain"]`, `["time", "wait"]` |
| `steps2` | points of a second sweep inside the first (needs `shots`) |
| `reps`, `rounds` | shots per point; how often the whole sweep is repeated |
| `relax` | rest after each shot |
| `shots` | keep every shot |
| `decimated`, `trace_dt` | a trace instead of one number; the length of its bins |
| `reset` | settings of the `reset` items |

Swept values are written `{"sweep": [start, stop]}`, or `{"sweep2": [start, stop]}` for the inner sweep. They can stand for the frequency, gain and phase of a pulse, the length of a constant pulse, `at`, the time of a delay, and the readout's numbers. Not swept:

- the width, length and `drag` of shaped pulses;
- anything, when a trace is taken;
- the readout and the reset's pulse, when there is a reset;
- the window's length, when there are weights.

## Items

    {"type": "pulse", "name": "pi", "gen": "qubit.drive", "style": "gauss", "sigma": 0.035, "freq": 3563.6, "gain": 0.08, "phase": 0}
    {"type": "pulse", "same_as": "pi"}
    {"type": "pulse", "name": "tone", "gen": "storage.drive", "style": "const", "length": 3.0, "freq": 1000, "gain": 0.1, "at": 1.0}
    {"type": "delay", "t": {"sweep": [0, 120]}, "tag": "wait"}
    {"type": "measure"}
    {"type": "reset"}

- Items follow each other with 10 ns between them; after a delay there is no extra gap.
- `at` places a pulse relative to the start of the last pulse *without* `at`, so that pulses on different outputs can overlap. Several `at` pulses in a row count from the same start.
- `{"type": "trigger", "out": "trig", "pins": [0], "length": 0.05, "at": -0.2}` sets pins high for `length`; `at` counts from the start of the next pulse and may be negative. A trigger does not move anything else. Needs an image with trigger outputs.
- `same_as` repeats a pulse by name.
- `drag` (ns) adds the derivative of a Gaussian to its other quadrature: Q = drag × dI/dt. For a transmon the ideal value is negative, about −0.5 ns at an anharmonicity of −200 MHz; a drive line whose gain changes with frequency shifts it.

## Readout

    {"gen": "readout.tone", "ch": "ro0", "freq": 750.1, "gain": 0.05, "phase": 0,
     "length": 1.5, "pulse_length": 1.8, "trig_offset": 0.2}

`length` is the window, `pulse_length` the pulse, `trig_offset` the delay from the start of the pulse to the window. More keys: `windows` and `window_gap` (several windows in one readout), `with` (other pulses during the readout), `weights`.

## Reset

    {"threshold": 0.12, "phase": 35.0, "rounds": 2, "pi": {…a pulse…}}

Per round: a readout, then the pulse `pi` if I is at or above the threshold. `phase` turns the readout so that the two states differ along I.

## Results

| Array | Shape | |
|---|---|---|
| `x` | (steps) | the swept value, as played |
| `i`, `q` | (steps), or (steps × steps2) | averages |
| `shots_i`, `shots_q` | (reps, steps, measurements), with a second sweep one more axis | with `shots`, when a shot has more than one measurement |
| `si`, `sq` | (all shots) | the final measurement of every shot |
| `reads_i`, `reads_q` | (measurements, steps) | averages of every measurement of a shot |
| `win_i`, `win_q` | (windows, steps) | with `windows` |
| `shots_win_i`, `shots_win_q` | (reps, steps, windows) | the same for every shot |
| `reset_i`, `reset_q` | (reset rounds, steps) | averages of the reset's reads |
| `shots_reset_i`, `shots_reset_q` | (reps, reset rounds) without a sweep | the reset's reads of every shot |
| `round_i`, `round_q` | (averaging rounds, steps) | each round's own average |

For a trace, `x` is the start of each bin, `i` and `q` have one value per bin, and `dt` is the length of a bin.

`x` is what was played: times rounded to whole cycles and frequencies to the hardware's words.

## Exact rules

This is the description from the compiler's source. What it does not know is refused with its name, before anything plays.

{{gen sequences}}
