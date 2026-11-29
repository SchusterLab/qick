# QICK hardware review: the current QICK box, what is public about QICK II, and what we should ask for

Status: 2026-11-29, branch `lab/qick2-hardware`. A desk study for a hardware review meeting with the
QICK collaboration. Sources were read, not measured: schematics, the QICK box paper, AMD and part data
sheets, the library and firmware in this repository, and the lab's own notes. Nothing here was run on
a board for this study; lab measurements quoted are those already recorded in the repository.

How each statement is marked:

- **[S]** stated in a cited source (schematic sheet, paper, data sheet, code line);
- **[L]** measured by the lab, as already recorded in this repository (`slab/NOTEBOOK.md`,
  `slab/UPSTREAM-LOG.md`, branch notes);
- **[I]** our inference or arithmetic from [S] and [L]; it can be wrong.

## Summary in plain language

**What today's box is.** A ZCU216 evaluation board (one AMD RFSoC with 16 DACs at up to 9.85 GS/s and 16 ADCs
at up to 2.5 GS/s) plus a carrier board with plug-in cards: RF outputs and inputs with tunable filters,
step attenuators and many amplifier stages, DC-coupled outputs, "DC" inputs, and eight 20-bit bias outputs.
Only 8 of the 16 ADCs reach the front panel. Every converter connects to its SMA with no frequency
conversion, so readouts at 6-8 GHz are sampled in the ADC's third to seventh Nyquist zone.

**What limits us that hardware decides.**
1. *Folded noise.* Wideband gain in front of an undersampling ADC folds the noise of about seven zones onto
   the readout (about 8.5 dB, consistent with the lab's 8.4 dB and the paper's 7.6 dB). The tunable filters
   roll off too slowly to fix this unless set within about 0.4 GHz of the band.
2. *No reference path.* There is no loopback, no card memory beyond a 4-bit type code, no monitors and no
   readback, so the gain gap we see (14-29 dB) cannot be calibrated and faults are invisible.
3. *No safe power-up state.* Outputs and amplifiers are driven from bitstream load, and bias outputs step
   at every software start.
4. *Few timed digital lines.* Five trigger outputs and one input, on "spare" pins.
5. *Host bandwidth.* 1 GbE carries a twelfth of one ADC channel, so traces on many channels are impossible.
6. *Clock ratios and latency.* Non-integer clock ratios cause phase-reset and trigger jitter; AMD publishes
   no converter latency figures, so the feedback latency is only partly known.

**What is public about the next hardware.** Almost nothing. Fermilab's XCOM paper says it will port XCOM to
AMD's Versal RF platform, and a trade-press report says a next QICK will be based on Versal RF parts. No
board, card or front end has been described publicly (Part B).

**What to ask for** (Part D): a calibrated loopback; EEPROMs, presence pins and monitors on every card;
a hardware safe state; steep fixed input filters for the planned sampling rates; at least 16 timed
digital outputs; integer, software-selectable clocks with multi-board sync designed in; a 10/25 GbE or
PCIe host path from the fabric with trace memory; expansion ports (a fast, timed LVDS port and a slow
I2C/SPI port); per-channel rails and readback; and stated latencies. Most of these are cheap to put on a
board now and impossible to add later. Part D3 lists a day of measurements on the current box that would
put numbers behind them.

## Sources

| Short name | What | Where |
|---|---|---|
| SCH-MB | RF main board schematic, 9 sheets, dated 2024-08-02 (an earlier print dated 2024-05-29 differs only in mechanical parts: screws, header pin length, three extra cables) | SLAC public files, `meeg/qick/rfboard/qick_rf216/schematics/RF_MainBoard_8_2_24.pdf` and `RF_MainBoard.pdf` |
| SCH-RFIN, SCH-RFOUT, SCH-DCIN, SCH-DCOUT | Daughter card schematics, one sheet each, dated 2023-09-26 | same directory: `RF In.pdf`, `RF Out.pdf`, `DC In.pdf`, `DC Out.pdf` |
| GEN4 | Altium fabrication package `RF_Gen4.zip` (Gerbers, drill, stack-up sheet, BOM of 2022-09-22): the earlier **ZCU111** RF board v2, with on-board LO synthesizers (3 x LMX2595/2594) and Marki mixers | `meeg/qick/rfboard/v2/RF_Gen4.zip` |
| BOX | "The QICK Box: A Modular RF Front-End System for Quantum Control and Readout", Arnaldi et al., arXiv:2610.03609v1 (2 Oct 2026) | arXiv |
| XCOM | "XCOM: Full Mesh Network Synchronization and Low-Latency Communication for QICK", Martin et al., arXiv:2603.18977 (20 Mar 2026) | arXiv |
| QICK1 | Stefanazzi et al., Rev. Sci. Instrum. 93, 044709 (2022), arXiv:2110.00557 | arXiv |
| AMD | DS926, PG269, UG1390, UG1437 (versions in the text) | docs.amd.com |
| LIB | `qick_lib/qick/rfboard.py`, `drivers/hardware.py`, `qick.py`, `board_utils/` | this repository |
| FW | `firmware/projects/qick_tprocv2_216_rfbv2_standard/ios.xdc` (stock) and the lab image on `lab/box-firmware` | this repository |
| LAB | `slab/NOTEBOOK.md`, `slab/UPSTREAM-LOG.md` (main); `slab/notes/rfbox-driver.md`, `box-detection.md` (`lab/box-detect`); `clock-plan.md` (`lab/clock-plan`); `readout-limits.md` (main); `qick2-properties.md`, `qick2-sequencer.md` (`lab/qick2-design`) | this repository |

The SLAC public tree (`s3df.slac.stanford.edu/people/meeg/qick/rfboard/`) holds, in full: `qick_rf216/`
(the six schematic PDFs above, three demo notebooks, bitstreams `qick_rf216_v1/v2`), `v1/` (ZCU111 RF board
v1 bitstream, notebook, one photo) and `v2/` (ZCU111 RF board v2 bitstream, notebooks, `RF_Gen4.zip`). There
is **no** layout, BOM, mechanical drawing or test report for the ZCU216 board, no schematic for the balun
cards, and no directory for a next generation. One subdirectory (`v2/2022-08-09_111_rfbv2_no_tproc/`) is
listed but returns 404.

## Part A. The current hardware

### A0. What the QICK box is

- **[S BOX §II]** A ZCU216 (XCZU49DR RFSoC Gen 3) plus a "companion board" (the RF main board) in a 2U
  case. The main board plugs onto the ZCU216's two RFMC connectors and draws its power from them; the
  box needs one 12 V, 100 W supply into the ZCU216. Up to 16 outputs, up to 8 inputs, 8 bias outputs.
- **[S SCH-MB sheets 5-8]** Board-to-board connectors: Samtec LPAM-50 (RFMC side) to LPAM-20/-30
  daughter-card sockets. Four DAC slots (4 channels each: DAC tiles 228-231, all 16 RF-DACs) and four ADC
  slots (2 channels each: 8 of the 16 RF-ADCs). The ADC common-mode nets reach the board only from tiles
  225 and 226 (`VCM01_225`, `VCM23_226`, ...), and the library links readouts to cards only for ADC tiles
  1 and 2 **[S LIB `rfboard.py:1178-1185`]**; the other eight ADCs are not used in a box **[I]**.
- **[S BOX §II.B]** Six card types: RF Out (100 MHz-9 GHz), DC Out (DC-1.5 GHz), RF In (50 MHz-9 GHz),
  DC In (DC-1.5 GHz), Balun Out, Balun In. Output cards have four channels, input cards two, "a deliberate
  design choice".
- **[S GEN4]** The previous generation (ZCU111 RF board v2, 2022) was a single 14-layer Rogers 4350B
  board with three LMX2595/2594 LO synthesizers, Marki MM1-0212HSM mixers, AD5791 20-bit bias DACs and the
  same amplifier, attenuator and expander families. The ZCU216 box dropped the LOs and mixers for direct
  synthesis and direct sampling, and split the board into a carrier and plug-in cards.

### A1. Signal chains

#### RF Out card (4 channels) [S SCH-RFOUT; BOX Fig. 3]

    DAC_P/N --100 pF--100 pF--> MABA-011118 balun --> ADMV8818 HPF+LPF --> PE43705 (att1)
            --> PMA3-83LN+ --> PE43705 (att2) --> PMA3-83LN+ --> SMA

- **DC coupling: none.** The DAC pair is AC-coupled (2 x 100 pF) into the balun; the paper gives
  100 MHz-9 GHz **[S]**.
- **Amplifier rails:** one 5 V rail per *pair* of channels (`RFOUT5V0_0/1`, from the card's MCP23S08);
  channels 0 and 2 share one, 1 and 3 the other **[S SCH-RFOUT; LIB `rfboard.py:512`]**.
- **Attenuators:** two PE43705, 0-31.75 dB in 0.25 dB each, serial write only (no data-out pin used)
  **[S]**. The paper calls them "3-30 dB" and measures 0-45 dB total with 0.22 dB rms error **[S BOX Fig. 8]**;
  the lab measured attenuation 4-7 % above the commanded dB at 6.9 GHz **[L rfbox-driver.md]**.
- **Measured:** maximum output before compression about +10 dBm, more than -10 dBm at 9 GHz; DAC in
  Nyquist zone 2 above about 5 GHz gives more power; two-stage amplifier droop about 2 dB per stage across
  the band; non-harmonic SFDR about 75 dBc at 1.9 GHz; noise floor below -150 dBc/Hz 1 GHz from an 8 GHz
  -20 dBm tone **[S BOX §II.D.1]**.
- A TCM2-33WX+ transformer footprint (U287, a 10-3000 MHz part) appears on the RF Out sheet with no
  connection to a channel; it looks like a leftover of the ZCU111 library (same designator in GEN4) **[I]**.

Data-sheet budget at 6-7 GHz **[S data sheets; sum is I]**: balun MABA-011118 -1.9 dB (1:2 impedance,
amplitude balance 1.5 dB), ADMV8818 -3.5 dB bypassed or -7.3 to -8.6 dB filtering, two PE43705 at
-2.4 to -2.5 dB each at 0 dB setting, two PMA3-83LN+ at +19 to +20.5 dB each (specified 0.5-8.0 GHz; input
return loss 6.3 dB at 8 GHz). Net about +30 dB with the filter bypassed, about +26 dB filtering. The
PMA3-83LN+ output P1dB is +17 to +19 dBm, so the paper's +10 dBm maximum is set by the DAC and losses, not
by the last stage **[I]**. The PE43705 is specified at 0.25 dB steps only to 6 GHz (0.5 dB to 7 GHz, 1 dB to
8 GHz), with accuracy +(0.3 dB + 6.5-7 %) at 4-8 GHz: the lab's 4-7 % excess is within that **[S pSemi
DOC-89603; L]**. In serial mode it powers up at maximum attenuation (31.75 dB) and has no readback pin.

#### RF In card (2 channels) [S SCH-RFIN; BOX Fig. 4]

    SMA --100 pF--> MAAL-011130 LNA --> ADMV8818 HPF+LPF --> GVA-93+ --> GVA-93+ --> PE43705
        --> GVA-93+ --> GVA-93+ --> GVA-93+ --> MABA-011118 balun --> ADC_P/N

- Six amplifiers per channel on one switched 5 V rail (`RFIN5V0CHn_EN`); the only adjustable attenuator
  sits after the first three gain stages, so it protects the last three stages and the ADC but not the
  first three **[S; LIB rfbox `SCHEMATIC`]**.
- **[S BOX §II.D.2]** Gain about 90 dB maximum (1-5 GHz), 37 dB maximum at 9 GHz; noise temperature
  about 100 K (1.4 dB NF) at 3-6 GHz, rising above 6 GHz "as the first-stage gain drops"; "nominal input
  dynamic range -95 dBm to -55 dBm".
- **[L]** On a lab box the chain compresses when the RF In attenuator is set below 28 dB; the RF-ADC
  step attenuator (DSA) is at 0 dB after a bitstream load, and at 0 dB an RF In amplifier alone drives
  the ADC over range (`rfbox-driver.md`). The DSA steps are about 0.4 dB larger than nominal.
- **[L UPSTREAM-LOG B13]** The paper's gain figure is 14-18 dB below a data-sheet budget at 2 GHz and
  25-29 dB below at 7 GHz at equal attenuator setting; the schematics show no hidden loss.

Data-sheet budget at 6 GHz **[S data sheets; sum is I]**: MAAL-011130 +23 dB (NF 1.2 dB, OP1dB +13 dBm;
specified 2-18 GHz only, so nothing is guaranteed below 2 GHz), ADMV8818 -7.3 dB filtering, two GVA-93+
at +16.4 dB, PE43705 -2.4 dB at 0 dB, three GVA-93+ at +16.4 dB, MABA-011118 -1.9 dB. Net about +93 dB
with the filter on, cascade noise figure about 1.3 dB set by the LNA. At 8-9 GHz the GVA-93+ drops to
+15-16 dB and its OP1dB to +9-10 dBm, and its return loss is 9 dB, so five in series ripple. The ADC full
scale is +1 dBm, so the ADC overloads before the last amplifier for any setting **[I]**. The paper's
measured gain sits 14-18 dB below such a budget at 2 GHz and 25-29 dB below at 7 GHz (B13); the data sheets
do not explain the gap.

#### DC Out card (4 channels) [S SCH-DCOUT; BOX Fig. 5]

    DAC_P/N (each leg 73.2 ohm to ground) --88.7 ohm--> LMH5401 FDA (324 ohm feedback) --40.2 ohm-->
         OUT+ --> LFCN-1800D+ low-pass --> SMA ;  OUT- --40.2 ohm--> 49.9 ohm to ground

- **DC coupled** from the DAC pins to the SMA: no series capacitor **[S]**. Bandwidth set by the
  LFCN-1800D+ (DC-1.8 GHz); the paper says DC-1.5 GHz.
- Amplifier gain about 324/88.7 = 3.7 (11 dB) differential, then single-ended output and a 50 ohm source,
  so roughly 5 dB into a 50 ohm load **[I, from resistor values; not the paper's "unity gain"]**. The DC
  operating point depends on the RF-DAC output stage (DAC_AVTT and output-current mode) through the
  73.2 ohm terminations: not documented anywhere we found **[I]**.
- Per-channel power-down (`PD0-3`) from the card expander. No attenuator, no offset trim, no filter
  choice.

#### DC In card (2 channels) [S SCH-DCIN; BOX Fig. 6]

    SMA (diode clamp MMBD352 to +-2.5 V, 357 ohm shunt) --1.0 uF--> LMH5401 (gain set 127/22.6)
        --> LMH6401 DVGA (-6 to 26 dB, 1 dB) --40.2 ohm--> ADC_P/N (common mode from the RFSoC VCM pin)

- **Not DC coupled:** there is a 1.0 uF series capacitor (C9) at the input **[S SCH-DCIN]**. With the
  roughly 50 ohm input the high-pass corner is of order 3 kHz **[I]**. The card's name and the paper's
  "DC-coupled inputs (DC-1.5 GHz)" disagree with the schematic; a question for the designers (Part D).
- Paper: LMH5401 4 GHz, LMH6401 4.5 GHz, up to 26 dB, NF 8 dB at 1 GHz **[S BOX]**.

#### Balun cards

No schematic is published. The library and paper treat them as plain baluns with nothing to drive
(IDs 5 and 6) **[S LIB; BOX]**.

#### Filters: what rejects images and aliases

| Where | Part | What it can do | Evidence of rejection |
|---|---|---|---|
| RF Out, RF In | ADMV8818, one per channel | HPF bands 1.75-3.55, 3.4-7.25, 6.6-12.6, 12.5-19.9 GHz; LPF bands 2.05-3.85, 3.35-7.25, 7.0-13.0, 12.55-18.85 GHz; 16 states per band; bypass **[S data sheet via LIB `FILTER_BANDS`]** | Paper: "image rejection of 20 dB at 1 GHz from the carrier" as a band-pass; filter set to about 0.4 GHz half-width "adds 10 dB of insertion loss" **[S BOX]**. Lab: with the HPF corner at 5.97 GHz a 5338 MHz alias partner was rejected only 8.6 dB relative to bypass; LPF section costs 3-6 dB in band; a band change moves in-band loss about 1 dB **[L rfbox-driver.md]** |
| RF In input | 100 pF series capacitor | high-pass of order 30 MHz in 50 ohm **[I]** | none |
| DC Out | LFCN-1800D+ | fixed DC-1.8 GHz low-pass | Data sheet: insertion loss <= 1.0 dB DC-1.8 GHz, 3 dB at 2.125 GHz, 20 dB at 2.55 GHz, 40 dB at 3.0-7.2 GHz, but only 20 dB at 8.6 GHz **[S Mini-Circuits LFCN-1800D+]**. The rejection falls again where the DAC images of low-frequency pulses sit (9.58 GHz - f) **[I]** |
| DC In | none | the ADC sees everything up to the amplifiers' 4 GHz | none |
| RF-DAC, RF-ADC | digital (interpolation, decimation, IMR) | cannot remove analog images or aliases | - |

ADMV8818 data sheet (Rev. 0, the revision we could obtain) **[S]**: insertion loss 3.2 dB bypassed at
2 GHz (4.4 dB at 10 GHz); 7.3 dB filtering at 2-6 GHz and 8.6 dB at 6-10 GHz; wideband rejection 35 dB,
reached 0.65-3.1 GHz below the HPF corner and 0.7-3.95 GHz above the LPF corner depending on band (LPF band
3, the one near 7-8 GHz: 2.3-3.2 GHz to reach 35 dB). Power-up state: both filters bypassed. SPI with
readback. **[I]** A 35 dB skirt spread over 2-3 GHz is about 12-15 dB/GHz; an alias partner 1.2-1.6 GHz
away is therefore attenuated by roughly 15-20 dB at best, and the lab's 8.6 dB at 630 MHz below the corner
fits.

#### The image and alias problem in numbers

- **ADC aliases [S/L].** At 2457.6 MS/s the Nyquist zones are 1228.8 MHz wide. A 6950 MHz readout
  appears at 422.8 MHz digital; so do 5338.0 MHz (2 fs + f_dig) and 7795.6 MHz (3 fs - f_dig)
  (`qick.freqplan.ro_aliases`; measured on a lab box). The RF In chain has about 90 dB of gain over
  roughly 0.05-9 GHz, i.e. over about seven Nyquist zones, so with the filter in bypass the thermal noise of
  about seven zones folds onto the readout: about 10 log10(7) = 8.5 dB more noise than one zone **[I]**.
  This matches both independent measurements: the paper's 7.6 dB reduction of integrated rms noise with a
  1 GHz band-pass **[S BOX Fig. 13]**, and the lab's +8.4 dB tone-to-noise improvement when the HPF corner
  was raised to 6.60 GHz below a 6.9 GHz readout, after which the noise referred to the feedline was 7-10 K,
  the cold amplifier's value **[L rfbox-driver.md]**.
- **Why the filter is marginal [I].** The alias partner that matters is 2 x 1228.8 - 2 x 422.8 = 1612 MHz
  below the readout for this example; in general partners sit at distances 2 f_dig and fs - 2 f_dig. With a
  roll-off of only about 10-20 dB per GHz near the corner (the two data points above), the filter must sit
  within about 0.4 GHz of the band edge, and its in-band loss then rises. A fixed, steep band-pass per
  readout band (cavity or LTCC, 40-60 dB at 1 GHz away) would remove the problem; the tunable part trades
  steepness for flexibility.
- **DAC images [S clock-plan.md].** The DAC image of a tone f sits at fs_dac - f (and k fs_dac +- f).
  At 9584.64 MS/s a 6 GHz drive has its first image at 3.58 GHz, at 0.4 to 12 dB below the tone for
  5-8.5 GHz tones in mix mode (sinc arithmetic). The RF Out ADMV8818 can remove it only if the image is
  well outside the passband.
- **The integer clock plan makes the DAC image hit the readout exactly [S clock-plan.md, NOTEBOOK
  2026-11-28].** With DAC fs = 4 x ADC fs, fs_dac - f folds onto the readout's own digital frequency for
  every f. To keep it 40 dB below the tone at the ADC, the input path must attenuate 1.1-4.6 GHz by about
  28-40 dB more than the readout band, most at the low end of the band (image at 4.58 GHz for a 5 GHz
  readout). This is a hardware requirement on the RF In filter (or a fixed high-pass) if QICK II adopts
  integer clocking.

### A2. Converters and clocking

AMD documents used: DS926 v1.14 (2024-12-23), PG269 v2.6 (2025-05-29), UG1390 v1.2 (2023-12-07), UG1437
v1.1 (2022-08-25), DS889 v1.14. Page numbers are the printed ones.

| Item | Value | Source |
|---|---|---|
| Device | XCZU49DR-2FFVF1760, RFSoC Gen 3 | UG1390 p.5 |
| RF-DAC | 16, 14-bit; 0.5-9.85 GS/s in datapath modes 2-4 (9.70 with clock forwarding), 7.0 GS/s in mode 1 (full DUC) | DS926 Table 132 |
| RF-DAC analog bandwidth | 6 GHz (-3 dB) typ.; return loss -10 dB to 6 GHz; **no DAC figure is given above 5.9 GHz** | DS926 Table 132 |
| RF-DAC output | full-scale current 20 mA or 32 mA, or VOP 2.25-40.5 mA (AC coupled) in 43.75 uA steps; max power -18.5 to 6.5 dBm (VDAC_AVTT 3.0 V, 100 ohm, < 200 MHz); DC coupling derates the dynamic range by 12 dB; DAC_AVTT 2.5 V for 20 mA, 3.0 V for 32 mA or VOP (chip-wide choice) | DS926 Tables 2, 132; PG269 p.109-111 |
| RF-DAC noise, linearity at 5.9 GHz (20 mA) | NSD -157.0 dBm/Hz, SFDR 66.9 dBc ("low noise"); -155.8 dBm/Hz, 72.3 dBc ("high linearity") | DS926 Table 139 |
| DAC decoder modes | "Maximum linearity, for randomized decoder" or "Maximum SNR, for non-randomized decoder" (`XRFdc_SetDecoderMode`); **nothing is said about mid-scale or zero-crossing behaviour** | PG269 Table 111, p.300 |
| Mix mode, IMR | mix mode raises zone-2 output with a roughly flat response, zones above 2 "typically not used"; IMR: extra x2 interpolation with 60 dBc image suppression, avoid 0.2-0.3 fs | PG269 p.113, 127-130 |
| RF-ADC | 16, 14-bit, quad tiles 0.5-2.5 GS/s; full scale 1 Vppd = +1 dBm (DSA 0 dB); max input 14.6 dBm with DSA >= 15 dB; DSA 0-27 dB in 1 dB; 6 GHz bandwidth (-3 dB) | DS926 Table 117 |
| RF-ADC noise, linearity (2.5 GS/s) | NSD -150.0 dBFS/Hz at 240 MHz, -146.0 at 3.5 GHz, -144.0 at 5.9 GHz (about 3-4 dB worse with the internal PLL); SFDR 75 dBc and IM3 -53 dBc at 5.9 GHz; **no noise figure and nothing above 5.9 GHz** | DS926 Table 122 |
| ADC calibration | foreground at start-up (input at k fs/4 must be below -95 dBFS during it); background offset, gain and time-skew calibration need a signal >= -40 dBFS and must be frozen when the input stays below that for > 100 us | PG269 p.84-89 |
| Tile PLL | reference 102.4-615 MHz, R = 1 only; DAC output 500-6882 or 7863-10000 MHz (a hole between); ADC 500-5000 MHz; phase noise -130.7 dBc/Hz at 1 MHz normalised to 1 GHz from 245.76 MHz | DS926 Table 144 |
| External sample clock | 102.4 MHz-10 GHz, 0.9-2.8 Vppd, AC coupled; **no jitter requirement stated** | DS926 Table 144 |
| PL interface | 614 MHz (ADC; DAC with DUC), 625 MHz (DAC without DUC) | DS926 Table 87 |
| MTS | aligns divider phases, FIFO latencies and NCO updates via SYSREF; within one device +-1/fs, +-10 ps with clock forwarding; needs a continuous SYSREF (0.4-10 MHz, <= 1 ps rms) that is an integer submultiple of all converter and PL clocks; across devices no accuracy figure | DS926 Tables 144, 146; PG269 p.183-190 |
| **Datapath latency** | **no table in PG269 v2.6 or DS926**; the gearbox FIFOs make latency non-deterministic from tile to tile unless MTS with a target latency is used (example: 280 measured + 16 margin); the reported number is relative, not absolute | PG269 p.92, 183-188, 268 |

Clock tree on the ZCU216 with the CLK104 (UG1437):

- LMK04828B: PLL1 reference from an SMA (J11), an on-board 10 MHz TCXO, or a recovered clock from the PL;
  PLL2 with a 160 MHz VCXO. It makes ADC_REFCLK and DAC_REFCLK, SYSREF for the converters and the PL,
  PL_CLK, and an OUTPUT_REF on SMA J10 "for multi-tile and multi-board synchronization" (UG1437 p.4-16).
- Two LMX2594 synthesizers can deliver ADC and DAC sample clocks up to 10 GHz over SSMP cables
  (-131 dBc/Hz at 1 MHz at 4 GHz; -124 dBc/Hz at 1 MHz at 10 GHz) (UG1437 p.5, 12). **QICK does not use them**:
  the library programs the LMK04828 for a 245.76 MHz reference into the tile PLLs (`qick.py:1270-1290`).
- The ZCU216 also brings ADC_CLK_225 and DAC_CLK_229 to SMAs for a direct sample clock (UG1390 p.5).
- Jitter at 6-8 GHz [I]: a sampling clock with rms jitter t_j limits SNR to -20 log10(2 pi f t_j). For
  100 fs at 7 GHz that is 47 dB, which is above what a qubit readout needs per sample but sets the phase-noise
  floor of a drive tone; the tile PLL figure above (-130.7 dBc/Hz at 1 MHz at 1 GHz) scales by
  20 log10(7) = +17 dB at 7 GHz, i.e. about -114 dBc/Hz at 1 MHz offset. Whether this matters for two-qubit
  gate fidelity is not established here; an external LMX2594 sample clock is the hardware option already
  on the CLK104.
- Multi-board: XCOM (Part C2) uses a shared reference, LMK04828 zero-delay mode and MTS; 20 ps skew
  between three boards [S XCOM]. White Rabbit is not used; feasible in principle on the SFP cage and an
  LMK reference input, not demonstrated [I].


### A3. Digital I/O, control and housekeeping [S SCH-MB sheets 1-4, 9; FW ios.xdc]

#### What reaches the main board from the FPGA

All control is 1.8 V LVCMOS on the RFMC connectors' digital pins (ADCIO_00-15 and DACIO_00-15), level
shifted on the board to 3.3 V (SN74AXC4T774, SN74LXC2T45) and fanned out with CDCLVC1108 buffers:

| Function | FPGA pins | Notes |
|---|---|---|
| Card SPI (shared by all cards): SCLK, SDI, CSn, SDO | ADCIO_00-03 | SDO comes back through an 8:1 mux (SN74CBTLV3251) selected by the card select |
| Attenuator bus (PE43705): CLK, SI, LE | ADCIO_06, 07, 10 | write only |
| Card select: enable + 3 bits | ADCIO_11-14 | the eight `*_BOARD_SEL` lines have 4.7 k pull-downs, so no card is selected while the FPGA pins float **[S sheet 3]** |
| Chip select inside a card: 3 bits | DACIO_08-10 | |
| Bias DAC SPI: SCLK, SDIN, SDO, CLRn, SYNCn, S0-S2 | DACIO_00-07 | S0-S2 select one of eight DAC11001A |
| Bias output switch enable | ADCIO_15 | one line for all eight DG469 switches |
| 2 MHz sync clock for the box's switching regulators | ADCIO_09 | generated by the bitstream |
| Fan fail, over-temperature (MAX6643, active low) | ADCIO_04, 05 | not constrained in the stock image; read by the lab image (`lab/box-firmware`) |
| SPARE0-5 | DACIO_11-15, ADCIO_08 | to six front SMA connectors through SN74LXC2T45 translators, **3.3 V**, direction set per channel by a jumper |

The stock rfbv2 image drives tProc trigger outputs 0-4 on SPARE0-4 and takes SPARE5 as the external
start input of the tProc (`bd_2023-1.tcl:2760-2788`). PMOD1 on the ZCU216 (8 lines) is driven by an AXI
GPIO, i.e. by software, not by the tProc; PMOD0 drives eight LEDs **[S FW]**. So the stock box has
**five timed trigger outputs and one start input**; the paper's "sixteen general-purpose digital I/O
ports" are not all timed **[I]**. Rise time of the PMOD drivers in the XCOM measurement: 1.5 ns **[S XCOM
Fig. 5]**. No isolation, no differential outputs, no 50 ohm drivers.

#### Card identification

- One MCP23S08 per card: pins 0-3 are outputs (rails, power-downs), pins 4-7 read a 4-bit card type
  (RF Out 3, DC Out 1, Balun Out 6; RF In 2, DC In 0, Balun In 5) **[S LIB]**. MCP23S08 has no non-volatile
  memory: only volatile registers **[S Microchip MCP23S08 data sheet]**.
- No EEPROM, serial number, revision code or calibration storage on any card or on the main board: none
  appears in the six schematics **[S]** (none on GEN4 either). The ZCU216 itself carries its own board
  identification EEPROM (not checked for this note).
- A reading of 0 is a valid ID (DC In) and also what an empty slot can read; the lab's probe needs a
  write-then-read of a harmless register to tell a card from a floating line, and still cannot see a card
  type that has no expander **[L box-detection.md]**.
- Presence of the box itself is not designed in: the lab infers it from the fan/temperature alarm lines
  idling high **[L box-detection.md]**.

#### Monitors and alarms

- **Temperature:** one MAX6643 fan controller with one remote diode (a CMPT3906 transistor) drives the two
  fans and gives two pin-strapped alarms (FANFAIL, OVERTEMP) **[S sheet 3]**. The MAX6643 compares the hotter of its die and the diode with pin-strapped thresholds (over-temperature
  trip 60-100 C in 5 C steps) and has **no digital interface** **[S Maxim 19-3305]**. No digital
  temperature reading.
- **Supplies:** no current or voltage monitor anywhere on the main board or cards **[S]**. The ZCU216's
  own rails (including DAC_AVTT) have INA226 monitors readable from Linux **[S LIB `board_utils/sensors.py`]**.
- **Amplifier rails:** the expander pin can be read back, but it is the commanded level, not the rail
  **[S LIB]**. A shorted or unpowered amplifier is invisible.
- **Readback overall:** filters (ADMV8818), DVGA gain (LMH6401), bias setpoints (DAC11001A) and expander
  pins can be read; attenuators (PE43705) and the bias switch cannot **[L rfbox-driver.md]**.

#### Power and power-up

- 12 V from the ZCU216 (`VCC12_SW`) to LT8642S bucks, LT3580 inverters, LT8364, then low-noise LDOs
  (LT3045, LT3094, LT3015, TL1963A): +-15 V (bias), +-2.5 V and +-3.0 V, +5.5 V, +5 V (bias DAC), 3.3 V
  **[S sheet 2]**. The switchers are synchronised to 2 MHz from the FPGA (`2MHZ_PWR_SYNC`): before the
  bitstream runs, they free-run **[S; I]**. 2 MHz and harmonics are therefore a known spur family to look
  for on bias outputs and low-frequency inputs **[I]**.
- What happens at power-up: the card-select pull-downs keep every card deselected until the FPGA drives
  the lines **[S]**. The stock image drives every control pin as soon as the bitstream loads, also on a bare
  ZCU216 **[S FW; UPSTREAM-LOG B8]**. The library's constructor then writes all eight bias outputs to 0 V
  and enables the bias switch on every image load or server start, and leaves an RF In amplifier that was
  on before the load still on **[L rfbox-driver.md]**. The DAC11001A "powers up at zero scale, and remains
  at zero scale until a valid DAC command is issued" **[S TI DAC11001A data sheet, §8.1]**; with the
  board's +-10 V references, zero scale is the -10 V end (code 0 in the library's conversion) **[I]**.
  What reaches the bias SMA during power-up then depends on the DG469 (an SPDT switch, 3.6 ohm on, 58 pC
  charge injection **[S Vishay 71470]**), whose state with its FPGA pin
  undriven is not defined on the sheet (no pull resistor is visible at the resolution read) **[I]**.
  A measurement (Part D3, M5) settles this.

#### Bias (DC) outputs [S sheet 4; BOX]

- Eight DAC11001A (20-bit) with an ADR445 reference, ADA4004 reference buffers and output amplifiers,
  +-15 V supplies, then a DG469 switch and 10 ohm to an SMA. Range +-10 V, so 1 LSB = 19.1 uV **[S LIB
  `BiasDAC11001`]**.
- Paper: "1 ppm resolution, 1 ppm integral nonlinearity", 7.8 nV/rtHz white noise with a 1/f knee at
  4 Hz **[S BOX]**.
- DAC11001A: 1 us settling, 1 nV-s glitch, 7 nV/rtHz at mid-scale, INL +-2 LSB (A grade) **[S TI data
  sheet]**. The output filtering on the board and which DG469 throw is the safe one were not
  established from the sheet at the resolution read; the paper gives no settling time.
- Each DAC has its own SPI select, CLRn and ALARM pin on the sheet; the eight switches share one enable.
- There is no path to add a fast pulse to a bias output on the board; fast flux comes from a DC Out
  channel and has to be combined outside (bias tee or resistive combiner) **[I]**.

### A4. Memory, compute and links on the ZCU216 [S UG1390 v1.2; DS926]

| Item | Value | Source |
|---|---|---|
| Fabric | 425,280 LUTs; 4,272 DSP48E2; 1,080 block RAM (38 Mb); 80 UltraRAM (22.5 Mb) | UG1390 Table 1 |
| Fmax (-2) | block RAM 738 MHz (write-first), UltraRAM 600 MHz with output register, 500 MHz without; DSP48 775 MHz | DS926 Tables 80-83 |
| PS | 4 x Cortex-A53 at 1333 MHz, 2 x Cortex-R5F at 533 MHz | UG1390; DS926 Table 28 |
| PS memory | 4 GB DDR4 SODIMM, 64-bit | UG1390 p.24 |
| PL memory | two 32-bit DDR4-2666 interfaces; the guide says "2 GB" each in the feature list and 4 GB each (four 8 Gb x8 parts) in the text: 4 GB matches the parts. QICK's DDR4 buffer uses one of them (4 GB address space) | UG1390 p.6, 25; readout-limits.md |
| Ethernet | PS GEM3, RGMII, 10/100/1000 RJ45 | UG1390 p.39 |
| Fast serial | one 2 x 2 zSFP/zSFP+ cage on PL GTY quads 128/129 (no SFP28 or QSFP rating stated); one FMC+ HSPC with 8 GTY (used by XCOM's LVDS card on its LA pins) | UG1390 p.6, 45, 52 |
| Boot | dual QSPI, micro-SD, JTAG | UG1390 p.35 |
| Debug | USB with quad UART and JTAG | UG1390 |
| User I/O | two PMOD (3.3 V level-shifted to PL bank 88), 8 DIP switches, 5 buttons, 24 RGB LEDs | UG1390 p.48 |
| RFMC 2.0 | two Samtec LPAF 8 x 50; ADCIO[00:15] and DACIO[00:15] at 1.8 V (all 32 used by the RF main board) | UG1390 Table 6 |
| Housekeeping | MAX6643 fan controller from die temperature; MSP430 system controller; INA226 rail monitors | UG1390 p.57-58; LIB `board_utils/sensors.py` |
| Power | 12 V input; the box: 12 V, 100 W minimum | UG1390 p.60; BOX |

What bounds firmware [I, with readout-limits.md]: the host link is the PS's 1 GbE (about 0.1 GB/s); the
SFP cage on PL GTYs could carry 10 GbE (about 1.2 GB/s per lane) but no QICK design uses it; PL DDR4 gives
roughly 10-12 GB/s sustained per 4 GB interface; on-chip RAM (about 60 Mb) is mostly used by today's
buffers (the lab's builds reach 88-95 % block RAM; UltraRAM is unused).

### A5. Known problems from the lab's experience, and whether a new board could fix them

| # | Problem | Evidence | Hardware matter? | What a new board would need |
|---|---|---|---|---|
| K1 | Output floor at small gain on the full-speed generator: about 0.0023 of full scale (about -53 dBFS, about 19 LSB of the 14-bit DAC) for gain registers 1-40, following the pulse's phase and sign, absent at gain 0 | [L] UPSTREAM-LOG B9, LAB_RELEASE.md | **Probably partly.** Not in the digital generator. Hypothesis: DAC behaviour at mid-scale crossings (decoder mode); untested | DAC decoder mode choice exposed and characterised; analog attenuation after the DAC so pulses never need small digital amplitudes (the RF Out card already does this; the DC Out card does not) |
| K2 | RF In gain 14-29 dB below a data-sheet budget | [L] B13 | Possibly: ADC roll-off and 11-inch traces (the paper's own explanation of the slope) are hardware; the flat part is unexplained | Shorter RF traces from converter to card; a published level plan per card |
| K3 | Folded noise from other Nyquist zones dominates readout noise unless the HPF is set within about 0.4 GHz below the band | [L] rfbox-driver.md; [S] BOX Fig. 12-13 | **Yes.** Wideband gain plus a gentle tunable filter in front of an undersampling ADC | Steeper fixed band-pass options for the readout band, or a readout down-converter, or a faster ADC (Part C3) |
| K4 | Filter settings: a band change costs about 1 dB, LPF section 3-6 dB in band; library versions 0.2.432-0.2.447 wrote bypass for every request | [L] | The losses are hardware (ADMV8818); the bypass bug was software | Published per-state loss table, ideally per card (EEPROM) |
| K5 | Box versus bare board cannot be detected by design; empty slot reads like a DC In card | [L] box-detection.md | **Yes** | Presence pin per slot and for the carrier; ID EEPROM per card |
| K6 | Alarm lines not read by the stock image; no digital temperature or supply monitoring | [S] FW; [L] | **Yes** | I2C monitors (temperature per card, rail current) readable from software |
| K7 | Control pins driven from bitstream load; bias outputs stepped to 0 V at every library start; RF In amplifier left on across loads drives the ADC over range at DSA 0 | [L] B8, rfbox-driver.md | **Partly**: power-up state of the parts and the default of the switch are hardware | Hardware-defined safe state: outputs disabled and bias held until software enables, independent of firmware |
| K8 | Attenuators and bias switch cannot be read back; shared RF Out rails couple two channels | [S] schematics; [L] | **Yes** | Readback on every setting; one rail per channel |
| K9 | Long RF traces on the main board (the paper: "11-inch PCB traces") | [S] BOX Fig. 10 caption | **Yes** | Shorter routes or cable-to-card; quantify loss vs frequency |
| K10 | No timed user I/O beyond five trigger SMAs and one start input | [S] FW, SCH-MB | **Yes** | Part C10 |
| K11 | Clock tree fixed at 245.76 MHz reference into the tile PLLs; ratio 7:5 between readout and tProc clocks; phase resets need a 28-cycle grid | [L] B6, clock-plan.md, readout-limits.md | **Partly**: what clock frequencies the clock chips can deliver and route is hardware | Part C1 |

## Part B. What is public about the next QICK hardware

Searched on 2026-11-29: arXiv (QICK papers 2110.00557, 2311.17171, 2603.18977, 2610.03609), the
openquantumhardware GitHub organisation (repositories, issues and pull requests for "versal", "qick2",
"QICK II", "ZU67", "ZCU670", "RFSoC DFE", "next generation", "new board"), every upstream branch of
`openquantumhardware/qick` (`git grep` for `versal|zu6[0-9]dr|zcu670|qick ii|next gen|rfsoc dfe|white rabbit`:
no hits), Fermilab, DOE, Qblox and trade-press news, APS 2026 abstracts (web search only), AMD's Versal RF
pages. Not searched: GitHub Discussions, APS and IEEE QCE abstract databases systematically.

**Little is public. No public source describes the next QICK board: no device, converter count, clocking,
form factor or front end.** What exists:

1. **XCOM paper** (arXiv:2603.18977, Fermilab, March 2026), §VI: "In the near term, we will port and expand
   XCOM to the AMD Versal RF platform [13]" (ref. 13 is AMD's Versal RF Series page). Also: "The current
   hardware design is not final; a more compact implementation is feasible for larger systems" (about the
   XCOM link hardware).
2. **SDxCentral** (trade press, B. Baker, 28 Nov 2025, on the DOE-Fermilab-Qblox agreement): "Fermilab is
   planning a third generation of QICK based on upcoming Versal RFSoC FPGAs from AMD, a shift expected to
   support more advanced quantum error correction", and "Fermilab will continue leading R&D and developing
   the next generations of QICK hardware, while Qblox will manufacture, distribute and support the platform
   at scale". The official DOE and Fermilab releases of 18 Nov 2025 do not contain the Versal sentence;
   cite it as reported by SDxCentral.
3. **QICK box paper** (arXiv:2610.03609): describes only the ZCU216 box; no outlook to new hardware.
   **Upstream `hardware/README.md`**: "A ZCU216 frontend (the "QICK box") is under development."
4. **QICK1 paper** (arXiv:2110.00557): "In future RFSoC generations, faster DACs which entirely eliminate
   the use of IQ mixers may help to reduce phase noise" (that step was the move to the ZCU216).

**The vendor platform those statements point to** (AMD Versal RF Series page and product selection guide
XMP508 v1.5; no QICK link is stated by AMD): "14-bit RF-ADCs and RF-DACs, with calibration, that operate up
to an input and output frequency of 18 GHz. The RF-DAC samples up to 16 GSPS while the RF-ADC supports both
8 GSPS and 32 GSPS configurations", "integrated coarse and fine mixers and configurable
decimation/interpolation", and hard "4 GSPS FFT/iFFT, channelizers, a poly block, and an updated LDPC
decoder"; dual Cortex-A72 processing system.

| Device | ADCs (max GS/s) | DACs (max GS/s) | DSP58 | LUTs | PL memory (Mb) | AI Engine tiles |
|---|---|---|---|---|---|---|
| VR1602 | 16 (8) | 16 (16) | 2,256 | 551,040 | 156 | 126 |
| VR1652 | 4 (32) | 8 (16) | 2,256 | 551,040 | 156 | 126 |
| VR1902 | 16 (8) | 16 (16) | 3,976 | 1,130,880 | 189 | 120 |
| VR1952 | 8 (32) | 16 (16) | 3,976 | 1,130,880 | 189 | 120 |
| ZU49DR (today) | 16 (2.5) | 16 (9.85) | 4,272 (DSP48E2) | 425,280 | 60.5 (38 BRAM + 22.5 URAM) | - |

Sources: https://www.amd.com/en/products/adaptive-socs-and-fpgas/versal/rf-series.html; XMP508; UG1390 Table 1.

**Our inference, not a spec:** if the next QICK uses a Versal RF device, three hardware facts follow
regardless of the board design. (1) The fabric has fewer DSP slices than the ZU49DR (about half on the VR16x2
devices, slightly fewer on the VR19x2) while each DAC runs 1.6 times faster, so QICK-style fabric generators at full rate do not fit; generation will have to use
the converters' hard interpolation and mixers, or the hard channelizers, which changes how pulse frequency
and phase are set (Part C4, C5). (2) An 8 GS/s ADC puts 4-8 GHz readouts in its second Nyquist zone with zone
edges at both ends of that band; the input filtering requests (H4) become more, not less, important. (3) A
16 GS/s DAC with an 8 GS/s ADC is an integer ratio, so the DAC image of a readout tone folds onto the readout
frequency, as in our integer clock plan (A1, C3).

## Part C. What the lab's QICK II properties ask of the hardware

Each row: what the hardware must provide, whether the current box provides it, and the evidence. "Current"
means ZCU216 plus RF main board. The properties are those of `qick2-properties.md` (P*, R*) on
`lab/qick2-design`; the clock plan is `clock-plan.md` on `lab/clock-plan`.

### C1. Integer-ratio clocking and selectable sample rates (P9, P7, R1)

- **Needs:** a reference whose frequency can be chosen so that DAC, ADC, fabric and sequencer clocks are
  small integer multiples of one base clock; clock chips programmable from software; the choice between
  tile PLLs (from a reference) and an external sample clock; phase-aligned fabric clocks so that a trigger
  crossing from the sequencer clock to the readout clock is never ambiguous.
- **Current:** the CLK104's LMK04828 sends a 245.76 MHz reference to the tiles and the tile PLLs make the
  sample clocks; the LMX2594s are not used **[S LIB `qick.py:1270-1290`]**. The clock chips are programmed
  by the PS from register files (xrfclk), so other reference frequencies are possible in principle but only
  from a short list of shipped configurations (102.4, 204.8, 409.6, 491.52, 737.0 MHz per the library
  comment). The lab's plan family needs no new reference: only the tile PLL divider N changes
  **[S clock-plan.md]**. Cost today: changing N restarts tiles and stops fabric clocks; the tProc clock
  domain may not come back cleanly (B11).
- **Why it matters beyond phase resets [L readout-limits.md]:** the trigger crossing from the 430 MHz
  sequencer clock to the 307 MHz readout clock quantises the window start to a readout cycle and can jitter
  by one cycle at some clock phases. Integer, phase-aligned clocks from one source remove that.
- **Verdict:** possible on the current hardware with work; a new board should make the integer plan the
  default and document which reference and fabric clocks the clock tree can deliver.

### C2. Deterministic multi-board time alignment

- **Needs:** a shared reference and SYSREF (or equivalent) distributed with matched delay; MTS on every
  board; a deterministic message link with stated latency.
- **Current:** XCOM: an FMC daughter board with LVDS over RJ45 and an external fan-out hub; LMK04828 in
  nested zero-delay mode from a shared reference; MTS within each board; 20 ps skew measured between
  three boards; 186 ns per 32-bit word (62 ns possible) **[S XCOM]**. It works, but it is an add-on: a
  second card, cables of matched length, and a hub that supports five boards.
- **Verdict:** a new board should carry the reference, SYSREF and sync link on the board with
  connectors designed for it, and state the alignment and link latency as specifications.

### C3. Images and aliases under a DAC = 4 x ADC clock plan

- **Needs (per readout band):** in front of the ADC, rejection of the other Nyquist zones (fold-over of
  noise, K3) and of the DAC image fs_dac - f, which with DAC = 4 x ADC lands exactly on the readout's digital
  frequency (A1). For a 5-8.5 GHz readout at ADC 2.40 GS/s: about 28-40 dB extra attenuation at 1.1-4.6 GHz,
  and enough at the two alias partners 2 f_dig and fs - 2 f_dig away.
- **Current:** one ADMV8818 per channel; data points of about 10-20 dB per GHz near the corner (A1).
  Probably sufficient for the 1.1-3 GHz part of the DAC-image band, not for the 4-4.6 GHz part next to a
  5 GHz readout **[I]**.
- **Verdict:** ask for a fixed, steep filter slot per input (or a sub-band band-pass bank) in addition to
  the tunable filter; or an input down-converter that puts the band in the ADC's first zone; or an ADC fast
  enough that the readout band sits in one zone with guard bands.

### C4. Linear output down to one LSB (P19)

- **Needs:** a DAC mode without a mid-scale artefact; attenuation after the DAC in fine enough steps that
  pulses use the top 20-30 dB of the digital range; a DC-offset or common-mode headroom so a test with a
  small offset is possible.
- **Current:** RF Out has 2 x 31.75 dB in 0.25 dB after the DAC, good **[S]**; DC Out has none, so a small
  flux pulse must be a small digital amplitude, which is where the floor (K1) lives **[I]**. The DAC decoder
  mode ("maximum linearity" or "maximum SNR") is a run-time API setting and the output-current mode (20 mA,
  32 mA, VOP) a build-time, chip-wide one (A2); AMD says nothing about mid-scale behaviour, so which mode
  avoids the floor is an open measurement (D3, M1).
- **Verdict:** ask for analog attenuation (or a gain switch) on DC-coupled outputs too, and for the
  converter mode used to be documented with a small-signal linearity measurement.

### C5. Stated feedback latency (P8, R5)

- **Needs:** converter pipeline delays stated per mode, plus the fabric path.
- **Current:** fabric path from the end of a window to the tProc register about 70-90 ns, +-10 ns, with two
  asynchronous crossings **[L readout-limits.md, estimate]**. Converter delays: **AMD publishes no
  latency table** (PG269 v2.6, DS926 v1.14); the gearbox FIFO latency differs from tile to tile and from
  start-up to start-up unless MTS with a target latency is used (A2).
- **Total:** cannot be stated from documents. It is fabric (70-90 ns, estimated) plus ADC and DAC
  pipelines (unknown; must be measured, D3 M6-M7) plus cable and card delays (a few ns).
- **Verdict:** the converter part is fixed by the chip; the board's part is the clock plan (C1) and short
  analog paths (the RF In chain adds about 1-2 ns of group delay **[I]**).

### C6. Memory and host bandwidth for traces on all ADCs (R7-R10)

- **Needs [L readout-limits.md, estimate]:** one ADC channel at full readout rate (one complex sample per
  299.52 MHz clock, 16-bit I and Q) is 1.2 GB/s; sixteen channels 19 GB/s. A 4 GB PL DDR4 at roughly
  10-12 GB/s sustained can take about 8-10 channels continuously, 0.36 s each with ten tracing. Off the
  board, 1 GbE carries about 0.1 GB/s, a twelfth of one channel.
- **Current:** 1 GbE from the PS; one SFP/SFP+ cage on PL GTYs, unused by QICK; PL DDR4 (4 GB per
  interface) used today only by a one-channel DDR4 buffer (A4).
- **Verdict:** the host link is the binding limit. Ask for a 10/25 GbE (or PCIe) path from the PL to the
  host as a supported, documented port, and for PL memory sized and specified (width, speed) for
  trace capture.

### C7. Fast deterministic digital I/O (markers and triggers)

- **Needs:** for each experiment, typically: scope trigger, TWPA or JPA pump gating, switch drivers,
  triggers to external instruments, an external start and an external gate input: 8-16 outputs and 2-4
  inputs at the sequencer's time resolution (2-3 ns), 50 ohm drive, a defined idle level, optionally
  isolated.
- **Current:** five timed outputs and one start input on SMA (3.3 V, through jumper-set translators), plus
  software-only PMOD lines; 1.5 ns rise time **[S A3]**.
- **Verdict:** a new board should have 16 or more timed outputs (and several inputs) designed as
  first-class outputs, not spares.

### C8. Self-description (P3, P17, P18)

- **Needs:** per card an EEPROM with type, revision, serial number and calibration (gain vs frequency,
  filter state losses, attenuator errors); readable carrier revision; temperature and supply-current
  monitors on the carrier and each card.
- **Current:** 4-bit card type only; nothing else (A3).

### C9. Safe power-up and designed-in presence

- **Needs:** every output disabled and every bias held at its power-up value until software enables it,
  independent of the firmware; a presence pin per slot and for the carrier.
- **Current:** selection pull-downs only; control pins driven from bitstream load; bias outputs stepped by
  the library; presence inferred (K5, K7).

### C10. DC and flux outputs

- **Needs:** slow bias (20-bit, low noise, filtered, slow) and fast flux pulses (DC-coupled, about 1 GHz,
  linear at small amplitude) on the same line for flux-tunable devices, or a documented combiner; the count
  per qubit.
- **Current:** eight 20-bit bias outputs (7.8 nV/rtHz, 4 Hz knee) **[S BOX]**, and DC Out channels up to
  1.5-1.8 GHz; no on-board combination (A3). The bias DAC itself settles in 1 us; the board's output
  filter and the switch behaviour are not specified.
- **Verdict:** ask for a bias-plus-pulse output option (on-board summing or bias tee with stated
  bandwidth and noise), and for the bias outputs' settling time and filter to be specified.

### C11. Channel mix

- **Needs:** typical superconducting use is 2-3 outputs per qubit (drive, flux, readout drive shared) and
  one input per 4-8 qubits (frequency-multiplexed readout).
- **Current:** 16 outputs and 8 inputs per box, from 16 DACs and 16 ADCs: half the ADCs are unused
  (A0) **[S]**.
- **Verdict:** keep more outputs than inputs; ask whether the unused ADCs can serve loopback/self-test
  (C12) at no front-panel cost.

### C12. Service, debugging and self-calibration

- **Needs:** JTAG and UART reachable with the case closed; test points; a switchable internal loopback
  from each output (or a selected one) to an input with a known, calibrated attenuation, so gain, delay,
  filter loss and phase can be measured without a person and cables.
- **Current:** test points on the main board (TP1-27) **[S]**; no loopback path; the ZCU216's JTAG/UART
  comes over the ZCU216's USB port; whether the case exposes it is not stated in the paper.
- **Verdict:** loopback is the single most useful addition for calibration at scale; it is a board
  feature that cannot be added later.

### C13. Expansion ports

AMO and quantum-optics users attach hardware that QICK does not have: photon counters and time taggers,
cameras, DDS and slow DAC/ADC modules, shutters, sensors. The lab head's request is a few cheap front-panel
breakouts with low-level access to the FPGA. Below: what exists, what the FPGA can drive, and a proposal.

**Today's precedent [S].** The QICK box already drives its cards over SPI from the fabric: three AXI Quad
SPI cores (`filter_spi`, `bias_spi`, `attn_spi`) in the PL, written by software on the PS
(FW `qick_tprocv2_216_rfbv2_standard/bd_2023-1.tcl:270-321`). The bus lives in the fabric but its timing is
set by software, not by the sequencer. Bare-ZCU216 users have the board's two Pmod headers (3.3 V,
level-shifted to PL bank 88, UG1390 p.48) and the FMC+ connector, which is where XCOM's LVDS card sits.

**What the FPGA can drive [S AMD].** The pin types limit every option.
- Zynq UltraScale+ RFSoC (ZU49DR): HP banks 1.0-1.8 V with LVDS at 1.8 V VCCO, 1.6 Gb/s per pin in native
  mode; HD banks 1.2-3.3 V, LVDS_25 receive only at 250 Mb/s (DS889, DS926 Tables 1-2, DS925).
- Versal RF (VR1602): 448 X5IO pins at 1.0-1.2 V (of which roughly 200-300 are usable by the fabric,
  depending on package; the rest are memory-only); 22 HDIO pins at 1.8-3.3 V; **no XPIO** (DS950 v2.12 Tables 18, 19, 25). X5IO supports
  only LVDS at 1.2 V ("LVDS12"); HDIO receives LVDS_25 but transmits only pseudo-differential (AM010 Rev 1.7).
  On the Versal Prime family the X5IO PHY reaches 1.8 Gb/s per pin (DS956 v1.15, Tables 4-5); no Versal RF
  AC data sheet is public.
- **[I]** On a Versal RF board every port in the table below needs a buffer or level translator on each
  line: LVDS re-drivers for LVDS ports, translators for 3.3 V logic. That is a few cents to a dollar per
  line and must be on the board from the start.

**The standards compared** (sources: SparkFun and Adafruit pages; Digilent Pmod Interface Specification
2011; SYZYGY Specification v1.1.1 and licence; VITA 57.1/57.4 summaries; Sinara EEM wiki and M-Labs
pages; ARTIQ `gateware/eem.py` and RTIO manual; CoaXPress, Camera Link, Samtec FireFly pages; SFF-8611.
Facts below are from these unless marked [I].)

| Option | Pins to the FPGA | Speed | Deterministic timing | Power per port | ID | Size | Ecosystem |
|---|---|---|---|---|---|---|---|
| Qwiic / STEMMA QT | 4 (GND, 3.3 V, SDA, SCL) on JST SH 1.0 mm | I2C (standard 100-400 kHz [I]) | no | about 0.2 A | I2C address only | tiny | very large: sensors, displays, small DAC/ADC |
| Pmod | 4 or 8 I/O on a 6/12-pin 0.1" header, 3.3 V | "not intended for high frequency"; tens of MHz | only at low rate | about 0.1 A | none | 15 x 8 mm | large (Digilent and others); SPI, I2C, UART, GPIO types |
| SYZYGY Standard | 28 single-ended, 16 of them as 8 pairs, plus clock pairs; 40-pin Samtec QSE | spec allows Gb/s-class; cable derated | yes (clock pairs) | 5 V, 3.3 V, VIO, 2 A each | MCU on the pod, SmartVIO negotiates VIO (1.2-3.3 V) | 45 mm pod | small; licence free but no derivatives |
| SYZYGY TXR-2/4 | 4 or 8 transceiver pairs plus refclk | 19 Gb/s over 10" cable | depends on protocol | as above | as above | 50 mm | few modules |
| FMC / FMC+ | LPC 34 pairs, HPC 80 pairs, up to 10 (FMC) or 24-32 (FMC+) transceivers | 1+ Gb/s per pair, 10-28 Gb/s per lane | yes | 3.3 V 3 A, 12 V 1 A, VADJ | I2C FRU EEPROM | 69 x 76 mm mezzanine, **not a cable port** | largest; a mezzanine inside the case |
| Sinara EEM | 8 LVDS pairs plus I2C on a 2x15 0.1" IDC ribbon | ARTIQ uses 1 Gb/s per pair (8x serdes at 125 MHz); maximum not specified | yes: ARTIQ timestamps TTL inputs and edges with 1 ns resolution | 12 V 2 A, 3.3 V 20 mA (management) | I2C EEPROM on every module | 2x15 header; ribbon | about 30 open modules (below) |
| SFP+/SFP28/QSFP, FireFly | 1-4 transceiver lanes per cage | 10-28 Gb/s per lane | fixed latency possible with care | module | module EEPROM | one cage | 10GigE Vision cameras, instruments, White Rabbit |
| CoaXPress | 1-4 coax per camera | 6.25 (CXP-6) or 12.5 Gb/s (CXP-12) per coax | trigger uplink 41.6 Mb/s | up to 13 W over coax | protocol | Micro-BNC | many scientific cameras; needs transceivers and a CXP core |
| SMA/BNC TTL with drivers | 1 per connector | 150 MHz toggle (Sinara DIO_BNC) | yes | - | none | 1 SMA each | universal |

**Sinara/ARTIQ in more detail [S].** The EEM is a 30-pin (2 x 15) IDC connector carrying 8 bidirectional
LVDS pairs, a 3.3 V I2C bus with an EEPROM on every module, +12 V at up to 2 A and 3.3 V for management.
Open-hardware modules (CERN-OHL v1.2; sold by M-Labs and Creotech, developed with QUARTIQ and others):
DIO on BNC, SMA, MCX and RJ45 (TTL and LVDS, isolated banks), Banker (128 TTL), Urukul (AD9910/AD9912
DDS), Zotino (32 x 16-bit DAC), Fastino (32 x 16-bit, 2 MS/s per channel), Shuttler (16 x 14-bit, 125 MS/s),
Sampler (8 x 16-bit ADC), Grabber (Camera Link frame grabber), Mirny (PLL synthesizer to above 4 GHz;
13 GHz with the Almazny mezzanine), Phaser (4 x 1.25 GS/s), Clocker, Stabilizer/Pounder, Thermostat,
Zapper, HV amplifier. The carriers are Kasli (Artix-7, up to 12 EEMs) and Kasli-SoC (Zynq-7000). ARTIQ's
gateware for these modules is LGPLv3+, written in Migen and tied to ARTIQ's RTIO system and to 7-series
SERDES primitives, so it can be reused under that licence but would have to be ported, not dropped in
**[S licences; I on effort]**.

**What it takes to host EEMs on a QICK board [I].** LVDS re-drivers per pair (the Versal RF device only
does 1.2 V LVDS natively; whether that interoperates with LVDS_25 modules is not established), the 12 V
supply switched and current-limited per port, the I2C bus per port through a switch or multiplexer, a shared
reference clock to the modules that need one (Urukul, Mirny take a clock over SMA or Clocker), and ESD
protection. Isolation is on the modules' side (DIO banks), not the carrier's. Gateware: a QICK-side EEM
"player" (outputs on the schedule) and "tagger" (input timestamps as results) is a few hundred lines per
module type; the SPI-based modules (Zotino, Urukul, Mirny) need SPI masters that the sequencer can time.

**Proposal.** Two tiers, both routed now.

1. **Fast timed ports: four Sinara-EEM-compatible ports** (8 LVDS pairs each, I2C, switched 12 V), on a
   dedicated front-panel "digital/expansion" card, next to the trigger and clock connectors, not on a
   rear panel. Every pair
   goes to a fabric pin that can use the I/O serdes, at least two pairs per port to clock-capable inputs;
   each port gets the system reference clock and a sync pulse so that timestamps on different ports and
   boards share one time base. Uses: fast markers and triggers (each pair as a TTL channel through a DIO
   module), time tagging of photon-counter pulses with sub-nanosecond bins (1.6-1.8 Gb/s serdes gives about
   0.6 ns; finer needs a TDC in fabric or on the module), camera triggering and Camera Link capture through
   Grabber, external DDS/DAC/ADC modules (Urukul, Zotino, Fastino, Sampler, Mirny). Choosing the EEM
   connector buys an existing catalogue of about 30 open modules instead of a new standard.
2. **Slow ports: one Qwiic/STEMMA QT I2C connector plus one 12-pin Pmod-style header with SPI (Pmod
   SPI pinout: CS, MOSI, MISO, SCK), two GPIO and an interrupt line, at 3.3 V,** per board, on the
   front panel, with switched, current-limited 3.3 V power and ESD protection. The lab head asks for this tier in
   its own right, not only as a fallback. **Both buses should be owned by
   the fabric**, so the sequencer can time a transaction (set an external attenuator or switch between
   shots, read a sensor at a known point), with a firmware bridge that also exposes them to Linux as a
   standard I2C and SPI controller, so existing drivers work for configuration. Uses: temperature and
   humidity sensors, small attenuator and switch boards, slow DAC/ADC breakouts for bias and monitoring,
   step-attenuator and filter boards like today's RF cards, displays, EEPROMs.
3. **One spare transceiver cage** (SFP28 or QSFP28) beyond the host link, for a 10GigE Vision camera, a
   White Rabbit node or an instrument link (CoaXPress needs its own connector and a core; ask).

**Must be routed now, because it cannot be added later.** Differential pairs to serdes-capable,
clock-capable pins; a reference clock and a sync pulse per fast port; I2C per port for module EEPROMs;
switched and monitored power per port; ESD protection; a defined safe state (outputs high-impedance until
software enables a port).

**How it fits the lab's design.** Each fast port appears to the sequencer as additional player channels
(digital outputs and SPI writes on the schedule, P1, P4) and readout channels (input time tags and counts
as results, R1, R6). The port's module EEPROM feeds the board description (P3, P17), so a program asks
for "a DIO output" or "a Urukul channel", not a pin number.

## Part D. Requests, questions and measurements

### D1. Hardware requests

"Must": we would object to a design without it. "Should": strongly wanted. "Nice": useful. **Cheap now,
impossible later** marks items that are connectors, routing, slot definitions or parts on the board, which
firmware cannot add after the fact.

| # | Priority | Request (one sentence) | Reason | Evidence |
|---|---|---|---|---|
| H1 | Must; cheap now, impossible later | A switchable internal loopback from every output card (or a selectable output) to an input, with a known, calibrated attenuation. | Absolute gain, delay, filter loss and phase can then be calibrated by software at scale, and faults found without a person and cables. | The lab cannot explain a 14-29 dB gap between measured and budgeted RF In gain without such a reference (K2); half the ADCs are unused in a box (C11). |
| H2 | Must; cheap now, impossible later | Per card and on the carrier: an EEPROM with type, revision, serial number and calibration data, and a presence pin per slot. | Software must know exactly what is installed and how it is calibrated; reproducibility across boxes depends on it. | Today 4 ID bits; an empty slot reads like a DC In card; box presence is inferred from alarm lines (K5, A3). |
| H3 | Must; cheap now, impossible later | A hardware-defined safe state: at power-up and during bitstream loads no output drives, amplifiers are off and every bias output holds its value or is disconnected, until software enables it. | Devices at millikelvin must not see transients from a reboot, an image load or a crashed server. | Stock image drives all control pins from load (B8); library steps all bias outputs to 0 V at every start; an RF In amplifier stays on across loads and overdrives the ADC at DSA 0 (K7); the DAC11001A powers up at zero scale, which with the +-10 V range is the -10 V end, so the output switch's power-up state is all that protects a device [S data sheet; I]. |
| H4 | Must; cheap now, impossible later | Readout inputs with steep, specified rejection of the other Nyquist zones and of the DAC image band (a fixed band-pass slot or bank per input in addition to the tunable filter), with the rejection stated in dB at given offsets. | Folded noise from other zones sets the readout noise unless the filter sits within about 0.4 GHz of the band; an integer clock plan puts the DAC image exactly on the readout frequency. | +8.4 dB tone-to-noise from moving the high-pass (lab), 7.6 dB rms noise reduction (paper), 8.6 dB rejection only at 630 MHz below the corner (K3, A1, C3). |
| H5 | Must | A host data path of at least 10 GbE (preferably 25 GbE or PCIe) from the PL, documented and supported, and PL memory sized and specified for trace capture on all inputs. | Traces (oscilloscope mode, R7-R10) and fast streaming are limited by the 1 GbE link to a twelfth of one channel. | readout-limits.md: 1.2 GB/s per channel, 19 GB/s for sixteen, 0.1 GB/s over 1 GbE (C6). |
| H6 | Must; cheap now, impossible later | At least 16 timed digital outputs and 4 timed inputs at the sequencer's resolution, 50 ohm capable, with a defined idle level and stated skew to the RF outputs. | Every setup needs scope triggers, pump gating, switch drivers and external-instrument triggers; today they are taken from "spare" pins. | Five timed outputs and one start input on the box, set by jumpers (A3, C7). |
| H7 | Must; cheap now, impossible later | Four fast expansion ports compatible with the Sinara EEM (8 LVDS pairs, I2C with EEPROM, switched 12 V per port) on a front-panel card, each pair on a serdes- and clock-capable pin, with the system reference and a sync pulse per port. | Gives AMO users markers, sub-ns time tagging, camera trigger and capture, and external DDS/DAC/ADC modules from an existing catalogue of about 30 open modules, all on the sequencer's time base. | C13; today only five timed lines (A3) and the Pmod/FMC on a bare board. |
| H8 | Should (firm); cheap now | A slow port per board: Qwiic/STEMMA QT I2C plus a Pmod-style SPI header with two GPIO and an interrupt, 3.3 V, switched current-limited power, ESD protection, owned by the fabric and bridged to Linux. | Sensors, small switch and attenuator boards, slow bias and monitor DAC/ADCs, displays, EEPROMs; the sequencer can time a transaction. | C13; the box already drives its cards over fabric SPI; bare-board users rely on the ZCU216 Pmods. |
| H9 | Must; cheap now, impossible later | A clock tree whose reference and converter sample rates are selectable from software in integer ratios to the fabric and sequencer clocks, with SYSREF and reference distribution for several boards designed in, and its jitter specified. | Deterministic phase, trigger timing and spur placement all follow from the clock plan; multi-board alignment should not need an add-on card and a hub. | B6 (28-cycle phase-reset grid), readout trigger-crossing jitter (C1), clock-plan.md coverage results, XCOM's FMC card and hub (C2). |
| H10 | Should; cheap now | Temperature and supply-current monitors on every card and on the carrier, readable from software (I2C), and the fan/temperature alarms routed to the FPGA in every image. | A failed amplifier, a shorted rail or a hot card is invisible today. | No monitors on the RF board; alarms read only by the lab image (K6). |
| H11 | Should; cheap now | Readback of every setting (attenuators included) and one switchable rail per channel. | Software must be able to verify state after a load or a fault; shared rails couple channels. | PE43705 write-only; RF Out channels 0/2 and 1/3 share a rail (K8). |
| H12 | Should | Analog attenuation (or switchable gain) after the DAC on DC-coupled outputs, and a documented, characterised DAC decoder mode with a small-signal linearity measurement. | Small digital amplitudes show a floor today; pulses should use the top of the digital range. | K1 (about -53 dBFS floor), C4. |
| H13 | Should | An output that combines slow 20-bit bias and fast flux pulses (on-board summing or bias tee), with bandwidth, noise and settling specified. | Flux-tunable devices need both on one line; external combiners add noise and drift. | A3, C10. |
| H14 | Should | A published level plan per card (gain, noise figure, P1dB vs frequency, trace loss) and short converter-to-card RF routes. | Users set attenuations and filters from it; long traces cost gain at 7-9 GHz. | Paper's "11-inch PCB traces"; 37 dB maximum gain at 9 GHz (K2, K9). |
| H15 | Should | Stated end-to-end feedback latency per path (converter pipeline plus fabric), measured. | Feedback programs are designed against it (P8). | No latency table in PG269/DS926; fabric part 70-90 ns estimated (C5). |
| H16 | Should | DC-coupled inputs that are actually DC coupled (or the coupling stated), with offset trim. | Detector and baseband uses need DC. | DC In card has a 1.0 uF series capacitor (A1). |
| H17 | Nice | JTAG, UART and a reset reachable from outside the closed case; test points for every rail. | Service without opening the box. | A3, C12. |
| H18 | Nice | A per-input option of an analog down-converter for readouts above about 6 GHz. | Puts the readout in the ADC's first zone and removes the folding problem at its root. | K3; the ZCU111 board had mixers (GEN4). |

### D2. Questions for the hardware designers

1. What is the planned platform (device, converter rates, count) and which converter datapath features
   (hard interpolation, mixers, decoder modes) will the firmware rely on?
2. What filtering is planned in front of each input and after each output, and with what rejection at the
   alias and image frequencies of the planned sample rates?
3. Is the DC In card's 1.0 uF input capacitor intended? What is the DC Out card's output DC offset and its
   dependence on the DAC output-current mode? What is on the balun cards?
4. Where does the RF In gain budget lose 14-29 dB relative to data sheets, and how was the paper's input
   level referenced (B13)?
5. What are the ADMV8818 states' insertion losses and skirts as measured on the cards? Is there a per-card
   table?
6. What is the power-up state of the bias outputs (DG469 switch with the FPGA pin undriven, DAC11001A at
   zero scale), and of the amplifier rails?
7. What are the measured DAC and ADC pipeline latencies in QICK's modes (with and without MTS), and is MTS
   with a target latency used?
8. How will multiple boards share reference and SYSREF in the next hardware (XCOM successor), and what
   alignment and link latency are specified?
9. How many timed digital I/O, at what levels and speed, and are any isolated or differential?
10. Is there any plan for card EEPROMs, monitors, loopback paths and presence detection?
11. Which host links will be supported by the firmware and software (10/25/100 GbE, PCIe), and from the
    PL or the PS?
12. What is the thermal design (airflow, temperatures of the RFSoC and cards in a closed case), and is
    there a temperature reading per card?
13. Are expansion ports planned (a fast timed LVDS port such as the Sinara EEM; a slow I2C/SPI port),
    and on which FPGA banks, with which buffers?

### D3. Measurements on the current hardware the lab could make in a day

| # | What | Instrument and ports | Strengthens |
|---|---|---|---|
| M1 | Output level vs gain register from 1 to 32767 at a fixed frequency, both DAC decoder modes (needs two builds or a run-time call), and with a small DC offset | Spectrum analyser on an RF Out SMA (generator 0), 1 MHz RBW | H12, K1 |
| M2 | DAC image level and RF Out filter rejection: tones at 5, 6, 7 GHz, filter bypass vs low-pass vs band-pass, 1-12 GHz span | Spectrum analyser on RF Out | H4, C3 |
| M3 | RF In filter skirt in situ: swept CW into RF In, read power from the ADC for each HPF state near a 6-7 GHz readout | Signal generator into RF In; the board itself | H4 |
| M4 | Absolute loopback gain: RF Out -> calibrated attenuator -> RF In; levels checked with a power meter at both SMAs | Power meter, calibrated attenuator, two SMAs | H1, H14, K2 |
| M5 | Bias output during power-on, bitstream load and server start | Oscilloscope, DC coupled, 1 Mohm, on a bias SMA (output 0) | H3 |
| M6 | Total feedback latency: readout then conditional pulse; time from the end of the readout pulse at the RF In SMA to the conditional pulse at the RF Out SMA | Oscilloscope (>= 4 GHz) or sampling scope on RF Out and the readout line, triggered from SPARE0 | H15, C5 |
| M7 | Converter latency: trigger on SPARE0 and a pulse on RF Out at the same scheduled time | Oscilloscope on SPARE0 SMA and RF Out SMA | H15 |
| M8 | Trigger output rise time, jitter and skew against RF | Oscilloscope on SPARE0-4 | H6 |
| M9 | Noise folding: RF In terminated in 50 ohm, PSD of the decimated readout for HPF corners stepping toward the band | 50 ohm load on RF In; the board | H4 |
| M10 | Phase noise of a 7 GHz tone from the tile PLL clock | Phase-noise or spectrum analyser on RF Out | H9 |
| M11 | DC In low-frequency response 10 Hz-10 MHz | Function generator into DC In; the board | H16 |
| M12 | DC Out offset and drift at DAC code 0 | Voltmeter on a DC Out SMA | H12, D2.3 |
