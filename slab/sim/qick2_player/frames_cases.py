"""Random cases for the frame ledger (Cfg.ledger, the player's FRM = 1), for replay.py.

    python frames_cases.py OUT.json [SEED [CASES [COUNTS]]]

COUNTS: frames of the tone, e.g. 8 (default) or 1,2,3,4,8 (CASES of each). With an x (3x) the tables, and the writes of
prepared values, also name frames that are not there: the hardware must read 0, change nothing and report it.

Dense on purpose: entries down to one cycle apart, updates without a pulse under a running one, 'set', 'before'
and 'after' on the same frame in successive cycles, loads next to and together with frame writes, prepared
values written in the cycles around the loads, rates of any size; branches, repeats, slot-fed increments. The
expected records, and the eight frames of every cycle, come from the emulator."""
import json
import random
import sys

from examples import to_case, Cfg, Tables, Slot, Fixed, Lookup, Loop, Inp, Cmd


def case(i, r, nf=8, bad=False):
    w = lambda: r.getrandbits(32) if r.random() < 0.8 else r.choice([0, 1, 0xFFFFFFFF, 1 << 31])     # noqa: E731
    tb = Tables(Cfg(nFrames=nf, ledger=True, frame_check=not bad))
    if r.random() < 0.8:
        tb.frame_load([w() for _ in range(nf)], [w() if r.random() < 0.7 else 0 for _ in range(nf)])
    few = r.randrange(nf + 1, 9) if bad else r.randrange(1, nf + 1)                                     # frames in use
    for _ in range(24):
        tb.pulse(freq=w(), phase=w(), gain=r.randrange(1 << 15), env=r.randrange(64), dur=r.choice([0, 0, 0, 1, 16, 16, 40]),
                 frame=r.randrange(few), inc=Slot(r.randrange(4)) if r.random() < 0.2 else w(),
                 when=r.choice(["none", "before", "after", "set"]), load=r.random() < 0.12)
    nb = 5
    for b in range(nb):
        ents, t = [], 0
        for _ in range(r.randrange(2, 30)):
            ents.append((r.randrange(24), t))
            t += r.choice([1, 1, 1, 2, 5])
        nx = r.choice([Fixed((b + 1) % nb), Fixed(r.randrange(nb)), Loop(0, r.randrange(1, 4), r.randrange(nb), (b + 1) % nb),
                       Lookup((r.randrange(4),), (r.randrange(nb), r.randrange(nb)))])
        tb.block(ents, length=max(t, 8) + r.randrange(0, 30), reps=r.randrange(1, 4), next=nx)
    for s in range(4):
        tb.step(s, 0, w())
    n = 1500
    ins = {0: Inp([Cmd.start(0)])}
    pw, pp = r.choice([0, 0.05, 0.6]), r.choice([0, 0.1, 0.8])
    for t in range(1, n):
        c = []
        if r.random() < pw:
            c.append(Cmd.frame(r.randrange(min(few, nf)), w()))
        if r.random() < pp:
            c.append(Cmd.prepare(r.randrange(16) if bad or nf == 8 else r.randrange(nf) + 8 * r.randrange(2), w()))
        if r.random() < 0.02:
            c.append(Cmd.slot(r.randrange(4), w()))
        ins[t] = Inp(c, [(k, r.random() < 0.5) for k in range(4)] if t % 6 == 0 else [])
    return to_case("frm%d%s_%d" % (nf, "x" * bad, i), tb, ins, n)


if __name__ == "__main__":
    rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    counts = sys.argv[4].split(",") if len(sys.argv) > 4 else ["8"]
    json.dump([case(i, rng, int(k.strip("x")), "x" in k) for k in counts for i in range(int(sys.argv[3]) if len(sys.argv) > 3 else 60)],
              open(sys.argv[1], "w"))
