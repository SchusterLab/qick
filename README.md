# Demonstrations for the library fix pull requests

Each folder holds one self-contained script that runs offline on a PC (no
board, no pynq: the hardware modules it needs are replaced by small stand-ins,
listed at the top of each script). It imports the library from the checkout
you give it, so the same script shows the problem on an unmodified checkout
and its absence on the fix branch:

    python <folder>/demo.py /path/to/qick-checkout      # prints a VERDICT line

The fix branches are one commit each on public `main` b2abda7b, named
`slab/lib-<topic>` in this repository; `<topic>` mostly matches the folder name.
This branch holds only these scripts and is not meant to be merged.

| Folder | Fix branch | What it shows |
|---|---|---|
| `ad5781-set-volt/` | `slab/lib-ad5781-set-volt` | BiasAD5781.set_volt() raises TypeError, so the ZCU111 RF board classes |
| `feedback-stale-read/` | `slab/lib-read-input-doc` | Read_input() and the tProc input's "new data" flag. |
| `final-delay-doc/` | `slab/lib-final-delay-doc` | With a short final_delay, the first timed entry of every shot after the first is scheduled |
| `final-delay-warning/` | `slab/lib-final-delay-warning` | With a short final_delay, the first entry of each later shot is scheduled before the tProc can push it. |
| `gain-rounding-option/` | `slab/lib-gain-rounding-option` | Pulse gains are truncated toward zero when converted to the gain register. |
| `gpiochip-by-label/` | `slab/lib-gpiochip-by-label-v2` | Board_utils.set_dac_avtt() and control_fan() address the ZCU208/ZCU216 port expander |
| `ipq-dac-pll-ref/` | `slab/lib-ipq-dac-pll-ref` | In the vendored ipq_pynq_utils, ZCU208Board.configure() switches the CLK104's ADC PLL |
| `mixer-freq-word/` | `slab/lib-mixer-freq-word-v2` | Mixer NCO word one step off: offline demonstration against a QICK library checkout. |
| `phrst-mixer-nco/` | `slab/lib-phrst-doc`, `slab/lib-phrst-mixer-warning` |  Phrst on a generator that uses the RF-DAC mixer`, `or on a readout matched to one. |
| `readout-length-zero/` | `slab/lib-readout-length-min` | Readout length that rounds to 0 samples is accepted; the buffer then opens a 2**32-sample window. |
| `readoutconfig-in-window/` | `slab/lib-readoutconfig-in-window` | A readout configuration sent while that readout's window is open is accepted silently. |
| `reset-before-arm/` | `slab/lib-reset-before-arm-v2` | AcquireMixin.prepare_round() arms the readout buffers before it resets the tProc, so a |
| `rfb-card-bus-lock/` | `slab/lib-rfb-card-bus-lock` | On the ZCU216 RF board, a daughter-card access is "select the card, then talk SPI to it" |
| `rfb-card-select-and-expander-order/` | `slab/lib-rfb-nested-card-select` | RF-board (ZCU216 QICK box) start-up writes. |
| `rfb-dacrf-disable-all/` | `slab/lib-rfb-dacrf-disable-all` | DacRfCard216.disable_all() (ZCU216 RF board, "RF Out" daughter card) uses the RF In card's |
| `rfb-filter-bw-none/` | `slab/lib-rfb-filter-bw-none` | RF-board filter: a lowpass/highpass/bypass request through a chain's set_filter() raises TypeError. |
| `rfb-readout-tile-link/` | `slab/lib-rfb-readout-tile-link` | RFQickSoc216V1 (ZCU216 QICK box) links a readout on ADC tile 0 to another readout's |
| `rfdc-live-getters/` | `slab/lib-rfdc-live-getters-v2` | Do RFDC.get_nyquist() and RFDC.get_dac_curr() report the converter's current setting, or a stale cache? |
| `sg-v6-envelope-half-scale/` | `slab/lib-envelope-half-scale-doc` | Envelope pulses reach half the amplitude of const pulses. |
| `spi-ssr-comment/` | `slab/lib-spi-ssr-comment-v2` | What does the qick `spi` driver write to the slave-select register at start, and what do the devices see? |
| `streamer-overrun/` | `slab/lib-streamer-overrun` | DataStreamer misses accumulated-buffer overwrites. |
| `sweep-step-doc/` | `slab/lib-sweep-step-doc` | A swept frequency step is rounded down to the generator/readout matching grid. |
| `trigger-rearm-warning/` | `slab/lib-trigger-rearm-warning` | A readout trigger that comes too soon after the previous window is accepted silently. |
| `weighted-buffer-default-weights/` | `slab/lib-weights-doc` | With no weights declared, a weighted readout buffer multiplies the signal by -0.5j, not by a positive real. |
