# Board server: QICK <-> RISC-Q personality switch

Lab change, branch `lab/riscq-switch`, based on `lab/box-detect`. Nothing here has
run on a board.

The goal is to run RISC-Q (Wu group, UMD,
`github.com/Wu-Quantum-Application-System-Group/RISC-Q`; read at commit 184d636) on
a lab RF-board ZCU216 that normally runs QICK through `qick.boardserver`, and to
switch firmware only when the image a job needs changes.

## Design

The feature is opt-in. Without `--riscq-bits` the server behaves exactly as before:
`capabilities.personalities` is `['qick']`, and `load_image(kind='riscq')` is
refused with `unsupported`.

```
python -m qick.boardserver ... --name NAME --riscq-bits ~/riscq-bits \
    [--riscq-python PY] [--riscq-path RISCQ/software] [--riscq-port 9091] \
    [--ns-host H --ns-port 8888]
```

Further settings go under `"riscq"` and `"ns"` in `--config`; the full lists are
`riscq.RISCQ_DEFAULTS` and `riscq.NS_DEFAULTS`.

**`load_image(kind='riscq', bundle=B)`** holds the board exclusively, as a QICK load
does: a running job refuses the switch, and queued jobs refuse it unless `force`.
The steps are:

1. Check that bundle `B` has `top.xsa` and `params.json`. If not, the request fails
   with `bad_bundle` and nothing is touched.
2. `backend.release()` idles the board (tProc stopped, generators zeroed) and runs
   the RF before-half of a load: readout amplifiers off and read back. If that
   fails, the result is `rf_safe_failed` and the QICK image is kept. `skip_rf_safe`
   overrides this. Then the QickSoc is dropped and `gc.collect()` frees its CMA
   buffers.
3. Remove the QICK name-server entry. This happens only if `ns.host` and
   `ns.qick_uri` are set.
4. Start RISC-Q's own server as a child process:
   `PY -u -m riscq.board.server --bits DIR --bundle B --host H --port 9091`. It
   programs the FPGA itself: with `--bundle` it constructs
   `PynqDriver(top.xsa, params.json, download=True)` (overlay download, clocks,
   MTS) before its Pyro5 daemon listens. The server waits up to
   `ready_timeout_s` (300 s) for the child's ready line
   `riscq board server @ ...` and then for a TCP connect to its port. The child
   runs in its own session, so a Ctrl-C at the server does not reach it.
5. Register `riscq.name` (default `riscq.<name>`) as
   `PYRO:riscq.board@<advertise_host>:<port>`. That object id is fixed by RISC-Q's
   server.
6. A supervisor thread polls the child every `health_period_s`: is it alive, does
   the port accept?

**`load_image(kind='qick', image=X)`** while in riscq mode:

1. Stop the child: SIGTERM, wait `stop_timeout_s`, then SIGKILL.
2. Remove the RISC-Q entry.
3. Run the ordinary `_do_load`. The new image's RF safe state is applied and read
   back afterwards. There is no before-half because no QickSoc exists.
4. Re-register the QICK entry.

**Status.** `status`, `get_state`, `welcome` and the `load_image` reply all carry a
`personality` record:
- `kind`: `qick` or `riscq`
- `state`: `running`, `switching` or `failed`
- `image` and `image_hash`, or `bundle`
- `since`: wall time of the last change of kind, image, bundle or state
- `child`: pid, argv, last output lines and health
- `uri`, `riscq_name`, `name_server`, and `ns_log` (the last name-server operations)

`BoardClient.ensure_personality(kind, image=..., bundle=...)` switches only when the
board does not already run that kind and image or bundle in state `running`.

**Refusals in riscq mode.** In any riscq state, `get_config`, `put_prog`, `submit`,
`rf_get`, `rf_set` and `rf_clear_flags` are refused with code `riscq_mode`. The
error names the bundle, the RISC-Q URI, and the way back. Read-only requests,
`status`, the image store and `load_image` still work.

**Name server.** `riscq.PyroNameRegistry` (Pyro4 by default, as `qick.pyro` starts
it; `ns.pyro: 5` for a Pyro5 one) locates the name server on every call and only
uses `register` and `remove`. Nothing in the server starts, stops or restarts a
name server; a test checks the source for that. Name-server errors are logged in
`ns_log` and never fail a switch. The entries are for discovery only.

`qick.boardserver` itself is not a Pyro object; it speaks its own TCP protocol. So
the QICK name-server entry exists only if `ns.qick_uri` says what to register,
for example the URI of a Pyro front.

## States and failure handling

| Failure | Resulting state | Recovery |
|---|---|---|
| bad bundle name or missing files | unchanged (QICK) | fix the bundle |
| RF safe-before fails | unchanged: QICK image loaded and registered | fix the RF cards, or `skip_rf_safe` |
| name server unreachable | switch continues; `ns_log` shows the error | none needed; entries are re-made at the next switch |
| child exits before ready, or not ready in time | `riscq` / `failed`, error in `personality.error`, child output in the reply; QickSoc gone, FPGA content unknown (possibly the RISC-Q bitstream); no name-server entries | `load_image(kind='qick', image=...)` reprograms and applies the RF safe state; or retry `kind='riscq'` |
| child crashes later | supervisor sets `riscq` / `failed` and removes the RISC-Q entry; **never restarts it** (a restart would reprogram the FPGA with nobody asking) | as above |
| QICK load fails on the way back | `qick` / `failed`, `current_image.state` = `failed` (as for any failed load) | load again |
| board server stopped | child stopped, entries removed; the FPGA keeps whatever it ran | start the server with `--load` |

## Task A: RF-board pins under a RISC-Q bitstream

This is a read-only analysis of the lab image's constraints against RISC-Q's.

**Lab RF-board pins** (`firmware/projects/slab_tprocv2_216/ios.xdc:4-89,140-145`):
- All are LVCMOS18 in banks 84 and 87.
- Card select BRD_SEL and the 3-bit slot SEL0-2 (AU10, AW9, AV9, AW11).
- PE43705 attenuator SPI: PE_SI AR12, PE_CLK AV10, PE_LE AT12 (latch, active-high pulse).
- Filter/expander SPI: SDI AP11, SER_CLK AP10, SDO AR11, CSn AP12 (active-low), address B15/B16/C14.
- Bias DAC SPI: SCLK F13, SDIN F14, SDO A14, SYNCn C16 (active-low), address D16/E15/E16.
- Bias DAC CLRn: A15, active-low, held at 1.
- Bias output switch SWEN: AV11, 1 = on.
- 2 MHz regulator sync: AU12.
- SPARE triggers.
- FANFAILn/OVERTEMPn inputs (AT10, AR10), the only pins with `PULLDOWN`.

In the lab image every output goes through `rfb_gate` OBUFTs with `T = ~en`, and
`en` resets to 0 (`hdl/rfb_gate.v`). Gated outputs are therefore high-impedance
with no pull (`ios.xdc:146-147`).

**RISC-Q constrains no RF-board pin.** Its only `PACKAGE_PIN`s are three LVDS_25
clock pairs:
- dspClk: E10/E9
- sysref: E11/D11
- hostClk: G12/G11

These are in `vivado-scripts/riscvsoc-bd/constraints-zcu216.xdc:8-18`. WR builds
add the GTY refclk on T34/T35 (`constraints-wr.xdc`). So no RISC-Q pin overlaps an
RF-board pin. Neither design sets `BITSTREAM.CONFIG.UNUSEDPIN`; a grep of both
trees for UNUSEDPIN, PUDC and PULLTYPE found nothing.

**What Vivado does to unused pins.** This comes *from memory, not from a file in
either repository*: the UltraScale+ default for unused user I/O is a weak internal
pull-down, of order tens of kΩ. If that holds, then under RISC-Q every RF-board
line is weakly low instead of floating:
- BRD_SEL = 0: no card selected. Safe.
- PE_LE and the clocks are low: idle.
- CSn and SYNCn are low: filter/expander address 0 and bias DAC 0 are *selected*.
  With their clocks held low nothing shifts in, but these are long, weakly held
  lines into the box.
- **CLRn low asserts the bias DAC clear.** From memory, the DAC goes to its clear
  code.
- **SWEN low switches all eight bias outputs off.**
- The 2 MHz regulator sync stops. The regulators presumably free-run (inference).

Whether the box has its own pulls or level translators on these control lines is
not documented here; only the presence lines' 4.7 kΩ to 3.3 V is (`NOTEBOOK.md`).
Pulls on the box would beat the internal ones.

**Risk.**
1. Flux bias drops out for the whole RISC-Q session (SWEN, and possibly CLRn).
2. A glitch on a weakly held clock with a chip-select asserted could clock a
   partial word into expander/filter address 0 or bias DAC 0.
3. Card state is otherwise held: expanders, attenuators and filters keep their
   last values. Readout amplifiers are off only because the switch runs the RF
   before-half first.
4. The CLK104 mux select (G10/H11) and the PMOD pins are left undriven.

On the way back, the RF-board set-up on this base re-initialises the bias DACs to
0 V anyway (`test_rf_load_forces_bias_zero`).

A possible mitigation, not done here, would be extra constraints in RISC-Q's xdc:
`PULLUP` on CSn (AP12), SYNCn (C16) and CLRn (A15), and a pull-down on BRD_SEL
(AU10). These are pulls only, no drive.

**Read back after each swap.**
- Before the switch: the `release` record in the reply, which has amplifiers off
  and read back, plus an `rf_get` just before.
- During RISC-Q, measured externally: bias outputs (open or 0 V?), box supply
  currents, and whether the 2 MHz sync is present.
- After the switch back, from `reset.rf.found_after_load` and `after` in the reply,
  then `rf_get`:
  - card IDs (expander GPIO bits 4-7)
  - amplifier, supply and power-down latches
  - LMH6401 gain
  - ADMV8818 switch and filter
  - bias DAC setpoints, and CONFIG1 = 0x4e00
  - RF-ADC attenuation and ADC flags
  - `rfb_gate_gpio` status: present, alarm lines high, outputs enabled
- The PE43705 attenuators are write-only: re-write them. SWEN reads back only as
  the last value written.

## Untested until a board slot

None of these has been tried:
- RISC-Q's server on the board. The README asks for Python >= 3.10 and Pyro5 +
  serpent. If the board's PYNQ Python is older, `--riscq-python` must point to
  another interpreter that can still import `pynq`, `xrfclk` and `xrfdc`.
- Whether the QickSoc's CMA buffers are really free after `release()`. RISC-Q needs
  `cores x 16 MB` (`grep -i cma /proc/meminfo`).
- Whether two pynq users, our process (idle) and the child, coexist after the
  child's overlay download.
- How long bring-up takes; the 300 s ready timeout is a guess.
- How the child behaves on SIGTERM (Pyro5 `requestLoop` with Python's default
  handler should just exit).
- QICK reload after RISC-Q, including the clock chips.
- Any DAC output while switching. Between the child's stop and the QICK load the
  RISC-Q bitstream is still in the PL, and nothing guarantees its DACs are quiet
  then.
- The name-server entries against the lab's real name server.
- Everything in Task A that depends on the unused-pin default and the box's
  control-line circuitry.
