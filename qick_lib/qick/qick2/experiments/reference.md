# QICK II experiments: reference

Generated from the code by `slab/tools/qick2_reference.py`; do not edit. How to use it: [README.md](README.md), [AGENTS.md](AGENTS.md), [guide.md](guide.md).

`ex` is `qick.qick2.experiments`, `p` a program, `q1` a qubit, `s4` another line, `r` a result. Times are in us, frequencies in MHz, phases in degrees, gains fractions of full scale.

## Templates

Each gives an experiment: `.draw()`, `.times()`, `.simulate()`, `.run()`. All take `relax=`, the time between shots.

- `ex.resonator(q, span=5.0, points=101, excited=False, readout=None)`: Readout resonator: signal against the readout frequency. readout: for one of the qubit's named readouts.
- `ex.readout_frequency(q, span=3.0, points=61, readout=None)`: The resonator with the qubit in g and in e: proposes the readout frequency at which the two signals are furthest apart. Needs a pi pulse.
- `ex.spectroscopy(q, span=20.0, points=101, length=10.0, gain=0.01, center=None, before=None, after=None)`: Qubit line: a long weak pulse, its frequency swept. Another transition: center=3420, before=q.pi(), after=q.pi().
- `ex.rabi(q, top=None, points=41, pulse='pi', before=None, after=None)`: Excitation against the gain of a pulse. For the pi pulse it proposes the half pi pulse's gain too, in the ratio they had. The next transition up: rabi(q, pulse='pi_ef', before=q.pi(), after=q.pi()).
- `ex.rabi_length(q, top=1.0, points=51, gain=0.05, sigma=0.005, freq=None)`: Excitation against the length of a flat-topped pulse.
- `ex.fine_gain(q, pulses=8, points=31, pulse='pi')`: The gain of the pi pulse, from many of them in a row: an error adds up. `pulses` is even.
- `ex.drag(q, values=None, pairs=None, pulse='pi')`: DRAG: pairs of pi and -pi, whose remaining error is smallest at the right value. Without a value to start from it looks wide, with 2 pairs; once the pulse has one, close to it with 8: so run and apply it twice.
- `ex.pi_phase(q, blocks=8, points=31)`: The phase of the pi pulse against the half pi: on a line that saturates the stronger pulse comes out turned. Each block [pi, -half, -half] adds twice the angle.
- `ex.t1(q, top=None, points=41, before=None)`: Decay of the excited state. before: what every shot starts with, e.g. before=q.reset(2).
- `ex.ramsey(q, top=20.0, points=81, detuning=0.5, before=None)`: Two half pi pulses; the second turns with the time, which looks like a detuning (MHz). before: what every shot starts with, e.g. before=q.reset(2).
- `ex.echo(q, top=40.0, points=41, pulses=1, before=None)`: Hahn echo; with more pulses CPMG. The time is the whole time between the half pi pulses. before: what every shot starts with, e.g. before=q.reset(2).
- `ex.readout_levels(q, readout=None, after=None)`: Single shots after nothing and after a pi pulse: the readout's phase, threshold, levels and fidelity. Calibrate the pi pulse first (rabi): 'excited' is defined as what it makes. readout: for one of the qubit's named readouts. after: what always comes before it, e.g. after=q.pi_ef() when this readout looks at f instead of e.
- `ex.readout_weights(q, readout=None, after=None, states=('g', 'e'))`: The signal during the window in two states: proposes weights, large where the two are far apart. Then run readout_levels, which they change. readout, after: as there. states: the two to tell apart, of g, e, f (f: pi and then pi_ef), e.g. ('g', 'f') where f lies between g and e.
- `ex.reset_check(q, rounds=1, pulses=None, readout=None, threshold=None)`: What a reset leaves, starting in g and in e, without it and with it.
- `ex.rb(q, depths=(1, 10, 25, 50, 100, 200), sequences=8, others=(), seed=1)`: Randomized benchmarking. `others`: qubits that run random sequences of their own at the same time; the one that is read is `q`.
- `ex.chevron(q, line, span=2.0, top=1.0, points=21, lengths=31, gain=None, sigma=0.005, before=None, after=None)`: A swap: what is left in the qubit against the frequency and the length of a drive on `line`. before, after: one-line programs, e.g. q.pi().
- `ex.mode_t1(q, top=500.0, points=41, before=None, after=None)`: Lifetime of a mode: `before` puts an excitation in, `after` takes it back to the qubit.
- `ex.swap_train(q, lines, cycles=40, slot=None, phase_steps=None, before=None, after=None, points=None, pulse='swap')`: Swaps of several modes in turn, again and again: trotterized dynamics. `lines` share a tone; each plays its pulse 'swap' (or `pulse`). phase_steps {('s4', 's5'): deg}: what a pulse of s5 adds to the phase of the later ones of s4.

## Pulses

- `ex.gauss(sigma, gain=None, drag=None, **k)`: A Gaussian, 4 sigma long (nsigma=). drag: a time, e.g. -0.5*ns.
- `ex.flat_top(length=None, sigma=None, gain=None, drag=None, **k)`: Constant, with Gaussian ramps of 2 sigma each inside `length`; or `flat=`, the flat part alone (0: only the ramps). drag: on the ramps.
- `ex.const(length, gain=None, **k)`: A rectangle.
- `ex.shaped(length, samples, gain=None, **k)`: Any shape: complex samples, stretched over `length` and read by straight lines between them. Its largest \|sample\| becomes `gain`.

Settings of each shape, also when a pulse is played (all take `freq`, `gain`, `phase`):

- `gauss`: `drag`, `nsigma`, `sigma`
- `flat_top`: `drag`, `length`, `nsigma`, `sigma`
- `const`: `length`
- `chirp`: `length`, `span`, `taper`
- `shaped`: `amp`, `env_phase`, `length`

## Lines and qubits

- `s4.play(pulse, **change)`: Play a pulse by name, or one made on the spot; `gain=`, `freq=`, `length=` replace its own, `phase=` and `detune=` (MHz) are added to it.
- `s4.wait(t)`: This line waits; the others go on. (p.wait(t) is for all of them.)
- `s4.turn(angle)`: Every later pulse of this line is turned by so many degrees more: a virtual Z, or a known drift (s4.turn(360 * drift * t)).
- `q1.set_readout(name, d)`: Another way to read this qubit, by what is different from `readout` (or, with like='mid', from another one).
- `q1.reads(name=None)`: All settings of a readout: of `readout`, or of a named one with what it takes over. Levels, threshold, phase and weights are not taken over when the pulse or the window is another one.
- `q1.measure(name=None, readout=None, **change)`: Read the qubit. readout='mid': with the settings of q1.readouts['mid']. `freq=`, `gain=` and so on replace the calibrated ones.
- `q1.readout_pulse(length=None, gain=None, **k)`: The readout's tone alone, as a pulse: nothing is recorded (pumping the resonator, dephasing).
- `q1.reset(rounds=1, pulses=None, name=None, readout=None, **change)`: Measure, and flip the qubit if it was excited. Each round its own pulses: reset(pulses=['pi', ('pi', 'pi_ef'), 'pi']).

Readout settings: `clouds`, `delay`, `freq`, `gain`, `input`, `length`, `levels`, `phase`, `pulse_length`, `ringdown`, `segments`, `threshold`, `tone`, `weights`.

## A program in one line

- `(..).play(pulse, **change)`: A pulse of this line, by name or made on the spot; q1.pi() is short for q1.play('pi'). What can be changed: see s4.play.
- `(..).wait(t)`: This line waits for t us (after .then(..): the line it named).
- `(..).measure(name=None, readout=None, **change)`: Read the qubit; the name finds it in the result, r.excited(name). readout: which of the qubit's named readouts. Put a .sync() before it.
- `(..).reset(rounds=1, pulses=None, name=None, readout=None, **change)`: Measure, and flip the qubit if it was excited; a sync of its drive and readout on both sides. pulses: what to play when it was, one entry per round, e.g. ['pi', ('pi', 'pi_ef'), 'pi'] to bring back f too. name: finds the last round's measurement in the result. readout=, threshold=: as in measure.
- `(..).sync(*lines)`: What follows starts when everything before it has ended, on every line (or on those given).
- `(..).turn(angle)`: What this line plays from here on is turned by so many degrees more (a virtual Z).
- `(..).then(line=None)`: When everything before has ended, on every line: a sync, and on with that line. q1.pi().then(s4).swap().then(q1).measure().
- `(..).beside(line)`: Go on with another line that plays at the same time as what was before: both start from the last sync. (After a sync: simply goes on with that line.) Lines on one tone cannot: they take turns, and a warning says so.
- `(..).on(line)`: Go on with another line that plays at the same time as what was before: both start from the last sync. (After a sync: simply goes on with that line.) Lines on one tone cannot: they take turns, and a warning says so.
- `(..).train(pulses, cycles, slot, phase_steps=None)`: Pulses in turn, one per slot, the whole list `cycles` times (Program.train).
- `(..).repeat(n)`: All of it, n times.
- `(..).experiment(name='program', show=None, fit=None, relax=None)`: The same as an experiment: with what to show while it runs, and a fit.
- `(..).draw(**k)`: A picture of what plays, a lane per tone. at=0: the first point of the sweep, 1 (default): the last.
- `(..).times(at=1.0)`: The timetable: every pulse with its start, end, gain, phase and frequency. print(...) shows it, and it is a list of dicts.
- `(..).run(shots=1000, show=None, fit=None, relax=None, **k)`: On the setup's board; gives a Result. fit: 'ramsey', 'decay', .. ; relax: us between shots; title: what labdev calls it.
- `(..).simulate(shots=1000, show=None, fit=None, relax=None, **k)`: The same with a simulated qubit, no board.

## A program in a `with` block

- `ex.sweep(start, stop, points, name='x')`: A swept value for a program in one line; the first one used is the outer one.
- `p.sweep(name, start, stop, points)`: A value the board steps through by itself, in equal steps: fast. At most two, the second inside the first.
- `p.scan(name, values, set=None, labels=None)`: An ordinary number, one value after the other: the program is built again for each. For anything a sweep cannot do (loop counts, pulse shapes, uneven steps, random sequences). set: a function called with the value before its program runs (a current source); labels: what the axis says.
- `p.play(line, pulse, **change)`: The same as line.play(pulse, ..).
- `p.turn(line, angle)`: What `line` plays from here on is turned by `angle` degrees more.
- `p.phase_steps(steps)`: From here on every pulse of b turns a by so many degrees, {('s4', 's5'): 2.0}: what a swap does to the phase of the other modes. Also in trains.
- `p.wait(t, line=None)`: All lines: when everything so far has ended, nothing for `t` us. With a line (`q1.wait(t)`) only that one waits.
- `p.sync(*lines)`: What follows starts when everything so far has ended: on all lines, or on the ones given (a qubit counts with its readout).
- `p.measure(line, name=None, readout=None, **change)`: The same as q1.measure(..). Gives the measurement, whose `.excited` p.if_ takes.
- `p.trigger(out, length, pins=None, at=0.0)`: Raise pins of a trigger output for `length` us. A trigger output is a line of its own: it starts when its last one has ended, or at the last sync (`at` us later or, below 0, earlier).
- `p.train(pulses, cycles, slot, phase_steps=None, name='train')`: Pulses in turn on one tone, one per `slot` us, the whole list `cycles` times: [(s4, 'swap'), (s5, 'swap')]. Any length; the board repeats it. phase_steps {('s4', 's5'): deg}: what each pulse of s5 adds to the phase of every later pulse of s4. Given here they end with the train; p.phase_steps(..) holds for everything that follows, trains too.
- `p.add(x)`: A piece of program, here: a one-line program, a pulse (q1.pi), a function of p, a list of these, or None (nothing).
- `p.behind(line, gain, freq=None, rise=None, guard=0.0, phase=0.0)`: with p.behind(M1, gain=0.05, freq=4990): a drive that is on for as long as the block lasts, and `guard` more. Syncs, waits and series in the block leave it out. rise: with Gaussian ramps of this sigma. The block may hold the last measurement.
- `p.raw(**item)`: One item of the low-level description (qick.qick2.seq), as it is.
- `p.series(gap=0.0)`: with p.series(): one after the other in here, on whatever line: a sync before each item and at the end. gap: this much between them (us).
- `p.else_()`: with p.else_(): right after p.if_(..): what plays instead, in the same place. What follows starts after the longer of the two.
- `p.if_(cond)`: with p.if_(m.excited): pulses that play only when that measurement found the qubit excited; `~m.excited`: only when not. They start when the outcome is known, at the earliest, and take their time either way, so nothing after them moves.
- `p.draw(**k)`: A picture of what plays, a lane per tone. at=0: the first point of the sweep, 1 (default): the last.
- `p.times(at=1.0)`: The timetable: every pulse with its start, end, gain, phase and frequency, from the compiled program. at: which point of the sweep, 0 to 1.
- `p.experiment(name='program', show=None, fit=None)`: This program as an experiment: with what to show while it runs, and a fit.
- `p.run(shots=1000, show=None, fit=None, **k)`: On the setup's board; gives a Result.
- `p.simulate(shots=1000, show=None, fit=None, **k)`: The same with a simulated qubit, no board.

## Experiments

- `@ex.experiment(show=.., shots=.., keep_shots=.., unit=..)`: makes an experiment of a function `f(p, q, ..)`. `@f.analysis` adds what to make of the result.

- `e.program(**scan)`: The program at one value of each scan (the first, unless given).
- `e.description(**k)`: The low-level descriptions, one per program.
- `e.draw(**k)`: A picture of what plays (at=0..1: where in the sweep), at one value of each scan: e.draw(N=4).
- `e.times(at=1.0, **scan)`: The timetable (Program.times), at one value of each scan: e.times(N=4).
- `e.seconds(shots=None)`: About how long the board takes: what it plays, and the time around each of its runs (a run holds 1000 readout windows).
- `e.simulate(shots=None, **k)`: The same on the emulator with a simulated qubit: no board needed. A setup calibrated on a board reads the simulated qubit with the calibration under simulated['readout'], made once: readout_levels(q).simulate().apply() on a copy, here done by itself.
- `e.collect(run, on=None)`: The result of a run that labdev keeps (its code or link), read and analysed again: of this experiment with the same settings. A job that was cancelled gives the values of the scan it had finished.
- `e.run(shots=None, rounds=None, live=True, on=None, keep_shots=None, title=None, relax=None)`: Run it and analyse the result. title: what this run is for, in a few words ("T1 of q1 after the warm-up"): labdev asks that of every job and shows it in its lists. Without one it says what runs. live: show the average as it builds up (a function of a Result: call that instead). on: another runner than the setup's. relax: us between shots.

`show=` is one of:

- `population`: excited population (needs the readout levels)
- `projected`: along the direction in which the points differ most
- `amplitude`: |I + iQ|
- `phase`: phase, its straight line removed (degrees)
- `quadratures`: I and Q
- `shots`: single shots in the I, Q plane

## Results

What came back. `axes` {name: values}, `x` the last axis, `iq` complex averages in the order of the axes, `signal` (what `show` names), `population`, `shots` if kept, `values` from the analysis and their errors in `err`, `proposals` {setting: value} (may be empty), which `apply()` writes.

- `r.where(**found)`: The average over the shots in which an earlier measurement came out as wanted: r.where(herald='g'), r.where(parity='e', herald='g'). Needs single shots (keep_shots=True) and the threshold of the readout. Also gives the fraction that is left: (averages, fraction).
- `r.fraction(name=None, **found)`: How many shots read e: (fraction, error, shots counted), of the measurement `name` (default: the last), among those in which others came out as wanted: f, err, n = r.fraction(before='g'). Needs single shots and the readout's threshold. Misread shots count too: it is what the readout says. The error is the statistical one, and not 0 if no shot read e.
- `r.x`: The values of the last axis.
- `r.population`: Excited fraction, from the readout levels of the setup.
- `r.excited(name=None)`: The excited fraction a measurement of this program found, by its name: r.excited('before'). Without a name: the last one, like `population`.
- `r.view(show)`: The data the way `show` names it.
- `r.signal`: The data the way `show` names it.
- `r.propose(path, value)`: In an analysis: a new value for the setup, e.g. ('pi.gain', 0.081) for this experiment's qubit. `apply()` writes it.
- `r.analyse(f=None)`: Run the analysis (again, or another one).
- `r.ok`: False when the fit is not to be trusted.
- `r.apply(anyway=False)`: Put the proposed values into the setup (setup.save() keeps them). Refused when the fit is not to be trusted.
- `r.plot(ax=None, **k)`: The result with its fit; gives the matplotlib axes.
- `r.save(folder='data')`: NAME.npz (axes, iq, shots, raw arrays) and NAME.json (program, setup at the time, values). Gives back the path without the ending.
- `ex.load(path)`: A saved result as (arrays, notes): dicts of what save() wrote.

## The timetable

A list of dicts, one per pulse and recording window, in order of time: `start`, `end` (us), `tone`, `line`, `plays`, `gain`, `phase` (deg), `freq` (MHz), `when`: '' always, 'e' or 'g': only for that outcome, and `swept`: which of gain, phase and freq change in the sweep (a * in the table). `print(...)` shows it as a table; `of('s4')` keeps one line's.

## Fits

Values by name, their errors in `err`, `ok` (the fit converged and stands out of the scatter), `curve(x)`.

## Setup

What is connected and how it is calibrated: `setup.q1`, `setup.q1.pi`. Kept as JSON; `set` changes a value by its path.

- `Setup.load(path, **k)`: A setup from its file.
- `Setup.demo()`: A made-up setup to try things on without a board: qubits q1 (simulated, badly calibrated) and q2, modes s4 and s5 on one tone and s7 on another.
- `setup.runner`: What run() runs on: made from `board` when it is first needed, or whatever was put here.
- `setup.start(hours=2.0, note='')`: Reserve the board and load this setup's image. Ends by itself after `hours`; `finish()` ends it and puts back what was there for the others.
- `setup.finish()`: The image everybody else uses again, and the board free.
- `setup.save(path=None)`: Into a file (the one it came from, unless given).
- `setup.add(name, **d)`: A new line, or with readout= a qubit: S.add('coupler', tone='coupler.a', freq=900, pulses=dict(swap=flat_top(..))). Without tone= it can only be read.
- `setup.set(path, value)`: setup.set('q1.pi.gain', 0.081); a new pulse: setup.set('q1.pi_ef', gauss(20*ns, gain=0.1)). Returns what was there.
- `setup.users(tone)`: Names of what hangs on a tone: ['s4', 's5'], ['q1 readout'].
- `setup.tones`: The image's tones, and what hangs on each: {'coupler.a': ['s4', 's5'], 'coupler.b': []}. `inputs` are its readouts.
- `setup.inputs`: The image's readouts, for readout=dict(input=..).
- `setup.desc`: The image's description (its .q2.json).

## Where programs run

- `ex.Simulator(image, qubit=None)`: Every pulse is played by the image's emulator and compared with the program; one simulated qubit (`qubit`: f_q, f_r, pi_amp, sigma_us, t1, t2, alpha, chi, kappa, noise) answers the readout. Other lines are checked pulse by pulse, but nothing physical answers them.
- `ex.Labdev(setup, image=None, session=None, notebook=None, tags=('qick2',), agent=None, timeout=900, dac_att=None, adc_att=None, home=None, instruments=None, home_instruments=None, target=None)`: A board through labdev, the lab's measurement system: every run waits its turn in the setup's queue, respects reservations and is kept there with its program and data. Needs only a labdev token, in the environment (LABDEV_TOKEN) or in ~/.config/labdev/NAME.env (agent=NAME, or the only one there). setup.runner = Labdev('bf5', image='bf5-trig', session='my-session') target: the qubit as labdev's configuration of the setup calls it ('q1'): its stored instrument values (an LO's frequency) are set by every job, with ours on top. The last run's address is in `last` (a page with its data). `start()` reserves the setup, sets `instruments` {name: {setting: value}} and loads the image; every job carries them too; `finish()` loads `home`, the image everybody else uses, sets `home_instruments` and ends the reservation.
- `ex.Board(client, image=None)`: A board whose board server holds the image (qick.boardserver). Averaging rounds are separate runs, so that the average can be watched.
