# QICK II: survey of commercial (and some open) quantum control systems

Status: 2026-11-29. Written from public sources only: data sheets, user manuals, public
documentation sites, papers, patents, public repositories and their licence files. No
account was created, no login used, no quote or spec sheet requested, nobody contacted.
Documents behind a form or login were not read. Every source was accessed on 2026-11-29;
the list is at the end, and every number in the text carries a source key.

Read with: [qick2-properties.md](qick2-properties.md) (the P and R properties referred to
below), [qick2-sequencer.md](qick2-sequencer.md), [qick2-prior-art.md](qick2-prior-art.md)
(QubiC, RISC-Q, Acadia: not repeated here).

## How to read this note

Each number is tagged with the kind of source it comes from:

- **[S]**: specification: a data sheet, a user-manual specification table, or a constant
  in the vendor's own released code.
- **[M]**: marketing: a product page, press release, blog or slide deck. These are
  claims, often "up to" or "typical", and usually not defined precisely.
- **[M\*]**: a marketing figure that we could only see as a search-engine summary of the
  vendor's page. quantum-machines.co refused automated access, so these were not read in
  context. Treat them as unverified.
- **[P]**: a paper (arXiv or journal), or a patent.
- **[R]**: our reading of the QICK sources in this repository (the comparison column).

Text marked *Inference* is ours, not the vendor's. Short quotations are in quotation
marks. Where two of a vendor's own documents disagree, both are given.

---

## 1. Quantum Machines (QM)

### Hardware

**OPX+** (QOP 2 line) [QM-opx]:
- Analogue outputs: ±0.5 V, 16-bit DAC, 50 Ω, bandwidth "±350 MHz" [S].
- Analogue inputs: ±0.5 V, 12-bit ADC, gain −12 to +20 dB [S].
- Digital outputs: 3.3 V LVTTL, pulse width >2 ns. Trigger input pulse width >4 ns [S].
- 300 W, 2U [S].
- External reference 10, 100 or 1000 MHz [S].
- Channel counts: 10 outputs and 2 inputs at 1 GS/s are given on the product page [M\*]. One
  spec-sheet landing page says 2 GS/s [M\*]. This is unresolved; the documentation pages
  give no counts.
- Waveform memory: 2^16 samples per channel, and `wait()` uses none of it [M\* QM FAQ].
- Inside: the FPGA holds "18 pulse processors", and a server-on-module (SOM) runs the
  compiler, stream processing and the simulator [S QM-overview]. The FPGA is "UltraScale+"
  [M\*].

**OPX1000** chassis [QM-opx1000]:
- 3U, 8 front-end-module (FEM) slots, 1.6 kW peak AC [S].
- Clock input: 10 MHz or 2 GHz [S].
- Host and network ports: 2 × 1 GbE, 1 × 100 GbE QSFP28 "high-speed port" [S].
- Multi-chassis ports: 4 QSync and 4 MPO-8 "Comm" ports [S].
- Multi-chassis clocking: one main OPX1000 distributes the clock to up to 4 others; larger
  systems form a tree [S QM-clock].
- No inter-chassis skew or jitter figure is published.
- "10,000 qubits" is a stated target [M QM-pr].

**LF-FEM** (baseband and flux):
- 8 analogue outputs, 2 analogue inputs, 8 digital outputs [S QM-opx1000].
- DAC 16 bit, ADC 12 bit, input gain −3 to +29 dB [S QM-opx1000].
- The converters "always run at 2 GSa/s". Each port is set to 1 or 2 GS/s; a 1 GS/s port is
  upsampled in the pulse processor [S QM-fems].
- Two output paths [S QM-opx1000]:
  - direct: ±0.5 V, DC–750 MHz, "optimized for high SFDR";
  - amplified: ±2.5 V, DC–330 MHz.
- A 2 GS/s port uses two cores [S QM-fems].
- No noise density is published.

**MW-FEM** (microwave):
- 8 outputs, 50 MHz–10.5 GHz, −11 to +16 dBm [S QM-opx1000]. Full scale up to +18 dBm from
  QOP 3.7, "not guaranteed" [S QM-fems].
- 2 inputs, 2–10.5 GHz [S QM-opx1000]. A QM slide deck says "1.8–10.5 GHz OR DC–1.8 GHz"
  [M QM-rle].
- DAC 16 bit, ADC 12 bit [S].
- "quadrature samples at 1 GSa/s", "digitally upconverted" [S QM-fems].
- Three bands: 50 MHz–5.5 GHz, 4.5–7.5 GHz, 6.5–10.5 GHz. Two digital upconverters per
  output, each about 800 MHz wide; paired ports share a band [S QM-fems].
- Fixed extra delay relative to the LF-FEM: about 155 or 175 ns depending on band
  [S QM-fems].
- Launch figures: 800 MHz instantaneous bandwidth, phase noise "<−125 dBc/Hz at 6 GHz,
  10 kHz offset", SFDR stated as "< 60 dBc" (sic), up to 64 outputs and 16 inputs per 3U
  [M QM-pr].
- *Inference:* the MW-FEM is direct digital synthesis on RF-sampling converters, with
  bands selected in analogue. QM publishes neither the converter part nor the Nyquist-zone
  scheme.

**Octave** (up/down-converter for OPX+ and OPX1000) [S QM-octave]:
- 5 RF outputs, 2–18 GHz, ±350 MHz IF bandwidth, −40 to +10 dBm.
- 2 RF inputs.
- 4 internal synthesisers: 3 for conversion, 1 for calibration.
- Calibration uses an internal loopback: the FPGA computes the corrections and stores them
  in `calibration_db.json`. Recalibration is needed when LO, IF or gain changes.
- Image and LO-leakage suppression ">50 dBc" [M\*]. Patent US12314815 [P].

**OPD** [S\* QM-dib]:
- 10 digital inputs, 1 ns sampling, programmable thresholds.
- Time tagging on the OPX analogue inputs: 1 ns resolution with 2 ns dead time, or <50 ps
  with 84 ns dead time [S QM-features].

**QDAC-II** (DC) [S QM-qdac]:
- 24 channels, 25 bit, <10 nV/√Hz.
- 5 generators per channel at 1 MS/s; filters at 10 Hz / 10 kHz / 300 kHz.

**OPNIC / DGX Quantum** (GPU link):
- The OPNIC is a PCIe card with "Low latency RDMA communication" and up to 1023 streams
  [S QM-opnic].
- A receive in QUA "will block the PPU core until it is received" [S QM-opnic].
- Round-trip latency:
  - "<4 µs" or "2–4 µs" [M\*];
  - 3.3 µs at Diraq, "in preparation" [M QM-diraq].
  - No peer-reviewed number exists.

### Real-time architecture

- **Pulse Processing Unit (PPU):** a multi-core processor in the FPGA.
  - Cores: OPX 10, OPX+ 18, LF-FEM 16, MW-FEM 8, with 6 oscillators per core [S
    QM-features]. The slide deck says 16 cores on both FEMs [M QM-rle].
  - Each "element" gets its own core ("thread"). Elements sharing a core run in program
    order [S QM-timing].
- **Time base:** clock cycle 4 ns. Durations and waits are in cycles; the minimum `truncate`
  is 4 cycles [S QM-features, QM-timing].
- **Pulses are parametric:** amplitude, duration (stretching by interpolation), frequency
  and frame phase can change in real time, including chirps [S QM-features].
  - `reset_global_phase()` exists [S]. "Absolute timing (relative to global timestamp)"
    [M QM-rle].
- **Timing guarantee:**
  - Outside `strict_timing_()` the compiler "tries to minimize" gaps, which can occur.
  - Inside it, a gap the compiler can prove is an error (or a warning with a flag)
    [S QM-timing; P QM-bench].
  - `align()` with run-time durations costs "a few cycles". It is slower across FEMs and
    across chassis; no numbers are given [S QM-timing].
  - What happens at run time on an overflow or underrun is not documented.
- **Classical processing** [S QM-vars, QM-features]:
  - types: 32-bit `int`, `fixed` 4.28 in [−8, 8) wrapping modulo 16, `bool`, arrays;
  - control flow: for, while, if, switch;
  - demodulation modes: full, sliced, accumulated, moving window;
  - switch-case costs 40 ns (16 ns under listed conditions).
- **Feedback latency:**
  - OPX1000 "<120 ns" [M\*]; "120 ns" conditional reset [M QM-rle].
  - OPX+ "<250 ns" active reset [M\*].
  - QM's definition: last needed input sample to first output sample [P QM-bench].
  - No cross-FEM or cross-chassis figure is published.
- **Memory:**
  - Raw ADC traces are limited to about 16 µs when streaming both LF-FEM ports or any
    MW-FEM port; QM recommends raw streaming only for "limited data volume and low duty
    cycles" [S\* QM-stream].
  - Averaging and stream processing run on the server side (the SOM) [S QM-overview].

### Software and licences

QUA is an embedded Python domain-specific language (DSL). The QOP server compiles a QUA
program into PPU instructions [S QM-overview]. QOP 1, 2 and 3 serve OPX, OPX+ and OPX1000;
the latest is QOP 3.8.1 [S QM-qop3].

| Package | Licence | Source |
|---|---|---|
| qm-qua (client SDK) 1.6.0 | BSD-3-Clause | [QM-gh-sdk] |
| qualang-tools (py-qua-tools) | BSD-3 | [QM-gh-tools] |
| qua-libs | BSD-3 | [QM-gh-libs] |
| quam | BSD-3 | [QM-gh-quam] |
| QUAlibrate | "free to use", source "moved to a private repository" | [QM-gh-qualibrate] |
| QOP server, compiler, gateware | no public source | (*inference*: proprietary) |

**Simulator** [S QM-sim]:
- Claims to "predict and verify the exact output of the OPX". It runs on the QOP or in the
  cloud.
- Returns per-port samples and a report of waveforms, acquisitions and frames.
- Inputs come only from a loopback model with optional Gaussian noise and latency.

### Stated rationale

- **Processor rather than memory-based AWG.** QM's slides contrast "MEMORY-BASED TEST &
  MEASUREMENT" with "PROCESSOR-BASED QUANTUM CONTROL" [M QM-rle]. The patent describes:
  - pulses decided at run time from readout;
  - a pulser shared between elements, which "enables reduced latency";
  - "physically distinct pulse control modules";
  - programs compiled from a host language [P QM-pat].
- **QUA and strict timing.** Combining classical compute, pulse-level operations and strict
  timing is what lets QUA "cover the entire range" of quantum-classical programs
  [P QM-bench].
- **Direct digital synthesis in the MW-FEM:** it removes "complex calibration processes"
  and gives phase coherence from one reference [M QM-pr].
- **GPU link:** some workloads need "more compute than FPGAs" [M QM-diraq].
- **Price:** no public list price.

---

## 2. Zurich Instruments (ZI)

### Hardware

**SHFQC+** (control and readout in one box):

| Item | Value | Source |
|---|---|---|
| Channels | 2, 4 or 6 control (SG) channels plus 1 readout (QA) channel with 1 input and 1 output; upgrades are software only | [S ZI-qcpdf §3.4] |
| DAC | 14 bit, 6 GSa/s after ×3 interpolation | [S ZI-qc] |
| ADC | 14 bit, 4 GSa/s | [S ZI-qc] |
| AWG baseband | 2 GSa/s complex | [S ZI-qc] |
| Frequency range | DC–8.5 GHz | [S ZI-qc] |
| Instantaneous bandwidth | ±500 MHz (RF path) | [S ZI-qc] |
| SG synthesisers | one per pair of SG channels | [S ZI-qc] |
| Output level | −30 to +10 dBm in 5 dB steps | [S ZI-qc] |
| Output noise | −143 dBm/Hz | [S ZI-qc] |
| Phase noise at 5 GHz | −110 dBc/Hz at 10 kHz offset | [S ZI-qc] |
| SFDR | 48 dBc | [S ZI-qc] |
| Input noise | −166 dBm/Hz (1.12 nV/√Hz) on the −50 dBm range | [S ZI-qc] |
| Markers | 0/3.3 V, 300 ps rise time | [S ZI-qc] |
| DIO | 32 bit | [S ZI-qc] |
| Reference | 10 or 100 MHz; reference out 280 fs rms jitter | [S ZI-qc] |
| Host link | USB 3.0 and 1 GbE | [S ZI-qc] |
| Power | 300 W | [S ZI-qc] |

**SHFQC+ sequencer and readout memory:**
- SG channels: 96 kSa waveform memory per channel, 32 k instructions per core, 16-sample
  granularity. Minimum waveform 16 samples with the command table, 32 with `playWave`.
  Sequencer clock 250 MHz [S ZI-qc, ZI-qcpdf §4.1].
- QA readout generator: 32 or 64 kSa [S].
- Integration weights: 8 or 16, each up to 4 kSa (2 µs); 32 µs with the LRT option
  [S ZI-qc, ZI-qcpdf §3.1].
- Scope 64 kSa with up to 2^16 averages; result logger up to 2^19 points [S].
- Maximum readout rate 1/(440 ns). Faster triggers are counted as holdoff errors in
  `READOUT/RESULT/ERROR/COUNT` [S ZI-qcpdf §5.2].

**SHFSG+ and SHFQA+:**
- SHFSG+: 2, 4 or 8 SG channels with the same analogue and sequencer figures as above
  [S ZI-sg].
- SHFQA+: 2 or 4 readout channels, 8–16 integration weights per channel [S ZI-qa].
- SHFQA+ scope: 256 kSa shared, falling to 64 kSa with 3–4 channels [S ZI-qa].

**HDAWG** (baseband and flux; 4 or 8 channels) [S ZI-hd, ZI-hdpdf]:
- 2.4 GSa/s; 16 bit without markers, 14 bit with markers.
- Output: ±2.5 V amplified path (bandwidth 300 MHz), ±0.4 V direct path (750 MHz).
- Noise 12–35 nV/√Hz; SFDR 80 dBc.
- Memory: 64 MSa per channel, or 500 MSa with the ME option. This is DRAM behind a 1 MSa
  FPGA cache.
- Sequencer: 16 k instructions; clock = sample rate / 8 = 300 MHz; command table of 1024
  entries.
- Trigger to output: 50 ns within a channel pair, 180 ns from any input to any output.
- Skew between outputs 200 ps.
- **Price:** "CHF 19,400", ex works, variant not stated [M ZI-hdprod]. This is the only
  public list price found in this survey.

**UHFQA** (previous generation) [S ZI-uhf]:
- DC–600 MHz; 1.8 GSa/s; ADC 12 bit, DAC 14 bit.
- 10 readout paths with a 10 × 10 crosstalk matrix.
- Readout processing latency 140–400 ns.

**PQSC and QHub** (system controllers):
- PQSC: 18 ZSync ports [S ZI-pq].
- QHub: 56 ZSync ports, plus a SYSREF output [S ZI-qh].
- For both:
  - skew up to 1.6 ns, repeatable to 200 ps across restarts;
  - "real-time communication latency" up to 90 ns.
- PQSC processing [S ZI-pqfb]:
  - 32 readout registers of up to 16 results each;
  - forwarding of up to 8 results per port;
  - a lookup-table decoder addressed by up to 16 result bits.
- **ZSync:** proprietary; carries clock and data in a star [M ZI-launch]. No electrical or
  jitter specification is public.

**SHFPPC** (parametric-amplifier pump controller) [S ZI-ppc]:
- Pump 4–12 GHz, up to +20 dBm.
- Pump cancellation over 5–10 GHz.
- Readout through-path noise figure 5 dB.

**SHF+ versus SHF:** "Improved phase noise", "Improved output noise", and "Fast output
muting" by a marker within "few tens of nanoseconds" [S ZI-qcpdf Table 3.5]. "10 dB" better
signal-to-noise ratio is claimed [M ZI-shfplus]. The old figures are no longer published,
so the size of the change cannot be checked.

**FPGA:** ZI's case study with AMD mentions the Zynq UltraScale+ RFSoC, Virtex UltraScale+ and
Versal Premium, without saying which product uses which [M ZI-amd].

**ZQCS (new, March 2026)** [M ZI-zqcs]:
- "first Nyquist zone direct RF", 24 GSa/s, 16 bit, 0.1–10.5 GHz, 1.6 GHz bandwidth.
- Readout ADC: 12 bit, 3–11.5 GHz.
- Up to 1092 channels per rack.
- A module with an FPGA for decoding, and a RoCE link to CPUs and GPUs.
- Feedback latency and price are not given.

### Real-time architecture

- **Sequencer placement:**
  - SHF instruments: one AWG core per SG channel [S ZI-sg].
  - HDAWG: one core per channel pair, i.e. one per front-end FPGA. In grouped modes one
    program is compiled into per-core programs kept in step by a back-end FPGA
    [S ZI-hdpdf §5.2.3].
- **Execution:**
  - One instruction per cycle with deterministic timing.
  - The sequencer feeds separate Playback, Prefetch and Load/Store queues, so it can "move
    ahead in time".
  - "Get" instructions (`getFeedback`, `getUserReg`) wait until the queues drain
    [S ZI-hdpdf].
- **Pulses:**
  - A wave table holds up to 16,000 waveforms.
  - A command table holds 4096 entries on SHF, 1024 on HDAWG. Each entry has a wave index,
    absolute or incremental phase, amplitude and oscillator index, and executes in one
    4 ns cycle (`playWave` takes 2–3 cycles) [S ZI-qcpdf].
  - 8 digital oscillators per SG channel make frequency switching phase-coherent
    [S ZI-qcpdf].
  - Output model: baseband AWG × NCO, then analogue up-conversion [S ZI-qcpdf §4.1].
- **SeqC** offers integer registers, 16 user registers, a pseudo-random number generator,
  pulse counters, branching on `getFeedback`, and conditional command-table execution
  [S ZI-hdpdf].
- **Sweeps** [S ZI-lqsweep]:
  - Real time: amplitude, phase, length, delay, NCO frequency.
  - "Near time" (sequencer stopped and reconfigured from the host): LO frequency and
    calibration settings.
- **Feedback word:** shift, mask (1–16 bits) and offset per sequencer. "For the lowest
  latency, a conditional play should be preferred" over branching [S ZI-fbproc].
- **Feedback latency:**
  - Local in the SHFQC: 350 ns [M ZI-fb].
  - Global through PQSC or QHub: "below 550 ns" [M ZI-fb], or "typically below 530 ns",
    last sample in to first sample out [M ZI-launch].
  - The manuals give only the 90 ns link figure.
  - The `zhinst-timing-models` package computes the latency in clock cycles per path from
    the configuration [S ZI-fbmodel].
- **Timing violations:**
  - HDAWG: a waveform that does not fit the 1 MSa cache gives a compiler warning that
    playback "may become unreliable" [S ZI-hdpdf]. LabOne Q's source turns this into an
    error, and its comment says the fallback "can fail intermittently and silently, leading
    to gaps" [S ZI-gh, `core/utilities/seqc_compile.py`].
  - SHF: waveforms that are not a multiple of 16 samples are zero-padded with a warning
    [S ZI-qcpdf].
  - QA: the holdoff-error counter above.
  - Streaming to the host "may" lose data if bandwidth is exceeded [S ZI-qcpdf].
  - No run-time sequencer-underrun flag was found.

### Software and licences

- **LabOne** (data server and user interface): free download; we did not read its licence
  terms.
- **LabOne Q:** a Python DSL with a device setup, logical signals, experiments, sections,
  pulses, real-time acquire loops and sweeps. It accepts OpenQASM 3 [S ZI-lqsweep, ZI-gh].
- **Compiler (open):** LabOne Q's compiler is open, Apache-2.0, and emits SeqC [ZI-gh].
  - The 26.10.1 wheel declares "Apache-2.0 AND LicenseRef-ZurichInstruments-Proprietary";
    bundled OpenQASM 3 parser crates are marked proprietary [ZI-gh].
- **SeqC compiler (closed):** SeqC goes to `zhinst.core.compile_seqc`, a closed binary,
  which produces the ELF that runs on the sequencer. That package is labelled MIT on PyPI
  but ships binaries only [ZI-pypi].
  - zhinst-toolkit, zhinst-qcodes, zhinst-utils and zhinst-timing-models are MIT [ZI-pypi].
- **Emulation:** `do_emulation=True` gives a dummy device returning placeholder data
  [ZI-gh, our reading].
  - The OutputSimulator re-parses the generated SeqC and returns per-channel waveforms,
    markers and triggers, by default up to 10 ms [S ZI-lqsim].
  - *Inference from the code:* it does not model feedback (it plays one fixed branch), and
    flags "Play queue starved".

### Stated rationale

- **Double superheterodyne (SHF line):** "calibration-free, wide-band, and stable" with
  "superior spurious tone performance" [S ZI-qcpdf §5.2].
  - How it works: digital up-conversion to 2 GHz, mixing to 12 GHz with a 10 GHz LO,
    strong filtering, then mixing down with a variable LO.
  - Evidence: an ETH study measured 72 dBc SFDR against 52 dBc for a freshly calibrated IQ
    mixer, with the IQ mixer's LO and image components growing 10–20 dB over a few °C of
    drift. Randomized-benchmarking error was 0.161 % against 0.169 %, about 1σ apart
    [P ZI-dsh, via M ZI-dshblog].
  - *Inference:* the data-sheet 48 dBc is a guaranteed worst case and not comparable to the
    72 dBc measurement.
- **Command table:** bundles phase and amplitude settings into one single-cycle
  instruction. ZI calls it "more transparent" for timing, and it saves instruction memory
  [S ZI-qcpdf].
- **Direct RF in ZQCS:** the stated reasons are signal-to-noise, spurs, stability and
  latency [M ZI-zqcs]. ZI publishes no comparison with its own superheterodyne design.
  - *Inference:* the reversal follows the arrival of converters that sample 10 GHz directly
    at 16 bit. The DSH argument was made against IQ mixers, not against direct sampling.

---

## 3. Intermodulation Products (IMP): Presto, Vivace, Metronomo

### Hardware

**Platform:** an AMD ZCU216 (Presto-16) or ZCU208 (Presto-8) evaluation kit plus IMP's
daughter boards: RF front end, digital I/O and DC bias [P IMP-paper §II A]. It is the same
board as QICK's ZCU216. *Inference:* the parts are XCZU49DR and XCZU48DR.

**Converters** [S IMP-ds]:
- DAC: 14 bit, up to 10 GS/s.
- ADC: 14 bit, up to 2.5 GS/s on Presto-16 and 5 GS/s on Presto-8.

**Frequency reach:**
- 10 MHz–10 GHz front ends; applications "up to 10 GHz" [S IMP-ds].
- The paper and the DAC-configuration page say "up to 9 GHz" [P IMP-paper; S IMP-dac].
- Higher Nyquist zones are used. The API picks a DAC datapath mode (Mixed02, Mixed04,
  Mixed42) from the carrier [S IMP-dac, IMP-cl 2.12]. The modes are not defined in the
  documentation.

**Digital conversion:**
- One NCO per channel (48 bit) and a fully digital IQ mixer, giving "zero local-oscillator
  (LO) leakage and no amplitude/phase imbalance" [S IMP-ds].
- 1 GHz IF bandwidth [S IMP-ds].
- Fabric at 500 MHz with 2 samples per clock [P IMP-paper].

**Analogue specifications** [S IMP-ds]:

| Item | Value |
|---|---|
| Output power | +4 dBm (wide), +16 dBm (amplified), +11 dBm (DC–500 MHz) |
| Input noise | 10 nV/√Hz, or 1 nV/√Hz with the LNA option (NF 1.8 dB) |
| Output noise floor | −165 dBm/Hz (wide) |
| HD2/HD3 | −82 / −68 / −59 dBc at 240 MHz / 3.5 GHz / 5.9 GHz |
| Phase noise | −114 dBc/Hz at 3 GHz, 10 kHz offset |
| Jitter | 105 fs |
| Crosstalk | −61 dBc worst case, 0–6 GHz |

No SFDR is given under that name.

**Other I/O** [S IMP-ds]:
- DC bias: 16 channels, 16 bit, up to ±10 V, 45–60 nV/√Hz. The sequencer can change it in
  real time, but each port update takes 1 µs [S IMP-api-p].
- Digital: 4 inputs and 4 outputs, 3.3 V.
- 2 continuous-wave pump outputs to 15 GHz.

**Physical** [S IMP-ds]:
- 1 GbE host link; 2U; 6 kg.
- Power consumption is not published.

**Metronomo** (synchronisation unit) [M IMP-metro; P IMP-paper §II D]:
- 7 clock outputs and 7 trigger outputs.
- Syncs 7 Presto units. A cascade of 49 units is designed but "not yet been tested".
- Jitter between units is "indistinguishable" from jitter within one unit.

**Vivace** (predecessor, VIV-100 data sheet of 2021, archived copy) [S IMP-viv]:
- 8 in, 8 out, 6 GHz maximum.
- ADC 12 bit at 4 GS/s, DAC 14 bit at 6.5 GS/s.
- Same firmware modes as Presto, 200 ns typical feedback.
- *Inference:* ZCU111-based.

### Real-time architecture

- **Sequencer:** split between FPGA logic and a bare-metal Rust program on the RFSoC's
  real-time cores. The Rust program fills time-controlled FIFOs, and the sequence runs
  with no host interaction [P IMP-paper §II B 2].
- **Timing:**
  - Event grid 2 ns; up to 10,736 events per sequence [S IMP-ds, IMP-api-p].
  - One sequence can last up to about 6.5 days (a 48-bit counter) [P].
- **No general loops or branches:**
  - `run(period, repeat_count, num_averages)` repeats the whole sequence.
  - Sweeps step lookup tables (`next_frequency`, `next_scale`) [S IMP-api-p].
- **Pulses** [S IMP-ds; P IMP-paper]:
  - 16 template slots per output, in 2 groups of 8.
  - Each slot holds 1022 complex points at 1 GS/s, or 2044 real points at 2 GS/s.
  - Long flat-top pulses use one template.
  - Each group has a 512-entry frequency/phase table and a 512-entry scale table.
- **Acquisition:**
  - Store windows up to 524 µs contiguous.
  - 2 GB of SDRAM, shared by up to 16 inputs at 1 GS/s each, holds about 268 ms [S IMP-ds;
    P IMP-paper §II B 4].
  - Averaging is done in hardware into SDRAM [S].
- **Feedback** [S IMP-ds; P IMP-paper §II B 5]:
  - 128 template-matching units.
  - Thresholded results are combined by a configurable logic operator into an 8-bit mask
    that gates output templates.
  - Latency 184–254 ns analogue to analogue, depending on converter features. The FPGA
    logic contributes 5 cycles = 10 ns; "the rest" is converter latency.
- **Errors:**
  - Mostly checked in Python before the run: period too short for the last event,
    off-grid times, overlapping stores [S IMP-api-p, IMP-cl 2.2].
  - Since v2.6 runs "abort early if data corruption is detected" [S IMP-cl].
  - Run-time behaviour on overlap or a lagging sequencer is not documented.

### Other modes

- **Lock-in:** 192 generators and 192 demodulators. Frequencies are tuned to multiples of
  the measurement bandwidth for zero Fourier leakage [S IMP-ds, IMP-api-l].
- **Spectral (FFT) mode:** 2 GHz bandwidth, gap-free averaging [S IMP-ds].

### Software and licences

- **Python package `presto` 2.17.1:** delivered by a personal download link with the unit
  [S IMP-setup]. No licence is published, only "Copyright © … Intermodulation Products AB"
  [IMP-stab]. *Inference:* proprietary, as is the firmware.
- **Open repositories:**
  - MIT: presto-measure, presto-demo, the Labber driver, the Metronomo API.
  - Apache-2.0: one feedback-engine firmware in Rust [IMP-gh].
- **Simulation:** none beyond `dry_run=True`, i.e. no hardware connection [S IMP-api-p].
- **Price:** no public list price.

### Stated rationale

- **Direct digital synthesis on RFSoC:** it "eliminates external local oscillators and
  analog IQ mixers, expensive components ... with imperfections that necessitate
  calibration" [P IMP-paper §I]. It also avoids LO leakage, imbalance and drift [§II B 1].
  The aims are cost, scalability and power efficiency, borrowing from 5G and
  software-defined radio [§I].
- **Fixed firmware modes rather than user FPGA code:** FPGA programming is "tedious and
  difficult" for physics labs [P §II B].
- **Filters:** they admit band-pass filtering is needed at microwave frequencies with this
  approach [P §III A].
- **Evidence:** randomized benchmarking at 99.972 %, limited by the qubit; they conclude
  the instrument is "an insignificant source of error" [P §III C].

---

## 4. Qblox

### Hardware

**Cluster** [S QB-rfcl]:
- 20 module slots plus a management module (CMM), 1100 W.
- Host link: 1 GbE through the CMM.
- Clock: 10 MHz reference in and out.
- Monitoring: temperature flags per component, status updated every 1 ms. Identification by
  `*IDN?`.
- "Up to 120 Q1 sequence processors" per rack [M QB-prod].

**Modules:**

| Module | Channels | Converters | Range, bandwidth | Other | Source |
|---|---|---|---|---|---|
| QCM | 4 out | 16 bit at 1 GS/s | ±2.5 V; >190 MHz | <6.5 nV/√Hz; 4 markers; 6 sequencers; predistortion filters | [S QB-qcm] |
| QRM | 2 out, 2 in | 12 bit | out >300 MHz; in >350 MHz | input <4 nV/√Hz at 26 dB gain; 6 sequencers | [S QB-qrm] |
| QCM-RF II | 2 out | 16 bit at 1 GS/s | 2–18.5 GHz via IQ mixer with internal LO; 500 MHz | +10 dBm; SFDR >54 dBc including LO leakage and image; IF resolution 0.25 Hz | [S QB-qcmrf] |
| QRM-RF | 1 out, 1 in | 12 bit at 1 GS/s | 2–18.5 GHz; 750 MHz | SFDR −50 dBc | [S QB-qrmrf] |
| QRC (newer, RFSoC) | 6 out, 2 in | DAC 14 bit at 5 GS/s, ADC 15 bit at 5 GS/s | 0.1–10 GHz (product page: 0.2), "hybrid DDS and single-mixing"; 800 MHz | up to 8 carriers per channel; 8 readout and 4 control sequencers; 7 M bins; up to 10 per Cluster (marketing) | [S QB-qrc; M QB-qrcprod] |
| QTM | 8 digital I/O | – | – | 20 ps rms time tagging; one sequencer per channel | [S QB-qtm] |
| QSM | 8 DC | 28 bit effective | ±10 V | <20 nV/√Hz at 100 Hz; update every 2 ms | [S QB-qsm] |

**SYNQ** (synchronisation between clusters):
- Sequencers align "to within 300 ps" [S QB-synq].
- SYNQ cables are daisy-chained, but the 10 MHz reference must go out in a star
  [S QB-synq].
- Maximum cluster count and jitter are not stated.

### Q1 sequence processor

The most completely documented real-time architecture in this survey [S QB-seq, QB-q1asm]:

- **Structure:**
  - Each sequencer is a "processing unit in the module FPGA … similar to a core in a CPU".
  - Its classical "Q1 core" does arithmetic and branching, and pushes real-time
    instructions, each with a copy of the latched parameters, into a **32-entry queue**.
  - The real-time core executes them. Each instruction lasts exactly its `duration`.
  - A full queue stalls the Q1 core.
  - The documented contract: wall time is set "only by the duration argument of RT
    instructions".
- **Timing:**
  - Q1 cycle 4 ns. ALU instructions take 12–24 ns; a taken jump 16 ns.
  - Real-time durations: at least 4 ns, on a 1 ns grid.
  - Scheduler constants: `GRID_TIME = 1` ns, `MIN_TIME_BETWEEN_OPERATIONS = 4` ns,
    `MIN_TIME_BETWEEN_ACQUISITIONS = 300` ns [S QB-const].
  - Loop overhead is about 24 ns; a 40 ns step inside a loop stalled in a Qblox tutorial
    [S QB-ncotut].
- **Memory:**
  - Instructions: 16,384 per control sequencer, 12,288 per readout sequencer.
  - Registers: 64 × 32 bit.
  - Waveforms: 16,384 samples per sequencer, at 1 sample/ns.
  - Scope: 16,384 samples, shared per module.
  - Bins: 3 M per module (7 M on the QRC).
  - Square integration up to 16 ms [S QB-ctrl, QB-ro, QB-faq].
- **NCO:**
  - 0.25 Hz steps, ±500 MHz.
  - `reset_ph` clears the accumulated phase.
  - Whether phase follows absolute time is not documented.
- **Instructions:**
  - Parameter setters latched until the next real-time instruction: `set_freq`, `set_ph`,
    `set_awg_gain`, `set_cond` and others.
  - Real-time instructions: `play`, `acquire`, `acquire_weighted`, `wait`, `wait_sync`,
    `upd_param` and others.
  - LINQ instructions: `fb_*`.
  - Sweeps are register loops [S QB-q1asm].

**Status flags:** 57 sequencer flags plus system flags, documented with cause and fix
[S QB-defs, QB-trouble]. They are the closest commercial analogue to P4/R1/R3. Those
relevant to timing and loss:

| Flag | Meaning |
|---|---|
| `SEQUENCE_PROCESSOR_RT_EXEC_COMMAND_UNDERFLOW` | The real-time queue ran empty: Q1 time exceeded real-time time, typically in tight loops. Rule: real-time durations in a loop must be at least the Q1 instruction time. `wait 0` suspends the guard. |
| `..._DATA_OVERFLOW` / `..._EVENT_OVERFLOW` | The event processor could not keep up. |
| `ACQ_BINNING_FIFO_ERROR` | Acquisitions too close together: keep 300 ns between starts. A buffer allows bursts of up to 7. |
| `ACQ_BINNING_OUT_OF_RANGE` | Accumulator overflow. |
| `ACQ_BIN_INDEX_INVALID` | Bin index out of range. |
| `ACQ_SCOPE_OVERWRITTEN_PATH_n` | Scope data overwritten. |
| `TRIGGER_NETWORK_CONFLICT` | Triggers fewer than 252 ns apart. |
| `TRIGGER_NETWORK_MISSED_INTERNAL_TRIGGER` | An internal trigger was missed. |
| `OUTPUT_OVERFLOW` | The summed output exceeds the DAC range. |
| `DIO_TIMETAG_DEADLINE_MISSED` (QTM) | A time-tag deadline was missed. |
| System flags | `PLL_UNLOCKED`, `CLOCK_INSTABILITY`, `MULTI_TILE_SYNC_FAILURE`, `MODULE_FIRM_OR_HARDWARE_INCOMPATIBLE`, `TEMPERATURE_OUT_OF_RANGE`. |

The flags name the sequencer and the kind of fault. *Inference from the documentation:*
they do not record the time or instruction of the first fault.

### Feedback

- **Trigger network** [S QB-trig]:
  - 4 backplane lines carry 15 addresses; each sequencer has 15 counters with thresholds,
    and `set_cond` gates real-time instructions with a logic function.
  - Network latency 212–239 ns. The range comes from a 28 ns trigger grid that "adds up to
    24 ns".
  - End-to-end feedback 388 ns (40 + 109 + 239 ns, zero time of flight). The FAQ and the
    scheduler (`TRIGGER_DELAY = 364e-9`) give slightly different figures.
- **LINQ** (message-based feedback) [S QB-linq]:
  - 8-bit message IDs; a 32-entry feedback queue per sequencer.
  - Latency from Q1 core to destination queue, excluding I/O:

    | Payload | Same sequencer | Within module | Across modules |
    |---|---|---|---|
    | Thresholded bit | 160 ns | 250 ns | 472 ns |
    | Register value | 60 ns | 150 ns | 380 ns |

  - "bounded, guaranteed latency … fixed number of firmware clock cycles" [M QB-linqwp].
  - "QEC loop under 650 ns" [M QB-linqwp].
  - Cross-cluster LINQ is not documented.

### Software and licences

- **qblox-instruments:** BSD-4-Clause (with the advertising clause). The Q1ASM assembler is
  shipped as prebuilt binaries; no source found [QB-gl-inst].
- **quantify-core, quantify-scheduler and qblox-scheduler** (Qblox's continuation, 1.0 in
  2026-10): all BSD-3-Clause [QB-pypi].
  - The scheduler compiles schedules of gates and pulses to Q1ASM.
  - Its `constants.py` is a machine-readable statement of the hardware limits [S QB-const].
- **Dummy cluster:** runs the real assembler, so programs are assembled and checked, but
  does **not** execute Q1ASM. Results are injected by the user; its docstring calls the
  responses "largely artificially constructed" [S QB-dummy].
- **Price:** no public list price.

### Stated rationale

- **Distributed sequencing:** modules "execute control and readout operations on a small
  number of qubits by incorporating processors capable of sequencing pulses … in real
  time", with results exchanged over an "extended star network" [P QB-aps22].
- **The two-stage pipeline:** the documented wall-time rule shows its purpose: timing is
  deterministic while the classical core does slower work [S QB-seq].

---

## 5. Keysight

### Hardware

The Quantum Control System (QCS) is built from M5000-series PXIe modules in an M9046A
chassis, with M9032A or M9033A modules synchronising chassis [S KS-s1, KS-s4].

| Unit | Key figures | Source |
|---|---|---|
| M5300A RF AWG (4 channels, 2 slots) | 14 bit; 38.4 GSa/s output (4.8 GSa/s baseband per channel); 2 GHz instantaneous bandwidth; NCO 0–18 GHz, "directly synthesized RF … direct digital I/Q modulation"; > −2 dBm to 14 GHz; −157 dBm/Hz; −130 dBc/Hz at 8 GHz, 10 kHz offset; SFDR −70 dBc excluding, −55 dBc including the interleave spurs near 9.6 GHz; 1 GSa and 4096 waveforms per channel; minimum waveform 64 samples = 13.3 ns; PCIe x8 Gen 3; FPGA XCVU35P with a user sandbox ("1/6" in the table, "approximately 25%" in the text); 110 W | [S KS-s1; M KS-s7] |
| M5301A baseband AWG (4 channels) | 14 bit; 2.4 GS/s; ±2.5 V; 400 MHz; settling <1 µs to 99.999 %; 20 µV/°C; −145 dBm/Hz | [S KS-s1] |
| M5200A digitizer (4 channels) | 12 bit at 4.8 GSa/s; DC–2 GHz; **1 GSa per channel**; ENOB about 8.1; skew <75 ps across modules (aligned); optional peer-to-peer streaming to the M5300A over the backplane | [S KS-s2] |
| M5201A downconverter (4 channels) | RF 2–16 GHz (ordering guide: 3–16 GHz) to IF up to 2.4 GHz; shared internal LO; noise figure 8 dB; FPGA KU15P | [S KS-s1, KS-s4] |
| M5302A digital I/O | 28 LVDS + 8 SMB; HVI time resolution 3.33 ns; ±250 ps uncalibrated skew | [S KS-s1] |
| M9046A chassis | 18 slots, 4U; 2.4 GHz reference distributed to modules on equal-length cables; 0.5–2.1 ps integrated jitter at 4–16 GHz | [S KS-s19, KS-s4; M KS-s5] |
| DC bias | M9614A SMU, 5 channels | [S KS-s4] |
| Legacy M3202A AWG | 1 GSa/s; 12 or 14 bit (the two data sheets disagree); 10 ns trigger resolution; <150 ps skew across modules; Kintex-7 | [S KS-s8, KS-s9] |

### Real-time architecture

- **HVI / PathWave Test Sync Executive:** each instrument has one or more "HVI engines"
  running compiled binaries in parallel [S KS-s12, KS-s13].
  - "Sync" statements run in lockstep across engines; local statements run per engine.
  - Engine clock: 300 MHz (3.33 ns) on M5000 modules, 100 MHz on M3000 modules.
- **Timing contract:** "HVI either meets the specified time exactly, or it generates an
  error", at compile time. A delay more than 100 ps off a clock multiple is an error
  [S KS-s13]. Run-time underrun behaviour is not public.
- **Feedback:**
  - Data passes between FPGA sandboxes by "Fast Data Sharing" with "known fixed low
    latency" [S KS-s12]. KS2201A says "latency concepts are application specific".
  - M3000: digitizer-to-AWG decision in "x100 ns" [M KS-s11].
  - **No QCS feedback latency is published.**
- **Labber add-ons:** "Dynamic Pulse Generation" uploads parametric pulse primitives to the
  FPGA [S KS-s15].
- QCS sequencer internals (loops, sweep limits, sequence memory) are not public.

### Software and licences

- **QCS:**
  - A Python API with a YAML map from qubits to instruments.
  - Backends: "Printing", "Plotting" (visualisation without hardware) and "Waveform
    Upload" [S KS-s3].
  - Licences are priced per chassis count (1 to 60 chassis) [S KS-s3, KS-s4].
  - No package on PyPI; the SDK manual sits behind a login.
- **Labber:** proprietary, by subscription. The Labber driver repository is MIT [KS-s17].
- **True-Q:** proprietary [S KS-s16].
- **PathWave FPGA** imports Vivado IP into the sandbox by partial reconfiguration
  [S KS-s1].
- **Price:** no public list prices.

### Stated rationale

- Analogue LOs and mixers "require frequent calibration, introduce leakage noise, and
  contribute to slow drifts", and the M5000 "fully eliminates the need for these
  components" [M KS-s1].
- *Inference:* readout still goes through the analogue M5201A downconverter, so the claim
  holds for the drive side only.

---

## 6. Other systems (briefly)

**Already covered in `qick2-prior-art.md`:** QubiC (LBNL, one core per qubit), RISC-Q
(Maryland, RISC-V in C), Acadia (Yale, central sequencer plus the ARM cores).

**ARTIQ + Sinara** (M-Labs and others; open; mainly trapped ions) [S AR-rtio; P AR-2111]:
- **Model:** the kernel CPU writes timestamped events into per-channel FIFOs, and the
  gateware fires them at their timestamps (the same family as QICK tProc v2).
  - Coarse clock 125 MHz; fine unit about 1 ns.
  - 8 dispatch lanes: "a hard limit on the number of RTIO output events that may be
    emitted within one coarse cycle".
- **Errors**, the most explicit lateness semantics found:
  - `RTIOUnderflow`, an event already in the past when submitted, is a synchronous,
    catchable exception with channel, timestamp and slack.
  - A full output FIFO stalls the CPU.
  - Sequence errors, collisions and busy channels drop the event and are reported
    asynchronously. *Inference from the gateware* (`gateware/rtio/core.py`): a sticky
    3-bit register latches the channel of the **first** error of each kind; the runtime
    logs it, and the host is warned when the kernel finishes.
- **Throughput:** sustained CPU event rate 376–725 ns per event on Zynq; DMA playback one
  event per 32 ns [P AR-2111].
- **Licences:** ARTIQ is LGPL-3.0 or GPL-3.0 (both files present); Sinara is CERN-OHL.
- **Phaser AWG:** 1.25 GS/s, 16 bit, with an optional IQ upconverter to 4.8 GHz
  [S AR-phaser].

**Tabor Proteus** [S TB-ds; M TB-web]:
- 9 GS/s, 16 bit, direct to "2nd Nyquist, 8GHz".
- Task-table sequencer with 64 k tasks per channel.
- Digitizer option at 5.4 GS/s.
- Dynamic-control latency "<250ns" for fast segments.
- FPGA Kintex UltraScale XCKU060.

**QuEL QuBE and QuEL-1 SE** (Japan) [P QE-2606, QE-2511]:
- AD9082 converters (DAC 12 GS/s, 16 bit; ADC 6 GS/s, 12 bit).
- QuBE mixes an IF of 1.25–3.25 GHz with a 10.5–11.5 GHz LO. QuEL-1 SE drives control
  directly from the DAC at 2–5.8 GHz and mixes readout.
- Up to 12 units on a shared time counter.
- No feedback figure.

**Rigol SPQ** [S/M RG-ds]:
- 14 bit, 4–10 GSa/s, 0.1–9.8 GHz in the second Nyquist zone; 128 channels per 4U.
- "minimum feedback time is 280 ns" [M]; module-to-module "<500 ns" [S].

**SpinQ** [M SQ-web]: AWGs at 2–10 GSa/s, 3–9.8 GHz. Few details.

**Software-only vendors:**
- Qruise: software and digital twins, no control hardware [M QR-web].
- Riverlane: decoders, with "under 400ns" interface round trip [M RV-press].

**Academic systems:**

| System | Hardware | Real-time model | Feedback | Licence | Source |
|---|---|---|---|---|---|
| ICARUS-Q (CQT Singapore) | XCZU29DR; direct to the third DAC Nyquist zone, ADC in zones 5–9 | playback buffers of about 33 µs | trigger swaps memory banks in 20 ± 5 ns; no measure-to-act loop | – | [P IC-2112] |
| SQ-CARS (IISc) | ZCU111 with on-chip NCOs and multi-tile sync | – | DAC-to-ADC round trip 250 ns | – | [P SC-2203] |
| QiController (KIT) | RFSoC at 1 GSPS complex baseband with external IQ mixers | one custom 36-instruction RISC-V-like sequencer per qubit, 4 ns steps; up to 10 per RFSoC | "a few hundreds of nanoseconds" | not found | [P QI-trets] |
| QuTech CC-Light / eQASM | – | VLIW with explicit timing points, 20 ns cycle | 92 ns fast conditional, 316 ns full feedback; a conflicting operation raises an error and "the quantum processor stops" | – | [P EQ-1808] |
| BBN APS2 + TDM | 14 bit at 1.2 GS/s | 6.66 ns granularity | 430 ns loop, with a published budget: ADC 32, DSP 56, TDM 10, serial link 210, APS2 jump 53, DAC 29 ns | open (APS2-TDM MPL-2.0) | [P BB-1704; S BB-specs] |
| Sandia Octet (ions) | RFSoC, 16 DDS cores | spline-interpolated parameters on one global counter | – | – | [P OC-2104] |
| Qibosoq | QICK firmware | – | no feedback | Apache-2.0 | [P QB-2310] |

**Integrated vendors:**
- IBM: feedforward "around ~600ns" [M IBM-blog].
- Rigetti: about 1 µs broadcast and feedback for reset [P RI-2001]; 9.6 µs for 9 rounds of
  decoding with Riverlane [P RI-2410].
- Google: decoder latency 63 µs [P GO-2408]; no control-electronics specification.

---

## 7. Synthesis

### (a) Key numbers

The QICK column is the stock ZCU216 tProc v2 design in this repository [R]. Its firmware
facts are from `firmware/projects/qick_tprocv2_216_standard/bd_2023-1.tcl`,
`qick_lib/qick/drivers/generator.py` and `slab/notes/readout-limits.md`; the converter
limits are AMD's for the XCZU49DR [S AMD-zcu216].

| | QICK (ZCU216, tProc v2) | QM OPX1000 (MW/LF-FEM) | ZI SHFQC+ / HDAWG | Qblox Cluster (QCM-RF II, QRM-RF; QRC) | IMP Presto-16 | Keysight QCS (M5300A, M5200A) |
|---|---|---|---|---|---|---|
| Analogue path | direct RF, Nyquist zones 1–2 (mix-mode) | MW: digital up-conversion, 3 analogue bands (*inferred* direct RF) | double superheterodyne (SHF); direct (HDAWG); ZQCS direct RF from 2026 | IQ mixer + LO; QRC: RFSoC hybrid | direct RF, higher zones | drive: direct RF in zone 1; readout: analogue downconverter |
| DAC | 14 bit; 9.58 / 6.88 GS/s in the stock build (about 10 GS/s maximum) | 16 bit; 1 GS/s IQ (MW), 2 GS/s (LF) | 14 bit at 6 GSa/s (2 GSa/s baseband); HDAWG 16 bit at 2.4 GSa/s | 16 bit at 1 GS/s; QRC 14 bit at 5 GS/s | 14 bit, up to 10 GS/s | 14 bit, 38.4 GSa/s output |
| ADC | 14 bit at 2.4576 GS/s (2.5 maximum) | 12 bit | 14 bit at 4 GSa/s | 12 bit at 1 GS/s; QRC 15 bit at 5 GS/s | 14 bit at 2.5 GS/s | 12 bit at 4.8 GSa/s |
| Frequency, instantaneous bandwidth | about 0–10 GHz output, depending on zone and filters | 0.05–10.5 GHz; 2 × about 800 MHz per output | DC–8.5 GHz; ±500 MHz | 2–18.5 GHz; 500–750 MHz (QRC 0.1–10 GHz, 800 MHz) | 0.01–9 or 10 GHz; 1 GHz | 0–18 GHz; 2 GHz |
| Channels per unit | 16 DAC / 16 ADC per board (stock: 15 generators, 10 readout buffers) | 8 out + 2 in per FEM; 8 FEMs per 3U | 6 control + 1 readout per 19" box; HDAWG 8 | 2+1 RF per module; 20 modules per Cluster | 16 / 16 per 2U | 4 per module; 18-slot chassis |
| Timing grid | 2.33 ns (430 MHz timing clock) | 4 ns (1 ns for time tags) | 4 ns sequencer; 16-sample waveform granularity | 1 ns grid, 4 ns minimum | 2 ns | 3.33 ns (HVI) |
| Minimum pulse spacing (sustained) | 3 generator clocks per pulse, but the single core limits overall throughput | not stated | 1 command-table entry per 4 ns; waveform ≥16 samples (8 ns) | 4 ns real time if Q1 keeps up; loops about 24 ns | not stated; 10,736 events per sequence | 64 samples (13.3 ns) minimum waveform |
| Waveform memory per channel | 2^N × 16 samples per full-speed generator (N = 10–12) | 2^16 samples (OPX+) [M\*] | 96 kSa (SHF); 64–500 MSa (HDAWG) | 16 k samples per sequencer | 16 × 1022 complex points | 1 GSa |
| Trace / acquisition memory | 4096 samples (13.3 µs) per dynamic readout, stock build | about 16 µs raw | 64 kSa scope (about 16 µs); 2^19 results | 16 k samples scope; 3 M bins | 524 µs per window; about 268 ms total, shared by all inputs | 1 GSa per channel |
| Minimum readout spacing | 4 readout cycles = 13 ns gap (simulated) | not stated | 440 ns (holdoff counter) | 300 ns sustained, bursts of 7 (flag) | not stated | not stated |
| Feedback latency | readout to tProc register about 70–90 ns (estimated); end to end not specified | <120 ns [M\*] | 350 ns local, <530–550 ns global [M] | 388 ns trigger network [S]; LINQ 160–472 ns excluding I/O [S] | 184–254 ns [S] | not public |
| Lateness and loss reporting | upstream silent; lab build flags lost queue pushes | compile-time strict timing; run time not documented | compile warnings; readout holdoff counter | 57 run-time flags including real-time underflow | pre-run checks; aborts on detected corruption | compile-time "exactly or error" |
| Sync between units | none built in | QSync tree, 1 + 4 per level; no skew figure | ZSync star, 18 or 56 ports; 1.6 ns skew, 200 ps repeatability | SYNQ <300 ps | Metronomo, 7 units (49 untested) | PXIe backplane + M9032/33A; <75 ps digitizer skew |
| Host link | 1 GbE | 1 GbE + 100 GbE + PCIe card | 1 GbE, USB 3 | 1 GbE | 1 GbE | PCIe Gen 3 x8 |
| Open software | everything, MIT | client SDK BSD-3; compiler and firmware closed | LabOne Q compiler Apache-2.0 (to SeqC); SeqC compiler closed | scheduler BSD-3; assembler binary only | scripts MIT; API unlicensed | Labber drivers MIT only |
| List price | ZCU216 kit US$16,995 on AMD's page, US$18,762 at DigiKey [M\* AMD-zcu216] | none public | HDAWG CHF 19,400 | none public | none public | none public |

### (b) Architectural families

**By who issues each pulse:**

1. **A processor issues every pulse into timed queues, one processor for the whole
   system:** QICK tProc v2, ARTIQ, QuTech CC, Acadia. Throughput is limited by the one
   core.
2. **A processor issues every pulse, one per channel, element or qubit:**
   - Qblox Q1: Q1 core plus real-time core, per sequencer.
   - ZI AWG core: per channel, or per channel pair on HDAWG.
   - QM PPU: per element thread, several cores per module.
   - Keysight HVI: per-module engines.
   - QubiC, RISC-Q, QiController.

   This is the dominant commercial pattern. Throughput scales with channels; feedback
   across channels needs a network (LINQ, ZSync/PQSC, QSync, Fast Data Sharing).
3. **Fixed-function event lists and tables, with no user processor per pulse:** Presto
   (event list, lookup tables, template-matching logic), Tabor task tables, ICARUS-Q
   buffers. This family has the simplest timing and the lowest feedback logic latency
   (Presto: 10 ns of logic), but no general branching.

QICK II's draft (per-channel players plus a conductor) is family 3 for the pulses and
family 2 or 1 for the decisions. *Inference:* no commercial system sits exactly there.
ZI's command table plus per-channel sequencer is the closest, since a table entry carries
a whole pulse with its parameters.

**By analogue path:**
- **Direct RF:** QICK, Presto, ICARUS-Q, SQ-CARS, Keysight M5300A (drive), QM MW-FEM
  (*inferred*), Qblox QRC, ZI ZQCS, Rigol, QuEL-1 (control).
- **IQ mixer with LO:** Qblox QCM-RF and QRM-RF, QM Octave, QiController, Sinara Phaser.
- **Double superheterodyne:** ZI SHF+.
- **Single superheterodyne from an IF:** QuBE.

The newest product of each of the four large vendors is direct RF (QM MW-FEM 2024, Qblox
QRC, Keysight M5300A, ZI ZQCS 2026). That ZI moved too is the strongest signal.

### (c) The QICK II properties against what vendors state

"States" means the vendor documents the property or a close equivalent. "Best published"
gives the best figure we found, with its kind.

| # | Who states it | Silent | Best published | Our target |
|---|---|---|---|---|
| P1 spacing ≤10 ns, all channels | ZI (one table entry per 4 ns; 8 ns waveforms); Qblox (4 ns real time); Presto (2 ns grid); Keysight (13.3 ns minimum waveform) | QM (no minimum spacing published) | 4 ns per instruction (ZI, Qblox) [S] | ordinary as a per-channel figure |
| P2 sustained indefinitely | Qblox (explicit rule: holds while real-time time ≥ Q1 time, otherwise a flag); ZI (prefetch queues; HDAWG cache rule) | QM, Keysight; Presto (bounded by 10,736 events) | none states it unconditionally | **ambitious**: everyone sustains only within a code-shape rule |
| P3 limits in a machine-readable board description | Qblox (`constants.py`); ZI (`zhinst-timing-models`) | QM, Presto, Keysight | Qblox constants [S] | ordinary in spirit; checked by the compiler would be better than anyone |
| P4 every late or lost event flagged, with kind, first channel and time | Qblox (underflow, trigger conflict, binning FIFO flags: kind and sequencer, no time); ARTIQ (underflow exception with channel and time; first-error channel latched for other kinds); ZI (readout holdoff counter only) | QM and Keysight check at compile time only; Presto | ARTIQ for semantics, Qblox for coverage | **ambitious**: no commercial system flags every event kind with its time |
| P5 no false flags | nobody states it | all | – | unique as a stated property |
| P6 identical samples for the same program and results | Keysight ("exactly or error"); ZI ("deterministic timing"); Qblox (wall time from real-time durations only) | QM outside strict timing (gaps are compiler-dependent) | – | unique in the "every board of the same build" form |
| P7 phase from absolute time | QM ("absolute timing (relative to global timestamp)" [M]; `reset_global_phase`); ZI (8 oscillators per channel, coherent switching); Presto (one clock) | Qblox (not documented) | – | expected by users; the precise statement would be new |
| P8 stated constant feedback latency per path | ZI (cycle-exact model as code); Qblox (LINQ "fixed number of firmware clock cycles" [M] and a table; trigger network a 212–239 ns *range*); Presto (184–254 ns depending on converter settings) | Keysight (QCS) | QM <120 ns [M\*]; Presto 184 ns [S]; APS2 budget table [P] | ordinary to state; ambitious if constant to the clock with converter and logic parts separated |
| P9 integer clock ratios | all vendors use 4 ns or 3.33 ns sequencers locked to the sample clock (ZI: sample rate / 8) | – | – | ordinary; Qblox's 28 ns trigger grid shows the cost of breaking it |
| P10 declarative sequences | LabOne Q (sections); qblox-scheduler (schedules); Keysight QCS (qubit level) | QM (QUA is imperative); Presto (event API) | – | ordinary |
| P11 C with a stock compiler | none commercial (QM QUA, ZI SeqC, Qblox Q1ASM, Keysight HDL sandbox); ARTIQ uses LLVM via a Python subset | – | – | **unique** among commercial systems |
| P12 slow compute by message with deadlines | QM OPNIC (2–4 µs [M\*], receive *blocks* the core); ZI ZQCS (RoCE [M]); Qblox (NVQLink [M]) | Presto, Keysight | about 3.3 µs round trip [M] | link ordinary; the deadline flag is unique |
| P13 emulator with hardware flags and margins | QM simulator (sample-level, "exact output"); LabOne Q OutputSimulator (re-parses SeqC; "Play queue starved") | Qblox dummy (assembles only), Presto (`dry_run`), Keysight (plotting backend) | QM [S] | margins and identical flags: unique |
| P14 formal model | none | all | – | unique |
| P15 compiler refuses provably late programs | QM (`strict_timing_`); Keysight HVI; LabOne Q (cache rule); Presto (period checks) | Qblox (run-time flag only) | – | ordinary |
| P16 stored sequence as versioned data in physical units | not found in what we read | all | – | unique as a promise |
| P17 programs independent of registers and memory sizes | all vendors' configuration layers (QM elements, LabOne Q device setup, scheduler hardware config) | – | – | ordinary |
| P18 build identifies itself | Qblox (`*IDN?`, `MODULE_FIRM_OR_HARDWARE_INCOMPATIBLE`); ZI (option nodes) | – | – | ordinary |
| P19 linear to 1 LSB | none | all | – | not addressed by anyone |
| P20 frequency-plan tool | none as a tool; Keysight states interleave spurs; Presto recommends filters per configuration; QM bands | – | – | unique as a tool |
| R1 exact windows; overlapping trigger flagged | Qblox (`ACQ_BINNING_FIFO_ERROR`, `TRIGGER_NETWORK_CONFLICT`); ZI (holdoff counter) | QM, Presto, Keysight | Qblox [S] | ordinary among the better vendors (QICK today is silent) |
| R2 back-to-back windows | Qblox 300 ns sustained; ZI 440 ns | QM, Presto, Keysight | QICK's 13 ns gap is already the best number found | **ambitious** (zero gap); no vendor is close |
| R3 no silent loss | Qblox (scope-overwritten, binning, accumulator flags); ZI (host streaming "may" lose data) | QM, Presto, Keysight | Qblox [S] | ordinary in kind; the host path is a gap everywhere |
| R4 sustained, host and burst rates stated separately | Qblox (300 ns sustained, burst of 7) | the rest; no vendor states host throughput | Qblox [S] | ordinary for sustained and burst; host rate unique |
| R5 feedback path independent of host load; read waits rather than returns stale data | ZI ("Get" waits for queues); QM (OPNIC receive blocks) | Qblox, Presto | – | expected |
| R6 results carry window index or time stamp | Qblox (bin indices, invalid-index flag); ZI (result logger) | – | – | time stamps per result: unique |
| R7 trace as an option on any measurement | Qblox (`set_scope_en` in the sequence); QM (raw ADC in the program); Presto (store windows in the sequence) | ZI (scope separate from QA results) | Presto [S] | ordinary |
| R8 per-shot or averaged traces per sweep point | Presto (hardware averaging into SDRAM); ZI scope (2^16 averages); QM (averages on the server) | Qblox (not clear) | Presto | ordinary |
| R9 ≥100 ms of trace per channel | Keysight M5200A (1 GSa per channel); Presto (268 ms shared) | QM, ZI and Qblox are at about 16 µs | Keysight 1 GSa per channel [S] | ambitious against QM, ZI and Qblox; shown to be possible on ZCU216 hardware by Presto |
| R10 all ADCs trace at once at a stated total rate | Presto (16 inputs at 1 GS/s into shared SDRAM) | ZI (SHFQA scope shrinks with more channels); Qblox (scope shared per module) | Presto [P] | done by Presto on the same board |

**Summary:**
- Ordinary, matching what users already get: P1 (as a per-channel number), P3, P7, P9,
  P10, P15, P17, P18, R1, R5, R7, R8.
- Ambitious, where vendors stop short: P2 unconditionally, P4 with time stamps, P8 constant
  to the clock, R2 (back-to-back windows), R9 on the scale of QM, ZI and Qblox.
- Unique, where nobody claims it: P5, P6 in its strong form, P11, P12's deadline flag, P13's
  margins, P14, P16, P19, P20 as a tool, R6 time stamps, the host-rate part of R4.

### (d) Same everywhere, and different

**Choices all (or nearly all) vendors made the same way** (likely right, or at least
expected by users):
- A sequencer clock of about 250–300 MHz (3.33–4 ns) locked to the converter clock by an
  integer ratio, with a finer grid for pulse start (1–2 ns, or sub-ns with sample shifts).
- Per-channel NCOs with digital modulation, several oscillators per channel, and
  parametric amplitude, phase and frequency updated in real time; waveform memories of only
  16–96 kSa per channel for envelopes.
- Demodulation, integration weights, thresholding, binning and averaging in the FPGA, with
  results, not samples, sent to the host by default.
- A 10 MHz (sometimes 100 MHz or 2.4 GHz) reference plus a proprietary sync and trigger
  link (ZSync, SYNQ, QSync, PXIe, Metronomo).
- Python as the user language, with hardware details hidden behind a configuration of
  elements or qubits.
- Closed gateware and a closed last compilation stage; some open upper layers.
- Feedback in the low hundreds of nanoseconds within a module, higher across modules.
- A GPU or CPU link announced by all three of the largest vendors.

**Choices that differ:**
- Where the sequencer sits (section 7b).
- Up-conversion: the industry has converged on direct RF.
- The language level: declarative (LabOne Q, qblox-scheduler, QCS) or imperative (QUA,
  SeqC, Q1ASM).
- Whether lateness is caught at compile time (QM, Keysight), at run time (Qblox, ARTIQ) or
  hardly at all.
- Trace memory: microseconds (QM, ZI, Qblox) or hundreds of milliseconds (Presto,
  Keysight).
- How much of the compiler is open.
- Feedback transport: trigger lines (Qblox trigger network, ZI DIO), message networks
  (LINQ, ZSync/PQSC) or shared memory between threads (QM).

### (e) Ten things QICK II should learn from them

1. **State the sustain rule and flag its violation.** Qblox's contract ("only by the
   duration argument of RT instructions") plus `RT_EXEC_COMMAND_UNDERFLOW` is P2/P4 in
   commercial form [QB-seq, QB-defs]. QICK II should keep the rule and add what Qblox lacks:
   the time and channel of the first fault.
2. **Latch the first error and deliver it with the result.** ARTIQ latches the channel of
   the first collision, busy or sequence error in a sticky register, and the host is warned
   when the kernel finishes; underflow is a synchronous exception [AR-rtio; gateware source].
   This is the P4 delivery model to copy, extended with the time stamp.
3. **Use Qblox's flag list as a checklist.** It includes faults QICK II's draft does not
   yet name: trigger-network conflict, accumulator out of range, scope overwritten, summed
   output overflow, PLL unlocked, clock instability, multi-tile sync failure, firmware or
   hardware mismatch, temperature [QB-defs].
4. **Keep foreign clock grids out of the feedback path.** Qblox's 28 ns trigger grid turns
   a fixed delay into a 212–239 ns range [QB-trig]. This argues directly for P8 and P9.
5. **Publish the latency model as code, split into converter and logic parts.** ZI ships
   `zhinst-timing-models` [ZI-fbmodel]; BBN published a per-stage budget [BB-1704]; Presto
   shows its 184 ns is mostly converter latency with only 10 ns of logic [IMP-paper]. QICK
   II's P8 constants should be generated from the build and broken down the same way.
6. **One table entry per pulse, executed in one cycle.** ZI's command table bundles wave,
   phase, amplitude and oscillator, and ZI says it is "more transparent" for timing
   [ZI-qcpdf]. This supports the draft's pulse table and schedule entries. ZI's 8
   oscillators per channel are the commercial answer to coherent frequency switching (P7).
7. **Direct RF is now mainstream; spurs and filters are the price.** All four large vendors'
   newest products are direct RF. Presto, on QICK's own board, needs band-pass filters and
   recommends them per configuration [IMP-paper, IMP-dac]; Keysight specifies SFDR with and
   without interleave spurs [KS-s1]. P20's tool and an SFDR stated that way are worth
   having; ZI's double-superheterodyne study shows where an IQ mixer loses [ZI-dsh].
8. **Long traces are a solved problem on this hardware.** Presto stores 524 µs windows and
   about 268 ms in total on a ZCU216, for 16 inputs at once [IMP-ds, IMP-paper], and
   Keysight gives 1 GSa per digitizer channel [KS-s2]. R9 and R10 are realistic, and would
   place QICK II far above QM, ZI and Qblox (about 16 µs each).
9. **State sustained and burst readout rates separately, and flag both.** Qblox's 300 ns
   sustained plus a burst of 7 is exactly R4's form [QB-faq]; ZI counts holdoff errors
   above 1/(440 ns) [ZI-qcpdf]. QICK's measured 13 ns gap is already far ahead; the gain
   from QICK II is the flag and the stated burst depth.
10. **Make the emulator produce samples, and make it honest about feedback.** QM's
    simulator returns sample-level outputs and is presented as "exact" [QM-sim]. LabOne Q's
    re-parses generated SeqC but plays one fixed branch, and Qblox's dummy only assembles
    [ZI-gh, QB-dummy]. The weaknesses users can see in these tools are what P13 should
    avoid: model feedback, and report the same flags as the hardware.

Also worth noting:
- Presto's player-level fast branch (template match, then a logic operator, then a mask on
  templates) is the lowest-latency feedback found, which supports the draft's "fast branch".
- QM's blocking GPU receive is the behaviour P12 should replace with a deadline flag.
- Every vendor keeps the last compilation stage closed. A fully open toolchain under the
  MIT licence is QICK II's clearest distinction.

### (f) What we could not find publicly

- **Quantum Machines:** full spec sheets (behind a form); MW-FEM converter part and
  Nyquist scheme; LF-FEM noise; input noise figure; OPX1000 waveform and instruction memory;
  minimum pulse length; cross-FEM and cross-chassis feedback latency; chassis skew and jitter
  and the maximum chassis count; FPGA part; run-time behaviour on timing faults; a
  peer-reviewed DGX Quantum latency. QM's own web pages could not be fetched, so the
  marketing figures are unverified.
- **Zurich Instruments:** end-to-end feedback latency as a specification; the ZSync
  specification; the old SHF (non-plus) figures; input noise figure; which FPGA is in
  which product; ZQCS feedback latency and price; LabOne licence terms (not checked).
- **Intermodulation Products:** licence of the `presto` package; power consumption;
  definitions of the DAC modes; minimum event spacing; host throughput; run-time error
  behaviour; tests of the cascaded Metronomo.
- **Qblox:** FPGA parts; whether NCO phase follows absolute time; maximum SYNQ chain length
  and jitter; cross-cluster LINQ latency; assembler and firmware source.
- **Keysight:** any QCS feedback latency; QCS sequencer limits; inter-chassis skew;
  self-calibration (the user guides are behind a login).
- **Integrated vendors (IBM, Google, Rigetti):** control-electronics specifications.
- **Prices:** for everything except the HDAWG.

---

## Sources (all accessed 2026-11-29)

### Quantum Machines

`dQM` = https://docs.quantum-machines.co

| Key | Source |
|---|---|
| QM-opx | dQM/1.2.4/docs/Hardware/OPX_hardware/ |
| QM-opx1000 | dQM/1.4.1/docs/Hardware/OPX1000_hardware/ |
| QM-fems | dQM/1.3.1/docs/Guides/opx1000_fems/ |
| QM-clock | dQM/1.3.1/docs/Guides/qop_clock/ |
| QM-overview | dQM/1.2.0/docs/Introduction/qop_overview/ |
| QM-features | dQM/1.2.2/docs/Guides/features/ |
| QM-timing | dQM/1.3.1/docs/Guides/timing_in_qua/ |
| QM-vars | dQM/1.3.1/docs/Guides/variables/ |
| QM-stream | dQM/1.3.1/docs/Guides/stream_proc/ |
| QM-sim | dQM/1.3.1/docs/Guides/simulator/ |
| QM-octave | dQM/1.3.1/docs/Hardware/octave/ and dQM/1.3.1/docs/Guides/octave/ |
| QM-dib | dQM/1.2.0/docs/Hardware/dib/ |
| QM-qdac | dQM/1.2.4/docs/Hardware/QDAC/ |
| QM-opnic | dQM/1.3.1/docs/Guides/OPNIC_Guide/ |
| QM-qop3 | dQM/latest/docs/Releases/qop3_releases/ |
| QM-pr | https://prnewswire.com/news-releases/quantum-machines-releases-new-control-system-that-utilizes-digital-direct-synthesis-to-deliver-record-analog-performance-and-qubit-control-density-302071330.html |
| QM-rle | https://tjr-lab.mit.edu/wp-content/uploads/2025/07/Quantum-Machines-RLE-seminar.pdf |
| QM-bench | arXiv:2303.03816 |
| QM-pat | https://patents.google.com/patent/US11245390 ; US12314815 |
| QM-diraq | https://thequantuminsider.com/2025/06/12/diraq-and-qm-achieve-real-time-quantum-gpu-integration-with-nvidia-dgx-quantum/ |
| QM-gh-sdk | https://github.com/qm-labs/qm-qua-sdk-public |
| QM-gh-tools | https://github.com/qua-platform/py-qua-tools |
| QM-gh-libs | https://github.com/qua-platform/qua-libs |
| QM-gh-quam | https://github.com/qua-platform/quam |
| QM-gh-qualibrate | https://github.com/qua-platform/qualibrate |

[M\*] figures come from search-engine summaries of www.quantum-machines.co pages (opx+,
see-full-opx-spec-sheet, request-the-full-opx1000-spec-sheet, pulse-processing-unit,
products/octave, products/nvidia-dgx-quantum, the FAQ and the blog).

### Zurich Instruments

| Key | Source |
|---|---|
| ZI-qc | https://docs.zhinst.com/shfqc_user_manual/specifications.html |
| ZI-qcpdf | https://docs.zhinst.com/pdf/ziSHFQC+_UserManual.pdf |
| ZI-sg | https://docs.zhinst.com/shfsg_user_manual/specifications.html |
| ZI-qa | https://docs.zhinst.com/shfqa_user_manual/specifications.html |
| ZI-hd | https://docs.zhinst.com/hdawg_user_manual/specifications.html |
| ZI-hdpdf | https://docs.zhinst.com/pdf/ziHDAWG_UserManual.pdf |
| ZI-uhf | https://docs.zhinst.com/uhfqa_user_manual/specifications.html |
| ZI-pq | https://docs.zhinst.com/pqsc_user_manual/specifications.html |
| ZI-pqfb | https://docs.zhinst.com/pqsc_user_manual/functional_description/feedback.html |
| ZI-qh | https://docs.zhinst.com/qhub_user_manual/specifications.html |
| ZI-ppc | https://docs.zhinst.com/shfppc_user_manual/specifications.html |
| ZI-fbproc | https://docs.zhinst.com/shfqc_user_manual/news/24_07/flexible_feedback_processing.html |
| ZI-fbmodel | https://docs.zhinst.com/labone_api_user_manual/reference/python/utils/feedback_model.html |
| ZI-lqsweep | https://docs.zhinst.com/labone_q_user_manual/core/functionality_and_concepts/03_sections_pulses/concepts/04_averaging_sweeping.html |
| ZI-lqsim | https://docs.zhinst.com/labone_q_user_manual/core/reference/simulator.html |
| ZI-fb | https://www.zhinst.com/en/applications/quantum-technologies/quantum-feedback-measurements/ |
| ZI-hdprod | https://www.zhinst.com/en/products/hdawg/ |
| ZI-launch | https://www.zhinst.com/en/blogs/fast-and-integrated-qubit-control-system-shfqc-launch-event/ |
| ZI-shfplus | https://www.zhinst.com/cn/news/quantum-leap-forward-zurich-instruments-unveils-shf-product-line-high-fidelity-qubit-control/ |
| ZI-dshblog | https://www.zhinst.com/en/blogs/how-double-superheterodyne-compares-with-iq-mixing-in-qubit-experiments/ |
| ZI-dsh | arXiv:2210.02513 |
| ZI-zqcs | https://www.zhinst.com/products/zqcs-quantum-control-system/ |
| ZI-amd | https://www.amd.com/content/dam/amd/en/documents/resources/case-studies/zurich-instruments-case-study.pdf |
| ZI-gh | https://github.com/zhinst/laboneq and the laboneq 26.10.1 wheel metadata on https://pypi.org/project/laboneq/ |
| ZI-pypi | https://pypi.org/pypi/zhinst-core/json (and zhinst-toolkit, zhinst-qcodes, zhinst-utils, zhinst-timing-models) |

### Intermodulation Products

| Key | Source |
|---|---|
| IMP-ds | https://intermod.pro/res/docs/presto_spec_sheet.pdf (dated 2026-05-12) |
| IMP-paper | Tholén et al., Rev. Sci. Instrum. 93, 104711 (2022), arXiv:2205.15253v3 |
| IMP-viv | http://web.archive.org/web/20240802182925/https://www.intermod.pro/res/docs/vivace_spec_sheet.pdf |
| IMP-api-p | https://intermod.pro/manuals/presto/source/pulsed.html |
| IMP-api-l | https://intermod.pro/manuals/presto/source/lockin.html |
| IMP-cl | https://intermod.pro/manuals/presto/CHANGELOG.html |
| IMP-dac | https://intermod.pro/manuals/presto/special/recommended_dac_config.html |
| IMP-setup | https://intermod.pro/manuals/presto/setup.html |
| IMP-stab | https://intermod.pro/manuals/presto/stability.html |
| IMP-metro | https://intermod.pro/products/metronomo |
| IMP-gh | https://github.com/intermod-pro |

### Qblox

`dQB` = https://docs.qblox.com/en/main

| Key | Source |
|---|---|
| QB-rfcl | dQB/products/architecture/cluster/rf_cluster.html |
| QB-qcm | dQB/products/architecture/modules/qcm.html |
| QB-qrm | dQB/products/architecture/modules/qrm.html |
| QB-qcmrf | dQB/products/architecture/modules/qcm_rf.html |
| QB-qrmrf | dQB/products/architecture/modules/qrm_rf.html |
| QB-qrc | dQB/products/architecture/modules/qrc.html |
| QB-qtm | dQB/products/architecture/modules/qtm.html |
| QB-qsm | dQB/products/architecture/modules/qsm.html |
| QB-synq | dQB/products/architecture/cluster/synq_linq.html |
| QB-seq | dQB/products/architecture/sequencers/sequencer.html |
| QB-ctrl | dQB/products/architecture/sequencers/control.html |
| QB-ro | dQB/products/architecture/sequencers/readout.html |
| QB-trig | dQB/products/architecture/sequencers/trigger_handling.html |
| QB-linq | dQB/products/architecture/sequencers/linq_based_feedback.html |
| QB-q1asm | dQB/products/qblox_instruments/q1/index.html |
| QB-faq | dQB/products/qblox_instruments/faq.html |
| QB-ncotut | dQB/products/qblox_instruments/tutorials/QRM/nco_control_adv.html |
| QB-defs | dQB/_modules/qblox_instruments/native/definitions.html |
| QB-trouble | dQB/troubleshooting.html |
| QB-dummy | dQB/_modules/qblox_instruments/ieee488_2/module_dummy_transport.html |
| QB-const | `constants.py` in https://gitlab.com/qblox/packages/software/qblox-scheduler |
| QB-gl-inst | https://gitlab.com/qblox/packages/software/qblox_instruments (LICENSE, REUSE) |
| QB-pypi | PyPI metadata for quantify-core, quantify-scheduler, qblox-scheduler |
| QB-prod | https://qblox.com/product/cluster |
| QB-qrcprod | https://www.qblox.com/qrc |
| QB-linqwp | https://qblox.com/resources/whitepapers/linq |
| QB-aps22 | https://archive.aps.org/mar/2022/g74/1 |

### Keysight

| Key | Source |
|---|---|
| KS-s1 | M5000 Series data sheet 3122-1571 (2026-02-12): https://www.keysight.com/us/en/assets/3122-1571/data-sheets/M5000-Series-High-Performance-PXI-System.pdf |
| KS-s2 | M5200A data sheet: https://www.keysight.com/us/en/assets/3126-1129/data-sheets/M5200A-PXIe-High-Speed-Digitizer.pdf |
| KS-s3 | QCS software data sheet 3122-1761: https://www.keysight.com/us/en/assets/3122-1761/data-sheets/Quantum-Control-System-QCS.pdf |
| KS-s4 | QCS ordering guide 3122-1762: https://www.keysight.com/us/en/assets/3122-1762/configuration-guides/QCS-Ordering-Guide.pdf |
| KS-s5 | QCS fact sheet 3124-1399: https://www.keysight.com/us/en/assets/3124-1399/product-fact-sheets/Quantum-Control-System.pdf |
| KS-s7 | M5300A flyer 3122-1992: https://www.keysight.com/us/en/assets/3122-1992/flyers/M5300A-RF-AWG.pdf |
| KS-s8 | M3202A data sheet 5992-1798: https://www.keysight.com/content/dam/keysight/en/doc/ungate/data-sheets/5992-1798.pdf |
| KS-s9 | M3202A technical overview 5992-1796: https://www.keysight.com/content/dam/keysight/en/doc/ungate/technical-overviews/5992-1796.pdf |
| KS-s11 | Low-latency feedback flyer 5992-2458: https://www.keysight.com/us/en/assets/7018-05850/flyers/5992-2458.pdf |
| KS-s12 | KS2201A data sheet: https://www.keysight.com/content/dam/keysight/en/doc/ungate/data-sheets/KS2201A-PathWave-Test-Sync-Executive.pdf |
| KS-s13 | Test Sync Executive user manual (2021): https://edadownload.software.keysight.com/eedl/pathwave/test_sync_executive/2020_update1.1/doc/PathWave_Test_Sync_Executive_User_Manual_03_24_21.pdf |
| KS-s15 | Labber technical overview: https://www.keysight.com/content/dam/keysight/en/doc/ungate/technical-overviews/M5401LxxA-Labber.pdf |
| KS-s16 | True-Q technical overview: https://www.keysight.com/content/dam/keysight/en/doc/ungate/technical-overviews/M5402AxxA-Quantum-Benchmark.pdf |
| KS-s17 | https://github.com/Labber-software/Drivers |
| KS-s19 | https://www.keysight.com/us/en/product/M9046A/m9046a-pxie-chassis--high-power--18-slots--24-gb-s.html |

### Others

| Key | Source |
|---|---|
| AR-rtio | https://m-labs.hk/artiq/manual/rtio.html ; source at https://github.com/m-labs/artiq (`gateware/rtio/core.py`, `firmware/runtime/rtio_mgt.rs`, `firmware/ksupport/rtio.rs`) |
| AR-2111 | arXiv:2111.15290 |
| AR-phaser | https://github.com/sinara-hw/Phaser/wiki ; https://m-labs.hk/artiq/manual/_modules/artiq/coredevice/phaser.html |
| TB-ds | https://www.taborelec.com/Files/Proteus_P9484D_Datasheet_2.2_Specifications.pdf |
| TB-web | https://www.taborelec.com/Quantum-Computing |
| QE-2606 | arXiv:2606.13010 |
| QE-2511 | arXiv:2511.04397 |
| RG-ds | https://download.rigol.com/en/Manual/Modular/SPQ/Datasheet_SPQ%20Digital%20Array%20Measurement%20%26%20Control%20Solution-EN-202506.pdf |
| SQ-web | https://spinquanta.com/products-services/quantum-control-and-measurement-system |
| QR-web | https://qruise.com/ |
| RV-press | https://quantumcomputingreport.com/riverlane-demonstrates-real-time-qec-latency-performance-advancements/ |
| IC-2112 | arXiv:2112.02933 |
| SC-2203 | arXiv:2203.01523 |
| QI-trets | https://publikationen.bibliothek.kit.edu/1000155498/150276884 (DOI 10.1145/3571820) |
| EQ-1808 | arXiv:1808.02449 |
| BB-1704 | arXiv:1704.08314 |
| BB-specs | https://libaps2.readthedocs.io/en/latest/specs.html |
| OC-2104 | arXiv:2104.00759 |
| QB-2310 | arXiv:2310.05851 |
| IBM-blog | https://www.ibm.com/quantum/blog/utility-scale-dynamic-circuits |
| RI-2001 | arXiv:2001.04449 |
| RI-2410 | arXiv:2410.05202 |
| GO-2408 | arXiv:2408.13687 |
| AMD-zcu216 | https://www.amd.com/en/products/adaptive-socs-and-fpgas/evaluation-boards/zcu216.html (XCZU49DR: 16 × 14-bit DAC up to about 10 GS/s, 16 × 14-bit 2.5 GS/s ADC; the page timed out for us, figures and prices from search summaries of it and of https://www.digikey.com/en/products/detail/amd/EK-U1-ZCU216-V1-G/14292308) |
