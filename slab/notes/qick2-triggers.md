# Trigger outputs in QICK II

Digital outputs on the ZCU216's PMOD connectors, timed by the same players as the pulses. Simulated, and built into a full image for BF5
(`setups/bf5-trig.toml`, UID 0xB10FFDBC, timing met: WNS +0.017 ns); **not measured on a board** (`q2t31_trig.py` is the scope test).

## What it does

A trigger output is a tone player with pins in place of its generator. Each of its pulses says which pins are high, and for how long.
Everything else is what a tone has: blocks, loops, slots, starts at a given time, branches on result bits, late and lost flags, the
conductor's commands, the table loader.

- An output has 1 to 8 pins; an image has at most 8 outputs. Pins that need separate schedules belong to separate outputs.
- Pattern: the pulse's gain, bit k for the output's pin k (no scaling). It can be a slot. Between pulses all pins are low.
- Times and lengths are in G cycles (1.81 ns at N = 36), from 1 cycle up. Pulses one right after the other do not glitch: a pin that
  is high in both stays high.
- A trigger and a DAC pulse for the same player time leave the fabric in the same clock cycle. The RF-DAC then adds its own latency,
  so the pin is *earlier* than the pulse at the connector, by an amount not measured yet. The description file has
  it as `dac_minus_pin_ns` with `"measured": false`. Correct for it with `at`, once it is known.
- Pins are low from configuration on, in reset, and until the first pulse. A pin in `invert` is active low: it idles high and
  the pattern keeps its meaning. **Before the image is loaded, the pin's level is the board's, not ours.**

## Configuration

```toml
[[triggers]]
name = "trig0"                                  # default: trig0, trig1, ...
pins = ["PMOD0_0", "PMOD0_1"]

[[triggers]]
name = "gate"
pins = ["PMOD0_3"]
invert = ["PMOD0_3"]                            # active low
```

Without `[[triggers]]` the image is exactly what it was: same configuration hash, same generated files.

Pins are `PMOD0_0` to `PMOD0_7` and `PMOD1_0` to `PMOD1_7`, 1.8 V CMOS. `PMOD0_k` is the pin of tProc trigger k in
the stock image, so a cable that worked there works here. `PMOD1_0` is an *input* (external start) in the stock image: check what is connected
before you drive it. 1.8 V is the level at the FPGA; the board has level shifters
on the way to the connector (the ports are named `_LS`), so measure the level and the edge there before connecting an instrument.

`firmware/qick2/configs/t1-triggers.toml` is the example used by the tests.

## In a sequence

```python
seq = [
    dict(type="delay", t=0.5),
    dict(type="trigger", out="trig0", pins=[0], length=0.05, at=-0.2),     # 0.2 us before the pulse
    dict(type="pulse", name="pi", gen="drive", style="const", freq=4000, gain=0.3, length=0.1),
    dict(type="trigger", out="gate", length={"sweep": [0.1, 2.0]}),        # all of its pins
]
```

- `pins`: positions in the output's list or names; absent means all of them. `length` and `at` are in us and can be swept.
- `at` counts from where the next pulse would start (default 0). In a readout's `with` list it counts from the final readout's pulse.
- A trigger moves nothing else and does not make the shot longer. Triggers on one output may overlap: a pin is high while any of
  them asks for it.
- One that would start before the shot is refused; put a delay first.
- A trigger that depends on a measurement is not offered here. The hardware can do it (a branch on a result bit).

## Tables and registers

`qick.qick2.trig.tables([(start, length, pins), ...])` makes a block from times in G cycles. Load and start it as for a tone, with the
output's name: `q2.load_tables("trig0", tb)`, `q2.start_at("trig0", 0, T)`.

For checking a cable: `q2.trigger_force("trig0", pins=[0, 1], levels=[0])` holds pin 0 high and pin 1 low; `q2.trigger_force("trig0")` lets
go; `q2.trigger_levels("trig0")` reads the levels. `q2.trigger_invert` changes the active-low pins until the next load.

In C, `Q2_TRIG_<NAME>` in `q2_build.h` is the command target; `Q2_NTRIG` their number. In the emulator, `Result.pins` has every edge as
(system time, level) per pin.

## How it is built

`firmware/qick2/hdl/q2_dig.sv` takes the player's wave records through the same queue and issue rule as the generator, then
through a delay (35 cycles in the slim images with N = 36) that matches the generator and the DAC path, then through one output register per pin.
The player is always the slim one. Region and command numbers follow those of tones and readouts, which do not move.

Constraints: nothing that shares a clock with the chip reads these pins, so there is no output setup or hold time to meet. What
counts is that the delay from clock to pin is the same in every build and for all pins. So the delay from the last register to the pad
is bounded (4 ns) rather than left free. On the real pads it came out at 2.8 to 3.1 ns, 2.0 ns of it the pad itself: 0.23 ns between pins.

Registers inside the I/O blocks would make that spread 0.03 ns, but they cannot be used: in the PMOD banks they need a clock period of 8 ns or
more, and G is 1.8 ns. The registers therefore stay in the fabric.

## Checks

- RTL against the emulator, edge for edge, from register writes to pins (`Q2_CASES=trig firmware/qick2/sim/run_core.py`): records of
  1 to 5 cycles in a row, forty 1-cycle records in a row, a pattern from a slot, repeats, a branch on a result bit, an active-low pin, forced
  pins, a DAC pulse at the same time, and a sequence of `seq.py` played by the conductor. All equal, for a slim image
  (`t1-triggers.toml`, two outputs) and for one with full players.
- All other cases of the core bench pass with trigger outputs in the image.
- The comparison catches errors: with the pins one clock late, with a one-cycle gap at the end of each record, with two pins swapped, or
  with the emulator's prediction shifted by one clock, the run fails (`Q2_TRIG_NEG=late`, `glitch`, `pins`, `emulator`).
- `slab/tests/test_qick2_trig.py`: configuration errors, unchanged files without triggers, tables, driver, sequences on the dry board.

## Size

Placed and routed on the real PMOD pads at 553 MHz (`slab/sim/qick2_trig/`), 8 pins:

| | LUT | FF | RAMB36 | DSP |
|---|---|---|---|---|
| player | 4242 | 8073 | 11.5 | 12 |
| pins (`q2_dig`) | 134 | 246 | 0 | 0 |
| device share, both | 1.0 % | 1.0 % | 1.1 % | 0.3 % |

For comparison: the slim player with its generator's paths is 4914 LUT and 10467 FF ([qick2-slim-player.md](qick2-slim-player.md)). Slack +0.145 ns setup, +0.010 ns hold.

The player is far larger than the pins. Prefer one output with several pins to several outputs, where the pins can share a schedule.

## Limits

- A record is at most 65535 G cycles long; the software splits longer triggers without a gap.
- Resolution is one G cycle; there is no finer delay.
- Jitter, rise time and the offset to a DAC pulse need a measurement on a board.
- With `invert`, the pin goes to its idle (high) level when the image has loaded, not before.
