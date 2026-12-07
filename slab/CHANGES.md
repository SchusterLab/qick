# Line 1 changes relative to upstream

This branch line (`lab/line1-*`) is upstream `main` plus bug fixes, each on its own
`feat/<topic>` branch from `upstream/main`, merged here. It does not descend from the fork's
`main`, whose `slab/CHANGES.md` lists the lab fork's own differences. Check with
`git diff upstream/main HEAD --stat`.

## Merged before `lab/line1-next`

`feat/cdcsync-fixed-latency`, `feat/dac-zc-stage`, `feat/dac-dither-stage`,
`feat/tproc-held-push-reset`, `feat/tproc-dispatch-rden`, `feat/lib-reset-before-arm`,
`feat/lib-spi-wait`, `feat/lib-ad5781-set-volt`, `feat/lib-gpiochip-by-label`,
`feat/pfb-v4-vivado2024`; build tooling in `slab/line1/`. See each branch's commit message.

## Added on `lab/line1-next` (library only, not run on a board)

| Change | Branch | Files | Upstream log |
|---|---|---|---|
| `DacRfCard216.disable_all()` clears the RF Out card's own nets `RFOUT5V0_EN0/1` with the card selected (it named the RF In card's nets and raised `KeyError`). | `feat/lib-rfb-dacrf-disable-all` | `qick_lib/qick/rfboard.py` | B36 |
| Vendored `ZCU208Board.configure()` sets `RF_PLL_DAC_REF` for the DAC PLL (it wrote `RF_PLL_ADC_REF` twice). | `feat/lib-ipq-dac-pll-ref` | `qick_lib/qick/ipq_pynq_utils/ipq_pynq_utils/boards.py` | B35 |
| `RFQickSoc216V1` links readouts on ADC tiles 0 and 3 to no card (tile 0 went to the wrong card, tile 3 raised `IndexError`). | `feat/lib-rfb-readout-tile-link` | `qick_lib/qick/rfboard.py` | B7 |
| SPI driver: comment on the slave-select idle value corrected; behaviour unchanged (0 is the attenuator latch-enable idle level). | `feat/lib-spi-ssr-comment` | `qick_lib/qick/drivers/hardware.py` | B25 |
| `BoardSelection.enable_context()` holds a re-entrant lock from card select to deselect; same register writes. | `feat/lib-rfb-card-bus-lock` | `qick_lib/qick/rfboard.py` | (none) |
| `RFDC.get_nyquist()` and `get_dac_curr()` read the hardware every call; `set_nyquist()`/`set_dac_curr()` still skip from the cache. Mixer frequency and scale getters unchanged. | `feat/lib-rfdc-live-getters` | `qick_lib/qick/qick.py` | (none) |
| `RFDC.set_mixer_freq()` hands the xrfdc driver the in-band frequency of the intended NCO word plus half a step, so the driver's truncation cannot land one step (fs/2^48) low; cache, getters and program values keep the intended frequency. | `feat/lib-mixer-freq-word` | `qick_lib/qick/qick.py`, `qick_lib/qick/helpers.py`, `qick_lib/qick/qick_asm.py` (docstring) | B38 |
| `RFDC.get_mixer_word()` reads the NCO word registers; `check_mixer_word()` compares them with the intended word. Not on the program-load path. | `feat/lib-mixer-word-readback` | `qick_lib/qick/qick.py` | B38 |

Tests: `slab/line1/tests/test_lib_fixes.py` (offline stand-ins for pynq, xrfdc, xrfclk, cffi
and the daughter-card bus); `slab/line1/tests/test_mixer_freq_word.py` (a model of the driver's
mixer arithmetic).
