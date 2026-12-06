# Per-pulse dither in firmware (design, not built)

This is the firmware version of `dac_dither='auto'`. The library version (`slab/notes/dac-zero-crossing.md`,
"Line-2 default, per program") decides per program and per generator. Here the stage decides per
pulse, which removes two limits of the library rule:
- one small pulse dithers every pulse of that generator in the program;
- a sweep across the threshold is dithered at every point.

The coordinator listed this as a candidate improvement for line 2. Nothing is built.

## Free bits (checked 2026-12-06)

- tProc v2 wave word: the config field is 16 bits (bits 167:152). `sg_translator` with
  OUT_TYPE 0 (v6) uses conf[4:0]: outsel, mode, stdysel, phrst. conf[15:5] are free for v6 generators.
  Muxed generators use conf[7:0] as a tone mask, but they have no stage.
- v6 160-bit wave word: bits 159:149 are unused (`ctrl_sg_v6.sv` header). The translator writes them
  as 0 (`sg_translator.v`: `m_gen_v6_axis_tdata[159:149] = 0`).

So conf[5] → v6 word bit 149 is free all the way. Using it needs one line in the translator
(`[149] = conf[5]`) and the v6 changes below.

## Two ways to set the bit

A. **Library bit.** The library sets conf[5] on every waveform of a pulse whose peak (envelope
   included, which the generator cannot know) is below ZC_DITHER_BELOW.
   - Exact for fixed gains.
   - A swept gain can't change conf per point, because sweeps step freq, phase, gain and length, not
     conf. A pulse whose sweep crosses the threshold gets the bit at every point, as in the library rule.

B. **Gain compare in v6.** v6 sets the flag when |gain word| < GTHR, a new register (0 = off),
   or when conf[5] is set.
   - With GTHR the flag follows the gain per sweep point, so it is exact for const pulses.
   - For envelope pulses it uses the gain alone: conservative when the envelope peaks below full scale.
   - Together with A: dither = conf[5] OR |gain| < GTHR.

## Cost and latency (estimates)

- Translator: one wire.
- v6: the flag goes into the issue stage with the wave word and is delayed beside the samples to
  `m_axis`. That is a delay line of one bit per pipeline stage, about 20 FF per generator. (B) adds one
  16-bit compare and one AXI register, about 20 LUT and 16 FF. No change to the data path.
- `axis_sg_b_v1` needs the same in `sg_b_top` (issue stage → output).
- `dac_zc`: the gate input becomes the flag instead of tvalid (`dither_gate` mode 2), so one more
  input per channel. The flag needs its own tuser bit on the v6 → stage AXI-stream (`m_axis_tuser`),
  so the BD connection changes.
- Latency: none added. The flag travels in step with the samples.
- Builds: a v6 + translator + stage change, so a line-2 image. Upstream PR candidate only if the
  maintainers want the stage.

## Bench (when convenient)

v6 with the flag in xsim: a const pulse at gain 500, then 20000, then 500, back to back. The flag
must be high exactly on the samples of the two small pulses and line up with them at the output.
Compare against the existing v6 bench output for bit-exactness of the samples.
