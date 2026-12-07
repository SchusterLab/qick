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

## 2026-12-07: mixer NCO word one step off (B38; `lab/line1-next`)

Two `feat/` branches from `upstream/main` (b2abda7b), merged here; not run on a board.
`feat/lib-mixer-freq-word` is the fix; `feat/lib-mixer-word-readback` adds a check for
operators. Tests: `slab/line1/tests/test_mixer_freq_word.py`, 32 new; the suite is 60 passed.

**What goes wrong.** A generator with a digital mixer (the converter's fine-mixer NCO, a 48-bit
frequency word, one step = fs/2^48) can get a word one step off the one the library computed.
`calc_mixer_freq()` rounds the mixer frequency to a multiple of fs/2^48; the xrfdc driver
(`XRFdc_SetMixerSettings`) folds it into the first Nyquist band, negates it in an even zone, and
computes `(s64)(Freq * 2^48 / SamplingRate)` in double precision. The cast truncates, so a
result a hair under the integer loses a step. In an offline model of that arithmetic, with the
library's own `calc_mixer_freq()` on random frequencies within +-9 GHz, the share of wrong
words is 15-47 % at 2457.6, 4915.2, 6881.28, 9584.64 and 9830.4 Msps, with the driver's
sampling rate formed as it is from the HWH file or the PLL dividers, and about half at every
rate once that double is 1-4 ulp off the library's. At 3072 and 6144 Msps it is 0 when the
two doubles agree (fs/2^48 is exact in binary there).

**How to recognise it in data.** A frequency-matched readout of that generator shows a phase
that drifts linearly in time at exactly fs/2^48 Hz, i.e. 360 * fs/2^48 degrees per second:
2.44e-5 Hz (0.53 deg/min, 32 deg/h) at 6881.28 Msps, 3.41e-5 Hz at 9584.64 Msps, 8.7e-6 Hz at
2457.6 Msps. The drift appears over wall-clock time while the NCO keeps running (the library
does not rewrite or reset the mixer when the next program asks for the same frequency). It is
present at some mixer frequencies and absent at others; for a given mixer frequency, sampling
rate and Nyquist zone it is the same every time (same sign, same rate), across program loads
and reboots. It does not depend on temperature, cables or the clock reference: the slope is
exactly one NCO step, not a drift that varies. A thermal or reference-clock phase drift is
neither exactly linear nor equal to fs/2^48. Changing the mixer frequency by one readout-matched
step and back is a quick test: the slope appears or vanishes, or changes sign.
With the readback branch: `soc.rf.check_mixer_word(soc['gens'][ch]['dac'])` returns the word
in the converter, the intended one, and `error_steps` (0, or +-1 with the bug).

**The fix.** `RFDC.set_mixer_freq()` computes as an integer the word the driver would set in
exact arithmetic (folded, negated in an even zone), and hands the driver the in-band value
(n + sign(n)/2) * fs/2^48, so the driver neither folds nor negates and its truncation lands on
n with half a step of margin. The cache, `get_mixer_freq()`, the log, and the program's
`rounded`/`setval` keep the intended frequency. A first version that added the half step to the
unfolded value failed in the same model at large |f| (about a third wrong at 2457.6 Msps within
+-9 GHz with the rate 4 ulp high): far from the band half a step is a few ulp, and each fold
adds a rounding. Remaining case: a word of exactly +-2^47 (mixer at exactly +-fs/2 modulo fs)
is right only if the driver's sampling-rate double equals the library's; a warning is logged.
Costs: no extra xrfdc call for a mixer frequency inside the first band; one `get_nyquist()`
(on this line a hardware read, about one xrfdc call) when it is outside, only when the
frequency changes; a Gen1/2 RF-ADC also reads its calibration mode.

**Workaround on an unfixed library.**
- Calling `soc.set_mixer_freq(ch, value)` by hand with an offset value does set the right word,
  but it does not last: the library's cache then holds `value`, and the next program load
  (`config_all()`, which `acquire()` runs every time) calls `set_mixer_freq(ch, setval)`, finds
  `setval != value`, and writes `setval` again (the wrong word, with an NCO phase reset). So a
  hand call is undone by every `acquire()`/`run()` of a program that declares that mixer.
- What lasts: change the value the program hands over. After the program is built and compiled
  (`prog.compile()` if `binprog` is still None), replace each mixer's `setval` with the driver
  value; `rounded`, which the readout matching uses, stays as it is:

  ```python
  import math
  def driver_value(setval, fs, nqz):
      n = round(setval * 2**48 / fs)
      if n < -2**47 or n > 2**47:          # the driver folds, and negates in an even zone
          n = (n + 2**47) % 2**48 - 2**47
          if nqz == 2 and n != 0:
              n = -n
      if n == 0:
          return 0.0
      if abs(n) == 2**47:                  # exactly +-fs/2: not fixable this way
          return setval
      return (n + math.copysign(0.5, n)) * fs / 2**48

  for ch, cfg in prog.gen_chs.items():
      if cfg.get('mixer_freq') is not None:
          mf = cfg['mixer_freq']
          mf['setval'] = driver_value(mf['setval'], soc['gens'][ch]['fs'], cfg['nqz'])
  ```

  `fs` is the DAC sampling rate in MHz (halve it for a DAC in a half-bandwidth IMR datapath
  mode). The cache then holds the driver value, so later loads of the same program skip the
  write; a program built without the patch writes the wrong word again. Do not use this
  together with the fixed library (it would offset twice).

Board check (to confirm the bug and the fix): on the unfixed library, pick a mixer frequency
whose word the model says is truncated, run a frequency-matched loopback for an hour, and fit the
phase slope (expect +-fs/2^48 Hz); then with the fixed library, `check_mixer_word()` gives 0 and
the slope is gone. Also `check_mixer_word()` on a frequency in the second zone of a DAC set to
`nqz=2`, to confirm the negation is modelled right on hardware.
