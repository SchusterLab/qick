# Starting points for the configurator

One file per experiment setup, in the ordinary configuration format (`python3 q2.py schema`). The form
(`python3 configurator/server.py`) lists them. None has been built yet; sizes are estimates.

| File | Setup | State |
|---|---|---|
| `bf1-four-chips` | 4 chips, 3 of the 6 qubits of each at a time; all 24 in two rounds | ports from the setup's records; fits |
| `bf1-four-chips-4` | 4 chips, 4 qubits of each at a time | the same; tight. 16 readouts is the most with readout bits |
| `bf1-two-chips` | 2 chips, all 6 qubits of each at once | the same; fits |
| `bf5` | the 3D RAQM experiment: qubit, sidebands, coupler flux (four tones at once), manipulate modes, direct storage drive, one readout | ports from the setup's records; fits. N = 36 keeps the drives' images off the qubit and the modes (see the file) |
| `bf5-trace` | the same with averaged time traces (4096 bins in up to 256 rows), a raw capture of 32768 samples and tile sync; it switches DAC 30 on, fed with zeros |
| `bf5-trig` | the same as `bf5` with eight trigger pins (PMOD0) in two independent outputs | built: UID 0xB10FFDBC, WNS +0.017, WHS +0.010 ns, bus skew met; runs on BF5 with its pins low, as `bf5` (12-30); pins not yet on a scope |
| `raqm` | the planar device: qubit and buffer drives, coupler pump with its cancellation tone, one readout | draft: the roles are from the device design, **the ports, the readout's mixer and its LO are placeholders**: it has no board yet. The pump and its cancellation tone must be simultaneous and phase coherent |

**One player per qubit.** Simultaneous benchmarking and T1, T2 or echo tracking need sequences that do not depend on each other, so each
qubit measured at the same time needs its own player. A qubit is never driven and read at once, so the same player also plays its readout tone.
The readout uses phase frame 1, so the gates' virtual phases in frame 0 do not reach it (checked in the emulator:
`slab/tests/test_qick2_configurator.py`). A multi-tone block for the readout would cost about 17k LUT and 30k registers per chip more.
