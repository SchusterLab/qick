#!/usr/bin/env python3
"""QICK II configurator, command line.

  q2.py check    CONFIG          check a configuration; print every problem with what to do
  q2.py estimate CONFIG          resources and timing risk, from measured per-block numbers
  q2.py schema                   the configuration format, field by field
  q2.py generate CONFIG OUTDIR   check, estimate, and write the design files into OUTDIR
                 [--uid 0x....]  (default UID: sha256 of configuration and source commit)
                 [--src-at PATH=COMMIT ...]  a source taken at a named commit (recorded in build.json)
  q2.py json     CONFIG          the normalized configuration as JSON (what a web form sends)
  q2.py deliver  BUILD OUTDIR    copy a finished build's image, build its conductor programs,
                 [--force]       write build.json with checksums (refuses unmet timing)
  q2.py deliver --add-programs DELIVERY OUTDIR
                                 copy a delivery byte for byte and add the conductor programs it lacks
Exit status: 0 ok, 2 configuration errors.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from q2cfg import schema, estimate  # noqa: E402


def _load(path):
    try:
        c, warns = schema.normalize(schema.load(path))
    except schema.ConfigErrors as e:
        print(f"{path}: {len(e.problems)} problem(s):", file=sys.stderr)
        for p in e.problems:
            print("  - " + p, file=sys.stderr)
        sys.exit(2)
    for w in warns:
        print("warning: " + w, file=sys.stderr)
    return c


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "estimate", "json"):
        sub.add_parser(name).add_argument("config")
    sub.add_parser("schema")
    g = sub.add_parser("generate")
    g.add_argument("config")
    g.add_argument("outdir")
    g.add_argument("--uid", type=lambda s: int(s, 0))
    g.add_argument("--src-at", action="append", default=[], metavar="PATH=COMMIT",
                   help="take source PATH (under firmware/) at git COMMIT instead of the working tree")
    d = sub.add_parser("deliver")
    d.add_argument("build")
    d.add_argument("outdir")
    d.add_argument("--force", action="store_true")
    d.add_argument("--add-programs", action="store_true",
                   help="BUILD is an existing delivery: copy it to OUTDIR and add the programs it lacks")
    a = ap.parse_args(argv)
    if a.cmd == "deliver":
        from q2cfg import deliver
        try:
            if a.add_programs:
                r = deliver.add_programs(a.build, a.outdir)
                print(f"copied {a.build} to {a.outdir}, added {r['from_delivery']['added'] or 'nothing'}")
                return 0
            r = deliver.deliver(a.build, a.outdir, force=a.force)
        except deliver.DeliverError as e:
            print(f"deliver: {e}", file=sys.stderr)
            return 2
        print(f"delivered {r['name']} UID {r['uid']} (WNS {r['timing']['wns_ns']} ns) to {a.outdir}: "
              + ", ".join(sorted(r["files"].values())))
        return 0
    if a.cmd == "schema":
        print(schema.schema_text())
        return 0
    c = _load(a.config)
    if a.cmd == "check":
        print(f"{a.config}: ok ({c['name']})")
    elif a.cmd == "json":
        print(json.dumps(c, indent=1, sort_keys=True))
    elif a.cmd == "estimate":
        print(estimate.report(c)[0])
    elif a.cmd == "generate":
        from q2cfg import gen
        print(estimate.report(c)[0])
        r = gen.generate(c, a.outdir, uid=a.uid, src_at=dict(x.split("=", 1) for x in a.src_at))
        print(f"\nUID 0x{r['uid']:08X}; wrote into {a.outdir}:")
        for f in r["files"]:
            print("  " + f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
