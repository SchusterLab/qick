# Which firmware line each item belongs to

Proposal, 2026-12-07, for the lab head to correct. Entry numbers refer to
`slab/UPSTREAM-LOG.md` (B, T, D) and `slab/IDEAS.md` (A, C, F, H).

The three lines (IDEAS F11): (1) stock plus bug fixes, checked on a board before anything is
offered upstream; (2) the lab fork, the lab's default; (3) the prototype (QICK II).

## Rule used

- **Line 1** takes a change only if stock is wrong or unsafe without it, the change is small,
  and behaviour with default settings stays what stock users expect. A fix that needs a new
  setting ships with the setting off.
- **Line 2** takes anything that changes a default, adds an interface or a block, or costs
  noticeable logic. Line 2 contains all of line 1.
- **Line 3** takes anything that needs every block to follow a new rule, or a different
  architecture.
- An item weighed by **risk**: what it touches, what can fail, how it is verified. Not by how
  long it takes.

## Line 1: stock plus fixes

| State | Items |
|---|---|
| In the line-1 image (built, not yet run on a board) | B1 stale push after restart; B2 double dispatch; B5 spurious first measurement; B9 small-gain floor (dither-only stage, off unless enabled); B23 SPI chip-select timing; B27 GPIO chip by label; B28 `set_volt` error; B29 start slip (fixed-latency crossing); the PFB v4 build fix |
| Fix exists on a lab branch, to port | B7 readout linked to the wrong card |
| Small fix, not written | B25 chip-select register at start; B35 vendored clock helper; B36 wrong signal names; a lock on the shared daughter-card bus; converter values re-read instead of cached |
| Fix not written, touches RTL | B15 streamer overflow check; B19 hold-last holds the wrong sample; B20 hang on short pulses; B24 dynamic readout stall |
| Fix would change timing or output values, so ask the maintainers first | B10 gain truncation; B21 envelope half scale; B22 bias DAC update mode; B31 weighted-buffer default weights; B32 two-sample window offset |
| Library warning only | B30 late first entry after a short `final_delay` (warning; error on request) |
| Only if the board test confirms it, and then as an option that is off by default | B34 start-to-start timing: start-on-grid for software starts |
| Report or question, no change proposed | B3, B4 silent late and lost entries; B6; B11; B12; B13; B14; B16; B17; B18; B26; B33 |
| Wait for a board check | B37 attenuator resets and expander bit order |

## Line 2: lab fork

- Flags for late and lost entries (B3, B4; A2, F9).
- Start on the clock grid as the default (B6), then the coincidence detector and the staged
  multi-tile sync work (F14).
- RF-board pin gate (B8) and box detection (F1); triggers on a bare board (F2).
- Full DAC output stage: offset, test codes, the other dither shapes; dither on by default
  for RF outputs (F7, F13).
- Phase reference choice per generator and readout (F12); the settings report and strict
  dispatch (F13).
- Board state: get, dump, diff, records of last writes, leave-as-is at start, later set and
  restore and clock read-back (F15).
- Weighted buffers with weight loading and larger memories (T4); whole-experiment capture,
  step 1 (A31).
- Integer clock plan as a build option (C1, D1); frequency planning functions (C3, T1).
- The new generator beside the stock one, as an experimental build variant (A12, D3).
- Lab version numbers, manifest and release notes (F3, F4, F5).

## Line 3: prototype

- Per-channel sequencing at full rate, the conductor, the players (A1, A13, D2, A22, A26).
- Every late or lost event flagged as a rule; overlap an error (A2, A27); the emulator as a
  first-class part (A4); the model and proofs (A14).
- New generators and readout (A12, A23, A24); chirps and parametric sweeps (A19).
- Read-back of live state for every block and device; hardware copies of write-only
  settings; no remote-object layer (F15, F16).
- Multi-tile sync built in from the start (F14).
- Real-time bias control (A21); locking modules (A30); full capture (A31); the multiplexed
  readout niche (A32); expansion ports (H2).
- The configurator (F6); large memories in UltraRAM (C2).

## Open points

- B9 on line 1: dither is off unless enabled there, on by default for RF outputs on line 2.
  The recommendation to the maintainers is on by default.
- B3 and B4 are reported from line 1 but fixed only on line 2, because the fix is a new
  flag, not a correction. If the maintainers want the flags, they move to line 1.
- Items in "ask the maintainers first" stay out of the line-1 image until they answer.
