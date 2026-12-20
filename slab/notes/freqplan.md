# Frequency planning: `qick.freqplan`

Where a generator's images land, which RF frequencies a readout folds
together, and which frequencies to avoid. It runs from a saved board
description (`QickConfig("soccfg.json")` or the plain dict), so it works on a
PC with no board. Nothing calls it automatically; it is a tool you call.
Frequencies are in MHz.

## Usage

Examples use `firmware/testbench/qick_testbench/soccfg.json` (today's ZCU216
clocks: DAC tile 0 at 9584.64 MS/s, ADC at 2457.6 MS/s).

```python
from qick import QickConfig
from qick import freqplan as fp
soccfg = QickConfig('soccfg.json')
```

**What the ADC folds onto my readout** (what an analog filter must reject):

```python
>>> a = fp.ro_aliases(soccfg, 0, 6950, fmin=4000, fmax=9000, bw=20)
>>> a['f_digital'], a['zone'], a['inverted']
(422.8, 6, True)
>>> [(x['f'], x['lo'], x['hi']) for x in a['aliases']]
[(4492.4, 4482.4, 4502.4), (5338.0, 5328.0, 5348.0), (6950.0, 6940.0, 6960.0), (7795.6, 7785.6, 7805.6)]
```

`a['ilv_spurs']` lists the digital frequencies of the tone's own ADC
interleaving spurs (where they land for other tones of a multiplexed readout).

**Where the DAC puts copies of my tone:**

```python
>>> fp.gen_images(soccfg, 0, 6950)
{'f': 6950.0, 'fs': 9584.64, 'zone': 2, 'nqz': 2, 'mode': 'mix-mode', 'gain_db': -2.8,
 'f_digital': 2634.64, 'images': [{'f': 2634.64, 'zone': 1, 'level_db': -5.0, 'kind': 'nyquist'}]}
```

`level_db` is relative to the tone. For interpolating generators (`axis_sg_int4`,
mux generators) the images left by the interpolation filter are listed too
(`kind='interpolation'`, `level_db=None`).

**Is this frequency clean?** An empty list means clean in this model:

```python
>>> fp.check_freq(soccfg, 7190, gen_ch=0, ro_ch=0)
[]
>>> fp.check_freq(soccfg, 6025, gen_ch=0, ro_ch=0)
[{'severity': 'warning', 'kind': 'image_in_readout', 'where': 6021.12, 'distance': 3.88, 'exact': True,
  'reason': "3.9 MHz from the point where the DAC image 1 fs_dac - f (3563.5 MHz there) folds onto
             the readout's digital frequency"}]
```

With `gen_ch` alone it checks a drive tone; with `ro_ch` alone a readout
frequency; with both a readout tone that the generator plays. For a drive that
is not the readout tone (a qubit drive on a readout line, say) give the readout
frequency as `ro_freq`: the check then reports the drive, or a DAC image of it,
folding into the readout band, plus anything wrong with `ro_freq` itself.
`nqz=` checks the DAC's zone setting against the tone; `mixer_freq=` checks the
DDS range and the interpolation passband of generators with a mixer.

**A whole band:**

```python
>>> print(fp.describe(soccfg, 5000, 8500, gen_ch=0, ro_ch=0))
5000-8500 MHz on gen 0 / ro 0: 68.4 % clean, 92.6 % ignoring estimated spurs ("caution") (edges +-50 MHz, spurs +-10 MHz)
  avoid 6011.1-6031.1 [warning]: DAC image 3563.5 in readout
  avoid 6094.0-6194.0 [warning]: ADC Nyquist edge 6144.0
  avoid 7239.9-7259.9 [warning]: DAC image 2334.7 in readout
  avoid 7322.8-7422.8 [warning]: ADC Nyquist edge 7372.8
  avoid 8468.7-8488.7 [warning]: DAC image 1105.9 in readout
  plus 40 estimated spur locations (caution); describe(..., detail=True) lists them
```

By default `describe` lists only the ranges that rest on exact arithmetic
(`warning`, `error`) and counts the estimated spur locations in one line;
`detail=True` lists those too. `check_freq(..., estimates=False)` and
`bad_ranges(..., estimates=False)` drop every issue whose `exact` is False.

`bad_ranges(...)` returns the same intervals as data
(`{lo, hi, severity, kinds, reasons}`), and `clean_fraction(ranges, fmin, fmax)`
the fraction left. The intervals are computed directly, not on a grid.

**Which clock plan suits a set of frequencies** (the tile-PLL family of
`slab/notes/clock-plan.md` on branch `lab/clock-plan`: every rate scaled by N/39):

```python
>>> fp.compare_plans(soccfg, [6950, 7190], {'N39': 1, 'N37': 37/39, 'N38': 38/39}, gen_ch=0, ro_ch=0)
[{'f': 6950, 'clean': ['N38'], 'issues': {'N39': ['clock_spur'], 'N37': ['nyquist_edge'], 'N38': []}},
 {'f': 7190, 'clean': ['N39'], 'issues': {'N39': [], 'N37': ['clock_spur'], 'N38': ['nyquist_edge']}}]
```

A plan can also be given as a config of its own instead of a factor.

## The model, and how far to trust it

| What | Basis | Severity |
|---|---|---|
| ADC aliasing: k fs ± f fold together | exact | (ro_aliases) |
| DAC images k fs ± f and their ideal sinc levels (normal mode sinc(f/fs), mix-mode sin(πf/2fs) sinc(f/2fs)) | exact for an ideal DAC; output network not included | (gen_images) |
| Nyquist edges k fs/2 of the DAC and the ADC, ± `edge_margin` (50 MHz) | location exact; the margin is a choice (mirror image ≥ 100 MHz away) | warning |
| A DAC image (≤ `rf_max`, 10 GHz) folding onto the readout's digital frequency, ± `spur_margin` (10 MHz) around the crossing | exact | warning |
| The drive, or its DAC image, folding into the readout band (`ro_freq` given), ± `ro_bw`/2 (10 MHz) | exact | warning |
| DAC set for the wrong zone (`nqz` given); tone above zone 2 | exact levels; "zones ≥ 3 typically not used" is PG269 guidance | warning |
| Fabric and tProc clock harmonics, orders 1 to `harm_order` (5) and up to `harm_max` (3 GHz), on the DAC output and aliased into the ADC, ± 10 MHz | locations exact; whether they are visible is an estimate | caution |
| ADC interleaving coincidences at multiples of fs/8 (4-way interleave, `ilv`), ± 10 MHz | locations exact (PG269 spur positions); levels unknown | caution |
| Interpolation-filter roll-off beyond `passband` (80 %) of ± f_dds/2 | estimate | caution |
| Outside the DDS range (mixer ± f_dds/2) | exact (QICK refuses it) | error |
| Outside an IMR datapath band (modes 2, 3: 0-0.20 fs, 0.30-0.45 fs, and mirrors) | PG269 band edges, approximate | error |
| DAC images that land exactly on the readout frequency for every f (when k fs_dac is a multiple of fs_adc, as in the clock-study family) | exact | info (not counted) |

So a "clean" verdict is reliable for aliasing, images and edges; the
"caution" spurs are the places worth measuring before trusting, and most of
the dirty fraction of a band comes from them (68.4 % against 92.6 % in the
example above). `describe` prints both numbers.

**Why harmonics stop at order 5.** Nothing measured on our boards says which
clock harmonics are visible. For an ideal square-wave clock the n-th harmonic
is 1/n of the fundamental (−14 dB at n = 5, −22 dB at n = 13), so the 13th
harmonic of the 200 MHz core clock should not count as much as the first of
the 599 MHz fabric clock, yet with a frequency cap alone (3 GHz) the slow
clocks contribute most of the list. The cap is a choice: `harm_order=0`
counts every harmonic up to `harm_max`, as the clock-plan study does
(5-8.5 GHz in the example: 57.8 % clean instead of 68.4 %). A spectrum of a
board's ADC input with no signal would settle which harmonics to keep.

Not modelled: converter harmonic distortion (2f, 3f), intermodulation between
tones, the ADC's analog input bandwidth, phase noise, fixed clocks (PS, AXI,
reference), and everything outside the converters.

## Relation to the clock-plan study

`slab/tools/clock_plan.py` (branch `lab/clock-plan`) uses the same rules and
default margins. Compared on today's plan (tProc core 215.04 MHz, full-speed
generator and ADC, the study's 0.1 MHz grid, and `harm_order=0`, the study's
harmonic rule), two things in the study script made it differ (both fixed on
`lab/clock-plan` on 2026-11-28):

- its `multiples()` takes one clock harmonic beyond `--harm-max` (5 x 599.04 is
  the last below 3 GHz, but 6 x 599.04 = 3594.24 is counted too); `freqplan`
  stops at `harm_max`;
- its `aliases()` uses only k fs ± f with k ≥ 0, so harmonics above fs miss
  their aliases h - k fs (for example 13 x 215.04 = 2795.52 MHz folds to
  337.92 MHz); `freqplan` includes them.

With both corrected in a copy of the script, and its image rule restricted to
the DAC tile of the generator in use, the two agree at every grid point in
3-6 GHz and in 0.05-1 GHz except four points at interval ends. Two
differences remain by design:

- `freqplan` checks the images of the chosen generator's DAC only; the study
  counts tile 0 and tiles 1-3 together for every band;
- `freqplan` drops images above `rf_max` (10 GHz). The study also counts the
  points where the image fs_dac + f crosses the readout, which in 5-8.5 GHz is
  above 14 GHz;
- by default `freqplan` counts clock harmonics only to order 5 (above).

So the numbers differ from the study's tables: 5-8.5 GHz with today's plan is
63.0 % clean here with `harm_order=0` (70.5 % with the default) against the
study's 59.0 % (56.5 % before its fix; 62.4 % with its images restricted to
tile 0).
