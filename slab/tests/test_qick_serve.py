"""qick-serve (qick_lib/qick/serve) against a fake board: framing, authentication and roles,
the allow-listed proxy, the configuration cache, firmware switching, reservations, script jobs."""
import hashlib
import json
import os
import sys
import threading
import time

import numpy as np
import pytest

from qick.serve import proto, server, client


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def make_image(root, name, kind="tproc", vop="0", scripts=None):
    d = root / name
    d.mkdir(parents=True)
    (d / "x.bit").write_bytes(os.urandom(64))
    (d / "x.hwh").write_text('<P NAME="C_DAC_VOP_Mode" VALUE="%s"/><P NAME="C_DAC_Output_Current" VALUE="0"/>' % vop)
    files = {"bit": "x.bit", "hwh": "x.hwh"}
    for k, (rel, text) in (scripts or {}).items():
        (d / rel).write_text(text)
        files["script_" + k] = rel
    m = {"kind": kind, "files": files, "sha256": {k: sha(d / f) for k, f in files.items()},
         "scripts": {k: rel for k, (rel, _) in (scripts or {}).items()}}
    (d / "image.json").write_text(json.dumps(m))
    return d


class FakeSoc:
    def __init__(self, name):
        self.name, self.nyq, self.stopped = name, {}, 0

    def get_cfg(self):
        return {"board": "ZCU216", "image": self.name, "gens": [{"fs": 9830.4}]}

    def set_nyquist(self, ch, z):
        self.nyq[ch] = z

    def get_nyquist(self, ch):
        return self.nyq.get(ch)

    def get_decimated(self, ch, length=8):
        return np.arange(length * 2, dtype=np.int32).reshape(length, 2)

    def stop_tproc(self):
        self.stopped += 1

    def secret(self):
        return "should not be reachable"


SCRIPT = """import argparse, json, os
p = argparse.ArgumentParser(); p.add_argument('--image'); p.add_argument('--out'); p.add_argument('--freq', type=float)
a = p.parse_args()
json.dump({'freq': a.freq, 'image': os.environ['QICK_SERVE_IMAGE']}, open(os.path.join(a.out, 'r.json'), 'w'))
print('ran')
"""


@pytest.fixture
def srv(tmp_path):
    reg = tmp_path / "images"
    make_image(reg, "stock")
    make_image(reg, "lab", scripts={"hello": ("hello.py", SCRIPT)})
    make_image(reg, "vop", vop="1")
    (tmp_path / "tokens").write_text("tok-admin admin dave\ntok-run run engine\ntok-read read viewer\n")
    avtt = {"v": 2.475}
    cfg = {"images": str(reg), "tokens": str(tmp_path / "tokens"), "port": 0, "host": "127.0.0.1",
           "work": str(tmp_path / "work"), "default_image": "stock"}
    board = server.Board(cfg, driver=lambda kind, m, reg: FakeSoc(m["name"]), read_avtt=lambda: avtt["v"])
    s = server.Server(cfg, board)
    board.load("stock", "test")
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    s.avtt = avtt
    yield s
    s.shutdown()
    s.server_close()


def connect(s, token="tok-run", role="run", label="t"):
    return client.Client("127.0.0.1", s.server_address[1], token=token, role=role, label=label)


def test_framing_roundtrip_and_refusals():
    a = np.arange(12, dtype=np.complex64).reshape(3, 4)
    msg = {"type": "x", "a": a, "t": (1, 2.5, "s"), "n": {"b": b"\x00\x01", "k": None}, "g": np.int64(7)}
    import socket
    x, y = socket.socketpair()
    proto.send(x, msg)
    got = proto.recv(y)
    assert np.array_equal(got["a"], a) and got["a"].dtype == np.complex64
    assert got["t"] == [1, 2.5, "s"] and got["n"]["b"] == b"\x00\x01" and got["g"] == 7
    with pytest.raises(proto.ProtocolError):
        proto.encode({"type": "x", "o": object()})


def test_auth_and_roles(srv):
    c = connect(srv)
    assert c.welcome["role"] == "run" and c.welcome["image"]["name"] == "stock"
    with pytest.raises(client.ServerError, match="authentication failed"):
        connect(srv, token="wrong")
    with pytest.raises(client.ServerError, match="not granted"):
        connect(srv, token="tok-run", role="admin")
    r = connect(srv, token="tok-read", role="read")
    with pytest.raises(client.ServerError, match="needs role run"):
        r.soc().set_nyquist(0, 2)
    assert r.config()["image"] == "stock"


def test_proxy_allow_list_and_arrays(srv):
    c = connect(srv)
    soc = c.soc()
    soc.set_nyquist(0, 2)
    assert soc.get_nyquist(0) == 2
    d = soc.get_decimated(0, length=4)
    assert isinstance(d, np.ndarray) and d.shape == (4, 2)
    with pytest.raises(client.ServerError, match="not on the allow-list"):
        soc.secret()
    with pytest.raises(client.ServerError, match="only 'soc'"):
        c.call("os", "system", "true")
    assert soc["board"] == "ZCU216"


def test_config_cache(srv):
    c = connect(srv)
    first = c.config()
    h = c._cfg[1]
    r = c.request({"type": "get_config", "have": h})
    assert r["cfg"] is None and r["cfg_hash"] == h        # not resent while unchanged
    assert c.config() == first


def test_load_image_events_previous_and_avtt(srv):
    a, b = connect(srv, "tok-admin", "admin", "a"), connect(srv, label="b")
    with pytest.raises(client.ServerError, match="needs role admin"):
        b.load_image("lab")
    ident = a.load_image("lab")
    assert ident["name"] == "lab" and a.config()["image"] == "lab"
    b.status()                                            # b receives the event before its reply
    assert any(e.get("kind") == "image_changed" and e["image"]["name"] == "lab" for e in b.events)
    assert b.config()["image"] == "lab"                   # its cache was dropped by the event
    with pytest.raises(client.ServerError, match="DAC_AVTT"):
        a.load_image("vop")                               # needs 3.0 V, rail at 2.475
    assert a.load_image("@previous")["name"] == "stock"
    log = a.status()["load_log"]
    assert [e["outcome"][:7] for e in log][-3:] == ["loaded", "refused", "loaded"]
    # a tampered file is refused before anything is loaded
    p = os.path.join(srv.board.reg.root, "lab", "x.bit")
    open(p, "ab").write(b"x")
    with pytest.raises(client.ServerError, match="does not match its sha256"):
        a.load_image("lab")
    assert a.status()["image"]["name"] == "stock"


def test_avtt_pin(srv):
    srv.board.limits["dac_avtt_V"] = 2.5
    a = connect(srv, "tok-admin", "admin")
    with pytest.raises(client.ServerError, match="pins DAC_AVTT"):
        a.load_image("vop", allow_avtt=True)


def test_reservation(srv):
    a, b = connect(srv, label="a"), connect(srv, label="b")
    a.reserve()
    with pytest.raises(client.ServerError, match="reserved by"):
        b.soc().set_nyquist(1, 1)
    assert b.soc().get_nyquist(0) is None                 # reads still work
    a.close()
    time.sleep(0.2)
    b.soc().set_nyquist(1, 1)                             # released when a left


def test_script_job(srv):
    a = connect(srv, "tok-admin", "admin")
    a.load_image("lab")
    r = a.run_script("hello", ["--freq", 805.74])
    assert r["returncode"] == 0 and r["results"]["r.json"] == {"freq": 805.74, "image": "lab"}
    with pytest.raises(client.ServerError, match="not registered"):
        a.run_script("../../bin/sh")
