# Line 1 notebook

Running log for the line-1 branches (`lab/line1-*`). The fork's main notebook is
`slab/NOTEBOOK.md` on `main`.

## 2026-12-07: small library fixes (`lab/line1-next`)

Branched from `lab/line1-dither`, which is left as it is because an image built from it is
waiting for its board run. Six `feat/` branches from `upstream/main` (b2abda7b, the base of the
earlier line-1 fixes), merged here. Nothing below has run on a board.

Tests: `slab/line1/tests` went from 16 passed to 28 passed (12 new). Against the library of
`lab/line1-dither` the new file gives 7 failed, 5 passed: the 5 passing pin behaviour that is
meant not to change (SPI select idle level, nested card select, cache use in `set_nyquist` and
`set_dac_curr`, both PLL references on together). `test_vivado_job.sh` still passes.

- **B36** `DacRfCard216.disable_all()`: the names are fixed, and the write now happens with the card
  selected, as every other expander access does; without that the fixed names would write to no
  card.
- **B35** vendored clock helper: two attribute names. Importable offline with a stand-in for
  `cffi` (used only inside `spidev` functions); `configure(download=False)` with register writes
  captured.
- **B7** readout links: the same rule as the box-detection driver on `lab/box-detect`
  (`qickbox.py`, `_link_channels`), readout part only; the generator link is unchanged.
- **B25** chip select at start. PG153: SPISSR is active low, reset all ones; SPICR resets to
  0x180 (manual select and transaction inhibit set); in manual mode the register appears directly
  on the ss outputs, and the manual-select bit takes effect when the core is master and enabled.
  So `SPI_SSR = 0` asserts every select bit once `config()` has enabled the core. In the RF-board
  block design the outputs go straight to pins (`ss_o`; `ss_t` unused): `attn_spi` ss to PE43705
  LE, `filter_spi` and `bias_spi` through `qick_vec2bit` to SEL0..2 plus CSn or SYNCn. The PE43705
  data sheet loads the shift register "while LE is held LOW", then LE goes high and low again to
  latch, so 0 is the correct idle level on the attenuator bus; 0xff there would make the pulse in
  `send_m(cs_t="pulse")` edge-free and lose every attenuator write. On the filter and bias buses
  0 means device 0 selected (CSn/SYNCn low) from `config()` until the first device object writes
  0xff; no SPI transfer happens on those buses in between, and no card is selected on the card
  bus. Decision: code right, comment wrong; comment fixed. A board check would scope CSn and SYNCn
  at start: a short low level with no SCLK edges.
- **Card-bus lock**: `threading.RLock` in `BoardSelection`, held inside `enable_context()`. The bias
  bus has no card select and is not covered; `rfb_set_bias` from two threads can still interleave
  its select writes. The lab line's version (`lab/board-state`) locks per bus at the `rfb_*` methods;
  this one is independent of that module.
- **Converter getters**: the xrfdc driver's `XRFdc_GetNyquistZone` and `XRFdc_GetOutputCurr` only
  read registers, so the getters read live. `XRFdc_GetMixerSettings` computes the frequency from
  the NCO registers (folded into the first Nyquist band, quantised) and unfolds it using the
  driver's per-process copy of the last requested frequency, so a live read would not return what
  `set_mixer_freq()` was given; the mixer getters keep the cache. The setters keep using the cache
  to decide whether to skip a write: the class docstring gives about 8 ms per xrfdc call, and
  `set_nyquist`/`set_mixer_freq` run for every generator at every program load.

B37 (not fixed, waits for a board check):
- (a) Attenuator resets with the card deselected: settled by the source that they are *sent*
  deselected. `DaughterCard216.__init__` runs inside the card-select context in `_rfb_config`;
  each RF chain's constructor writes 31.75 dB to its attenuators, then `init_filter()` opens and
  closes a nested context, whose exit deselects the card. So on an RF Out card the attenuators of
  channels 1-3, and on an RF In card those of channel 1, are written with no card selected.
  Whether that loses them is not settled by the source: the PE43705 takes a 3-bit address
  (A0-A2) and the library uses addresses 0-7 on every card, so the attenuator lines must be
  gated per card on the board, which would make a deselected write reach no card. The data sheet
  says the part powers up at 31.75 dB, so the loss would show only when a new `QickSoc` follows a
  run that set lower attenuation. Board check: set an attenuator of channel 1-3 low, re-create the
  object, measure the path loss.
- (b) Expander default bit order: settled by the source that `SwitchControl.add_MCP()` and
  `GpioMCP23S08.set_bits()` disagree. `add_MCP` shifts left before adding each entry, so entry 0
  of `GPIO_OUTPUTS` lands on bit 3 and entry 3 on bit 0; `set_bits` (used by every enable and
  disable) puts entry i on bit i. The only card where it matters is DC In (`PD0`, `PD1` default
  1): the start-up write is 0x0C, so PD0/PD1 are low and bits 2-3 (not connected) are high,
  against the comment "power-down all outputs by default". The same rule applies to the ZCU111
  RF board V2 (`RFQickSoc111V2`), whose first expander has `RF2IF5V_EN0-3` (default 0) then
  `RF2IF_PD4-7` (default 1): it is written 0x0F, the enables high and the power-downs low, the
  opposite of the declared defaults. Which order matches the board's
  wiring is not in the source; `set_bits` is the one exercised in use. Board check: read OLAT of
  a DC In card's expander after start (0x0C today; 0x03 if the defaults were written as meant).
