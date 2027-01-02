"""The experiments for people (qick.qick2.experiments): programs say what they mean, mistakes are told in words, and every template gives back
what is planted in the simulated qubit."""
import json
import os
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "qick_lib"))
pytest.importorskip("scipy")
from test_qick2_cal import pytestmark                                            # noqa: E402,F401
from qick.qick2 import experiments as ex                                         # noqa: E402
from qick.qick2.experiments import Program, ProgramError, const, flat_top, gauss, ns, sweep, us   # noqa: E402


@pytest.fixture
def S():
    swap = lambda: dict(swap=flat_top(60 * ns, sigma=5 * ns, gain=0.13))         # noqa: E731
    return ex.Setup(
        "bf5",
        qubits=dict(
            q1=dict(tone="qubit.drive", freq=3563.6, T1=40.0, pulses=dict(pi=gauss(35 * ns, gain=0.08, drag=-0.5 * ns), half=gauss(35 * ns, gain=0.04, drag=-0.5 * ns)),
                    readout=dict(tone="readout.tone", input="ro0", freq=750.1, gain=0.05, length=1.5, pulse_length=1.8, delay=0.2, phase=270.0, threshold=-0.3,
                                 levels=[[-16.9, -27.5], [16.5, -27.5]])),
            q2=dict(tone="manipulate.m1", freq=3400.0, pulses=dict(pi=gauss(20 * ns, gain=0.1), half=gauss(20 * ns, gain=0.05)))),
        lines=dict(s4=dict(tone="coupler.a", freq=868.6, pulses=swap()), s5=dict(tone="coupler.a", freq=1044.8, pulses=swap())),
        simulated=dict(f_q=3563.7, f_r=750.4, pi_amp=0.08, t1=40.0, t2=20.0, noise=0.05))


# ---------------------------------------------------------------------------------------- programs
def starts(p, k=-1):
    """(name, start, length) in cycles of what a point of the sweep plays."""
    return [(m[3], m[1], m[2]) for m in p.plan().rows[k]["marks"]]


def test_items_follow_each_other_without_a_gap(S):
    q = S.q1
    with Program() as p:
        q.pi()
        q.half()
        p.wait(1 * us)
        q.pi()
        p.sync()
        q.measure()
    a, b, c, r = starts(p)
    g = S.desc["clocks"]["G_MHz"]
    assert b[1] == a[1] + a[2] and c[1] == b[1] + b[2] + round(g) and 0 <= r[1] - (c[1] + c[2]) <= 1       # (readouts start on even cycles)


def when(p, k=-1):
    """{name: [(start, end), ..]} in cycles."""
    at = {}
    for n, t, c in starts(p, k):
        at.setdefault(n.split("#")[0], []).append((t, t + c))
    return at


def test_every_tone_keeps_its_own_time(S):
    q, x, a, g = S.q1, S.q2, S.s4, S.desc["clocks"]["G_MHz"]
    S.set("s5.tone", "coupler.b")                                                # a and b: two tones of one DAC
    with Program() as p:
        q.pi()
        q.half()
        x.wait(50 * ns)
        x.pi()
        a.swap()
        S.s5.swap()
        p.sync(q, x)
        x.half()
        a.swap()
        p.sync()
        q.measure()
    m = when(p)
    (pi,), (half,), (xpi,), (xhalf,), (one, two), (other,), (ro,) = (m[k] for k in ("q1.pi", "q1.half", "q2.pi", "q2.half", "s4.swap", "s5.swap", "ro"))
    assert pi[0] == 0 and half[0] == pi[1] and xpi[0] == round(0.05 * g) and one[0] == other[0] == 0 and two[0] == one[1]
    assert xhalf[0] == max(half[1], xpi[1]) and ro[0] - max(xhalf[1], two[1]) in (0, 1)


def test_swept_waits_on_several_lines(S):
    """Each has its own; what follows on a line moves with its line only."""
    q, x, g = S.q1, S.q2, S.desc["clocks"]["G_MHz"]
    with Program() as p:
        t = p.sweep("time", 0, 2 * us, 5)
        q.half()
        q.wait(t)
        q.half()
        x.wait(1 * us - t / 2)
        x.pi()
        p.sync()
        q.measure()
    for k, v in enumerate(np.linspace(0, 2, 5)):
        m = when(p, k)
        end = m["q1.half"][0][1]
        assert abs(m["q1.half"][1][0] - end - v * g) <= 1 and abs(m["q2.pi"][0][0] - (1 - v / 2) * g) <= 1
        assert m["ro"][0][0] - max(m["q1.half"][1][1], m["q2.pi"][0][1]) in (0, 1)
    assert np.allclose(p.plan().x, np.linspace(0, 2, 5), atol=2e-3)


def test_a_forgotten_sync_is_told(S):
    q = S.q1
    with pytest.warns(UserWarning, match="q1 is driven during its readout"):
        q.pi().measure().simulate(5, live=False)
    with Program() as p:                                                         # another line beside the readout is nobody's mistake
        q.pi()
        p.sync()
        q.measure()
        S.s4.swap()
    assert not p.at_once() and when(p)["s4.swap"][0][0] in (when(p)["ro"][0][0], when(p)["ro"][0][0] - 1)


def test_a_reset_waits_for_its_outcome(S):
    q, g = S.q1, S.desc["clocks"]["G_MHz"]
    p = q.pi().reset().half().sync().measure().program()
    r = p.plan().rows[0]
    w, m = r["wins"][0], when(p)
    assert w["t"] >= m["q1.pi"][0][1] and m["q1.pi"][1][0] >= w["t"] + w["length"] + 0.5 * g and m["q1.half"][0][0] >= m["q1.pi"][1][1]
    busy = q.measure()
    del busy
    with Program() as p:                                                         # a tone that is still playing when the outcome is known finishes first
        c = S.q1.measure()
        with p.if_(c.excited):
            S.q1.pi()
        S.s4.wait(9)
        S.s4.swap()
        p.sync()
        q.measure()
    m = when(p)
    assert abs(m["s4.swap"][0][0] - 9 * g) <= 1 and m["q1.pi"][0][0] < 9 * g < m["ro"][0][0]


def test_conditions(S):
    """On an earlier measurement, for e or g, several pulses on several lines, used twice; the time passes either way."""
    q, a, g = S.q1, S.s4, S.desc["clocks"]["G_MHz"]
    with Program() as p:
        q.pi()
        p.sync()
        first = q.measure("first")
        p.wait(1 * us)
        q.half()
        p.sync()
        second = q.measure("second")
        with p.if_(first.excited):
            q.pi()
            a.wait(100 * ns)
            a.swap()
        with p.if_(~second.excited):
            q.half()
            q.half()
        a.swap()
        with p.if_(first.excited):
            a.swap()
        p.sync()
        q.measure()
    r, m = p.plan().rows[0], when(p)
    need = [(w, len(rec), want) for w, _, rec, want in r["decide"]]
    assert sorted(need) == sorted([(0, 1, 1), (0, 3, 1), (1, 2, 0), (0, 3, 1)])
    ends = [w["t"] + w["length"] for w in r["wins"]]
    assert m["q1.half"][1][0] >= ends[1] + 600 and m["ro"][0][0] >= max(m["q1.half"][2][1], m["s4.swap"][-1][1])
    z = Simulated(S, p, 200)
    assert z.each["first"].shape == (200,) and abs(len(z.shots) - 200) == 0
    iq, left = z.where(first="e", second="g")
    assert 0.3 < left < 0.7 and np.isfinite(iq) and 0.9 < z.where(first="e")[1] <= 1


def Simulated(S, p, shots, **k):
    return ex.core.Chain(S.q1, (lambda q: (q.items.extend(p.items), q.sweeps.extend(p.sweeps)),)).experiment().simulate(shots, live=False, keep_shots=True, **k)


def test_what_a_condition_does(S):
    """A pi pulse for 'not excited' and one for 'excited', from g and from e: the qubit always ends where it should."""
    q, out = S.q1, []
    for prep in (0, 1):
        for want in (0, 1):
            with Program() as p:
                if prep:
                    q.pi()
                p.sync()
                m = q.measure()
                with p.if_(m.excited if want else ~m.excited):
                    q.pi()
                p.sync()
                q.measure()
            r = Simulated(S, p, 150)
            out.append(float(np.mean(r._pop(r.iq))))
    assert np.allclose(out, [1, 0, 1, 0], atol=0.12), out                       # from g: not excited -> e, excited -> stays g; from e: stays e, -> g


def test_series(S):
    """One after the other on whatever line, the same as with syncs by hand, and in one line with then()."""
    q, a = S.q1, S.s4
    with Program() as p:
        q.pi()
        with p.series(gap=10 * ns):
            q.half()
            a.swap()
            q.pi()
        q.measure()
    m, gap = when(p), round(10 * ns * S.desc["clocks"]["G_MHz"])
    assert m["q1.half"][0][0] == m["q1.pi"][0][1] and m["s4.swap"][0][0] == m["q1.half"][0][1] + gap and m["q1.pi"][1][0] == m["s4.swap"][0][1] + gap
    assert m["ro"][0][0] - m["q1.pi"][1][1] in (0, 1)
    with Program() as p:
        with p.series():
            q.half()
            a.swap()
            q.measure()
    assert starts(p) == starts(q.half().then(a).swap().then(q).measure().program())


def test_either_or(S):
    """Two pulses for the two outcomes in the same place: always the same time, one of them plays."""
    q, out, g = S.q1, [], S.desc["clocks"]["G_MHz"]
    for prep in (0, 1):
        with Program() as p:
            if prep:
                q.pi()
            p.sync()
            m = q.measure()
            with p.if_(m.excited):
                q.half()
                q.half()
            with p.else_():
                q.half()
                q.half(phase=180)
            S.s4.swap()
            p.sync()
            q.measure()
        x = when(p)["q1.half"]
        assert x[0][0] == x[2][0] and x[1][0] == x[3][0] and when(p)["ro"][0][0] - x[1][1] in (0, 1)
        out.append(float(np.mean((lambda r: r._pop(r.iq))(Simulated(S, p, 150)))))
    assert np.allclose(out, [0, 0], atol=0.12), out                              # from e two halves give g, from g there and back
    with pytest.raises(ProgramError, match="right after"):
        with Program() as p:
            with p.else_():
                pass


def test_any_shape(S):
    z = np.exp(-np.linspace(-2, 2, 41) ** 2) * np.exp(1j * np.linspace(0, 3, 41))
    e = S.q1.play(ex.shaped(100 * ns, z, gain=0.2)).sync().measure().program().plan().envelopes[5]
    k = np.linspace(0, 1, len(e), endpoint=False) + 0.5 / len(e)
    assert abs(abs(e).max() - 32767) < 40 and np.allclose(np.interp(k, np.linspace(0, 1, 41), np.unwrap(np.angle(z))), np.unwrap(np.angle(e)), atol=0.02)


def test_a_drive_behind(S):
    """It lasts as long as its block, whatever is swept; syncs in the block do not wait for it."""
    q, a, g = S.q1, S.s4, S.desc["clocks"]["G_MHz"]
    with Program() as p:
        t = p.sweep("time", 0, 2 * us, 3)
        q.pi()
        p.sync()
        with p.behind(a, gain=0.05, rise=10 * ns, guard=100 * ns):
            with p.series():
                q.half()
                q.half()
            p.wait(t)
            q.pi()
        q.half()
        with p.behind(a, gain=0.05):
            p.sync()
            q.measure()
    for k, v in enumerate((0, 1, 2)):
        m, r = when(p, k), p.plan().rows[k]
        (one,), (two,) = (x for n, x in m.items() if "behind" in n)
        assert one[0] == m["q1.pi"][0][1] and abs(one[1] - m["q1.pi"][1][1] - 0.1 * g) <= 1 and abs(one[1] - one[0] - (v + 0.1) * g - 3 * m["q1.pi"][0][1]) <= 3
        assert m["q1.half"][2][0] == m["q1.pi"][1][1] and two[0] == one[1] and abs(two[1] - r["wins"][-1]["t"] - r["wins"][-1]["length"]) <= 0.31 * g
    with pytest.raises(ProgramError, match="busy"):
        with Program() as p:
            with p.behind(a, gain=0.05):
                a.swap()
                q.measure()
        p.plan()


def test_phases_follow_a_line(S):
    q, a, b = S.q1, S.s4, S.s5
    with Program() as p:
        p.phase_steps({("s4", "s5"): 5.0, ("s4", "s4"): 1.0})
        a.turn(30)
        for _ in range(2):
            a.swap()
            b.swap()
        p.wait(0.1)
        p.train([(a, "swap"), (b, "swap"), (b, b.swap.but(phase=180))], cycles=3, slot=0.08)
        p.wait(0.1)
        a.swap()
        p.sync()
        q.measure()
    d = p.description()["seq"]
    full = {x["name"]: x["phase"] for x in d if x["type"] == "pulse" and "name" in x}
    ph = [full[x.get("name") or x["same_as"]] for x in d if x["type"] == "pulse"]
    t = next(x for x in d if x["type"] == "train")
    assert ph == [30, 0, 36, 0, 42 + 3 * 11] and t["pulses"][0]["phase"] == 42 and t["matrix"][0] == [1, 5, 5]
    Simulated(S, p, 5)
    with Program() as p:
        t = p.sweep("time", 0, 1, 3)
        q.half()
        q.wait(t)
        q.turn(360 * 0.5 * t)
        q.half()
        p.sync()
        q.measure()
    assert p.description()["seq"][2]["phase"] == {"sweep": [0.0, 180.0]}


def test_lengths_from_nothing(S):
    q, a = S.q1, S.s4
    with Program() as p:
        a.play(const(p.sweep("length", 0, 0.1, 3), gain=0.1))
        a.swap(flat=p.sweep("flat", 0, 0.1, 3))
        p.sync()
        q.measure()
    d = Simulated(S, p, 3)
    r = p.plan().rows
    assert d.iq.shape == (3, 3) and len(r[0]["marks"]) == 2 and len(r[-1]["marks"]) == 3 and abs(S.s4.swap.flat - 0.04) < 1e-9


def test_trace(S):
    @ex.experiment
    def ring(p, q, freqs=(750.1, 751.0)):
        q.measure(freq=p.scan("frequency", freqs), trace=True, length=1.0)
    r = ring(S.q1).simulate(64)
    assert r.iq.shape == (2, len(r.axes["time"])) and len(r.axes["time"]) > 20 and np.isfinite(r.iq).all()


def test_pieces_lines_and_labels(S):
    S.add("cavity", readout=dict(tone="readout.tone", input="ro0", freq=750.1, gain=0.05, length=1.0))
    S.cavity.measure().program(relax=1).plan()
    said = []

    @ex.experiment
    def bits(p, q, before):
        line = p.scan("mode", [S.s4, S.s5])
        x = p.scan("current", [0.0, 1.0], set=said.append)
        p.add(before)
        line.swap(detune=0.5 * x)
        p.sync()
        q.measure()
    r = bits(S.q1, [S.q1.pi, None, lambda p: p.sync(), S.q1.half()]).simulate(3)
    assert list(r.axes["mode"]) == ["s4", "s5"] and said == [] and len(r._ps[0][1].items) == 6
    import threading
    other = []
    with Program() as p:
        threading.Thread(target=lambda: other.append(len(Program._now.open))).start()
    assert other == [0]


def test_nothing_is_late(S):
    """Random programs with conditions, on the emulator: everything in time."""
    S.set("s5.tone", "coupler.b")
    play = [S.q1.half, S.q1.pi, S.s4.swap, S.s5.swap, S.q2.pi]
    for k in range(int(os.environ.get("LATE_SEEDS", 6))):
        rng = np.random.default_rng(k)
        with Program() as p:
            m = []
            for _ in range(14):
                c = rng.integers(0, 10)
                if c < 2:
                    p.sync()
                    m.append(S.q1.measure())
                elif c < 5 and m:
                    with p.if_(m[-1].excited if rng.random() < 0.5 else ~m[int(rng.integers(len(m)))].excited):
                        for x in rng.choice(5, rng.integers(1, 3)):
                            play[x]()
                elif c < 7:
                    p.sync()
                else:
                    play[rng.integers(5)]()
            p.sync()
            S.q1.measure()
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            Simulated(S, p, 2)


def test_offsets_hold_a_line_back(S):
    q, x, g = S.q1, S.q2, S.desc["clocks"]["G_MHz"]

    def go():
        with Program() as p:
            p.trigger("trig0", 0.1) if S.desc.get("triggers") else None
            q.pi()
            x.pi()
            p.sync()
            m = q.measure()
            with p.if_(m.excited):
                q.pi()
            p.sync()
            q.measure()
        return p
    a, n = when(go()), round(4 * ns * g)
    S.set("offsets.manipulate.m1", 4 * ns)
    S.set("offsets.readout.tone", 11 * ns)
    p = go()
    b, k = when(p), 2 * round(11 * ns * g / 2)
    assert b["q2.pi"][0][0] - a["q2.pi"][0][0] == n and b["ro_m0"][0][0] - a["ro_m0"][0][0] == k and b["q1.pi"][0] == a["q1.pi"][0]
    assert b["q1.pi"][1][0] - (b["ro_m0"][0][0] + 1) > 600 and p.description()["offsets"] == S.to_dict()["offsets"]
    S.set("offsets.manipulate.m1", -1 * ns)
    with pytest.raises(ProgramError, match="0 or more"):
        go().plan()


def test_one_line_is_the_same_program(S):
    q = S.q1
    t = sweep(0, 20 * us, 21, "time")
    one = q.half().wait(t).half(phase=180 * t).sync().measure()
    with Program() as p:
        t = p.sweep("time", 0, 20 * us, 21)
        q.half()
        p.wait(t)
        q.half(phase=180 * t)
        p.sync()
        q.measure()
    assert p.description() == ex.ramsey(q, points=21).description()[0]
    assert starts(one.program()) == starts(p) and starts(one.program(), 0) == starts(p, 0)
    ready = q.reset().pi()
    a, b = ready.measure(), ready.wait(5).sync().measure()                              # a beginning is not changed by what follows it
    assert len(a.program().items) == 6 and len(b.program().items) == 8
    assert len((q.pi().repeat(4) + q.measure()).program().items) == 5
    assert [d["line"] and d["line"].name for d in q.pi().sync().on(S.s4).swap().sync().on(q).measure().program().items] == ["q1", None, "s4", None, "q1"]


def test_reset(S):
    q = S.q1
    with Program() as p:
        m = q.measure()
        with p.if_(m.excited):
            q.pi()
        q.half()
        p.sync()
        q.measure()
    d = p.description()
    assert [s["type"] for s in d["seq"] if s["type"] != "sync"] == ["measure", "pulse", "pulse"] and d["seq"][0]["threshold"] == -0.3 and d["relax"] == 5.0
    assert starts(q.reset().half().sync().measure().program()) == starts(p)
    p.plan()


def test_axis_is_what_was_played(S):
    q = S.q1
    with Program() as p:
        d = p.sweep("detuning", -1, 1, 5)
        q.pi(freq=q.freq + d)
        p.sync()
        q.measure()
    low = ex.core._Lower(p)
    desc = low.desc(1, 1, False)
    x = low.played_axis(p.plan().x)
    assert desc["x"] == ["pulse", "q1.pi", "freq"] and np.allclose(x, np.linspace(-1, 1, 5), atol=1e-5) and not np.array_equal(x, np.linspace(-1, 1, 5))


def test_phase_is_added_to_the_pulses_own(S):
    q = S.q1
    S.set("q1.pi.phase", -3.0)
    q.pi(phase=90).measure().program().description()["seq"][0]["phase"] == 87.0
    assert q.pi(phase=90).measure().program().description()["seq"][0]["phase"] == 87.0 and q.pi().measure().program().description()["seq"][0]["phase"] == -3.0


WRONG = {
    "no pulse of that name": (lambda p, S: S.q1.play("p"), "no pulse of q1 'p'.*did you mean 'pi'"),
    "nanoseconds": (lambda p, S: S.q1.play(gauss(35, gain=0.1)), r"35\*ns"),
    "gain": (lambda p, S: S.q1.pi(gain=1.2), "fraction of full scale"),
    "a second pulse of the same name": (lambda p, S: S.set("q1.measure", gauss(0.01)), "cannot be called"),
    "sync on a time": (lambda p, S: p.sync(0.5), r"p\.wait"),
    "swept shape": (lambda p, S: S.q1.pi(drag=p.sweep("d", 0, 1, 3)), r"p\.scan"),
    "swept product": (lambda p, S: p.sweep("a", 0, 1, 3) + p.sweep("b", 0, 1, 3), "plain numbers"),
    "if on a sweep": (lambda p, S: 1 if p.sweep("a", 0, 1, 3) > 0.5 else 0, "ordinary numbers"),
    "if on an outcome": (lambda p, S: 1 if S.q1.measure().excited else 0, "p.if_"),
    "negative wait": (lambda p, S: p.wait(p.sweep("t", -1, 1, 3)), "below 0"),
    "unused sweep": (lambda p, S: (p.sweep("t", 0, 1, 3), S.q1.measure()), "not used"),
    "no end": (lambda p, S: (S.q1.measure(), p.sync(), S.q1.pi()), "must end with a measurement"),
    "two readouts": (lambda p, S: (S.q1.measure(), S.q2.measure()), "one program reads one qubit"),
    "wrong field": (lambda p, S: S.q1.pi(lenght=3), "no lenght"),
    "three sweeps": (lambda p, S: [p.sweep(x, 0, 1, 3) for x in "abc"], "two sweeps"),
    "a condition from elsewhere": (lambda p, S: p.if_(ex.core.Measurement(S.q1, None, {}).excited).__enter__(), "of this program"),
    "measure in a condition": (lambda p, S: [m := S.q1.measure(), p.if_(m.excited).__enter__(), S.q1.measure()], "not inside it"),
    "no readout": (lambda p, S: S.s4.swap().measure(), "no readout"),
    "scan outside": (lambda p, S: p.scan("n", [1, 2]), "@experiment"),
    "a train on two tones": (lambda p, S: p.train([(S.s4, "swap"), (S.q1, "pi")], 3, 0.3), "share one tone"),
}


@pytest.mark.parametrize("what", WRONG)
def test_mistakes_are_told_in_words(S, what):
    f, says = WRONG[what]
    with pytest.raises(ProgramError, match=says):
        with Program() as p:
            f(p, S)
        p.plan()


def test_a_failed_program_leaves_nothing_open(S):
    with pytest.raises(ProgramError):
        with Program() as p:
            S.q1.pi()
            S.q1.play("nothing")
    with pytest.raises(ProgramError, match="inside"):
        Program.now()


def test_setup_is_a_file(S, tmp_path):
    f = str(tmp_path / "s.json")
    S.save(f)
    T = ex.Setup.load(f)
    assert T.to_dict() == S.to_dict() == json.loads(json.dumps(S.to_dict()))
    assert T.set("q1.pi.gain", 0.07) == 0.08 and T.q1.pi.gain == 0.07 and S.q1.pi.gain == 0.08
    with pytest.raises(ProgramError, match="did you mean 'q1'"):
        T.q11
    with pytest.raises(ProgramError, match="readout setting"):
        T.set("q1.readout.treshold", 1)


def test_random_cliffords_are_undone():
    u = {("half", a): None for a in range(4)}
    assert len(ex.library.CLIFFORDS) == 24 and np.mean([len(c[0]) for c in ex.library.CLIFFORDS]) < 1.9 and u
    rot = lambda t, a: np.array([[np.cos(t / 2), -1j * np.exp(-1j * a) * np.sin(t / 2)], [-1j * np.exp(1j * a) * np.sin(t / 2), np.cos(t / 2)]])      # noqa: E731
    for k in range(20):
        m = np.eye(2)
        for n, a in ex.library.clifford_sequence(k, np.random.default_rng(k)):
            m = rot(np.pi if n == "pi" else np.pi / 2, np.radians(a)) @ m
        assert abs(abs(np.trace(m)) - 2) < 1e-9


# ---------------------------------------------------------------------------------------- templates against the simulated qubit
T = {
    "rabi": (lambda S: ex.rabi(S.q1), 300, lambda r: abs(r.proposals["q1.pi.gain"] - 0.08) < 0.002),
    "fine_gain": (lambda S: ex.fine_gain(S.q1, points=15), 300, lambda r: abs(r.proposals["q1.pi.gain"] - 0.08) < 0.0006),
    "t1": (lambda S: ex.t1(S.q1, points=21), 300, lambda r: abs(r.fit.tau - 40) < 6),
    "ramsey": (lambda S: ex.ramsey(S.q1, points=61), 300, lambda r: abs(r.proposals["q1.freq"] - 3563.7) < 0.005 and 14 < r.values.T2_star < 28),
    "echo": (lambda S: ex.echo(S.q1, points=15), 300, lambda r: abs(r.values.T2_echo - 20) < 5),
    "cpmg": (lambda S: ex.echo(S.q1, points=15, pulses=4), 300, lambda r: abs(r.values.T2_echo - 20) < 5),
    "resonator": (lambda S: ex.resonator(S.q1, points=51), 60, lambda r: abs(r.fit.center - 750.4) < 0.05),
    "spectroscopy": (lambda S: ex.spectroscopy(S.q1, points=61, span=4, gain=0.0005), 100, lambda r: abs(r.fit.center - 3563.7) < 0.06),
    "rabi_length": (lambda S: ex.rabi_length(S.q1, points=31), 100, lambda r: r.ok),
    "pi_phase": (lambda S: ex.pi_phase(S.q1, blocks=4, points=13), 300, lambda r: abs(r.values.pi_turned_deg) < 1),
    "drag": (lambda S: ex.drag(S.q1, values=np.linspace(-2, 0, 7) * ns), 200, lambda r: -2 * ns < r.fit.center < 0),
    "readout_frequency": (lambda S: ex.readout_frequency(S.q1, points=41), 100, lambda r: r.ok and 749.6 < r.proposals["q1.readout.freq"] < 750.6 and abs(r.values.f_g - 750.4) < 0.05 and abs(r.values.f_e - 749.8) < 0.1),
    "readout_levels": (lambda S: ex.readout_levels(S.q1), 1000, lambda r: r.values.fidelity > 0.97 and np.allclose(r.iq.imag, r.iq.imag[0], atol=2) and r.shots.shape == (2, 1000)),
    "readout_weights": (lambda S: ex.readout_weights(S.q1), 200, lambda r: 1 <= r.values.gain_in_snr < 1.1 and len(r.proposals["q1.readout.weights"]["i"]) == len(r.x) > 64),
    "reset_check": (lambda S: ex.reset_check(S.q1), 300, lambda r: r.population[0, 1] > 0.9 and r.values.left_from_e < 0.12 and r.values.left_from_g < 0.05),
    "rb": (lambda S: ex.rb(S.q1, depths=(1, 10, 30), sequences=3, others=[S.q2]), 60, lambda r: r.iq.shape == (3, 3) and 0 < r.values.error_per_clifford < 0.05),
    "chevron": (lambda S: ex.chevron(S.q1, S.s4, points=5, lengths=7), 10, lambda r: r.iq.shape == (5, 7) and np.allclose(r.axes["detuning"], np.linspace(-1, 1, 5), atol=1e-4)),
    "mode_t1": (lambda S: ex.mode_t1(S.q1, before=S.q1.pi().sync().on(S.s4).swap(), after=S.s4.swap(), points=7), 50, lambda r: r.fit.tau > 0),
    "swap_train": (lambda S: ex.swap_train(S.q1, [S.s4, S.s5], cycles=6, phase_steps={("s4", "s5"): 2.0}), 10, lambda r: list(r.axes["cycles"]) == list(range(7))),
}


def test_every_template_is_here():
    assert set(ex.library.ALL) <= set(T)


@pytest.mark.parametrize("name", T)
def test_template(S, name):
    make, shots, good = T[name]
    e = make(S)
    assert str(e) and e.seconds(1) > 0
    r = e.simulate(shots)
    assert good(r), r


def test_result_apply_save_and_own_analysis(S, tmp_path, capsys):
    S.set("q1.pi.gain", 0.07)
    seen = []
    r = ex.rabi(S.q1, points=31).simulate(300, live=lambda r: seen.append((r.progress, r.iq.copy())))
    assert len(seen) > 3 and seen[0][0] < 0.5 and np.isfinite(seen[0][1]).all() and seen[-1][0] == 1
    assert "apply() sets q1.pi.gain: 0.0700 -> 0.0" in repr(r)
    r.apply()
    assert abs(S.q1.pi.gain - 0.08) < 0.002 and "q1.pi.gain: 0.0700 -> " in capsys.readouterr().out
    a, n = ex.load(r.save(str(tmp_path)))
    assert np.array_equal(a["iq"], r.iq) and n["setup"]["qubits"]["q1"]["pulses"]["pi"]["gain"] == 0.07 and n["fit"]["ok"] and n["description"][0]["steps"] == 31
    r.analyse(lambda r: dict(top=float(r.population.max())))
    assert r.values.top > 0.9 and not r.proposals
    flat = ex.rabi(S.q1, top=0.0005, points=31).simulate(20)
    with pytest.raises(ProgramError, match="not applied"):
        flat.apply()


def test_a_fit_that_missed_is_not_trusted():
    x = np.linspace(0.06, 0.1, 31)
    a, b = ex.Fit("parabola", x, 1 - 500 * (x - 0.14) ** 2), ex.Fit("cosine", x, np.cos(2 * np.pi * 5 * x) + 1e-3 * np.cos(900 * x))
    assert not a.ok and "outside the scan" in a.why and not b.ok
    assert ex.Fit("parabola", x, 1 - 500 * (x - 0.08) ** 2 + 1e-3 * np.cos(900 * x)).ok


def test_own_experiment_and_named_measurements(S):
    @ex.experiment(show="population", shots=100)
    def twice(p, q, gains=(0.0, 0.08)):
        g = p.scan("gain", gains)
        q.pi(gain=g)
        p.sync()
        q.measure("first")
        q.measure()
    r = twice(S.q1).simulate()
    first = r._pop(r["first"])
    assert first.shape == (2,) and first[0] < 0.1 and first[1] > 0.9 and r.population[1] > 0.85


def test_the_board_runner():
    """Rounds are separate runs, averaged here; the reason of a refusal is the last line of stderr."""
    import io

    class Client:
        n = 0

        def run(self, entry, args, image=None):
            assert entry == "qexp" and args[0] == "--cfg-z"
            self.n += 1
            b = io.BytesIO()
            np.savez(b, i=np.full(3, float(self.n)), q=np.zeros(3), x=np.arange(3))
            return dict(returncode=0, files={"out.npz": b.getvalue()}) if self.n < 5 else dict(returncode=3, files={}, stderr="noise\nthe gain is beyond full scale\n")
    b, seen = ex.Board(Client()), []
    d = b.run([dict(rounds=4)], lambda k, done, n, iq: seen.append((done, n, iq[0].real)))
    assert d[0]["i"][0] == 2.5 and seen == [(1, 4, 1.0), (2, 4, 1.5), (3, 4, 2.0), (4, 4, 2.5)] and d[0]["round_i"].shape == (4, 3)
    with pytest.raises(ex.RunError, match="beyond full scale"):
        b.run([dict(rounds=1)])


def test_drawings(S):
    mpl = pytest.importorskip("matplotlib")
    mpl.use("Agg")
    for e in (ex.ramsey(S.q1), ex.reset_check(S.q1), ex.swap_train(S.q1, [S.s4, S.s5], cycles=3), ex.rb(S.q1, others=[S.q2], depths=(3,)), ex.chevron(S.q1, S.s4)):
        ax = e.draw()
        assert "q1 readout\n(readout.tone)" in [t.get_text() for t in ax.get_yticklabels()]
        ax.figure.canvas.draw()
    S.q1.play(const(1, gain=0.1)).sync().measure().draw()
    ex.readout_levels(S.q1).simulate(50).plot().figure.canvas.draw()


def test_labdev_runner():
    """Labdev against a stand-in for its HTTP interface: an interruption while waiting, the run that arrives late, running averages, errors, tags."""
    import http.server, io, json, threading
    from qick.qick2.experiments import runners
    seen, trouble = [], dict(wait=1, data=2)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, d, code=200):
            b = json.dumps(d).encode()
            self.send_response(code)
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            assert self.headers['Authorization'] == 'Bearer t'
            if '/live' in self.path:
                n = 1 if 'after=-1' in self.path else 2
                return self.answer(dict(status='running' if n == 1 else 'done', version=n, streams=[dict(note='round %d/2' % n, meta={}, y=dict(I=[n, n], Q=[0, 0]))]))
            if trouble['data']:
                trouble['data'] -= 1
                return self.answer(dict(detail='no run'), 404)
            f = io.BytesIO()
            np.savez(f, i=np.ones(2), q=np.zeros(2))
            self.answer(dict(arrays={'file__seq_0.npz': dict(values=list(f.getvalue()))}))

        def do_POST(self):
            d = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((self.path, d))
            if d.get('fn') == 'submit':
                return self.answer(7)
            if d.get('fn') == 'wait':
                if trouble['wait']:
                    trouble['wait'] -= 1
                    return self.answer({}, 502)
                return self.answer([dict(id=7, code='cabc1', status='failed' if trouble.get('fail') else 'done', error='the board is cold')])
            self.answer({})
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    r = runners.Labdev.__new__(runners.Labdev)
    old, runners.Labdev._find = runners.Labdev._find, staticmethod(lambda a: dict(LABDEV_TOKEN='t', LABDEV_URL='http://127.0.0.1:%d' % s.server_port))
    try:
        r = runners.Labdev('b', image='i', session='s')
    finally:
        runners.Labdev._find = old
    got = []
    out = r.run([dict(reps=10, rounds=2)], lambda *a: got.append(a[:3]))
    assert out[0]['i'].tolist() == [1, 1] and got == [(0, 1, 2), (0, 2, 2)] and r.last.endswith('/run/cabc1')
    assert seen[0][1]['args'][2]['image'] == 'i' and seen[0][1]['kwargs'] == dict(session='s', description='QICK II program') and seen[-1][1]['add'] == ['qick2']
    trouble['fail'] = 1
    with pytest.raises(ex.RunError, match='the board is cold'):
        r.run([dict(reps=10)])
    s.shutdown()


def test_simulate_with_a_board_calibration():
    """A setup whose readout was calibrated on a board still simulates with sensible populations, and keeps its own numbers."""
    S = ex.Setup.demo()
    S.runner = object()
    S.q1.readout.update(phase=10.0, threshold=-700.0, levels=[[-1700, -180], [240, -180]])
    was = dict(S.q1.readout)
    r = ex.readout_levels(S.q1).simulate(200, live=False)
    r = ex.rabi(S.q1, top=0.16, points=9).simulate(200, live=False)
    assert S.q1.readout == was and abs(r.population[0]) < 0.1 and r.population.max() > 0.85


def test_the_timetable(S):
    """What plays when, as data: from the compiled program, with the phases that frames hold and the outcome a pulse hangs on."""
    t = sweep(0, 10 * us, 11, "time")
    a, b, c, read, rec = S.q1.half().wait(t).pi().wait(t).half(phase=180 * t + 30).sync().measure().times()
    assert [x["plays"] for x in (a, b, c, read, rec)] == ["half", "pi", "half", "read", "record"]
    assert abs((b["start"] - a["end"]) - 10) < 2 * ns and abs((c["start"] - b["end"]) - 10) < 2 * ns
    assert c["phase"] == 30 and b["gain"] == pytest.approx(0.08, rel=1e-3) and b["freq"] == pytest.approx(3563.6, abs=1e-3)
    first = S.q1.half().wait(t).pi().sync().measure().times(0)
    assert first[1]["start"] == first[0]["end"] and "first point of the sweep: time = 0" in str(first)
    x = ex.swap_train(S.q1, [S.s4, S.s5], cycles=4, phase_steps={("s4", "s5"): 2.0}).times()
    assert [round(y["phase"], 2) for y in x.of("s4")] == [0, 2, 4, 6] and {y["phase"] for y in x.of(S.s5)} == {0}
    with Program() as p:
        S.q1.half()
        p.sync()
        m = S.q1.measure("before")
        with p.if_(m.excited):
            S.q1.pi()
        p.sync()
        S.q1.measure("after")
    assert [(y["plays"], y["when"]) for y in p.times()] == [("half", ""), ("read before", ""), ("record before", ""), ("pi", "e"), ("read after", ""), ("record after", "")]
    r = p.simulate(400, live=False)                                              # a with block runs as it is
    assert abs(r.excited("before") - 0.5) < 0.1 and r.excited("after") < 0.1 and r.excited() == r.population and "before: excited" in str(r)


def test_silence_is_broken(S):
    """What used to go wrong without a word."""
    import warnings
    with pytest.warns(UserWarning, match="share the tone coupler.a"):
        S.s4.swap().on(S.s5)
    with pytest.warns(UserWarning, match="does not notice the pulses of s4"):
        S.s4.swap().then(S.q1).measure().simulate(5, live=False)
    S.set("s5.tone", "coupler.b")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        S.s4.swap().on(S.s5).swap().then(S.q1).measure().times()
        S.set("s5.tone", "coupler.a")
        S.s4.swap().then(S.s5).swap().sync().on(S.s4).swap().then(S.q1).measure().times()
        S.q1.pi().sync().measure().simulate(5, live=False)
    S.set("q2.readout", dict(tone="readout.tone", input="ro0", freq=751.0, gain=0.05, length=1.0))
    assert S.q2.readout["freq"] == 751.0 and S.tones["coupler.a"] == ["s4", "s5"] and S.inputs == ["ro0"]
    with pytest.raises(ProgramError, match="unknown setting lenght"):
        S.set("q2.readout", dict(lenght=1.0))


def test_a_program_uses_the_setup_as_it_is_when_it_runs(S):
    """However it was written: one line, a with block, a train, a drive behind."""
    q = S.q1
    line = q.half().sync().measure()
    with Program() as block:
        q.pi(phase=90)
        with block.behind(S.q2, gain=0.01):
            block.wait(50 * ns)
        block.train([(S.s4, "swap"), (S.s5, S.s5.swap)], 2, 0.1)
        block.sync()
        q.measure()
    fixed = q.half.but(gain=0.01)().sync().measure()
    block.times()
    for k, v in {"q1.half.gain": 0.06, "q1.pi.gain": 0.09, "q1.freq": 3570.0, "q2.freq": 3410.0, "s5.swap.gain": 0.2, "s4.freq": 900.0}.items():
        S.set(k, v)
    near = lambda x, v: abs(x - v) < 1e-3                                         # noqa: E731
    a = line.times()[0]
    assert near(a["gain"], 0.06) and near(a["freq"], 3570)
    t = {x["plays"] + x["line"]: x for x in block.times()}
    assert near(t["piq1"]["gain"], 0.09) and t["piq1"]["phase"] == 90 and near(t["piq1"]["freq"], 3570)
    assert near(t["swaps5"]["gain"], 0.2) and near(t["swaps4"]["freq"], 900) and near(next(x for x in block.times() if x["line"] == "q2")["freq"], 3410)
    assert near(fixed.times()[0]["gain"], 0.01)                                  # what was changed by hand stays


def test_small_mistakes_of_newcomers(S):
    q = S.q1
    with pytest.raises(ProgramError, match="two axes are called 'x'"):
        q.pi(gain=sweep(0, 0.1, 5), phase=sweep(0, 360, 9)).sync().measure().times()
    with pytest.raises(ProgramError, match="nothing before it"):
        q.sync()
    assert q.readout.freq == 750.1 and q.readout.ringdown is None
    x = q.half().wait(t := sweep(0, 2, 5, "t")).half(phase=360 * t + 5).sync().measure().times()
    assert x[1]["swept"] == ["phase"] and x[1]["phase"] == 5 and "5.0*" in str(x)
    r = ex.rabi(q).simulate(300, live=False)
    assert r.proposals["q1.half.gain"] == pytest.approx(r.proposals["q1.pi.gain"] / 2)


def test_the_simulated_qubit_hears_tones_together(S):
    """Pulses of two tones that overlap add up, and each tone plays its own shape."""
    S.lines["x"] = ex.core.Line(S, "x", dict(tone="manipulate.m1", freq=3563.7))
    q, x = S.q1, S.lines["x"]
    S.set("q1.freq", 3563.7)
    half = gauss(35 * ns, gain=0.04)
    both = q.play(half).beside(x).play(half).sync().on(q).measure().simulate(300, live=False)
    assert both.population > 0.95                                                # two halves at once are a pi pulse
    against = q.play(half).beside(x).play(half, phase=180).sync().on(q).measure().simulate(300, live=False)
    assert against.population < 0.05                                             # and cancel with opposite phase
    other = q.play(const(20 * ns, gain=0.0001)).then(x).play(half).play(half).then(q).measure().simulate(300, live=False)
    assert other.population > 0.95                                               # the Gaussian is found in x's memory, not in q1's
    far = q.pi().then(x).play(flat_top(1 * us, sigma=25 * ns, gain=0.05), freq=3603.7).beside(S.s4).play(flat_top(1 * us, sigma=25 * ns, gain=0.05)).then(q).measure()
    assert far.simulate(300, live=False).population > 0.9                        # two drives that hit nothing leave the qubit alone


def test_a_stopped_job_keeps_what_it_finished(S):
    @ex.experiment(show="quadratures", shots=20)
    def two(p, q, outer=(10, 20, 30), inner=None):
        n = p.scan("outer", outer)
        m = p.scan("inner", inner) if inner else 0
        q.pi(gain=p.sweep("gain", 0, 0.1, 4))
        p.wait((n + m) * ns)
        q.measure()

    class Kept:
        def __init__(self, n):
            self.n = n

        def fetch(self, code, n):
            return [dict(i=np.full(4, k + 1.0), q=np.zeros(4)) if k < self.n else None for k in range(n)]
    r = two(S.q1).collect("abc", on=Kept(2))
    assert r.axes["outer"].tolist() == [10, 20] and r.iq.shape == (2, 4) and r.iq[1, 0] == 2
    r = two(S.q1, inner=(1, 2)).collect("abc", on=Kept(5))                       # the third outer value had only half of its inner ones
    assert r.axes["outer"].tolist() == [10, 20] and r.iq.shape == (2, 2, 4)
    assert two(S.q1).collect("abc", on=Kept(3)).iq.shape == (3, 4)
    with pytest.raises(ProgramError, match="finished nothing"):
        two(S.q1).collect("abc", on=Kept(0))


def test_what_the_first_user_met(S, capsys):
    """Notes of somebody who calibrated a qubit from nothing with it."""
    q = S.q1
    r = q.pi().sync().measure().simulate(20, live=False)
    assert r.apply() is r and "proposes nothing" in capsys.readouterr().out and not r.proposals
    assert ex.results._change(3563.5755, 3563.5812) == "3563.5755 -> 3563.5812 (+0.0057)" and ex.results._change(None, 0.5) == "not set -> 0.5"
    assert ex.t1(q, points=5)._with(7.0).program().description()["relax"] == 7.0
    assert ex.t1(q, points=5).simulate(5, live=False, relax=300.0).raw and q.half().measure().simulate(5, live=False, relax=300.0).raw
    S.set("q1.pulses.pi_ef", gauss(20 * ns, gain=0.1))
    assert S.set("q1.pulses.pi_ef.gain", 0.2) == 0.1 and q.pi_ef.gain == 0.2
    r = ex.reset_check(q).simulate(200, live=False)
    assert 0 < r.err.left_from_e < 0.05 and "left_from_e = " in repr(r) and "(" in repr(r).split("left_from_e = ")[1].split("\n")[0]


def test_fits_of_dips_beside_peaks_and_of_valleys():
    rng = np.random.default_rng(3)
    x = np.linspace(746, 754, 81)
    z = (900 * np.exp(1j) + 1500 * np.exp(2.5j) / (1 + 2j * (x - 750.12) / 0.48)) * np.exp(-2j * np.pi * (x - 750) * 0.21) + 60 + rng.normal(0, 40, (2, 81)).T @ [1, 1j]
    f = ex.results.Resonance(x, z)
    assert f.ok and abs(f.center - 750.12) < 0.02 and abs(f.width - 0.48) < 0.05 and 0 < f.err.center < 0.02
    assert not ex.results.Resonance(x, rng.normal(0, 40, (2, 81)).T @ [1, 1j]).ok
    x = np.linspace(-5, -2, 17)
    y = 0.05 + 0.85 * np.sin(np.pi * (x + 3.63) / 2.6) ** 2 + rng.normal(0, 0.02, 17)
    f = ex.Fit("valley", x, y)
    assert f.ok and abs(f.center + 3.63) < 0.05 and abs(f.period - 2.6) < 0.2


def test_drag_from_nothing(S):
    """Wide and then close: what the simulated qubit wants."""
    S.set("q1.pi", gauss(35 * ns, gain=0.08))
    for _ in range(2):
        r = ex.drag(S.q1).simulate(200, live=False)
        assert r.ok, r
        r.apply()
    assert r.err is not None and r.fit.err.center < 0.1 * ns and -1.5 * ns < S.q1.pi.drag < 0


# ---------------------------------------------------------------------------------------------- several ways to read one qubit
def test_named_readouts(tmp_path):
    """What a named readout takes over, and that it keeps its place in the setup's file."""
    s = ex.Setup.demo()
    q = s.q1
    s.set("q1.readout", dict(q.readout, levels=[[0, 0], [1, 0]], threshold=0.5, phase=30.0, pulse_length=1.7))
    s.set("q1.readouts.mid", dict(length=1.0, gain=0.03))
    s.set("q1.readouts.strict", dict(like="mid", threshold=0.9))
    assert q.reads("mid").length == 1.0 and q.reads("mid").freq == q.readout.freq and q.reads("mid").levels is None and q.reads("mid").pulse_length is None and q.reads("mid").threshold is None
    s.set("q1.readouts.mid.levels", [[0, 1], [2, 1]])
    assert q.reads("strict").levels == [[0, 1], [2, 1]] and q.reads("strict").threshold == 0.9
    assert s.set("q1.readouts.mid.weights", [1, 1j, -0.5]) is None and q.readouts["mid"].weights == dict(i=[0, -32766, 0], q=[32766, 0, -16383])
    assert q.reads("mid").levels is None                                         # of the signal without weights
    s.set("q1.readouts.mid.segments", [(0.2, 1), dict(length=0.8, gain=0.5, phase=90)])
    f = str(tmp_path / "s.json")
    s.save(f)
    again = ex.Setup.load(f)
    assert again.to_dict() == s.to_dict() and len(open(f).read().splitlines()) < 150
    assert "3 values" in repr(again.q1.readouts) and "2 pieces" in repr(again.q1.readouts)
    with pytest.raises(ex.ProgramError, match="circle"):
        s.set("q1.readouts.mid.like", "strict")
    assert q.reads("strict").gain == 0.03                                        # and nothing has changed
    with pytest.raises(ex.ProgramError, match="no .*'soft'|soft"):
        q.measure(readout="soft").times()
    with pytest.raises(ex.ProgramError, match="unknown setting lenght"):
        s.set("q1.readouts.x", dict(lenght=1))


def test_each_measurement_its_own_window():
    """Windows, gains, pieces and frequency of two measurements in one program, as they are compiled; a sweep of one does not move the other."""
    s = ex.Setup.demo()
    s.set("q1.readouts.mid", dict(length=1.0, gain=0.04, delay=0.3, segments=[(0.2, 1, 0), (0.4, 0.5, 90), (0.6, 0.25, -90)]))
    q = s.q1
    f = ex.sweep(q.readout.freq - 1, q.readout.freq + 1, 3)
    p = q.measure("first", readout="mid").sync().pi().sync().measure("last", freq=f).program()
    c = p.plan()
    for r, df in zip(c.rows, (-1, 0, 1)):
        g, (a, b) = c.c.g, r["wins"]
        assert abs(a["length"] / g - 1.0) < 0.01 and abs(b["length"] / g - q.readout.length) < 0.01 and abs(a["t"] / g - 0.3) < 0.01
        assert abs(r["played"]["ro_m0"]["freq"] - q.readout.freq) < 0.01 and abs(r["played"]["ro"]["freq"] - q.readout.freq - df) < 0.01
        mine = [x for t, at, x in r["pulses"] if t == c.c.read["index"] and at < 1.25 * g]
        long = [sum(x["dur"] for x in mine if x["gain"] == k) / 16 / g for k in sorted({x["gain"] for x in mine}, reverse=True)]      # (a long flat piece is two)
        mine = [x for x, y in zip(mine, [None] + mine) if y is None or x["gain"] != y["gain"]]
        assert np.allclose([x["gain"] / 32767 for x in mine], [0.04, 0.02, 0.01], atol=1e-4) and np.allclose(long, [0.2, 0.4, 0.6], atol=0.01)
        assert np.allclose([(x["phase"] - mine[0]["phase"]) % 2 ** 32 / 2 ** 32 for x in mine], [0, 0.25, 0.75], atol=1e-6)
    t = p.times()
    assert [x["plays"] for x in t].count("read first") == 1


def test_weights_for_one_of_two():
    """Only the windows that have weights use them, and the other one is on the usual scale; one set per program."""
    s = ex.Setup.demo()
    q = s.q1
    s.set("q1.readouts.mid", dict(length=1.0, weights=[1.0] * 64))
    with pytest.raises(ex.ProgramError, match="readout weights; this window takes"):
        q.measure(readout="mid").sync().measure().times()
    n = q.measure(readout="mid").sync().measure().program
    from qick.qick2 import seq
    clocks = int(round(1.0 * s.desc["clocks"]["adc_fs_MSps"] / 8))
    s.set("q1.readouts.mid.weights", [1.0] * clocks)
    c = n().plan()
    assert [w["weighted"] for w in c.rows[0]["wins"]] == [True, False] and isinstance(c, seq.Plan)
    r = q.measure("a", readout="mid").sync().measure("b").simulate(300, qubit=dict(noise=0.0))
    k = q.measure("a", length=1.0).sync().measure("b").simulate(300, qubit=dict(noise=0.0))
    assert np.allclose(r["a"] * 65536 / 32766, k["a"], rtol=0.02) and np.allclose(r["b"], k["b"], rtol=0.02)
    s.set("q1.readout.weights", [1j] * int(round(q.readout.length * s.desc["clocks"]["adc_fs_MSps"] / 8)))
    with pytest.raises(ex.ProgramError, match="one set of weights"):
        n().plan()


def test_calibrate_a_named_readout():
    """Weights and levels of a readout that is not the usual one, written where they belong; then both in one program, each read with its own levels."""
    s = ex.Setup.demo()
    q = s.q1
    usual = ex.readout_levels(q).simulate(live=False).apply().values.fidelity     # (the demo's pi pulse is not quite right)
    s.set("q1.readouts.mid", dict(length=1.0, gain=0.8 * q.readout.gain))
    w = ex.readout_weights(q, readout="mid").simulate(live=False)
    assert list(w.proposals) == ["q1.readouts.mid.weights"] and w.values.gain_in_snr >= 1
    w.apply()
    before = dict(q.readout)
    r = ex.readout_levels(q, readout="mid").simulate(live=False)
    assert set(r.proposals) == {"q1.readouts.mid.%s" % x for x in ("phase", "threshold", "levels", "clouds")} and abs(r.values.fidelity - usual) < 0.05
    r.apply()
    assert dict(q.readout) == before
    r = q.pi().sync().measure("a", readout="mid").sync().pi().sync().measure("b").simulate(2000, keep_shots=True)
    assert r.excited("a") > 0.9 and r.excited("b") < 0.35 and abs(r.where(a="e")[1] - usual) < 0.05


def test_reset_of_its_own():
    """A reset with another readout, its own threshold and pulses per round; the last round can be looked at."""
    s = ex.Setup.demo()
    q = s.q1
    ex.readout_levels(q).simulate(live=False).apply()
    s.set("q1.readouts.quick", dict(length=1.0))
    ex.readout_levels(q, readout="quick").simulate(live=False).apply()
    s.set("q1.pi_ef", ex.gauss(20 * ex.ns, gain=0.1, freq=q.freq - 200))
    x = q.pi().reset(pulses=["pi", ("pi", "pi_ef"), "pi"], readout="quick", name="reset").sync().measure()
    names = [d["name"] for d in x.program().items if d["kind"] == "pulse"]
    assert names == ["pi", "pi", "pi", "pi_ef", "pi"]
    r = q.pi().reset(2, readout="quick", name="reset").sync().measure().simulate(1000, relax=5)
    assert r.population < 0.1 and r.excited("reset") < 0.25
    r = q.pi().reset(1, threshold=1e9).sync().measure().simulate(300, relax=300)
    assert r.population > 0.9                                                    # never above that threshold, so never flipped
    with pytest.raises(ex.ProgramError, match="one entry per round"):
        q.reset(3, pulses=["pi", "pi"])


def test_a_drive_in_the_open_window_is_told():
    """A pulse after the readout's pulse but before the end of its window: a sync was forgotten there too."""
    s = ex.Setup.demo()
    q = s.q1
    s.set("q1.readouts.mid", dict(length=1.0, pulse_length=0.8, delay=0.4))
    with pytest.warns(UserWarning, match="is driven during its readout"):
        q.measure(readout="mid").wait(1.0).pi().sync().measure().times()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        q.measure(readout="mid").sync().wait(1.0).pi().sync().measure().times()
    w = ex.readout_weights(q).simulate(100, live=False)
    assert "weights" in str(w) and len(str(w)) < 600


@pytest.mark.parametrize("name, first", [("t1", "pi"), ("ramsey", "half"), ("echo", "half")])
def test_coherence_after_a_preparation(S, name, first):
    """before= plays ahead of the first pulse, on the board's own time too; without it nothing changes."""
    f, q = getattr(ex, name), S.q1
    plain, after = f(q, points=5), f(q, points=5, before=q.reset(2))
    a, b = ([(y["plays"], y["when"]) for y in e.times()] for e in (plain, after))
    assert a[0] == (first, "") and b[-len(a):] == a and [y for y in b if y[1]] == [("pi", "e")] * 2
    assert after.program().description()["relax"] == 5.0 < plain.program().description()["relax"]
    assert after.times()[len(b) - len(a)]["start"] >= max(y["end"] for y in after.times()[:len(b) - len(a)])


def test_instrument_settings_go_with_every_job(monkeypatch):
    """A labdev job first sets the configuration's standing values: settings made once, at the start, would be gone in the first run."""
    from qick.qick2.experiments import runners
    monkeypatch.setattr(runners.Labdev, "_find", staticmethod(lambda agent: {}))
    sent = []
    monkeypatch.setattr(runners.Labdev, "_py", lambda self, fn, *a, **k: sent.append(k) or 1)
    r = runners.Labdev("b", image="i", home="rollback", instruments={"readout_lo": {"power": 13}}, home_instruments={"readout_lo": {"power": 8}})
    r.submit("m:f", image="i")
    r.submit("m:g", image="rollback")                                                    # the others' image: with their values
    runners.Labdev("b", image="i").submit("m:f", image="i")
    assert [k.get("values") for k in sent] == [{"-": {"bias.readout_lo.power": 13}}, None, None]
    del sent[:]
    runners.Labdev("b", image="i", target="q1", instruments={"readout_lo": {"power": 13}}).submit("m:f", image="i")      # the qubit's own values, ours on top
    assert sent[0]["target"] == "q1" and sent[0]["values"] == {"q1": {"bias.readout_lo.power": 13}}


@pytest.mark.parametrize("turned", [-3.0, 3.0])
def test_pi_phase_goes_back_to_zero(S, turned):
    """A pi pulse that is turned: the angle has its sign, and the proposal takes it back (it went the other way until 2 Jan 2027)."""
    S.set("q1.pi.phase", turned)
    r = ex.pi_phase(S.q1, blocks=4, points=13).simulate(300, live=False)
    assert abs(r.values.pi_turned_deg - turned) < 0.5 and abs(r.proposals["q1.pi.phase"]) < 0.5


def test_two_clouds_with_a_warm_qubit():
    """The centres are the clouds', not the averages, which a warm qubit and a pi pulse that misses pull together."""
    from qick.qick2.experiments.library import two_clouds
    rng = np.random.default_rng(3)
    make = lambda n, e: np.where(rng.random(n) < e, 3.2, 0.0) + rng.normal(size=n)                  # noqa: E731
    a, b = make(8000, 0.3), make(8000, 0.78)
    g, e, s, w0, w1 = two_clouds(a, b)
    assert abs(g) < 0.1 and abs(e - 3.2) < 0.1 and abs(s - 1) < 0.05 and abs(w0 - 0.3) < 0.03 and abs(w1 - 0.78) < 0.03
    assert a.mean() > 0.8 and b.mean() < 2.7


def test_threshold_as_a_distance_from_a_cloud(S):
    q = S.q1
    with pytest.raises(ProgramError, match="run readout_levels"):
        q.reset(threshold="2 sigma from g").measure().program().description()
    r = ex.readout_levels(q).simulate(2000, live=False)
    r.apply()
    g, e, s = q.readout.clouds
    assert g < q.readout.threshold < e and r.values["apart_sigma"] == pytest.approx((e - g) / s)
    S.set("q1.readouts.strict", dict(threshold="3.5 sigma from g"))
    thr = lambda c: [x["threshold"] for x in c.program().description()["seq"] if x["type"] == "measure"]      # noqa: E731
    assert thr(q.reset(readout="strict").measure()) == [pytest.approx(g + 3.5 * s)]
    assert thr(q.reset(threshold="2 sigma from e").measure()) == [pytest.approx(e - 2 * s)]
    S.set("q1.readout.clouds", [g + 1, e + 1, 2 * s])                                    # calibrated again: the strict one follows
    assert thr(q.reset(readout="strict").measure()) == [pytest.approx(g + 1 + 7 * s)]
    for bad in ("3 sigma", "x sigma from g", "3 sigma from f"):
        with pytest.raises(ProgramError, match="3.2 sigma from g"):
            thr(q.reset(threshold=bad).measure())
    S.set("q1.readout.weights", [1, 1])                                                  # another signal
    assert "clouds" not in q.readout


def test_fraction_counts_shots(S):
    q = S.q1
    r = q.half().sync().measure("before").sync().measure("last").simulate(1500, keep_shots=True, live=False)
    f, err, n = r.fraction("before")
    assert abs(f - 0.5) < 0.06 and n == 1500 and err == pytest.approx(np.sqrt(f * (1 - f) / n))
    a, da, na = r.fraction(before="g")
    b, _, nb = r.fraction("last", before="e")
    assert na + nb == 1500 and a < 0.05 < 0.8 < b and da > 0
    with pytest.raises(ProgramError, match="before="):
        r.fraction(before="f")
    with pytest.raises(ProgramError, match="keep_shots"):
        q.measure("x").simulate(20, live=False).fraction()
    t = q.pi().wait(sweep(0, 80 * us, 5, "time")).sync().measure("m").simulate(400, keep_shots=True, live=False)
    f, err, n = t.fraction()
    assert f.shape == err.shape == n.shape == (5,) and f[0] > 0.8 > 0.4 > f[-1]


def test_weights_between_chosen_states(S):
    q = S.q1
    S.set("q1.pi_ef", gauss(35 * ns, gain=0.06, freq=3363.0))
    e = ex.readout_weights(q, states=("g", "f"))
    assert list(e.simulate(20, live=False).axes["state"]) == ["g", "f"]
    assert [x["plays"] for x in e.times(state="f")][:2] == ["pi", "pi_ef"] and "pi" not in [x["plays"] for x in e.times(state="g")]
    with pytest.raises(ProgramError, match="states"):
        ex.readout_weights(q, states=("g", "h")).times()


def test_collect_tells_when_the_setup_has_changed(S):
    """A phase is proposed on top of the one that played: with another one in the setup by now it would be wrong."""
    import warnings
    e = ex.readout_levels(S.q1)
    r = e.simulate(100, live=False)
    cfgs = [ex.core._Lower(p).desc(100, 1, True) for _, p in e.programs()]

    class Kept:
        fetch = staticmethod(lambda run, n: r.raw)
        sent = staticmethod(lambda run: cfgs)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        e.collect("abc", on=Kept)
    S.set("q1.readout.phase", 100.0)
    with pytest.warns(UserWarning, match="ro.phase was 270.0, is 100.0"):
        ex.readout_levels(S.q1).collect("abc", on=Kept)
