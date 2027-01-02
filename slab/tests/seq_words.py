"""The words some programs compile to, as hashes: a change of the compiler that is meant for new programs leaves these alone (test_qick2_seq.py)."""
import hashlib
import json

from qick.qick2 import experiments as ex, seq
from qick.qick2.experiments import runners


def words(plan, passes=3):
    """Everything a run of the plan is made of: events, parameters, templates, tables, and what is expected of it."""
    h = hashlib.sha256()
    for ch in plan.chunks:
        tags, t, count, cond, secs = ch.expected(passes)
        h.update(json.dumps([[int(x) for x in ch.events], ch.params(passes), ch.templates, sorted((t, sorted(map(str, ch.pulses[t])), sorted(map(str, ch.blocks[t]))) for t in ch.tables),
                             tags, [int(x) for x in t], sorted(count.items()), cond, round(secs, 9)]).encode())
    return h.hexdigest()[:16]


def programs():
    """{name: (image, description)}"""
    s = ex.Setup.demo()
    s.set("q1.readout.levels", [[-20.0, 0.0], [20.0, 0.0]])
    s.set("q1.readout.threshold", 0.0)
    q, t = s.q1, lambda: ex.sweep(0, 20, 21)                                     # noqa: E731
    out = {n: f.programs()[0][1].description(shots=100) for n, f in dict(
        t1=ex.t1(q, points=11), ramsey=ex.ramsey(q, points=11, before=q.reset(2)), echo=ex.echo(q, points=5, pulses=3, before=q.reset(pulses=["pi", ("pi", "half")])),
        rabi=ex.rabi(q, points=21)).items()}
    out["rb"] = ex.rb(q, depths=(20,), sequences=1).programs()[0][1].description(shots=10)
    with ex.Program() as p:
        m = q.measure("a")
        with p.if_(m.excited):
            q.pi()
        with p.else_():
            q.half()
        n = q.measure("b")
        with p.if_(~m.excited):
            q.pi()
        with p.if_(n.excited):
            q.half()
        q.wait(t())
        p.sync()
        q.measure()
    out["conditions"] = p.description(shots=10)
    out["offsets"] = dict(out["ramsey"], offsets={q.tone: 0.31, q.readout.tone: 0.05})
    out["trace"] = q.pi().sync().measure(trace=True).program().description()
    return {n: (s.image, d) for n, d in out.items()}


def hashes():
    return {n: words(seq.Plan(runners.image_desc(i), d, runners.player_cfg(runners.image_desc(i)))) for n, (i, d) in programs().items()}


if __name__ == "__main__":
    print(json.dumps(hashes(), indent=1))
