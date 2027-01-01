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
ex.readout_levels(q1).simulate(live=False).apply()      # makes results populations, and lets the board decide on outcomes

t = sweep(0, 20*us, 41, 'time')
echo = q1.half().wait(t/2).pi().wait(t/2).half().sync().measure()
print(echo.times())                          # at the last point of the sweep; times(0): at the first
```

Read the table against the task: does each pulse start when it should, on the right tone, with the right phase? `when` is `e` or `g` for a pulse that plays only for that outcome. In code it is a list of dicts:

```python
half1, pi, half2 = [x for x in echo.times() if x['tone'] == 'qubit.drive']
assert abs((pi['start'] - half1['end']) - (half2['start'] - pi['end'])) < 2*ns
r = echo.simulate(300, fit='decay', live=False)
print(r)
print(r.fit.ok, r.population[:3])
```

`run()` is `simulate()` on the board. Check `r.fit.ok` before you use a fitted value; `r.apply()` refuses an untrusted one.

## How to say it

| Task | Write |
|---|---|
| A, then B on another line | `A.then(s4).swap()`, or `p.sync()` between them |
| A and B together | `q1.pi().on(s7).swap()`, or no sync between them |
| 20 ns between them | `A.then(s4).wait(20*ns).swap()` |
| everything in series | `with p.series(gap=20*ns):` |
| a value the board steps through (at most two, equal steps) | `sweep(start, stop, points, 'name')` |
| anything else that varies: a loop count, a shape, a seed | `p.scan('name', values)` in an `@ex.experiment` |
| another frequency, length or gain once | `q1.pi(freq=3560)`, `s4.swap(flat=100*ns)`, `q1.pi(gain=g)` |
| a phase or an offset on top of the calibrated one | `phase=90`, `detune=0.5` |
| a virtual Z | `q1.turn(90)` |
| if excited | `with p.if_(m.excited):`, otherwise `with p.else_():` |
| reset | `q1.reset()` |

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
both = s4.swap(flat=100*ns).on(s7).swap(flat=300*ns).then(q1).pi().sync().measure()
print(both.times())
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

A 2D sweep: the one used first is the outer axis. `r.iq` has the shape `(gain, phase)` here, `r.axes` holds both, `r.x` is the last one:

```python
g, a = sweep(0, 0.1, 11, 'gain'), sweep(0, 360, 9, 'phase')
r = q1.half().pi(gain=g, phase=a).sync().measure().simulate(100, live=False)
print(r)
```

## Traps

- **The simulator has one qubit**, at `setup.simulated['f_q']`. Pulses far from it are checked and timed, but have no effect on the result. A warning names them. Judge such a program by `times()`, never by its simulated curve.
- **Times are rounded to the clock** (1.8 ns on most images). `r.x` and `times()` say what really plays. With Gaussian ramps, the reported flat part can be a clock cycle off; the total length is right.
- **A program that begins with a measurement or a reset** leaves only 5 us between shots. On a board, give `relax=` if the qubit should cool or modes should empty.
- **After every load of an image** the readout's phase is different: run `readout_levels` again and apply it.
- **`s4.wait(t)` holds only `s4`'s tone.** `p.wait(t)` is a sync plus `t`, for all.
- **Warnings count.** Overlapping drive and readout, shared tones and unanswered pulses are warnings, not errors.

## Not possible yet

Reading two qubits in one program. Two outcomes in one condition. A measurement or a virtual Z inside a condition. Anything after the last measurement once there was a sync. A train over two tones. If a task needs one of these, say so; don't approximate it silently.

## When you hand a program to a person

Keep it short and name things after what they are. Show `draw()` and the program itself. Say what was simulated and what ran on a board, and give the run's link (`setup.runner.last`).

## When you change the library

Examples in these pages are run by `slab/tests/test_qick2_docs.py`. `reference.md` is generated: `python slab/tools/qick2_reference.py`. Every error should say what to write instead.
