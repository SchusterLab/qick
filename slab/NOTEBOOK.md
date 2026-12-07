# Notebook

Running log for the lab fork. Newest entry first. Record dead ends as well as
results, and say where each number came from.

## 2026-12-07: start-up without a board reset (`board_reset`)

- Second commit on `lab/board-state`. Creating `RFQickSoc216V1` now leaves the RF board's devices as they are by
  default; `board_reset=True` keeps upstream's start-up, and `reset_board()` makes the same writes on demand.
  Table of kept and optional steps and the hazards in `slab/notes/board-state.md`, "Start-up".
- Decisions: a bias DAC in its power-on state (-10 V at code 0) is configured and set to 0 V, and a card whose
  expander is in its power-on state gets its directions and amplifiers-off outputs, both with a WARNING. The bias
  switch is never written in the default mode; after a bitstream load it is open and the log says so.
- The ADC tile restarts stay in both modes (the code says DC-in ADCs need them after power-up).
- Check against the old sequence: the bus frames of `_rfb_config` from the read-only commit, recorded with that
  commit's library, are repeated exactly by `board_reset=True` and by `reset_board()` (75 frames, off-board).
  Full suite: 265 passed, 7 skipped (measured here).

## 2026-12-07: board state, read side (F15 first step)

- Branch `lab/board-state` from `lab/zc-cdcsync`. Built on the register audit of 12-07 (agent scratch, not in the
  repository). New module `qick.board_state` and six `QickSoc` methods; design, coverage and open questions in
  `slab/notes/board-state.md`.
- Nothing new writes a device register. The chip drivers now report each write after sending it, so
  construction writes and attenuator shadows are recorded. The construction sequence is unchanged.
- Off-board tests (`slab/tests/test_board_state.py`, 16) use a fake QICK box: two DAC cards, two ADC cards and
  eight bias DACs, built by running the real `_rfb_config`. After construction its buses fail on any chip write
  and on any transfer without its lock. Full suite: 257 passed, 7 skipped (measured here).
- Found while reading the code, both also upstream:
  - The construction-time 31.75 dB writes to the attenuators of channels 1-3 (RF Out) and 1 (RF In) go out with
    the card deselected, because the nested `enable_context` in `init_filter()` deselects the card on exit.
  - `SwitchControl.add_MCP()` writes the default outputs in reverse bit order, so a DC In card's PD0/PD1 start
    low.
  - Both are unverified on hardware. Details in the note.
- Clock-chip hardware read-back not implemented (board wiring unverified). `clock_chip_read_ids()` is an opt-in
  bench test that sends only read frames.

## 2026-12-07: dither-only DAC output stage (reserve for line 1)

- Line 1 is stock plus bug fixes; of the zero-crossing stage it needs only the fix for the RF-DAC's small-amplitude
  error (gated uniform dither). The full stage is about 31k cells in the RFDAC0 domain, which the line-1 build could
  not fit at timing. `feat/dac-dither-stage` (from `feat/dac-zc-stage`) keeps bypass, dither on, gate, k 0..12,
  SEED and UPDATE at the same addresses, the same 6-clock latency and the same per-lane xorshift32; offset, raw
  codes, sign mode and the triangular shapes are removed (fields ignored, read 0). INFO[31:24] lists the missing
  features (0x07; 0 on the full stage). Estimate: about 4.5-6k LUT and 4.5k FF more than stock, against 13.1k LUT
  and 8.4k FF for the full stage.
- `firmware/hdl/tb_dac_zc/`: both stages side by side on the same input, seeds and register writes, 217,184
  output words compared with 0 mismatches (bypass; k 0..15, gate on and off; dither bit off; reseed on UPDATE;
  junk in the ignored fields). Negative control: the update one clock earlier in the minimal stage gives 134,866
  mismatches.
- Library: the driver reads the feature mask, records it in soccfg (`gens[g]['zc']['features']`, printed by the
  soccfg description) and refuses offset, raw codes, sign mode and shapes other than 'rpdf' on this stage, writing
  nothing. Tests on `lab/line1-dither` (`slab/line1/tests/test_dac_zc_features.py`, 16 tests). Not merged into
  `lab/line1`, not built: it is the fallback if the line-1 floorplan builds fail.
- Later the same day: the stage is the chosen content for line 1, since line 1 needs only the dither fix. A line-1
  build from `lab/line1-dither` (e11707e5) is running with placement directive AltSpreadLogic_high; no image yet.
  The lab library on `lab/zc-cdcsync` now has the same feature-mask code, so it accepts both stages; the register
  model in `slab/tests/test_dac_zc.py` also models the dither-only stage (RF default applies; offset, raw codes and
  other shapes raise).
- Line-1 image `line1_tprocv2_216rfb_2026-12-07_dither` (UID 0x7BF96F7F, from `lab/line1-dither` e11707e5): place
  AltSpreadLogic_high, no pblocks; all constraints met, re-checked from the reopened post-route checkpoint (WNS +0.000 ns
  on RFDAC0, WHS +0.006 ns, bus skew worst slack +0.022 ns on the cdcsync_0 write-pointer crossing). Thin margins.
  Bitstream from the reopened design, configuration data identical to the run's own. Not run on a board.
  The full stage did not close in line 1: best attempts WNS -0.035 ns (ExtraNetDelay_high, no floorplan) and
  -0.018 ns (pblock floorplan, which also broke the cdcsync_0 bus skew by 0.32 ns).

## 2026-12-07: start-to-start latency term and TIME_SYNC_PERIOD (simulation)

- Bench `slab/sim/start_phase/`: lab tProc RTL -> wave port 0 -> `fifo_dc_axi_xpm` (as `axis_cdcsync_v1`, t_clk
  430.08 -> gen fabric 599.04 MHz) and trigger port -> 2-FF `synchronizer_n` (as the avg/weighted buffer, adc fabric
  307.2 MHz); clocks phase-locked and exact in fs (28 t_clk = 39 gen = 20 adc clocks). Four sets of gen/adc clock
  phases stand for four loads; the reset release (TIME_SYNC 28) or the PROC_START time (TIME_SYNC 0) is stepped over
  28 t_clk.
- The pulse-to-window latency depends only on z, the position of time zero in the 28-t_clk pattern, and is the same
  function of z with TIME_SYNC 28 and 0 (0.000 ns difference at equal z, every load).
  - Averaged over the 28 pulse tick phases it takes 7 values T/5 = 0.465 ns apart, 2.79 ns peak to peak: the trigger
    crossing onto the adc grid (7:5).
  - Per tick phase it has a 1.61 ns peak-to-peak pattern (the gen-clock quantisation of the pulse, 28:39), shifted
    with z; averaged over all z it is flat.
- Without TIME_SYNC (upstream), z is re-drawn at every program start (14 of the 28 positions here, START landing on
  core-clock edges, all 7 values reached). Every acquisition round restarts the tProc, so an average over many rounds
  hides it; one start sees up to 2.8 ns of start-to-start shift in pulse-to-window timing and a shifted tick pattern.
  With TIME_SYNC the counter's phase is set by the reset release, so z is drawn once per load and stays.
- So it is a start-to-start jitter of the stock design that TIME_SYNC turns into a per-load constant, not a defect
  added by the lab image. The average over z still varies by about 0.25 ns between the four clock-phase sets.
- Parallel xsim runs that share one snapshot directory mix up their plusargs; the bench copies the snapshot per run.

## 2026-12-07: phase_ref 't0' resets went out late (library bug, fixed)

- Board run: a program with `declare_gen(0, phase_ref='t0')` and 't0' readouts compiled without a warning and
  stopped with the late flag on wave port 0.
- Reproduced in xsim of the tProc (`slab/sim/t0_reset/`, the library-compiled program): the library's resets at
  T0 = 28 cycles are the first instructions after time zero, and the core pushes them at 61 and 67 t_clk, 33 and
  39 t_clk after their time. The dispatch check only required "10 t_clk after time zero" there. With three 't0'
  readouts on port 4 the resets were also pushed out of time order.
- Fix (`asm_v2.py`): the check models the start like a wait releasing at time zero (31 core clocks, then 3 per
  `WPORT_WR`) for every entry before the first wait; T0 is the first period tick the resets reach in time (84
  cycles, 112 with three or more 't0' channels); the resets are sorted by time; a late library-added entry is a
  compile error. xsim with readouts [0], [1, 0], [1, 2, 0]: smallest lead 17 t_clk, no late flag. Tests:
  `slab/tests/test_t0_start.py` (they fail on the old library), the phase-reference tests updated for the new T0.

## 2026-12-06: build checks: one checkpoint for reports and bitstream; transient faults on the build host

- Line 1's reports step opened `impl_1/*_routed.dcp`, but `build.tcl` enables post-route phys_opt, so
  the bitstream is written from `*_postroute_physopt.dcp`. Its timing and bus-skew reports therefore
  described the design one step before the bitstream. `slab/line1/reports.tcl` (lab/line1,
  lab/line1-baseline) now opens the post-route-phys_opt checkpoint when it exists and prints which one.
- The two line-2 images delivered on 2026-12-05 (standard-zc, standard-sgb-zc-b29) are not affected:
  `polish_b29.tcl` writes `routed.dcp`, runs the timing, route and bus-skew reports and writes the
  bitstream in one session from the same design, and the delivered `.bit`, `routed.dcp` and reports
  are byte-identical to that session's outputs (compared here).
- Before delivering a checkpoint, `verify_dcp.tcl` (scratch tooling) reopens it in a fresh session,
  re-runs route status, timing and bus skew, and writes the bitstream only if all are met.
- The build host showed transient faults under load this afternoon: Vivado reported different
  libraries "corrupt" in different runs, one encrypted device-data file failed to parse once, and
  there were several segfaults. The files hash the same on every re-read and the container's
  `/opt/xilinx` is a plain bind mount, so neither the files nor FUSE explain it. A fault that does not
  crash would not be caught by the timing checks; a memory test of the host would settle it.
  Synthesis now reruns only the failed out-of-context runs; each is deterministic.

## 2026-12-06: dac_zc triangle path retimed (line-1 timing)

- Line 1's worst path was the triangle generator's turn test in `dac_zc`: a 33-bit compare and a mux
  on the commit clock. The test now runs on the candidate clock against precomputed limits, since
  cand >= hi is acc >= hi - step and cand <= lo is acc <= lo + step, exact in 34 bits.
- Stage bench (`slab/sim/dac_zero_crossing/run_dac_zc.py`), old and new RTL: both PASS, 0 of 78384
  samples per channel differ from the model, and the two output dumps are byte-identical.
- On `feat/dac-zc-stage` (ce10034e), merged into `lab/line1`, and applied here. standard-zc is not
  rebuilt for it; the next line-2 build picks it up.

## 2026-12-06: generator-to-window latency: B29 prediction not seen; lab against stock from the RTL

- B29: the crossing bench was re-run (`slab/sim/cdc_slip/run_fix.sh`, xpm and fixlat, 28 phases).
  Averaged over phases the generator path is 9.29 read clocks stock and 8.00 fixed: 2.1 ns, as
  before. A board comparison of the lab image with the stock crossing against the fixed image did
  not show it.
  - From the hwh, the two images differ only in the crossing and in the DAC stage, and the stage has
    equal latency.
  - The trigger does not pass through the crossing.
  - The routed designs' bus-skew reports put the fixed toggle route later than the stock Gray
    pointer by an estimated 0.3-0.9 ns.
  - Open. The candidates are per-load terms outside the fabric logic. `slab/notes/cdcsync-latency.md`
    is corrected.
- Lab images against upstream's stock image (built with upstream's fusesoc flow from its rewritten
  `rtl_lib`, not from the classic IP sources): block-by-block register counts along both paths.
  - tProc dispatch of the wave port and the trigger: equal.
  - Crossing, translator, generator, register slice and dynamic readout (FIR 67): equal.
  - The only difference is the buffer. The weighted buffer delays data 9 clocks and trigger 7, so
    window sample 0 is the sample 1 clock after the trigger reaches the IP. In the plain buffer it is
    3 clocks after. The window therefore opens 2 readout clocks (6.51 ns) earlier in the ADC stream,
    and the pulse appears 6.51 ns later in the window. This is a window shift.
  - The RF data converter settings for DAC tile 0 and ADC 20 are equal. Lab image ADC tile 2
    distributes its clock to tile 1 (stock: no). Multi-tile sync is off in both.
  - The rest of the measured difference has no source in the RTL. Candidates are per-load converter
    latency and where the trigger rounds against the readout clock.
  - Correction (same day): the "stock" side above was a fusesoc image built here, not the stock
    image on the board. Its blocks have `qick:ip:*` VLNVs (tProc `qick:ip:qick_processor:1.0`), and
    the library binds drivers by full VLNV or by vendor:library:name through pynq, with only the
    classic `user.org:user`, `Fermi:user` and `QICK:QICK` names in its lists. With that image the
    library would find no tProc, so it cannot be the image the board loads.
    - Stands: the buffer window shift (weighted buffer against the classic `axis_avg_buffer` 1.2,
      both classic sources) and the tProc reading (lab changes against classic upstream).
    - Withdrawn: the converter clock-distribution difference. The classic upstream design (line-1
      baseline image, upstream `b2abda7b`) enables ADC tile 1 with `ADC2_Clock_Dist` 1, as the lab
      images do.
    - To redo against the board's own hwh: the block-by-block comparison of the other blocks.
  - Redone from source history. The board's stock image matches upstream `main` between `74dd3c1f`
    (2025-06-16) and `d147d911` (2025-07-24) by its block list (before the vendor rename). Against
    `b2abda7b` (the lab base and the line-1 baseline), two upstream changes, both merged in `8318920a`
    (2025-09-12), lengthen the pulse path; nothing moves the window:
    - `axis_cdcsync_v1`: own `fifo_dc_axi` (rd_en tied high) replaced by `fifo_dc_axi_xpm`: +3 or +4
      read clocks depending on clock phase, mean +3.39 = +5.66 ns (simulated with the XPM models at
      the real clock ratio, 28 phases, no route delays).
    - `axis_signal_gen_v6` input FIFO: own `fifo` replaced by `fifo_xpm` (FWFT): +2 generator clocks,
      +3.34 ns. The generator datapath was retimed in the same merge but keeps 20 clocks.
    - Equal: tProc dispatch to wave port and trigger, translator, register slices, dynamic readout,
      `axis_avg_buffer` window start (S3), and the converter settings of DAC tile 0 and ADC 20.
    - Predicted, stock to lab base: pulse later in the window by about +9.0 ns (8.35-10.02 ns), plus
      the weighted buffer's 6.51 ns on lab images.
    - The stock crossing has the same phase-dependent slip mechanism (Gray pointer, 2 unconstrained
      synchroniser stages), so B29 is expected on that image; its DAC path has no offset stage (B9).

## 2026-12-06: integrated-readout fault on standard-zc: a raw-read artefact, not the firmware

- The board run reported the accumulated readout on standard-zc as jagged against frequency: up to half of
  stock, as if s(1 + e^{i 2 pi f D})/4, while the decimated readout looked flat.
- RTL reading of `axis_weighted_buffer` v1.3: the accumulated and decimated paths take the same
  matched-filter stream with the same trigger and valid. Each is one complex product per sample, so
  accumulated must equal the sum of the decimated samples.
- The hwh of standard-zc and standard-r31 are identical along readout 0's chain: buffer parameters, widths
  (avg path 64 bits to the DMA), broadcaster remap and connections.
- New bench `slab/sim/readout_chain/`: tProc word, `axis_tmux`, fixed-latency `cdcsync` (TGL_GAP 2),
  `sg_translator`, `axis_dyn_readout_v1` (Xilinx DDS and FIR models), weighted buffer, with a real tone at
  2457.6 MS/s and the library-compiled timing and weights.
  - At 6803 MHz the accumulated value over 1843 samples was 243.08+82.00j per sample against decimated
    samples of 243+82j, for I and Q separately.
  - There was one configuration beat per word.
  - The full sweep was stopped once the cause was found.
- Cause (board side): the measurement script read `get_raw()`, which `acquire()`'s weighted-buffer
  correction does not touch. The floor offset of -0.5 per sample in I and Q (UPSTREAM-LOG B31) was as large
  as the signal at small gain. With the constant removed, zc/stock is flat at the weight's gain of 0.5.
  B31 stands as written.
- The bench is kept as a regression (`run.sh WORK_DIR [FREQS]`, short window by default): at 6803 MHz,
  two shots, accumulated/LEN equals the mean of the decimated samples exactly in I and Q, and PASS.
- Follow-up: `get_raw()`'s docstring, `lab_settings()['weights']` (`raw_uncorrected`), `describe()` and
  LAB_RELEASE now say that raw reads are uncorrected. No behaviour change.

## 2026-12-06: F13 defaults decided

- **Dither:** on by default for RF outputs (`dac_dither='rf'`), set once at initialization. DC Out and unknown
  outputs are never dithered. A hand setting wins. `'auto'` remains as an opt-in.
- **Phase reference:** 'free' by default on every line; 't0' only where written. A 't0' channel used before T0
  is an error.
- **Grid padding:** only with `align=True`.
- **RF-board gate:** its status is logged.
- **Check against stock:** six board-test programs with a reset in the shot now pass `align=True`, which pads
  exactly what `align=None` padded before. A program with no lab options compiles on the line-2 configuration
  as on stock (upstream's library, same configuration without the firmware options), except the flat-top word
  stamps (t + 3k), which the late flag requires (`explicit-settings.md`).

## 2026-12-06: explicit settings (F13)

Rule: nothing silently changes a program; defaults must be explicit and the emulator must show them.
- `lab_settings()` and `describe()` list what the library decided for a program, and `print(prog)` ends with
  them. Compiled output is unchanged: 24 test programs are byte-identical before and after.
- Late dispatch (B30) stays a warning. `STRICT_DISPATCH = True` makes it an error.
- Audit of the 14 behaviours, with classes and recommendations: `slab/notes/explicit-settings.md`. No default
  was changed; the default questions go to the lab head.
- Emulation: the library's dispatch prediction is in `lab_settings()['dispatch']`. Upstream's QickEmu runs the
  stock tProc RTL and should show the late entry; it has no RF-DAC model, so it cannot show dither.

## 2026-12-06: a failed build held the Vivado lock for nine hours

The first line-1 build failed in synthesis, but its out-of-context run tree stayed alive. That was
Vivado's run manager and a hung DDR4 synthesis, reparented to init. The tree had inherited the lock
descriptor, so the rebuild queued behind it from late evening until the processes were killed by hand.
The waiter only checked that a vivado process existed, so the stuck tree looked like a running build.

New: `firmware/projects/slab_tprocv2_216/vivado_job.sh` and `wait_job.sh`, with copies in `slab/line1/`
on `lab/line1`.
- The launcher runs Vivado with the lock descriptor closed and runs a private copy of itself.
- It writes QUEUED, STARTED, ENDED and CLEANED to `job.state`.
- When the job ends, it stops what is left before releasing the lock: the job's session, Vivado
  processes working in the job directory, and any process holding the lock file.
- The waiter exits 3 when a job has waited more than 30 minutes for the lock, and lists the lock's
  holders. It exits 2 when no file under the job directory has changed for 45 minutes.
- Tested with a stub job that leaves three processes: one in its session, one escaped with a Vivado
  name, one escaped holding the lock. All three were stopped and the lock was free afterwards.
  Arguments pass through the container shell unchanged.

## 2026-12-06: late entries after a wait; phase reference; dither per program; line 1 build fix

- **Late flag in later shots.** A board raised the late flag with `acquire()` over many shots, never
  with one shot. Cause: `AveragerProgramV2` ends each shot with a wait until the readout window ends.
  The next shot's t=0 is only `final_delay` after the core's release, and the core needs about 21 c_clk
  to reach it.
  - xsim of the whole tProc, stock and lab sources (`slab/sim/loop_lead/`): with `final_delay` 0 the
    t=0 entry leaves 43-47 t_clk late in every shot after the first. Stock is silent about it.
  - The library now warns at compile time (core model within 3 t_clk of xsim).
  - Upstream-list candidate.
- **Phase reference per channel** (F12): 'free' or 't0', default 't0' on time-sync firmware.
  - Readout slot compensation: + freqreg·160 per slot, sign read from `ctrl_dyn_ro_v1`.
  - First attempt: a channel used before T0 was a compile error, which broke 22 existing tests (plain
    programs with a pulse at t=0). Default channels now fall back to 'free' with a warning.
  - `slab/notes/phase-reference.md`.
- **Dither 'auto' per program:** decided at each program load from the program's smallest pulse peak
  (threshold 1024 of 32768).
- **sg_b TZ_FREE bit:** simulated, not built.
- **Line 1 build:** the first build stopped in synthesis on upstream's PFB v4 FFT (`BOOLEAN_VECTOR`
  against VHDL-2008, Vivado 2024.1).
  - Fixed on `feat/pfb-v4-vivado2024` and merged into `lab/line1`; rebuilt.
  - Several out-of-context runs in the same failed build also reported "Transport endpoint is not
    connected" (the container's file system under load). They did not recur in the rebuild.

## 2026-12-06: B29, the one-clock pulse slip in the tProc-to-generator crossing (branches `feat/cdcsync-fixed-latency`, `lab/zc-cdcsync`)

Full account: `slab/notes/cdcsync-latency.md`.

- Mechanism (board finding by the measurement side, reproduced here independently): `axis_cdcsync_v1`
  crosses with `xpm_fifo_async`; the read side sees a write when its Gray pointer bit arrives, each
  write changes a different bit, and with skew between bit routes a read edge between them makes
  alternate words one read clock late. Bench with a per-bit-delay FIFO model, exact 28:39, 28 phases:
  stock alternates in 9 of 28 phases at 0.5 ns skew, 27 of 28 at 1.6 ns; the real XPM without route
  delays never does (RTL has no skew). A dummy write to another tile-0 port between pulses removes it
  (stock workaround).
- Fix: `fifo_dc_fixlat` (toggle wire for timing, Gray pointer for count), cherry-picked from
  `lab/cdcsync-latency` c5a9f9a9 onto `upstream/main` as `feat/cdcsync-fixed-latency`, with review
  fixes: `TGL_GAP` (the readout crossing at 307.2 MHz otherwise sent adjacent-tick pairs, first word
  included, to the catch-up path in 24 of 28 phases), IP metadata, constraint requirement documented.
  Lab: bus-skew constraints (`cdcsync_fixlat.tcl`); merged into `lab/zc-cdcsync`.
- Own checks: phase sweeps with delays on each crossing wire (clean within the bound; pointer 3.3 ns
  late alternates everywhere, so the bus-skew bound is required), randomised two-clock scoreboard
  over clock ratios, `TGL_GAP` 1-3 and skews (nothing lost, duplicated or reordered).
- Latency (simulation, no route delays): tile-0 pulses 1.28 generator clocks (2.1 ns) earlier than
  stock, readout configuration 0.67 readout clocks (2.2 ns) earlier. Not padded (reasons in the note).
- Open: the toggle synchroniser's own aperture can still make one tick residue mod 28 ambiguous on
  some power-ups; `axis_cdcsync_det` (tick-count release, `--cdc-det`, simulation only) would remove it
  at 3-5 clocks of extra latency.

## 2026-12-06: first board run of the zc image: differences from stock explained

The measurement side ran the 2026-12-05 standard-sgb-zc image against the stock firmware and listed six
differences. Causes (numbers stay outside the repository):
- Smallest gains lower on generator 0: sg_b rounds where v6 floors (`notes/dac-zero-crossing.md`,
  "sg_b against v6"). Size at register 1 larger than modelled: open item.
- Readout half scale and rotated, plus a constant offset: the weighted buffer with the library's default
  weights (upstream default (32766, 0) is -j/2) and the matched filter's floor. Library fixed (default
  (0, 32766), scale and floor bias undone in processed data); `notes/weighted-readout.md`.
- Phase changes from start to start: sg_b's TIME_ZERO against a free-running readout DDS. By design;
  library warning and an opt-in automatic readout reset (`notes/qick2-generator.md`).
- Pulse later than stock and a wider spread over tick phases: sg_b's +2 clocks account for part; the
  rest is not yet assigned (a run on the standard-r31 image separates the tProc and buffer from sg_b).
  The extra spread fits B29 on the stock crossing.
- Late flag on a readout config at t = 0: the flag working. While checking it, found in xsim that every
  multi-word pulse sets the flag (equal stamps); library fixed, with compile-time dispatch checks
  (`notes/tproc-late-flag.md`).
- The RF-board output gate was not opened by the library: `RFQickSoc216V1` now opens it.
- The 256-1024 angle open item closed: the sample, not the DAC.

## 2026-12-05: DAC zero crossing and the small-gain floor on the stock firmware (branch `lab/dac-zero-crossing`)

F7/B9, aimed at the stock tProc v2 firmware and library first. Full account, hypotheses, fixes and run
order: `slab/notes/dac-zero-crossing.md`.

- **Library, no rebuild** (commit 7a4281e5):
  - RF-DAC decoder mode per DAC: `QickSoc(dac_decoder_mode=...)`, `set_dac_decoder_mode`, read-back
    in the config. The default leaves the firmware setting (max SNR, `DAC_Decoder_Mode` 0 in the
    stock design).
  - `set_dac_qmc_offset`: `XRFdc_SetQMCSettings` takes a DAC offset, so QMC is not ADC-only. Whether
    it acts in tile 0's bypass datapath is unverified; T12 `qmc` tests it.
  - Things that do not exist: `SetDither` is ADC-only, and there is no DAC DEM switch other than the
    decoder mode. 32 mA (`SetDACVOP`) needs AVTT 3.0 V; the lab images run 20 mA with AVTT 2.5 V.
- **Digital audit** (commit 9e05c23a, `slab/sim/dac_zero_crossing/`):
  - v6, with the real DDS Compiler model, is bit-exact against the RTL arithmetic: 0 of 933,888
    samples differ.
  - Gains 1-40: fundamental error at most 0.58 LSB16 for v6 and 0.59 for B, or about 2.3 with the
    14-bit step.
  - v6 has a DC of -0.5 LSB16 (floor rounding). Its DDS phase dither breaks odd symmetry by up to 2
    LSB16 at small gain. Gain 0 is exactly 0 in both generators.
  - The 75-unit floor is therefore not digital.
- **Stage `dac_zc`** (commit da3a9c7c):
  - Tile 0, in place of the four 6-stage register slices: offset, dither (4 shapes) and raw codes,
    on AXI-Lite.
  - xsim against a clock-level model: 268,736 samples, 0 differ. Identity when off.
  - `make_bd.py --zc`; Vivado `validate_bd_design` passes, address 0x4003E0000. The other variants'
    block designs are unchanged.
- **Library for the stage** (commit 6fc0e18b): driver, tracing through the stage, and `set_dac_zc`.
- **T12** (commit faf199bc): `slab/board-tests/t12_zero_crossing.py`.
  - Runs on the existing images (r31, sgb) and fully on the zc image.
  - The fake board has three causes (static step, crossing glitch, ADC side), and the offline tests
    check that each gives its verdict.
- **Timing of the stage** (commit f350e4cb): out of context at 599.04 MHz, WNS +0.066 ns after a
  down-counting square counter, a 33-bit triangle with registered limits and registered dither
  uniforms (the first versions failed by 0.280 and 0.004 ns).
- **First board data** (measurement side, numbers not in the repository): the excess is complex at a
  fixed angle, the same at gain registers 1-4, changes first at 5 and decays with amplitude. The
  constant-step model is wrong. `slab/sim/dac_zero_crossing/code_model.py` (commit b69135ce) dumps the
  exact v6 codes: under truncation registers 1-4 give only codes -1/0 and 5 is the first to add codes,
  so **the RF-DAC truncates the two low bits**. A static error table near mid-scale times one common
  rotation fits every register from 1 to 128; a crossing-impulse model does not. Predictions for
  offset, dither and rounding are in the note.
- **Sign mode** (commit e53d0786): the stage can turn a pulse into a two-level pattern between two
  chosen codes at the pulse's frequency and phase, gated to pulses. T12 part `pairs` uses it to read
  the table code by code; part `square` uses it too (the free-running raw square averaged
  incoherently over shots). T12 has a verdict H7 (code table), and the fake board a fourth cause.
- **Open item:** an angle change of about 1.5 degrees between registers 256 and about 768 that the
  table does not explain (note, "Open item").
- **Carry scan and per-bit model** (commit ac380d16): the error sits at every binary carry of the low
  bits; per-bit complex weights fit it and predict the other sets; dither of width ~1024 predicted to
  remove it. Measured afterwards: dither confirmed, mix mode keeps the floor (static weight and skew).
- **Opt-in fix** `QickSoc(dac_dither=True)` / `set_dac_dither()`: pulse-gated RPDF, 9 bits, stage
  generators that are not DC-coupled; default off. T12 part `ditherfix`, per-bit patterns in part
  `pairs`, fake cause `lowbits` (replaces `codetable`).
- **zc image build:** see the entry below once it finishes.

## 2026-12-01: board tests: the box's setup from the measurement side (branch `lab/board-tests`)

The measurement side sent the box's setup. The scripts now take everything site-specific from a local,
git-ignored `slab/board-tests/site.json`; the repository has `site.template.json` with placeholders
only. Names, hosts, paths and the measured values stay out of the repository; this entry gives the
shape of each fact, not its value.

What changed and why:

- **Channel map.** All the feedlines are driven from DAC slot 0 (DACs 00, 01, 02), so the lab images
  reach them as cabled; the "move the feedline to DAC slot 0" item is gone. One feedline is read on
  ADC 21 (PFB readouts on the measurement image), which no lab image has: `--feedline` with it stops
  (ABORT). The fridge tests use the site file's default feedline (generator 0 -> readout 0); T06 and
  T10 take their generator and readout from it.
- **Power model.** The assumed +12 dBm card output is gone. The estimate is now the measured power at
  the chip at gain 1 and a reference RF Out attenuation (two calibrations, about 1.3 dB apart; the
  higher is used), scaled by gain and attenuation. The cap is at the chip, and also shown at the fridge
  input when the site file gives that line's attenuation (not known yet).
- **Defaults at the operating point.** The previous defaults (RF Out 25+30 dB, an estimated -65 dBm)
  were about 49 dB below the measurement's own drive, so a weak path would have looked broken. Now
  RF Out, RF In and RF-ADC attenuators default to the measurement's stored values, filters are kept as
  found, the drive starts at gain 0.1 (the measurement uses up to `gain_max`), and the cap is the
  operating point's level. Anything above it needs `--above-operating-point`. The RF-ADC attenuator
  is exempt, since it changes only the level at the ADC.
- **Compression.** The received tone stops rising above a gain of about a third of full scale,
  before the card (two room-temperature amplifiers in each receive path). The check now halves the
  drive until ±6 dB steps give ±6 dB, uses the highest drive that passes and reports it; it stops only
  if nothing down to gain 0.01 passes.
- **Excluded bands.** Each tone has a DAC image at fs - f (the measurement's DAC rate equals the lab
  images', 9584.64 MHz), which for readout tones lands near the qubits. No tone and no image may fall in
  the site file's bands without `--allow-band`; the default sweep moved above the resonators to where
  the images fall below the qubit band. The kept RF In band-pass may attenuate that range: the README
  says to use `--rfin-filter bypass` (put back at the end) if the sweep finds no strong stretch.
- **T04 cabling.** No combiner is known to be at the rack, so `--cabling swap` is the default
  everywhere. On the fridge it starts with B on the feedline's own connector, moves the cable to v6's
  connector (unplugging another feedline's drive for the duration), and back, ending as found.
- **Server and name server.** `start` refuses while the server's systemd unit is active (read only,
  `systemctl is-active`); the README stops and starts it by hand. A Pyro name server shared with other
  cryostats runs nearby: it is excluded from the "other processes" check and nothing touches it. `end`
  always ends with "The measurement side must restart its engine and re-apply attenuators and filters
  itself."
- **Python 3.8.** The box runs the PYNQ environment's Python 3.8. A test parses every script as 3.8;
  the library parses too (its `dict[...]` annotations are in docstrings or under
  `from __future__ import annotations`).
- **Single-shot phase check in T10** now needs 20 dB per-sample SNR (10 dB let noise move the edge by
  several samples in the fake); at the operating point it will probably be information only.

Removed the box's name from the committed files on this branch. Offline: 82 board-test tests pass (166 in slab/tests),
(1 skipped without pynq); the full dry-run session (run_all, box, fridge) passes in about 40 s.

## 2026-12-01: board tests through the fridge on a QICK box (branch `lab/board-tests`)

New information from Dave: testing on the real fridge is almost as easy as a loopback, since the
sample is a feedline. He will probably test on a QICK box: a ZCU216 with RF board v2, RF In cards in ADC
slots 0, 2 and 3, RF Out cards in DAC slots 0 and 2, DC Out in DAC slot 1, upstream qick 0.2.450, and
three chips cold.

Added:

- `box_session.py start` and `end`. On the stock image, `start` loads nothing. It reads the box,
  refuses nonzero bias setpoints, then makes the box safe for loads: RF In amplifiers off, RF Out
  attenuators at 31.75 dB. `end` loads the stock image with a plain QickSoc and restores the readable
  state.
- A box guard in the harness.
- `bt_box.py`: card set-up and restore through the library's own driver classes, without their
  constructors. It never writes a bias DAC or the bias switch.
- The drive cap, enforced on every program.
- Characterisation of the fridge path before each test: off-resonance frequency, delay, SNR, and a
  ±6 dB compression check.
- `--board box --path fridge` modes in T04, T10 and T06, with relative criteria. T04 interleaves B and
  v6 and adds a tracking check; the coherence check is on the B - v6 difference.
- A byte-level fake of the cards. 19 new offline tests (153 in slab/tests pass) cover the full session and every way it should
  refuse or fail. The README now opens with a first-session page for the box.

Findings while doing it (from reading code and notes; nothing run):

- **The gate code is not in `lab/box-firmware`'s library.** The brief said the lab images' output
  gate needs the library from `lab/box-firmware`. That library has the manifest and the UIDs only.
  The gate-aware detection is on `lab/box-detect` (not merged). The test scripts open the gate
  themselves through `rfb_gate_gpio`.
- **A lab image disconnects the bias outputs.** The gate leaves SWEN undriven. Its 4.7 kΩ pull-down
  opens the DG469s, and each output falls to 0 V through about 100 Ω. The DAC11001 setpoints survive
  the load. With `RFQickSoc216V1` (upstream or ours) on a lab image, every card write goes nowhere and
  `rfb_set_bias` appears to work while the outputs stay disconnected.
- **The SPI driver asserts every slave select once.** Its constructor (`qick.drivers.hardware.spi`)
  soft-resets the block and writes `SPI_SSR = 0` (commented "de-assert"; in the AXI Quad SPI, 0
  asserts every select). This happens on every library start; the device constructors set 0xFF
  afterwards. No clock edges follow, so no frame is written. Worth telling the maintainers if it is
  confirmed on a scope.
- **DAC_AVTT is not touched when switching between the stock image and a lab image:** both are 20 mA
  designs (`DAC_Output_Current` left at its default in both tcl files).
- **Generator numbering with upstream:** upstream `QickSoc` has no driver for `axis_sg_b_v1`, so on
  sgb generator 0 would be missing from `soc.gens` and the indices would shift. This is from reading
  `qick.py` and has not been run.

## 2026-11-30: board-test runbook and scripts (branch `lab/board-tests`)

Dave will run the board tests himself ("I'll run the board tests", IDEAS A25). Everything under
"Needs a board" in `IDEAS.md` now has a script in `slab/board-tests/`, ordered in `README.md` so the
no-cable tests and the ones that unblock the most come first: identify (each image), late flag, stale
push, lost push, then candidate-B generator against v6 on DAC tile 0. Each script checks the image's
sha256 against the manifest, loads it, reads the UID from `fw_uid_gpio` and stops before running
anything if it differs; it may only touch the generators and readouts it names, and writes a JSON result
(inputs, checks with expected values and rules, measured values, versions, firmware) plus a plot and the
raw arrays.

Nothing ran on hardware. Checked offline only: every script under `--dry-run` against mock
configurations (`mock/soccfg_<image>.json`, a real ZCU216 tProc v2 configuration with each image's
`.hwh` parameters) and a simulated board (`bt_fake.py`); 50 offline tests in
`slab/tests/test_board_tests.py`, including one failure scenario per test that must turn its result to
FAIL/ABORT/SKIP, the fake's methods against the real QickSoc/RFDC/tProc/RFQickSoc216V1 signatures, and
(with `QICK_BUILD_DIR`) the manifest sha256s and the mock configurations against the three images' files.

Found while writing them (all offline):
- Triggering a readout needs `declare_readout()` even when nothing reads it (the v2 compiler refuses
  "RO channel 0 is triggered but never declared").
- A literal data-memory address in `write_dmem` must fit 11 bits (assembler: "16376 is bigger than
  1023"); the feedback test uses address 1000.
- The phase-slope delay fit needs the edge estimate to resolve whole turns when the frequency step is
  coarse (150 MHz steps put a 3.34 ns delay at exactly 180 degrees per step); fixed in t04.
- On this image a pulse every generator clock cannot be exercised: one tProc wave port dispatches at most
  once per 3 tProc cycles (6.98 ns = 4.2 generator clocks). t04 tests gapless bursts of 5 and 8 clocks.

Not runnable here: the F7 DC-offset variant (no DAC DC-offset control in the RF data converter or either
generator); the F1 card inventory with `rfbox={'probe': True}` (lab/box-detect library not merged); the
A21 update-mode, hold-at-start and cut-frame checks (lab/qick2-bias library); pin states during a load
(scope procedure only).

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
