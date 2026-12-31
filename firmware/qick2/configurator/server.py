#!/usr/bin/env python3
"""The QICK II configurator as a web form: python3 configurator/server.py [--port 8216] [--images DIR ...]

Edits the same configuration that q2.py takes, and answers on every change with the problems, the warnings, the expected size,
whether it will fit, and which finished image already covers it. It writes nothing and starts no build.
--images: folders with deliveries (<image>/<name>.q2.json), searched for an image that already does the job.
"""
import argparse
import glob
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
Q2 = os.path.dirname(HERE)
sys.path.insert(0, Q2)
from q2cfg import estimate, schema  # noqa: E402


def to_toml(c):
    """The configuration as TOML (tables, arrays of tables, plain values)."""
    val = lambda v: json.dumps(v)                                                              # noqa: E731
    out = [f"{k} = {val(v)}" for k, v in c.items() if not _table(v) and v is not None]
    for k, v in c.items():
        if isinstance(v, dict):
            out += ["", f"[{k}]"] + [f"{a} = {val(b)}" for a, b in v.items() if b is not None]
        elif _table(v):
            for row in v:
                out += ["", f"[[{k}]]"] + [f"{a} = {val(b)}" for a, b in row.items() if not _table(b) and not isinstance(b, dict) and b is not None]
                for a, b in row.items():
                    if isinstance(b, dict):
                        out += [f"  [{k}.{a}]"] + [f"  {x} = {val(y)}" for x, y in b.items() if y is not None]
                    elif _table(b):
                        for r in b:
                            out += [f"  [[{k}.{a}]]"] + [f"  {x} = {val(y)}" for x, y in r.items() if y is not None]
    return "\n".join(out) + "\n"


def _table(v):
    return isinstance(v, dict) or (isinstance(v, list) and bool(v) and all(isinstance(x, dict) for x in v))


def needs(c):
    """What an image must offer: tones per DAC, readouts per ADC, features. For comparing images, not for building."""
    p = c.get("player") or {}
    return dict(dac={ch["dac"]: ch["tones"] for ch in c["channels"]}, frames={ch["dac"]: schema.frame_count(c, i) if p.get("frames") else 2 for i, ch in enumerate(c["channels"])},
                adc={a: sum(r["adc"] == a for r in c["readouts"]) for a in {r["adc"] for r in c["readouts"]}},
                features={k for k in ("stream", "frames", "bits", "chirp") if p.get(k)} | ({"tile_sync"} if schema.tile_sync(c) else set()), loops=schema.follow_loops(c), pins={x for t in schema.triggers(c) for x in t["pins"]}, N=c["clocks"]["N"], box=c["rf_board"]["present"])


def missing(want, have):
    """What image `have` lacks for `want` (both normalized), as a list of short reasons."""
    w, h, out = needs(want), needs(have), []
    if w["N"] != h["N"]:
        out.append(f"clock N = {h['N']}")
    if w["box"] and not h["box"]:
        out.append("no RF-board control")
    out += [f"no {f}" for f in sorted(w["features"] - h["features"])]
    if w["loops"] > h["loops"]:
        out.append("too few feedback loops")
    for d, tones in w["dac"].items():
        got = h["dac"].get(d, [])
        for multi in (False, True):
            a = sorted((t.get("count", 1) if multi else t["envelope_words"] for t in tones if (t.get("kind") == "multi") == multi), reverse=True)
            b = sorted((t.get("count", 1) if multi else t["envelope_words"] for t in got if (t.get("kind") == "multi") == multi), reverse=True)
            if len(b) < len(a):
                out.append(f"DAC {d}: {len(b)} of {len(a)} {'multi-tone blocks' if multi else 'players'}")
            elif any(x > y for x, y in zip(a, b)):
                out.append(f"DAC {d}: {'too few tones in the block' if multi else 'envelope memory too small'}")
        if got and w["frames"][d] > h["frames"][d]:
            out.append(f"DAC {d}: {h['frames'][d]} of {w['frames'][d]} phase frames")
    out += [f"ADC {a}: {h['adc'].get(a, 0)} of {n} readouts" for a, n in w["adc"].items() if h["adc"].get(a, 0) < n]
    if w["pins"] - h["pins"]:
        out.append("no trigger output on " + ", ".join(sorted(w["pins"] - h["pins"])))
    return out


def images(dirs):
    found = {}
    for d in dirs:
        for f in sorted(glob.glob(os.path.join(d, "*", "*.q2.json"))):
            try:
                j = json.load(open(f))
                found[os.path.basename(os.path.dirname(f))] = schema.normalize(j.get("config", j.get("configuration")))[0]
            except (schema.ConfigErrors, ValueError, AttributeError, KeyError, TypeError) as e:
                print(f"skipped {f}: {str(e)[:100]}", file=sys.stderr)
    return found


def check(c, have):
    """Everything the form shows for configuration c (a dictionary as typed, not normalized)."""
    r = dict(ok=False, problems=[], warnings=[], toml=to_toml(c) if isinstance(c, dict) else "")
    try:
        n, r["warnings"] = schema.normalize(c)
    except schema.ConfigErrors as e:
        return dict(r, problems=e.problems)
    e = estimate.estimate(n)
    r.update(ok=True, fit=estimate.fit(n, e), percent=dict(zip(e["names"], [round(p, 1) for p in e["percent"]])),
             rows=[[a, k, [round(k * x, 1) for x in v]] for a, k, v in e["rows"]], risks=e["risks"])
    m = sorted(((missing(n, h), name) for name, h in have.items()), key=lambda x: (len(x[0]), x[1]))
    r["images"] = [dict(name=name, missing=x) for x, name in m[:3]]
    return r


class Handler(BaseHTTPRequestHandler):
    have = {}

    def send(self, body, kind="application/json", code=200):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/":
            return self.send(open(os.path.join(HERE, "index.html"), "rb").read(), "text/html; charset=utf-8")
        if self.path == "/api/start":
            s = {os.path.basename(f)[:-5]: schema.load(f) for f in sorted(glob.glob(os.path.join(Q2, "setups", "*.toml")))}
            s["x16 (one tone on every DAC)"] = schema.load(os.path.join(Q2, "configs", "x16-slim-bfg1.toml"))
            docs = {k: dict(doc=v["doc"], choices=v.get("choices"), default=v.get("default")) for k, v in schema.SCHEMA.items() if "doc" in v}
            return self.send(dict(setups=s, docs=docs))
        self.send(dict(error="not found"), code=404)

    def do_POST(self):
        if self.path != "/api/check":
            return self.send(dict(error="not found"), code=404)
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1 << 20:
            return self.send(dict(error="too large"), code=413)
        try:
            c = json.loads(self.rfile.read(n))
            self.send(check(c, self.have))
        except Exception as e:                      # a half-typed value: say so, keep serving
            self.send(dict(ok=False, problems=[f"cannot check this: {type(e).__name__}: {e}"], warnings=[], toml=""))

    def log_message(self, *a):
        pass


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8216)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--images", nargs="*", default=[])
    a = p.parse_args(argv)
    Handler.have = images(a.images)
    print(f"http://{a.host}:{a.port}  ({len(Handler.have)} finished images)", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
