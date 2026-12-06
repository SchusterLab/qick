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
| `phase_ref` | T0, and per generator and readout the mode with its source: declared, `PHASE_REF`, library default (`DEFAULT_PHASE_REF`), or why a program default of 't0' does not apply to the channel |
| `phase_resets` | every reset with its absolute time, enclosing loops and who added it: the program, `reset_phases()`, or the library at T0 |
| `ro_phase_comp` | per readout config, the slot, the offset from T0 and the phase added (register units and degrees) |
| `dither` | the setting in each stage register (read from `soc`, or recorded when the program was loaded), the QickSoc mode, what QickSoc set at initialization and why, and the plan the opt-in mode 'auto' would write |
| `stamps` | multi-word pulses whose words are stamped t + 3k on late-flag firmware |
| `align` | delays lengthened to keep the shot on the time-sync grid (only with `align=True`), from and to cycles |
| `dispatch` | `final_delay`, every lead the dispatch check computed with its margin over `LATE_LEAD` and predicted lateness, the smallest margin, the late entries, and whether `STRICT_DISPATCH` is set |
| `weights` | readouts running the default weights, and the gain and floor their processed data are corrected for |
| `warnings` | every warning logged while compiling, including notes logged once per session |

## Audit

Line 1 is upstream plus fixes, and its library has none of these behaviours except the dither stage, which
is off by default there. On line 2 every image has the time-sync period of 28, the late flag and weighted
buffers. The lab head decided the default questions on 2026-12-06 (last column).

### What still differs from stock, with the decided defaults

A program with no lab options was compiled with the lab library on the line-2 configuration (r31: period 28,
late flag, revision 31). It was compiled again with the lab library and with upstream's library on the same
configuration with those firmware options removed (revision 27).
- Programs: sweeps, two readouts on one port, const, flat-top and arbitrary pulses, final_delay 0 and 1 us,
  final_delay None.
- Lab library and upstream library on the stock configuration: pmem, wmem and dmem are byte-identical.
- Lab library on line 2 against stock: wmem and dmem are identical. pmem differs only in the stamps of the
  second and third words of each flat-top pulse (t + 3, t + 6 instead of t, t), which the late flag requires.
- Outside the program binary, the line-2 library still differs from stock in two ways:
  - at configuration: the weighted buffers' default weights (B31) and the matching correction of processed
    data;
  - at QickSoc initialization: dither on known-RF outputs and the RF-board gate.

Classes:
- (a) a documented default that only fixes a wrong result, and the program reports it;
- (b) inserts or alters program content, so it must appear in the compiled listing and in `lab_settings()`;
- (c) should become opt-in.

| # | Behaviour | Where | Line 1 | Line 2 | Shown | Class | Decided (2026-12-06) |
|---|---|---|---|---|---|---|---|
| 1 | DAC dither | `QickSoc(dac_dither=...)`, `_apply_dac_dither` | opt-in (`DAC_DITHER_DEFAULT = None`); the recommendation to maintainers is default-on for RF | `'rf'`: set once at initialization on every output the RF board shows is AC-coupled RF; never DC Out or unknown; programs don't change it. `'auto'` (per program, written at each load) is an opt-in | INFO log of set and skipped outputs with reasons; `soccfg['dac_dither']` and the soccfg description; `lab_settings()['dither']` reads the stage registers | b | Default on for RF (lab head: "there seems to be no downside and significant issues with out it"). A hand setting wins and is never rewritten |
| 2 | Phase reference | `phase_refs()`, `DEFAULT_PHASE_REF = 'free'` | n/a | 'free'; 't0' only where written (channel, `PHASE_REF`, or `DEFAULT_PHASE_REF` set by the user) | `phase_ref` with source | b | Default 'free' on every line. No once-per-session note |
| 3 | A 't0' channel used before T0 | `_make_asm`, `_early_entries` | n/a | compile error | the error | — | Error; the fallback to 'free' is removed |
| 4 | Phase resets at T0 | `_phase_ref_macros` | n/a | only with 't0' | `print(prog)` ("macros added by the library"); `phase_resets[].by` | b | Kept for 't0' |
| 5 | Readout phase compensation (+freqreg x 160 per slot) | `_t0_phase_comp` | n/a | only with 't0' | `ro_phase_comp` | b | Kept for 't0'. Sign and size not yet checked on hardware |
| 6 | Multi-word pulses stamped t + 3k on late-flag firmware | `Pulse.expand`, `ConfigReadout.expand`, `_word_gap` | n/a | on (firmware) | ASM times; `stamps` | a | Kept: dispatch is identical; equal stamps would set the late flag |
| 7 | `reset_phases()` staggers readouts on one port and rounds t to the next tick | `ResetPhases.preprocess` | n/a | when called | `phase_resets` times | b | Kept (the user's call; the hardware needs it) |
| 8 | Grid padding of `initial_delay`/`final_delay` | `make_program`, `Delay.preprocess` | n/a | only with `align=True` | `align` | b | `align=None` (default) pads nothing: an off-grid shot raises the error, whose message names `align=True` |
| 9 | Late-dispatch check (B30) | `TimeGrid`, `_make_asm` | n/a | warning | WARNING; `dispatch` | a | Warning; `STRICT_DISPATCH` makes it an error. Nothing is moved |
| 10 | Weighted-buffer default weights as a real gain, data corrected for gain and floor | `config_bufs`, `_wgt_correction` | upstream behaviour | on | `weights` | a | Kept |
| 11 | RF-board output gate opened at init | `RFQickSoc216V1(rfb_gate=True)` | n/a | on (gate firmware) | INFO/WARNING log of the status; `soccfg['rfb_gate']` and the soccfg description | a | Kept; status now logged |
| 12 | sg_b TZ_FREE written per program | `_config_lab` → `set_gen_phase_refs` | n/a | sgb images only | `phase_ref` | b | Follows item 2 |
| 13 | `acquire()` raises on a lost push or late dispatch | `finish_round` → `check_tproc_queues` | n/a | on (flag firmware) | the error | a | Kept |
| 14 | `RO_PHASE_AT_ZERO = True` read as `PHASE_REF = 't0'` | `_make_asm` | n/a | alias | — | a | Kept (explicit) |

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
