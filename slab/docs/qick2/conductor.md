# Conductor programs

A conductor program is one C file with a `main`. Most measurements do not need a new one: the general program `s3_seq.c` plays any [sequence description](sequences.md). Write one when the next step depends on results in a way that program does not know.

## Build and run

    firmware/qick2/sw/build.sh OUT PROGRAM.c 16 -I IMAGE_DIR

This gives `OUT.hex`, one word per line. `IMAGE_DIR` holds the image's `q2_build.h`, with the number and name of every tone and readout, so the program is built for one image. There is no operating system and no floating point; 16 KB hold the program, its data and the stack.

In the emulator: `Q2Emu(desc).run_conductor(words, params=[…])`. On the board: `cond_load(words)`, `cond_params([…])`, `cond_run()`.

## Habits that keep a program on time

1. **Take the time once, then add.** Read `q2_time()` at the start, add a lead, and give every pulse and window a fixed distance from there. A program that reads the clock again and again puts its own speed into the experiment.
2. **Send early.** A start must reach its player 24 G cycles before its time, and a window its readout 38. The general program sends 3000 cycles (5 µs) ahead.
3. **Do not send too early either.** A player holds 8 waiting starts and a readout 4 or 16 windows. One more is dropped and flagged.
4. **Give a decision enough time.** Through the conductor, about 200 cycles from the end of the window to the pulse is the least a bare program needs. Real ones need more: the general program allows 600. The flag shows whether it was enough.
5. **Add `Q2_PLAYER_OFFSET`** to times given to players. Windows take the system time directly.
6. **Windows start on even times.**

## Which windows give bits

The tag of a window says where its bit goes:

| Tag | Effect |
|---|---|
| `Q2_TAG_LAST \| n << 4` | into bit 0 of the result word, and the word is complete: `q2_wait_result` returns |
| `Q2_TAG_BIT \| b` | into bit *b*; more windows follow for this word |
| `p` (top bits 0) | nowhere; row *p* of the averager |

After `q2_wait_result`, `q2_ack` frees the word for the next result.

## Talking to the computer

- `q2_mark(x)` sends a number to the computer. The usual sequence is the start time first and `0x80000000 | shots` at the end.
- `Q2_PARAMS(Q2_RAM_BYTES)[k]`, k = 0 … 63: numbers the computer wrote before the run.
- `q2_mode()`: one more number, given with `cond_run(mode)`.

## The header, complete

{{gen header}}
