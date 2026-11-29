# Real-time control of the 20-bit bias DACs

Status: 2026-11-29, branch `lab/qick2-bias` (from `lab/qick2-design`). A desk study that
answers the lab head's request (IDEAS A21): "how to manage realtime control of the 20bit dacs.
Right now we use them only as dc sources set in software but they should be rampable in real
time at rates that are relevant for some things." The arithmetic is in
`slab/sim/bias_player/numbers.py` (stdlib Python, no board).

**Update, same day:** the lab head approved the bias player for current and future hardware.
It is now built for today's box, in simulation only (section 7): RTL in
`firmware/ip/qick2_bias_player_v1/`, reference model `qick.qick2.bias_emu`, xsim bench with
DAC11001A and bus-switch models in `slab/sim/bias_player/`, and the three library findings of
section 5 fixed on this branch (section 7.9). Nothing was synthesised or run on a board.
Section 7 supersedes sections 3.2-3.8 where they differ (the grid, the readback slot, the
start-up rule).

How each number is known:

- **[DS]** data sheet: TI DAC11001A/DAC91001/DAC81001, SLASEL0B (Oct 2019, rev. Jun 2020),
  downloaded and read in full; Vishay DG469 (document 71470), read; ADI ADA4004, figures quoted
  from a web search of the ADI data sheet (the PDF itself was not opened);
- **[SCH]** QICK box main-board schematic, sheet 4 "DAC_Bias", dated 2024-08-02 (SLAC public
  files, `meeg/qick/rfboard/qick_rf216/schematics/RF_MainBoard_8_2_24.pdf`), read from a 900 dpi
  rendering;
- **[FW]** this repository's firmware (`firmware/projects/qick_tprocv2_216_rfbv2_standard/`), and
  the public `qick_rf216_v2.hwh` from the same SLAC directory (the built parameters);
- **[CODE]** this repository's library (`qick_lib/qick/rfboard.py`, `qick_lib/qick/drivers/hardware.py`);
- **[C]** computed here from the above; **[A]** assumed; **[NF]** looked for and not found.

## Summary

- **Today.** Linux writes each DAC through a Xilinx AXI Quad SPI core, one 32-bit frame per
  update, SCLK 6.25 MHz (5.12 us on the wire) [FW, hwh]. All eight DACs share one bus through
  8:1 bus switches selected by S0-S2, so one DAC is addressed at a time; LDAC is tied to ground
  and CLR is held high by a constant in the bitstream [SCH, FW]. The update rate and timing
  are set by Python and Linux: not measured, estimated at 0.1-1 ms per call with
  millisecond-scale jitter [A].
- **The part** takes SCLK up to 50 MHz and updates at up to 1-1.2 MHz with its deglitcher; its
  glitch is 1 nV-s and its noise 7 nV/rtHz [DS].
- **The board's output stage sets the real limit**: 49.9 ohm plus the switch's 3.6 ohm into
  **1.0 uF** at every bias connector, so there is a **3 kHz low-pass with a 53.5 us time constant**
  [SCH, C]. Charging the 1 uF also limits the slope, to the amplifier's output current divided by
  1 uF, roughly 10-30 V/ms [C, A: current not found].
- **With firmware alone** (a "bias player" in the fabric that owns the bus), each DAC can be
  updated on a fixed grid. With a 26.88 MHz SCLK and all eight DACs plus one service slot, that
  is **83 kHz per DAC on a 12.05 us grid**. One DAC alone can be updated at up to 747 kHz, with the
  deglitcher's rate setting raised; it defaults to 0.5 MHz [C, DS]. Ramps run from 0.1 uV/s to
  about 10-20 V/ms. The staircase is invisible after the 3 kHz filter: under 0.2 uV of ripple at
  1 V/s and about 140 uV at 1 V/ms [C]. Rasters are faithful up to line rates of about 300 Hz
  (-0.04 dB) and usable to about 1 kHz (-0.5 dB, 19 degrees lag) [C].
- **As built** (section 7, simulation only): the readback slot carries both frames of a read at
  half SCLK, so the grid is **16.07 us (62.2 kHz per DAC)**, or 10.71 us (93.3 kHz) without
  readback. 17 xsim cases agree exactly with a Python model of the rules.
- **Not reachable on this box** without a board change: kHz-100 kHz raster lines and
  simultaneous updates of several DACs. Those are the hardware requests in section 4.

## 1. Today's path

### 1.1 Wiring [SCH sheet 4; FW]

| Signal | FPGA side | On the board |
|---|---|---|
| SCLK, SDIN, SDO, CLRn | `DAC_1V8_BIAS_*` on DACIO_00..03 (bank 87, LVCMOS18) | SN74AXC4T774 to 3.3 V (OE tied low, always on), then one SN74CBTLV3251 8:1 bus switch per signal, selected by S0-S2 |
| SYNCn | DACIO_04 | the same, through its own 3251. The eight SYNC lines and the eight CLR lines have 10 k pull-ups to 3.3 V on the DAC side, so a DAC that is not selected sees SYNC and CLR high |
| S0-S2 | DACIO_05..07 | second AXC4T774, fanned out with three CDCLVC1108 to the select pins of the five 3251s |
| SWEN | ADCIO_15, AXI GPIO | 4.7 k pull-down, then a CDCLVC1108 to the IN pin of all eight DG469 |
| LDAC (pin 18) | not connected | **tied to ground** on every DAC |
| ALARM (pin 19) | not connected | 10 k pull-up only |

So **one DAC at a time**: every bus signal, including SDO for readback and CLR, passes through
the 8:1 switch. A broadcast to several DACs, or a simultaneous update, is impossible on this
board.

In the stock rfbv2 image [FW `qick_tprocv2_216_rfbv2_standard/bd_2023-1.tcl:277-336`]:
`bias_spi` is `axi_quad_spi` with `C_NUM_TRANSFER_BITS` = 32, `C_NUM_SS_BITS` = 4,
`C_FIFO_DEPTH` = 16, `C_SCK_RATIO` = 16, `ext_spi_clk` = PS `pl_clk0` at 100 MHz [hwh]. So
**SCLK = 6.25 MHz** [C]. The four slave-select bits go through `qick_vec2bit`: `ss_o[2:0]` drive
S0-S2 and `ss_o[3]` drives SYNCn. CLRn is `xlconstant` = 1 [hwh]. SWEN is a 1-bit AXI GPIO.

### 1.2 Library [CODE `drivers/hardware.py:325-420`, `rfboard.py:1100-1121, 1209-1221`]

- `RFQickSoc216V1Mixin._rfb_config` configures `bias_spi` MSB first with CPHA = 1 and CPOL = 0
  (SPI mode 1, which is what the data sheet asks for, §9.5). It creates eight `BiasDAC11001(bias_spi, ch_en=i)`
  and then calls `rfb_enable_bias()` (SWEN = 1).
- `BiasDAC11001.__init__` writes SSR = 0xff (SYNCn high), then **CONFIG1 = 0x004E00**, then
  **`set_volt(0)`**. Each library start therefore writes 0 V to every output.
- CONFIG1 = 0x004E00 decodes as [DS Table 7]: LDACMODE = 1 (update on an LDAC falling edge),
  FSDO = 0, ENALMP = 0, DSDO = 1 (SDO on, needed for readback), FSET = 1 (the "enhanced THD"
  mode, the default), VREFVAL = 1000 (20 V span, matching the +-10 V references), PDN = 0,
  EN_TMP_CAL = 0, TNH_MASK = 00. CONFIG2 is never written, so the deglitcher is on (DIS_TNH = 0)
  and UP_RATE = 100 (0.5 MHz maximum update rate) by default [DS Table 11]. DAC-CLEAR-DATA is
  never written, so it stays at 0x00, which is the -10 V end. The TRIGGER register is never
  used, so there is no temperature calibration.
- **LDAC mode does not match the wiring.** The data sheet says that for asynchronous updates
  LDACMODE = 0 and "the LDAC pin ... must be connected to 0 V permanently" (§8.5.3.2). The box
  has LDAC grounded, but the library leaves LDACMODE = 1, which is synchronous mode (update on an
  LDAC falling edge). The outputs do follow software (the box paper reports their noise, as
  quoted in the hardware review). How an update happens with LDACMODE = 1 and LDAC held low is
  not documented [NF]. It should be measured, or the setting changed to the documented one
  (section 5). (Changed on this branch: `BiasDAC11001.CONFIG1` = 0x000E00, section 7.9.)
- `set_volt(v)`: code = round(2^20 (v+10)/20), clipped to 2^20-1, written left-justified
  (`code << 4`) into DAC-DATA (address 0x01). This is one 32-bit frame: the byte order in
  `write_reg` together with the 32-bit packing in `spi.send_m` yields `(0x01 << 24) | (code << 4)`,
  MSB first. 1 LSB = 20 V / 2^20 = **19.07 uV** [C].
- `get_volt()` reads the register setpoint: a read command and then a dummy frame. It cannot
  see the switch or the connector.
- `spi.send_m` with `cs_t=""`: it writes SSR = channel (S = channel, SYNCn = 0), then DTR, then
  SSR back to 0xff. It **does not wait for the 32 bits to leave** before raising SYNCn, and
  `receive()` reads the RX FIFO without waiting for the transfer to finish. With 5.12 us on the
  wire this works only because Python is slower than the frame [CODE; A]. A faster caller (C, or
  the R5) would cut frames short. What the DAC does with a short frame is not stated [NF].
  See section 5. (Fixed on this branch: `send_m` waits for `IPISR.DTR_Empty`, section 7.9.)

### 1.3 Update time and jitter from software

- On the wire: 32 / 6.25 MHz = **5.12 us** per frame [C]. If software cost nothing, the bus would
  carry about 190 k frames/s at this SCLK [C].
- One `set_volt` call makes four to six AXI accesses through pynq `register_map` objects, plus
  numpy. **Not measured**; estimated at 0.1-1 ms per call [A]. Through the board server there is
  also a network round trip (milliseconds) [A].
- Jitter: Linux is not real-time, so the time of an update relative to the tProc's time base is
  unknown at millisecond scale and has no bound [A]. Nothing ties a bias update to a pulse.

## 2. What the part and the board allow

### 2.1 DAC11001A [DS]

| Item | Value | Where |
|---|---|---|
| Frame | 32 bits: R/W, 7-bit address, 20 data bits left-justified, 4 don't-care | §8.5 |
| SCLK, write | 50 MHz max at DVDD 4.5-5.5 V and IOVDD >= 2.7 V (25 MHz at DVDD < 4.5 V); high and low >= 10 ns; SYNC high >= 50 ns; SYNC fall to SCLK fall >= 18 ns; SCLK fall to SYNC rise >= 10 ns | §7.6, 7.7 |
| SCLK, read and daisy chain | 15 MHz (FSDO = 0) or 30 MHz (FSDO = 1); SDO valid <= 25 ns after the SCLK edge | §7.8 |
| Supplies as wired | DVDD and AVDD from the +5 V DAC rail, IOVDD from 3.3 V [SCH; read from net labels, each pin not traced] | so the 50 MHz column applies [C] |
| Update rate | UP_RATE: 0.4-1.2 MHz; each setting is paired with an SCLK frequency ("1 MHz with 38-MHz SCLK", "1.2 MHz with 45-MHz SCLK"; default 0.5 MHz with 21 MHz). The pairing suggests that the deglitcher's timing is counted in SCLK periods; this is not stated [NF] | Table 11 |
| Deglitcher | Track-and-hold at the output, on by default; reduces code-to-code glitch "at the expense of the DAC update rate"; DIS_TNH = 1 turns it off "with higher code-to-code glitches" (no number given [NF]). In fast-settling mode (FSET = 0), TNH_MASK skips it for jumps larger than 2^12 to 2^15 codes. Hold time 1.2 us for small steps | §8.3.6, 8.4.1, note 5 |
| Settling | 1 us to 0.1 % full scale; 2.5 us to +-1 LSB, both for a full-scale step and for a 1 mV step (10 V range, buffered with an OPA827) | §7.5 |
| Glitch | 1 nV-s code change (+-1 LSB at mid code), 5 mV peak; digital feedthrough 1 nV-s at 1 MHz SCLK | §7.5 |
| Noise | 7 nV/rtHz at 1, 10 and 100 kHz; 0.4 uVpp from 0.1 to 10 Hz; 3 uVrms in 100 kHz | §7.5 |
| INL / DNL | INL +-4 LSB (full temperature), +-2.6 LSB and +-2 LSB at 25 C; DNL +-1 LSB. Notes 3 and 4: some of these limits assume the temperature calibration "enabled and used", which the library does not do | §7.5 |
| THD | -105 dB at 1 kHz with a 400 kHz update rate | §7.5 |
| Power-on | registers reset, output at zero scale (code 0 = -10 V here) until the first valid write; power-on glitch -0.2 V on the unbuffered output | §8.3.4, 7.5 |
| LDAC | LDACMODE = 1: update on an LDAC falling edge (simultaneous update of several parts); LDACMODE = 0: update on SYNC rising or on the 32nd SCLK edge, with LDAC grounded | §8.5.3 |
| CLR | level-sensitive, sets the DAC to DAC-CLEAR-DATA (8 bits, default 0x00) | §8.5.2 |
| Daisy chain | SDO to the next part's SDIN, 32 bits per device in one SYNC frame | §8.5.1 |

The text on asynchronous update contradicts itself: it says update "on the rising edge of SYNC
(when daisy-chain mode is enabled, DSDO = 0)", while the register table gives DSDO = 1 as "SDO
enabled". Either way the update falls at a fixed point in the frame, within one SCLK period.

### 2.2 The board around each DAC [SCH sheet 4]

- References: an ADR445 (5 V) followed by ADA4004-2 stages gives +-10 V (VREFP, VREFN), buffered
  again per DAC by an ADA4004-2 onto REFPF/REFPS and REFNF/REFNS. The space for the
  stabilising capacitors (C151 and C163) is marked DNP (not fitted).
- Output amplifier: an ADA4004-1 as a unity-gain buffer of the DAC's OUT pin, using the
  DAC's internal RCM and RFB resistors in the feedback path, with 10 pF (C158) across them.
  ADA4004: 2.7 V/us slew rate, 12 MHz gain-bandwidth [DS via search]. **Output current limit not
  found [NF].**
- Switch and filter: the amplifier drives the DG469's NO throw; COM goes through **49.9 ohm
  (R125) to the SMA, with 1.0 uF (C160) to ground at the SMA**. The NC throw goes to ground
  through 49.9 ohm (R133). DG469: logic 1 selects NO (output on), logic 0 selects NC; on-resistance
  3.6 ohm; charge injection 58 pC [DS 71470].
- So: **disabling the switch, or leaving SWEN undriven (it has a 4.7 k pull-down), connects
  the connector to ground through about 100 ohm**. With a high-impedance load the output then
  falls to 0 V with a time constant of about 100 us. It is not a "hold".
- Filter corner with a high-impedance load: R = 49.9 + 3.6 = 53.5 ohm, tau = **53.5 us**,
  fc = **2.97 kHz** [C]. Into 50 ohm the DC level halves and the corner moves to about 6 kHz [C].
  The output range is +-10 V into a high-impedance load (+-5 V into 50 ohm) [C].
- White noise at the connector, using the paper's 7.8 nV/rtHz (as quoted in the hardware
  review) through this filter: **0.53 uV rms** [C].
- Settling after a step is set by the filter, not by the DAC: **0.58 ms to 1 LSB for a 1 V
  step, 0.70 ms for 10 V** [C].
- Slope limit: the capacitor needs I = C dV/dt, so 1 V/ms needs 1 mA and 20 V/ms needs 20 mA.
  The maximum slope is the ADA4004's output current divided by 1 uF: **about 10 V/ms at 10 mA,
  30 V/ms at 30 mA** [C; the current is assumed]. A full-scale (20 V) step takes at least
  0.7-2 ms [C]. The amplifier's own 2.7 V/us slew rate is irrelevant behind this capacitor.

### 2.3 Achievable updates and ramps with firmware control

Timing assumes the bias player runs on the tProc timing clock (430.08 MHz on the lab ZCU216
build, from `readout-limits.md`) and uses a 36-SCLK slot (32 data bits and 4 for framing,
section 3.2). All [C]:

| SCLK | divider of 430.08 MHz | slot | bus frames/s | per DAC, 8 slots | per DAC, 8 + 1 service | grid (8 + 1) |
|---|---|---|---|---|---|---|
| 6.25 MHz (today's) | - | 5.76 us | 174 k | 21.7 kHz | 19.3 kHz | 51.8 us |
| **26.88 MHz** (proposed) | 16 | 1.339 us | 747 k | 93.3 kHz | **83.0 kHz** | **12.054 us** |
| 35.84 MHz | 12 | 1.004 us | 996 k | 124 kHz | 111 kHz | 9.04 us |
| 43.01 MHz | 10 | 0.837 us | 1195 k | 149 kHz | 133 kHz | 7.53 us |

- With one bus, the eight DACs share the frames. A software-set **slot map** (section 3.2) can
  give every slot to one DAC: 747 kHz for that DAC at 26.88 MHz. That is above the deglitcher's
  default 0.5 MHz, so UP_RATE must be raised to 0.8-1.2 MHz, or the slot map must give that DAC
  at most two slots in three [DS, C].
- I propose 26.88 MHz because it leaves a factor of two below the data sheet's 50 MHz for the
  level translator and bus-switch path, whose delays were not checked [A]. It is also the
  fastest rate at which readback works in the same slot with FSDO = 1 (section 3.8). 35.84 MHz is
  the next step if a board test shows margin.
- **Smallest step**: 1 LSB = 19.07 uV. **Finest rate**: with 24 fractional bits in the ramp
  accumulator, 1 LSB x 83 kHz / 2^24 = **94 nV/s** [C].
- **Fastest full-scale ramp**: limited by the 1 uF, not by the bus. About 10-20 V/ms, so a 20 V
  ramp takes 1-2 ms [C, A]. At 83 kHz updates that is a step of 0.12-0.24 V (6300-12600 LSB)
  per update. The filter smooths the steps, and each one draws only a few mA [C].
- **Staircase after the filter.** A ramp of rate r updated at f_u differs from the ideal ramp by
  a sawtooth with peak-to-peak r/f_u. Its fundamental, of amplitude (r/f_u)/pi at f_u, is reduced
  by the RC to (fc/f_u). The output also lags the ideal ramp by tau x r. At 83 kHz [C]:

| Ramp rate | step per update | ripple at f_u, at the connector | lag (53.5 us x rate) |
|---|---|---|---|
| 1 mV/s | 0.0006 LSB | 0.0001 uV | 0.05 uV |
| 1 V/s | 0.63 LSB | 0.14 uV | 54 uV |
| 100 V/s (0.1 V/ms) | 63 LSB | 14 uV | 5.4 mV |
| 1 V/ms | 632 LSB | 137 uV | 54 mV |
| 10 V/ms | 6320 LSB | 1.4 mV | 0.54 V |

  The lag is a fixed delay of 53.5 us for any linear ramp, so the compiler can schedule earlier
  to cancel it. Harmonics fall as 1/n^2 after the filter.
- **Glitch line.** At most 1 nV-s per update, repeated at f_u, gives at most 2 x 1 nV-s x f_u
  before the filter: 166 uV at 83 kHz. After the filter that is at most **6 uV, about 0.3 LSB**,
  at f_u and its harmonics, independent of f_u [C, an upper bound]. When a DAC's code does not
  change, the player sends no frame (section 3.2), so a static output sees no glitch and no
  digital feedthrough at all.
- **Rasters (triangle lines through the filter)**: line rate 100 Hz, -0.00 dB and 1.9 degrees;
  300 Hz, -0.04 dB and 5.8 degrees; 1 kHz, -0.46 dB and 18.6 degrees; 3 kHz, -3 dB. A 100-point
  line needs 2 x 100 x the line rate in updates: 60 kHz at 300 Hz, which fits one DAC at 83 kHz
  [C].

### 2.4 Which experiments this covers

| Use | Needs | On today's box with a bias player |
|---|---|---|
| Flux-bias sweeps for spectroscopy (set a point, wait, measure, next) | set per loop step, ramp between points without jumps, settle to 1 LSB | **Yes.** Values come from slots stepped per loop level; settling 0.6-0.7 ms is set by the filter [C]; no Linux in the loop |
| Charge-stability diagrams at 1-100 kHz lines (spin qubits) | 100-point lines at 0.2-20 MHz updates, flat response to 10x the line rate | **No.** The 3 kHz filter and the shared bus stop it. Up to about a 300 Hz line rate on one gate works [C]. The fast axis must come from an RF-DAC baseband channel through a bias tee or combiner, as usual [A] |
| Slow adiabatic ramps (seconds to minutes, sweet-spot tracking, warm-up and cool-down of a bias) | uV/s rates without steps | **Yes**, down to 0.1 uV/s with steps of at most 1 LSB [C] |
| Lock-in style modulation | sine or square at 10 Hz-1 kHz, a known phase | **Yes to about 300 Hz** (-0.04 dB); to 1 kHz with a calibrated -0.5 dB and 19 degree lag [C]. Triangles come from ramp entries; a sine needs a small table (option) |
| Feedback on slow drift (flux noise tracking, charge offset jumps) | a correction within ms of a measurement, at a known time | **Yes.** From result to output: at most one grid period (12 us) plus the 1.2 us hold plus the filter's 53.5 us [C, DS]. The loop speed is set by the measurement |
| Pulses on top of a bias (fast flux) | ns to us edges | **No**, and not the job of this DAC. It needs a DC Out channel and a combiner outside the box [hardware review] |

## 3. Design: a bias player in the fabric

It fits the QICK II proposal (`qick2-proposal.md`): a player with a schedule against
absolute time, ramps by addition, slots stepped per loop level, and sticky flags. It is the
same idea on a slow channel kind: eight "tones" whose sample rate is the bus grid.

### 3.1 Placement

- One block, `axis_bias_player`, on the tProc **timing clock** (430.08 MHz) so that its slots are
  counted in the same absolute time as everything else. A slower internal enable (one tick per
  SCLK half-period) keeps the logic slow; only the slot counter and the IOB registers run at
  430 MHz [A: timing closure not tried, but this is a few counters].
- Pins: the player drives SCLK, SDIN, SYNCn, S0-S2 and CLRn, and samples SDO, through IOB
  registers so that the output timing does not depend on placement. SWEN stays a separate
  Linux-owned GPIO (section 3.6).
- Commands in: (a) its own schedule tables (later steps); (b) at first, timed commands from the
  tProc. The stock ZCU216 image has one data output port of only 8 bits
  (`OUT_DPORT_QTY` = 1, `OUT_DPORT_DW` = 8 in `bd_2023-1.tcl`). A command needs about 32 bits
  (DAC, operation, value or slot), so either widen the port (a build parameter of
  `qick_processor`; its upper limit was not checked) or send the command in several pushes [FW; A].
  (c) Linux, through an AXI-Lite register file (section 3.7).

### 3.2 The bus: fixed slots

- A **cycle** of N slots (default 9: eight DAC slots and one service slot). Slot boundaries fall
  at fixed multiples of the slot length from absolute time zero, so every DAC's update instants
  are known at compile time.
- A **slot map** (16 entries, written by Linux before a run, fixed during it) says which DAC owns
  each slot, or service, or idle. The default is 0,1,...,7,S. A user who ramps one gate fast can
  give it more slots. The grid of each DAC is then still fixed and is reported to the compiler.
- In its slot, a DAC is sent a frame **only if its code changed** since its last frame. Otherwise
  SYNCn stays high and SCLK stays idle, so a static bias gets no glitch and no feedthrough.
- **SPI timing at 26.88 MHz** (T = 37.2 ns = 16 timing-clock cycles; mode 1: data launched on the
  rising edge and sampled by the DAC on the falling edge; slot = 36 T = 576 cycles = 1.339 us):

```
 T:      0    1    2    3    4   ...  34   35 | 0 (next slot)
 S2:0  =X=== DAC k =================================X== DAC k' ===
 SYNCn ‾‾‾‾‾‾‾‾‾‾\_______________________/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾\____
 SCLK  _______________/‾\_/‾\_ ... _/‾\_____________________
 SDIN           ---< b31 >< b30 > ... < b0 >------
                     ^ first falling edge at 3.5 T
                 bits b31..b0 on rising edges at T = 3..34; last falling edge at 34.5 T
 update          (LDACMODE = 0) at the 32nd falling edge or at SYNC rising, 34.5-35 T
```

  The data sheet's minimums against this: SYNC high from 35 T to the next slot's 2 T, so 3 T =
  112 ns (>= 50 ns); SYNC fall to the first SCLK fall 1.5 T = 56 ns (>= 18 ns); last SCLK fall to
  SYNC rise 0.5 T = 18.6 ns (>= 10 ns); SCLK high and low 18.6 ns (>= 10 ns). S2:0 changes at
  0 T, one period after SYNC rises and two periods before it falls. The bus switch therefore
  never passes a SYNC edge while it is switching, and a DAC that is not selected has SYNC pulled
  high [DS, SCH, C]. For 35.84 MHz or faster these margins must be worked out again; the delays
  of the translator and bus switch were not checked.
- **Latency.** A command for DAC k at time t takes effect in k's first slot that starts at or
  after t + (pipeline, a few cycles). The DAC updates at a fixed 34.5-35 T into that slot, then the
  deglitcher holds for about 1.2 us [DS note 5], then the 53.5 us filter. Jitter relative to the
  time base is zero in the logic. In the analog path it is the jitter of the translator and bus
  switch, sub-ns [A]. The compiler knows every DAC's grid, so it places entries on it and can
  report the exact instant.
- **Skew between DACs.** "At the same time" on two DACs means one slot apart (1.34 us) at best,
  and at most 7 slots (9.4 us). This is small next to the filter's 53.5 us, and fixed and known.
  The compiler can shift entries so that each DAC's change starts in its own slot nearest the
  requested time, and report the residual skew.

### 3.3 Per-DAC state and ramps

| Register | Width | Who writes |
|---|---|---|
| `value` (current code with fraction) | 20.24 bits | the player; Linux when idle |
| `target`, `rate` (signed, codes per update, 20.24) | 44 + 45 | schedule entries, slots |
| `min`, `max` (clip window) | 2 x 20 | **Linux only** |
| `slew_max` (largest change per update) | 20.24 | **Linux only** |
| `rest` (value to ramp to on abort, optional) and `on_stop` mode | 20 + 2 | Linux only |
| flags, first-fault time and entry | 8 + 64 + 16 | the player; Linux clears |

- Each time its slot comes: if ramping, value += rate, clamped exactly at the target (no
  overshoot), then hold. Then the value is clamped to [min, max] and the change is limited to
  slew_max. A frame is sent if the integer code changed.
- One adder, comparator and clamp serve all eight DACs, because only one DAC updates per slot
  and a slot is 576 clock cycles long. The arithmetic can take tens of cycles and still fit.
- A SET larger than slew_max becomes a ramp at slew_max and raises the *slew* flag. So a
  program can never step a bias faster than the limit Linux has set, whatever the tables say.

### 3.4 Schedule, slots, triggers

- Per DAC a list of entries `{time, op, operand}`, in a shared BRAM table (draft: 1024 entries
  of 64 bits; 8-16k entries would fit in two to four BRAM36). The operations are:
  - `SET v`;
  - `RAMP target, rate`, or `RAMP target, over T` (the compiler turns a duration into a rate);
  - `SET slot s` (the value is taken from a parameter slot);
  - `WAIT_TRIGGER` (an external input or a tProc trigger port);
  - `END`.
- **Parameter slots**, as in the proposal's section 2a: S = 4 per DAC. value = base + sum over
  loop levels of step x that level's counter, updated by addition when a block repeats. A flux
  sweep across shots is then one `SET slot 0` entry with a step on the outer loop level, with no
  processor and no reload.
- Blocks are started at an absolute time by the tProc (command) or by a trigger, as for the tone
  players. Times are in timing-clock cycles. The compiler rounds each entry to the DAC's grid and
  reports the rounding.

### 3.5 Flags (sticky, per DAC, first fault latched with its time and entry)

- *late*: an entry was handled after its scheduled slot (table underrun, a command from the tProc
  that arrived too late, or a slot map that gives the DAC too few slots);
- *clipped*: a value was requested outside [min, max] and was clamped;
- *slew*: a change was limited to slew_max;
- *bus*: Linux tried to use the bus while the player owned it (section 3.7);
- *readback*: a readback disagreed with the code written (section 3.8);
- *overrun*: an update was requested faster than the deglitcher's UP_RATE allows (only possible
  with a slot map that gives one DAC consecutive slots).

### 3.6 Safe behaviour

- **Program stop or abort**: the player stops taking entries, and every DAC **holds its present
  value**; a running ramp freezes. A Linux setting (`on_stop`) can instead ramp each DAC to a
  stored `rest` value at slew_max. The player never steps to zero.
- **Bitstream load**: what the pins do while the FPGA configures (pull-ups on or off) was not
  established for this board [NF]. To make it benign: (1) constrain SYNCn, CLRn and S0-S2 with
  PULLUP in the XDC, so they read 1 while the design is running but undriven, and check the
  configuration-time behaviour on a board. (2) A freshly loaded player sends nothing until Linux
  has read all eight DACs and loaded their codes into `value` (adoption: no step). (3) The library
  must stop writing 0 V at start-up (section 5). Whether the outputs survive a load at all
  depends on SWEN: its 4.7 k pull-down grounds every output through about 100 ohm whenever the
  pin is not driven high. This needs the measurement the hardware review lists (M5).
- **CLR**: write DAC-CLEAR-DATA = 0x80 (mid-scale, 0 V) at configuration, so that a stray CLR gives
  0 V and not -10 V.
- **DAC power-on reset** (brown-out): the DAC returns to code 0 = -10 V [DS]. The service slot
  reads CONFIG1 periodically. If CONFIG1 reads back the reset value, the DAC has reset: the
  player raises a flag and stops scheduling that DAC until Linux re-adopts it.

### 3.7 Coexistence with Linux: who owns the bus

Two steps:

1. **Lab image, first version: keep `axi_quad_spi`** and put a pin multiplexer between it and
   the player. A Linux-written `OWNER` register (LINUX or PLAYER) switches the pins only at a slot
   boundary, with SYNCn high on both sides. While the player owns the bus, the AXI SPI's outputs
   go nowhere, and any SCLK activity from it sets the *bus* flag, so a hidden Linux write is
   detected, not lost silently. The existing library works unchanged while Linux owns the bus.
   The library must check `OWNER` before `set_volt` and raise.
2. **Later: remove the AXI SPI.** Linux sends its writes and reads to the player's command FIFO,
   which runs them in service slots under the same clip and slew rules. A `BiasPlayer` driver
   offers `set_volt`, `get_volt`, `ramp_to(v, rate)` and `status()`.

The handover rule:

- one owner at a time;
- Linux can always read, and can always stop (stop means hold);
- Linux writes values only while no program runs;
- at program start the player starts from the present values, which the compiler reads;
- at program end the owner returns to LINUX and the library adopts the final values.

### 3.8 Readback

- With FSDO = 1, SDO is valid within 25 ns of the SCLK edge and the read clock may be 30 MHz
  [DS 7.8]. At 26.88 MHz there are 37.2 ns per bit, less the return-path delay. The player
  samples SDO at a programmable timing-clock phase within the bit (0-15), calibrated once per
  board [A]. If that fails, service slots run at half the SCLK.
- A read needs two frames to the same DAC. The service slot sends "read DAC-DATA" to DAC j, and
  j's next regular slot (a write, or a no-op if its value is unchanged) clocks the data out.
  Whether read data survives the DAC being deselected in between is not stated [NF]. If it does
  not, use two consecutive service slots. Each DAC would be checked every 8 cycles (about 0.1 ms)
  against the code written, which would catch a lost frame or a power-on reset.

### 3.9 Logic cost (rough) [C, A]

- Per-DAC state, about 250 flip-flops x 8 = 2k FF. The shared arithmetic (45-bit add, compare,
  clamp, slot-step adder) is about 400 LUT. The SPI engine, slot counter and slot map are about
  150 LUT. The AXI-Lite register file is about 500 LUT. Schedule and slot tables: 2-4 BRAM36. No
  DSP.
- In total **about 1.5k LUT, 2.5k FF, 2-4 BRAM36**: under 0.5 % of the ZCU216's 425k LUTs.

### 3.10 What can be tested in simulation now (no board)

- The SPI engine against a bus-functional model of the DAC11001A (32-bit shift on SCLK falling
  edges, framed by SYNC, with timing checks for every minimum in section 3.2), behind a model of
  the 3251 mux (S-selected, pull-ups on deselected SYNC and CLR). Assert that no SYNC edge
  reaches a deselected DAC and that every frame is exactly 32 bits.
- Ramp, clip and slew arithmetic, bit-exact against a Python model (the same style as
  `slab/sim/weighted_buffer/`), including clamping exactly at the target, negative rates, and
  slew limiting of SETs.
- Schedule timing: entries on and off grid, the late flag, the slot map, slots stepped by loop
  level.
- Ownership handover at slot boundaries, the *bus* flag, and hold on stop.
- Readback with a modelled SDO delay and different sample phases.
- The rules (one owner, hold on stop, never faster than slew_max) as a small Lean model, like
  the player rules in the proposal.

### 3.11 Path

1. Simulation of the SPI engine and the arithmetic (above).
2. Lab image with the player beside `axi_quad_spi` (section 3.7, step 1), taking commands from a
   widened tProc data port. The library gets `soc.bias_player` with ramp and set calls that can
   be timed in a tProc v2 program. On a board: measure the update instant, the deglitcher's
   hold, the filter, and the behaviour at load.
3. Schedule tables and slots, driven by the QICK II player compiler.
4. Remove the AXI SPI; Linux goes through the command FIFO.

## 4. Hardware requests for the next generation

Generic; no particular design is implied.

1. **One serial bus per DAC**, straight from FPGA pins, or a parallel or fast serial DAC
   interface. This gives eight times the update rate, removes the bus switches, and lets every
   channel run at the part's 1 MHz.
2. **LDAC of every bias DAC on an FPGA pin** (a shared line is enough), for simultaneous updates
   of all channels at one instant; **CLR per channel** as well.
3. **A timed update strobe**: the update instant comes from the sequencer's time base with a
   fixed, documented latency (LDAC driven from the fabric meets this).
4. **A selectable output filter** per channel: the present quiet ~3 kHz setting plus a fast
   setting of at least 100 kHz (or bypass), with the corner and noise stated for both.
5. **An output amplifier that can drive the filter and the cable at the fast setting**: stated
   output current (50 mA or more), slew rate, and stability into capacitive loads.
6. **A summing node or bias tee per channel** that adds a fast pulse (from an RF-DAC baseband
   channel) to the slow bias, with the bandwidth of both paths, the crossover and the isolation
   stated.
7. **A faster 16-18-bit DAC alongside the 20-bit one** (1-10 MS/s or more, parallel or LVDS), summed
   on the board, for rasters at 1-100 kHz line rates and fast ramps. The 20-bit DAC keeps the
   offset and resolution.
8. **A readback ADC on every bias output**, after the switch, so software can see what reaches
   the connector and not just the register value.
9. **Safe power-up**: every output has a defined state before the FPGA configures. The "off"
   state is chosen by the user (grounded through a resistor, or open). Enabling an output never
   steps it (the code is set before the switch closes). Configuration of the FPGA does not
   disturb a running bias. The switch enable is per channel and can be read back.
10. **ALARM and SDO of every DAC to the FPGA**, so the end of a temperature calibration and a
    reset can be seen.

## 5. For the maintainers (also in `UPSTREAM-LOG.md`)

- **CONFIG1 sets LDACMODE = 1 on a board whose LDAC pins are grounded**; the data sheet asks for
  LDACMODE = 0 in that case. Suggested value 0x000E00 (asynchronous, DSDO = 1, FSET = 1, 20 V
  span). The current value works in practice, but its update behaviour is undocumented.
- **`spi.send_m` raises the chip select without waiting for the transfer to end**, and
  `receive()` does not wait either. It works today because Python is slower than a 32-bit frame
  at 6.25 MHz. Suggested fix: poll SPISR.TX_Empty (and the RX occupancy) before restoring SSR.
- **Every library start writes 0 V to all eight bias outputs**, and DAC-CLEAR-DATA is left at
  code 0 (-10 V). Suggested fix: read each DAC; if CONFIG1 reads back the value the library
  writes, adopt the present code instead of writing 0 V. Set DAC-CLEAR-DATA to 0x80.
- The DAC's temperature calibration (EN_TMP_CAL, RCLTMP) is never used, although some of the
  data sheet's INL/DNL limits assume it.
- For the ZCU111 RF board the library drives the bias DACs as an 18-bit AD5781 (`BiasAD5781`,
  `B = 18`), while the hardware review quotes AD5791 (20-bit) from the GEN4 paper. If the part is
  an AD5791, two bits are being thrown away. Not checked against that board's schematic.

## 6. What could not be checked

- No board: no measurement of the present update time, the update instant, the deglitcher's
  hold at 6.25 MHz SCLK, the filter, or the behaviour at bitstream load.
- Not found: the ADA4004's output current limit; the behaviour with LDACMODE = 1 and LDAC held
  low; whether read data survives deselection; the DAC's glitch with the deglitcher off; the
  ZCU216's configuration-time I/O pull state for banks 84 and 87; the SN74AXC4T774 and
  SN74CBTLV3251 delays (data sheets not opened); the largest `OUT_DPORT_DW` that `qick_processor`
  allows.
- Not read: the QICK box paper itself (its numbers are quoted through the hardware review); the
  ZCU111 RF-board schematic; the board layout and BOM, which are not public.

## 7. The bias player as built (simulation only)

Built 2026-11-29 after the lab head approved the design for current and future hardware
(proposal section 3a on `lab/qick2-design`). Plain SystemVerilog, one clock domain, simulated
with xsim 2024.1. **Not synthesised, not placed, not run on a board**; no block design uses it.

| What | Where |
|---|---|
| RTL, one module (about 760 lines) | `firmware/ip/qick2_bias_player_v1/src/qick2_bias_player.sv` |
| Reference model of the rules (pure Python) | `qick_lib/qick/qick2/bias_emu.py` |
| DAC11001A interface model, 8:1 bus-switch model | `slab/sim/bias_player/dac11001a_model.sv` |
| Testbench, cases (stimulus, model run, checks), runner | `slab/sim/bias_player/{tb.sv,cases.py,run.sh}` |
| Replay of the stored RTL results without Vivado | `slab/tests/test_qick2_bias.py`, `slab/tests/data/qick2_bias_rtl.json` |

`slab/sim/bias_player/run.sh /tmp/somewhere` compiles once (both bus layouts) and runs every
case (about 6 minutes on the loaded lab machine).

### 7.1 Grid

Parameters: `N_DAC` (8), `N_BUS` (1), `CLK_DIV` clocks per SCLK period (16), `SLOT_T` SCLK
periods per slot (36), `RB_EN` readback slot (1), `RB_DIV` readback SCLK divider (2), `LEAD`
(24 clocks), `TW` time width (48), `SAW` schedule address width (8). The grid follows from them;
with the defaults on the 430.08 MHz timing clock:

| | clocks | time | |
|---|---|---|---|
| T (one SCLK period) | 16 | 37.20 ns | SCLK 26.88 MHz |
| DAC slot (one 32-bit frame + framing) | 576 | 1.339 us | |
| readback slot (two frames at SCLK/2) | 2304 | 5.357 us | |
| **cycle: 8 DAC slots + readback slot** | **6912** | **16.07 us** | **62.2 kHz per DAC** |
| cycle without readback slot (`RB_EN` = 0) | 4608 | 10.71 us | 93.3 kHz per DAC |
| one bus per DAC (`N_BUS` = 8, `RB_EN` = 0, `SLOT_T` = 56) | 896 | 2.08 us | 480 kHz per DAC, all eight in the same slot |

- The grid differs from section 3.2 (12.05 us, 83 kHz). The readback slot carries **both**
  frames of a read (the read command and the frame that clocks the data out), at **SCLK/2 =
  13.44 MHz**: the library leaves FSDO = 0, for which the data sheet allows 15 MHz on read
  (§7.8), and putting both frames in one slot avoids two unknowns: whether read data survives
  the DAC being deselected, and a write to the same DAC landing between the two frames [NF].
  If a box shows otherwise, `RB_DIV` = 1 with FSDO = 1 gives 13.39 us (74.7 kHz), and
  `RB_EN` = 0 gives 10.71 us (93.3 kHz) with adoption by declaration only.
- One bus per DAC (future boards) is a parameter change; the testbench runs it (case `bus8`).
  `SLOT_T` must keep each DAC at or below its UP_RATE: 36 would give 747 kHz, above the
  default 0.5 MHz, so the case uses 56.
- The grid counts from the player's reset, not from absolute time zero (section 3.2 said
  zero): the tProc may reset its time base between programs while a bias keeps its grid. The
  absolute time of the latest cycle start is readable (`GRID_T`), so the compiler knows every
  slot. Commands and entries are compared with the absolute time input at full width (48 bits).
- In slot k the select lines S2:0 change at slot start (only when a frame follows: a static
  bus has no edges at all), SYNC falls at 2 T, bit 31 is launched at 3 T, the 32nd falling
  edge (the DAC's update with LDACMODE = 0) is at 34.5 T, SYNC rises at 35 T. Pins are
  registered, two clocks after the slot counter. Measured at the DAC models (case `grid`):

| Timing | seen | data sheet minimum |
|---|---|---|
| SYNC high, at the FPGA pin between slots | 111.6 ns | 50 ns |
| SYNC fall to first SCLK fall | 55.8 ns | 18 ns |
| last SCLK fall to SYNC rise | 18.6 ns | 10 ns |
| SCLK high / low, period (write) | 18.6 / 18.6 ns, 37.2 ns | 10 / 10 ns, 20 ns |
| SDI setup / hold | 18.6 / 18.6 ns | 8 / 8 ns |
| SCLK high / low, period (read-out frame) | 37.2 / 37.2 ns, 74.4 ns | 33 / 33 ns, 66.7 ns (FSDO = 0) |

  The update falls 554 clocks (1.288 us) after the slot start; consecutive updates of one DAC
  are exactly one cycle apart, and DAC k updates k x 1.339 us after DAC 0 (all 88 intervals of
  the case). These are logic timings; the translator and bus-switch delays are not modelled.

### 7.2 Update pipeline

For each DAC slot an engine computes the update in 6 clocks (E0-E5), starting `LEAD` = 24
clocks before the slot; with several buses it computes them one after another
(`LEAD` >= 6 `N_BUS` + 2). Let S be the slot's start in absolute time.

- **E0** snapshot of the DAC's state and of every register it uses; requests are consumed here
  (in order: declared or adopted value, stop/abort hold, direct set; a start resets the DAC's
  program state). Anything written in an earlier clock is seen; a write in the same clock is
  kept for the next update.
- **E1-E2** the DAC's next schedule entry (time T = iteration base + dt). If T <= S it is applied:
  SET v, RAMP to v at a rate, or either with v from a parameter slot (base + level-0 step x
  counter + level-1 step x counter, kept by addition). One entry per DAC per slot. An entry
  applied in a later slot than its own (T <= S - cycle) is flagged *late*.
- **E3** the entry after it: if it is also due by S it cannot have this slot and is flagged
  *late* now, at its deadline, not when it finally goes out (the player-model lesson).
  The target is clamped to the window [min, max]; a clamp flags *clipped*.
- **E4** movement: SET goes to the target, RAMP adds or subtracts the rate (20.24 fixed point)
  and lands exactly on the target, HOLD stays. The change is limited to `slew` per update
  (*slew* flag). Reaching the target ends the move (HOLD).
- **E5** write back; if the integer code changed, a frame is requested for the slot.

The program is one body of `LEN` clocks repeated N0 x N1 times (two loop levels); each DAC has
its own list of entries, so DACs are independent. A program ends by itself when every DAC
has applied its last entry; ramps in progress then finish. Start by a timed command, by a
register write, or by the trigger input (T0 = trigger time + `TRIG_DELAY`); a start whose T0
leaves less than `LEAD` clocks of notice is flagged late when it arrives.

### 7.3 Rules chosen (where the design left a choice)

1. **Start-up: reset sends nothing, and the player drives a DAC only after it is adopted.**
   After reset every DAC is "not valid": no frame is ever computed for it. It becomes valid by
   (a) readback: `ADOPT` mask, the readback slot reads the DAC and loads value, target and last
   code from it, or (b) the supervisor declaring its present code (`LOAD`), for a box whose
   Linux knows what it wrote. A start is refused (*refused* flag) while any DAC that has
   entries is not valid; a direct set to such a DAC is refused. Reason: a freshly loaded or
   reset player knows nothing about the outputs, and the only values that cannot step a bias
   are the ones the DACs already hold; reading them is possible on this board (SDO is wired),
   declaring them covers boards without SDO.
2. **Reset never cuts a frame.** A reset that arrives during a frame is applied in the clock
   after the frame ends (at most 1.34 us, 5.4 us for a readback); no frame starts once reset is
   requested. Reset then gives the bus to Linux. (A cut frame would leave the DAC unchanged in
   asynchronous mode, but what the part does with it is not stated.)
3. **Stop and abort hold**: every DAC freezes at its present value at its next update; a ramp
   stops where it is. The `rest`/`on_stop` option of section 3.6 is not built. A program that
   ends by itself is not a stop: its ramps finish.
4. **Ownership**: one owner. A request switches only at a slot boundary when the player's SYNC
   is high (always, between slots) and Linux's SYNC is high and SCLK low (synchronised, two
   clocks). Requesting Linux also stops the program. Handing the bus to Linux invalidates
   every DAC (Linux may write anything); taking it back needs adoption again.
5. **Bus conflict**: while the player owns the bus, a falling SYNC or rising SCLK from the stock
   SPI sets *bus*, with the time and the select Linux used; its pins go nowhere.
6. **Readback** only when asked (`ADOPT`, `VERIFY`), so a static bias has no bus activity.
   `VERIFY` compares with the last code sent and flags *readback* on a difference (for
   instance a DAC that reset itself after a brown-out).
7. **Slew and clip apply to everything**, entries, direct sets and window changes alike: a
   narrowed window moves a DAC into it at the slew limit, not by a step. The clip window and
   slew limit are written only through the supervisor port; the user port and the tProc
   cannot reach them. Default after reset: full range, no slew limit.
8. **Flags** (sticky, cleared by a register write): *late* per DAC and for commands, *clipped*,
   *slew*, *readback* per DAC, *bus*, *refused*. The first fault latches kind, channel (DAC,
   or 15 for a command) and time (the slot start for update faults, the clock for the others);
   its order is the clock of detection, then engine, command, bus, readback.
9. A ramp with rate 0 is a set. A direct set (user port, only while stopped) is slew-limited.

### 7.4 Register map (word addresses)

User port: `000` OWNER (bit 0: 1 player), `001` CMD (bit 0 start at `T0`, 1 stop, 2 clear flags),
`002/003` T0, `004` TRIG_DELAY, `005` TRIG_EN, `006` LEN, `007/008` N0/N1, `009` ADOPT mask,
`00A` VERIFY mask, `00B` DSET ({dac[27:24], code[19:0]}), `00C` RB_PHASE, `010+d` list of DAC d
({count[15:8], first[7:0]}), `020+8d+4s+k` slot s of DAC d (k: base, level-0 step, level-1 step),
`400+4e+w` schedule entry e (w0 dt, w1 {ramp[24], slot[21], from slot[20], code[19:0]}, w2/w3
rate). Read: `080` status, `081-085` flags, `086-088` first fault, `089/08A` GRID_T, `08B/08C`
cycle and slot lengths, `090+d` current code, `0A0+d` readback, `0B0/0C0/0D0+d` window and
slew, `0E0+d` mode. Supervisor port: `00+d` MIN, `10+d` MAX, `20/30+d` SLEW, `40+d` LOAD.
Timed commands: `cmd_valid`, `cmd_op` (1 start, 2 stop), `cmd_time`; `trig`; `stop_in`.

**No AXI-Lite wrapper**: the ports are plain, in the timing-clock domain. A wrapper needs two
AXI-Lite slaves in the PS clock domain (user, supervisor) with clock-domain crossing for
wide registers and for the read-back mux; that is more than a thin shim, so it is left for the
lab image.

### 7.5 Estimated resources (from the code; not synthesised)

| Part | FF | LUT | BRAM |
|---|---|---|---|
| per-DAC state, 8 x about 720 bits (value, target, rate, last code, program position, slot bases/steps/accumulators, window, slew, requests, flags) | 5.8k | 1.5k (8:1 read muxes) | |
| engine working copy and arithmetic (48-bit time compares and adds, 44-bit ramp/slew, 33-bit clamp, slot sums) | 1.0k | 0.9k | |
| globals, registers, read mux, flags | 0.4k | 0.4k | |
| SPI engine, grid counters, Linux sync and pin mux | 0.1k | 0.1k | |
| schedule memory 256 x 128 bits | | | 1 BRAM36 |
| **total** | **about 7.3k** | **about 3k** | **1** |

That is under 1 % of the ZU49DR (850k FF, 425k LUT), but about three times the FF estimate of
section 3.9, because the per-DAC registers are flip-flops; moving them to LUTRAM (one access per
slot, there is time) would cut it to about 2k FF. **Timing at 430 MHz has not been tried**: E1-E4
each have a 44- or 48-bit add-compare-select in one clock, which will likely need splitting;
there are 576 clocks per slot, so more stages cost nothing but `LEAD`.

### 7.6 Tests (xsim, every case against the model)

17 cases, all passing (2026-11-29). In every case the DAC updates seen at the DAC models
(DAC, clock, code), the registers at the end (flags, first fault, codes, readback values,
window, mode, status, grid) and the reset instant agree exactly with `bias_emu`; the DAC and
bus-switch models report no timing error; each case also checks itself without the model.
**496 DAC updates** compared in total.

| Case | What it shows |
|---|---|
| `static` | adopted, a program that sets every DAC to its present code: 0 edges on any bus pin over 248 us |
| `single_set` | one set per DAC at distinct times: one frame each, in the DAC's first slot at or after the entry's time (wait 285-4993 clocks, under one cycle) |
| `ramps8` | eight ramps, rates 0.33-5000 codes per update, up and down: code sequences equal the first-principles sequence, each ends exactly on its target (132 frames) |
| `grid` | 96 updates: cycle 16.077 us at the bench's 429.9 MHz clock in all 88 intervals, DAC k at k x 1.340 us; SPI margins as in 7.1 |
| `raster` | 5 x 3 raster on two DACs from loop-stepped slots, no commands: x ramps to every point in order, y steps at its iteration starts, the program ends by itself |
| `clip_slew` | DAC 3 stops at its window edge (clipped); DACs 4 and 5 never move more than 100 codes per update (slew) |
| `late_entry` | a second entry in the same grid period is flagged late in the slot where it was due, 21 clocks before that slot starts, and goes out one cycle later; an entry timed exactly at a slot start goes out in that slot |
| `late_start` | a start with too little notice is flagged at its arrival |
| `trigger` | start by trigger + delay |
| `hold` | stop, abort and reset during ramps: outputs hold; reset requested 300 clocks into a frame is applied 277 clocks later at its end, sends nothing, gives the bus to Linux; readback afterwards finds the held codes |
| `startup` | a start refused with no DAC adopted, a direct set refused; accepted after four declared and four read back |
| `handover` | mock Linux (stock AXI SPI behaviour) configures CONFIG1 from power-on and sets DACs; the player's request during a Linux frame switches at the first slot boundary after it; adoption reads all eight; Linux writes reach the DACs before and after |
| `bus_conflict` | a Linux write while the player owns the bus: no DAC changes; *bus* flagged 2 clocks after SYNC fell, with select 3 |
| `verify` | a modelled brown-out of DAC 5 is found by `VERIFY` (readback flag on DAC 5 only) |
| `rb_phase` | readback sample-phase scan: phases 11-31 of 0-31 read correctly with 20 ns DAC delay and 3 ns path; default 20 |
| `model_selftest` | the DAC model flags a 20-bit frame, a too-fast SCLK (128 errors of 8 kinds), and counts a write under the power-on LDACMODE = 1 |
| `bus8` | one bus per DAC: the same ramps, 112 frames, 2.08 us grid, all buses in one slot |

The checks were checked: an RTL ramp that does not clamp at its target fails `ramps8`, and an
RTL late comparison with `<` in place of `<=` fails `late_entry`; a model that sends one code too
high fails the replay. `slab/tests/test_qick2_bias.py` replays all 17 stored results (no
Vivado), plus 240 random ramps on the model against window and slew limits (landing checked for those that fit the run), no frame
without a change, and no frame for a DAC that is not adopted.

### 7.7 What a lab image needs

In the stock rfbv2 block design (`qick_tprocv2_216_rfbv2_standard/bd_2023-1.tcl:277-336`,
hierarchy `rfb_control`) the bias pins are driven as follows; the player goes between them:

| Pin (port of `rfb_control`) | Stock net | With the player |
|---|---|---|
| `DAC_1V8_BIAS_SCLK` | `bias_spi_sck_o` | player `bus_sclk`; `bias_spi/sck_o` to player `lx_sclk` |
| `DAC_1V8_BIAS_SDIN` | `bias_spi_io0_o` | player `bus_sdin`; `io0_o` to `lx_mosi` |
| `DAC_1V8_BIAS_SDO` | `DAC_1V8_BIAS_SDO_1` to `bias_spi/io1_i` | to player `bus_sdo`; player `lx_miso` to `io1_i` |
| `DAC_1V8_BIAS_S0..S2`, `DAC_1V8_BIAS_SYNCn` | `bias_spi_ss_o` through `bias_spi_bits` (`qick_vec2bit`) `dout0..3` | player `bus_sel[2:0]`, `bus_syncn`; `ss_o` (4 bits) to `lx_ss` directly (`bias_spi_bits` no longer needed) |
| `DAC_1V8_BIAS_SWEN` | `bias_gpio` | unchanged (Linux) |
| CLRn | constant 1 | unchanged |

- The stock core keeps working unchanged while Linux owns the bus (the mux passes its pins
  straight through, combinationally); the library's `bias_spi` driver needs no change except
  that it should check `OWNER` and refuse to write while the player owns the bus.
- Clock: the player on the tProc timing clock, with its time input from the tProc's time
  counter (`t_now`, +1 per clock). The stock SPI stays on `pl_clk0`; its pins are synchronised
  inside the player for the idle and conflict checks.
- Registers: two AXI-Lite slaves (user, supervisor) with CDC to the timing clock (not written);
  timed commands from the tProc need a data port of at least about 50 bits or several pushes
  (the stock image has one 8-bit port, `OUT_DPORT_DW` = 8).
- Output registers in the IOBs, and PULLUP on SYNCn and S0-S2 in the XDC (section 3.6).
- The lab generator (`firmware/projects/slab_tprocv2_216/make_bd.py`, on other branches) was
  not touched; the change is the table above plus the two AXI slaves.

### 7.8 What needs a box

- The output slope and settling into the 1 uF (amplifier current; section 2.2), and the
  update instant against the tProc time base, on a scope.
- Today's software update latency and jitter (`set_volt` from Python, and through the board
  server): never measured; section 1.3 estimates 0.1-1 ms.
- What the part does with LDACMODE = 1 and LDAC grounded (today's setting) and with a cut
  frame; whether read data survives deselection (which decides the readback slot's length).
- SDO round trip through the translator and bus switch at 13.44 MHz (the phase scan, `RB_PHASE`),
  and whether 26.88 MHz writes are clean through the same path.
- Pin behaviour during bitstream load (section 3.6).
- The three library changes below.

### 7.9 Library changes on this branch (none run on a board)

Three separate commits, each reversible on its own (`slab/CHANGES.md`):

1. `BiasDAC11001.CONFIG1` = 0x000E00 (LDACMODE = 0). Restore: set it to 0x4E00.
2. `spi.send_m` waits for `IPISR.DTR_Empty` (PG153: last bit out, TX FIFO empty) before it
   changes the slave select or pulses LE, timeout 0.1 s. This affects every SPI device on the
   RF board. Restore: `spi.wait_done = False`.
3. Start-up: `BiasDAC11001(init='hold')`, the default, reads CONFIG1 first; if it holds a value a
   library writes (0x000E00, or upstream's 0x004E00) the present code is kept (`code_at_start`),
   no DAC-DATA is written. A DAC still in its power-on state (004C80h) has no value to hold
   (code 0, -10 V, with its switch off) and is set to 0 V as before. `init='zero'` or
   `RFQickSoc216V1(..., bias_init='zero')` restores upstream. ZCU111 (AD5781) is unchanged.

Tested in `slab/tests/test_bias_dac_lib.py` against a fake AXI Quad SPI and eight fake
DAC11001A in which a frame takes longer than a register access: with upstream's send a fast
caller cuts frames (the finding reproduced); with the wait none is cut; hold, power-on and zero
start-ups; the option reaching the drivers.
