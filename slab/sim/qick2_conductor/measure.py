"""Run the decision-latency benchmarks on every core configuration.

    python3 measure.py SIMDIR WORKDIR [CONFIG ...]

SIMDIR holds one Verilator bench per configuration (mksim.sh CONFIG SIMDIR/CONFIG).
For each configuration, compiler (gcc, clang) and routine (A, B, C) it runs one
binary on one sequence of result values three ways:
  plain    stalling read of the result, results 20..60 clocks after the acknowledge
  delay2   the same, results 100..300 clocks after
  disturb  results 6000 clocks after, with a pseudo-random branchy loop run between
           trials (bench mode 1), which changes predictor and pipeline state
and a polling build (results 20..80 clocks after: random arrival phase). Trial i has
the same architectural state in all three runs, so a latency that differs between them
for the same trial is history dependence (only trials where the core was already
waiting count). Writes WORKDIR/results.json.
"""
import json
import os
import random
import subprocess
import sys

import analyze

HERE = os.path.dirname(os.path.abspath(__file__))
ALL = ["rq_pred_mul", "rq_pred_nomul", "rq_nopred_mul", "rq_nopred_nomul",
       "ibex_small", "ibex_maxperf", "pico_barrel", "pico_2cyc", "pico_small"]
MARCH = {"rq_pred_mul": "rv32i_zmmul", "rq_nopred_mul": "rv32i_zmmul",
         "rq_pred_nomul": "rv32i", "rq_nopred_nomul": "rv32i"}
CLASS = {"A": lambda v: v & 7, "B": lambda v: 0, "C": lambda v: v & 1}
NT = 64


def march(cfg):
    if cfg in MARCH:
        return MARCH[cfg]
    if cfg.startswith("rq_"):
        m = "rv32i" if cfg.endswith("nomul") else "rv32i_zmmul"
        for e in ("zicond", "zbs", "zbb"):
            if e in cfg or cfg.endswith("_ext"):
                m += "_" + e
        return m
    if cfg.endswith("_zbb"):
        return "rv32im_zbb"
    return "rv32im"


def stim(path, seed, lo, hi):
    rv, rd = random.Random(1), random.Random(seed)   # same values, different delays
    with open(path, "w") as f:
        for _ in range(NT + 1):
            f.write("%d %x\n" % (rd.randint(lo, hi), rv.randint(0, 0xffff)))


def build(w, name, cc, ma, routine, extra):
    out = os.path.join(w, name)
    if not os.path.exists(out + ".hex"):
        subprocess.run([os.path.join(HERE, "sw", "build.sh"), out, cc, ma,
                        os.path.join(HERE, "sw", "bench.c"), "-DROUTINE_" + routine,
                        "-DNTRIALS=%d" % NT] + extra, check=True,
                       stderr=subprocess.DEVNULL)
    return out + ".hex"


def run(simdir, cfg, img, st, log, cwd, mode=0):
    subprocess.run([os.path.join(simdir, cfg, "tb"), "+img=" + img, "+stim=" + st,
                    "+log=" + log, "+maxcyc=4000000", "+mode=%d" % mode], check=True, cwd=cwd,
                   stdout=subprocess.DEVNULL)
    return analyze.trials(log)


def main():
    simdir, w = sys.argv[1], sys.argv[2]
    cfgs = sys.argv[3:] or ALL
    os.makedirs(w, exist_ok=True)
    # RISC-Q's generated Verilog reads its register-file init files from the cwd
    rtl = os.path.join(HERE, "..", "..", "..", "ext", "riscq", "conductor_rtl")
    for f in os.listdir(rtl):
        if f.endswith(".bin"):
            subprocess.run(["cp", os.path.join(rtl, f), w], check=True)
    stim(os.path.join(w, "st_plain.txt"), 1, 20, 60)
    stim(os.path.join(w, "st_delay2.txt"), 2, 100, 300)
    stim(os.path.join(w, "st_disturb.txt"), 3, 6000, 6000)
    stim(os.path.join(w, "st_poll.txt"), 4, 20, 80)
    res = {}
    rpath = os.path.join(w, "results.json")
    if os.path.exists(rpath):
        res = json.load(open(rpath))
    for cfg in cfgs:
        ma = march(cfg)
        for cc in ("gcc", "clang"):
            for r in "ABC":
                key = f"{cfg}/{cc}/{r}"
                runs = {}
                img = build(w, f"{cc}_{ma}_{r}", cc, ma, r, [])
                for var, mode in (("plain", 0), ("delay2", 0), ("disturb", 1)):
                    log = os.path.join(w, f"{cfg}_{cc}_{r}_{var}.log")
                    runs[var] = run(simdir, cfg, img, os.path.join(w, f"st_{var}.txt"), log, w, mode)
                img = build(w, f"{cc}_{ma}_{r}_h", cc, ma, r, ["-DHELPER"])
                runs["helper"] = run(simdir, cfg, img, os.path.join(w, "st_plain.txt"),
                                     os.path.join(w, f"{cfg}_{cc}_{r}_helper.log"), w)
                img = build(w, f"{cc}_{ma}_{r}_p", cc, ma, r, ["-DQ2_POLL"])
                runs["poll"] = run(simdir, cfg, img, os.path.join(w, "st_poll.txt"),
                                   os.path.join(w, f"{cfg}_{cc}_{r}_poll.log"), w)
                V = ("plain", "delay2", "disturb")
                n = min(len(runs[v]) for v in V)
                diff, classes, skipped = [], {}, 0
                for i in range(n):
                    ts = [runs[v][i] for v in V]
                    assert len({t["value"] for t in ts}) == 1
                    if not all(t["waiting"] and t["cmds"] for t in ts):
                        skipped += 1
                        continue
                    lat = {tuple(t["cmds"]) for t in ts}
                    if len(lat) > 1:
                        diff.append({"trial": i, "value": ts[0]["value"],
                                     **{v: runs[v][i]["cmds"] for v in V}})
                    classes.setdefault(CLASS[r](ts[0]["value"]), set()).update(lat)
                lat_first = sorted({c[0] for v in classes.values() for c in v})
                lat_last = sorted({c[-1] for v in classes.values() for c in v})
                poll = sorted({t["cmds"][0] for t in runs["poll"] if t["cmds"]})
                res[key] = {"first": lat_first, "last": lat_last,
                            "history_dependent": bool(diff), "history_examples": diff[:6],
                            "n_history_trials": len(diff), "n_trials": n - skipped,
                            "per_class": {str(k): sorted(list(x) for x in v) for k, v in classes.items()},
                            "poll_first": poll, "skipped_not_waiting": skipped,
                            "helper_first": sorted({t["cmds"][0] for t in runs["helper"] if t["cmds"] and t["waiting"]}),
                            "helper_last": sorted({t["cmds"][-1] for t in runs["helper"] if t["cmds"] and t["waiting"]})}
                hist = diff
                print(key, "first", lat_first, "last", lat_last, "hist", bool(hist),
                      "poll", poll[:1], "..", poll[-1:], "helper", res[key]["helper_first"], res[key]["helper_last"], flush=True)
                json.dump(res, open(rpath, "w"), indent=1)


if __name__ == "__main__":
    main()
