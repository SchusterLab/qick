# QICK II readout phase: why it changed from run to run, and how to make it reproducible

2026-12-20. A QICK II image (one readout tone on DAC 00 in the second Nyquist zone, the readout
on ADC 20 at 2150.4 MS/s with the mixing done in the fabric, external up and down mixers sharing
one LO) gave a readout phase that was stable within a run (row to row about 1 deg) but moved by
tens to hundreds of degrees between runs at the same frequency. The lab head wants the phase
reproducible. Each statement is marked **source** (read in the code), **record** (from the
run records of the board server and of the runs) or **inference**.

## 1. What happened at each run

- **record** The board server loaded the image once. Its event log shows one load (1.06 s,
  "fabric only", converters restarted) before the first run and none between the runs.
- **source** Every run is one process of a board test (`q2t06_sweep.py` through
  `q2_harness.Q2Board`). Until this change `Q2Board` built `top.Qick2Soc(bit)`, which is
  `QickSoc(download=True)`: **each run downloaded the bitstream again**. The download is done
  by the test process, so the board server's log does not show it.
- **record** Every run's output starts with `loading <image> ...`, the same line the harness
  prints before that download.

So each run had its own load. The phase change between runs is the change between loads, not
a drift within one load.

## 2. What a load does to the phase

**Phase model (source).** The generator and the readout both take their phase from absolute
time, without an accumulator or a reset: generator phase = pinc_g x DAC sample index,
readout LO phase = pinc_r x ADC sample index, with pinc_r = pinc_g x 4 mod 2^32
(`matched_words`, `ro_word_for`; `qick2-generator.md`, `qick2-readout.md` RO1). For a tone at
f, the demodulated phase is therefore

    phi = 2 pi f (L_DAC + L_analog + L_ADC) + fixed digital constants

where L_DAC is the time from the fabric handing a word to the RF-DAC to that sample at the pin,
and L_ADC the same for the RF-ADC. Time zero, the start time, the window position and the
conductor's clock do not enter: they shift both phases equally, or only move which sample is
demodulated with the matching LO value.

**What the converters do at a load (source, inference).** A download resets the RF data
converter IP, and every tile runs its start-up again: PLL lock, clock dividers, the FIFO between
the sample clock and the fabric clock. Without multi-tile sync (MTS) nothing ties the dividers'
phase or the FIFO depth to a common reference, so L_DAC and L_ADC take a new value at each
start-up, in steps of a sample or of a fabric word. The library says the same of `StartUp`
("resets all logic driven by RF clocks"). This image enables no MTS (`gen.py` `rfdc_props`:
SYSREF is wired to the IP, but MTS is off and nothing runs it).

**Size (f = 5.8 GHz, the clock plan of this image).** A latency step turns the phase by
360 f x step, mod 360:

| step | time | phase at 5.8 GHz |
|---|---|---|
| 1 ps (analog, calibration) | 1 ps | 2.1 deg |
| 1 DAC sample (8601.6 MS/s) | 116 ps | 243 deg |
| 1 ADC sample (2150.4 MS/s) | 465 ps | 251 deg |
| 1 G cycle (537.6 MHz, 16 DAC samples) | 1.86 ns | 285 deg |
| 1 R cycle (268.8 MHz, 8 ADC samples) | 3.72 ns | 211 deg |

Any whole-sample change of latency turns the phase by hundreds of degrees, so the observed
changes are what a load without MTS gives. The observed differences fit whole numbers of DAC
samples within about 2 deg. At this frequency the multiples of 243 deg mod 360 lie close
together, though, so that fit is consistent with the model but does not prove it
(**inference**). The stock firmware shows the same thing (a new phase after every bitstream
load). RISC-Q on the same board kept its phase within 1 deg across many calls in one load.

## 3. The rest of the per-run path, checked

| candidate | finding |
|---|---|
| time zero, t_now restart | both phases come from the same counter: they cancel (source) |
| start time, unaligned start | starts on the G grid, windows on R edges (`woff` even). With absolute-time phase an offset of k samples changes nothing, because the LO is computed at the same absolute sample (source) |
| readout word vs generator word | matched exactly (`matched_freq_words`, `ro_word_for`). A mismatch would drift within a run, and none is seen (source, record) |
| template phase `self.phase`, tone-set phases | constant 0 in `q2t06` / `sweep.py` (source) |
| conductor clock (G/2), R phase seen in `q2_cond_cdc` | moves when commands arrive, not what they schedule. No late, overlap or lost flags in the runs (source, record) |
| Nyquist zone written every run (`dac_zone` -> `set_nyquist`) | same value every run (zone 2 for DAC 00). The library does not restart the tile for it. `q2t10 --zone-toggle` measures it |
| ADC tile restart in `QickBoxSoc._box_setup` | only on images with an RF box (not this one). It runs at every construction, so it would change the ADC latency per run even without a download. Skipped when attaching (below) |
| DSA, card settings | not set on an image without an RF board (record: "no ... ADC step attenuator set") |
| ADC background calibration | sub-ps sampling skew, a few deg at most (inference). Not the cause of 100-deg steps |

## 4. Fix, step 1 (done, code only): do not reload in every run

`q2_harness` now has `--load auto|download|attach` (default auto). In auto it reads the
bitstream PYNQ last recorded as downloaded (any process, the board server included). If that
.bit and its .hwh have this build's sha256 (from `build.json`), it builds
`Qick2Soc(<that path>, download=False, rfbox={'restart_adc': False})`. Otherwise it downloads
as before, and the result says why. The result records `firmware.load` (action, reason) and
the measurement `bitstream: attached` or `downloaded`. `QickBoxSoc` takes the new rfbox option
`restart_adc` (default True, unchanged). The PYNQ-path rule is the board server's own attach
rule: PYNQ 2.7 accepts `download=False` only under the path it downloaded from.

Correction found on the board: on PYNQ 2.7 "any process" does not hold. With no global PL
server for the embedded device, each process keeps its own PYNQ record (`Device.__init__`
falls back to a private PL server per process), so a test started by the board server sees
no loaded bitstream and downloaded again. The board server (`lab/qick-serve-v1`) now passes
what it loaded in the run's environment: `QICK_SERVE_LOADED_BIT`, `_HWH`, `_BIT_SHA256`,
`_HWH_SHA256` and `QICK_SERVE_LOAD_ID`, only for a load it made itself. When PYNQ records
nothing and those sha256 are this build's, the harness records its own copy of the build in
its process's PYNQ state (`set_pl_record`: `Device.reset(parser, timestamp, path)`, the call
PYNQ makes after a download; the FPGA is not touched) and attaches on that path. A record PYNQ
does hold is never overridden. If the record cannot be set, auto downloads and says why. The
identity check after loading (UID, configuration hash) applies as before.

What this gives: **one phase per server load**, the same for every run until the next load.
What it does not give: the next load (a different image, a switch to RISC-Q and back, a
power cycle, a tile restart) still gives a new phase. Sweeps that span loads, or a fixed
discrimination axis kept for days, need step 2 or a per-run reference (step 3).

## 5. Fix, step 2 (firmware): multi-tile sync on the tiles in use

Goal: L_DAC and L_ADC the same after every load and every tile start-up.

1. **RF data converter IP.** Turn on multi-tile sync for every DAC tile in the image (0, 1, 2:
   the readout and drive tiles and the clock-distribution tile 2) and for ADC tile 2. In
   `q2cfg/gen.py` `rfdc_props`, take the property names from the stock design's .hwh
   (`C_DAC0_Multi_Tile_Sync`, ...; currently false in `qick_216.hwh`). The analog SYSREF input is
   already connected (`sysref_in`).
2. **SYSREF.** The LMK04828 must send SYSREF continuously, to the RFSoC (analog SYSREF) and to
   the fabric (PL_SYSREF pins, as in the upstream MTS designs `tpv2_xcom_async_mts`). 7.68 MHz
   fits every clock of the integer plan: refclk / 32, G / 70, R / 35, fs_DAC / 1120,
   fs_ADC / 280. In the fabric: IBUFDS, then two flops in G into `user_sysref_dac` and two in R
   into `user_sysref_adc`. Check that the clock configuration the library programs actually
   turns SYSREF on (the stock non-MTS designs may leave it off).
3. **Fabric clock.** Today G is the RF-DAC tile 0 output clock through a BUFGCE_DIV, and R is
   G / 2. MTS assumes the fabric clocks that clock the converters' AXI-Stream ports have a fixed
   phase against SYSREF. Two options:
   - (A) Keep G from the tile clock and measure. It is the least change and keeps the timing
     closure as it is. Risk: the tile's output divider may not be re-aligned by MTS. `q2t10
     --reloads` says whether it is.
   - (B) Take G from PL_CLK: `mts_clk_div` (upstream IP `qick:ip:mts_clk_div:1.1.0`, /4 started
     on a SYSREF edge, 122.88 -> 30.72 MHz), then an integer MMCM with M = 35 (VCO 1075.2 MHz),
     CLKOUT0 / 2 = 537.6 MHz (G) and CLKOUT1 / 4 = 268.8 MHz (R). All ratios are integers,
     so the phase against SYSREF is the same after every lock. That is why the upstream
     multi-board firmware divides PL_CLK. Risk: MMCM jitter and a new clock root at 537.6 MHz.
     The configurator's clock checks and floorplan assume the tile-clock root (`G_source`,
     `test_clock_root_and_crossings`), and timing margins are small on the large images.
4. **Software (Qick2Soc).** After the load: SYSREF on, then the RF data converter's
   multi-converter sync, DAC (tile mask 0b0111) and ADC (0b0100), with a fixed target latency
   each. `ipq_pynq_utils/boards.py` `perform_mts` already calls `XRFdc_MultiConverter_Sync`
   through the cffi header in this repository. The first time, use target -1 and read the
   latencies back. Then fix target = the largest seen + a margin, and put it in the
   description (`rfdc.mts`). Run the sync again after any tile restart. Record the returned
   latencies and marker delays in every result.
5. NCOs are not used (the mixers are bypassed), so no NCO phase sync is needed. An image that
   uses the fine mixer would also need its NCO reset on the MTS event.

Risks overall: SYSREF capture windows (MTS reports marker delays and can fail with a SYSREF
error), the LMK configuration, option (B)'s timing closure. None of these touch the
generator, readout or conductor RTL.

### 5.1 Decided 2026-12-29: option (B), as an option of the build

Source: the collaboration's ZCU216 designs with tile sync (`firmware/Top/216/tpv2_xcom_async_mc3_mts` and its two-board sibling, `mts_clk_div`), which
take the fabric clocks from the clock chip and stay aligned across sync runs and reboots by their README. Why (B): in (A) nothing ties the tile's output
divider to SYSREF, so the sync could succeed and the fabric still move by whole clocks.

- **Option** `[clocks] tile_sync = true`, default false: an image without it is byte for byte what it is today (same configuration hash).
- **Pins** (that design's `ios.xdc`): PL_SYSREF p E11, PL_CLK p E10, LVDS_25. PL_CLK 122.88 MHz, PL_SYSREF 7.68 MHz, both from the LMK04828 as the library programs it.
- **Clocks:** PL_CLK / 4 on a SYSREF edge = 30.72 MHz, then one MMCM with M = N: VCO 30.72 N, / 2 = G, / 4 = R. **Only for N = 36 and 40** (corrected when it was built, see
  below). Both outputs through plain buffers in one clock-delay group. Not a BUFGCE_DIV by 2 from G: its phase after lock would be free.
- **SYSREF in the fabric:** sampled in PL_CLK, then registered in G (`user_sysref_dac`) and in R (`user_sysref_adc`).
- **Converters:** `Multi_Tile_Sync` on every DAC and ADC tile in use; reference tile 2. The IP also needs tile 0 and block 0 of every tile (see below).
- **Software:** after the load: clock tree locked, then the sync with a target latency per type; first run with -1, then fixed targets stored in the
  description. Latencies and offsets go into the result of every test. A failed sync is an error, never a warning.
- **Not known until a board run:** whether the clock chip's present configuration sends SYSREF continuously; the latency targets; the timing with the MMCM's jitter.
  Measured by `q2t10_phase --reloads --restart-tiles --require-reproducible`.

**Built 2026-12-29** (`lab/qick2-sync`; simulated and elaborated, not synthesised, not on a board):

- **N has to be a multiple of 4.** G = N/2 and R = N/4 times the MMCM's 30.72 MHz input. When these are not whole numbers the MMCM can lock in several phases: for N = 35 two of G
  and four of R, for N = 38 two of R. Which one depends on how long the lock takes. The plan above said "all ratios are integers", which is true only against 7.68 MHz, and that is below the MMCM's
  lowest input. The simulation shows both cases. The configuration refuses N = 35, 37, 38 and 39; an image with one of these N has to move to 36 or 40, or needs another clock tree (N = 38: divide by 8).
- **What the converter IP accepts** (tried with the IP): it ignores `Multi_Tile_Sync`, with only a warning, unless tile 0 of the same kind is on, and for every tile whose block 0 is off. With
  `tile_sync` the generator switches these on as fillers. On `bf5` that is DAC 30 (fed zeros) and ADC 00 and 10. The shell script stops if the IP did not take a setting.
- **`q2_sysref_div`**: the divider starts at a fixed place after a SYSREF edge and does not look at SYSREF again, except to check that every later edge comes at the same phase (`slip`).
- **`q2_clktree`**: the MMCM also gives 30.72 MHz (C). SYSREF goes PL_CLK to C to G and R. The first step has 16 ns to spare on both sides; the others are ordinary timed paths. Sampling it directly
  from PL_CLK in G would leave half a G period, and could move by one clock with temperature.
- **Resets:** G and R wait until the MMCM has been locked for 128 AXI clocks. The AXI side of all blocks and the memory side of the streams are reset with them, so no handshake is left half done.
- **Registers** (`q2_clkregs`, region 6): lock, divider started, SYSREF and PL_CLK present, slip, lock lost; restart of the clocks; 16 words where the library keeps the result of the last sync.
- **Clock names:** `gclk`, `rclk`, `sysclk_c` and `pl_clk`, set in the constraints. The scripts that place and route by hand name `RFDAC0_CLK`: for these images it has to be `gclk`.
- **Library** (`qick.qick2.tilesync`): after a load `Qick2Soc` restarts the clocks and all tiles, checks lock, SYSREF and the G frequency, then syncs DACs and ADCs. Every failure is a
  `TileSyncError`. A process that attaches finds the record of the sync and leaves the converters alone. After any tile restart: `soc.tile_sync.restart_tiles(...)`. The target latencies are in
  the description (`rfdc.mts.target_latency`); for new images in `board.SYNC_TARGETS`.
- **While the targets are -1** the driver takes the largest latency it finds, so the phase may still change from load to load. Fix the targets before judging `--require-reproducible`.

**Still unknown:** whether the clock chip sends SYSREF and PL_CLK to these pins as it is programmed now; where the SYSREF edge lies against PL_CLK at the pins (`slip` shows a bad place);
whether the driver on the board has the sync functions and the structure of `xrfdc_cdefs.h`; the latency targets; timing with the MMCM's jitter (margins of G are small);
whether the clock pins need `CLOCK_DEDICATED_ROUTE FALSE` on more nets. `bf5` has no raw capture, which `q2t10_phase` needs: add one, or measure with the readout.

## 6. Fix, step 3 (config only, no new RTL): a per-run loopback reference

If MTS is delayed: add a second channel on a spare block of DAC tile 0 and a second readout on a
spare block of ADC tile 2 (q2cfg configuration only), joined by one cable, with the reference
playing the readout frequency. Blocks of one tile share its clock divider and FIFO timing, so
their latency should change together (**inference**: verify with q2t10 that both readouts move
by the same angle across loads). The reference's phase, measured in every run, is then
subtracted from the readout's. It costs a DAC and ADC block, a cable and some fabric. It
cancels converter steps but not drift in the cryostat or the mixers.

## 7. How to verify on a board (`q2t10_phase.py`)

`slab/board-tests/qick2/q2t10_phase.py` measures the phase of a continuous tone with raw
captures, demodulated in software exactly as a readout window does it (readout word x absolute
ADC sample index). It works with a loopback cable or through the cryostat line at a frequency
off resonance. Groups: `load 0` (as found), `--zone-toggle`, `--restart-tiles` (StartUp of the
channel's DAC tile and the capture's ADC tile), `--reloads K` (downloads in the process). Across
runs: `--ref` an earlier result. Each group must agree within `--tol-deg` (default 3). The
differences between groups are reported, and checked with `--require-reproducible`. Every run
takes under a minute. It has a dry-run mode, and it is an entry of the server bundle.

Procedure (short runs, each well under 2 h):

1. With this change: two server runs of `q2t10_phase` with no load between them, the second
   with `--ref` set to the first's result. Expected: `bitstream: attached` in both, and the same
   load-0 phase within 3 deg. This confirms step 1.
2. The same with `--load download` (the old behaviour). Expected: a new phase in each run. This
   confirms the cause.
3. One run with `--zone-toggle --restart-tiles --reloads 3`. Expected today: zone toggle the
   same phase, tile restart and each reload a different one.
4. After MTS (step 2): `--reloads 5 --restart-tiles --require-reproducible` (with the sync run
   again after the restart) must pass. Also check across a power cycle with `--ref`.
5. For step 3: q2t10 on both readouts across `--reloads 3`. Their differences between groups
   must agree within 3 deg.
