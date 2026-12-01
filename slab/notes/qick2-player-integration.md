# QICK II tone player beside the tProc (proposal section 8, step 3)

Status: 2026-11-29. The player, an AXI-Lite/AXI-stream wrapper, a block-design
option and a Python driver are in place. A simulation bench runs tProc-port command words
through the wrapper and player into candidate B's generator (`sg_b_top`). It matches the
emulator sample for sample, and the flags read back agree. **Nothing has been built in
the full design.** That is deliberate: the generator's in-design timing is being fixed
first, and builds run one at a time. The block design is generated but not yet
validated in Vivado. The tProc is not modified.

| What | Where |
|---|---|
| Wrapper (SystemVerilog): AXI-Lite tables/flags, tProc command port, wave words out | `firmware/ip/qick2_player_v1/src/qick2_player_axi.sv` |
| Verilog top for the block design (module reference) | `firmware/ip/qick2_player_v1/src/axis_qick2_player_v1.v` |
| Block design option | `firmware/projects/slab_tprocv2_216/make_bd.py --sg-b --player` |
| Driver: pulse list -> tables, register loads, command words, read-back | `qick_lib/qick/qick2/player_drv.py` |
| Table word layouts (shared by the driver and the benches) | `qick_lib/qick/qick2/player_layout.py` |
| Bench: tProc port -> player -> generator, against the emulator | `slab/sim/qick2_player/tb_integ.sv`, `integ_check.py` |

## Connection (channel 0)

```
tProc m0_axis (168 b) -> axis_cdcsync_v1_0 -> [player s_cmd_axis] player [m_wave_axis] -> axis_sg_b_v1_0 s1_axis
PS AXI-Lite (ps8_0_axi_periph, new port) -> player s_axi (tables, reset, flags, first fault)
tProc t_clk, t_time_abs -> player (time zero; as axis_sg_b_v1's TIME_ZERO = 1)
```

The tProc's existing **wave port 0** carries the commands; it is its widest timed
output, 168 bits. The data port is 8 bits in the stock design, and the trigger ports
are single bits. The port is already crossed to the generator clock by
`axis_cdcsync_v1_0` and released at the tProc's scheduled time, so the tProc program
times its commands with its usual timed instructions. With `--player`, `make_bd.py`
removes `sg_translator_0` and `axis_register_slice_4`, which sat between the crossing and
the generator: the player's time offset assumes no register slice. Other channels are
unchanged.

**Today's programs keep working on channel 0.** A word with conf bit 15 clear is
today's wave word. It is passed to the generator with `sg_translator`'s mapping. A word
with conf bit 15 set is a player command. Do not mix the two in one time window: the
player does not see passed words. A passed word in the cycle of a player pulse is
dropped and sets *wave lost*.

## Command word (the tProc's wave registers)

| Field | Bits | Meaning |
|---|---|---|
| conf[15] | 167 | 1: player command |
| conf[14:12] | 166:164 | op: 1 start (at arrival + cnotice), 2 startAt (at T), 3 slot (now), 4 slotAt (for iterations starting at or after T, rule 20), 5 frame, 6 result bits |
| conf[11:0] | 163:152 | block, slot or frame index |
| freq | 31:0 | value (slot, frame); result bits: write mask [15:0], values [31:16] |
| phase, env[15:0] | 63:32, 79:64 | T = {env[15:0], phase}, player time in cycles |

`player_drv.cmd_start`, `cmd_start_at`, `cmd_slot`, `cmd_slot_at`, `cmd_frame` and
`cmd_bits` build the words. `tproc_wave_regs` splits a word into the values for the
tProc's wave registers.

## Time

Player time is aclk cycles since tProc time zero, plus T_OFF. aclk is the generator
clock, 599.04 MHz. At time zero the player is reset; its tables are kept. The generator's
sample counter restarts at the same time zero (TIME_ZERO = 1, TZ_LOAD = 0), and the two
crossings are the same three-flop structure. **T_OFF = P_OUT + 1 + D**, where D is the
generator's issue delay from a word reaching its FIFO to its first sample. With that
value the generator's counter at a pulse's first sample is 16 x the player's start
cycle, and its phase rule (frequency x counter + word phase) gives the player's start
phase, with word phase = frame + pulse phase. D is measured by the bench:
**D = 4, T_OFF = 20** for this tree's `axis_sg_b_v1` and for the generator branch's
latest (results table). `make_bd.py` sets T_OFF = 20; re-measure when
the generator changes. A start command's T is in player time. A tProc program working
in tProc time converts with the clock ratio and this offset (open point below).

## Register map (AXI-Lite, 32-bit words)

0x00 CTRL (bit 0: hold the player in reset; set after aresetn), 0x04 SEL (table: 0 pulse,
1 schedule, 2 block, 3 lookup target, 4 slot step, 5 depths), 0x08 ADDR, 0x0C COMMIT,
0x10 SNAP, 0x14 STATUS (commit pending, snapshot pending), 0x20-0x3C DATA0-7 (the
staged word, least significant first). Snapshot, valid once STATUS bit 1 is clear:

- 0x40 FLAGS: late, overlap, stale, underrun, command lost, **slot late**, wave lost,
  unsupported, flags valid, first-fault valid, **first fault is a slot write**,
  first-fault kind, address valid, running.
- 0x44: first-fault block or slot, current block, commands queued.
- 0x48: first-fault address.
- 0x4C/0x50: first-fault cycle. 0x54/0x58: flags cycle. 0x5C/0x60: player time.
- 0x64: wave words sent. 0x68: command words received.

`player_drv.Player(mmio).load(tables)`, `.release()` and `.snapshot()` drive it.

## What the v6 wave word cannot carry

The generator plays whole clocks from the start clock. A pulse with a sub-clock start
or a ramp is played as a whole-clock, unramped pulse, and the sticky *unsupported* flag
is set. Duration is rounded up to whole clocks (nsamp = ceil(dur / 16)). The bench
builds whole-clock pulses only. The generator branch has sample-resolution starts and
ramps as build options of B, behind a different word; connecting them is the next step
of this integration.

## Bench results (xsim 2024.1, measured)

`python slab/sim/qick2_player/integ_check.py WORK [GEN_FW]`. The program is built with
the driver: a pulse list compiled to one block (4 pulses: back to back, a virtual Z on
frame 1, a phase offset, the first pulse's gain from slot 0), played 3 times per start.
The tables are loaded through the wrapper's AXI-Lite port, the envelopes through the
generator's s0_axis. These arrive on the tProc port:

1. a slot write;
2. a start;
3. result bits;
4. a timed slot write for the third iteration;
5. a timed second start;
6. after them, one of today's wave words.

The bench runs twice. The first run, with T_OFF = 0, measures D. The second, with the
measured T_OFF, must match. Expected samples: the emulator's pulse records through
candidate B's bit model (`numerics.cand_rtl_output`).

| Case | Generator | Pulses | DAC words equal | Samples differing | Flags read back | First fault | Counts |
|---|---|---|---|---|---|---|---|
| integ_seq (timed write in time: gains 20000, 20000, 9000) | this tree | 24 | 60/60 | 0 | none, as the emulator | none | agree |
| integ_late (timed write 1 cycle late: gains 20000, 20000, 20000) | this tree | 24 | 60/60 | 0 | late, slot late, as the emulator | a slot write, slot 0, cycle as the emulator | agree |
| integ_seq | generator branch, 3a4f2ac8 / b013cafe (`GEN_FW`) | 24 | 60/60 | 0 | none | none | agree |
| integ_late | generator branch, same | 24 | 60/60 | 0 | late, slot late | as the emulator | agree |

What the columns mean:

- **Counts:** wave words sent and command words received, read back. The generator's
  FIFO reads equal the pulses plus the one passed word (25).
- **Samples:** the passed word's samples lie outside the compared window. Only its issue
  is checked.
- **D:** 4 for both generators. The branch's DAC output comes 2 clocks later (word
  offset 31 against 29), which is its URAM change, after the issue point. So T_OFF = 20
  holds for both.
- **First attempt:** the passed word was placed 10 cycles after the second pass's last
  pulse. It collided with that pulse's wave word, because words leave at the start
  cycle, not P_OUT ahead. The wrapper dropped it and set *wave lost*, as designed. The
  bench now sends it 40 cycles after.

## Open points

- tProc time to player time: the clock ratio is 599.04 / the tProc's t_clk. With
  `TIME_SYNC_PERIOD` = 28 both clocks restart on the common period, so the conversion
  is exact up to the 28-cycle pattern. The driver should provide it once a tProc
  program uses startAt; today's `start` (at arrival + cnotice) needs no conversion.
- Clock-crossing constraints for the full build: the staged word, SEL and ADDR are
  quasi-static, held by the driver while COMMIT is pending. They need
  `set_max_delay -datapath_only` (or false-path) constraints in the project, like the
  other QICK blocks' crossings. Not written yet: no full build in this round.
- Block design: generated, not validated in Vivado. The module reference infers its
  interfaces from the port names and the attributes in `axis_qick2_player_v1.v`.
- Sample-resolution starts and ramps: the generator branch's build options need a wider
  word. Then CHIRP = 1 and the sub-clock offset pass through.
