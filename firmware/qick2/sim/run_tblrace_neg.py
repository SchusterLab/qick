#!/usr/bin/env python3
"""Negative runs of the step-3 bench's block-table check (not part of the pass set).

    python sim/run_tblrace_neg.py CONFIG WORKDIR

Runs run_core.py twice with Q2_TBLRACE_NEG=same and =before: the bench forces block-table
writes of the started block in the cycle of each start, or in every cycle but the start (so in
the cycle before it). Each run must report `tblrace` lines of its kind; the rest of those runs
fails as it may (the forced writes corrupt the tables). Exit 0 when both kinds are caught.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    cfg, work = sys.argv[1], os.path.abspath(sys.argv[2])
    ok = True
    for kind in ("same", "before"):
        w = os.path.join(work, "neg_" + kind)
        os.makedirs(w, exist_ok=True)
        with open(w + ".log", "w") as log:
            subprocess.run([sys.executable, os.path.join(HERE, "run_core.py"), cfg, w],
                           env=dict(os.environ, Q2_TBLRACE_NEG=kind), stdout=log, stderr=subprocess.STDOUT)
        out = os.path.join(w, "out.txt")
        lines = [l.split() for l in open(out)] if os.path.exists(out) else []
        hits = [l for l in lines if l and l[0] == "tblrace"]
        mine = [l for l in hits if l[-1] == kind]
        caught = len(mine) > 0
        ok &= caught
        print(f"negative run {kind}: {len(mine)} tblrace of this kind ({len(hits)} in all): "
              f"{'caught' if caught else 'NOT CAUGHT'}")
    print("RESULT", "ok" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
