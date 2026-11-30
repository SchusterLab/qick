"""Speed of the reference emulator and the fast emulator on the representative programs.

    python bench.py [--quick] [--json OUT]

For each program and backend: wall time, simulated cycles per wall-clock second, pulse
starts per second, and simulated time per wall-clock second (x real time at 599.04 MHz).
The reference is stepped cycle by cycle, so it is run on a shorter program and its rate
is quoted for that length (its cost per cycle does not depend on the length; marked
``measured on N cycles``). Every fast run is checked against the reference on the short
program (identical records), so the speeds are for identical outputs.
"""
from __future__ import annotations

import json
import os

import numpy as np
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import programs as P  # noqa: E402

FCLK = 599.04e6


def run(builder, kw, backend, macro=True, keep=True):
    kw = dict(kw)
    if kw.pop("vector", None) is not None:      # every window at once (measure_all)
        s, ncyc = builder(backend=backend, macro=macro, **kw)
        s.measure_with(P.SweepModel())
        t0 = time.perf_counter()
        res = s.run(ncyc)
        _ = res.bits
        dt = time.perf_counter() - t0
        npulse = sum(res[n].npulses for n in res.chans)
        return dict(cycles=ncyc, wall=dt, pulses=npulse, cyc_per_s=ncyc / dt, pulses_per_s=npulse / dt,
                    x_real=ncyc / FCLK / dt), res
    if "nshots" in kw:                           # batched shots (run_shots)
        nshots = kw.pop("nshots")
        s, ncyc = P.rb_shot(backend=backend, **kw)
        t0 = time.perf_counter()
        res = s.run_shots(nshots, ncyc, backend=backend if backend != "ref" else "ref")
        dt = time.perf_counter() - t0
        # simulated time: each shot up to its last result (the shot's real duration)
        W = res.windows
        cyc = int(np.maximum.reduceat(W["valid_at"], np.r_[0, np.flatnonzero(np.diff(W["shot"])) + 1]).sum())
        npulse = int(res.npulses.sum())
        return dict(cycles=cyc, wall=dt, pulses=npulse, cyc_per_s=cyc / dt, pulses_per_s=npulse / dt,
                    x_real=cyc / FCLK / dt), res
    if kw.pop("bits", False):
        from qick.qick2.emu.system import BitStream
        kw["model"] = BitStream(np.random.default_rng(0).random(4 * kw["shots"]) < 0.3)
    s, ncyc = builder(backend=backend, macro=macro, **kw)
    t0 = time.perf_counter()
    res = s.run(ncyc, keep=keep)
    dt = time.perf_counter() - t0
    npulse = sum(res[n].npulses for n in res.chans)
    return dict(cycles=ncyc, wall=dt, pulses=npulse, cyc_per_s=ncyc / dt, pulses_per_s=npulse / dt,
                x_real=ncyc / FCLK / dt), res


def same(a, b):
    # the reference backend keeps no slot snapshots: compare everything else
    if hasattr(a, "nshots"):
        fs = [f for f in a.windows.dtype.names if f != "slots"]
        return bool(all((a.windows[f] == b.windows[f]).all() for f in fs) and (a.bits == b.bits).all()
                    and (a.npulses == b.npulses).all() and (a.flags == b.flags).all())
    if hasattr(a._sys, "warr") and a._sys.warr is not None:
        fa = [f for f in a.windows.dtype.names if f != "slots"]
        if not all((a.windows[f] == b.windows[f]).all() for f in fa) or not (a.bits == b.bits).all():
            return False
    for n in a.chans:
        if list(a[n].records()) != list(b[n].records()):
            return False
        if vars(a[n].flags) != vars(b[n].flags) or a[n].first != b[n].first:
            return False
    import dataclasses
    ma = [(dataclasses.replace(m.window, slots=None), m.bit) for m in a.measurements]
    mb = [(dataclasses.replace(m.window, slots=None), m.bit) for m in b.measurements]
    return ma == mb


CASES = {
    # name: (builder, short kwargs for the reference and the check, full kwargs)
    "dense": (P.dense, dict(ncyc=20_000), dict(ncyc=10_000_000)),
    "rb_reset": (P.rb_reset, dict(shots=100, n_gates=100), dict(shots=100_000, n_gates=100)),
    "rb_bits": (P.rb_reset, dict(shots=100, n_gates=100, bits=True),
                dict(shots=100_000, n_gates=100, bits=True)),
    "sweep2d": (P.sweep2d, dict(nd=10, nf=10, navg=1), dict(nd=100, nf=100, navg=100)),
    "sweep_all": (P.sweep2d, dict(nd=10, nf=10, navg=1, vector=1), dict(nd=100, nf=100, navg=100, vector=1)),
    "rb_shots": (None, dict(nshots=100, n_gates=100), dict(nshots=100_000, n_gates=100)),
    "ramsey2d": (P.ramsey2d, dict(nd=10, nf=10, navg=1), dict(nd=100, nf=100, navg=100)),
    "idle": (P.idle, dict(n=3, wait=20_000), dict(n=10, wait=599_040_000)),
}


# the pure-Python engine where the full size would take many minutes (its rate does not
# depend on the length either; the size used is printed)
PY_FULL = {"dense": dict(ncyc=1_000_000), "rb_reset": dict(shots=2_000, n_gates=100),
           "rb_shots": dict(nshots=2_000, n_gates=100),
           "rb_bits": dict(shots=2_000, n_gates=100, bits=True)}


def main():
    quick = "--quick" in sys.argv
    out = {}
    backends = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--backends=")]
    backends = backends[0].split(",") if backends else ["py", "c"]
    only = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--only=")]
    for name, (b, short, full) in CASES.items():
        if only and name not in only[0].split(","):
            continue
        r_ref, res_ref = run(b, short, "ref")
        out[(name, "ref", "short")] = r_ref
        print(f"{name:9s} ref        short {r_ref['cycles']:>12,d} cyc {r_ref['wall']:8.2f} s "
              f"{r_ref['cyc_per_s']:12,.0f} cyc/s {r_ref['pulses_per_s']:10,.0f} pulses/s x{r_ref['x_real']:.2e}",
              flush=True)
        for be in backends:
            for macro in (False, True):
                if macro and name == "rb_shots":     # feedback: no closed forms anyway
                    continue
                tag = be + ("+macro" if macro else "")
                try:
                    r, res = run(b, short, be, macro)
                except RuntimeError as e:
                    print(f"{name:9s} {tag:10s} unavailable: {e}")
                    continue
                ok = same(res, res_ref)
                r["same_as_ref"] = ok
                out[(name, tag, "short")] = r
                if quick:
                    print(f"{name:9s} {tag:10s} short {r['cycles']:>12,d} cyc {r['wall']:8.3f} s "
                          f"{r['cyc_per_s']:12,.0f} cyc/s identical={ok}", flush=True)
                    continue
                # full runs keep only what the measurement model needs (flags, counts and
                # every measurement are kept): 10^7 pulse records would not fit in memory
                fk = PY_FULL.get(name, full) if be == "py" and not (macro and name == "dense") else full
                r, _ = run(b, fk, be, macro, keep=not name.startswith("rb"))
                out[(name, tag, "full")] = r
                print(f"{name:9s} {tag:10s} full  {r['cycles']:>12,d} cyc {r['wall']:8.2f} s "
                      f"{r['cyc_per_s']:12,.0f} cyc/s {r['pulses_per_s']:10,.0f} pulses/s "
                      f"x{r['x_real']:.2e} real time; short identical to ref: {ok}", flush=True)
    js = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--json=")]
    if js:
        json.dump({"|".join(k): v for k, v in out.items()}, open(js[0], "w"), indent=1)


if __name__ == "__main__":
    main()
