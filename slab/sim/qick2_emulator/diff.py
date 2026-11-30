"""Differential test: the fast emulator against the reference emulator and the Lean model.

    python diff.py random N [SEED0] [--long] [--backends=py,py+macro,c,c+macro]
    python diff.py lean N SEED [--batch=5000] [--backends=...]

``random``: programs from ``randprog`` (the model generator's distributions; ``--long``
for long runs with loops and waits), each run by the reference emulator and by every fast
backend; every record, the flags and the first fault must be identical.

``lean``: N programs from the Lean model's own generator (``lake exe player export``,
built in ``slab/verify/qick2-player``), in batches; each fast backend must reproduce the
model's records, flags and first fault, as the reference does.

Prints counts and the first differences; exit status 1 on any difference.
"""
from __future__ import annotations

import json
import os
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
    if args[0] == "lean":
        batch = 5000
        for a in sys.argv:
            if a.startswith("--batch="):
                batch = int(a.split("=")[1])
        sys.exit(1 if main_lean(int(args[1]), int(args[2]), batch, bk,
                                "--no-ref" not in sys.argv) else 0)
