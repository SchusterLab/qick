# Board state: reading the configuration of the board's peripherals

Branch `lab/board-state` (from `lab/zc-cdcsync`). Library only: no firmware change. Module `qick.board_state`,
methods on `QickSoc`. This is the read side. Writing and restoring are not part of it.

## What it is for

The lab head asked for read and write access to every configuration register of the clocks and the other
peripherals on the board, from the Python library (not from the sequencer). The lab rule is that nothing
changes a program or a setting silently, and what is set must be visible. This first step only reads.
It also records what the library itself writes, so that a setting nobody can read back is at least
visible as "last written by this process" or "unknown".

## Interface

Each method takes and returns plain data (dicts, lists, numbers, strings). They work the same on the board,
through today's Pyro proxy and through any later remote layer. With `REQUIRE_EXPOSE = False` (`qick/pyro.py`),
Pyro exposes every public method of the registered `QickSoc`, and pickles the results. No method depends on
the proxy.

| Call | Returns |
|---|---|
| `soc.board_devices()` | The registry. For each device: part, generic bus path, whether present, and per register its address, access (`rw`/`ro`/`wo`/`action`/`derived`), read-back class and write-effect class. It reads nothing from the devices. |
| `soc.reg_get(device, name_or_address)` | One register: `value` plus `provenance`, `readback`, `effect`. An int or a `'0x..'` string selects the register by address. |
| `soc.state_dump(devices=None)` | Every register of every device, or only the devices named or starting with the given prefixes (`'rfb.'`). Also returns `init_writes()`, the library version and the firmware timestamp. |
| `soc.state_diff(a, b)` | `changed`, `cannot_compare`, `only_in_a`, `only_in_b`, `same`. Also available as `qick.board_state.state_diff`, which needs no board. |
| `soc.init_writes()` | The writes made while the board object was being constructed, in order. |
| `soc.clock_chip_read_ids()` | Opt-in bench test (see "Clock chips"). Nothing calls it. |

Classes:
- Read-back: `live` (from the device), `hw_copy` (a register holding the last value written, e.g. an AXI GPIO
  output register), `shadow` (software: what this process wrote), `none`.
- Write effect: `harmless`, `outputs`, `clocks`, `resets_state`.
- Provenance of a returned value:
  - `hardware`: read now.
  - `shadow`: comes with `last_write` (when, by construction or by a library call, and whether the card was
    selected).
  - `cache`: a library cache. `live` holds a fresh read and `agrees` says whether the two match; `stale: True`
    if they don't.
  - `unknown`: comes with `reason`.

A returned value is never a bare number. Items that cannot be read appear in the dump as `unknown` with the
reason; they are not left out.

`state_diff` compares only values read from hardware, plus the fresh reads of cache items. Items that are a
shadow or unknown on either side go to `cannot_compare`, with both provenances and values. Equal shadows are
not counted as equal state: a shadow is what this process sent, not what the chip holds.

## Coverage per device

| Device (names) | Registers | Read-back | Notes |
|---|---|---|---|
| RF-DAC blocks `rfdc.dac.<blk>` | MixerSettings, QMCSettings, CoarseDelaySettings, NyquistZone, DecoderMode, OutputCurr, InvSincFIR, IMRPassMode, InterpolationFactor, DataPathMode, FabWrVldWords, EnabledInterrupts, BlockStatus | live (xrfdc getters) | Plus `cached:nqz`, `cached:mixer_freq`, `cached:mixer_scale`, `cached:output_curr`, `cached:decoder_mode`: the library cache, checked against a fresh read. Mixer frequency tolerance 1e-6 MHz. |
| RF-ADC blocks `rfdc.adc.<blk>` | MixerSettings, QMCSettings, CoarseDelaySettings, NyquistZone, DSA, Dither, CalibrationMode, CalFreeze, ThresholdSettings, DecimationFactor, FabRdVldWords, EnabledInterrupts, BlockStatus | live | `CalCoefficients` is listed but not read (see below). Cached nqz, mixer freq and scale are checked. |
| Converter tiles `rfdc.dactile.<i>`, `rfdc.adctile.<i>` | PLLConfig, PLLLockStatus, ClockSource, FabClkOutDiv, TileState | live | `cached:fs`: the sample rate in soccfg (read once at construction) is checked against PLLConfig. |
| Clock chips `clk.lmk`, `clk.lmx` | `program` | shadow | Records the register-file words xrfclk was asked to write: chip, frequency key, number of words, sha256 of the words and of the file's words, the words the library patched (index, file value, written value), the device count xrfclk found, and the file name and its sha256 when it can be identified. For the LMK it also records `readback_setup`: what the written words set up for SPI read-back. If this process has not programmed the clocks: `unknown since start`. |
| Bias DACs `rfb.bias0`-`7` (DAC11001) | DAC_DATA, CONFIG1, DAC_CLEAR_DATA, STATUS, CONFIG2 | live | TRIGGER is an action register and is not read. `decoded:setpoint_v` is the setpoint, not a measured output. |
| Bias switch `rfb.bias_switch` | `ch1_data` (SWEN) | hw_copy | AXI GPIO output register |
| Card GPIO expanders `rfb.card0`-`7` (MCP23S08) | all 11 | live | INTCAP is not read: reading it clears a pending interrupt. `decoded:card_id`; `decoded:power` gives the named power nets from OLAT, using the bit order `set_bits()` uses. A slot with no recognised card is present=False, and its registers are unknown. |
| Filters `rfb.dac<p>.filter`, `rfb.adc<p>.filter` (ADMV8818) | the 7 the library names | live | `decoded:filter` gives hpf/lpf steps as `rfb_set_*_filter_raw()` takes them (-1 = bypass). It is unknown for a switch word the library never writes, e.g. the power-on 0x00. |
| Gain amplifiers `rfb.adc<p>.vga` (LMH6401) | 5 | live | `decoded:gain_db`, plus a power-down flag |
| Step attenuators `rfb.dac<p>.attn1/2`, `rfb.adc<p>.attn` (PE43705) | ATT | shadow | Unknown if not written by this process. Also unknown if the last write went out while its card was not selected (see the first finding). |
| FPGA GPIO `fpga.rfb_gate`, `fpga.fw_uid`, `fpga.clk104_mux`, `fpga.brd_sel` | channel data registers | hw_copy / live | Only blocks present in the image are listed. |
| `board.dac_avtt` | `rail_voltage` (power monitor), `select_line` | live / none | The select line is not read: `read_gpio()` switches the line to input. |

Not covered: the ZCU111 RF board (its devices are not in the registry; its accessors take the same locks),
the generic SocIP register dump (audit section 5), the ZCU216 I2C devices the library does not use, and the
ADMV8818 registers the library does not name (the full map is not in the repository).

## Construction record and shadows

- The chip drivers in `qick/drivers/hardware.py` report each register write after it is sent, through
  `_note_write()`. A `_lab_observer` that the RF-board configuration attaches to its three SPI buses receives
  them. A failure in the record only logs a warning; the write itself is unchanged.
- `BoardSelection` keeps the card it last selected (`selected`), so every write records which card was selected
  when it went out.
- Construction also records:
  - the DAC_AVTT change and the bitstream download;
  - clock programming, sample-rate overrides, decoder modes set by `dac_decoder_mode`, the dither turned on at
    start;
  - the RF-board gate enable, the SPI controllers' configuration, the bias switch, the ADC tile restarts and
    the interrupt clear.
- The construction sequence itself is unchanged.
- At the end of construction the log gets one INFO line: how many writes, by effect class, and how many
  attenuator writes went out with their card not selected.
- Not listed: per-transfer housekeeping of the SPI controllers (`SPI_SSR` idle writes), the card-select writes
  themselves, and the expander reads used to identify the cards.

## Bus locks

`soc._bstate.locks` holds one re-entrant lock per bus: `rfdc`, `clock_spi`, `card_bus` (daughter-card SPI plus
card select), `attn_bus` and `bias_bus`. `hold(*names)` takes them in a fixed order.
- The new reads hold the right lock for the whole select/transfer/deselect sequence.
- The existing soc-level accessors that are pure wrappers now take them too: `rfb_set_gen_rf/dc`,
  `rfb_set_dac_rf/dc`, `rfb_set_ro_rf/dc`, `rfb_set_adc_rf/dc` (card and attenuator buses),
  `rfb_set_*_filter*` (card bus), `rfb_set_bias`/`rfb_get_bias` (bias bus).
- Calls on driver objects directly (`soc.dac_chains[i].set_filter(...)`) bypass the locks. They are local only;
  the proxy cannot reach them.
- The existing RFDC setters do not take the `rfdc` lock.

## Reads that are safe, and the ones left out

- Card-bus reads select the card, send read frames and deselect, as the library's existing card accesses do.
- The DAC11001 read is two frames. The second is an all-zero frame, which the chip takes as a write of 0 to its
  NOP register (address 0). This is how `rfb_get_bias()` has always read.
- Reading an MCP23S08's GPIO register clears a pending interrupt condition. The cards do not use interrupts.
  INTCAP is not read.
- Not read:
  - the ADC calibration coefficients: whether `XRFdc_GetCalCoefficients` writes a coefficient-select register
    was not checked; `get_adc_cal()` still reads them on request;
  - the DAC_AVTT select line: the only line read the library has switches the line to input;
  - the DAC11001 trigger register.
- The xrfdc getters are treated as pure reads. That was not checked against the driver source.

## Clock chips

Hardware read-back is not implemented. The board wiring has not been checked: the I2C-SPI bridge's MISO, what
the `clk104_gpio` select (`CLK104_CLK_SPI_MUX_SEL`) routes, and which LMK pin carries read-back data.

`clock_chip_read_ids()` is the opt-in first bench step:
1. It finds the LMK04828's SPI device by its sysfs `compatible` string.
2. It opens `/dev/spidevB.C`. If that device is absent it does nothing: it never binds drivers.
3. It sends read frames for 0x003-0x006 and 0x00C-0x00D and compares the replies with the vendored default dump
   (`lmk04828b_regdump_defaults.txt`: 0x06, 0xD0, 0x5B, mask revision not checked, 0x51, 0x04).
4. It reports the `clk104_gpio` value as it finds it.

It writes no chip register and does not touch the mux select.

If read-back turns out not to work, enabling it needs a configuration write, which is not done here:
- **LMK04828:** in 3-wire mode, data comes back on SDIO. `SDIO_RDBK_TYPE` (0x149 bit 6) selects open drain or
  push-pull. In 4-wire mode (`SPI_3WIRE_DIS`, 0x000 bit 4), one of CLKin_SEL0/1 or RESET (mux value 6) or
  Status_LD1/2 (mux value 7) must be an output muxed to "SPI readback". The shadow's `readback_setup` says which
  of these the last written words set. Changing any of them is a clock-chip write, effect class `clocks`.
- **`clk104_gpio`:** changing the select is an FPGA write, but on the clock board it may reroute the bridge.
- **LMX2594:** read-back comes out on MUXOUT only while `MUXOUT_LD_SEL` (R0 bit 2) = 0. Clearing it replaces
  the lock-detect output and is a write. The LMX has no ID registers.
- **Bench sequence:**
  1. Run `clock_chip_read_ids()` as is.
  2. If the result is inconclusive, look at `readback_setup` and the schematic before any write.
  3. Any write needs the converter PLL lock status watched, and a bitstream reload after it, as the library
     already does after programming the clocks.

## Findings while reading the code (not in the audit, or different from it)

1. **Attenuator writes at construction go out with the card deselected for most channels.**
   - What happens:
     - `FilterChain.init_filter()` opens its own `enable_context`, and on exit it deselects the card. It runs
       inside the card constructor's `enable_context`.
     - So after channel 0's filter is initialised, the card is deselected. The construction writes of
       31.75 dB to the attenuators of channels 1-3 of an RF Out card, and channel 1 of an RF In card, are
       sent with no card selected.
   - On the board:
     - The attenuators on every card share addresses 0-7, so the latch must be gated by the card select.
       That is inferred from the addressing, not checked on the wiring.
     - If it is gated, those attenuators are not reset at construction: they keep whatever they had. The
       audit says every attenuator is reset.
   - In this branch: the shadow marks them `unknown`, and `init_writes()` gives `card_selected: False`.
   - Same in upstream.
2. **`SwitchControl.add_MCP()` writes the construction defaults in reverse bit order.**
   - What happens:
     - It shifts left before adding each output's default, so output 0 lands on the highest bit.
       `GpioMCP23S08.set_bits()` uses bit = output index.
     - On a DC In card (`[PD0 = 1, PD1 = 1, None, None]`) construction writes 0x0C: pins 2 and 3 (not
       connected) high, PD0 and PD1 low.
   - On the board: if the pins are as `set_bits()` assumes, the DC In channels start powered up, not powered
     down as the code's comment and the audit say.
   - Cards not affected:
     - RF Out, RF In and DC Out are symmetric (all defaults equal).
     - On the ZCU111 RF board v2 the first expander (`RF2IF5V_EN0-3 = 0`, `RF2IF_PD4-7 = 1`) would start
       with the four 5 V enables on and the power-downs off.
   - Unverified on hardware. Same in upstream.
3. `DacRfCard216.disable_all()` names nets of the RF In card (audit 3.3, confirmed). Nothing calls it.
4. The audit lists "MCP23S08 power enables, LMH6401 gain, attenuators, bias" as rewritten on every
   construction. That holds for the bias DACs, the expanders' direction and outputs, the LMH6401 gains and the
   filters' SPI configuration. For the attenuators see finding 1.

## Start-up: `board_reset` and `reset_board()`

Second commit on the branch, separate from the read side so either can be reverted alone.

`RFQickSoc216V1(bitfile, board_reset=False)` is the new default: creating the object leaves the RF board's
devices as they are. `board_reset=True` makes upstream's start-up writes unchanged. `soc.reset_board()` makes the
same writes on demand, under the card, attenuator and bias bus locks, and returns the list of writes it made.
Any other value of `board_reset` is an error. A plain `QickSoc` has no RF-board devices and does not take the
argument.

### What the start does in each mode

| Step | `False` (default) | `True` (upstream) | Why |
|---|---|---|---|
| Bias DAC (DAC11001) | reads CONFIG1; if it holds a value a library writes (0x004E00 here, 0x000E00 on the line-3 branches) nothing is written and the setpoint is kept | CONFIG1 0x4E00, then 0 V | convenience reset |
| Bias DAC in its power-on state (CONFIG1 0x004C80) or an unknown one | configured and set to 0 V, WARNING per DAC | same as above | decision: see hazards |
| Bias switch (SWEN, `bias_gpio`) | not written; read and reported | closed | convenience reset |
| Card expander (MCP23S08) pin directions | read; written only if they are not 0xF0 | written (also in empty slots) | needed to drive the card, see below |
| Card power outputs (amplifier enables) | not written, unless the directions were not set (then the defaults: amplifiers off), WARNING | defaults | convenience reset |
| Step attenuators (PE43705) | not written; `unknown since start` until written | 31.75 dB | convenience reset |
| Gain amplifiers (LMH6401) | not written (read back live) | -6 dB | convenience reset |
| Filters (ADMV8818) SPI set-up, CONFIG_A 0x3C | written | written | required: the SPI mode for writes and read-back; does not set a filter band |
| RF-board gate, SPI controller set-up | written | written | required: FPGA side, reset by a bitstream load |
| ADC tile restarts | made | made | kept: the code says DC-in ADCs need a restart after initial power-up, and software cannot tell whether the cards were just powered |
| Interrupt clear | made | made | required for the interrupt checks that follow |

Every write either mode makes is in `init_writes()`. The construction summary line ends with `RF board:` and the
text in `soc['board_reset']['summary']`, which names what was left as it was (with the held bias setpoints and
the switch state) and what was written. The same dict is in the config printout (`extra_description`) and in a
program's `lab_settings()['board_reset']` and `describe()`.

The lab library had no start-up handling of the bias outputs on this branch. The line-3 branches
(`lab/qick2-bias`, c519dade) add `BiasDAC11001(init=...)` with `CONFIG1_KNOWN` and `code_at_start`; this commit
uses the same names and values so the two merge, but its `'hold'` writes nothing when CONFIG1 is known, and it
keeps this branch's CONFIG1 word 0x4E00.

### The unsafe corners

- First start after the RF board powers up. A DAC11001 powers up with CONFIG1 0x004C80 and code 0, which is
  -10 V on the output once the switch closes. Leaving it would put -10 V on a bias line at the first
  `rfb_enable_bias()`, so such a DAC is configured and set to 0 V, with a WARNING (explicit decision). An
  MCP23S08 powers up with every pin an input, so the amplifier enables float; the card gets its directions and
  default outputs (amplifiers off), with a WARNING. A PE43705's power-up attenuation is not known to the library
  (it shows `unknown since start`); an LMH6401 starts at its minimum gain (data sheet; read back live).
- Start after a bitstream reload. The load resets the bias switch register to 0, so the bias outputs are
  disconnected by the load itself, not by the library. The held setpoints are reported; if any is not 0 V a
  WARNING says the switch is open and that `rfb_enable_bias()` connects them. Upstream closed the switch at
  every start, at 0 V; with `False` the user closes it, and the held setpoints appear on the outputs at once.
  Every other chip keeps its state; only the filters' SPI set-up goes to the chips.
- Remote reconnect. A client reconnecting to a running server does not construct anything, so nothing is
  written. A server restarted without a download (FPGA registers kept) finds the switch closed and the
  setpoints held, writes only the filters' SPI set-up, and logs no warning.
- The ADC tile restarts are made in every mode. They rerun the ADC calibrations, which a restart without a
  power-up does not need; whether they can be skipped then needs a board run.

### Tests

`slab/tests/test_board_reset.py` (8), with the fake box of `test_board_state.py`:
- `board_reset=True` and `reset_board()` send the same bus frames, in the same order, as `_rfb_config` of the
  read-only commit. Recorded in `slab/tests/data/board_reset_golden.json` (75 frames: card selects, bias
  switch, every chip write).
- First power-up, bitstream reload and reconnect without a download, each with `board_reset=False`.
- `reset_board()` holds the bus locks.
- `lab_settings()` and `describe()` carry the choice.

## What only a board run can settle

- Whether the attenuator latch is gated by the card select (finding 1), and the MCP bit order (finding 2).
  Read `rfb.card5` `OLAT_REG` and `GPIO_REG` after construction, and measure an attenuator's level on a
  channel other than 0 after a restart.
- AXI GPIO all-outputs channels reading back their output register (`hw_copy`).
- That each xrfdc getter in the lists exists in the installed binding and has no side effect. A missing getter
  shows up as `unknown`.
- That the filters' 0x3C configuration word keeps SDO enabled, so the reads return data.
- Clock-chip read-back (above).
- With `board_reset=False`: that CONFIG1 reads back 0x004E00 after a library start and 0x004C80 after a
  power-up, that the expander directions read 0xF0 after a start and 0xFF after a power-up, and that a bitstream
  load leaves the chips as they were.
- The time a full dump takes: each xrfdc call is about 8 ms (library comment), and there are about 400 items.

## First calls for a board operator

All read-only:

```python
soc.board_devices()                       # reads nothing
soc.init_writes()                         # what construction wrote
soc.reg_get('fpga.fw_uid', 'ch1_data')    # one FPGA register
soc.reg_get('rfb.card0', 'GPIO_REG')      # card ID and pins of slot 0 (selects the card for the read)
soc.state_dump(['rfdc.'])                 # converters only
soc.state_dump(['rfb.'])                  # RF board only
d1 = soc.state_dump(); d2 = soc.state_dump(); soc.state_diff(d1, d2)   # two dumps should agree
```

`clock_chip_read_ids()` sends frames on the clock chips' SPI. It is meant for a bench session with the
converter lock status watched, not for a first look.
