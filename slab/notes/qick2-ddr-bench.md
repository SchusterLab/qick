# PL DDR4 benchmark for QICK II streaming

The streaming design (`qick2-one-image.md`, section 2) assumes that the ZCU216's PL DDR4 sustains
6.3 GB/s, a figure scaled from published tests of other boards. This image measures it on our board:
sustained read rate, worst stall, and the ring depth each channel needs, with the design's access
pattern.

**Measured on a ZCU216, 2026-12-23** (one board, one 72 s run, no wrong data in 361 GB checked):

| Quantity | Assumed | Measured |
|---|---|---|
| Sustained reads, 16 readers, 1 KB bursts | 6.3 GB/s | 6.9 GB/s, the same for sequential, jumping and random layouts |
| Highest rate without an underrun, 16 KB rings | plan on 5.7 GB/s | 6.4 GB/s without writes, 6.0 GB/s with 0.41 GB/s of writes |
| Average latency under load | 0.5 us | 1.0 us at 4.3 GB/s, 1.2 us at 5.7 GB/s (70-100 ns without load) |
| Longest wait | about 5 us | 3.1 us with writes, 2.3 us without |
| Ring per channel | 16 KB | 2 KB is enough at 4.3 GB/s, 4 KB at 5.7 GB/s; 16 KB when one channel alone takes 2.15 GB/s |
| 16 channels at 4.3 GB/s for 20 s (1-byte record per 3.7 ns) | works | no underrun, lowest ring level 14.4 of 16 KB |

So the streaming figures in `qick2-one-image.md` stand, with 16 KB rings to spare. The 4-byte and
8-byte record spacings use 5.7 GB/s and stay slightly pessimistic. The latency in `stream.py` should
rise to about 1.2 us, which lengthens the shortest head of a stream after a branch.

| Part | Where |
|---|---|
| Traffic generator | `firmware/qick2_ddr/hdl/ddrb_gen.sv` |
| Its bench | `firmware/qick2_ddr/sim/` (`run.sh WORKDIR`, about a minute) |
| Block design, build, packaging | `firmware/qick2_ddr/vivado/` (`build.sh DIR`, then `deliver.py DIR OUT`) |
| Board test | `slab/board-tests/qick2/q2ddr_bench.py` |
| Script test without a board | `slab/tests/test_qick2_ddr.py` |

## The image

- PS, status registers, the DDR4 controller and the generator. The PS and controller settings are cut
  from the stock design at build time: 32 bits at 2666 MT/s (peak 10.66 GB/s), 256-bit port at
  333.25 MHz, 4 GiB, row-column-bank addressing, reads before writes. `deliver.py` compares them again
  in the finished `.hwh`.
- The generator sits directly on the controller's port. **There is no interconnect and no clock
  crossing between them**, so a real image will add latency (not measured here).
- All readers share one AXI ID, so data returns in the order of the requests.

### What it generates

- **17 readers**, 16 channels and the conductor, served in turn. Per reader: base, start offset, burst
  of 32 B to 4 KB, 1 to 31 outstanding bursts, a random jump every N bursts (0: sequential), and a
  drain rate (0: as fast as the memory goes).
- **One writer**: a group of bursts every N cycles, or one burst per N read bursts. It writes its own
  region, which is read back afterwards.
- **Rings are counted, not stored.** Level = bytes delivered minus bytes needed. The drain starts when
  every ring is filled to a threshold and never waits, so a negative level means late data. The
  minimum says by how many bytes.
- Every beat read is compared with a pattern computed from its address and a seed.

One reader alone can issue a burst only every 5 cycles, so a single reader with bursts under 160 B
is limited by the generator, not by the memory.

### Registers (offset from 0x4_0100_0000)

| Offset | Content |
|---|---|
| 0x00, 0x04 | ID `0x44445242`; version, readers, histogram bins, bytes per beat |
| 0x08, 0x0C | command (bit 0 start, bit 1 stop); status (bit 0 done, 1 rings filled, 2 busy, 10:8 state, 16 calibrated) |
| 0x10 - 0x50 | fill mode; read seed; write seed; ring; start threshold; run cycles (2 words, 0: until stop); log2 region; histogram shifts (gap 12:8, latency 4:0); outstanding limit; writer base, log2 region, group (31:16) and log2 beats (2:0), period, reads per write; bursts to fill; random seed |
| 0x80 - 0xF4 | results, in the order of `KEYS` in the board test |
| 0x800 + 0x40 r | reader r: base, start, drain (bytes per cycle, 16 fraction bits), configuration; at +0x20: minimum level, underruns, underrun cycles, first underrun, longest wait, longest latency, beats (2 words) |
| 0x1000, 0x1100 | latency and gap histograms, 64 bins, the last open-ended |

The generator's bus runs on the memory's clock, so reading it without that clock would hang the PS.
The test first reads `ddr_status_gpio` (0x4_0038_0000), which runs on the PS clock: calibration done,
reset released, and the memory clock's frequency. It stops there if any of them is wrong.

### Build

Vivado 2024.1, 24 minutes. Setup slack 0.193 ns, hold 0.010 ns, no failing endpoint, all 9 bus-skew
bounds met (8.4 ns to spare), 23.4k LUT (5.5 %), 26.5 block RAMs. UID 0x6E0F5999. The controller's settings are
those of the lab's released standard image. The first build was discarded: Vivado had switched on the
controller's narrow-burst support, which the stock images do not have. (`shell.tcl` now sets it off;
the three "read-only" critical warnings about the generator's port are harmless.)

## Simulation

`sim/run.sh`: **95 of 95 checks pass** (xsim). The generator runs against a memory model with random
handshakes, random gaps between bursts and refresh stalls. An independent scoreboard watches only the
bus and recomputes bytes, latency, gaps, ring levels and underruns. The faults put in, and what
reports each:

| Fault | Reported by |
|---|---|
| one flipped bit | one wrong beat, one wrong lane, the right bit |
| data from a wrong address | one wrong beat |
| a lost write burst | wrong beats when the writes are read back |
| read and write error responses | one count each |
| a beat nobody asked for; last-beat flag in the wrong place | protocol errors. Either one derails the matching until a reset, so load the image again |
| memory stopped for 9000 cycles | longest gap 9000, longest latency, the last histogram bins, level drop as in the scoreboard; no underrun with 16 KB, underruns with 4 KB |
| more asked than the memory gives | every ring underruns; writes counted as dropped |

This is a model of a memory, not of the vendor's controller: that part is first exercised on the board.

## Clocks, rails and board state

- **Clocks**: the board's 300 MHz PL clock (`default_sysclk_c0_300mhz`, as in the stock images) and
  the PS 100 MHz clock. No CLK104 clock, no external reference.
- **Rails**: only those the stock images already use for the PL DDR4. The image sets none.
- **DAC_AVTT does not change.** The image has no RF converter and no code that writes a rail. The
  board server treats an image without a converter as needing 2.5 V: with the rail at 3.0 V it refuses
  the load, and nothing changes. The test records the rail before and after.
- **No output is driven** except the DDR4's pins. The other pins float, as the lab images leave the
  RF-board lines until software opens their gate.
- **What a load does change**: the running image is gone, with its converters, tables and programs, and
  the board server first switches the readout amplifiers off, as for any load. The PL DDR4 contents are
  overwritten. Load the previous image again afterwards; as after any load, the readout phase is new.

## Running it

    python3 -m qick.boardserver import-image qick2-ddr-bench --bit image.bit --hwh image.hwh \
        --kind other --bundle bundle.tgz --entries entries.json

Load `qick2-ddr-bench`, then run its entry `q2ddr_bench` (no arguments). It took 72 s
(estimate; the limit is 10). `--soak-s 60` lengthens the two long runs, `--only paced rings` selects parts.
It prints tables and saves one JSON file with every counter and histogram of every run.
Exit code 1 means wrong data; slow memory is a result, not a failure.

## From the output to the design

| Design assumption | Where to read the measured value |
|---|---|
| 6.3 GB/s sustained (7.8 at 75 %) | "sustained read rate, 16 readers, 1 KB bursts", per address layout. `jump16k` is closest to streams; `aligned` and `random` are the bad cases |
| Plan on 5.7 GB/s | "highest total rate of 16 channels without an underrun", with and without writes |
| 16 channels at 3.7 ns per 1-byte record: 4.3 GB/s | the 4.3 GB/s rows, and the long run |
| 4-byte records at 11.2 ns, 8-byte at 20.5 ns | spacing = 16 x bytes / highest rate |
| 0.5 us average latency | "lat" in the paced rows (under load); the no-load section gives the floor |
| Refresh stops the memory for 400 ns every 7.8 us | gap histogram (12 ns bins): a group of gaps repeated about 128,000 times per second |
| Another master takes the memory for 2 us every 50 us | the `hog` rows write 20 KB every 50 us. The controller serves reads first, so this may cost less than the model assumes |
| Worst wait about 5 us | "the ring drop in time", which includes one 1 KB burst of granularity; also "wait max" |
| 16 KB per ring is enough | "smallest ring without an underrun" and "min lvl" in the long runs |
| Filling 16 rings takes 42 us | `prefill_us` in the JSON (14 KB per ring) |

If the measured rate or stall differs from the model, change `PL` in `qick_lib/qick/qick2/stream.py`
(`row`, `trfc`, `lat`, `hog`) and rerun `slab/sim/usecases/streaming.py limit` (both on the use-case
branch with `qick2-one-image.md`).

Not covered: PS traffic to this memory, the memory's behaviour over temperature, the latency of an
interconnect, and more than one AXI ID.
