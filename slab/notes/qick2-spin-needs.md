# What spin-qubit users need from QICK II (from spinQICK)

Status: 2026-11-29. Answer to the lab head's request "look at the spin qick project to get an
idea of their needs" (IDEAS A20). Read against `qick2-proposal.md` (draft 2) and
`qick2-properties.md` (draft 2). Nothing here was run.

Marks: **[read]** = read in the source named; **[inferred]** = my conclusion from what was read,
not stated by the authors. Paths of the form `spinqick:src/...` are in
<https://github.com/HRL-Laboratories/spinqick> at commit `39b506a` (v3.0.0, 2026-10-22); `hrl-qick:`
is HRL's QICK fork <https://github.com/HRL-Laboratories/qick> at `96dc0fa`; plain paths are in
this repository.

## Sources

- spinQICK, all of `src/` (12.6k lines), `docs/`, demo notebooks, CHANGELOG. [read]
- HRL's QICK fork: `XtalkSoc` (`hrl-qick:qick_lib/qick/rfboard.py:2626-2645`) and the crosstalk IP
  it ships "for reference" (`hrl-qick:firmware/ip/qick_xtalk/src/`). [read]
- A. L. Wessels, M. G. Bimstefer, J. D. Broz, A. Senanian, A. E. Oriani, *Demonstrating
  RFSoC-based Control of a Fully Connected Exchange-Only Qubit*, arXiv:2610.31998 (2026),
  <https://arxiv.org/abs/2610.31998>, full text. Cited below as "the paper". [read]
- Upstream QICK: `axis_signal_gen_v6` "no DDS / real-only envelope" options (commit `31e93577`,
  2025-05-28, D. Martin, "to allow baseband generation without DDS blocks and Real only Envelopes
  to save BRAM resources"); the crosstalk driver `QICK_XTalk_Compensation`
  (`qick_lib/qick/drivers/peripherals.py`, merged in PR #358, 2025-08-08); RF-board bias DACs
  (`qick_lib/qick/drivers/hardware.py:226` AD5781, `:325` DAC11001; `rfboard.py:920-949`). [read]
- Other spin-qubit uses of QICK and web material: see "Other groups" below.

## 1. What they run and how a program is built

spinQICK is a Python layer over the stock tProc v2 API (`asm_v2.AveragerProgramV2`), not a
different processor. Every experiment is one tProc program with nested `add_loop` sweeps
(`full_avgs` > sweep axes > `shots`), compiled and loaded from the host; anything the
loops cannot express is an outer Python loop that rebuilds and reloads the program. [read]

| Experiment | How it is done | Where |
|---|---|---|
| Charge-stability diagram, slow (PvP, "GvG") | Precision DC source does the voltages. Python sets the outer axis point by point; for the inner axis it programs the DC source's own stepped ramp, arms it, the tProc sends **one trigger** pulse, then takes `n_vy` readouts on its own timing ("Time this carefully with your DC voltage source"), then Python `time.sleep`s and ramps back. One program run per line. | `spinqick:src/spinqick/experiments/tune_electrostatics.py:278-489`, `qick_code_v2/tune_electrostatics_programs_v2.py:51-67` [read] |
| Charge-stability diagram, fast | Two baseband generators step with two `QickSweep1D` loops; a readout per point. Pulses are relative to the DC bias (summed in the adder). | `tune_electrostatics_programs_v2.py:11-33` [read] |
| Readout (DCS) | Transport lock-in: a 1 MHz tone from a DDS generator into the sensor's source, ADC demodulates (`outsel="product"`, phase reset) and integrates over the whole window. Alternative "transconductance" mode puts the AC on a gate. | `core/readout_v2.py:16-66`; paper section II, App. A2 [read] |
| PSB spin readout (SPAM) | Sequence of named voltage points (flush, entry_20, exit_11, idle, entry_11, meas) on the plunger gates, some as ramps, then a readout. A **reference** readout of a prepared singlet precedes every shot; host takes the difference and thresholds. | `core/readout_v2.py:69-268`; `helper_functions/analysis.py:43-60`; paper App. A2 [read] |
| SPAM point scans | 2D sweeps of one SPAM point (idle, flush, measurement window) with full PSB sequence per pixel. | `qick_code_v2/psb_setup_programs_v2.py` [read] |
| EO single qubit | Nosc (exchange time), fingerprint (exchange amplitude vs detuning, gate values as linear combinations of two loop counters via `QickSpan`), non-equilibrium cell, coarse and fine exchange calibration, T2*, Clifford sequences. | `qick_code_v2/eo_single_qubit_programs_v2.py`, `core/eo_pulses.py` [read] |
| EO dynamical decoupling (paper) | NZ1 and NZM1 sequences of 10 ns exchange pulses with 40 ns idle; one DD unit stored and looped. | paper section IV, App. A3 [read] |
| LD single qubit (EDSR) | RF frequency scan, Rabi chevron, time and amplitude Rabi, Ramsey (1D, 2D), CPMG echo, phase sweep, AllXY with virtual Z. Plain DDS pulses. | `qick_code_v2/ld_single_qubit_programs_v2.py` [read] |
| Calibrations | ADC trigger delay; baseband amplitude at the device against the DC source on a loading line, with an offset sine and a differential readout; gate bandwidth by sweeping that sine's frequency; tuning the high-speed adder. | `qick_code_v2/system_calibrations_programs_v2.py`, `experiments/tune_electrostatics.py:1183-1499` [read] |
| Noise | Long DDR4 traces of the sensor signal; Coulomb-peak tracking over minutes. | `experiments/measure_noise.py` [read] |
| Two-qubit | Only a TODO list. | `qick_code_v2/ld_2_qubit_programs.py` [read] |

Not present: feedback or initialisation conditioned on a measurement (no conditional jump or
result read anywhere in `qick_code_v2/` or `core/`), real-time Hamiltonian estimation,
on-board thresholding. [read: grep of the code]

## 2. Numbers

| Quantity | Value | Source |
|---|---|---|
| DACs | 16 at 6.88 GS/s: 14 baseband (no DDS, real envelopes) + 2 with DDS (readout stimulus); README: "six single-qubits or two exchange-only qubits" | paper section II, App. A1; spinqick README [read] |
| ADCs | "up to five digitization channels" (README); 2.5 GS/s | README; paper App. A1 [read] |
| Gates per EO qubit | 2 plungers + 1 exchange gate per axis; linear TQD: P1 X1 P2 X2 P3 (+ sensor M and aux gates on DC only); triangle: 3 P + 3 X | `config/hardware_config.json`; `models/qubit_models.py:49-51`; paper Fig. 1 [read] |
| Crosstalk matrix | 11x11 on DACs 5-15, off-diagonals only, coefficient in (-1, 1), 18-bit signed (Q1.17), set over AXI from the host | `hrl-qick:.../qick_xtalk/src/axi_qick_xtalk.sv:12-15`; `peripherals.py` `QICK_XTalk_Compensation`; paper App. A1 [read] |
| Timing grid | tProc 430 MHz (paper also says "2.5 ns clock"); pulse lengths rounded to the fabric clock unless baked into an envelope at DAC-sample resolution (145 ps) | paper sections II, A1; `core/eo_pulses.py:46-50`, `:250-258` [read] |
| Shortest pulse | 3 fabric clocks (code: `3 * samps_per_clk`; paper: "minimum-length pulse (7.5 ns)") | `helper_functions/dac_pulses.py:104-107`; paper App. A2 [read] |
| Exchange pulse | 10 ns, predistorted, 40 ns idle between pulses (chosen from an interference sweep); exchange rates >= 100 MHz needed; J/h about 75-78 MHz in Fig. 1 | paper section II, App. A3, Fig. 1 [read] |
| Envelope memory | "approximately 10 µs of per-channel memory QICK allocates by default"; the firmware README gives 65536 samples (9.524 µs) per generator, generators 0-1 complex with DDS, 2-15 real without DDS; tProc rev 25, core 200 MHz, time 430.08 MHz; 11 readouts (3 dynamic, 8 PFB on one ADC) | paper App. A2, A3 [read]; <https://s3df.slac.stanford.edu/people/meeg/qick/tprocv2/2025-08-01_216_tprocv2r25_rfbv2_16fullspeed_11xtalk/README.txt> [read by a sub-agent] |
| Output chain | DAC about 800 mVpp differential -> LMH5401 (G=2, single-ended) -> THS3491 (G=10) -> SLBP-200+ -> room-temperature divider and resistive bias tee at mK ("high-speed adder", Blumoff et al., PRX Quantum 3, 010352) summed with a "custom 20-bit DC source" | paper App. A1, Fig. A1 [read] |
| Pulse amplitude step | 16-bit samples (`SMP_DW = 16`; library `MAX_DAC_GAIN = 32766`): about 12 µV per LSB at the DAC, about 0.24 mV after G=20, times the adder's division at the device (ratio not stated) | `dac_pulses.py:9` [read]; arithmetic [inferred] |
| Noise seen | white floor about 40 nV/√Hz gate-referred, attributed to the amplifier chain; slow drift fitted as a Lorentzian, 300 µV, 200 ms, source undetermined (DC sources or adder grounding); calibration drift 65.7 Hz/s | paper sections V, Fig. B1 [read] |
| Predistortion | two single-pole IIR filters fitted to an oscilloscope trace of the room-temperature chain (time constants > 10 ns and > 100 ns); applied in software to stored envelopes | paper App. A3, Fig. A4; `core/awg_pulse.py:10-42`, `helper_functions/filter_bank.py` [read] |
| Readout | 1 MHz tone (set by about 8 pF and 20 kΩ), window 10 µs in the examples; SNR 5 to 6; 10^5-shot histograms | paper App. A2, Fig. A1, A2; `demo_notebooks/05_pauli_spin_blockade.ipynb` [read] |
| SPAM timing | points 10 µs, ramps 0.1 µs, stepped ramps with 20 ns steps | demo notebooks 01, 05 [read] |
| Sweep sizes | 100 x 100 typical (charge stability, SPAM scans, fingerprint, chevron); averages 2 to 100 | demo notebooks 03, 05, 06, 07 [read] |
| Slow-DAC stepping | `t_min_slow_dac` 3 µs default; examples use 200 µs settle before and after each readout, so one 100 x 100 map is at least 4.1 s of dwell plus a program run and sleeps per line | `models/hardware_config_models.py:69`; notebook 03 [read]; arithmetic [inferred] |
| EDSR | around 5.5 GHz, pulses 10 ns to 10 µs | notebook 06 [read] |
| Host vs board | Board: timing, sweeps by loop counter, demodulation and integration, shot averaging. Host: reference subtraction, thresholding, all slow-DAC control, nonlinear sweeps, crosstalk coefficients, predistortion. | as above [read] |

## 3. Pain points their code works around

| # | Workaround | Why (as written or inferred) | Where |
|---|---|---|---|
| W1 | "Long" baseband levels are a 3-clock envelope with `stdysel="last"`: the DAC holds the value until the next pulse on that channel. Durations are then set by when the next pulse starts. | Envelope memory (10 µs per channel) cannot hold real segments [read, paper App. A2] | `core/awg_pulse.py:89-112`; `eo_single_qubit_programs_v2.py:228-235` |
| W2 | Ramps with a swept start point are emulated by at most 29 steps, each a pulse whose gain register is incremented in the waveform memory by tProc code; the limit raises an error. | A stored ramp envelope scales only by gain, so its offset cannot be swept [inferred]; reason for 29 not stated | `qick_code_v2/psb_setup_programs_v2.py:86-127` (limit at `:98`) |
| W3 | DAC-sample timing of exchange pulses is obtained by baking pulse, idle and repetitions into one envelope (`baseband_pulse_train`, `n_pulses`); whole Clifford sequences per axis are concatenated into one envelope. | Pulse start and length are on the 2.3 ns grid otherwise [read: docstrings `eo_pulses.py:250-258`] | `helper_functions/dac_pulses.py:141-183`; `core/eo_pulses.py:570-671` |
| W4 | DD sequences longer than the memory: one unit stored and looped; predistortion of a unit computed on three repetitions and the middle one kept. | Software predistortion needs the neighbours of the stored segment [read, paper App. A3] | paper App. A3; `core/awg_pulse.py:28-38` (`filter_sandwich`) |
| W5 | Virtual gates: in hardware through the crosstalk DSP (only the X gate is commanded); without it, every gate is commanded with gains that are linear combinations of loop counters (`QickSpan`). | The paper says the DSP "decreased the complexity of the program" [read] | `core/eo_pulses.py:334-421`; `eo_single_qubit_programs_v2.py:98-134` |
| W6 | Compensated pulses use an envelope at 0.9 and gain / 0.9. | Not stated. Possibly headroom so that self plus compensation does not exceed full scale, which the crosstalk IP would wrap (see X1) [inferred] | `core/eo_pulses.py:366-421` |
| W7 | Virtual Z for EDSR pulses: read the waveform-memory word, add to its phase register, write it back. | No frame register [inferred] | `core/ld_pulses.py:54-60` |
| W8 | Nonlinear sweeps (exchange angle linear in phase, not voltage) run as a Python outer loop. "This sweep is hard to code in qick API ... TODO make this a dmem sweep." | Sweeps are affine in loop counters only [read] | `eo_single_qubit_programs_v2.py:306-311` |
| W9 | Slow-DAC sweeps: one trigger per line, then the two instruments run on separate clocks; Python `time.sleep` for ramps; one program load per line. | The precision DAC is a separate instrument set in software [read] | `experiments/tune_electrostatics.py:400-489` |
| W10 | A modified firmware (16 full-speed real-only generators, crosstalk DSP) and a QICK fork (`XtalkSoc`), not the PyPI release, are needed for the EO experiments; coefficients must be set again whenever the soc object is created. | [read] | `docs/getting_started.rst`; `demo_notebooks/04_crosstalk_compensation.ipynb` |

Not found: complaints about compile or load time, sweep-size limits or loop-count limits; no
issue text was available to me beyond the code (see "Could not access").

### Findings in the crosstalk IP (reading only, not simulated)

- **X1. Silent wrap.** `qick_xtalk.sv:159` takes bits `[SMP_DW+COEF_DW-2 : COEF_DW-1]` of the
  34-bit sum; there is no saturation, so a sum beyond full scale wraps to the opposite sign. No
  status bit is driven (`XT_STATUS` tied to 0, `axi_qick_xtalk.sv`).
- **X2. One-clock misalignment.** Self enters the sum after one register (`:38-42`), each
  neighbour after its delay line plus the multiplier register (`:45-129`); tracing the pipeline,
  each neighbour's contribution appears to come from the fabric clock before the self sample
  (16 DAC samples, 2.3 ns). If true, a 10 ns exchange pulse's compensation on the plungers is
  displaced by a quarter of its length unless the block design delays the self path. To be
  checked in simulation.
- Coefficients cross from the AXI clock to the DAC clock with no synchroniser
  (`axi_qick_xtalk.sv:85-150`): fine for static values, not for changing them during a run.

## 4. Against the proposal

| Need | Proposal as written | Verdict |
|---|---|---|
| Hold a level indefinitely between entries (W1) | Pulse entries have duration and flat-top hold; output between entries not specified | Small change: a channel kind's idle output is "hold last value" or "return to a set level", stated per kind |
| Ramps with swept start, stop or rate (W2) | 2a: gain rate in the pulse entry; slots stepped per loop level, including ramp rate | Covered as written. Needs the accumulator width stated (S3) |
| Many-segment voltage sequences (SPAM, DD) without envelope memory (W1, W3, W4) | Constant pulses are table entries with a duration; one entry per clock | Covered as written |
| DAC-sample pulse length and start (W3) | Duration in DAC samples; sub-clock start offset "to be shown in simulation" | Covered if the sub-clock start is kept; this is a hard requirement for exchange gates, not an option |
| Virtual gates (W5, W6) | A channel is the sum of 1..K tones **of that channel**; no path from one player to several DACs | Not covered. Add a mixing stage (S1) |
| Predistortion of long sequences (W4) | Not mentioned | Not covered. Add a per-DAC real-time filter (S2) |
| Virtual Z on EDSR drive (W7) | Frames with increments | Covered as written |
| Nonlinear sweeps (W8) | Slots are affine in loop counters | Small change: a slot may step through a stored value list (S4) |
| Slow precision DACs in the sequence (W9) | Not mentioned (IDEAS A21 is studying it) | Not covered (S5) |
| Baseband channels without DDS, real-only, many of them | Channel kinds (full-band, band-limited, multi-tone); "with the carrier at zero ... voltage ramps on a baseband channel" | Small change: a **baseband** kind (real samples, no carrier, cheapest, DC offset register), and channel counts as configurator choices |
| 2D raster with a readout per pixel into a buffer | Readout players, R3, R6 (window index on every result), slots stepped per loop | Covered as written |
| Reference readout and threshold on the difference | Window entry: weights, threshold, result bit, per window | Small change: threshold a difference of two windows (or a short linear combination) on the board. Needed only once they do feedback on PSB; today it is host-side |
| Long integration (10 µs at 1 MHz IF; 10^5 shots) | Window length and accumulator width not stated | Small change: state the longest window and accumulator width in the board description (R2/R4) |
| Saturation reported | Flag *clipped* for sum of tones or gain | Covered; extend to the mixing stage and filter (S1, S2) |

### Properties to add (proposed text)

- **S1 Linear combination across channels (virtual gates).** Each baseband DAC's sample is
  `sum_j M[i][j] * player_j` over a stated set of players (at least all baseband players of the
  build, not 11 of 16), with coefficients of at least 18 bits, exact sample alignment between all
  terms, saturation with the *clipped* flag (naming channel and time), and M loadable per program
  and changeable at a scheduled time without a glitch (double-buffered). Check: simulation with
  one player and impulse on each input; overflow test. Placement: after the players, before S2.
- **S2 Per-DAC real-time predistortion.** A filter after S1 on each baseband DAC: at least two
  single-pole IIR sections and a short FIR, coefficients per channel in the board's calibration,
  applied to every sample whatever the program, with saturation flagged. Then stored envelopes
  need no software predistortion and DD sequences of any length are corrected. Check: step
  response in simulation against a numpy model.
- **S3 Ramp resolution.** A gain ramp of any length up to a stated maximum (target: 10 ms) ends
  within 1 LSB of its programmed end value; rate and end value can be slots stepped per loop.
  Check: model of the accumulator; simulation at the longest and shortest ramp.
- **S4 Table-driven sweeps.** A slot can take its value per loop index from a stored list (length
  stated, target 1024), as well as affinely. Check: emulator; simulation.
- **S5 Slow precision DACs are sequencer channels.** Bias DACs (20-bit, on the board or an
  add-on like QuACK) take time-stamped entries from the same schedule as the fast players, with
  a stated update interval and latency; an update that cannot be sent on time sets the *late*
  flag. Then charge-stability maps over the full bias range need no host loop and no
  cross-instrument trigger. Check: simulation of the serial driver; board measurement of
  latency.
- **S6 Baseband kind.** A channel kind with real samples, no carrier, a hold or rest level
  between entries, and a static DC offset register; the number of such channels is a
  configurator parameter. Check: build with 14 baseband and 2 RF channels on a ZCU216.
- **S7 Output stability (signal quality).** For baseband channels the board description states
  offset drift and low-frequency noise at the connector (the paper could not tell DAC chain drift
  from DC-source drift, section V). Check: board measurement, hours-long DC trace.

## 5. People and licence

- spinQICK: MIT licence, copyright HRL Laboratories (`spinqick:LICENSE`, 2025). [read]
- Commit authors in the repository: Abbie Wessels (`alwessels`), `aeoriani`, `arm-25`, Michael
  D. Cornelius (`git log`). Paper authors: Abigail L. Wessels (corresponding), M. Garrett
  Bimstefer, Joseph D. Broz, Alen Senanian, Andrew E. Oriani, HRL Laboratories (Oriani's present
  address AWS Center for Quantum Computing). Software reference in the paper: "A. L. Wessels and
  A. E. Oriani, spinqick (2025)". [read]
- Earlier work funded under ARO award W911NF-24-1-0020 (README). Acknowledged for firmware: Sho
  Uemura, Gustavo Cancelo, Kenneth Treptow, Diego Martin, Luis Arnaldi (Fermilab QICK team);
  Jason Petta for physics guidance. [read]
- The crosstalk IP binds as `Fermi:user:qick_xtalk:1.0` (`peripherals.py`), i.e. Fermilab's IP;
  the real-only generator option is by D. Martin (Fermilab) in upstream. [read]
- QuACK (Harvey Mudd College clinic for HRL, 2024-25): up to 32 AD5791 20-bit DACs, "directly
  controlled and triggered via QICK", in development (`spinqick:docs/qickquack.rst` [read]). Its
  firmware block `axi_pvp_gen_v7` drives the DACs over SPI with a 5-bit demux, sweeps up to 4
  axes by start and step, triggered by QICK or a register; the driver enforces at least 1250
  cycles at 384 MHz per step "so that all SPI messages can send", i.e. 3.26 µs (at most about
  307 kHz), default dwell 100 µs (<https://github.com/hrl-labs-clinic-24-25/qickquack>, driver read
  by a sub-agent; the µs figure is arithmetic). Integration is open spinQICK issue #19.

## Other groups

Searched for by a sub-agent (abstracts read unless marked):

- University of Pennsylvania (Che, Johnson, Spivey, Pushp, Oh, Sigillito, Li), APS March Meeting
  2025: QICK on a ZCU216 for quantum-dot spin qubits, compared with HDAWG and OPX on latency,
  timing and programmability; no numbers in the abstract.
  <https://meetings-archive.aps.org/smt/2025/mar-t36/1/>
- Viqthor (El Hajj, Pastore, Kriekouki et al.), APS 2026: modified QICK with custom front ends,
  phase noise and synchronisation of two systems
  (<https://meetings-archive.aps.org/smt/2026/mar-m08/13/>); their chapter *Preliminary
  Demonstration of Spin Qubit Control Using QICK* (Springer, doi:10.1007/978-3-032-13852-1_2)
  is behind a login.
- Tohoku (Otsuka group): RFSoC reflectometry on bilayer-graphene dots, arXiv:2502.15239 and
  arXiv:2512.02225 (listed in this repository's `docs/source/papers.rst:204-212`; abstracts seen
  only as summaries). RF reflectometry is a readout need spinQICK does not have: a carrier of
  hundreds of MHz, integration of µs, many sensors per line (the multi-tone kind) [inferred].
- HRL talks: Wessels, Oriani, Broz, Petta, APS 2025 (LD qubits on modified QICK firmware,
  <https://meetings-archive.aps.org/smt/2025/mar-q01/4/>); Wessels, Bimstefer, Petta, Oriani,
  APS 2026 (EO, <https://meetings-archive.aps.org/smt/2026/mar-y10/12/>).
- Upstream QICK issues #81, #121, #392: DC coupling; baluns cannot pass DC, an LMH5401 with about
  1.2 V common mode is recommended (<https://github.com/openquantumhardware/qick/issues/81>).
  No upstream issue or PR mentions spin qubits, crosstalk, predistortion or bias tees; GitHub
  Discussions are off.
- spinQICK's 47 issues and PRs: none reports a QICK limitation; open items are QuACK
  integration (#19) and a fit bug (#45).
- Real Digital QICK box cards (datasheet <https://www.realdigital.org/downloads/00d2523e072e3531b550990fe1dfd952.pdf>):
  DC Out, 4 channels, LMH5401, ±2.5 V, Mini-Circuits low-pass (the text says LFCN-900D+, the
  diagram LFCN-1800D+; no bandwidth stated); DC In, 2 channels, LMH5401 + LMH6401 (-6 to 26 dB).
  The box's bias outputs are 8 channels of DAC11001 (20-bit, ±10 V) set over SPI from Linux,
  one call per value (`qick_lib/qick/rfboard.py:920-949`, `drivers/hardware.py:325`) [read].
- Nothing found from Princeton, Fermilab, Sandia or Argonne on spin qubits with QICK, nor on
  donors or Ge holes.

## What should change the design, in order

1. Virtual-gate mixing from players to DACs (S1), with saturation and exact alignment (B20, B21
   show what goes wrong in the current block).
2. Real-time predistortion per DAC after the mixing (S2).
3. Sub-clock start and DAC-sample duration kept as requirements, not options.
4. Precision bias DACs as sequencer channels (S5), with QuACK's SPI rate (about 3 µs per update)
   as the first number to beat or state.
5. Baseband channel kind with hold semantics (S6), and ramp accumulator width (S3).
6. Table-driven sweeps (S4); on-board threshold of a reference difference when feedback comes.

## Could not access

- The Viqthor Springer chapter (login).
- The recorded APS 2025 talk (<https://youtu.be/lcLnXZpfxwc>, not watched).
- The QICK Discord.
- The crosstalk firmware's Vivado project, to check B21 against the block design; nothing was
  simulated here.
