# QICK II experiments: getting started

A library for qubit experiments that read like what they do. This is a whole Ramsey experiment, run and fitted:

```text
t = sweep(0, 20*us, 61, 'time')
q1.half().wait(t).half(phase=180*t).sync().measure().run(fit='ramsey')
```

| If you | read |
|---|---|
| are new here | this page; about what you need for a first experiment |
| are an agent, or want the rules on one page | [AGENTS.md](AGENTS.md) |
| want to do something this page doesn't show | [guide.md](guide.md) |
| look for a name, an option or a template | [reference.md](reference.md) |

It is a draft, for images with the QICK II player. It does not run on the stock tProc v2 firmware.

## 1. Try it without a board

You need Python with numpy, scipy and matplotlib, a C compiler (the simulator builds the board's own program), and this repository: `pip install -e .`

`Setup.demo()` is a made-up setup. Nothing in this section needs hardware.

```python
from qick.qick2 import experiments as ex
from qick.qick2.experiments import ns, us, sweep

setup = ex.Setup.demo()
q1 = setup.q1
setup
```

`q1` is a qubit with two calibrated pulses, `pi` and `half`. Its calibration is off on purpose. Most standard experiments exist as templates. Look at one before it runs:

```python
e = ex.rabi(q1)
e.draw()
```

Then run it on the simulator, and look at the result:

```python
r = e.simulate(shots=500)
r.plot()
print(r)
```

The last lines say what it would change in the setup: the gain of `pi`, and of `half` with it. Nothing changes until you say so:

```python
r.apply()
```

Now that the pi pulse is right, show the setup what excited and not excited look like. From here on results are populations:

```python
ex.readout_levels(q1).simulate().apply()
```

## 2. Write your own

A program is a chain of pulses and waits that ends in a measurement. Write it in one line, or line by line in a `with` block; the two are the same:

```python
t = sweep(0, 20*us, 61, 'time')
ramsey = q1.half().wait(t).half(phase=180*t).sync().measure()
```

```python
with ex.Program() as ramsey:
    t = ramsey.sweep('time', 0, 20*us, 61)
    q1.half()
    q1.wait(t)
    q1.half(phase=180*t)
    ramsey.sync()
    q1.measure()
```

Two habits avoid most mistakes:

**Know when things play.** Every tone keeps its own time. Pulses on one tone follow each other; pulses on different tones start together unless a `sync` stands between them. That is why there is one before the measurement: the qubit's drive and its readout are different tones.

**Look before you run.** `draw()` shows a picture, `times()` the same as a table:

```python
ramsey.draw()
print(ramsey.times())
```

```python
r = ramsey.simulate(300, fit='ramsey')
r.plot()
print(r)
```

## 3. Describe your own setup

A setup says what is connected to which output and how it is calibrated. Start with what you know; the experiments fill in the rest.

```python
from qick.qick2.experiments import gauss, flat_top

mine = ex.Setup('bf5')                       # the image: a name in firmware/qick2/setups or configs, or the folder of a delivered image
print(mine.tones)                            # its outputs, and what hangs on each
print(mine.inputs)                           # its readouts

mine.add('q1', tone='qubit.drive', freq=3563.6, T1=100*us,
         pulses=dict(pi=gauss(20*ns, gain=0.1), half=gauss(20*ns, gain=0.05)),
         readout=dict(tone='readout.tone', input='ro0', freq=750.1, gain=0.05, length=1.5*us, delay=0.2*us))
mine.add('s4', tone='coupler.a', freq=868.6, pulses=dict(swap=flat_top(60*ns, sigma=5*ns, gain=0.13)))
mine
```

`T1` sets how long to wait between shots. Anything with a `readout` can be measured. Everything else is a line: a storage mode, a sideband, a coupler. Change a value with `mine.set('q1.pi.gain', 0.09)`, keep the setup with `mine.save('mine.json')`, and get it back with `ex.Setup.load('mine.json')`. To try your setup on the simulator, say what the simulated qubit is like: `mine.simulated.update(f_q=3563.9, pi_amp=0.08, sigma_us=0.035, t1=40, t2=30)`.

The usual order for a new qubit: `resonator`, `spectroscopy`, `rabi`, `readout_frequency`, `readout_levels`, `ramsey`, `drag` (twice: wide, then close), `fine_gain`. Apply each before the next. On a board, try the readout at lower gain too, with a longer window: a strong readout can disturb the qubit, which shows in `reset_check`.

## 4. Run on a board

The same program, `run()` instead of `simulate()`. The setup has to name its board, here through labdev, the lab's measurement system:

```text
setup.board = dict(setup='bf5', image='bf5-trig', home='v2l')   # home: the image to put back afterwards
setup.start(hours=2)                         # reserves the board and loads the image
ex.readout_levels(setup.q1).run().apply()    # after every load: the readout's phase has changed
r = ramsey.run(1000, fit='ramsey', title='Ramsey of q1 after the new LO power')     # what it is for, a few words
setup.runner.last                            # the run's page
setup.finish()                               # puts the other image back and frees the board
```

Without labdev, give the setup a runner yourself: `setup.runner = ex.Board(client)`, with a client of `qick.boardserver`.

## When something is wrong

Mistakes are caught before anything plays, and the message says what to write instead. If a result looks odd and there was no message, print `times()` first: nearly always something played at another time than you thought.
