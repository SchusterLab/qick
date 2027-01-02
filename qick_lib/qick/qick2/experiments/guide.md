# QICK II experiments: the guide

Every feature with an example. New here? [README.md](README.md). Agents: [AGENTS.md](AGENTS.md). Names and options: [reference.md](reference.md).

Most experiments are a few pulses and a readout. So there are three levels, and most people never leave the first:

1. **Templates**: `ex.rabi(setup.q1).run()`. Each comes with its live preview and its analysis.
2. **A program in one line**, or a few: `q1.half().wait(t).half().sync().measure().run()`. The templates are written this way, so a new experiment starts as a copy of the nearest one.
3. **The low-level description** under both, a plain dictionary. Agents can write it directly, and labdev, the lab's measurement system, takes the same one.

This is a draft (branch `lab/qick2-api`, `qick_lib/qick/qick2/experiments/`). Everything on this page was run on the simulator; the templates, conditions and trains have also run on two boards (1 January 2027).

## Start

`Setup.demo()` is a made-up setup, so you can try everything without a board. It has two qubits, `q1` and `q2`, and three storage modes, `s4`, `s5` and `s7`, that swap an excitation with the rest of the device when their line is driven (pulse `swap`). Its `q1` is badly calibrated on purpose: the real frequency is 0.15 MHz higher than the setup says, and its pulses are too weak.

```python
from qick.qick2 import experiments as ex
from qick.qick2.experiments import ns, us, sweep

setup = ex.Setup.demo()
q1 = setup.q1
ex.templates()
```

## A template

Nothing runs until you say so. Look at it first:

```python
e = ex.rabi(q1)
e.draw()
```

As text, with every pulse's start, end, gain, phase and frequency (agents and reviews of a program want this one):

```python
print(e.times())
```

`simulate()` needs no board: a model of the firmware plays every pulse, and a simulated qubit answers. `run()` is the same on the real one.

```python
r = e.simulate(shots=500)
r.plot()
print(r)
```

The analysis proposes values. They go into the setup only when you apply them. A fit that can't be trusted is refused: too much scatter, an optimum outside the scan, less than half a period.

The half pi pulse goes with it, in the ratio the two had.

```python
r.apply()
```

Calibrate the readout once the pi pulse is right, since that defines what excited means, and from then on results are populations, and the board can tell excited from not:

```python
r = ex.readout_levels(q1).simulate()
r.plot()
r.apply()
```

## On a board

A setup file can name its board. Then `run()` goes there through labdev, which makes it wait its turn and keeps the data:

```text
setup = ex.Setup.load('bf5.json')       # has board=dict(setup='bf5', image='bf5-trig', home='v2l')
setup.start(hours=2)                    # reserves it and loads QICK II
ex.readout_levels(setup.q).run().apply()     # after every load: the readout's phase has changed
r = ex.rabi(setup.q).run()
setup.runner.last                       # the run's page
setup.finish()                          # the image everybody else uses, and the board is free
```

It needs a labdev token in `~/.config/labdev/`. The stop button (Ctrl-C) cancels the run.

## When things play

One rule, everywhere: **every tone keeps its own time.** A pulse starts when the one before it on the same tone has ended, whatever the other tones do, even if they share a DAC. To put things on different tones in order, say so:

| | |
|---|---|
| `p.sync()` | everything after this starts when everything before it has ended |
| `p.sync(q1, q2)` | the same for these only; a qubit counts with its readout |
| `p.wait(t)` | a sync, and then `t` more, for all |
| `q1.wait(t)` | only this line waits |

```python
with ex.Program() as p:
    q1.half().pi().half()          # q1's own time
    setup.q2.wait(60*ns).pi()      # q2's, beside it
    p.sync()
    q1.measure()
p.draw()
```

When most things come one after the other, on whatever line, write a series: a sync before each item and at the end, here with 10 ns between them.

```python
with ex.Program() as p:
    with p.series(gap=10*ns):
        q1.half()
        setup.s4.swap()
        setup.q2.pi()
        q1.measure()
p.draw()
```

A qubit's drive and its readout are two tones, so a measurement needs a sync before it. Forget it, and the picture shows the overlap and a warning tells you. Lines that share a tone, like `s4` and `s5` here, take turns: one tone plays one pulse at a time.

Cables of different length are not a program's business. Measure the delay once and put it into the setup, `setup.set('offsets.qubit.drive', 4*ns)`: everything on that tone is held back by it, in whole clock cycles (1.8 ns on this image).

## A program in one line

Each step gives back the program so far. The same rule holds, so there is a `.sync()` before the measurement. A Ramsey experiment, in which the second pulse turns by 180 degrees per us. That looks like a detuning of 0.5 MHz, so the fringes show 0.5 MHz minus the 0.15 MHz by which the setup is wrong:

```python
t = sweep(0, 20*us, 61, 'time')
ramsey = q1.half().wait(t).half(phase=180*t).sync().measure()
ramsey.draw()
```

```python
r = ramsey.simulate(300, fit='ramsey')
r.plot()
print(r)
```

A beginning can be kept and used again. Here: reset the qubit, excite it, and see it decay.

```python
ready = q1.reset().pi()
r = ready.wait(sweep(0, 150*us, 31, 'time')).sync().measure().simulate(300, fit='decay')
r.plot()
print(r)
```

The library's `t1`, `ramsey` and `echo` take such a beginning as `before=`. With a reset in front there are only 5 us between shots; `relax=` changes that.

```python
r = ex.t1(q1, before=q1.reset(2), points=21).simulate(200, live=False)
print(r.fit)
```

`.beside(setup.s7)` goes on with another line at the same time as the first (if both are on one tone they can only take turns, and a warning says so), `.then(setup.s4)` goes on with it after everything before has ended, `.repeat(8)` repeats, `a + b` joins two.

## Your own experiment

Write the program, say what to show, say what to make of the result:

```python
@ex.experiment(show='population', shots=300)
def blink(p, q, pulses=6, points=31):
    """Several pi pulses in a row: how the gain error grows."""
    g = p.sweep('gain', 0.92 * q.pi.gain, 1.08 * q.pi.gain, points)     # stepped through on the board
    for _ in range(pulses):
        q.pi(gain=g)
        q.wait(50*ns)
    p.sync()
    q.measure()

@blink.analysis
def _(r):
    f = r.fit('parabola')
    r.propose('pi.gain', f.center)
    return dict(lowest=f.height)

r = blink(q1).simulate()
r.plot()
print(r)
```

A `with` block runs as it is, too: `p.simulate(fit='cosine')`, `p.run(1000)`. The decorator adds settings, scans and an analysis.

An outcome can decide what plays next, on the board:

```python
with ex.Program() as p:
    q1.pi()
    p.sync()
    m = q1.measure()
    with p.if_(m.excited):
        q1.pi()
    p.sync()
    q1.measure()
p.draw()
```

A condition can use any earlier measurement of the shot, more than once, for excited or (`~m.excited`) for not. `p.else_()` right after it holds what plays instead, in the same place. Its block may hold several pulses, also on other lines. They start when the outcome is known and take their time either way, so nothing after them moves:

```python
with ex.Program() as p:
    q1.half()
    p.sync()
    m = q1.measure('check')
    with p.if_(m.excited):
        q1.pi()
        setup.s4.swap()
    with p.else_():
        q1.half()
    p.sync()
    q1.measure()
p.draw()
```

To sort shots afterwards instead, name the earlier measurement and keep the single shots: `r.where(check='g')` gives the average over the shots in which it found g, and the fraction that is left.

To count instead of averaging, `r.fraction()` gives how many shots read e, its error and the number of shots, and takes the same conditions. For something rare, such as what a reset leaves, this is far more precise than the average signal:

```python
r = q1.measure('before').sync().pi().sync().measure('after').simulate(500, keep_shots=True)
f, err, n = r.fraction('after', before='g')
print('%.3f +- %.3f read e, of %d shots that began in g' % (f, err, n))
```

`p.sweep` is stepped through by the board: at most two, in equal steps. `p.scan` builds the program again for each value and gives an ordinary number, so it can be a loop count, a pulse shape or a random seed.

Randomized benchmarking is the same kind of program, here with a second qubit running its own random sequence:

```python
ex.rb(q1, others=[setup.q2], depths=(6,)).draw()
```

And swaps with two modes in turn, repeated by the hardware. A swap of `s5` also shifts the frequency of `s4` for a moment, so every later pulse of `s4` has to be turned a little. `phase_steps` says by how many degrees, here 2 per swap; the board keeps count:

```python
ex.swap_train(q1, [setup.s4, setup.s5], cycles=5, before=q1.pi(), phase_steps={('s4', 's5'): 2.0}).draw()
```

## Less common things

| | |
|---|---|
| `with p.behind(line, gain=0.05, freq=4990):` | a drive that is on for as long as the block, readout included; syncs in the block leave it out |
| `s4.turn(30)` | everything `s4` plays later is turned by 30 degrees; may be swept, `s4.turn(360*drift*t)` |
| `p.phase_steps({('s4', 's5'): 2.0})` | from here on every pulse of `s5` turns `s4` by 2 degrees, in plain pulses and in trains |
| `q1.measure(trace=True, length=3*us, delay=0)` | the signal against time |
| `q1.measure('a', readout='mid')` | with the settings of `q1.readouts['mid']`, see below |
| `q1.reset(pulses=['pi', ('pi', 'pi_ef'), 'pi'], name='reset')` | what to play in each round if the qubit was not in g; the name finds the last round in the result |
| `q1.readout_pulse(gain=0.02)` | the readout's tone alone, nothing recorded |
| `p.scan('current', values, set=source)` | `source(value)` is called before each value's program runs |
| `s4.swap(flat=t)`, `s4.swap(detune=d)` | the flat part without its ramps, from 0; an offset to the pulse's own frequency |
| `p.add(x)` | a piece: a one-line program, a pulse, a function of `p`, a list of these, or `None` |
| `setup.add('coupler', tone=.., freq=.., pulses=..)` | another line |
| `ex.shaped(length, samples)` | any pulse shape |

## Several ways to read one qubit

A quick readout in the middle of a program, a careful one at the end, a strict one for the reset: each has a name and its own calibration in the setup.

```python
setup.set('q1.readouts.mid', dict(length=1*us, gain=0.04))          # what is different from q1.readout
ex.readout_weights(q1, readout='mid').simulate().apply()            # optional
ex.readout_levels(q1, readout='mid').simulate().apply()             # its phase, threshold and levels
setup.set('q1.readouts.strict', dict(like='mid', threshold=1.2 * q1.reads('mid').threshold))

q1.reset(3, readout='strict').half().sync().measure('first', readout='mid').sync().measure('last').draw()
```

`readout_levels` also finds where the clouds of g and e lie and how wide they are. So a threshold can be given as a distance from one of them, and then it follows every new calibration: `threshold='3.2 sigma from g'` is further up and rarely takes a g for an e, `'2 sigma from e'` counts from the other side. It works in `setup.set('q1.readouts.strict', dict(threshold='3.2 sigma from g'))`, in `measure(threshold=..)` and in `reset(threshold=..)`. The calibration prints the distance of the clouds (`apart_sigma`) and how much of each was in e; a qubit that is warm at rest does not shift them.

`q1.reads('mid')` gives all settings of a readout, with those it takes over. Levels, threshold, phase and weights are only taken over when pulse and window are the same. `readout_levels`, `readout_weights`, `readout_frequency`, `resonator` and `reset_check` take `readout=` and write what they find in the right place. If a readout looks at f instead of e, as after a pi pulse on the next transition, calibrate it that way: `readout_levels(q1, readout='final', after=q1.pi_ef())`.

Two settings exist for every readout:

- `segments=[(0.2, 1, 0), (0.6, 0.5, 90)]` makes the pulse of pieces: length in us, part of the readout's `gain`, degrees. For filling and emptying the resonator quickly.
- `weights` says how much each part of the window counts. `readout_weights` finds them; you can also give complex numbers the signal is multiplied by, one per piece of the window, or the name of a `.npy` file. `states=('g', 'f')` tells other states apart than g and e, for a readout where f lies close to one of them. The readout holds one set, so a program's weighted measurements share it. After new weights, `readout_levels` has to run again, and the old levels are removed.

## What you get back

| | |
|---|---|
| `r.axes`, `r.x` | all axes by name, the outer one first; the last of them. What was really played, after rounding to the clock |
| `r.iq`, `r.population`, `r.signal` | averages: complex, as a population, as the preview shows them |
| `r.excited('name')`, `r['name']` | a measurement you named: as a population; complex |
| `r.shots` | single shots if kept |
| `r.fit`, `r.fit.err` | fitted values and their errors |
| `r.values` | what the analysis returned |
| `r.plot()`, `r.apply()`, `r.save()` | the picture; into the setup; data, program and setup in two files |

While it runs, a notebook shows the average build up. `live=f` calls your own function instead, `live=False` shows nothing. `show=` is one of population, projected, amplitude, phase, quadratures, shots.

Fits: cosine, ramsey, decay, lorentzian, parabola, valley (sin^2), line, power, resonance (of I and Q), or a function of your own.

## Mistakes

They are caught before anything plays, and the message says what to do:

```python errors
q1.play('pj')
q1.play(ex.gauss(20, gain=0.1))
q1.pi().draw()
q1.pi(gain=1.5)
setup.s4.swap().measure()
q1.pi(drag=sweep(-1*ns, 0, 11))
```

## Units

us, MHz, degrees. Write `20*ns` or `3.5*GHz` for others. Gains are fractions of full scale. `phase=` is added to the calibrated phase of the pulse; `gain=`, `freq=` and `length=` replace.

## Next to a tProc v2 program

The same Ramsey experiment. Left out on both sides: readout settings and the calibration of the pulses.

```text
class Ramsey(AveragerProgramV2):
    def _initialize(self, cfg):
        self.declare_gen(ch=cfg['qubit_ch'], nqz=1)
        self.declare_gen(ch=cfg['res_ch'], nqz=1)
        self.declare_readout(ch=cfg['ro_ch'], length=cfg['ro_len'])
        self.add_loop('t', cfg['points'])
        self.add_readoutconfig(ch=cfg['ro_ch'], name='ro', freq=cfg['f_res'], gen_ch=cfg['res_ch'])
        self.add_gauss(ch=cfg['qubit_ch'], name='g', sigma=cfg['sigma'], length=4*cfg['sigma'])
        self.add_pulse(ch=cfg['qubit_ch'], name='half1', style='arb', envelope='g', freq=cfg['f_q'], phase=0, gain=cfg['half'])
        self.add_pulse(ch=cfg['qubit_ch'], name='half2', style='arb', envelope='g', freq=cfg['f_q'],
                       phase=cfg['phase'] + QickSweep1D('t', 0, 360*cfg['detuning']*cfg['top']), gain=cfg['half'])
        self.add_pulse(ch=cfg['res_ch'], name='read', style='const', length=cfg['res_len'], freq=cfg['f_res'], phase=0, gain=cfg['res_gain'])

    def _body(self, cfg):
        self.send_readoutconfig(ch=cfg['ro_ch'], name='ro', t=0)
        self.pulse(ch=cfg['qubit_ch'], name='half1', t=0)
        self.delay_auto(QickSweep1D('t', 0, cfg['top']))
        self.pulse(ch=cfg['qubit_ch'], name='half2', t=0)
        self.delay_auto(0)
        self.pulse(ch=cfg['res_ch'], name='read', t=0)
        self.trigger(ros=[cfg['ro_ch']], t=cfg['trig'])
```

```text
t = sweep(0, 20*us, 81)
q1.half().wait(t).half(phase=180*t).sync().measure().run()
```

## What does not work yet

- **One qubit is read per program.** You can drive as many as you like, and run once per qubit that is read. The firmware can do more; the compiler under this cannot yet.
- **Conditions:** on one measurement at a time (not "both excited"), and only pulses, waits and syncs inside.
- **Several windows over one readout pulse** exist in the low-level description, but not here.
- **Two different sets of readout weights** in one program.
- **A train** runs on one tone.
- **Nothing can play after the last measurement** once there was a sync.
- **The simulator** has one qubit. The pulses of other lines are checked, but nothing physical answers them; a warning names them.
- **Real boards:** through labdev. The direct runner (`Board`, no labdev) is tested against a stand-in only.
