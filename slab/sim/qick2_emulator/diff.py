"""Differential test: the fast emulator against the reference emulator and the Lean model.

    python diff.py random N [SEED0] [--long] [--backends=py,py+macro,c,c+macro]
    python diff.py lean N SEED [--batch=5000] [--backends=...]
    python diff.py shots N [SEED0]

``random``: programs from ``randprog`` (the model generator's distributions; ``--long``
for long runs with loops and waits), each run by the reference emulator and by every fast
backend; every record, the flags and the first fault must be identical.

``lean``: N programs from the Lean model's own generator (``lake exe player export``,
built in ``slab/verify/qick2-player``), in batches; each fast backend must reproduce the
model's records, flags and first fault, as the reference does.

``shots``: batched shots against one-shot runs. Each case is a random system (a tone and
a readout stand-in, both from ``randprog``'s long, clean programs, each block's next
link turned into a lookup on a result bit with probability 1/3) and a measurement model
drawing from the shot streams; ``run_shots`` (C, batches of 1, 5 and 64 shots, and the
per-shot fallback) must give every shot exactly the windows, bits, I values, flags,
first faults and pulse counts of ``System(seed=(S, k)).run`` (C and Python engines).

Prints counts and the first differences; exit status 1 on any difference.
"""
from __future__ import annotations

import json
import os

import numpy as np
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "qick_lib"))

import randprog  # noqa: E402
from qick.qick2.player_emu import (Player, Ev, tables_from_json, inputs_from_json)  # noqa: E402
from qick.qick2.emu import backend as B  # noqa: E402
from qick.qick2.emu.records import iter_records, EV_FIELDS  # noqa: E402

LEAN_BIN = os.path.join(REPO, "slab", "verify", "qick2-player", ".lake", "build", "bin", "player")


def ref_form(res_log):
    return list(iter_records(res_log))


def run_backend(tb, ins, ncyc, name):
    be, _, mac = name.partition("+")
    e = B.engine(tb, backend=be, macro=bool(mac))
    e.run_until(ncyc, ins)
    return list(iter_records(e.log)), list(e.flags), e.first, e


def compare(want_log, want_flags, want_first, tb, ins, ncyc, backends):
    """None if every backend agrees, else a description of the first difference."""
    for name in backends:
        log, flags, first, e = run_backend(tb, ins, ncyc, name)
        if log != want_log:
            for i, (a, b) in enumerate(zip(log, want_log)):
                if a != b:
                    return f"{name}: record {i}: got {a} want {b}"
            return f"{name}: {len(log)} records, want {len(want_log)}"
        if flags != want_flags:
            return f"{name}: flags {flags} want {want_flags}"
        if first != want_first:
            return f"{name}: first {first} want {want_first}"
    return None


def stats_of(log):
    return sum(1 for r in log if r[0] == "pulse")


def main_random(n, seed0, long, backends):
    bad = 0
    npulse = nrec = ncyc_tot = 0
    chunks = 0
    t0 = time.time()
    for k in range(n):
        seed = seed0 + k
        for fault in (False, True):
            tb, ins, ncyc = randprog.case(seed * 2 + fault, fault, long)
            ref = Player(tb).run(ncyc, ins)
            want = ref_form(ref.log)
            fl = [ref.flags.late, ref.flags.overlap, ref.flags.stale, ref.flags.underrun]
            err = compare(want, fl, ref.first, tb, ins, ncyc, backends)
            npulse += stats_of(want)
            nrec += len(want)
            ncyc_tot += ncyc
            if err:
                bad += 1
                if bad <= 5:
                    print(f"seed {seed} fault {fault}: {err}", flush=True)
    print(f"random{' long' if long else ''}: {2 * n} programs (seeds {seed0}..{seed0 + n - 1}, "
          f"clean and fault-injecting), {ncyc_tot} cycles, {nrec} records, {npulse} starts; "
          f"backends {','.join(backends)}; differing {bad}; {time.time() - t0:.0f} s", flush=True)
    return bad


def main_lean(n, seed, batch, backends, check_ref=True):
    bad = 0
    done = 0
    npulse = nrec = 0
    nflag = 0
    t0 = time.time()
    b = 0
    with tempfile.TemporaryDirectory() as d:
        while done < n:
            k = min(batch, n - done)
            f = os.path.join(d, "x.json")
            subprocess.run(["nice", "-n", "10", LEAN_BIN, "export", str(k), str(seed + b), f],
                           check=True, stdout=subprocess.DEVNULL)
            cases = json.load(open(f))
            for case in cases:
                tb = tables_from_json(case)
                ins = inputs_from_json(case)
                ex = case["expect"]
                want = [("pulse", tuple(r[1][x] for x in EV_FIELDS)) if r[0] == "pulse" else tuple(r)
                        for r in ex["log"]]
                fl = [ex["flags"][x] for x in ("late", "overlap", "stale", "underrun")]
                from qick.qick2.player_emu import Fault
                first = None if ex["first"] is None else Fault(**ex["first"])
                err = compare(want, fl, first, tb, ins, case["ncycles"], backends)
                if check_ref and err is None:
                    ref = Player(tb).run(case["ncycles"], ins)
                    if ref_form(ref.log) != want:
                        err = "reference differs from the Lean model"
                npulse += sum(1 for r in want if r[0] == "pulse")
                nrec += len(want)
                nflag += any(fl)
                if err:
                    bad += 1
                    if bad <= 5:
                        print(f"lean seed {seed + b} {case['name']}: {err}", flush=True)
            done += k
            b += 1
            print(f"  lean {done}/{n} programs, differing {bad}, {time.time() - t0:.0f} s", flush=True)
    print(f"lean: {n} programs (export seeds {seed}..{seed + b - 1}, {batch} per seed), {nrec} records, "
          f"{npulse} starts, {nflag} with a flag; backends {','.join(backends)}"
          f"{' and the reference' if check_ref else ''}; differing {bad}; {time.time() - t0:.0f} s",
          flush=True)
    return bad


class _RoundModel:
    def measure_round(self, W, ctx):
        u = ctx.random()
        z = ctx.normal(u < 0.5)
        I = np.where(np.isnan(z), 0.0, z) + (W["slots"][:, 0] % 5)
        return I, np.zeros(len(W)), u < 0.3 + 0.1 * (W["pulse"] % 3)


class _WindowModel:
    def measure(self, w, ctx):
        u = ctx.random()
        z = ctx.normal() if u < 0.5 else 0.0
        return z + (w.slots[0] % 5 if w.slots else 0), 0.0, u < 0.3 + 0.1 * (w.pulse % 3)


def _feedback_tables(seed):
    import random as _r
    from qick.qick2.player_emu import Lookup, Block, Cfg
    tb, ins, ncyc = randprog.case(seed, False, True)
    c = tb.cfg
    if not c.lw:
        c = Cfg(**{**vars(c), "lw": 2}) if hasattr(c, "__dict__") else c
    g = _r.Random(seed)
    nb = len(tb.blocks)
    for i, b in enumerate(tb.blocks):
        if g.random() < 1 / 3 and c.lw and b.len + c.kE >= c.dlead:
            k = g.randint(1, min(2, c.lw))
            bits = tuple(g.randint(0, 3) for _ in range(k))
            tgt = tuple(g.choice([None] + list(range(i + 1, nb))) if i + 1 < nb else None
                        for _ in range(1 << k))
            tb.blocks[i] = Block(b.start, b.n, b.len, b.reps, b.lvl, Lookup(bits, tgt))
    return tb, ins, ncyc


def main_shots(n, seed0, nshots=12):
    from qick.qick2.emu.system import System
    bad = 0
    nwin = 0
    t0 = time.time()
    for k in range(n):
        seed = seed0 + k
        tq, iq, nq = _feedback_tables(4 * seed)
        tr, ir, nr = _feedback_tables(4 * seed + 2)
        if tq.cfg.lw == 0 and tr.cfg.lw == 0:
            pass
        until = max(nq, nr)

        def build(be, model, sd):
            s = System(backend=be, seed=sd)
            s.tone("q", tq)
            s.readout("r", tr, latency=1 + seed % 30)
            for t, inp in iq.items():
                s.chans["q"].inputs[t] = inp
            for t, inp in ir.items():
                s.chans["r"].inputs[t] = inp
            s.measure_with(model)
            return s

        err = None
        ref = None
        for be, B in (("c", 64), ("c", 5), ("c", 1), ("py", 64)):
            if be == "c" and not B_av():
                continue
            r = build("auto", _RoundModel(), seed).run_shots(nshots, until, batch=B, backend=be)
            if ref is None:
                ref = r
                continue
            if len(r.windows) != len(ref.windows):
                err = f"run_shots {be} batch {B}: {len(r.windows)} windows, want {len(ref.windows)} (seed {seed})"
                break
            if not ((r.windows == ref.windows).all() and (r.bits == ref.bits).all()
                    and (r.npulses == ref.npulses).all() and (r.flags == ref.flags).all()
                    and r.first == ref.first):
                err = f"run_shots {be} batch {B} differs"
                break
        nwin += len(ref.windows)
        if err is None:
            for be in ("c", "py"):
                if be == "c" and not B_av():
                    continue
                for shot in range(nshots):
                    one = build(be, _WindowModel(), (seed, shot)).run(until)
                    W, bits = ref.shot(shot)
                    OW = one.windows
                    ok = len(OW) == len(W) and all((OW[f] == W[f]).all() for f in OW.dtype.names)
                    ok = ok and [m.bit for m in one.measurements] == bits.tolist()
                    Is = ref.I[ref.windows["shot"] == shot].tolist()
                    ok = ok and [m.I for m in one.measurements] == Is
                    for i, ch in enumerate(("q", "r")):
                        f = one[ch].flags
                        ok = ok and [f.late, f.overlap, f.stale, f.underrun] == ref.flags[shot, i].tolist()
                        ok = ok and one[ch].first == ref.first[shot][i] and one[ch].npulses == ref.npulses[shot, i]
                    if not ok:
                        err = f"shot {shot} differs from its one-shot run ({be})"
                        break
                if err:
                    break
        if err:
            bad += 1
            if bad <= 5:
                print(f"shots seed {seed}: {err}", flush=True)
    print(f"shots: {n} random feedback systems x {nshots} shots (seeds {seed0}..{seed0 + n - 1}), "
          f"{nwin} windows; batched (C, batch 64/5/1; fallback) vs one-shot runs (C, Python); "
          f"differing {bad}; {time.time() - t0:.0f} s", flush=True)
    return bad


def B_av():
    return B.available()["c"][0]


def _backends():
    for a in sys.argv:
        if a.startswith("--backends="):
            return a.split("=", 1)[1].split(",")
    out = ["py", "py+macro"]
    if B.available()["c"][0]:
        out += ["c", "c+macro"]
    return out


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    bk = _backends()
    if args[0] == "random":
        n = int(args[1])
        s0 = int(args[2]) if len(args) > 2 else 1
        sys.exit(1 if main_random(n, s0, "--long" in sys.argv, bk) else 0)
    if args[0] == "shots":
        sys.exit(1 if main_shots(int(args[1]), int(args[2]) if len(args) > 2 else 1) else 0)
    if args[0] == "lean":
        batch = 5000
        for a in sys.argv:
            if a.startswith("--batch="):
                batch = int(a.split("=")[1])
        sys.exit(1 if main_lean(int(args[1]), int(args[2]), batch, bk,
                                "--no-ref" not in sys.argv) else 0)
