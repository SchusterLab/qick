# What the lab library decides for a program, and how it is shown

Rule (lab head, 2026-12-06): nothing silently changes a program. Good defaults are fine, but what is programmed
must be explicit, and emulation must show it.

## Showing it: `lab_settings()` and `describe()`

`QickProgramV2.lab_settings(soc=None)` returns a dict of everything the library decided for a compiled
program that the program did not write itself. `describe()` returns the same as text, and `print(prog)` ends
with it under "lab settings:". Neither changes the program: binaries compiled before and after the change
are byte-identical (24 programs checked: phase reference default and 'free', with and without the late flag,
final_delay 0 and 1 us).

| Key | Content |
|---|---|
| `phase_ref` | T0, and per generator and readout the mode with its source: declared, `PHASE_REF`, library default, or fallback to 'free' with the reason |
| `phase_resets` | every reset with its absolute time, enclosing loops and who added it: the program, `reset_phases()`, or the library at T0 |
| `ro_phase_comp` | per readout config, the slot, the offset from T0 and the phase added (register units and degrees) |
| `dither` | the per-program plan per generator (on or off, smallest peak, the reason), the threshold, and, with `soc`, the QickSoc mode and the outputs it writes |
| `stamps` | multi-word pulses whose words are stamped t + 3k on late-flag firmware |
| `align` | delays lengthened to keep the shot on the time-sync grid, from and to cycles, and why |
| `dispatch` | `final_delay`, every lead the dispatch check computed with its margin over `LATE_LEAD` and predicted lateness, the smallest margin, the late entries, and whether `STRICT_DISPATCH` is set |
| `weights` | readouts running the default weights, and the gain and floor their processed data are corrected for |
| `warnings` | every warning logged while compiling, including notes logged once per session |

## Audit

Line 1 is upstream plus fixes, and its library has none of these behaviours except the dither stage, which
is off by default there. On line 2 every image has the time-sync period of 28, the late flag and weighted
buffers, so every behaviour below is active.

Classes:
- (a) a documented default that only fixes a wrong result, and the program reports it;
- (b) inserts or alters program content, so it must appear in the compiled listing and in `lab_settings()`;
- (c) should become opt-in.

| # | Behaviour | Where | Line 1 | Line 2 | Shown today | Class | Recommendation |
|---|---|---|---|---|---|---|---|
| 1 | Dither per program: on loading a program, every known-RF output with a dac_zc stage gets dither if the program's smallest peak there is below 1024, and bypass otherwise. Settings made by hand with `set_dac_dither()` are overwritten at the next load | `QickSoc(dac_dither='auto')`, `config_all` → `_config_lab` → `program_dac_dither(prog.dac_dither_plan())` | off (`DAC_DITHER_DEFAULT = None`; `'auto'` is opt-in and static) | on (`'auto'`) | INFO log line at load; `lab_settings()['dither']` | b | Keep as the line-2 default, but make it visible at load: log the plan at WARNING once per changed plan, not INFO. Option for Dave: a hand setting stops 'auto' for that output, rather than being overwritten silently at the next load |
| 2 | Phase reference 't0' by default on firmware with a time-sync period | `phase_refs()`, `DEFAULT_PHASE_REF = None` | n/a | on | note logged once per session; `lab_settings()['phase_ref']` | b | The default changes calibrated phases once, so it is Dave's call. Recommended: keep 't0' (start-to-start phase is otherwise random), show it in every listing (done), and log the note per program class, not once per session |
| 3 | Fallback to 'free' for a default channel used before T0 | `_make_asm`, `_early_entries` | n/a | on | WARNING per channel; `phase_ref.source` | b | Keep the warning. Option for Dave: make it an error unless the channel or class says `phase_ref` explicitly, so no channel quietly gets a different reference from its neighbours |
| 4 | Inserted phase resets at T0 (`phrst_gen<ch>`, `<config>_phrst`) | `_phase_ref_macros` | n/a | on | expanded ASM; `print(prog)` lists them as "macros added by the library" (new); `phase_resets[].by` | b | Keep |
| 5 | Readout phase compensation: freqreg x 160 x slot added to the phase of each readout config on a 't0' readout in slot k > 0 | `_t0_phase_comp` | n/a | on (any program with a second tProc-configured readout) | `lab_settings()['ro_phase_comp']` (new); before, only the wave table | b | Keep: it is what makes readouts in slot k > 0 count phase from T0. Its sign and size are not yet checked on hardware |
| 6 | Flat-top and other multi-word pulses: word k stamped t + 3k on late-flag firmware | `Pulse.expand`, `ConfigReadout.expand`, `_word_gap` | n/a | on | ASM times; `stamps` (new) | a | Keep. Dispatch is identical (the port pops one word per 3 t_clk); only the stamps change, so the late flag does not fire falsely |
| 7 | `reset_phases()` staggers readouts on one tProc port by one period per slot, and rounds t up to the next legal tick | `ResetPhases.preprocess` | n/a | on when called | docstring; `phase_resets` times (new `by`) | b | Keep; the call is the user's and the hardware cannot do it otherwise. Times are listed |
| 8 | `AveragerProgramV2(align=None)` pads `initial_delay` and `final_delay` up to a multiple of the period when the shot has a phase reset | `make_program`, `Delay.preprocess` | n/a | on when the shot resets a phase (not for the automatic T0 resets) | `align=True` in the macro listing; `align` (new) | b, candidate c | Dave's call. Opt-in alternative: align=None raises the existing off-grid error with its hint, and padding happens only with align=True. Padding changes the shot period by under one period (65 ns) |
| 9 | Late-dispatch check (B30) | `TimeGrid`, `_make_asm` | n/a | warning | WARNING; `dispatch` (new) | a | Stays a warning; `STRICT_DISPATCH` makes it an error (opt-in). Nothing is moved |
| 10 | Default weights of weighted buffers set to a real gain 2^15-2 (stock writes them to the I column), and processed data corrected by gain and floor bias to match an averaging buffer | `config_bufs`, `_wgt_correction` | upstream behaviour (no correction) | on | docstring; `weights` (new) | a | Keep; it fixes a wrong result (stock scale and offset differ from an averaging buffer). Raw buffer data are not corrected |
| 11 | RF-board output gate opened at init | `RFQickSoc216V1(rfb_gate=True)` | n/a | on (gate firmware) | docstring | a | Not a program setting. Keep, and log the gate status at init |
| 12 | sg_b TZ_FREE bit written per program from the phase references | `_config_lab` → `set_gen_phase_refs` | n/a | sgb comparison images only | `phase_ref` | b | Keep; it follows item 2 |
| 13 | `acquire()` raises after a round if the tProc lost a push or dispatched late | `finish_round` → `check_tproc_queues` | n/a | on (flag firmware) | the error | a | Keep; it reports and changes nothing |
| 14 | `RO_PHASE_AT_ZERO = True` read as `PHASE_REF = 't0'` | `_make_asm` | n/a | alias | none | a | Keep as a documented alias |

Not found: anything that changes pulse frequencies, gains, envelopes or lengths, or that moves a timed
instruction, except items 6-8 above.

## Emulation

See `tproc-late-flag.md`, "Testing a program off-board", for what exists.
- The library predicts the dispatch time of every entry it can follow (`dispatch.leads[].late_est`) from the
  xsim-measured core timing. This is a model of the real RTL, within 3 t_clk of xsim, always on the late
  side.
- The xsim benches (`slab/sim/loop_lead`, `slab/sim/fifo_overflow`) run the real tProc RTL on
  library-compiled programs. They reproduce the late entry exactly; the lab firmware's register 9 reports it.
- The phase-reset benches (`slab/sim/time_sync`, `slab/sim/reset_path`, `slab/sim/sgb_tz_free`) cover the reset
  logic, but they do not take a whole compiled program with its T0 resets.
- `slab/sim/dac_zero_crossing` checks the dither stage bit for bit against a model. Nothing emulates the RF-DAC
  after it, so dither state is shown only by `lab_settings()['dither']` and `QickSoc.get_dac_zc()`.
- Upstream's QickEmu (`emulator/` on `qick_emu_v1.1.0`) builds the stock tProc and generator RTL with
  Verilator 5.042. Programs compiled by this library export to it byte-identically, as the branch's own library
  would.
  - Run on 2026-12-06: AveragerProgramV2, reps 4, readout config and pulse at t = 0.
    - final_delay 0: the onset of shots 1-3 in `dac_out_ch0.csv` was 47, 50 and 47 t_clk late with the shipped
      clocks (c_clk 200 MHz, unrelated to t_clk 430.29 MHz).
    - With c_clk at exactly t_clk/2, it was 44, 41 and 44 t_clk late.
    - final_delay 0.2 us: on time (within 0.05 t_clk).
    - A monitor on the dispatcher port agrees with the DAC onsets.
    - Over pre-run delays of 0 to 91 ns: 42-52 t_clk with the shipped clocks, 38-47 with 2:1. The xsim and
      library estimate is 43-47.
  - So the emulator shows the late entry, as a shifted pulse.
  - It has no late flag: it builds the stock tProc, and its register reads are not modelled.
  - Its `acquire()` path (`_run_emu_acquire`) is not in this library.
  - It models phase resets in the generator and readout control logic, but with a 256-entry lookup-table DDS
    (1.4 degree resolution).
  - It has no RF-DAC model, so no dither. Putting `dac_zc.v` between the generator and its DAC model looks
    feasible (not tried), but showing the dither's effect also needs a 14-bit quantiser model.
