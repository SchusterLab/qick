#!/usr/bin/env python3
"""Forced and negative runs of the step-3 bench's block-table check (not part of the pass set).

    python sim/run_tblrace_neg.py CONFIG WORKDIR

The rule (player ff94b176): a block-table write in cycle w is seen by a start of that block in
cycle w or later. The bench compares the word each start takes with a shadow of the table.
Runs run_core.py three times with Q2_TBLRACE_NEG:
  same      writes of a changed word in the cycle of each start: every start must read the new
            word (no tblrace), and the same-cycle case must occur (tblnear ... same);
  before    the same in every other cycle (so in the cycle before a start): no tblrace,
            tblnear ... before occurs;
  nobypass  as same, with the player's same-cycle bypass forced off: the starts read the old
            word, and the check must report it (tblrace > 0).
The rest of those runs fails as it may (the forced writes change the tables). Exit 0 when all
three behave as stated.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WANT = {"same": ("same", False), "before": ("before", False), "nobypass": ("same", True)}


def main():
    cfg, work = sys.argv[1], os.path.abspath(sys.argv[2])
    ok = True
    for mode, (kind, want_race) in WANT.items():
        w = os.path.join(work, "neg_" + mode)
        os.makedirs(w, exist_ok=True)
        with open(w + ".log", "w") as log:
            subprocess.run([sys.executable, os.path.join(HERE, "run_core.py"), cfg, w],
                           env=dict(os.environ, Q2_TBLRACE_NEG=mode), stdout=log, stderr=subprocess.STDOUT)
        out = os.path.join(w, "out.txt")
        lines = [l.split() for l in open(out)] if os.path.exists(out) else []
        near = len([l for l in lines if l and l[0] == "tblnear" and l[-1] == kind])
        race = len([l for l in lines if l and l[0] == "tblrace"])
        good = len([l for l in lines if l and l[0] == "tblok"])
        al = len([l for l in lines if l and l[0] == "tblalign"])
        this = near > 0 and al == 0 and ((race > 0) if want_race else (race == 0 and good > 0))
        ok &= this
        print(f"{mode}: {near} starts with a write {kind}, {good} read the latest entry, {race} wrong, "
              f"{al} unaligned: {'as expected' if this else 'NOT AS EXPECTED'}"
              f" ({'must be caught' if want_race else 'must all read the new word'})")
    print("RESULT", "ok" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
