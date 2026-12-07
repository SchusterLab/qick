# Phase reference per channel ('free' or 't0')

Answers ideas tracker F12: "types of generators should have the option to either be free running or set in
the program to a particular t0". The library part was approved 2026-12-06. The sg_b `tz_en` bit is
simulation only until the next sg_b build.

## Meaning

- 'free': a channel's phase counts from power-up or its last phase reset. This is stock behaviour for v6
  generators and dynamic readouts.
- 't0': it counts from T0, the first legal tick at which the core can push all the library's resets on
  time after the program start: 84 t_clk for up to two 't0' channels and 112 for three to six on firmware with
  a period of 28 (before 2026-12-07 it was 28 t_clk, which the core never reaches in time: see "T0 and the
  program start" below). T0 is the same for every channel. A pulse at time t with
  phase p then has carrier phase p + 360·f·(t − T0) degrees on every start and after every power-up.

## Library (`qick_lib/qick/asm_v2.py`)

### Setting the mode
- Per channel: `declare_gen(..., phase_ref=)` and `declare_readout(..., phase_ref=)`.
- None takes the program default, in this order: the class attribute `PHASE_REF`, then
  `qick.asm_v2.DEFAULT_PHASE_REF`.
- The library default is 'free' on every line and every firmware (decided 2026-12-06, ideas tracker F13).
  - 't0' is used only where it is written: on a channel, as `PHASE_REF` on the class, or as
    `DEFAULT_PHASE_REF` set by the user.
  - With no 't0' written, the library adds no phase reset and no readout compensation, so the program
    compiles as on stock in this respect.
- `phase_refs()` returns the resolved modes and T0.

### What 't0' adds
- Generators: the built-in "phrst" waveform at T0.
- Readouts: a copy of the readout config with phrst. Readouts share wave port 4, so the k-th declared
  tProc-configured readout on a port (`_ro_slot()`) is reset k slots after T0. A slot is the period, or
  3 t_clk without one. `reset_phases()` uses the same slots.
- The DDS of a readout in slot k starts k·slot later. In `ctrl_dyn_ro_v1`, phase = phase register +
  pinc·n, where n counts DDS samples since the phrst. Every config of that readout therefore gets
  + freqreg·k·slot·f_dds/f_time in its phase register: +160·freqreg per slot on the ZCU216 clock plan.
  - Swept frequencies get a swept phase with the matching steps (exact when that factor is a whole
    number, which the period guarantees).
  - A swept phase on such a readout is refused.
- The resets don't move the reference time, and they don't count for `delay_auto()`/`wait_auto()`. The
  rest of the program is word for word what it is with 'free'.
- Channels the program resets itself (`reset_phases()`, `phrst=1`) get no automatic reset and are
  re-referenced from their own reset.

### When a channel can't take 't0'
- If the program uses a 't0' channel before its reset (estimated from the macro list), that is a
  compile error. There is no fallback to 'free'.
- Some channels can't be reset: muxed generators, readouts not configured by the tProc, readouts with
  no config.
  - A program default of 't0' (`PHASE_REF` or `DEFAULT_PHASE_REF`) leaves them 'free', and
    `lab_settings()` says why.
  - A 't0' declared on the channel itself is an error.
- 't0' without a period warns that the reset lands on a start-dependent sample (B6).
- `lab_settings()['phase_ref']` gives each channel's mode and its source, and `print(prog)` lists the
  resets the library added.

### Compatibility
- Every line: default 'free', so compiled programs are unchanged.
- A program that asks for 't0' gains the resets at T0. Channels the program resets itself
  (`reset_phases()`) are unchanged.
- When switching a program to 't0', calibrated phase offsets change once.
- The 2026-12-06 interim `RO_PHASE_AT_ZERO = True` is an alias for `PHASE_REF = 't0'`.
- Tests: `slab/tests/test_phase_ref.py`.

## Crossings (B29 class)

The resets go through the same tProc-to-generator and tProc-to-readout crossings as pulses. On stock
crossings a reset can land a clock late on some loads. 't0' is reproducible only with the fixed crossing
(B29), apart from its 1-in-28 aperture residue.

## Not done yet

- sg_b `tz_en` (a true 'free' on sg_b): in simulation only, to go into the next sg_b build.
- Hardware check of the readout compensation sign and size: two readouts on port 4, same frequency, one
  tone. With 't0' their phases should agree to within the readout's own phase noise on every start.

## T0 and the program start (2026-12-07)

A board run with `declare_gen(0, phase_ref='t0')` and 't0' readouts compiled without a warning and stopped with
the late flag on wave port 0: the library's reset of gen 0 at T0 = 28 t_clk was dispatched late.

- xsim of the whole tProc (`slab/sim/t0_reset/`, lab sources, ZCU216 clocks): after the tProc starts, the core
  pushes the entry of the first timed instruction 61 t_clk after time zero, and each further `WPORT_WR` from the
  waveform memory 6 t_clk (3 core clocks) later. The resets at 28 were pushed 33 and 39 t_clk after their time.
  User entries never met this because `initial_delay` (1 us by default) comes first.
- The dispatch check knew only "at least 10 t_clk after time zero" for that part of the program, so 28 passed.
  With three 't0' readouts the library also pushed their resets in declaration order on the shared port 4
  (112, 140, 168, then 112), so the last was late at any T0; that one was already reported as a warning.
- Now: the check models the start like a wait that releases at time zero (`START_CCLK` = 31 core clocks,
  `WPORT_CCLK` = 3 per word) for every entry before the first wait, T0 is chosen from the same model, the resets
  are pushed in time order, and a late entry the library added itself is a compile error. In xsim with readouts
  [0], [1, 0] and [1, 2, 0] every entry is pushed at least 17 t_clk ahead and the late flag stays clear.

