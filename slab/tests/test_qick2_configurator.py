"""The configurator's server: what the form shows, and that the file it hands out is the configuration that was checked."""
import glob
import json
import os
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

Q2 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "firmware", "qick2")
sys.path[:0] = [Q2, os.path.join(Q2, "configurator"), os.path.join(Q2, "..", "..", "qick_lib")]
import server  # noqa: E402
from q2cfg import gen, schema  # noqa: E402

FILES = sorted(glob.glob(os.path.join(Q2, "setups", "*.toml")) + glob.glob(os.path.join(Q2, "configs", "*.toml")))
norm = lambda c: schema.normalize(c)[0]  # noqa: E731


@pytest.mark.parametrize("f", FILES, ids=os.path.basename)
def test_toml_round_trip(f, tmp_path):
    c = schema.load(f)
    p = tmp_path / "a.toml"
    p.write_text(server.to_toml(c))
    assert norm(schema.load(str(p))) == norm(c)


@pytest.mark.parametrize("f", sorted(glob.glob(os.path.join(Q2, "setups", "*.toml"))), ids=os.path.basename)
def test_setups_generate(f, tmp_path):
    gen.generate(norm(schema.load(f)), str(tmp_path / "o"), uid=1)


def setup(name):
    return schema.load(os.path.join(Q2, "setups", name + ".toml"))


def test_fit_levels():
    lv = {n: server.check(setup(n), {})["fit"]["level"] for n in ("bf1-four-chips", "bf1-four-chips-4", "bf5", "raqm")}
    assert lv == {"bf1-four-chips": "ok", "bf1-four-chips-4": "tight", "bf5": "ok", "raqm": "ok"}


def test_images():
    one, two = norm(setup("bf1-four-chips")), norm(setup("bf1-four-chips-4"))
    assert server.missing(one, two) == [] and server.missing(one, one) == []
    assert "DAC 01: 3 of 4 players" in server.missing(two, one) and "ADC 22: 3 of 4 readouts" in server.missing(two, one)
    x = json.loads(json.dumps(one))
    x["channels"][0]["tones"][0]["envelope_words"] = 4096
    assert server.missing(x, one) == ["DAC 00: envelope memory too small"]


def test_problems_and_server():
    server.Handler.have = {}
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    u = "http://127.0.0.1:%d" % s.server_address[1]
    post = lambda b: json.load(urllib.request.urlopen(urllib.request.Request(u + "/api/check", data=b)))  # noqa: E731
    try:
        assert b"QICK II configurator" in urllib.request.urlopen(u + "/").read()
        c = json.load(urllib.request.urlopen(u + "/api/start"))["setups"]["bf1-four-chips"]
        assert post(json.dumps(c).encode())["ok"]
        c["channels"].append(dict(c["channels"][0], name="again"))
        r = post(json.dumps(c).encode())
        assert not r["ok"] and any("00" in p for p in r["problems"])
        assert not post(b"[1, 2]")["ok"] and not post(b"{")["ok"]
    finally:
        s.shutdown()


def test_one_player_drives_and_reads(tmp_path):
    """The BF1 presets give a qubit one player for its gates and its readout tone. On the generated image, in the emulator: 12 qubits on 4 chips
    each play their own gates (with virtual phase gates in frame 0) and then all readouts start together, without a flag; the readout's phase is
    that of a player that played no gates (frame 1), and it would not be in frame 0."""
    from qick.qick2 import player_drv as drv, top_emu
    desc = gen.generate(norm(setup("bf1-four-chips")), str(tmp_path / "o"), uid=1)["desc"]
    names = [t["name"] for t in desc["tones"]]
    assert len(names) == 12
    T, READ, seen = 4000, 2000, {}
    for frame in (1, 0):
        em = top_emu.Q2Emu(desc)
        for k, n in enumerate(names):
            cfg = em._tone(n).cfg if hasattr(em._tone(n), "cfg") else drv.default_cfg()
            gates = [dict(t=100 * i + 7 * k, freq=0x50000000 + (k << 20), gain=6000, env=0, dur=320, frame=0, inc=0x11111111 * (k + i + 1) % 2 ** 32, when="after")
                     for i in range(k)]                                  # the first player: no gates
            tb = drv.compile_pulses(gates + [dict(t=READ, freq=0x30000000, gain=2000, env=64, dur=4000, frame=frame)], cfg, length=READ + 400)
            em.tables(n, (cfg, tb))
            em.ps_push(1000, k, drv.cmd_start_at(tb[1], T))
        r = em.run_conductor([0x0000006F], until=9000)
        assert not any(any(f.values()) for f in (r.flags[n] for n in names)), r.flags
        assert [len(r.tones[n].pulses) for n in names] == [k + 1 for k in range(12)]
        last = [r.tones[n].pulses[-1] for n in names]
        assert len({e.t + r.tones[n].t0 for e, n in zip(last, names)}) == 1
        seen[frame] = [e.phase for e in last]
    assert len(set(seen[1])) == 1 and len(set(seen[0])) > 6
