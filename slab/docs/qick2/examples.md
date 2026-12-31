# Examples

All of these are in `slab/docs/qick2/examples` and run in the emulator with `python3 NAME.py`. They are also tests (`slab/tests/test_qick2_docs.py`), so what is printed here is what they do now.

| Example | Shows |
|---|---|
| [`measurements.py`](#rabi-t1-and-ramsey) | sequence descriptions with sweeps |
| [`active_reset.py`](#active-reset) | feedback, from a description |
| [`traces.py`](#traces-and-weights) | the signal along the window; weights made from it |
| [`player_tables.py`](#blocks-loops-and-branches) | tables: long gate sequences, loops, branches |
| [`feedback.c`](#a-conductor-program-of-your-own) | a C program that measures, decides and acts |

## Rabi, T1 and Ramsey

    pi pulse at gain 0.0796 (planted 0.0800), T1 42.7 us (40.0), Ramsey fringe 0.500 MHz (0.500)

{{code slab/docs/qick2/examples/measurements.py}}

## Active reset

The qubit is prepared in e, read, flipped if the bit says e, and this twice. The first read finds it excited in 99 % of the shots, the second in 8 % (it decayed during the first read or was read wrongly), and the final measurement in none of the 300.

{{code slab/docs/qick2/examples/active_reset.py}}

## Traces and weights

`decimated` asks for the signal along the window. The difference between the traces of e and g, conjugated, is the matched filter. Used as weights it also turns the signal onto I, so that one threshold on I separates the states.

{{code slab/docs/qick2/examples/traces.py}}

## Blocks, loops and branches

The first part plays 1000 random gates from four pulses, one every 16 cycles (29 ns). They are one block and take one command. The second part counts a loop and then branches on a result bit.

{{code slab/docs/qick2/examples/player_tables.py}}

## A conductor program of your own

    bits [1, 0, 0, 1] -> pi pulses at [1400, 13400] cycles; flags: False

The π pulses come exactly 1400 cycles after the start of their round, in the two rounds whose bit was 1.

{{code slab/docs/qick2/examples/feedback.c}}

The Python side compiles it, fills the tables and runs it:

{{code slab/docs/qick2/examples/feedback.py}}

On a board the same tables go in with `Qick2Core.load_tables`, the template with `ro_template` and the program with `cond_load` and `cond_run`; see the [Python reference](python.md).

## Larger programs in the repository

| What | Where |
|---|---|
| Any measurement from a description | `slab/board-tests/qick2/sw/s3_seq.c`, compiler `qick_lib/qick/qick2/seq.py` |
| Benchmarking, T1, T2 and echo on many qubits at once | `slab/board-tests/qick2/q2t29_lanes.py`, `sw/s3_lanes.c` |
| Benchmarking with every sequence streamed | `q2t21_rb.py`, `sw/s3_rbstream.c` |
| Reset decided by the player | `q2t22_reset.py`, `sw/s3_rounds.c` |
| The conductor following a drifting qubit | `q2t28_track.py`, `sw/s3_track.c` |
