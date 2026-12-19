# RISC-Q checkpoint checker

Part 1 of `slab/notes/riscq-umd-path.md`. An outside group builds its RISC-Q firmware and submits
the **routed checkpoint** (`.dcp`), the SoC config JSON and the commit it came from. This checker
opens the checkpoint in Vivado, verifies it against a board policy, and, only if every check
passes, writes the bitstream from that same checkpoint. What loads on the board is therefore
exactly what was checked. Submitted bitstreams are never used, because a bitstream cannot be checked for
these properties.

```bash
VIVADO_SHELL=<wrapper that puts vivado on PATH> VIVADO_LOCK_DIR=<dir with vivado*.lock> \
  slab/riscq-check/check_dcp.sh CHECKPOINT.dcp CONFIG.json OUT_DIR [--policy bf1-policy.json] [--commit SHA]
```

- Exit code: `0` = every check passed; `1` = a check failed (no bitstream); `2` = usage or tool error.
- `OUT_DIR/report.json` and `report.txt`: each check with its name, pass/fail and detail, the inputs'
  sha256, the commit, the Vivado version and the wall time.
- `OUT_DIR/reports/`: timing summary, check_timing, route status, clocks, `dac_drive.rpt` (per-DAC
  drive at the converter), `rfb_pins.rpt`.
- On a full pass only: `OUT_DIR/top.bit`, `OUT_DIR/top.hwh` and `SHA256SUMS`, which covers both,
  the staged inputs and the report.
- The inputs are copied to `OUT_DIR/input/` and Vivado reads only those copies.
  It runs with `OUT_DIR` as its working directory, so a wrapper that exposes only the working
  directory still works. If `VIVADO_LOCK_DIR` is set, it waits for a free `flock` on one of `vivado*.lock`
  there. Niceness: `NICE` (default 15).
- Vivado must be the policy's version (2024.1). The checkpoint must come from the same version.

## Checks (policy `bf1-policy.json`)

| check | what |
|---|---|
| `config_json`, `config_dac_map`, `config_adc_map`, `config_counts`, `config_rates` | The submitted config: every DAC in `dac_map` is allowed (forbidden on BF1: 1, 2, 10 = live qubit lines; 4-7 = DC/fast-flux card). Every ADC in `adc_map` is on tile 225 or 226. The map lengths match `qubit_num`. `dsp_freq_hz` gives 8 GS/s DAC (16 lanes) and 2 GS/s ADC (4 lanes). Checked before Vivado starts. |
| `vivado_version`, `open_checkpoint`, `part` | Vivado version in the policy list (BF1: 2024.1 or 2026.2; the checker must run on that same version), the checkpoint opens, part `xczu49dr-ffvf1760-2-e`. |
| `route_status` | Every routable net is fully routed, with no routing errors. |
| `timing_setup`, `timing_hold`, `timing_pulse_width` | WNS >= 0, WHS >= 0 and WPWS >= 0, with no failing endpoints (`report_timing_summary`). |
| `check_timing` | No `no_clock`, `constant_clock`, `pulse_width_clock`, `unconstrained_internal_endpoints`, `multiple_clock`, `generated_clocks`, `loops`, `partial_*_delay` or `latch_loops`. `no_input_delay`/`no_output_delay` are allowed because the RF-board pins and resets are asynchronous. |
| `clock_periods` | The board's clock ports keep their periods: dspClk 2 ns, hostClk 10 ns, and the RFDC references dac_clk/adc_clk 2 ns (500 MHz). Timing cannot be met by relaxing a clock. |
| `dac_forbidden_zero` | At the **RFDAC primitive** (tile from its site `RFDAC_X0Y<t>`, block = `DATA_DAC<b>`), every one of the 256 data bits of each forbidden DAC is on a GND net, so the DAC outputs a constant zero code. VCC, unconnected or logic-driven bits fail. The check does not depend on the design's own hierarchy names. |
| `adc_inputs` | ADC data read by any logic outside the RFDC IP (`m<t><b>_axis_tdata` loads) comes only from tiles 225/226. |
| `rfdc_primitives` | All four DAC and all four ADC tiles are present. The `XPA_SAMPLE_RATE_MSPS` primitive attributes are 8000 (DAC) and 2000 (ADC). |
| `rfdc_config` | The RFDC IP parameters in the **hwh embedded in the checkpoint**: tile enables, sample rates, and DAC tile 2 / ADC tile 2 taking the 500 MHz reference into their PLL. This is what the RISC-Q driver (xrfdc) reads. |
| `config_matches_netlist` | The DACs driven by logic in the netlist are exactly the DACs in `dac_map`. The ADCs read are exactly those in `adc_map`. |
| `rfb_pins` | Each of the 32 RF-board ports is present at its site (`pins` in the policy, from the BF1 profile), LVCMOS18, with its pull. It is never driven: no `OBUF`, and every `OBUFT`/`IOBUF` T pin is on VCC (output buffer permanently disabled). |
| `bitstream_written` | `write_bitstream` (which also runs the bitstream DRCs) succeeded. It runs only when all the above passed. |

The `.hwh` comes from the checkpoint itself (`write_hwdef`), so **no XSA is needed**. On the bf1-4q-safe
checkpoint it is byte-identical to the `riscq_bd.hwh` in the build's XSA.

### What it does not cover

- Software can still write the RFDC registers at run time (mixer, Nyquist zone, DAC current), and
  it can reprogram the clock chips. A forbidden DAC with constant zero data still outputs nothing.
  Clock re-initialisation after a RISC-Q session is the image switcher's job.
- It does not prove the absence of logic that has no external effect (it reads the converter
  and pin boundaries, not the whole design).
- Timing exceptions (false paths, max delays) are not audited beyond `check_timing`. The fixed clock periods
  stop the obvious relaxation.

## Tests

- `slab/tests/test_riscq_check.py`: config checks, RFDC hwh check, bitstream comparison. No Vivado needed.
- `checklib.py bitcmp A.bit B.bit` compares two bitstreams' configuration data (the `e` field,
  that is everything after the header with the design name, date and time).

Runs on the lab's own builds (2026-12-16, Vivado 2024.1, nice 15, three runs in parallel):

| checkpoint | config | result | Vivado wall |
|---|---|---|---|
| bf1-4q-safe `riscq_bd_wrapper_postroute_physopt.dcp` | `bf1-4q-safe.json` | PASS, exit 0. The configuration data of its `top.bit` is identical to the delivered bundle's `top.bit` (`checklib.py bitcmp`): the files differ only in the header's date and time. `top.hwh` is byte-identical to the bundle's. | 177 s |
| bf1-x6y3 `riscq_bd_wrapper_postroute_physopt.dcp` | `bf1-x6y3.json` | FAIL, exit 1: `dac_forbidden_zero` (DACs 1, 2, 4, 5, 6, 7 have all 256 bits logic-driven) and `config_dac_map`. Timing, pins and RFDC pass. | 240 s |
| bf1-4q-safe checkpoint | `bf1-4q-safe.json` with gate 1 moved to DAC 5 | FAIL, exit 1: `config_dac_map` (DAC 5 forbidden) and `config_matches_netlist`. No bitstream. | 144 s |

Submitters should send the last checkpoint of the implementation run: `*_postroute_physopt.dcp` when
post-route phys_opt ran, otherwise `*_routed.dcp`. That is the one the build's own bitstream is written from.

## Which checkpoint to submit

Submit the **last** checkpoint of the implementation run. If post-route `phys_opt_design` ran, that is
`*_postroute_physopt.dcp`, not `*_routed.dcp`: the routed checkpoint can still fail timing that the
post-route step then fixed, and the checker judges only what it is given. (Seen 2026-12-18: an
AWS build's `_routed.dcp` had WNS -0.025 ns; its final state met timing.)
