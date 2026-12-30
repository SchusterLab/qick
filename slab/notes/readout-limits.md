# Readout chain of today's QICK: timing limits and failure modes

2026-11-29. Branch `lab/readout-limits`. Question from Dave: "readout is another
thing that may have timing constraints, if we do many very fast readouts we can
have buffer overflows or timing issues." Plus, later in the same study: what
trace capture ("oscilloscope mode") exists today and what a QICK II trace mode
would cost. The results feed properties R1-R10 of
`slab/notes/qick2-properties.md` (branch `lab/qick2-design`) and
`slab/UPSTREAM-LOG.md`.

Designs studied: `firmware/projects/qick_tprocv2_216_standard` (stock ZCU216,
tProc v2) and the lab variant `firmware/projects/slab_tprocv2_216` (same design
with `axis_weighted_buffer` v1.3 in place of `axis_avg_buffer` v1.2; the capture
FSMs `avg.sv` and `buffer.sv` are the same files apart from comments).
Library: `qick_lib/qick` on `main` at `8eaf061f`.

How each statement is known: **read** = from the RTL or library source;
**sim** = reproduced in xsim with the bench `slab/sim/readout_limits/` (RTL of
`avg.sv` and `buffer.sv`, tProc-clock trigger register, 2-flop synchroniser,
ideal clocks at 430.08 / 307.2 MHz); **est** = estimated from the sources and
data sheets, not measured. Nothing here was run on a board.

## The path, in one picture

    tProc dispatcher            readout clock 307.2 MHz (clk_adc2)                     PS clock 100 MHz        tProc core 215 MHz
    port_trig_r (430.08 MHz) -> 2-FF sync -> avg.sv FSM -> BRAM (2**N_AVG x 64 b) -> data_reader -> DMA -> PS DDR (host path)
                                         \-> buffer.sv FSM -> BRAM (2**N_BUF x 32 b) -> data_reader -> DMA
                                 avg.sv write -> 16-deep async FIFO -> axis_clock_converter -> qproc_inport_reg (feedback path)
    ADC -> RFDC -> axis_dyn_readout_v1 (DDS x input, FIR /8) -> broadcaster -> buffer   (readouts 0, 1)
    ADC -> RFDC (/2) -> axis_pfb_readout_v4 (64-ch PFB, 8 outputs)  -> broadcaster -> buffer   (readouts 2-9)

## 1. Trigger from the tProc to the buffer

- Readout triggers are tProc v2 trigger ports 10-19, one per buffer
  (`bd_2023-1.tcl:2441-2450`); port 8 is the MR buffer, port 9 the DDR4 buffer.
  Each is a flop on the tProc time clock (`qproc_dispatcher.sv:370-383`),
  cleared by a time reset. **read**
- It enters the readout clock through a plain 2-flop synchroniser
  (`avg_buffer.v:130`, `synchronizer_n.vhd`); the clock groups are declared
  asynchronous in `timing.xdc`. The buffers are level-sensitive: the FSM
  leaves `TRIGGER_ST` in the first readout cycle that sees the synchronised
  trigger high (`avg.sv:155-159`). **read**
- Latency: window sample 0 is the readout sample 3 readout cycles after the
  readout clock edge that follows the tProc edge setting the trigger (2 for
  the synchroniser, 1 for `TRIGGER_ST`). Measured at all 28 phases of the
  common period: always +3. **sim**
- Quantisation: with the standard clocks 28 tProc cycles = 20 readout cycles,
  so the tProc edges fall at 7 distinct phases of the readout clock
  (0.465 ns apart). The window start is therefore deterministic but quantised
  to one readout cycle (3.26 ns): the error against continuous time depends
  on the trigger time modulo 7 tProc cycles, the same in every shot.
  **read + sim** (ideal clocks).
- Jitter: the two clocks come from one reference, so their phase is fixed
  after lock but set by routing and PLL phase, which differ per build and per
  power-up. If one of the 7 phases lands within the synchroniser flop's
  setup/hold window (tens of ps), triggers at those times start the window one
  readout cycle early or late at random. So: deterministic to one readout
  cycle in general; for 1 in 7 trigger phases on some builds it can be random
  by one cycle. **est** (this cannot be simulated in RTL; it needs a board
  test sweeping the trigger time by single tProc cycles).
- PFB readouts: the PFB's output is valid one clock in 8 (38.4 MS/s on a
  307.2 MHz clock). A window starts at the first valid sample after
  `TRIGGER_ST`, so a one-cycle shift moves the start by a whole PFB sample
  (26 ns) when it crosses a valid strobe. **read**
- A trigger left high when the buffer is armed is captured at once (B5, fixed
  in the fork's `prepare_round`; `slab/sim/avg_rearm/`).

## 2. Readouts: reconfiguration, filter settling

- `axis_dyn_readout_v1` (readouts 0, 1) takes its configuration (frequency,
  phase, phase reset, output select) from the tProc's wave port through a FIFO.
  `ctrl_dyn_ro_v1.sv:211-216` pops a new configuration in `READ_ST` and holds it
  `nsamp - 1` cycles in `CNT_ST`; the library sends `nsamp` = 3
  (`asm_v2.py:2377-2386`), so a configuration takes effect about 3 + 7
  pipeline cycles after it leaves the tProc queue. It is applied to the DDS at
  once, whether or not a window is open. Nothing in the readout or buffer knows
  about windows. **read**
- The library does not check `send_readoutconfig` times against open windows
  (`asm_v2.py`, class `ConfigReadout`); a configuration landing inside a window
  changes frequency or phase in the middle of that measurement, silently.
  **read**
- The DDS phase is `freq * cnt_n + phase` with a free-running sample counter,
  so a frequency change is phase-coherent and does not by itself glitch; but
  the decimating FIR after the mixer (119 taps at 2457.6 MS/s, decimation 8,
  core latency 67 cycles, `fir_compiler_0.xci`, `fir.coe`) mixes old and new
  settings for one impulse response: about 48 ns = 15 output samples. For
  back-to-back windows with different frequencies on one readout, the new
  configuration must reach the mixer at least the FIR's span before the next
  window's first sample enters the buffer; that is, it must be sent about
  (FIR latency + span + pipeline) = 0.3 us before the trigger time (both
  measured in tProc time, since the trigger itself is compensated by the user's
  `trig_time`). **est** (from the core settings; not simulated: the FIR and
  DDS are Xilinx cores).
- PFB readouts (`axis_pfb_readout_v4`, readouts 2-9) are configured by the PS
  over AXI (`AxisPFBReadoutV3.set_freq_int`), not by the tProc: there is no
  reconfiguration between windows inside a program at all. **read**

## 3. The averaging buffer (`avg.sv`, `buffer.sv`)

Accumulated buffer FSM (`avg.sv:147-177`): `START -> TRIGGER -> AVG (L valid
samples) -> QOUT -> WRITE -> WAIT_TRIGGER (until the trigger is low) -> TRIGGER`.
Decimated buffer FSM (`buffer.sv:103-130`): `TRIGGER -> MEMW (L valid samples)
-> WAIT_TRIGGER -> TRIGGER`.

| Question | What the RTL does | How known |
|---|---|---|
| Trigger while a window is open | Ignored. The open window is completed unchanged (exactly L samples, same first sample); the second trigger produces no entry. If it is still high when the FSM reaches `WAIT_TRIGGER`, it is waited out and still produces nothing. No flag, no counter. | sim (case a) |
| Triggers whose pulses overlap (spacing below the width, 10 tProc cycles by default) | Merge into one pulse at the tProc output; one window. | sim (case a, s < 10) |
| Minimum spacing of trigger rising edges, accumulated | L + 4 readout cycles after synchronisation. Because the tProc-to-readout quantisation varies by a cycle, a tProc spacing between L + 3 and L + 4 readout cycles loses every other trigger (case b, 13.57 cycles for L = 10: 8 of 12 stored). Safe rule: spacing >= L + 5 readout cycles, and >= width + 3. | sim (cases a, b) |
| Minimum spacing, decimated | L + 2 readout cycles (+1 for quantisation). | sim (case f) |
| Minimum gap between windows | 4 readout cycles = 13 ns (dyn readouts). For PFB readouts the gap is 4 clocks, under one 26 ns sample. | sim |
| Trigger held high longer than the window | One window; the next needs a falling edge. | sim (case d) |
| Shortest window | 1 sample. `LEN_REG` = 0 gives `len_r` = 2**32 - 1 (`avg.sv:191`): a window of 14 s, and the library does not refuse length 0. | read |
| Longest window | `LEN_REG` is 32 bits but the I and Q sums are 32 bits: full-scale input wraps above 65537 samples (213 us at 307.2 MS/s). The library warns above 2**16 (`qick_asm.py:1243`). Decimated: `LEN_REG` has N_BUF bits, so a length of 2**N_BUF or more is taken modulo 2**N_BUF. | read |
| Accumulated memory full | Wraps: address `ADDR_REG + k mod 2**N_AVG` (`avg.sv:197`); entry k overwrites entry k - 2**N_AVG. No flag, no readable write count. 20 windows into 16 entries: entries 17-20 at addresses 0-3. | sim (case c) |
| Decimated memory full | Wraps the same way, sample by sample (`buffer.sv:148`): 100 samples into 64, samples 65-100 at addresses 0-35. | sim (case f) |
| Indexing | Entry k is the k-th captured window since the buffer was armed (`config_avg` + `enable`), whatever readout program produced it; no time stamp, no window number. A lost trigger shifts every later entry by one. | read |
| Status registers | None. `axi_slv_avg_buf.vhd` reads back only what was written. | read |
| Edge counting (`PHOTON_MODE_REG`) | Counts rising crossings of I above `H_THRSH` after being below `L_THRSH` (hysteresis) inside the window, skipping an edge in the first two samples; one sample per clock, 64-bit count. Same trigger rules. | read (not simulated) |

The lab's weighted buffer adds a matched filter with its own trigger
compensation; its minimum spacing is the same L + 4 (simulated on 2026-11-26,
`slab/notes/weighted-readout.md`), and a trigger held high beyond L + 4 cycles
restarts the weights.

## 4. The path to the host

Accumulated data (`acquire`): `DataStreamer` thread on the board
(`streamer.py`). It starts the tProc, then polls the tProc's shot counter
(`get_tproc_counter`, an AXI read) in a busy loop; once `stride` new shots exist
(default 10 % of the smallest buffer: `0.1 * 2**N_AVG / reads_per_shot` shots)
it DMAs `newshots * reads_per_shot` entries per channel from address
`last_shots * reads_per_shot mod 2**N_AVG` and queues them. The main thread's
`poll_data` copies them into one int64 array for the whole round
(`qick_asm.py:2385-2405`). **read**

What limits sustained readouts per second: the time of one loop iteration
(Python, two AXI register writes per transfer, switch selection, DMA set-up
and wait, the queue, the GIL shared with the main thread, tqdm, and with Pyro
the network thread) against the 8192 entries of headroom per channel. With
about 0.5 ms per iteration the limit is near 10 M readouts/s per channel;
a 2-3 ms stall (garbage collection, a busy main thread) at one readout every
300 ns (3.3 M/s) already uses the whole 8192 entries. **est** (no board
measurement; this is the first number to measure).

When software reads too slowly:
- If the shots counted since the last read hold `>= 2**N_AVG` entries the
  streamer raises "Overflowed the averages buffer (... unread samples >= buffer
  size ...)" (`streamer.py:137`). **read**
- Not detected: the check is made against the counter read *before* the DMA.
  The tProc keeps writing during the transfer; if it wraps onto the oldest
  unread entries before the DMA reaches them, they are returned overwritten.
  With unread entries just below 8192 this needs only a few entries' worth of
  delay. **read** (race; not simulated)
- Not detected: the check uses `readouts[0]['avg_maxlen']` for every channel
  (`streamer.py:136`); harmless today (all N_AVG = 13), wrong with mixed sizes.
- Not detected: the streamer assumes exactly `reads_per_shot` entries per shot.
  A lost trigger (section 3, or B3/B4) shifts all later data by an entry and the
  last read returns an entry not yet written in this round (old data). The
  fork's lost-push flags catch the tProc-queue cause, not the buffer cause.
- Not detected: the shot counter is incremented after `wait_auto(final_wait)`;
  with `final_wait=None` and no wait in the body, the core increments it while
  the shot's windows are still in the future (the core runs ahead of the
  timeline), and the streamer reads entries not yet written.
- "data size mismatch" and "got too much data" are `logger.error`, not
  exceptions (`qick_asm.py:2399-2401`).

Per round: `prepare_round` resets the tProc, re-arms the buffers at address 0,
reloads data memory; the shot counter restarts. `acquire_decimated` checks
`length * trigs * reps <= 2**N_BUF` (`qick_asm.py:2263-2265`; the transfer
itself then refuses `== 2**N_BUF`, an off-by-one in the other direction) and
reads both buffers once after the round; `trigs * reps` accumulated entries
must be below 2**N_AVG or `transfer_avg` raises.

Readouts per round allowed (both designs: N_AVG = 13 on all ten buffers):
- `acquire`: unlimited per round if the streamer keeps up; at most 8191
  readouts per shot per channel; and on stock firmware at most 255 triggers in
  flight in the tProc queue (B4; the lab firmware pauses the core instead).
- `acquire_decimated`: `length * trigs * reps <= 2**N_BUF` samples, i.e. the
  trace memory (section 6).
- Host memory for `acquire`: the round array is `reps * reads * 16` bytes per
  channel (int64 I and Q): 10^6 shots x 10 readouts = 160 MB per channel on the
  board's PS. **read + est**

## 5. Feedback path

- Every accumulated result is also written into a 16-deep dual-clock FIFO
  (`avg_top.v:217-247`, full flag unconnected), read on the PS clock
  (100 MHz), then crosses to the tProc core clock in an `axis_clock_converter`
  and lands in `qproc_inport_reg` (`qproc_inport_reg.sv:48`), one register per
  readout (IN_PORT_QTY = 10), always ready (`axis_qick_processor.sv:587`). The
  register keeps the last value and sets a "new" bit (readable in the status
  register and usable as the `F` jump condition), cleared by the core. **read**
- Independent of the host path: the DMA reads the BRAM through a separate port;
  a stalled host reader cannot delay or drop feedback values. The FIFO cannot
  fill because the tProc side is always ready. **read**
- Latency after the window's last sample: 2 readout cycles to the write, then
  two asynchronous crossings, through 100 MHz and into 215 MHz: about
  70-90 ns, varying by about one 100 MHz period (10 ns) from shot to shot.
  **est** (the clock converter is a Xilinx core; not simulated). Upstream's
  tutorial (`docs/source/tutorials/04_Real_Time_Feedback.ipynb`) tells users to
  tune a `read_wait` empirically, starting at 0.1 us.
- `read_input` (`asm_v2.py:658-662`, `DPORT_RD`) reads the register whatever
  its age: too short a wait returns the previous window's value silently, and
  two windows on one readout before a read keep only the second. The library
  never uses the "new" bit. **read**
- Lost triggers (section 3) also starve the feedback path: the program reads
  the previous result.

## 6. Trace capture today (the "oscilloscope mode" question)

### Decimated buffer (`buffer.sv`, both buffer types)

One trace per trigger, stored back to back in a 2**N_BUF-sample BRAM, 32 bits
per sample (16-bit I and Q) after the readout's down-conversion and decimation.
In the lab firmware the trace is the *weighted* sample `y = x (wQ - j wI) / 2**16`
(default weights: x rotated by -90 degrees and halved).

| Readouts | Sample rate | N_BUF stock | Depth stock | N_BUF lab builds | Depth lab |
|---|---|---|---|---|---|
| 0, 1 (dyn readout) | 307.2 MS/s (3.26 ns) | 12 | 4096 = 13.3 us | 12; 14 (large weighted); 15 (plain large) | 13.3 / 53.3 / 106.7 us |
| 2-5 (PFB outputs) | 38.4 MS/s (26 ns), 19.2 MHz channel spacing | 10 | 1024 = 26.7 us | 10 | 26.7 us |
| 6-9 (PFB outputs) | 38.4 MS/s | 12 (IP default) | 4096 = 107 us | 12 | 107 us |

**read** (`bd_2023-1.tcl:2109-2190`, `component.xml`, NOTEBOOK 2026-11-26 for
the lab builds; rates from `ADC2_Sampling_Rate` 2.4576 GS/s, decimation 1 for
ADCs 0 and 2 and 2 for ADC 1, `DOWNSAMPLING` 8 and 32 in the drivers).

How the library uses it: `acquire_decimated` (`qick_asm.py:2215-2310`) arms
the decimated buffer at address 0 every round, runs the whole program, waits
for the shot counter, then DMAs `length * trigs * reps` samples and the
accumulated values. There is no averaging in firmware: averaging is across
rounds, in software, by keeping every round's array in a list and taking the
mean at the end (`_summarize_decimated`).

Why it is slow: one round per trace set, and every round is a complete
program run plus about 15 library calls (tProc reset, 3 per readout to arm,
data-memory reload, start, counter polls, two DMA transfers, clean-up, queue
check). On the board this is about 1-3 ms per round; through Pyro every call
is a network round trip, about 10-30 ms per round. A 1 us trace averaged
10^4 times therefore takes 10-300 s, against 10 ms of actual measurement.
**est** (not measured).

Why experiments cannot be kept separate: the memory holds `length * trigs *
reps` samples of one round, so separate sweep points (reshaped by
`_process_decimated`) fit only while their total is below 4096 samples (four
1 us traces at 307.2 MS/s). Beyond that the user must run one program per
point; nothing averages per point in firmware. A trigger beyond the memory
wraps silently onto the first trace (section 3), though `acquire_decimated`
refuses such a program in advance.

### MR buffer (`mr_buffer_et`, trigger port 8)

Input: the full-rate output (`m0_axis`, 8 complex samples per clock) of the
two dyn readouts only, through a 2-input switch (`axis_switch_mr`,
`bd_2023-1.tcl:2262-2264`): down-converted (product of input and DDS, or the
raw input or DDS by `outsel`) but not filtered or decimated, 2457.6 MS/s,
16-bit I and Q. Depth N = 10, NM = 8: 8192 samples = 3.33 us. Armed by
`arm_mr(ch)` (switch, disable, enable); the first trigger records until full,
later triggers are ignored until re-armed; `get_mr()` DMAs the whole buffer
(the first 8 samples are stale on v1.0). **read** (`readout.py:1039-1170`,
`qick.py:2203-2229`). This is the "very short buffer, a few microseconds".

### DDR4 buffer (`axis_buffer_ddr` 1.1 in hierarchy `ddr4`, trigger port 9)

Input: the decimated output of any one of the ten readouts, through a 10-input
switch (`axis_switch_ddr`, `bd_2023-1.tcl:2227-2245`) fed by the broadcasters
in front of the buffers; 32 bits per sample (16-bit I and Q) at the readout's
output rate (307.2 MS/s for readouts 0 and 1). Memory: the ZCU216's PL DDR4
(AXI address width 32: 4 GB = 10^9 samples = 3.5 s at 307.2 MS/s). Written in
bursts of 16 x 256 bits (128 samples). Arming: `arm_ddr4(ch, nt)` selects the
switch input and starts the writer; the first trigger records `nt` bursts
contiguously, later triggers are ignored; `force_overwrite=True` lets it wrap.
Reading: `get_ddr4(nt)` copies from the memory-mapped PL DDR4 with numpy
(`AxisBufferDdrV1.get_mem`); clearing 4 GB takes 4-5 s per the library
docstring, so about 1 GB/s on the board; reads are probably slower (uncached
mmio). Off the board, Pyro over the PS's 1 Gb/s Ethernet carries at most about
100 MB/s. **read + est**

Back-pressure: the writer's input FIFO is 64 bursts deep and deasserts
`s_axis_tready` when full (`axi_mst_write.sv:168-170`), but the broadcasters in
front have `HAS_TREADY = 0`, so a DDR stall drops samples from the record with
no flag. At 1.23 GB/s against a 256-bit port at the DDR user clock this should
not happen with one channel. **read + est**

What stops these from being used inside an ordinary `acquire`: one channel at
a time (one switch output each); one trigger per arming, so one contiguous
record per program rather than one trace per measurement; arming, reading and
slicing are left to the user (`trigger(ddr4=True)` / `trigger(mr=True)` in the
program, `arm_*` before and `get_*` after `run_rounds`); no averaging; no
indexing of where each measurement sits in the record; and `acquire` never
calls any of it.

### "Streaming to RAM for a few channels"

Not in this repository or in any upstream branch. Searched every branch of
`origin` and `upstream` (19 upstream branches, including `2.0.0-dev`,
`fusesoc-hog`, `qick_emu_v1.1.0`, `merge-hrl-main`) for firmware IPs and
projects with stream, DDR, DMA-to-memory or capture in their names: every
design has at most the one `axis_buffer_ddr` (single channel, single armed
record) and one `mr_buffer_et`; no multi-channel or continuous streaming IP and
no lab build with one. The custom firmware Dave mentions is presumably a
private build outside these trees; the nearest thing here is the DDR4 buffer.

### Data-rate arithmetic for a QICK II trace mode on a ZCU216

Assumptions (**est**): readout clock 299.52 MHz (integer clock plan, one
complex sample per clock after decimation), 16-bit I and Q = 4 bytes per
sample; PL DDR4 4 GB, 32-bit at 2666 MT/s = 10.67 GB/s peak (**read** from a
lab build's hardware description: data width 32, clock period 750 ps;
corrected 2026-12-03, this note first assumed 64-bit and 19-21 GB/s), about
5-6 GB/s sustained for long sequential write bursts with refresh and
turnaround (**est**); PS
reached through the HP ports at a few GB/s; network 1 Gb/s on the PS (100 MB/s).

| Quantity | Value |
|---|---|
| One channel, full rate | 299.52 MS/s x 4 B = 1.20 GB/s |
| Channels that can trace continuously into PL DDR4 (5-6 GB/s) | 4-5 |
| The stock design's ten readouts at their actual rates (2 x 1.23 + 8 x 0.154 GB/s) | 3.7 GB/s: all at once is feasible, with less room than first stated |
| 16 ADC channels at full rate | 19 GB/s: not continuously; at a duty cycle d, 16 channels need 19 d GB/s, so d <= 0.25-0.3 |
| Depth of 4 GB | 3.6 s of one channel; 0.7-0.9 s per channel with 4-5 tracing |
| Per-shot storage, typical | 1 us trace = 300 samples = 1.2 kB; 10^6 shots = 1.2 GB per channel |
| Real-time average per (measurement, sweep point) | 32-bit I and Q per sample = 8 B per sample per bin; on-chip RAM of the ZU49DR (about 4.75 MB block RAM + 2.8 MB UltraRAM, much of it used) gives 0.1-1 MB per channel = 16 k-128 k averaged samples, e.g. 100 points x 4 measurements x 1 us |
| Averaging in DDR4 instead | read-modify-write: 16 B of DDR traffic per sample, 4.8 GB/s per channel: 1 channel at full rate. Better: accumulate shots on chip and merge a row into DDR4 only when the row changes (`slab/notes/qick2-avgcap.md` on `lab/qick2-avgcap`) |
| Host transfer | PL DDR to PS DDR by DMA: 1-4 GB/s; off the board by 1 GbE: 0.1 GB/s = 25 MS/s = 1/12 of one channel at full rate |

The off-board link is the binding limit: per-shot traces must be buffered on
the board and drained between runs (1.2 GB takes 12 s over 1 GbE), unless the
design uses a PL 10/25 GbE MAC on the board's SFP28 cages (not in any QICK
design today).

## Table of today's limits

| Limit | Value | Basis |
|---|---|---|
| Trigger to first window sample | 3 readout cycles (9.8 ns) after the next readout edge | sim |
| Window start resolution | 1 readout cycle (3.26 ns); pattern repeats every 7 tProc cycles | read + sim |
| Window start jitter | 0, or 1 readout cycle at random for triggers at a metastable phase (build-dependent) | est |
| Minimum trigger spacing, accumulated | L + 4 readout cycles exactly; L + 5 to be safe (13 ns + 3.26 ns + L) | sim |
| Minimum trigger spacing, decimated | L + 2 (+1) readout cycles | sim |
| Minimum gap between windows | 4 readout cycles = 13 ns | sim |
| Shortest / longest window | 1 sample / 65537 samples at full scale (213 us dyn, 1.7 ms PFB) | read |
| Default trigger width | 10 tProc cycles = 23.3 ns = 7.1 readout cycles | read |
| Readout reconfiguration settle (dyn readout) | about 15 output samples = 48 ns, plus a fixed lead of about 0.3 us | est |
| Accumulated memory | 2**13 = 8192 results per readout (stock and lab) | read |
| Decimated memory | 4096 samples = 13.3 us (ro 0, 1); 1024 = 26.7 us (ro 2-5); 4096 = 107 us (ro 6-9); lab up to 32768 = 107 us on ro 0, 1 | read |
| MR buffer | 8192 samples = 3.33 us at 2457.6 MS/s, ro 0 or 1 only | read |
| DDR4 buffer | 4 GB = 3.5 s at 307.2 MS/s, one readout at a time | read |
| Readouts per shot (acquire) | < 8192 per readout; stock tProc also <= 255 triggers in flight | read |
| Sustained readouts/s per readout (acquire) | about 10^6-10^7, set by Python loop time; a 2.5 ms stall overflows at 3.3 M/s | est |
| Feedback latency from window end | about 70-90 ns, +-10 ns from shot to shot | est |
| Decimated acquisition overhead | 1-3 ms per round on the board, 10-30 ms through Pyro | est |

## Silent failure modes, most likely to bite first

1. **Trigger lost because the previous window is still open or just closed**
   (spacing < L + 4 readout cycles, or < L + 5 with unlucky quantisation; or
   overlapping trigger pulses). No flag; every later result in the round shifts
   by one entry and the last one is stale; a feedback read gets the previous
   result. The library only warns, and only when the new trigger time is
   before the previous window's nominal end (`asm_v2.py:1101`), so the
   13-16 ns of re-arm time is never checked. Likely in active-reset and
   mid-circuit programs written tight, and whenever a readout length is swept
   up against a fixed spacing. `avg.sv:155-176`. After the fact: only if the
   user notices; the shift is invisible in averaged data.
   *Fix:* firmware: sticky `TRIG_BUSY` flag and a 32-bit window counter in two
   new read-only registers of `axi_slv_avg_buf.vhd` (set when a rising trigger
   is seen outside `TRIGGER_ST` while started). Library: refuse (not warn)
   triggers closer than `L + 5` readout cycles or `width + 3`, and at the end
   of each round compare the window counter with `trigs * shots`.
2. **Feedback reads a stale value** when `read_wait` is too short or the
   build's latency is longer (`asm_v2.py:658-662`). No flag. Likely: every
   active-reset program depends on a hand-tuned delay. *Fix:* library macro
   that waits on the port's "new" bit with a timeout (the bit exists:
   `qick_processor.sv:261-262`), or a firmware sticky "read without new data"
   flag beside the tProc's lost/late flags.
3. **Host reader overrun during the transfer** (`streamer.py:131-143`): the
   overflow test precedes the DMA. Likely with readouts every few hundred ns,
   10^6 shots, and a busy Python process (tqdm, Pyro). *Fix:* library: re-read
   the shot counter after each DMA and raise if `(shots_after - last_shots) *
   reads_per_shot >= maxlen`; use each channel's own `avg_maxlen`. Firmware:
   the window counter of fix 1 makes this exact.
4. **Readout configuration inside an open window** (frequency or phase change
   mid-measurement, or within the FIR's 48 ns before it). No check anywhere.
   Likely in multiplexed sequential readout on one ADC and in frequency sweeps
   of the readout itself. *Fix:* library: track open windows per readout and
   refuse a `send_readoutconfig` whose effect time falls inside one (with the
   fixed lead and settle above as constants per readout type).
5. **Counter ahead of the data** with `final_wait=None`: the streamer reads
   entries not yet written. Advanced users only. *Fix:* the window counter of
   fix 1 (read up to the counter, not the shot count); or refuse
   `final_wait=None` without a `wait_auto` in the body.
6. **Accumulated sum wrap** above 65537 full-scale samples (warning only) and
   **`length = 0`** (a 14 s window). Rare. *Fix:* raise in `declare_readout`.
7. **Memory wrap in `acquire_decimated` or `get_*` calls by hand**: refused in
   advance by the library for the normal paths; silent if a program triggers
   more than declared (e.g. a trigger in a subroutine called a variable number
   of times). *Fix:* sticky `WRAPPED` bit (window counter >= 2**N) per buffer.
8. **DDR4 record loses samples under back-pressure** (broadcaster without
   tready). Unlikely at one channel. *Fix:* sticky overflow bit on the writer's
   input FIFO.
9. **Window start off by one sample at a metastable trigger phase.** A
   measurement of a few ns of jitter on 1 in 7 trigger times; matters for
   phase-sensitive and time-resolved work. *Fix:* none cheap in firmware short
   of retiming the trigger into the readout clock with a known phase (or
   driving it from a common clock); a board test should first show whether it
   happens.

## Suggested edits to properties R1-R6

- **R1** Keep. Add: "the start of each window is a fixed, stated number of
  readout samples after its scheduled time, the same for every trigger time
  (no dependence on the time modulo the clock periods, no metastable phases)";
  today the start is quantised to 3.26 ns with a 7-cycle pattern and may be
  random by one cycle at one phase. Add the trigger-pulse rule: "a trigger's
  width has no effect on the measurement" (today a trigger held high blocks
  the next window, and on the weighted buffer restarts the weights).
- **R2** Zero gap is realistic only with two accumulators used alternately
  (today one accumulator needs 4 readout cycles, 13 ns, to store and re-arm);
  keep the target but say so. Add: "the minimum time between a readout
  reconfiguration (frequency, phase, weights) and the next window, and the
  reconfiguration's lead time, are stated constants and checked by the
  compiler" (today about 48 ns settle and 0.3 us lead, unchecked).
- **R3** Add: "each buffer has a window counter readable at any time; the host
  reader's overflow check covers entries overwritten while a transfer is in
  progress"; and "a round fails if the number of windows stored differs from
  the number the program scheduled". Name the accumulator's numeric range as a
  checked limit too (32-bit sums wrap at 65537 full-scale samples today).
- **R4** Add today's numbers as the baseline to beat: 8192 results of burst
  per readout, sustained rate set by host software (est. 10^6-10^7/s per
  readout on the board). Split the sustained rate into on-board and off-board:
  off the board 1 GbE carries about 12 M results/s in total at 8 B each, which
  is the real limit with ten readouts.
- **R5** Today the feedback path is already independent of the host path
  (good) but its latency varies by about 10 ns (two asynchronous crossings
  through the 100 MHz PS clock) and a premature read is silent. Add: "a read of
  a result that has not arrived blocks until it arrives (with a stated
  timeout) or is a flagged fault; two results on one readout before a read are
  either both available or flagged". Target latency: a stated constant, today
  about 80 ns after the window.
- **R6** Today nothing identifies a result: entries are positional. Add the
  minimum that makes R6 checkable: "a per-buffer window counter (R3), and the
  window number or schedule time stored with every result, so the host can
  check alignment shot by shot".
- Missing: the edge-counting mode's semantics (what counts as an edge, at the
  window boundaries), stated as part of the board description.

## Suggested edits to properties R7-R10 (traces)

- **R7** State the default trace sample rate and format: one complex sample per
  readout clock (299.52 MS/s in the integer plan), 16-bit I and Q, with
  optional decimation by powers of two; whether weights apply to traces (in
  the lab firmware they do today, silently).
- **R8** Give the averaging memory as a number: real-time averaging needs 8 B
  per sample per (measurement, sweep point); target "at least 64 k averaged
  samples per channel on chip (e.g. 200 points x 1 us)", with DDR4 used for
  larger averages at a stated reduced channel count (averaging in DDR costs
  about 4.8 GB/s per full-rate channel).
- **R9** "Milliseconds per channel" is realistic and can be stronger: 4 GB of PL
  DDR4 holds 3.6 s of one full-rate channel, 0.36 s each with ten tracing.
  Target: "at least 100 ms per channel with all channels tracing". The host
  rate must be stated separately on and off the board: PL to PS about
  1-4 GB/s, off the board about 0.1 GB/s on 1 GbE (25 MS/s, 1/12 of one
  channel); either the off-board rate is accepted as the limit for per-shot
  traces (drain between runs) or a 10/25 GbE PL link becomes a requirement.
- **R10** All channels at once continuously is not realistic for 16 full-rate
  ADC channels (19 GB/s, about the DDR4 peak); it is for the ten readouts of
  today's design at their actual rates (3.7 GB/s) or for 8 full-rate channels.
  Restate as: "every ADC channel can trace; all at once up to a stated
  aggregate rate (target about 10 GB/s, i.e. 8 full-rate channels
  continuously or 16 at 50 % duty); the compiler refuses a program above it".

## What was simulated and what was not

`slab/sim/readout_limits/run.sh WORK_DIR [OFFS_PS ...]` (xsim, RTL of
`avg.sv` and `buffer.sv` only, memories reduced to 16 and 64 entries, about
1 minute). Cases: (a) a second trigger at 8-24 tProc cycles after the first
with L = 10; (b) 12 triggers back to back at 18-21 tProc cycles; (c) 20
windows into 16 entries; (d) a trigger held high 100 cycles; (e) latency at all
28 phases; (f) decimated buffer spacing and wrap. Output of the run with
OFFS = 1000 ps is summarised above.

Not simulated: the Xilinx cores (DDS, FIR, clock converters, XPM FIFO latency),
metastability, the DMA and the streamer, the PFB, the DDR4 writer, edge
counting. A Lean model of the buffer's rules was not made: the FSMs are small
enough that the sweep above covers their behaviour; a model becomes worth it
for the QICK II buffer with double buffering and counters.
