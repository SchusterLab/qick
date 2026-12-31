# Python reference

Made from the source when these pages are built. The library is `qick_lib/qick/qick2`.

| Module | For |
|---|---|
| `qick.qick2.top` | the board: load an image, tables, readouts, conductor |
| `qick.qick2.player_emu` | pulses, blocks and tables; the emulator of one player |
| `qick.qick2.player_drv` | commands, and tables from a list of pulses |
| `qick.qick2.top_emu` | the emulator of a whole image |
| `qick.qick2.seq` | compiles [sequence descriptions](sequences.md) |

A run on the board, in order:

    from qick.qick2.top import Qick2Soc
    soc = Qick2Soc("q2_bf5.bit")                # loads, checks that the image is the one described
    q2 = soc.q2
    q2.time_zero()
    q2.load_tables("qubit.drive", tables)
    q2.ro_template("ro0", 0, pinc=q2.ro_freq_word(750.1), nsamp=3320)
    q2.cond_load(program)
    q2.cond_run()
    …
    results = q2.ro_results("ro0")
    print(q2.flags())

## Pulses, blocks and tables

{{gen tables}}

{{gen python}}
