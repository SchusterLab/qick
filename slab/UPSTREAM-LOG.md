# Log for the QICK maintainers

What the Schuster lab fork has found, fixed and designed that the QICK collaboration
(Fermilab and others) would want to know. Kept so that an update can be sent at any time.
One entry per item; newest findings are added at the top of each section. Nothing here has
been reported upstream unless the entry says so.

**Plan (lab head, 2026-11-29):** keep this list complete during the current campaign and
send it to the maintainers when the campaign is done. Every bug found in the existing
firmware and libraries is to be reported, whether or not the fork has a fix. The new
firmware designs are not necessarily offered as pull requests; they are listed here for
information. Sending is the lab head's step.

Status words: **board** = seen or run on hardware; **sim** = reproduced in simulation of the
RTL; **model** = shown in a model or by reading the code only; **open** = not understood yet.

Each entry: what, how we know, where the fix or evidence is, and whether it could be a pull
request as it stands.

## Bugs and issues in the existing firmware and library

| # | Item | Status | Where | Upstream-ready? |
|---|---|---|---|---|
| B22 | **RF-board bias DACs (DAC11001A, ZCU216 box): `CONFIG1` = 0x004E00 sets LDACMODE = 1 (update on an LDAC falling edge) while the main board ties every LDAC pin to ground** (schematic sheet 4). The data sheet (SLASEL0B §8.5.3.2) asks for LDACMODE = 0 with LDAC grounded. The outputs do follow software, so the part evidently updates, but how it does so in this mode is undocumented. Suggested value 0x000E00 (asynchronous, SDO on, enhanced THD, 20 V span). Related: every library start writes 0 V to all eight outputs (`BiasDAC11001.__init__`), DAC-CLEAR-DATA is left at code 0 (-10 V), and the temperature calibration that some data-sheet INL/DNL limits assume is never run. | model | `lab/qick2-bias`: `slab/notes/qick2-bias-realtime.md` sections 1.2 and 5 | Yes, small library change; needs a check on one box |
| B23 | **`spi.send_m` raises chip select without waiting for the frame to leave**, and `receive()` reads the RX FIFO without waiting for the transfer. With the bias SPI at 6.25 MHz (`C_SCK_RATIO` 16 on 100 MHz) a 32-bit frame takes 5.12 us; it works because Python is slower. Any faster caller would cut frames short. Fix: poll SPISR (TX empty, RX occupancy) before restoring SSR and before reading. | model | `qick_lib/qick/drivers/hardware.py:159-224`; `lab/qick2-bias` note section 1.2 | Yes |
| B19 | **`axis_signal_gen_v6`: idle "hold last value" holds the wrong sample.** With the steady-value option set to "last", the output held between pulses is a sample from the word before the last one, not the final sample. | sim, and read in the code: `last_r` is updated on `en_la` (`signal_gen.v:326`) but the output is gated by the one-clock-later `en_la_r` (`:381`), so the register stops one clock early | `lab/qick2-generator`: `slab/notes/qick2-generator.md`, `slab/sim/qick2_generator/` | Likely a one-line fix (update on the delayed enable); not yet made or tested |
| B20 | **Generator control blocks hang on short pulses; the library's 3-cycle minimum comes from the interpolated generator only.** The v6 control block plays 2-cycle pulses back to back and hangs on 1; the int4 block hangs on 2 because its count compare reads the previous pulse's length. The library applies 3 to every generator. | sim | `lab/qick2-generator`: `slab/sim/qick2_generator/run_ctrl.sh` | Library: allow 2 on v6. RTL: a new issue stage would allow 1 |
| B21 | **`axis_signal_gen_v6`: arbitrary-envelope pulses reach half of full scale**, and the two truncations bias the output by 0.5 to 1 LSB downward. Costs 6 dB of range on envelope pulses. | model | `lab/qick2-generator`: `slab/notes/qick2-generator.md` section 1.7 | Design note; a fix changes amplitudes, so as an option |
| B14 | **Readout buffers drop triggers silently.** The accumulated buffer (`avg.sv`) ignores a trigger that rises before it is back in `TRIGGER_ST`: spacing under L + 4 readout cycles (decimated buffer `buffer.sv`: L + 2), and one cycle more for the tProc-to-readout quantisation (at 13.57 readout cycles for L = 10, 8 of 12 triggers were stored). The open window is not affected; the lost one leaves no entry, so every later result shifts by one and the last is stale. No flag or window counter exists (the AXI registers read back only what was written). The library warns only when a trigger is before the previous window's nominal end (`asm_v2.py:1101`), not within the re-arm time, and does not raise. Same RTL in `axis_weighted_buffer`. | sim | `lab/readout-limits`: `slab/notes/readout-limits.md`, `slab/sim/readout_limits/` | Library check: yes. Sticky busy flag and window counter: as an optional firmware change |
| B15 | **Streamer overflow check misses overwrites during the transfer.** `DataStreamer` checks unread entries against the buffer size using the shot counter read *before* the DMA; the tProc keeps writing during the transfer and can overwrite the oldest unread entries before they are read. The check also uses `readouts[0]['avg_maxlen']` for every channel, and "data size mismatch" / "got too much data" in `finish_round` are logged, not raised. Memory wrap itself is silent in the RTL (simulated). | model (race), sim (wrap) | `lab/readout-limits`: `slab/notes/readout-limits.md` section 4 | Yes: re-read the counter after each DMA and raise; per-channel size |
| B16 | **Feedback can read a stale result silently.** `read_input` (`DPORT_RD`) returns whatever the tProc input register holds; if the wait after the window is too short (latency about 70-90 ns, varying about 10 ns through the 100 MHz crossing, estimated), it is the previous window's value. The input register has a "new" bit (`qick_processor.sv:261-262`) that the library never uses. | model | `lab/readout-limits`: `slab/notes/readout-limits.md` section 5 | Yes: a wait-on-new macro with a timeout |
| B17 | **Readout reconfiguration inside an open window is unchecked.** `send_readoutconfig` takes effect at the DDS about 10 readout cycles after its time whether or not a window is open, and the decimating FIR mixes old and new settings for about 48 ns (119 taps). Neither the firmware nor the compiler relates configurations to windows. | model | `lab/readout-limits`: `slab/notes/readout-limits.md` section 2 | Compiler check: yes |
| B18 | **DDR4 buffer can lose samples silently under back-pressure**: the writer deasserts `tready` when its FIFO is full but the broadcasters in front have `HAS_TREADY = 0`. Not expected at one channel's rate. | model | `lab/readout-limits`: `slab/notes/readout-limits.md` section 6 | Sticky overflow bit: minor |
| B1 | **tProc v2: stale push after a core restart.** The dispatcher push registers (`c_fifo_*_push_r`) are cleared only by the hardware reset, not by a core reset. Stopping and restarting the core while a push is held puts the old program's entry, with its old time, at the head of the new program's queue. In simulation the restarted program produced no readout triggers for 20 us. Likely trigger in practice: an aborted acquisition followed by the next program. Whether the library's reset sequence can reach it is being checked. | sim | `lab/lean-pilot`: `slab/notes/lean-pilot.md`, `slab/verify/tproc-queue/sim/` | Fix in progress (clear the registers on core reset) |
| B2 | **tProc v2: double dispatch on trigger and data ports.** If time stops in the cycle after an entry is dispatched, the entry is dispatched again later (two data pulses for one entry in simulation). | sim | `lab/tproc-late-flag`: `slab/notes/tproc-late-flag.md` | Yes: one-line change to the FIFO read enable |
| B3 | **tProc v2: late entries are dispatched silently.** An entry that reaches the head of its queue after its time is played at once with no indication. Seven ways to get there were found (pushed under 10 time-clock cycles ahead, two entries on a port closer than 3 cycles, behind a later-timed entry, core pause, time stop, time jump, wave port not ready). | sim | `lab/tproc-late-flag` (sticky `LATE_FLAG`, register 9, revision 30; library raises per round) | As an optional parameter, yes |
| B4 | **tProc v2: lost pushes are silent.** With the "do not pause" configuration bit a push into a full queue is dropped with no indication. The lab IP adds sticky lost-push flags and a guard margin (`FIFO_GUARD`). Note: a model proves upstream's pause logic lossless when pausing is on, so the lost readouts first seen on a lab board are not explained by that logic; B1 is a candidate. | board (flags), model (proof) | `main`: tProc revision 29; `slab/NOTEBOOK.md` 2026-11-25 | Flags: yes. Cause of the original symptom: open |
| B5 | **Library: spurious first measurement.** `prepare_round` armed the readout buffers before resetting the tProc, so a trigger left high by a stopped program was captured. The fork resets the tProc first. | board | `main` (`slab/CHANGES.md`) | Yes |
| B6 | **Phase resets are not deterministic unless issued on a common period of the clocks** (28 tProc cycles with the standard ZCU216 clocks). The fork adds `TIME_SYNC_PERIOD` to the firmware and compile-time checks and helpers to the library. | board | `main` | Possibly, as an option |
| B7 | **RF board library: `RFQickSoc216V1` links a readout on ADC tile 0 to the wrong card and fails for tile 3.** | model (read from the code, exercised against a fake) | `lab/box-detect`: `slab/notes/box-detection.md` | Needs a look by someone with a box |
| B8 | **Stock RF-board image drives the RF-board pins from bitstream load**, also on a bare ZCU216. The lab image gates them (high-impedance until software enables them and the board is detected). | model | `lab/box-firmware` | Design suggestion |
| B9 | **Full-speed generator output has a floor at small gain on an RF-board ZCU216** (about 0.0023 of full scale for gain registers 1 to about 40; follows the pulse's phase and sign; absent at gain 0). Not in the digital generator (at most about 1 LSB there). Hypothesis, untested: the DAC's mid-scale transition at every zero crossing; the RF-DAC decoder mode (max linearity) or a DC offset would test it. | board, open | `qick_lib/qick/LAB_RELEASE.md`; `slab/NOTEBOOK.md` | Question for the maintainers: seen elsewhere? |
| B10 | **Generator gain is truncated toward zero** by the library (a requested gain below one register step becomes 0) and the product is truncated, not rounded, in `signal_gen.v`. Small effect; noted while chasing B9. | model | `firmware/ip/axis_signal_gen_v6/src/signal_gen.v:367-376` | Minor |
| B11 | **A run-time sample-rate override on the DAC tile that clocks the tProc core may leave the core in reset** (its reset is tied only to the processor reset). Suspected from the block design; not tested. | open | `lab/clock-plan`: `slab/notes/clock-plan.md` | Needs a board test |
| B12 | **RF board filters, library 0.2.432 to 0.2.447:** every filter request fell back to bypass. Fixed upstream in 0.2.450; listed for completeness. | board | `slab/NOTEBOOK.md` | No action |
| B13 | **RF In card gain: the QICK box paper's figure is 14 to 18 dB below a data-sheet budget at 2 GHz and 25 to 29 dB below at 7 GHz** at equal attenuator setting. The schematics show no hidden loss. The slope is plausibly ADC roll-off and trace loss; the flat part is unexplained. | open | agent board thread (not in the repository) | Question for the maintainers: how was the figure's input level referenced? |

Practical notes that may belong in upstream documentation:
- **Readout aliasing on the RF In card.** With the ADC at 2457.6 MS/s, inputs at other
  Nyquist zones fold onto the readout frequency (for 6950 MHz: 5338.0 and 7795.6 MHz). On
  one setup the folded band dominated the noise until the card's high-pass was set within
  about 0.4 GHz below the readout band. `qick.freqplan.ro_aliases` lists them.

## Found in other projects built on QICK (different maintainers)

| # | Item | Status | Where | Ready to send? |
|---|---|---|---|---|
| X1 | **spinQICK (HRL) crosstalk block: the sum of channel and neighbour terms wraps instead of saturating.** | model (read from the code, not simulated) | `lab/qick2-spin`: `slab/notes/qick2-spin-needs.md` | Needs a simulation first |
| X2 | **spinQICK (HRL) crosstalk block: neighbour terms appear to arrive one fabric clock (2.3 ns) after the channel's own sample.** Not checked against their block design, which was not accessible. | model, uncertain | same | Needs a simulation and their project files |
| X3 | **RISC-Q core (University of Maryland): misaligned loads and stores neither trap nor work.** A word load at address+1 returns the aligned word shifted; a misaligned store loses its upper bytes. The RISC-V specification allows a trap or a correctly handled access, not silent wrong data. Found on 2026-11-30 with the official architecture tests and directed programs on the generated Verilog; Ibex splits the access correctly and PicoRV32 traps. Not reported to the authors (the lab head's call). Details: `lab/qick2-conductor`, `slab/notes/qick2-conductor-cores.md` |  |  |  |

## Tools added in the fork that upstream might want

| Item | What | Where |
|---|---|---|
| T6 | xsim bench of the readout buffers' capture FSMs with a tProc-clock trigger through the 2-flop synchroniser: trigger spacing, overlap, wrap, latency at every clock phase. About a minute to run. | `lab/readout-limits`: `slab/sim/readout_limits/` |
| T1 | `qick.freqplan`: where images land, which inputs alias onto a readout, bad frequency ranges, comparison of clock plans. Works from a saved board description. | `main`: `slab/notes/freqplan.md` |
| T2 | Lean model of the tProc dispatcher queues with random counterexample search, proofs, and replay of model-generated runs against the RTL in xsim (400 runs agree cycle for cycle). Found B1 and B2. | `lab/lean-pilot`, `lab/tproc-late-flag` |
| T3 | QICK box detection: one firmware and one class for boxes and bare boards; read-first probe of the daughter cards; firmware build ID readable from software. Not yet run on hardware. | `lab/box-detect` |
| T4 | Weighted readout buffers with a weight-loading DMA; larger program and buffer memories as build presets. | `main`, `lab/box-firmware` |
| T5 | Lab version numbers (`<upstream>.<lab>`), release notes and a firmware manifest shipped in the package. | `main`: `slab/README.md` |

## New designs and the reasoning behind them

| Item | What and why | How it fits with existing QICK | Where |
|---|---|---|---|
| D1 | **Integer clock plan.** One base clock B = 7.68 N MHz from the standard 245.76 MHz reference; DAC 32 B, ADC 8 B, generators 2 B, readouts B, tProc time 1.5 B. The repeat pattern of the clocks drops from 28 tProc cycles to 3; changing N from software (39, 37, 38) moves spurs so that 96 to 98 % of 5 to 8.5 GHz is clean in at least one plan. Costs: interpolated generators lose the 0 to 6.88 GHz setting; with DAC = 4 x ADC rate the DAC image of every tone folds onto the readout frequency and must be filtered. A study; first build in progress. | Same converters, same IPs, one bitstream; an option in the lab design generator | `lab/clock-plan`: `slab/notes/clock-plan.md` |
| D3 | **New full-speed generator (`axis_sg_b_v1`).** Every sample computed from absolute time (no phase accumulator), own quarter-wave sine table with a correction, envelope in UltraRAM. 51 DSP and 10 RAMB36 per channel against 83 and 32 or more; a new pulse on any clock; full scale; no rounding bias; meets 599.04 MHz out of context with +169 ps; bit-exact against a Python model. Not yet in a bitstream. | Same ports as `axis_signal_gen_v6`; takes the same tProc wave word; an option in the lab design generator | `lab/qick2-generator`: `slab/notes/qick2-generator.md` |
| D2 | **QICK II sequencer (draft).** The tProc cannot drive all DACs at full rate because one core pushes every pulse. Proposal: per-channel schedule players, RISC-V conductor(s) programmed in C with the standard toolchain, one absolute time base with phase = frequency x time, sticky late/lost flags everywhere, declarative sequences for users, a Lean model as the reference for emulator and firmware. Draws on RISC-Q (UMD), QubiC (LBNL) and the QICK generators and readouts; a credit map is being prepared. | Intended to sit beside tProc v2 first, reusing the generators and readouts until a new generator beats them | `lab/qick2-design`: `slab/notes/qick2-sequencer.md` |

## Sent upstream

Nothing yet.
