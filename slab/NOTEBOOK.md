# Notebook

Running log for the lab fork. Newest entry first. Record dead ends as well as
results, and say where each number came from.

## 2026-11-28: library matched to the lab RF-board image (branch `lab/box-detect`, with `lab/box-firmware` merged in)

`lab/box-firmware` (builds `slab_tprocv2_216rfb_2026-11-28_standard` / `_compact`) is merged into `lab/box-detect`,
and the detection defaults now name the blocks that image has, instead of placeholders: gate and presence are both
`rfb_gate_gpio` (channel 1: enable, presence bypass; channel 2: present, FANFAILn, OVERTEMPn, outputs enabled) and
the build UID is `fw_uid_gpio`; the manifest's `uid` field identifies a build.
- New options: `probe` (also `rfbox=True`): slot probe through the bypass when the presence lines say no box;
  `bare_outputs`: leave the gate open with the bypass on a bare board, for the tProc triggers on SPARE0-4.
- The description warns when a box's fan or temperature alarm line is low, and says if the firmware reports the
  outputs disabled after the library opened the gate.
- The fake models the gate's logic (enable AND (present OR bypass)). 265 lab tests pass. Nothing run on a board:
  the presence pins (AT10, AR10) were matched to the schematic by name only, so the first box test should compare
  the default against `rfbox={'probe': True}`.

## 2026-11-28: QICK box detection, one class for both boxes and eval boards (branch `lab/box-detect`)

Dave's decision: one ZCU216 firmware (the QICK-box, RF board v2 variant) on boxes and bare eval boards, and one
library class that detects the box and its cards. Design, evidence and a board checklist:
[notes/box-detection.md](notes/box-detection.md). Not run on a board; 52 off-board tests in
`slab/tests/test_box_detect.py` against a new bus-level fake (`FakeRfBoardHW`), with the library's own card and
chip drivers running over it under a pynq stand-in.

- Entry point: `QickSoc.__new__` returns `qick.qickbox.QickBoxSoc` when the `.hwh` has the RF-board control IPs,
  so users keep writing `QickSoc(...)`. In a box it is a full `RFQickSoc216V1` (plus rfbox's Pyro methods); without
  one it behaves as `QickSoc`.
- Presence test: the library reads one register (`GPIO >> 4`) and takes 0, which a floating line low also gives,
  for a DC In card. The probe here reads nine MCP23S08 registers with dummy bytes 0x00 and 0xFF, requires the
  datasheet reset pattern (IPOL, GPINTEN, INTCON 0; ID pins inputs; unimplemented IOCON bits 0), then confirms
  with a DEFVAL write-then-read (no external effect while GPINTEN = 0) and restores it. No write to an expander
  output, attenuator, bias DAC or bias switch happens before that; the tests check the order on the bus log.
- Firmware gate (requested by Dave during the work; the firmware side is a parallel task): presence input read
  first with the gate closed and trusted alone; else open the gate, probe, close again without a box; stock images
  without a gate fall back to the probe. Names are placeholders, configurable.
- Eval-board pins: the rfbv2 image drives all of its ADCIO/DACIO outputs from bitstream load (no tristate, a
  2 MHz clock always running), so the probe only toggles lines already driven. UG1390 puts these pins on header
  strips of the XM650/XM655 cards; what else connects to them was not established (pin figure not readable).
- Found: `RFQickSoc216V1` links a readout on ADC tile 0 to the wrong card and fails on tile 3; QickBoxSoc links
  them to no card.
- Also: `soc['fw_identity']` on every QickSoc (optional `fw_id_gpio` word, lab build by manifest hash or ID).
## 2026-12-11: weighted-buffer default weights in release 0.2.450.2 (branch `lab/release-0.2.450.2`)

Board check of the release on r31: a resonator sweep came back scrambled; the
same library on the stock image was normal, and the earlier lab images showed
the same thing, so it is the weighted buffers, not the tProc. The release had
upstream's default weights and no correction (the lab's fix, 2d4abdcb9, was on
the `lab/dac-zero-crossing` line and was left out of the release). Upstream's
default multiplies by -j/2 and the floor adds about -1/2 on I and Q per sample;
with signals of a few LSB per sample that offset is comparable to the signal,
so the magnitude depends on the signal's phase, which changes with frequency
and between loads. The memory word format of the weighted buffer is the same
as the plain buffer's (32-bit I and Q sums); nothing is misread. The "averaged"
result of the other lab library is not a separate hardware average: the
library computes it from the same per-shot words as `get_raw()`, with the
correction `(y + 0.5)/0.5` applied; applying that correction to the release's
words gives the same sweep shape.

That correction is itself not exact: the weight 32766 is a hair under one half,
so `floor(x*32766/65536)` is `x/2 - 1` for positive even `x` and `x/2` for
negative even `x`, an offset that depends on the sign of each sample (bit
model: errors up to about 0.5 LSB, 0.26 at zero mean with 1.5 LSB noise).
Release default now `(0, -32768)`: `floor(-x/2)`, mean offset exactly 1/4 when
the noise is about 1 LSB rms or more, corrected as `(y + 0.25)/(-0.5)`.
Decimated data go through the same multiplier and are corrected the same way.
Offline end-to-end test against the bit model (`test_weighted_readout_e2e.py`).
Not yet run on a board.

## 2026-12-11: release 0.2.450.2 prepared (branch `lab/release-0.2.450.2`, not tagged)

Library for the `standard-r31` image: `main` + `lab/box-firmware` (10df6e64) +
`feat/lib-fixes-combined` (ba32a4c7). Conflicts only in this file and
`CHANGES.md` (both sides kept). The reset-before-arm change was identical on
both sides. Missing after the merges: nothing opened the RF-board output gate
(the code was only on the `lab/dac-zero-crossing` lineage, bundled with the
weighted-default change); ported the gate part alone to `rfboard.py`, with an
off-board test.

Checked offline: r31 `.hwh` has `qick_processor_0` COREREVISION 31,
`TIME_SYNC_PERIOD` 28, `FIFO_GUARD` 8, `LATE_FLAG` 1, `PMEM_AW` 13, and
`rfb_gate_gpio` (dual axi_gpio, 2 outputs, 4 status inputs); the tProc
driver's `_init_config` on those parameters gives `time_sync_period` 28,
`queue_flags` and `late_flags` true, and a config built with them compiles
programs and refuses an off-grid phase reset. A stock rev-27 RF-board
config, the testbench config and a rev-21 copy construct and compile with
all three features off. The bit and hwh sha256s match the manifest.

Late flag in xsim of the lab tProc (r31 sources, `slab/sim/fifo_overflow`
bench with a `final_delay` setting; one readout config, pulse and trigger
per shot, 40 shots): `final_delay` 0 and 0.05 us set the trigger and wave
late flags (register 9 = 0x00c42809), 0.2 us and above clean. So on r31 a
short `final_delay` that used to play the next shot's first entries late
without notice now raises `RuntimeError` every round. Stated in the release
notes. Not run on a board.

## 2026-11-30: image 2026-11-30_standard-sgb: the candidate-B generator meets timing (branch `lab/box-firmware`)

One full build of `make_bd.py --variant standard --sg-b` at commit `a1efa428` (the merge
of the generator fix below), same recipe as `2026-11-29_standard-r31`, no polish passes.
Measured from the routed checkpoint: WNS +0.003 ns, WHS +0.010 ns, 0 failing endpoints.
Per clock (WNS / WHS, ns): RFDAC0 +0.003 / +0.011 (r31 +0.003 / +0.007), RFDAC2 +0.031 /
+0.011, RFADC2 +0.067 / +0.010, core clock +0.178 / +0.027, PL0 +0.894 / +0.011.
Utilization against r31: LUT 161417 (+1551), FF 274674 (+2770), block RAM 949.5 tiles
(−87), URAM 9 (+8), DSP 2218 (−32). Against the failed 2026-11-29_standard-sgb: block RAM
−63 tiles, URAM +8, LUT −388. UID `0x3C0EDC33`, written to USR_ACCESS in the bitstream
(checked). Bit sha256 in the manifest. Not run on a board. The generator's latency is 2
clocks longer than in the 2026-11-29 image; the driver reads it as `latency_vs_v6` 2.
Post-place it was −0.435 ns; post-place phys_opt brought it to +0.001 and the router
held it.

## 2026-11-29: axis_sg_b_v1 in-design timing fix (branch `lab/qick2-generator`)

The first full image with the block (`lab/box-firmware`, `2026-11-29_standard-sgb`) missed
the generator clock by 0.165 ns over 1198 endpoints. From its routed checkpoint: 509 in
the block (rounding-constant LUT into a DSP C port 224, sine-table RAM address 89, RAM
outputs 37, lane adds 104, output mux 23), 662 in the stock v6 generators 1-3 on the same
clock (their known near-critical paths with longer routes: victims), 27 elsewhere. The
block used 72 block-RAM tiles because the drop-in kept v6's envelope memory (64 RAMB36);
the URAM envelope existed only in the feasibility top `cand_gen.sv`.

Changed: envelope in UltraRAM (8 URAM, PS writes through an async FIFO), carrier-table
address and output registers (+2 clocks), registered DSP constant, fold registers kept,
rotate amounts per lane (SR). Bit-exact in all six configurations (`check_rtl.py`); drop-in
against v6: +2 clocks, 169 pulse words within 2 LSB16. Out of context, the drop-in itself:
8175 LUT, 11443 FF, 9 tiles (18 RAMB18), 8 URAM, 51 DSP, WNS +0.117 ns, WHS +0.039.
`run_compare.py` lost `--override_timeunit` (it froze the XPM FIFO model in reset).
Details: notes/qick2-generator.md §10. Also carried over from `lab/box-firmware`: the
`proj.tcl` top fix and `OUT_TIME 1` in `add_sg_b`.
## 2026-11-29: revision 31 images (held-push fix + late-dispatch flags) (branch `lab/box-firmware`)

Commit c9b24e08, tProc coreRevision 31 (LATE_FLAG 1, FIFO_GUARD 8, checked in
the .hwh), PMOD0 triggers, same recipe, no polish:
- `2026-11-29_standard-r31` (UID 0x22DB0931): WNS +0.003, WHS +0.007 (routed
  +0.003). LUT 159866, FF 271904, Block RAM 1036.5, DSP 2250. bit sha256
  `d24e985c...`.
- `2026-11-29_standard-intclk-r31` (UID 0x81B0CE30): WNS +0.011, WHS +0.009.
  Per clock: DAC0 599.04 +0.011, ADC2 +0.072, DAC2 +0.214, tProc time
  449.28 +0.025, core +0.550. LUT 161024. bit sha256 `40937d31...`.

Cost of the late-dispatch flags, measured on the routed designs (revision 30
image of the same variant against revision 31; `report_utilization -cells
qick_processor_0`, and the worst setup path ending in a `DISPATCHER`
register per clock):

| | tProc LUT r30 / r31 | tProc FF r30 / r31 | dispatcher worst, time clock, r30 / r31 |
|---|---|---|---|
| standard (time clock DAC2 430.08) | 12370 / 13818 (+1448) | 11651 / 11869 | +0.082 / +0.007 ns |
| intclk (time clock 449.28) | 12868 / 14337 (+1469) | 12138 / 13464 | +0.049 / +0.025 ns |

The out-of-context estimate was +0.237 ns at 449 MHz and about 1600 LUTs:
the LUT figure holds; in the full design the slack is a tenth of it. In
both r31 images the worst dispatcher path is the new per-port compare
(`time_abs_m1_r` -> `TRIG_PORT[n].trig_t_eq_r`); in r30 it was
`time_en_r` -> a wave FIFO (intclk) and `QPROC_CTRL/time_st` -> `m_axis_tvalid_r`
(standard). Both met, with little margin. Not run on a board.

## 2026-11-29: candidate-B generator in a full image: two fixes to the `sg_b` option (branch `lab/box-firmware`)

`lab/qick2-generator` (c6c10fe1) merged; `make_bd.py` without `--sg-b` gives
byte-identical standard, compact and standard-intclk block designs. The
option had only been built out of context. In the full project it failed
twice, both times without a wrong bitstream:
1. Synthesis ran with `-top axis_sg_b_v1`: the module-reference sources sit
   in `sources_1` before the block design exists, and automatic top
   selection picked the generator. Implementation then stopped in IO
   placement (526 ports for 408 pins). `proj.tcl` now names `d_1_wrapper`
   as top (no effect on the other variants: their top was already the
   wrapper).
2. `qick_processor_0/t_time_abs_o` exists on the IP only with `OUT_TIME = 1`
   (or DEBUG > 2); the RTL drives it regardless. Without it the net had no
   source, the block design grounded the generator's `t_time_abs`
   (BD 41-759) and opt_design stopped on Opt 31-67 (a `tz_prev` LUT in
   `sg_b_top` with an unconnected input). `add_sg_b` now sets
   `CONFIG.OUT_TIME {1}`. A full build had to be run to find either.

The image (commit f2c4991b, UID 0xDDD62A3B, `standard-sgb`: the revision 31
standard image with `axis_sg_b_v1` on generator 0) does not meet timing:

| Clock | without (`2026-11-29_standard-r31`) | with sg_b, routed |
|---|---|---|
| RFDAC0 (full-speed generators) | met (+3 ps on the earlier standard builds) | -0.165 ns, 1198 failing endpoints, TNS -75.9 |
| RFDAC2 | met | -0.055 ns, 12 endpoints |
| RFADC2 | met | +0.052 |
| others | met | met |

Post-place estimate -0.695 (RFADC2, readout input from the RF data
converter: congestion), post-place phys_opt -0.199, routed -0.172,
post-route phys_opt -0.165; WHS +0.006. The failing DAC0 paths are inside
the new block (lane-to-lane: `G_lane[10].th_reg` -> `G_lane[10].ib_reg`
RAM address; at placement `G_lane[9].ib_reg` RAM output -> `G_lane[12]`
SRL, no logic, 1.3 ns of route) and also in the stock `axis_signal_gen_v6_3`
on the same clock, so the whole DAC0 region is crowded. Alone (out of
context) the block closed at +169 ps; in a design at 94 % Block RAM its RAMs
land away from the logic that reads them.

Resources, whole routed design (with / without): LUT 161805 / 159866 (+1939),
FF 272180 / 271904 (+276), Block RAM 1012.5 / 1036.5 tiles (-24), DSP 2218 /
2250 (-32). Per block: `axis_sg_b_v1_0` LUT 7967, FF 10508, 72 Block RAM
tiles, 51 DSP against `axis_signal_gen_v6_0` LUT 6428, FF 10874, 96 tiles,
83 DSP.

One polish round (`polish.tcl`: post-place re-place, phys_opt, re-route) was
stopped during its re-route at -0.26: with about 1200 failing endpoints in one
region, further rounds of the same kind are unlikely to close. Kept as a
record image, `2026-11-29_standard-sgb` (bit sha256 in the manifest), marked
timing not met (1203 failing setup endpoints): not for use on a board. Closing it needs the block itself
changed (registered RAM outputs, or pblocks keeping each lane's RAMs with
its logic), or Block RAM freed elsewhere.

## 2026-11-29: standard image with the held-push fix, revision 30 (branch `lab/box-firmware`)

Started before the late-flag merge and delivered as is (commit 2a51eb7e,
UID 0x3A82C78D, `2026-11-29_standard-r30`): routed WNS -0.006, post-route
phys_opt 0.000 (TNS 0, no failing endpoint), WHS +0.010. LUT 158137, FF
272374, Block RAM 1036.5, DSP 2250. bit sha256 `e14c2665...`. Met with no
margin; superseded by the revision 31 image. Not run on a board.

## 2026-11-29: tProc triggers on PMOD0; 2026-11-28b images (branch `lab/box-firmware`)

tProc trigger outputs 0-4 now also reach PMOD0 pins 0-4, OR-ed with the
`pmod_led_gpio` bits already on those pins and not behind `rfb_gate` (the
PMOD header is on the ZCU216). The OR is module `hdl/pmod_trig.v`
(combinational, one gate per pin).

| PMOD0 pin | Package pin | xdc name | Drives |
|---|---|---|---|
| 0 | G15 | PMOD_LED1 | gpio bit 1 OR trig 0 |
| 1 | G16 | PMOD_LED3 | gpio bit 3 OR trig 1 |
| 2 | H14 | PMOD_LED5 | gpio bit 5 OR trig 2 |
| 3 | H15 | PMOD_LED7 | gpio bit 7 OR trig 3 |
| 4 | G13 | PMOD_LED0 | gpio bit 0 OR trig 4 |
| 5-7 | | PMOD_LED2/4/6 | gpio only |

A start input on PMOD1_0 was not done: its pin L17 is already an output
(`pmod_bits_gpio` dout1), so it would mean taking a GPIO bit away and adding
an input path into the tProc start.

Builds (commit d577ca70, coreRevision 29, same recipe, no polish, no CASC-31):
- `2026-11-28b_standard` (UID 0x275C051E): WNS +0.007, WHS +0.010 after
  post-route phys_opt (routed -0.013). LUT 158655, FF 272113, Block RAM
  1036.5 (95.97 %), DSP 2250. bit sha256 `534c3490...`.
- `2026-11-28b_compact` (UID 0x166A882B): WNS +0.012, WHS +0.010. The first
  implementation segfaulted; resumed from the synthesised design. LUT
  158264, Block RAM 1022.5 (94.68 %). bit sha256 `e9fbf238...`.
They supersede the 2026-11-28 pair. Not run on a board.

## 2026-11-29: integer clock plan as a `make_bd.py` option; first image (branch `lab/box-firmware`)

Option `clocks = "integer"` (variant `standard-intclk`; default variants keep
the RF-board design's clocks). Plan H3/2' of `slab/notes/clock-plan.md`
(branch `lab/clock-plan`) at N = 39, B = 7.68 N = 299.52 MHz: DAC tile 0
32 B = 9584.64 MS/s, tiles 1-3 16 B = 4792.32 MS/s (x4 interpolation), ADC
8 B = 2396.16 MS/s; full-speed generators 2 B = 599.04, interpolated
generators and readouts B = 299.52, tProc time 1.5 B = 449.28, core B/2 =
149.76 MHz. All tile PLLs FBDIV 39, reference divider 1 (from the .hwh).
`clk_core` is fed by the ADC tile 2 clock: DIVCLK 1, MULT 4.5 (VCO 1347.84),
/9 core, /3 time. tProc waveform outputs 4-15 cross from the time clock to
the tiles 1-3 clock through a new `axis_cdcsync_v1` (`axis_cdcsync_t2i`,
N 12; a few cycles more latency on those paths); outputs 0-3 still cross in
`axis_cdcsync_v1_0`, its slave side now on the time clock. New `rst_time`
resets the time domain. All crossings stay declared asynchronous
(`timing_standard-intclk.xdc`). 16 B / 32 B per tile with IMR mode was not
done: I did not find the RFDC 2.6 parameter for IMR, so `int_dac_mult`
accepts 16 only.

TIME_SYNC_PERIOD 3, checked against `qproc_ctrl.sv`: the time-reset counter
runs on t_clk and the common period of G, I, R and T is 3 T cycles (G 4,
I and R 2, T 3), and C (1 per 3 T) divides it.

MMCM reset. UG572: an MMCM whose input clock stops must be reset to relock.
Stock, `clk_core` is reset by `rst_dac2` (PL reset only), so a DAC tile 2
sample-rate change leaves `locked` low and `rst_core` holds the tProc in
reset until the next bitstream load. Fed from ADC tile 2 the same holds for
an ADC tile 2 rate change. New `hdl/mmcm_relock.v` on pl_clk0 pulses the
MMCM reset for 16 cycles once `locked` has been low for 2^16 cycles (655 us),
and repeats while it stays low; `locked` already gates `rst_core` and now
`rst_time` (dcm_locked). Only in the integer option; the default design has
the same problem and would take the same module. The generator and readout
domain resets (`rst_dac2`, `rst_adc2`) do not re-assert after a tile restart
either; not changed.

Library reading of the .hwh, off board (`QickMetadata` with pynq stubbed,
tile frequencies from the .hwh): `t_clk_i` traces to ADC tile 2 at 449.28
and `c_clk_i` at 149.76 (multipliers 1.5 and 0.5 through clk_wiz);
`time_sync_period` 3; every generator and readout traces to the right tProc
port through `axis_cdcsync_t2i` (trace_back knows `axis_cdcsync_v1`); DAC
tiles 1-3 fabric 299.52, out 299.52; ADC 299.52. Nothing misread. The MMCM
input range [177.8, 355.6] MHz now becomes ADC tile 2's `outclk_limits`.
`fs_mult` = 39 on every tile, so frequency matching between generators and
readouts is integer (`fdds_div` = OutDiv x interpolation or decimation). Not
checkable off board: the PLL settings the library reads from xrfdc at run
time.

Build (commit 2a51eb7e, coreRevision 30: held-push fix, no late flag; UID
0x04060244), same recipe, no polish: WNS +0.018 ns, WHS +0.010 ns at the
first route. Per clock, against the note's estimates for N = 39:

| Domain | Clock | Estimate | Routed |
|---|---|---|---|
| G, full-speed generators | DAC0 599.04 | +3 ps | +18 ps |
| R, readouts | ADC2 299.52 | +128 ps | +90 ps |
| I, interpolated generators | DAC2 299.52 | | +113 ps |
| T, tProc time | clk_out2 449.28 | -55 ps | +49 ps |
| C, tProc core | clk_out1 149.76 | +2164 ps | +464 ps |

T was estimated short and met, so N = 38 was not needed. Block RAM 1036.5
tiles (95.97 %, as standard), LUT 159625, FF 271822, DSP 2250. bit sha256
`971b3dbf...`. Not run on a board; superseded by the revision 31 build below
when that is done.

Machine: one out-of-context synthesis failed with "Badly-structured
IEEE-1735 file ... cannot be decrypted" on `microblaze_v11_0_vh_rfs.vhd`.
The generated copy had the right size and one byte different from the
Vivado install (0xF2 for 0x72, bit 7, at offset 5496783). Restored from the
install and resumed; the other generated IP sources compared equal to
another build's. A silent single-bit flip on this machine would also
explain the earlier "librdi_*.so is corrupt" and segfault crashes. No EDAC
memory controller is registered (`/sys/devices/system/edac/mc` is empty),
so ECC errors, if any, are not visible.

## 2026-11-28: held dispatcher push survives a core reset; fixed (coreRevision 30, merged as 31; branch `lab/box-firmware`)

Found by the Lean model of the dispatcher queue (`lab/lean-pilot`,
`slab/notes/lean-pilot.md`, result 4). In `qproc_dispatcher.sv` the push
registers `c_fifo_{trig,data,wave}_push_r` (and the entry they carry) were
reset only by `c_rst_ni`. The push reaches a queue one enabled core cycle after
the instruction (`push_s = push_r` while `core_en`), so a push is held whenever
the core stops or pauses in that cycle, and the core pauses on a nearly full
queue in that state.

Which reset the library asserts (`drivers/tproc.py`, `qproc_ctrl.sv`):
`stop()` (TPROC_CTRL bit 3) stops core and time, no reset; `reset()` (bit 6)
and `start()` (bit 2) both pass through the core-reset states of the control
state machine (`core_rst`: core pipeline restart, queues flushed via
`flush_i`, time reference and lost-push flags cleared; `start()` also resets
time). `clear_tproc_counter`, which the lab `prepare_round` calls, is
`reset()`. `c_rst_ni` is the port reset from `rst_core`, asserted only by a PL
reset (bitstream load); no library call reaches it. So the queues were flushed,
but the held push was not, and it entered the new program's empty queue in the
first run cycle, ahead of everything, with the old program's absolute time.

Reached by today's library: yes, by an aborted acquisition (interrupt, timeout,
`start_readout` cleaning up a running job) followed by the next program, when
the stopped program was paused on a nearly full queue, which is where a long
program spends most of its time. `run()` calls `stop()`, then `prepare_round`
calls `reset()`, then `start()`. A program that ended normally sits in its end
loop with nothing held, so ordinary rounds do not reach it.

The lost readouts of the 2026-11-25 report are probably not this: that loss
recurred in every repetition of one program (about 255 of 300, 511 / 2 of a
trigger queue, cured by `wait(0)` every 32 triggers), while a held push puts at
most one entry in one queue per restart. The same program lost 14.7 % on the
2024 image (rev 21) and nothing on the rev-29 image (11-26), and both have the
held push. It can produce the other symptom of that report ("the next program's
data were shifted"): a held readout-trigger entry delays the next program's
triggers until time reaches the old stamp, or adds an edge. The 11-25 entry
explained that shift by a dropped trigger clear and the arm-before-reset order,
inferred and not seen on hardware; both mechanisms need a stopped program.

Fix: clear the three push registers on `core_rst` (6 lines). Nothing else in
the path had the same omission: the core pipeline registers that drive
`port_we` clear on `restart_i = core_rst`, the queues flush on `core_rst`, the
output registers clear on the time reset, and the entry data registers are
harmless once the push is gone. coreRevision 29 -> 30 so the image says it has
the fix; the assembler accepts 30 (`ASM_REVISIONS`), test
`test_lab_revisions_compile` covers 28-30 (58 tests pass).

xsim, `slab/verify/tproc-queue/sim/run.sh` (copied from `lab/lean-pilot`),
N = 500 at 1 us, stopped at 30 us while paused, restarted:

| Sources | held at stop | first run cycle | restarted run, 20 us |
|---|---|---|---|
| before (rev 29) | trigger push port 10, time 120844 | STALE push into port 10, time 120844, time_abs 48 | 0 readout-trigger edges, 29 pin edges |
| after (rev 30) | the same | nothing pushed | 29 readout-trigger edges, 29 pin edges, 0 lost |
| late flag, no held-push fix | the same | STALE push, as before | 0 readout-trigger edges; REG9 0x009, no late flag |
| merged (rev 31) | the same | nothing pushed | 29 readout-trigger edges, 29 pin edges; REG9 0x009 |

`slab/sim/fifo_overflow/run.sh` (the 11-25 cases n300, n300_nostall_restart,
n500, w500, loop2000) gives identical RESULT lines before and after (600/600,
538/600 with 244 lost when TPROC_CFG = 0x800, 2000/2000 in the loop).
`slab/sim/time_sync` simulates `qproc_ctrl` only and is unaffected.

Merged with `lab/tproc-late-flag` (late-dispatch flags, FIFO read-enable
fix for the double dispatch), which had also taken coreRevision 30 for its
own change. Two builds with this fix alone (rev 30) were already running, so
the merged IP is coreRevision 31 and the assembler accepts 30 and 31 (61
tests pass). The late flag does not catch the held push: the old entry keeps
its old absolute time, the new program's time starts at 0, so the entry waits
at the head and leaves on time by the new clock (the "late flag, no held-push
fix" row; the flag was clear while the next program's triggers were held
up). On the merged sources: that branch's vector replay (`lake exe latesearch
vectors 400 11`, `sim/run_disp.sh`, `sim/compare.py`) 400 of 400 runs agree
with the model (202 late, 198 on time); its kept cases 15 of 15 agree (12
late, 3 on time); the stale-push bench as in the table.

Candidate for an upstream pull request (upstream has the same code); not
proposed.

## 2026-11-28: one ZCU216 firmware, on the RF-board design (branch `lab/box-firmware`)

Dave's decision: the lab has one ZCU216 image, the QICK-box (RF board v2)
variant, used on boxes and on bare ZCU216 boards. `make_bd.py` now starts from
`qick_tprocv2_216_rfbv2_standard` (the eval design plus `rfb_control` with 3
`axi_quad_spi`, 4 more `axi_gpio`, `qick_vec2bit`s, `qick_time_tagger` with its
DMA, and an eleventh readout); `ios.xdc` is that design's. All lab changes are
kept (2024.1, weighted buffers 1.3 with the weight DMA and switch, now 11 ports,
`TIME_SYNC_PERIOD` 28, `FIFO_GUARD` from the IP source). The library's names
(`rfb_control`, `brd_sel_gpio`, `attn_spi`, `filter_spi`, `bias_spi`,
`bias_gpio`) are unchanged.

Variants are named presets in `make_bd.py` (`--list`); each build writes
`bd_2024-1_<variant>.tcl`, and `make_bd.py --info build.json` describes it.

Block RAM. Synthesis of the RF-board design with the hand-made sizes of the
11-26 weighted-large build (PMEM_AW 14, N_BUF 14 and N_WGT 14 on readouts 0
and 1): 1071.5 of 1080 tiles (99.2 %), against 1012.5 on the eval design. The
extra comes from the eleventh readout (weighted buffer about 26 tiles, a third
`axis_dyn_readout` 16) and the time tagger (12 tiles and 1 URAM). Per IP (out
of context synthesis): tProc 119.5 tiles at PMEM_AW 14, generator v6_0 96,
v6_2 64, mixmux8 64, v6_3 48; weighted buffer 43.5 at N_BUF/N_WGT 14/14, 26 at
12/13, 23 at 10/13. No timing closure is plausible at 99 % (the eval build met
timing at 93.75 % only with the full recipe), so `standard` drops N_WGT to 13
on readouts 0 and 1 and PMEM_AW to 13, and keeps 16384-sample decimated
buffers on readouts 0 and 1; `compact` also takes N_BUF to 13 there.

UltraRAM is unused (0 of 80; 1 in the time tagger). Every large memory here is
dual-clock (tProc program/data memory: AXI write, core read; envelope tables:
AXI write, DAC-clock read; readout buffers: ADC write, AXI read; weights: AXI
write, ADC read), while URAM has one clock for both ports, so moving any of
them needs a clock-domain crossing in front of the memory, plus ram_style
"ultra" and output pipelining. The tProc program memory (72 bits wide, 16384
words = exactly 4 URAM) is the first candidate. Not done.

Output gate (Dave): every FPGA output to the RF-board connectors (bank 84/87
ADCIO/DACIO: SPI clocks, data and selects, board selects, bias DAC lines, the
2 MHz sync and the tProc spare triggers SPARE0-4, 27 pins) goes through an
OBUFT in `hdl/rfb_gate.v`. Enabled = `sw_en & (present | bypass)`, registered;
high-impedance after configuration. `rfb_gate_gpio` channel 1 (outputs,
reset 0): bit 0 `sw_en`, bit 1 `bypass`; channel 2 (inputs): bit 0 `present`,
bit 1 `FANFAILn_1V8`, bit 2 `OVERTEMPn_1V8`, bit 3 outputs enabled. The PMOD
headers and the CLK104 mux select stay ungated: they are on the ZCU216 itself
and the eval image drives them too. Presence: the RF main board schematic
(2024-05 and 2024-08 revisions, published on the QICK s3df page)
connects ADCIO_04 = `FANFAILn_1V8` and ADCIO_05 = `OVERTEMPn_1V8` from its fan
controller (MAX6643, 4.7 k pull-ups to 3.3 V) through an SN74AXC4T774
translator, so the box drives both high unless an alarm is raised; the stock
design does not use them. Pins AT10 (L10N) and AR10 (L10P) of bank 84 (pin
names from Vivado's package data; the ADCIO-to-pin pairing follows the stock
xdc), LVCMOS18 with PULLDOWN, so a bare board reads 0. `present` = either line
high, so one alarm does not drop the gate. Simulated (xsim, unisim OBUFT):
outputs Z after reset, Z with enable on a bare board, driven with either line
high or with bypass, Z with bypass alone. Not checked on hardware; whether an
XM655 or other card on a bare board connects anything to ADCIO_04/05 was not
checked.

Firmware identity (Dave, last version): the logic carries only a UID, in the
bitstream's USR_ACCESS word (`BITSTREAM.CONFIG.USR_ACCESS`, set by `build.tcl`
just before `write_bitstream`, so it changes no logic), read by a
USR_ACCESSE2 into `fw_uid_gpio` (channel 1: the UID; channel 2 bit 0:
DATAVALID). UID = first 4 bytes of sha256 of the compact JSON of {variant,
options, source commit}. `build.json` next to the .bit/.hwh has the rest. A
read-only build-information ROM behind AXI was written and simulated first,
then dropped at Dave's request.

Builds (commit b81a36b2, both variants in parallel, recipe as on 11-25:
EarlyBlockPlacement, AggressiveExplore phys_opt/route, post-route phys_opt):
- `standard` (UID 0x7D86A1B2): routed WNS -0.034, post-route phys_opt +0.008.
  write_bitstream then stopped on DRC CASC-31: phys_opt had put the output
  register of a two-RAMB36 depth cascade (generator `axis_sg_int4_v2_1`
  envelope memory) into the cascade while the two halves sat at
  RAMB36_X5Y47/X5Y48, either side of a clock-region boundary. New
  `fix_casc.tcl` moves such a pair to the nearest free adjacent pair in one
  clock region (here X0Y56/X0Y57; only 40 RAMB36 sites were free) and
  re-routes incrementally: WNS +0.012, WHS +0.010, DRC clean. Block RAM
  1036.5 tiles (95.97 %), URAM 1, LUT 158290 (37.2 %), DSP 2250 (52.7 %).
- `compact` (UID 0x131DF35A): WNS +0.013, WHS +0.006 with no repair. Block
  RAM 1022.5 (94.68 %), LUT 158105.
`standard` is the lab image. In both .bit files the AXSS register write
(type-1 header 0x3001A001) carries the UID. Not run on a board; DATAVALID
behaviour of USR_ACCESSE2 on this part is from the library guide only.

The machine (load about 90) crashed several Vivado runs: two out-of-context
syntheses with "librdi_*.so is corrupt", the top synthesis on exit (tcmalloc
abort), and one implementation in timing analysis (segfault). Each relaunch
of the same run succeeded; the libraries were not changed.

## 2026-11-28: late-dispatch flag, model first (branch `lab/tproc-late-flag`)

Dave's requirement: an output not delivered at its scheduled time must raise
a flag. The branch was made from `lab/lean-pilot`; `lab/box-firmware` has no
tProc change, so it was not merged. The note is `slab/notes/tproc-late-flag.md`.

- **On time.** The pop is decided on the comparator registered from
  time_abs_r = T + 1. Outputs then change at time_abs = T + 4 for trigger,
  data and wave ports (xsim). An entry needs its port_we at least 10 t_clk
  before T, and a port pops at most once per 3 t_clk.
- **Late mechanisms.** The search on the upstream rules found, and kept as
  checked examples: pushed too late, closer than the pop rate, behind a
  later entry, core paused, time stopped, time jumped, tready. Also the stale
  push after a restart, which the flag does not catch: the entry is "on
  time" in the new frame.
- **New upstream bug: double dispatch.** The trigger/data FIFO read enable is
  `time_en_r`, so a pop followed by time_en low dispatches the entry twice.
  Seen in xsim: two data tvalids for one entry. Fixed (read enable 1).
- **RTL.** `LATE_FLAG`: a per-port registered equality against a shared
  time_abs_r - 1, sticky per-type flags and the first late port in register 9
  (bits 13:11, 23:16). coreRevision 30. The library raises per round.
- **Proved.** The flag is set if and only if some dispatch since reset was
  late; no double dispatch with the fix; in the core + dispatcher model every
  accepted entry is queued or left through a dispatch, every dispatch is on
  time or flagged, and every non-accepted push sets the lost flag.
- **First vector replay.** 400 random runs from the model against the RTL in
  xsim: 4718 pops, cycle-exact agreement in all 400, flags included. The
  whole-processor bench reads REG9 = 0x009 on an on-time program.
- **OOC timing at 449 MHz.** The dispatcher alone, stock sizes:
  WNS +0.237 ns against +0.253 ns upstream, with +1597 LUTs and +103
  registers. The worst path is unchanged.
- **Off-board testing of programs.**
  - QickEmu exists only on upstream `fusesoc-hog`. It runs a port of the
    upstream tProc with the double-dispatch bug and no lab flags, and it
    models no AXI read data, so it cannot report the flag yet.
  - The lab xsim bench of the whole processor runs the real RTL in about 16 s
    per program and reads REG9 as the board would.
  - Real asm_v2 loops at 0.2 us read 0x009 (clean). At 0.1 us the 10-instruction
    body takes about 24.5 core cycles against a 21.5-cycle period, and the
    flag sets after about 69 iterations, with nothing lost. At 0.01 us and
    unrolled at 0.003 us the flag sets too.
  - A fast check needs a core timing model; it is estimated, not built.
- **Not done.** No Vivado build (another agent folds this in); the stale
  push_r fix.

## 2026-11-28: Lean pilot on the dispatcher queue (branch `lab/lean-pilot`)

A known-answer test of verification-guided development (Lean model and
random search with `plausible`, proofs) on the 11-25 queue overflow. The
note is `slab/notes/lean-pilot.md` and the code `slab/verify/tproc-queue/`.
Lean 4.36.0 was installed with elan in `~/.elan`.

- Upstream's pause logic is proved lossless in the model, which agrees with
  the 11-25 simulation. The model cannot explain the board loss either.
  The search finds the TPROC_CFG[11] = 1 loss, median 25 draws at depth 8
  (9 cycles after shrinking), but not at depth 512 with default sizes.
- Lab fix proved: no loss for any `FIFO_GUARD`, any depth ≥ 8; the flag is
  always set on a loss; nothing dispatched early. The in-flight pushes need
  G ≥ 1 with XPM and G ≥ 2 with the behavioural FIFO. The clamp to 5 is
  XPM's `PROG_FULL_THRESH` range, not latency, which corrects the 11-25
  entry's "at least 5 to cover the pushes in flight". Both latencies were
  read from the sources (xpm_fifo.sv 2024.1), not measured.
- New: the dispatcher's push register survives a core reset (cleared only
  by `c_rst_ni`). Stopping and restarting the core while a push is held
  replays the old program's entry, with its old time stamp, into the new
  program's queue. The search found it unprompted (median 10 draws, 3
  cycles). It is confirmed in xsim on the real sources
  (`slab/verify/tproc-queue/sim/run.sh`): a readout-trigger entry with time
  120844 entered the new run's queue at time 48, and the new run gave 0
  readout-trigger edges in 20 us against 29 pin edges. It affects upstream
  and the lab fix. Not fixed yet; the fix is clearing `push_r` on
  `core_rst`.

## 2026-11-29: QICK II generator, baseline and candidates (branch `lab/qick2-generator`)

Dave asked for the generators to be designed from scratch, with today's as the baseline.
Note: [notes/qick2-generator.md](notes/qick2-generator.md). Files: `sim/qick2_generator/`.

**Baseline (measured on the 2026-11-27 routed checkpoint)**
- `sg_v6`: 83 DSP, ~6.2 k LUT, 32 RAMB36 of DDS tables plus 16-64 for the envelope.
- `int4`: 91 DSP. `mixmux8`: 176 DSP, 64 RAMB36.
- The generators use 1509 of the build's 2049 DSPs. Sixteen full-speed v6 channels would
  need more block RAM than the part has.
- Worst generator path (+3 ps): the per-lane `pinc*i` adds.

**Baseline (simulated in xsim)**
- The v6 control block plays 2-cycle pulses back to back and hangs on 1.
- The int4 block hangs on 2: its count compare reads the previous word's `nsamp`.
  That is where the library's minimum of 3 comes from.

**Baseline (model)**
- The product path reaches only half of full scale: −6 dB range and SINAD for every
  arbitrary pulse.
- Both bit-slice floors bias the output by −0.5 to −1 LSB16. That is far too small to
  explain the 0.0023 FS floor seen on RF boards.

**Candidate B** (stateless: phase from absolute time, own quarter-wave tables with a LUT
Taylor correction, 3 DSPs per lane, URAM envelope, pulse table)
- RTL matches the numpy model bit for bit over 640 words, with a new pulse on every
  cycle.
- One out-of-context run at 599.04 MHz, niced on a loaded machine: 51 DSP, 6.7 k LUT,
  14 RAMB36, 8 URAM. WNS −132 ps (77 endpoints), all in the Taylor partial-product stage;
  the fix (an extra pipeline stage) is known and was not run.
- A first run mapped the DSP cascade badly and was stopped after synthesis.
- Third run, with the correction ROM in LUTs and the Taylor product split over one more
  cycle: still bit-exact, 51 DSP, 7.3 k LUT, 8.0 k FF, 10 RAMB36, 8 URAM, WNS +9 ps,
  latency 27 cycles. Not yet the +100 ps target.
- Added an estimates-only scaling section: 24 and 32 lanes, a device with about 2,250
  DSPs, and the option of a lower rate with the converter's interpolation and NCO.

**Recommendation**: prototype B. Candidate A (today's datapath with a new issue stage)
is the fallback.

**Sample resolution, ramps and baseband (Dave: sample-resolution start and length required; chirps wanted)**
- `gen_model.py` first, then `cand_gen_core` rewritten as event-driven, with three build
  options:
  - SR: sample-resolution start and duration, a second pulse state for two pulses in one
    clock, a banked envelope with per-bank addresses and a rotate, and the true
    last-sample hold;
  - RAMPS: frequency and gain ramps in the player model's convention, exact, plus the
    ramp-end report q;
  - BB: baseband, gain-exact landing.
- xsim: six configurations bit-exact over 960 clocks (lane offsets, 10 ns stepped by one
  sample, shared clocks, dense, chirps, landing). Two RTL bugs were found and fixed.
- One OOC run with SR + ramps: 59 DSP, 20.0 k LUT, 26.6 k FF, **+90 ps** (target 100,
  measured).
  - The envelope mapped to BRAM because of the write mode (fixed in source, not run).
  - Worst paths: the quadrant fold pulled into the DSP, and the rotate select fan-out.
- Latency 30 / 33 / 35 cycles (base / SR / SR + ramps) from command. The drop-in now
  matches v6 with EXTRA_LAT = 0.

**Drop-in block for the ZCU216 (Dave: build what can be tested now)**
- Fourth OOC run, with the correction add split and `Phi` held in 4 copies: bit-exact,
  51 DSP, 7.2 k LUT, 8.4 k FF, 10 RAMB36, 8 URAM, **WNS +169 ps** (measured), latency 28.
- `firmware/ip/axis_sg_b_v1`: B behind v6's ports (AXI-Lite, s0 envelope load, s1
  160-bit wave word, m_axis). It adds the tProc time-zero event over a toggle
  synchroniser, and an output delay that makes its latency equal to v6's.
- xsim, the same envelope and 11 wave words through v6 (ideal DDS model) and through B:
  - same latency; pulse words within 2 LSB16, mean +0.93 (v6's floors);
  - exactly 2× with full scale;
  - v6's idle "last value" is the second-to-last word's sample, a v6 bug.
- `make_bd.py --sg-b` (written, not built) puts it on channel 0. Driver `AxisSgB`, asm
  entries, and `slab/tests/test_sg_b_driver.py` (passes; a program compiles identically
  for v6 and B).

## 2026-11-29: QICK II sequencer, design draft 1 (branch `lab/qick2-design`)

Dave's direction: design the best core we can, without backwards compatibility as a constraint, to last. Draft:
[notes/qick2-sequencer.md](notes/qick2-sequencer.md). Per-channel schedule players, RISC-V conductor(s) programmed in
C with the standard toolchain, one time base, sticky late/lost flags, declarative sequences as the user layer, a
Lean model as the reference for emulator and firmware. A proposal only; nothing built.

## 2026-11-29: readout chain timing limits and trace capture (branch `lab/readout-limits`)

Dave: many very fast readouts may hit buffer overflows or timing issues; and
later, what an "oscilloscope mode" would take. Reading of the RTL and library
for the stock and lab ZCU216 tProc v2 designs, plus an xsim bench of the
buffers' capture FSMs (`slab/sim/readout_limits/`, ideal clocks 430.08 /
307.2 MHz, trigger through the 2-flop synchroniser). Full write-up:
`slab/notes/readout-limits.md`. Nothing run on a board.

Simulated (`avg.sv`, `buffer.sv`):
- A trigger while a window is open is ignored: the open window keeps exactly
  L samples and its start; the second trigger leaves no entry and no flag.
- Minimum spacing of rising edges L + 4 readout cycles (decimated L + 2). At
  13.57 readout cycles for L = 10 (19 tProc cycles) every other trigger is
  lost, because the readout-clock spacing alternates 13/14: the safe rule is
  L + 5.
- Memory full: both memories wrap and overwrite from address 0, silently
  (20 windows into 16 entries; 100 samples into 64).
- Latency: window sample 0 is 3 readout cycles after the readout edge following
  the trigger's tProc edge, at all 28 phases of the common period.
- A trigger held high 100 cycles gives one window.

Read, not simulated: the streamer's overflow test precedes the DMA (an
overwrite during the transfer is missed) and uses readout 0's size for every
channel; `read_input` never checks the input port's "new" bit; readout
configurations are not checked against open windows; the feedback FIFO path is
independent of the host DMA; the DDR4 writer can drop samples under
back-pressure (broadcasters without tready). Logged as B14-B18 in
`UPSTREAM-LOG.md`.

Traces today: decimated buffer 13.3 us (ro 0, 1), 26.7 or 107 us (PFB
outputs); MR buffer 3.33 us at 2457.6 MS/s, ro 0 or 1 only; DDR4 buffer 4 GB,
one readout at a time, one record per arming. `acquire_decimated` averages
across rounds in software, one program run per round (estimated 1-3 ms on the
board, 10-30 ms through Pyro). No multi-channel streaming-to-RAM firmware
exists in this repository or on any upstream branch (searched all 19).

Estimates to measure on a board first: streamer loop time (sets the
sustained readout rate), `acquire_decimated` time per round, feedback latency,
and whether any trigger phase is metastable on a given build (sweep the
trigger time by single tProc cycles and look for a one-sample spread).

## 2026-11-28: frequency-planning module `qick.freqplan`

Dave asked for library functions that say where images land, which bands
alias into the readout band, and which frequency ranges are bad, without
making the library hard to use. Added `qick/freqplan.py` (stdlib only, works
from a saved `QickConfig`): `gen_images`, `ro_aliases`, `check_freq`,
`bad_ranges` + `describe`, `compare_plans`. Results are plain dicts; every
issue says whether it rests on exact arithmetic or an estimate. Usage and
limits in `slab/notes/freqplan.md`; 18 tests in `slab/tests/test_freqplan.py`.

The physics and default margins (±50 MHz at Nyquist edges, ±10 MHz at narrow
spurs) are those of the clock-plan study (branch `lab/clock-plan`). Checked
against `clock_plan.py` on today's plan (testbench config, tProc core set to
215.04 MHz): identical masks in 3-6 GHz and 0.05-1 GHz after allowing for two
slips found in the study script (one clock harmonic beyond `--harm-max`
counted; `aliases()` misses h - k fs for harmonics above the ADC rate). In
5-8.5 GHz `freqplan` gives 63.0 % clean against the study's 56.5 %: it checks
only the generator's own DAC tile and only images below 10 GHz.

New finding from the model: in the study's family (DAC fs = 4 x ADC fs) the
DAC image fs_dac - f lands exactly on the readout's digital frequency for
every f. It is coherent with the tone (a fixed IQ offset, like a leak), so it
is reported as `info` and not counted as bad, but the readout's analog filter
should still reject fs_dac - f.

Measured example used as a test: ADC at 2457.6 MS/s, 6950 MHz appears at
422.8 MHz, and so do 5338.0 and 7795.6 MHz.

Follow-up (quieter output): `describe()` now lists only exact-arithmetic
ranges (warning, error) and counts the estimated spur locations in one line
(`detail=True` lists them); `estimates=False` on `check_freq`/`bad_ranges`
keeps only exact issues. Clock harmonics are counted to order 5 per clock by
default (`harm_order`; 0 = the study's rule): no measurement says which are
visible, and an ideal square wave's n-th harmonic is 1/n of the fundamental.
5-8.5 GHz on the testbench config: 68.4 % clean (57.8 % with every harmonic to
3 GHz), 92.6 % ignoring estimates. The two clock-plan slips are now fixed on
`lab/clock-plan`.

## 2026-11-28: lab version numbers and release notes in the package

At Dave's request, lab releases are numbered `<upstream>.<lab>`: the first is
`0.2.450.1`, the same library code as the earlier tag `slab-0.2.450-1`. The lab
number lives in `qick_lib/qick/LAB_VERSION`, so upstream's `VERSION` stays
untouched and syncs do not conflict; `__init__.py` and `setup.py` append it
(checked: `qick.__version__` and the built wheel both read `0.2.450.1`). Dave
also asked that the library always ship with a description of the firmware it
goes with: release notes (`LAB_RELEASE.md`) and a manifest of lab firmware
builds with their sha256s (`lab_firmware.json`) are package data, read with
`qick.lab_release`; `identify(bitfile)` names the build a file came from.
Counter rule chosen: it restarts at 0 on each new upstream number (the sync
script does this), so `.0` always means unreleased. Not yet done: the firmware
itself does not carry the version (a constant register or the bitstream's
USR_ACCESS word would let the library read it from the loaded image).

## 2026-11-27: rfbox 0.3, deterministic filter settings (branch `lab/rf-driver`)

Asked for directly: filter settings must be deterministic. Against the fake
box only. 68 tests in `slab/tests/test_rfbox.py`, 203 in `slab/tests/` pass;
both files parse with the 3.8 grammar.

- Explicit form `{hpf: step|null, lpf: step|null}` is canonical, accepted
  everywhere and reported everywhere. Frequency requests are resolved by one
  rfbox rule ("never narrower": high-pass highest corner at or below the
  lower edge, low-pass lowest corner at or above the upper edge, lower band
  preferred in overlaps as far as the result stays monotone). This replaces
  the nearest-step rule of 0.1/0.2. Checked on a 2.5 MHz grid from 0.5 to
  20 GHz: monotone, never narrower, round trip for every step the rule picks.
  Ten overlap steps are reachable only in the explicit form.
- The users' high-pass fc 5.9 (step 26, 5.97 GHz under 0.2) resolves to step
  25 (5.71 GHz) under the new rule. To keep the state, store
  `{hpf: 26, lpf: null}`.
- `spec_hash` is now `h2:` on the canonical form, and the old hash is
  `spec_hash_v1`. `apply` returns the canonical description.
- The missing `filter_read` in one instrument reply: in `get()`, all the
  fields of a port were read inside one `try`, so a failing GPIO expander
  read (amplifier or rail pin) dropped the filter and every later field of
  that port. This was reproduced on the fake with an injected GPIO read fault
  and is fixed: each field is read on its own. No code path skips a filter
  step when the state is unchanged or a section maps to bypass, and a test now
  covers both. A filter that reads back registers that do not decode gives
  `value: null` (the client's `filter_read: None`); that is the chip not
  answering, not a missing block.
- qick 0.2.432-0.2.447 write bypass for every frequency-form filter request
  (`_freq2step` matches the table's `bypass` entry first). The measurement side
  saw the registers stay at bypass on a box running 0.2.436; I then checked the
  released PyPI packages one by one (0.2.431 fine, 0.2.432 first faulty, 0.2.447
  last faulty, 0.2.449 fine). The 0.2.436 version commit is in this fork's
  history (87045790).

## 2026-11-27: rfbox 0.2, from the measurement side's integration against `slab-rfbox-0.1` (branch `lab/rf-driver`)

Against the fake box only. 59 tests in `slab/tests/test_rfbox.py`, 194 in
`slab/tests/` pass; both files parse with the Python 3.8 grammar. The tag
`slab-rfbox-0.1` is left where it was.

- The identity and `get()` carry `rfbox_version` ("0.2") and `rfbox_sha256`
  (of the file as loaded). The mixin has `rfbox_version()`.
- `labdev_*` and every `rfbox_*` call except `set` / `apply` / `apply_safe`
  now raise on failure. In 0.1, `labdev_ro_off` returned the refusal dict,
  which is truthy. The note has the full table of which calls return data and
  which raise.
- `adc_dsa` accepts any value in 0-27 dB and rounds it as qick_rf did;
  `record=True` gives requested, applied and read. `clear_flags` takes a list
  of blocks.
- Filters: on the users' box the filters did not act and may not answer, and
  the strict readback refused at the filter step. Strict stays the default;
  `filter_verify: false` per channel lets the write stand with a warning and
  marks it written-not-verified in `get()`. `filter_probe` gives raw register
  reads with the selects used. Every filter step records the band, state and
  nominal corners written, because older libraries (0.2.360, 0.2.436) choose
  states with different code than rfbox's table.
- `soc_class` (and the board server's RF soc class) wraps every `rfb_*`
  method in the rfbox lock and invalidates what rfbox remembers writing.
- Field numbers from the users (old driver, their setup) recorded in the note
  under "Measured on hardware by the users".

## 2026-11-27: rfbox, a front-end driver for the QICK box (branch `lab/rf-driver`)

Against the fake box only; nothing here has run on a board. 43 tests in
`slab/tests/test_rfbox.py`, 178 in `slab/tests/` pass. Note:
`slab/notes/rfbox-driver.md` (API, readback per chip, upstream hazards with
file:line, loopback checklist, migration table from the measurement side's
`qick_rf.py`).

- `qick/rfbox.py` replaces both the board server's RF code and the
  measurement side's `board_side/qick_rf.py` (same description format and
  hash; every qick_rf function has an rfbox equivalent). It works from
  `adc_cards` / `dac_cards`, chains and chip objects, which 0.2.360 and 0.2.450
  both have; the `rfb_*` port methods, `adc_chains` and the raw filter setter
  are 0.2.4xx only.
- Read from the library, not measured: the card constructor's nested
  `init_filter` selection means only chain 0 of each card gets its 31.75 dB
  attenuator write while selected; `add_MCP` writes the GPIO defaults
  mirrored (DC In power-downs written 0); the RF Out rails are shared by
  ports 0/2 and 1/3 and `enable_rf` switches the rail before the
  attenuators; filter and RF-ADC attenuator `rfb_*` calls clear every ADC's
  interrupts. Full list in the note.
- Corrections to the round-3 board server RF code: the RF Out rail pin is
  readable (same expander as the RF In rails); the constructor does not leave
  every attenuator at 31.75 dB; RF In `att` does not need `amp: true` (that was
  the `rfb_*` call's limitation); a DSA whose current value is unknown is now
  raised first, not last; readout ports follow the ADC name as the library
  does (round 3 used `rf.adcs[name].index`; equal on a ZCU216).
  `test_ro_map_uses_converter_index` became `test_ro_map_port_follows_the_name`,
  `att` alone left the refusal list, the stuck-switch test uses the fake's
  `stuck` set, and bias readbacks compare within the DAC11001 LSB.
- Fake (`qick/rfbox_fake.py`): what it takes from measurement (DSA 0 dB
  after a load, amplifier left on through start-up, DSA reads back integer
  dB) and what is a model (the over-range threshold) is listed in its
  docstring.
- Open for the hardware people: whether the GPIO defaults write lands; whether
  attenuator writes with the card deselected land anywhere; which RF Out
  channels really share a rail; ID of an empty slot (0 or 15); DSA readback
  during over-voltage; whether the AXI bias switch can be read.
Variants (Dave: a main lab version plus variants people can customise):
firmware variants are named presets of the lab design generator, on `main`;
code variants are `variant/<name>` branches that merge `main` in and label
their version `+<name>` through `qick_lib/qick/LAB_VARIANT`. Rules in
`slab/README.md`.

## 2026-11-26: first runs of the lab images on a board; larger-memory weighted build

Builds (Vivado 2024.1, same recipe as 11-25, source `main` at the tag
`slab-0.2.450-1`; the size changes were made in the build copy and are not yet
in `make_bd.py`):

- Weighted, larger memories: tProc `PMEM_AW` 14; weighted buffers 0 and 1 with
  `N_BUF` 14 and `N_WGT` 14; buffers 2-9 `N_WGT` 13. Meets timing (setup
  +0.009 ns, hold +0.010 ns), block RAM 93.75 %. Bitstream sha256 `9f3cec75...`.
- Plain buffers (`axis_avg_buffer` 1.2, `N_BUF` 15 on readouts 0 and 1,
  `PMEM_AW` 14, no weights): routed 0.062 ns short on setup (134 endpoints).
  Three polish passes on the routed checkpoint (`place_design
  -post_place_opt`, `phys_opt_design`, `route_design`, `phys_opt_design`)
  went -0.015, then -0.193 and -0.010, then +0.003 ns: meets timing (setup
  +0.003 ns, hold +0.008 ns), block RAM 88.1 %, finished 11-27 02:08.
  Bitstream sha256 `a004d9c4...`. Not run on a board. Placement-preserving
  steps (fanout optimisation, retiming, re-route) did not move the last
  0.010 ns; only another re-placement round did, so each round is a new draw.
- `N_WGT` 14 on all ten readouts (program memory 4096): fits in 94.8 % block
  RAM (my earlier estimate of over 99 % was wrong) and routed 0.028 ns short
  on setup (56 endpoints). Not polished.

Board runs, done by the measurement side on a ZCU216 that normally runs a
2024 custom image (tProc rev 21, qick 0.2.420, Pyro server from a Jupyter
cell). I did not have access to the board; these are their reported results.

1. Library tag `slab-0.2.450-1` on the board (Python 3.8.2) and client with
   the unchanged 2024 image: their reference measurements matched, and the
   board description differed only by new keys. Before this I compared the
   2024 hardware description statically against the tagged drivers (block
   versions, required parameters) and found nothing missing.
2. The 11-25 weighted image (`e20611d4...`): loaded first time by restarting
   the server with the new bitfile, 33-36 s. Default weights measured at
   -88.6 degrees from unit weights (fit +-3 degrees) with per-sample noise
   0.50 of stock, as the simulation predicts (-90 degrees, half scale). A
   single non-zero weight gave a decimated trace non-zero at that sample only.
   A program with 300 readouts per repetition and no hold lost nothing (the
   2024 image lost 14.7 % on the same program).
3. The larger-memory weighted image: sizes read back as built; 16384-sample
   traces and streams of 750 and 2000 readouts per repetition with no stale
   data.
4. Back to the 2024 image: description identical to before (0 differences).

Not checked on the board: window sum against the accumulated value on one
shot, minimum trigger spacing, the lost-push flags read directly
(`soc.check_tproc_queues()`), and the DAC outputs during a load.

Start-up differences of the newer library that were checked on the board
first and were harmless there: `libi2c.so` and `libsensors.so` load at import;
the library reads the DAC_AVTT rail and would switch it if the image's output
current mode asked for it (both images 20 mA mode, rail 2.475 V, no switch);
the reference-clock equality check. `BOARD=ZCU216` comes from the Jupyter
service's environment and is empty in a plain root shell: a service that
starts QickSoc must set it.
## 2026-11-26: board server, third round: from the engine side's client run (branch `lab/board-server`)

All against the fake board; additive on the wire. 78 tests in
`slab/tests/test_boardserver.py` (133 in `slab/tests/`) pass.

- Fake fixed to match the firmware: on a weighted readout the accumulated
  value is now the 32-bit sum of its window's weighted samples (it was
  unweighted); `fake-w` is now tProc revision 29 with 8192 weights, `fake-w27`
  keeps revision 27 / 1024 weights; `fake-rf` gained ADC block 23 (its DC In
  port 7 had no converter block) and a generator on the DC Out card.
- Readouts are mapped to ports through `rf.adcs[name].index`, as
  `RFQickSoc216V1` does, not through the name's digits.
- `capabilities` were only in `welcome`, so a client kept the ones of the image
  loaded when it connected. They are now also in `image_loaded`, `config`
  and `state`.
- ADC flags as per-block lists, with `flags_latched_before` (read before the
  request changes anything) and `flags_after_change`; `rf_clear_flags`.
- Filters decoded with the library's ADMV8818 table (copied: that module needs
  pynq); the request "as written" when the registers do not decode.
- Per-image limits table (bias ranges, attenuation floors, DC In gain
  ceiling) enforced on every `rf_set` (`rf_limit`).
- DC Out: the library can power a channel up (`rfb_set_gen_dc`) but has no
  `rfb_*` call to power it down; the server calls `DacDcChain216.disable()`.
- Confirmed from the library: every load of an RF image writes all eight bias
  outputs to 0 V and enables them (`BiasDAC11001.__init__`, then
  `rfb_enable_bias`). Now stated in the reset record as data.

## 2026-11-26: board server, second round: RF cards, idle_after, image changes (branch `lab/board-server`)

Requested by the engine side, which wrote its own stdlib client, so every
change only adds fields or requests. **Nothing has run on a board; the RF
code on the real path (`rf.LibraryRfHw` over `RFQickSoc216V1`) is unverified.**
68 tests in `slab/tests/test_boardserver.py` (123 in `slab/tests/`) pass on
the lab PC, Python 3.12.

- Loads carry a `load_id` (also in the log lines and `current_image`) and the
  `previous` image; `image_mismatch` names the loaded image; `jobs_queued`
  lists job, submitter, ref.
- `run.idle_after: false` leaves the outputs as the program left them at a
  normal end; errors, cancels, time limits and queue-bound stops still idle.
- The note said queued jobs are rebuilt after a load; the code never did.
  Fixed the other way round: a job that names no image and reaches the head of
  the queue after an image change is not run (`image_changed`), and a
  `run.image` load cancels such queued jobs and lists them. Clients should
  always send `run.image`.
- Checked the client's decimated result against the library: the test runs
  `acquire_decimated` itself on a FakeSoc and compares arrays for the three
  documented shapes. It matched without code changes.
- RF cards. Read from the library: the PE43705 attenuators are write-only (the
  server reports what it last wrote and who wrote it); amplifier switches, DC
  In gain, filter registers and bias setpoints read back. The RF-ADC step
  attenuator and the ADC over-range/over-voltage flags are not in the `rfb_*`
  methods; I added them as the engine side asked (they measured on a ZCU216
  with RF cards that the RF-ADC attenuator is 0 dB after a load and the ADC is
  over range with the RF In amplifier on and nothing playing). Their approach
  (`qubit-measurement` `board_side/qick_rf.py`) is credited in `rf.py`.
- `rf_set` orders the settings itself: attenuation raised and amplifiers off
  first, then filters, then attenuation lowered and amplifiers on, the RF-ADC
  attenuator lowered last, then bias, then the idle flag check. This differs
  from the engine side's fixed order (RF-ADC attenuator first) only when the
  attenuator is lowered; after this server's safe state it starts at 27 dB, so
  lowering it to the working value is a gain increase and now comes last.
- Around every load (on by default, `--no-rf-safe-on-load` turns it off): all
  readout amplifiers off and read back before reprogramming (refused with
  `rf_safe_failed` otherwise), and after the load every RF-ADC attenuator to 27
  dB or the image's safe-state file value, amplifiers off unless the file says
  otherwise, flags cleared and read. Everything read back is in
  `reset.rf`. On the fake (amplifier state survives a load, RF-ADC attenuator
  back to 0) the over-range flag is set after a load without the procedure and
  never with it.
- Found while reading `rfboard.py`/`hardware.py` (not measured):
  `SwitchControl.add_MCP` writes output i's default on pin 3-i while `set_bits`
  uses pin i. For the DC In card the "powered down" default therefore does not
  reach PD0/PD1. Within the window inside `RFQickSoc216V1.__init__` between the
  bitstream download and `_rfb_config`, an amplifier left on by the previous
  image is on while the RF-ADC attenuator is at 0 dB. Both are in the install
  note's measurement list.
- Weights: a fake image with a weighted buffer; a `weights=` array survives
  dump_prog -> server -> `load_weights` bit for bit, and the fake's decimated
  data equals `model.weighted()` of the trace.

## 2026-11-26: board server version 1, against a fake board only (branch `lab/board-server`)

Implemented the server sketched in `slab/notes/board-server-protocol.md`
(now rewritten to match what was built), plus the image store and
`load_image` that the sketch had reserved. **Nothing has run on a board.**
51 tests in `slab/tests/test_boardserver.py` (106 in `slab/tests/` with the
older ones) pass with Python 3.12 on the lab PC; the board-side modules are
only syntax-checked for 3.8 (`ast` `feature_version`), no 3.8 interpreter was
run.

- The fake replaces only the QickSoc/pynq layer (`FakeSoc`): the server, the
  drain, the job store and the real backend's run sequence are the code under
  test. Its ring buffers really get overwritten when the drain lags, so the
  overrun tests check delivered data, not just flags.
- Bug found by that fake in my first drain: when the program finished during a
  transfer, the after-transfer check was skipped and one overwritten shot was
  delivered as data. Fixed (the check now always runs, with the counter capped
  at the last shot); the test that found it checks every shot is delivered
  correctly or reported lost, exactly once.
- `DataStreamer` now uses the same drain loop. Behaviour change for
  `acquire()` users: it also raises when the ring was lapped during a transfer
  (before, that data was returned silently), and it uses each readout's own
  ring length. Checked only on the fake.
- Choices that differ from the sketch: threads rather than asyncio; `ack` has
  no reply; any `run` client may cancel any job (logged); a `read` token only
  authenticates for role `read`; `fetch` takes `from_event` as well as
  `from_seq`; events carry `eseq`; `dropped` entries say whether the chunk had
  already been sent; `run.reduce` is still reserved; tokens are not stored
  hashed (an HMAC challenge needs the key).
- Not measured (list in `slab/notes/board-server-install.md`): the real
  backend at all, DAC outputs during `load_image`, load duration, drain rate
  against shot rate, idle outputs, memory over a long run.

## 2026-11-26: weighted readout buffer simulated against a numpy model (branch `lab/weighted-buffer-sim`)

Question from the measurement side: what exactly does `axis_weighted_buffer`
v1.3 compute, so optimal-filter weights can be designed without guessing.
Simulation only, nothing on a board. Summary and usage in
`slab/notes/weighted-readout.md`; bench in `slab/sim/weighted_buffer/`.

- Bench: the whole IP in xsim (AXI-Lite registers, weight stream as
  `load_weights` sends it, both buffers, read-back streams), N_AVG 13, N_BUF
  12, N_WGT 13 and 14. The DSP macro is Xilinx's simulation model generated
  from the `.xci` (upgraded rev 3 to rev 6 in 2024.1; Automatic pipelining
  gives 4 registers A1, A2, M, P, although `matched_filter.vhd` says
  `DSP_LATENCY = 3`; the mismatch only moves which sample opens the window).
  The N_WGT 13 cases were repeated on the post-synthesis netlist (DSP48E2 and
  block RAM primitives); same results.
- Formula, bit-exact on 2304 extreme pairs and random data: with `wI` = column
  0 (lower 16 bits) and `wQ` = column 1, `y_I = (I*wQ + Q*wI) >> 16`,
  `y_Q = (Q*wQ - I*wI) >> 16`, i.e. `y = (I + jQ)(wQ - j wI) / 2**16`,
  floored. Not `x * (wI + j wQ)` as the column names suggest: the library
  default `(32766, 0)` multiplies by -j/2 (90 degree rotation), not by a real
  0.49997. To multiply by `conj(h)` load `(h.imag, h.real)`.
- Window: weight n on window sample n, exactly `length` samples, sample 0 one
  readout clock after the trigger's rising edge at the IP. Each trigger
  restarts at weight 0; past 2**N_WGT the index wraps. After the window the
  decimated buffer sees `w[length..length+2]` and then `w[0]`.
- Triggers need a spacing of at least length + 4 readout cycles; at length + 3
  or less the accumulated buffer silently skips triggers and misweights. 300
  windows at length + 4: 300 identical, correct entries. A trigger held high
  longer than length + 4 cycles restarts the weights.
- No wrap with |w| <= 32766 at full-scale I and Q; only (-32768, -32768) x
  (-32768, -32768) wraps. Floor bias -0.5 LSB per non-zero-weight sample on I
  and Q alike: -768 +- 11 at N = 1536, -4096 +- 25 at N = 8192.
- Reload and partial load at an address work. In RTL simulation they did not
  at first: xsim mis-connects the 13-bit start address to the 32-bit VHDL port
  `DW_ADDR_REG` (a load at 128 landed at 0). Synthesis connects the low bits
  (Synth 8-689) and the netlist loads correctly, so `run.sh` zero-extends the
  port in its simulation copy only.
- With gaps in tvalid the weights misalign (tvalid delayed 7 cycles, data 9).
  The lab's readouts should give continuous tvalid (not simulated).
- Not checked: hardware, DMA/driver path, trigger timing relative to the tProc,
  edge counting, the m2 port.

## 2026-11-25: lab ZCU216 build with the overflow fix meets timing; survey of upstream branches

- Built `slab_tprocv2_216` from `lab/tproc-overflow` (`bad1a662`) in Vivado
  2024.1 with place directive `EarlyBlockPlacement`, `AggressiveExplore` for
  phys-opt and route, and post-route phys-opt. Result without any manual
  step: WNS +0.003 ns, WHS +0.010 ns, 2 h 38 min for implementation. Merged
  the branch into `main`. Not yet run on a board.
- Upstream's open pull request 446 (`fusesoc-hog`) rewrites the firmware tree
  (FuseSoC cores, Hog projects, `firmware/projects` removed) and its tProc
  notes mention a revision 29 with a different meaning (a QP2 flag). Our
  library detects the lab firmware by the `FIFO_GUARD` parameter, not by the
  revision number, so the two cannot be confused, but the number will need
  changing when that branch lands.
- Upstream has no public QICK-II or Versal branch. The Harvey Mudd / HRL work
  that puts the RISC-Q core in front of QICK's generators is public at
  `github.com/juliacygong/HRL_clinic`.

## 2026-11-25: tProc v2 dispatcher queue overflow (branch `lab/tproc-overflow`)

Report: on a ZCU216 with stock tProc v2 firmware and library 0.2.450, a shot with
N = 300 readouts (`send_readoutconfig`, `pulse`, `trigger(ros=[ch], pins=[0])`,
microsecond spacing) put only about 255 readouts per repetition into the
accumulated buffer, contiguous; the next program's data were shifted too; a
`wait(0)` every 32 triggers fixed it.

Queue use per operation (tProc v2, one 512-entry queue per port, usable 511):
a `trigger` takes 2 entries (set and clear) in the queue of each trigger port
it drives, so `ros=[ch], pins=[0]` takes 2 in port 10's queue and 2 in port 0's;
a `pulse` takes 1 entry per waveform in its generator's wave queue (a pulse
built from several waveforms takes several); a `send_readoutconfig` takes 1 in
the readout's wave queue. With N = 300 the two trigger queues need 600 entries
each, the wave queues 300. 511 / 2 = 255.5 triggers is the reported count:
the trigger queue filled and everything pushed after that was dropped until
`wait_auto` let it drain.

Simulation (`slab/sim/fifo_overflow/`, xsim, qick_processor configured like the
stock design: 20 trigger, 16 wave, 1 data port, FIFO_DEPTH 9, t_clk 430.08 MHz,
core 215.04 MHz; N = 300, 2 repetitions, 2 us spacing):

| Sources | TPROC_CFG | readout triggers out | lost pushes | REG9 |
|---|---|---|---|---|
| rev 21 (stock 2024-09 design), before this change | 0 | 600 / 600 | 0 | n/a |
| this fork before this change | 0 | 600 / 600 | 0 | 0x009 |
| this fork before this change | 0x800 (no pause) | 538 / 600 | 244 trigger | 0x009 (no flags) |
| this change | 0 | 600 / 600 | 0 | 0x009 |
| this change | 0x800 (no pause) | 538 / 600 | 244 trigger | 0x109 (trigger flag); 0x009 after the next start |

With this change and the pause on, no queue was ever full (full cycles 0;
26511 before the change) and nothing was lost for N = 500 unrolled (2000
trigger pushes) and N = 2000 in a tProc loop (8000 trigger and 4000 wave
pushes, 2000 / 2000 readout triggers out); the core was paused for 44538 and
328182 core cycles and resumed each time.

The register-transfer logic pauses the core correctly whenever bit 11 of
TPROC_CFG is 0 (the library never sets it), in the rev-21 sources as well as
current ones. So the hardware loss matches a queue that does not pause the core,
but the cause of the missing pause was not reproduced in simulation. Candidates
not checked: timing of the combinational path from 37 full flags to the enable
of the whole core, or a board bitstream that differs from the sources (read
`soc['tprocs'][0]['revision']` on the board). The docstring for TPROC_CFG[11]
had the polarity backwards (1 means do not pause); `tfifo_full` is part of
`some_fifo_full`.

Change: the pause now comes from a registered almost-full flag (`FIFO_GUARD`
free entries, default 8, at least 5 to cover the pushes in flight), which also
takes the long combinational path out; sticky lost-push flags per queue type
are in register 9 and the library raises after each round when one is set.

Next program shifted: the accumulated buffer's write address is reset by the
library (`config_avg` stops the capture FSM and loads the address; `enable_buf`
starts it), not by the tProc. `prepare_round` armed the buffers before resetting
the tProc, and a stopped tProc keeps its trigger outputs and queued entries. A
program whose trigger-clear was dropped leaves the readout trigger high; the
re-armed buffer then captures one window at address 0 at once, and every later
measurement lands one address late. `slab/sim/avg_rearm/` shows it with
`avg.sv`: arm-then-reset gives 6 writes for 5 triggers, reset-then-arm gives 5.
`prepare_round` now resets the tProc first. This is inferred from the sources
and that simulation; it was not seen on hardware. The streamer also reads
`shots x reads_per_shot` entries per shot counted by the tProc, so in a run that
loses triggers it reads past the buffer's write pointer and returns old data;
the new error stops that run instead.

## 2026-11-24: bare `reset_phases()` at the top of the body (branch `lab/phrst-grid`)

- From user feedback: the common case is one call at the start of `_body`.
  `reset_phases()` now defaults to every declared generator that supports a
  reset and every declared tProc-configured readout; channels that can't be
  reset are skipped unless named. `ros` takes a list; a readout's reset is a
  copy of its only readout config with phrst set (`<config>_phrst`), or of
  the one named in the dict form.
- Firmware (read, not simulated): in `ctrl_dyn_ro_v1.sv` and `ctrl_sg_v6.sv`
  a reset zeroes a time counter `cnt_n`, and each config's phase is
  `freq * cnt_n + phase`. So configs sent later without phrst keep the reset.
- `AveragerProgramV2(align=None)` is now the default: pads the initial and
  end-of-shot delays only on firmware with a period and only if the shot or
  a subroutine has a phase reset. The reference programs for "period present,
  no resets" (`slab/tests/data/phrst_grid_golden_period.json`) were compiled
  with the library at `3684d545`, before any of this work; the existing
  no-period reference files regenerated from it identical.
- Kept the round-up of the reference time after `reset_phases()` to the next
  tick: without it a plain loop of a reset and on-grid delays drifts off the
  grid (seen in a test), and `round_up_to_sync_tick()` would stop giving
  legal times after a reset. Cost: at most one period per reset.
- 48 off-board tests pass. Not run on a board.

## 2026-11-24: helpers for phase resets on legal ticks (branch `lab/phrst-grid`)

- `reset_phases(gens=[...], ros={ch: config}, t=None)`: resets the named
  generators (built-in "phrst" waveform) and readouts (a readout config with
  `phrst=1`; a bare reset would also retune the readout) on one legal tick.
  With `t=None` that is the first tick at which the named channels are free,
  according to the library's timestamps; an explicit `t` is rounded up. The
  reference time then moves past the resets, rounded up to the grid. Without
  a period: issued at `t` and the reference moves past the resets.
- `AveragerProgramV2(..., align=True)`: initial delay and end-of-shot delay
  chosen so the loops start and every shot ends on the grid. A swept
  end-of-shot delay becomes its max value. No effect without a period.
- `delay(..., align=True)` now lengthens the delay so the reference time
  after it is on the grid (before: the delay was rounded to a multiple of the
  period, which is the same when the reference was already on the grid).
- `phase_reset_times()`: what the checker sees, also on firmware without a
  period. `TimeGrid` now always runs; without a period it only records and
  never raises, and the reference programs still compile identically.
- Usage note: `notes/phase-reset-usage.md`. The examples in it were compiled
  off-board; not run on a board.

## 2026-11-24: library schedules phase resets on legal ticks (branch `lab/phrst-grid`)

- The tProc v2 driver reads `TIME_SYNC_PERIOD` into
  `tprocs[0]['time_sync_period']`, 0 when the firmware lacks it.
- With a period above 1 the v2 compiler (`TimeGrid` in `asm_v2.py`) follows
  the reference time through the macros, modulo the period, and refuses a
  phase reset (generator pulse or readout configuration) that is not at a
  multiple of the period from time zero. The error gives the time in cycles
  and us and the nearest legal times. Nothing is moved.
- Loops: a loop that runs more than once and holds a reset must move the
  reference time by a multiple of the period per iteration. Swept delays and
  swept reset times must have start and step on the grid. `resync()`, raw
  TIME instructions other than `inc_ref` with a literal, and subroutines,
  labels and jumps (unless every change of the reference time in the program
  is a multiple of the period) make the time unknown, and a later reset is
  refused.
- Not checked: time changes made from the PC (`time_update`, `time_usr`),
  waveforms edited at run time (`write_wmem` setting the reset bit), raw
  `WPORT_WR` instructions, and periodic-mode pulses keeping a generator busy.
- Helpers: `time_sync_period_us()`, `round_up_to_sync_tick(t)`,
  `delay(..., align=True)` and `delay_auto(..., align=True)`.
- `AveragerProgramV2` with its default delays (1 us initial delay) is not on
  the grid; per-shot resets need `initial_delay=round_up_to_sync_tick(...)`
  and the final delay done with `align=True`. A reset sent once before the
  loops needs nothing else.
- Off-board tests: `slab/tests/test_phrst_grid.py`, 29 passing, on the saved
  testbench config. The reference programs for "no period, no change" were
  compiled with the library on `main` before the change. Not run on a board.

## 2026-11-25: lab ZCU216 build meets timing in Vivado 2024.1

Setup slack 0.000 ns, hold 0.000 ns, no failing endpoints, no routing errors
("All user specified timing constraints are met"). Sources: commit 91387476.
Not loaded on a board.

What it took, starting from the default run's -0.075 ns:

| Tried | Worst setup slack |
|---|---|
| Strategies Performance_Explore, ExplorePostRoutePhysOpt, ExtraTimingOpt | -0.33, -0.33, -0.10 |
| Post-route phys_opt on the default run | -0.074 |
| DONT_TOUCH on the FIFO reset registers | -0.565 |
| Four overlapping pblocks, one per converter-tile group | -0.753 |
| place_design directives: AltSpreadLogic low/medium/high, ExtraNetDelay low/high, ExtraPostPlacementOpt, WLDrivenBlockPlacement | -0.07 to -0.27 |
| place_design -directive EarlyBlockPlacement, AggressiveExplore phys_opt and route | -0.018 |
| ... then place_design -post_place_opt, route_design, phys_opt_design twice | 0.000 |

- The failing paths were never one slow piece of logic: about 900 endpoints
  across 174 kinds of path, all short by 0.05-0.075 ns, 85-95% routing delay.
- The naive floorplan pulled the tProc apart (it talks to every generator);
  its 430 MHz and core clocks then failed by 0.6-0.75 ns.
- `place_design -post_place_opt` unroutes what it moves: judge timing only
  after the following `route_design`.
- Margin is zero. Any change to the design will need the same treatment, and
  the result should be the reference for incremental implementation.
- The stock design under the same strategies reached -0.033 ns (not polished).

## 2026-11-24: first firmware builds in Vivado 2024.1

Both builds: default implementation strategy, about 3 hours each, bitstream
written, setup timing missed slightly, hold timing met.

| Design | Worst setup slack | Failing endpoints | Block RAM |
|---|---|---|---|
| Stock `qick_tprocv2_216_standard` (plus the PFB type rename) | -0.100 ns (599.04 MHz generator clock) | 568 | 81% |
| `slab_tprocv2_216` | -0.075 ns (generator and 430.08 MHz tProc clocks) | 903 | 88% |

- The failing paths in the lab build are in the full-speed generators
  (`axis_signal_gen_v6`), the `axis_cdcsync` crossings and the tProc. None are
  in the weighted buffers or the new weight-loading path.
- Whether upstream's 2023.1 build of the stock design meets timing is not
  known: the shipped bitstream comes with no timing report.
- The library's `trace_dma` finds `axi_dma_wgt` / `axis_switch_wgt` port n for
  each of the ten buffers in the lab build's `.hwh`, and reads
  `TIME_SYNC_PERIOD` = 28 and `N_WGT` = 13. Checked off-board with a stand-in
  for `pynq`; not loaded on a board.
- A first attempt hung for two hours: a run left in the "running" state by a
  failed build makes `launch_runs` start nothing. `reset_run` on every run
  that is not complete before launching.
- Next: other implementation strategies to close timing.

## 2026-11-24: readout phase against frequency (referral from the measurement project)

- Read `ctrl_sg_v6.sv`, `ctrl_dyn_ro_v1.sv`, `axis_cdcsync_v1` and the stock
  ZCU216 tProc v2 block design, and analysed stored labdev runs 306 and 314.
- Findings, evidence and proposed tests are in
  [notes/readout-phase.md](notes/readout-phase.md).
- Simulated the reset path with the real HDL in Vivado 2024.1's simulator
  (`slab/sim/reset_path/`). It reproduces the 28 and 7 offsets exactly and
  puts the reset-path part of the residual at about 15 ns of 151 ns.
- Not done: any measurement on hardware.

## 2026-11-24: phase reset made deterministic (design and first firmware change)

- Tried and dropped: a block that holds reset words until the next legal
  tick. It makes the phase repeatable but delays the reset-carrying pulse by
  0 to 65 ns, differently on each run. Dave prefers hardware that does
  nothing automatically, with software scheduling resets on legal ticks.
- Done: `TIME_SYNC_PERIOD` option in `qproc_ctrl` so time zero always falls
  on the same slot of the 28-cycle clock pattern; simulated in
  `slab/sim/time_sync/` (1 slot with the option, 28 without, 200 starts).
- Options considered for keeping clocks integer-related instead (slower
  tProc, or lower DAC and ADC rates through `dac_sample_rates` /
  `adc_sample_rates`) were set aside: they cost tProc resolution or DAC
  frequency reach. Details in `notes/readout-phase.md`.
- Vivado: the lab machine has 2024.1 only (licence cap). The stock ZCU216
  tProc v2 project creates and validates there with the 2023.1 version check
  bypassed. One block fails to synthesise (`axis_pfb_readout_v4`: its FFT
  code declares `BOOLEAN_VECTOR`, which clashes with VHDL-2008); renaming the
  type fixes that block. Full build result pending.

## 2026-11-24: fork brought up to date

- The fork (`SchusterLab/qick`) was last pushed in August 2024 and its `main`
  was 2227 commits behind upstream and 3 ahead (lab commits from January 2022).
- Merged upstream `main` at `b2abda7b` (version 0.2.450) into `main`. The tree
  was taken from upstream as is; the three old lab commits are obsolete (see
  `CHANGES.md`). No history was rewritten.
- Branch model, install instructions and the sync script are in `README.md`.
- Off-board check: `pip install -e .` in a fresh Python 3.12 venv works and
  `import qick` succeeds without `pynq` (measured here).

### Found while setting up

- `firmware/testbench/qick_testbench/soccfg.json` is stale. It was written by
  library 0.2.367, and `print(QickConfig(path))` with 0.2.450 raises
  `KeyError: 'dac_power'` in `QickConfig.description()` (measured here, after
  the expected version-mismatch warning). Not yet checked whether the
  testbench itself still runs with it.
- The repository has no tests that run without a board. The only CI test is
  `test_zcu111.yml`, which runs the demo notebooks on a self-hosted ZCU111.

### Candidate first projects (not started)

- An off-board test suite: build and compile programs against saved
  configurations for each board and compare with known-good output. This would
  let changes be checked on any machine and in ordinary CI.
- Refresh or regenerate the stale testbench configuration above.

## 2026-12-13: board server QICK <-> RISC-Q switch (lab/riscq-switch)

- Branch from `lab/box-detect`: its `qick/boardserver/` is identical to
  `lab/qick2-top`'s (the newest board-server code), without the QICK II work.
- `load_image(kind='riscq'|'qick')`, the supervised RISC-Q child, the
  personality record and name-server entries: `slab/notes/riscq-switch.md`.
- Measured here (offline): 226 tests pass (`test_boardserver`, `test_rfbox`,
  `test_box_detect`, new `test_riscq_switch` with fake child / fake registry and
  a stand-in `riscq.board.server` run as a real subprocess).
- Found: `qick.boardserver` has no Pyro or name-server code at all, so the QICK
  name-server entry is only made when `ns.qick_uri` is configured.
- RF-board pins vs RISC-Q constraints: no pin overlap; risk is the unused-pin
  default (from memory: weak pull-down) taking the bias switch and bias-DAC
  clear low and asserting two chip selects. Details and the read-back list in
  the note. Nothing run on a board.


## 2026-12-20: qick-serve: AVTT check, image kinds, bundles and run entries, proxy

- Branch `lab/qick-serve-v1` (from `lab/riscq-switch`). Features ported as
  ideas from the abandoned `qick.serve` package (`lab/qick-serve`) into
  `qick.boardserver`; nothing of the old package is imported. Protocol: the
  "qick-serve additions" section of `slab/notes/board-server-protocol.md`.
- DAC_AVTT: refusal before anything is touched (no RF procedure, no idle);
  `allow_avtt` lets `QickSoc` change the rail as before. Choice: a
  fabric-only image (kind not `tproc`) whose rail differs is refused even with
  `allow_avtt`, because `pynq.Overlay` never changes the rail.
- Image kinds: every non-tproc kind (including `riscq`) is programmed as plain
  fabric; the RISC-Q personality switch stays as it was and separate.
- Runs: one subprocess per request, exclusive like a load (`begin_exclusive`
  gained `info` and `ignore_label`: the caller's own queued jobs do not block
  and run after). Output files are sent after the board is released, as
  numbered `run_output` frames (4 MiB), then `run_done`. `cancel` with the run
  id stops a run. The job queue and chunk stores were not reused (built
  around tProc rounds and acks).
- Proxy: `call` with an allow-list file; changing calls take the board
  exclusively for the call. "Held by another client" = another client's
  queued job, a running job, a run, a load; no reservation request.
- Measured here (offline, fake board only): `test_boardserver.py` 81 -> 116
  tests, `test_riscq_switch.py` 18 unchanged, all pass. Nothing run on a
  board; `read_dac_avtt()` and the `pynq.Overlay` path are untested.
- Later the same day: on PYNQ 2.7 a run's process could not see the server's
  load. PYNQ 2.7's `Device` falls back to a private PL server per process
  when no global one serves the device (`pynq/pl_server/device.py`
  `Device.__init__`; the stock `pl_server` service serves only the XRT
  device), so `PL.bitfile_name` is empty in the child and a test downloads
  again (new converter latencies, new readout phase). The server now passes
  `QICK_SERVE_LOADED_*` (store paths, sha256, load id) in the run's
  environment when it loaded the image itself; the test compares sha256 with
  its build and sets its own process's PL record (`Device.reset`) before
  constructing with `download=False`. Chosen over a shared PL server (would
  change PYNQ's behaviour for every process on the board, and a stale socket
  breaks later ones) and over bypassing `Overlay.is_loaded` (would leave the
  record empty for drivers that read `PL.*`). 389 -> 390 tests, all pass.
## 2026-12-06: first board run of the line-2 candidate image (standard-zc)

- Start-slip fix (upstream log B29) and DAC dither stage (B9) both pass on a board in the candidate next line-2 default: no slipped start in 112, floor gone with 9-bit dither, noise unchanged, an ordinary resonator sweep equal in shape to stock.
- A reported "integrated readout fault" was a false alarm: the test read raw accumulated values, which skip the library's correction of the weighted buffer's constant offset (B31); at small signal the offset is as large as the signal. Lesson: say in the library that raw reads of a weighted buffer are uncorrected.
- Latency did not move with the crossing fix (0.15 ns), against a simulated 2 ns. Open. The lab images share about 15 ns of extra latency against stock that is not in the generator, the stage or the crossing.
- Not yet run: the library defaults decided today (dither on for RF, free-running phase reference, explicit grid padding), the explicit time-zero phase reference, and the line-1 image.
- Build tooling: a failed build left processes holding the build lock, so the line-1 rebuild sat queued for nine hours while reported as running. New launcher and waiter on the build branches.

## 2026-12-11: QICK II U2 image re-run with the fixed library

The U2 image (UID 0xCAB6AB05) re-run on BF1 with `lab/qick2-top` db1f467f, the library fixes made after the 12-06 run (multi-tone readout set written in the sweep, readout window time, RF In settle, q2t05 and q2t08 fixes), with no board-side patches. Every test that failed or errored on 12-06 for library reasons now passes:
- q2t05 short (2 us readout) and long (4 us, presum 16): 800 of 800 accepted (long errored on 12-06).
- q2t06 Rabi and resonator spectroscopy: counts complete, no late entries, no saturation.
- q2t07 transfer with DAC output options: passes (failed on 12-06 with empty rows). The sign-dependent step at 6809.4 MHz is present (+19 codes); the options change it: offset 64 removes it, an 8-bit dither nearly so, offset 0 or 8192 and 14-bit rounding do not.
- q2t08 start slip at amplitude 0.5: one phase cluster in every start, 0 of 160 at the slip step. At amplitude 0.05 it fails only on signal-to-noise (tolerance wider than half the slip step), with no slip seen; same as 12-06.
- RF In settle worked every time (first capture about 21 LSB, settled about 390 by the third).

## 2026-12-12: QICK II candidate-B generator against the stock generator on a board

Image `2026-11-30_standard-sgb` (the lab standard design with `axis_sg_b_v1` on generator 0) against r31 (same design, stock `axis_signal_gen_v6` on generator 0), library 0.2.450.2, one load each on BF1. The new generator matches the old one on everything measurable here; it does not beat it:
- resonator sweep through generator 0: same shape and scale within load-to-load scatter;
- linearity, no dither: both have the small-gain floor (the new generator's floor is slightly lower at registers 1-2 only, the same from 4 up); at the large end both within +0.1 to +0.5 % of linear;
- start coherence: no hard slips on either; partial counts (12 and 6 of 84) are within the load-to-load spread seen before;
- spurs: not measurable through the fridge (noise floor 17-20 dB below the carrier); needs a loopback or longer integration.
So on hardware the new generator's case rests on what it costs and enables (fewer DSP per channel, sample-resolution timing, chirps, absolute-time phase), not on output quality, which is the same. The small-gain floor is in the DAC, so it needs the dither stage with either generator.

