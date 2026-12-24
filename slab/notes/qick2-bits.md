# QICK II: readout results straight to the players

Status: 2026-12-24. Option `[player] bits = true` (block `q2_bits`, region 4), off by default. Off after a load too, until
its CTRL register is written. Labels: **simulated**, **measured** (board), **est**. Not yet run on a board.

## What it does

A block that ends in a decision (`Lookup`) can branch on a readout without the conductor.

- **Direct bits.** A feedback window (tag bit 15 or 14 set) writes its bit into result bit `tag[3:0]` of every
  player.
- **Second threshold.** Each readout has a second threshold, one for all its templates. A window with tag bit 13
  also writes `I >= THR2` into result bit `tag[12:9]` (players and the conductor's word): three classes of one
  window.
- **Derived bits.** Four entries. Each has a mask of result bits and waits until the readouts have written all
  of them. It then writes one bit: their parity, or whether at least n are 1 (majority, AND, OR).

The conductor's result word and its own bit writes (`q2` command op 6) work as before.

    q2.threshold2("ro0", thr2)
    q2.bits_config(direct=[0, 1, 2], second=True,
                   derived=[dict(bits=[0, 1, 2], out=12, parity=True), dict(bits=[0, 1, 2], out=13, at_least=2)])
    tb.block([], length=400, next=Lookup((12,), (idle, flip)))

Rules:
- A decision reads its bits 24 G before its block ends. Bits must have been written since that iteration began; if not, the
  player sets **stale** and takes the entry for 0. So start the block before the window ends.
- Derived entries take readouts' bits only, not the conductor's and not other derived bits. A bit that comes twice before
  its entry is complete sets a flag (`q2.bits_repeated()`), as after a dropped window.
- At most 16 readouts; 4 bits per decision (as before).

## Latency (simulated, whole core at 537.6 MHz)

| Decision on | Window end to conditional pulse, system time | Last ADC word of the window to first DAC word, at the core's ports |
|---|---|---|
| a readout's bit, or both its bits | **56 G = 104 ns** | **107 G = 199 ns** |
| a derived bit (parity, majority, any, all) | **60 G = 112 ns** | **111 G = 206 ns** |
| through the conductor (`s3_reset.c`, `qick2-top.md`) | 198 G = 368 ns (**measured** on a board) | 233 G = 433 ns |

One G less or more depending on where the window ends in a readout clock (54 to 60 G seen, in steps of 2 G).

Where the 107 G go (each within 2 G): readout and threshold 24 G, to the player's bit register 8 G (derived bits 5 more), the
decision's lead before the block ends 24 G, generator and DAC sum 51 G.

**What is estimated.** The table contains everything between the converters' digital ports. It does not contain the converters
(their latency depends on tile settings) and cables. On the board, feedback through the conductor took 198 G where the emulator
said 170 G. Two parts can explain that:
- The emulator counts too few cycles for the conductor: in this bench a command took it 130 G in the RTL and 98 G in the
  emulator. The bits path has no conductor, so this part cannot appear here.
- Anything outside the simulated logic. If all of the 28 G were that, a direct bit would take about 84 G = 156 ns on the
  board (**est**, upper end). `q2t20_bits` measures it.

## Checks (simulated)

- `slab/sim/qick2_bits/bits_bench.py`: `q2_bits` with random windows from four readouts, up to four in one cycle, against
  the emulator's rule: 23k writes per player equal; 14 of 14 mutants caught.
- `run_core.py`, case `bits`: the whole core with DAC-to-ADC loopback. 64 rounds of three windows with random
  levels, four kinds of decision, the decision moving in steps of 2 G from too early to late. DAC words, the time and value of
  every result bit at the players, the stale flags and the time of the first fault equal the image emulator's (`top_emu`).
  This bench corrected the emulator, which first had the bits 3 G too early.
- Board test: `q2t20_bits` (dry run only so far, on the image below: passes).

## The test image `g1-bfg1-branch`

The two channels of `g1-bfg1-stream` with conductor streams, eight frames and result bits. For q2t17 to q2t20.

| | |
|---|---|
| Setup / hold / bus skew | +0.022 ns / +0.004 ns / met, no violation (routed) |
| Worst setup path | in player 0, a frame's sum of increment and rate |
| Size | 60.7k LUT (14.3 %), 100 RAMB36, 48 UltraRAM, 168 DSP; `q2_bits` 536 LUT, a player with frames and streaming 6.7k |
| Source commit | in the bundle's `build.json` |
