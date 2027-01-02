# QICK II experiments: for agents

You write or read qubit experiments with `qick.qick2.experiments`. This page is enough for most tasks. More: [guide.md](guide.md) (every feature with an example), [reference.md](reference.md) (every name and option). You should not need the source; if you did, the docs have a gap worth reporting.

## Rules

1. **Units are us, MHz, degrees.** Write `20*ns`, `3.5*GHz`. Gains are fractions of full scale, -1 to 1.
2. **Every tone keeps its own time.** Same tone: one after the other. Different tones: together, even on the same DAC, until a `sync`. There is no automatic ordering.
3. **Put a sync before `measure()`.** A qubit's drive and its readout are different tones.
4. **Lines on one tone can't play together.** They take turns. `print(setup.tones)` shows which lines share one.
5. **Check `print(x.times())` before you run.** It is read from the compiled program. Running without an error does not prove that the timing is what was asked for.
6. **A program ends with a measurement**, and measures one qubit (as often as you like).
7. **Pulses come from the setup** (`q1.pi()`, `s4.swap()`). Don't copy calibrated numbers into a program; change them with `setup.set(...)` or by applying a result.
8. **Use a template if there is one.** `ex.templates()` lists them.

## Write, check, run

```python
from qick.qick2 import experiments as ex
from qick.qick2.experiments import ns, us, sweep

setup = ex.Setup.demo()                      # q1, q2; s4 and s5 share a tone, s7 has its own. Or ex.Setup.load('file.json')
q1, q2, s4, s5, s7 = setup.q1, setup.q2, setup.s4, setup.s5, setup.s7
ex.rabi(q1).simulate(live=False).apply()                # the pi pulse first: 'excited' is defined as what it makes
ex.readout_levels(q1).simulate(live=False).apply()      # makes results populations, and lets the board decide on outcomes

t = sweep(0, 20*us, 41, 'time')
echo = q1.half().wait(t/2).pi().wait(t/2).half().sync().measure()
print(echo.times())                          # at the last point of the sweep; times(0): at the first
```

Read the table against the task: does each pulse start when it should, on the right tone, with the right phase? A `*` marks a gain, phase or frequency that changes in the sweep. `when` is `e` or `g` for a pulse that plays only for that outcome. In code it is a list of dicts:

```python
half1, pi, half2 = [x for x in echo.times() if x['tone'] == 'qubit.drive']
assert abs((pi['start'] - half1['end']) - (half2['start'] - pi['end'])) < 2*ns
r = echo.simulate(300, fit='decay', live=False)
print(r)
print(r.fit.ok, r.population[:3])
```

`run()` is `simulate()` on the board. Say what the run is for: `run(title='T1 of q1 after the warm-up')`, not only which experiment it is; labdev shows it and refuses jobs without a description. Check `r.fit.ok` before you use a fitted value; `r.apply()` refuses an untrusted one.

## How to say it

| Task | Write |
|---|---|
| A, then B on another line | `A.then(s4).swap()`, or `p.sync()` between them |
| A and B together | `q1.pi().beside(s7).swap()`, or no sync between them |
| 20 ns between them | `A.then(s4).wait(20*ns).swap()` |
| everything in series | `with p.series(gap=20*ns):` |
| a value the board steps through (at most two, equal steps) | `sweep(start, stop, points, 'name')` |
| anything else that varies: a loop count, a shape, a seed | `p.scan('name', values)` in an `@ex.experiment` |
| another frequency, length or gain once | `q1.pi(freq=3560)`, `s4.swap(flat=100*ns)`, `q1.pi(gain=g)` |
| a phase or an offset on top of the calibrated one | `phase=90`, `detune=0.5` |
| a virtual Z | `q1.turn(90)` |
| if excited | `with p.if_(m.excited):`, otherwise `with p.else_():` |
| reset | `q1.reset()`; its own pulses per round, f too: `q1.reset(pulses=['pi', ('pi', 'pi_ef'), 'pi'], name='reset')` |
| read in another way (shorter, stronger, shaped, weighted) | `q1.measure('first', readout='mid')`, `q1.reset(2, readout='mid')` |
| how many shots read e, under a condition | `f, err, n = r.fraction('last', before='g')` with `keep_shots=True` |
| a stricter threshold that follows the calibration | `threshold='3.2 sigma from g'` in `measure`, `reset` or a named readout |
| a long scan that may be stopped | `p.scan` outside, `p.sweep` inside; `labdev cancel` keeps what is finished, `r = e.collect('RUN')` reads it |

A `with` block for programs with structure:

```python
with ex.Program() as p:
    q1.half()
    p.sync()
    m = q1.measure('before')
    with p.if_(m.excited):
        q1.pi()
    p.sync()
    q1.measure('after')
print(p.times())
r = p.simulate(1000, live=False)
print(r.excited('before'), r.excited('after'))
```

Two lines at once, then the qubit when both have ended:

```python
both = s4.swap(flat=100*ns).beside(s7).swap(flat=300*ns).then(q1).pi().sync().measure()
print(both.times())
```

A setup from nothing. `ex.Setup('no-such-image')` followed by `.tones` lists the images there are:

```python
mine = ex.Setup('bf5')
print(mine.tones, mine.inputs)
mine.add('q1', tone='qubit.drive', freq=3500, T1=40*us, pulses=dict(pi=ex.gauss(20*ns, gain=0.1), half=ex.gauss(20*ns, gain=0.05)),
         readout=dict(tone='readout.tone', input='ro0', freq=750, gain=0.05, length=1.5*us, delay=0.2*us))
mine.add('s1', tone='coupler.a', freq=870, pulses=dict(swap=ex.flat_top(60*ns, sigma=5*ns, gain=0.1)))
mine.simulated.update(f_q=3500.3, f_r=750.2, pi_amp=0.08, sigma_us=0.035, t1=40, t2=30)      # what the simulated qubit is really like
print(ex.spectroscopy(mine.q1).simulate(live=False))
```

An experiment with settings, a scan and an analysis:

```python
@ex.experiment(show='population', shots=500)
def many_swaps(p, q, line, step=10.0, most=6):
    """N swaps in a row, each turned by ``step`` degrees more."""
    n = p.scan('swaps', range(1, most + 1))
    for k in range(n):
        line.swap(phase=k * step)
    p.sync()
    q.measure()

e = many_swaps(q1, s4)
print(e.times(swaps=3))
```

Several ways to read one qubit. Name them in the setup, by what is different from `readout`. Levels, threshold, phase and weights are never taken over from a different pulse or window, so calibrate each:

```python
setup.set('q1.readouts.mid', dict(length=1*us, gain=0.04, segments=[(0.2, 1, 0), (0.8, 0.5, 0)]))    # (us, part of the gain, deg)
ex.readout_weights(q1, readout='mid').simulate(live=False).apply()    # optional: weights over the window
ex.readout_levels(q1, readout='mid').simulate(live=False).apply()
setup.set('q1.readouts.strict', dict(like='mid', threshold=1.2 * q1.reads('mid').threshold))
r = q1.reset(2, readout='strict').half().sync().measure('first', readout='mid').sync().measure('last').simulate(500, live=False)
print(r.excited('first'), r.excited('last'))
```

A 2D sweep: the one used first is the outer axis. `r.iq` has the shape `(gain, phase)` here, `r.axes` holds both, `r.x` is the last one:

```python
g, a = sweep(0, 0.1, 11, 'gain'), sweep(0, 360, 9, 'phase')
r = q1.half().pi(gain=g, phase=a).sync().measure().simulate(100, live=False)
print(r)
```

## How to read a program

`half` is a pi/2 rotation, `pi` a pi rotation, `swap` whatever the setup calibrated under that name. A pulse starts when the last one on its tone has ended. `.then(x)` waits for everything before it, on all lines, then goes on with `x`; `.beside(x)` goes on with `x` at the same time. `.sync()` waits for all lines and stays on the same one. `.wait(t)` after `.then(x)` counts from the end of everything before. `flat=` is the length without the ramps, which still play. A chain never changes: `a.pi()` is a new program and `a` is as it was. `180*t` with `t` in us is 180 degrees per us. `p.scan` builds the program once per value, so its value is a plain number; a `sweep` is not, and cannot decide an `if` or a `range`.

Calibrated values are those of the setup **when the program runs**, not when it was written. A number you took out yourself (`g = q1.pi.gain`) stays what it was.

## Traps

- **The simulator has one qubit**, at `setup.simulated['f_q']`. Pulses far from it are checked and timed, but have no effect on the result. A warning names them. Judge such a program by `times()`, never by its simulated curve.
- **Levels are only as good as the pi pulse.** With a weak one `readout_levels` still succeeds, and populations come out above 1. Calibrate, then run it again.
- **The demo's `q2` has no readout.** Drive it, read `q1`, or give it one with `setup.set('q2.readout', {...})`.
- **Times are rounded to the clock** (1.8 ns on most images). `r.x` and `times()` say what really plays. With Gaussian ramps, the reported flat part can be a clock cycle off; the total length is right.
- **A program that begins with a measurement or a reset** leaves only 5 us between shots. On a board, give `relax=` if the qubit should cool or modes should empty.
- **After every load of an image** the readout's phase is different: run `readout_levels` again and apply it.
- **One set of weights per program**: the readout has room for one. Measurements without weights can stand beside it.
- **`s4.wait(t)` holds only `s4`'s tone.** `p.wait(t)` is a sync plus `t`, for all.
- **Warnings count.** Overlapping drive and readout, shared tones and unanswered pulses are warnings, not errors.

## Not possible yet

Reading two qubits in one program. Two outcomes in one condition. A measurement or a virtual Z inside a condition. Anything after the last measurement once there was a sync. A train over two tones. If a task needs one of these, say so; don't approximate it silently.

## When you hand a program to a person

Keep it short and name things after what they are. Show `draw()` and the program itself. Say what was simulated and what ran on a board, and give the run's link (`setup.runner.last`).

## When you change the library

Examples in these pages are run by `slab/tests/test_qick2_docs.py`. `reference.md` is generated: `python slab/tools/qick2_reference.py`. Every error should say what to write instead.
