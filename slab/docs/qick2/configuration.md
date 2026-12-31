# Configuration and builds

An image is described by one text file: which outputs, how many tones on each, which readouts, which options. The generator writes the design from it. The idea is **one image per board**; experiments change programs and data, not firmware.

## A small example

    name = "one-qubit"

    [clocks]
    N = 36                        # G = 552.96 MHz, DAC 8847.36 MS/s

    [rf_board]
    present = false               # a bare board; with a QICK box, say which card is in which slot

    [conductor]
    memory_kb = 16

    [player]
    slim = true                   # half the logic, same behaviour
    frames = true                 # 3 phase frames per tone
    bits = true                   # result bits straight to the players

    [[channels]]                  # one DAC
    name = "qubit"
    dac = "22"                    # tile 2, block 2
      [[channels.tones]]
      name = "qubit.drive"

    [[channels]]
    name = "readout"
    dac = "31"
      [[channels.tones]]
      name = "readout.tone"
      envelope_words = 512

    [[readouts]]
    name = "ro0"
    adc = "20"
    window_queue = 16

Trigger outputs, if wanted (the pins are numbered as the stock image's triggers):

    [[triggers]]
    name = "trig"
    pins = ["PMOD0_0", "PMOD0_1"]

Complete files for real setups are in `firmware/qick2/setups`.

## From file to image

    cd firmware/qick2
    python3 q2.py check    my.toml            # every problem, each with what to do
    python3 q2.py estimate my.toml            # size, and where timing is at risk
    python3 q2.py generate my.toml OUT        # the design files
    vivado -mode batch -source OUT/build_….tcl
    python3 q2.py deliver  OUT DELIVERY       # image, programs, checksums; refuses unmet timing

There is also a form for this in the browser (`configurator/server.py`), which does the checks and the estimate while you edit.

`generate` also writes `<name>.q2.json`, which the library reads to know what is in the image, and `q2_build.h` for conductor programs. The image carries a hash of its configuration, and the library refuses an image that does not match its description.

To put a delivered image on a board that runs the board server, pack it with `slab/board-tests/qick2/make_serve_bundle.py DELIVERY OUT --keep=120`. `--keep` lets the measuring process stay for the next measurement, which saves about 6 s each time.

## What it costs

Of the chip (425,000 LUT, 80 UltraRAM), for the ten tones and one readout of `setups/bf5.toml`, estimated: 24 % of the LUTs, 32 % of the registers, 90 % of the UltraRAM.

| Block | LUT |
|---|---|
| a tone: player and generator, `slim` | about 6,000 |
| streaming | 800 per tone, and 17,000 once for the memory controller |
| a readout with 1024 weights | 1,800 |
| a trigger output, up to 8 pins | 4,400 |
| the conductor | 1,800 |

The largest image built so far has 16 tones and 4 readouts and meets timing at N = 35. Envelopes of 4096 words (7.4 µs) need 8 UltraRAM each, so ten at most. Envelopes of 128 to 512 words use block RAM instead, 1024 and 2048 words still take the 8 UltraRAM.

## Every field

{{gen config}}
