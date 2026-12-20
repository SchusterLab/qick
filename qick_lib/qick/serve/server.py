"""qick-serve board server (slab/notes/board-server-protocol.md). Run on the board as root:

    python3 -m qick.serve.server --config /etc/qick-serve/config.json

Standard library and numpy only, plus the QICK library for the drivers. Version 0 has: token
authentication, the proxy (`call`, `getattr`, allow-listed), the configuration cache, firmware
switching through the image registry, registered script jobs, reservations, status and the
load log. The tProc job queue with pushed result chunks comes next."""
import argparse
import hmac
import json
import logging
import os
import socketserver
import subprocess
import sys
import threading
import time
import traceback

from . import proto, images

log = logging.getLogger("qick-serve")
ROLES = ("read", "run", "admin")
RANK = {r: i for i, r in enumerate(ROLES)}
SERVER_VERSION = "0.1"


def load_tokens(path):
    """Token file (root-only, mode 600): one line per token, 'token role label'. Returns
    {token_id: (token, role, label)}; the id (proto.token_id) is what a client names."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tok, role, *label = line.split()
        if role not in ROLES:
            raise ValueError("token file: role %r is not one of %s" % (role, ROLES))
        out[proto.token_id(tok)] = (tok, role, " ".join(label))
    return out


def default_driver(kind, m, reg):
    """The board object for a loaded image (real hardware). Tests pass their own factory."""
    bit = reg.path(m, "bit")
    if kind == "tproc":
        from qick import QickSoc
        return QickSoc(bitfile=bit)
    if kind == "qick2":
        from qick.qick2.top import Qick2Soc
        return Qick2Soc(bit, description=reg.path(m, "desc"))
    from pynq import Overlay                 # riscq / other: program the fabric; its scripts do the rest
    return Overlay(bit)


def default_read_avtt():
    try:
        from qick.board_utils import read_dac_avtt
        return round(float(read_dac_avtt()), 3)
    except Exception:
        return None


class Board:
    """The loaded image, its driver and caches; one lock serialises everything that touches it."""

    def __init__(self, cfg, driver=default_driver, read_avtt=default_read_avtt):
        self.cfg = cfg
        self.reg = images.Registry(cfg["images"])
        self.allow = json.load(open(cfg.get("allow", os.path.join(os.path.dirname(__file__), "allow.json"))))
        self.limits = json.load(open(cfg["limits"])) if cfg.get("limits") and os.path.exists(cfg["limits"]) else {}
        self.driver, self.read_avtt = driver, read_avtt
        self.lock = threading.RLock()
        self.soc = None
        self.image = None             # manifest of the loaded image
        self.previous = None
        self.cfg_cache = None         # (soccfg, hash)
        self.reserved_by = None       # connection id holding the board
        self.load_log = []
        self.calls = {"read": 0, "change": 0}
        self.t0 = time.monotonic()
        self.clients = {}             # id -> handler
        self.on_event = None

    # ---- firmware -----------------------------------------------------------------------------
    def load(self, name, who, force=False, allow_avtt=False, conn=None):
        with self.lock:
            if name == "@previous":
                if not self.previous:
                    raise images.ImageError("no previous image")
                name = self.previous
            if name == "@default":
                name = self.cfg.get("default_image")
            if self.reserved_by not in (None, conn) and not force:
                raise PermissionError("the board is reserved by %s" % self.client_label(self.reserved_by))
            m = self.reg.manifest(name)
            probs = self.reg.verify(m)
            if probs:
                raise images.ImageError("image %s: %s" % (name, "; ".join(probs)))
            need, now = images.avtt_needed(self.reg.path(m, "hwh")), self.read_avtt()
            pin = self.limits.get("dac_avtt_V")
            entry = {"t": time.time(), "who": who, "from": self.image["name"] if self.image else None, "to": name,
                     "avtt_before": now, "avtt_needed": need, "forced": bool(force)}
            if pin is not None and abs(need - pin) > 0.1:
                entry["outcome"] = "refused: this board pins DAC_AVTT at %.1f V, the image needs %.1f V" % (pin, need)
                self.load_log.append(entry)
                raise images.ImageError(entry["outcome"][9:])
            if now is not None and abs(now - need) > 0.1 and not allow_avtt:
                entry["outcome"] = "refused: DAC_AVTT %.3f V, the image needs %.1f V (allow_avtt not given)" % (now, need)
                self.load_log.append(entry)
                raise images.ImageError(entry["outcome"][9:])
            self.idle()
            self.hook("pre_load", name)
            try:
                soc = self.driver(m["kind"], m, self.reg)
            except Exception as e:
                entry["outcome"] = "failed: %s: %s" % (type(e).__name__, e)
                self.load_log.append(entry)
                self.soc, self.image, self.cfg_cache = None, None, None
                raise
            if self.image:
                self.previous = self.image["name"]
            self.soc, self.image, self.cfg_cache = soc, m, None
            self.hook("post_load", name)
            entry["avtt_after"] = self.read_avtt()
            entry["outcome"] = "loaded"
            self.load_log.append(entry)
            ident = self.identity()
        if self.on_event:
            self.on_event({"type": "event", "kind": "image_changed", "image": ident})
        return ident

    def hook(self, which, name):
        p = self.cfg.get("hooks", {}).get(which)
        if p:
            r = subprocess.run([p, name], capture_output=True, text=True, timeout=120)
            if r.returncode:
                raise RuntimeError("%s hook %s failed (%d): %s" % (which, p, r.returncode, r.stderr[-500:]))

    def idle(self):
        """Outputs idle before anything that changes the image: tProc stopped, generators reset."""
        s = self.soc
        if s is None:
            return
        for meth in ("stop_tproc", "reset_gens"):
            f = getattr(s, meth, None)
            if callable(f):
                try:
                    f()
                except Exception:
                    log.exception("idle: %s", meth)
        q2 = getattr(s, "q2", None)
        if q2 is not None:
            for t in getattr(s, "q2desc", {}).get("tones", []):
                try:
                    q2.player(t["index"]).hold(True)
                except Exception:
                    pass

    def identity(self):
        if not self.image:
            return None
        c, h = self.config()
        return {"name": self.image["name"], "kind": self.image["kind"], "sha256": self.image.get("sha256", {}),
                "cfg_hash": h}

    def config(self):
        """(soccfg as plain data, its hash), computed once per loaded image."""
        if self.cfg_cache is None:
            s = self.soc
            if s is None:
                c = None
            elif hasattr(s, "get_cfg"):
                c = s.get_cfg()
            elif hasattr(s, "q2desc"):
                c = s.q2desc
            else:
                c = {}
            self.cfg_cache = (c, proto.content_hash(c))
        return self.cfg_cache

    # ---- proxy --------------------------------------------------------------------------------
    def resolve(self, target):
        if target != "soc" and not target.startswith("soc."):
            raise PermissionError("target %r: only 'soc' and its attributes" % target)
        if target not in self.allow:
            raise PermissionError("target %r is not on the allow-list" % target)
        obj = self.soc
        if obj is None:
            raise RuntimeError("no image loaded")
        for part in target.split(".")[1:]:
            obj = getattr(obj, part)
        return obj, self.allow[target]

    def call(self, target, method, args, kwargs, conn):
        with self.lock:
            obj, allowed = self.resolve(target)
            if method in allowed.get("read", ()):
                kind = "read"
            elif method in allowed.get("change", ()):
                kind = "change"
                if self.reserved_by not in (None, conn):
                    raise PermissionError("%s is a changing call and the board is reserved by %s"
                                          % (method, self.client_label(self.reserved_by)))
            else:
                raise PermissionError("%s.%s is not on the allow-list" % (target, method))
            self.calls[kind] += 1
            return getattr(obj, method)(*args, **kwargs)

    def getattr_(self, target, name):
        with self.lock:
            obj, allowed = self.resolve(target)
            if name not in allowed.get("attrs", ()):
                raise PermissionError("attribute %s.%s is not on the allow-list" % (target, name))
            return getattr(obj, name)

    # ---- scripts ------------------------------------------------------------------------------
    def run_script(self, name, args, timeout, conn, workdir):
        with self.lock:
            if self.reserved_by not in (None, conn):
                raise PermissionError("the board is reserved by %s" % self.client_label(self.reserved_by))
            if not self.image:
                raise RuntimeError("no image loaded")
            scripts = self.image.get("scripts", {})
            if name not in scripts:
                raise PermissionError("script %r is not registered by image %s" % (name, self.image["name"]))
            path = os.path.normpath(os.path.join(self.image["dir"], scripts[name]))
            if not path.startswith(os.path.normpath(self.image["dir"]) + os.sep):
                raise PermissionError("script %r is outside the image directory" % name)
            if not all(isinstance(a, (str, int, float)) for a in args):
                raise ValueError("script arguments must be strings or numbers")
            os.makedirs(workdir, exist_ok=True)
            argv = [sys.executable, path, "--image", self.image["dir"], "--out", workdir] + [str(a) for a in args]
            t0 = time.monotonic()
            env = dict(os.environ, QICK_SERVE_IMAGE=self.image["name"])
            r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=os.path.dirname(path), env=env)
            results = {}
            for f in sorted(os.listdir(workdir)):
                if f.endswith(".json"):
                    try:
                        results[f] = json.load(open(os.path.join(workdir, f)))
                    except ValueError:
                        results[f] = None
            return {"returncode": r.returncode, "stdout": r.stdout[-20000:], "stderr": r.stderr[-20000:],
                    "seconds": round(time.monotonic() - t0, 3), "results": results}

    def client_label(self, cid):
        h = self.clients.get(cid)
        return "%s (%s)" % (h.label, h.role) if h else "a client that left"

    def status(self):
        with self.lock:
            return {"server": SERVER_VERSION, "uptime_s": round(time.monotonic() - self.t0, 1),
                    "image": self.identity(), "previous": self.previous,
                    "reserved_by": self.client_label(self.reserved_by) if self.reserved_by is not None else None,
                    "clients": [{"id": c, "label": h.label, "role": h.role} for c, h in self.clients.items()],
                    "calls": dict(self.calls), "load_log": self.load_log[-20:], "dac_avtt_V": self.read_avtt()}


class Handler(socketserver.BaseRequestHandler):
    """One client connection: hello / challenge / auth, then requests until bye."""
    _ids = [0]

    def setup(self):
        self.board = self.server.board
        self.send_lock = threading.Lock()
        self.role, self.label = None, "?"
        Handler._ids[0] += 1
        self.cid = Handler._ids[0]

    def send(self, msg):
        with self.send_lock:
            proto.send(self.request, msg)

    def handle(self):
        try:
            self.handshake()
        except Exception as e:
            try:
                self.send({"type": "error", "reason": str(e)})
            except Exception:
                pass
            return
        self.board.clients[self.cid] = self
        try:
            while True:
                try:
                    msg = proto.recv(self.request)
                except (ConnectionError, OSError):
                    return
                if msg.get("type") == "bye":
                    return
                self.dispatch(msg)
        finally:
            self.board.clients.pop(self.cid, None)
            with self.board.lock:
                if self.board.reserved_by == self.cid:
                    self.board.reserved_by = None

    def handshake(self):
        hello = proto.recv(self.request)
        if hello.get("type") != "hello":
            raise proto.ProtocolError("expected hello")
        if int(hello.get("protocol", 0)) != proto.PROTOCOL:
            raise proto.ProtocolError("protocol %r not supported (server speaks %d)" % (hello.get("protocol"), proto.PROTOCOL))
        n = proto.nonce()
        self.send({"type": "challenge", "nonce": n})
        a = proto.recv(self.request)
        ent = self.server.tokens.get(a.get("token_id")) if a.get("type") == "auth" else None
        if ent is not None:
            tok, role, label = ent
            # the client proves it holds the token (HMAC of this connection's nonce); the token never crosses the wire
            if hmac.compare_digest(str(a.get("mac", "")), proto.auth_mac(tok, n)):
                want = hello.get("role", role)
                if want not in ROLES or RANK[want] > RANK[role]:
                    raise PermissionError("role %r not granted (token allows %s)" % (want, role))
                self.role, self.label = want, "%s / %s" % (label, hello.get("label", "?"))
                c, ch = self.board.config()
                self.send({"type": "welcome", "protocol": proto.PROTOCOL, "server": SERVER_VERSION,
                           "python": sys.version.split()[0], "image": self.board.identity(), "cfg_hash": ch,
                           "role": self.role, "time": time.time(), "monotonic": time.monotonic()})
                return
        time.sleep(0.5)
        raise PermissionError("authentication failed")

    def need(self, role):
        if RANK[self.role] < RANK[role]:
            raise PermissionError("needs role %s (this connection has %s)" % (role, self.role))

    def dispatch(self, msg):
        t, mid = msg.get("type"), msg.get("id")
        try:
            b = self.board
            if t == "get_config":
                c, h = b.config()
                out = {"type": "config", "cfg": c if msg.get("have") != h else None, "cfg_hash": h}
            elif t == "call":
                self.need("run")
                out = {"type": "result", "value": b.call(msg["target"], msg["method"], msg.get("args", []),
                                                         msg.get("kwargs", {}), self.cid)}
            elif t == "getattr":
                out = {"type": "result", "value": b.getattr_(msg["target"], msg["name"])}
            elif t == "list_images":
                out = {"type": "images", "images": [b.reg.summary(n) for n in b.reg.names()],
                       "loaded": b.image["name"] if b.image else None}
            elif t == "load_image":
                self.need(b.limits.get("load_role", "admin"))
                out = {"type": "loaded", "image": b.load(msg["name"], self.label, msg.get("force", False),
                                                         msg.get("allow_avtt", False), self.cid)}
            elif t == "reserve":
                self.need("run")
                with b.lock:
                    if b.reserved_by not in (None, self.cid):
                        raise PermissionError("reserved by %s" % b.client_label(b.reserved_by))
                    b.reserved_by = self.cid
                out = {"type": "reserved"}
            elif t == "release":
                with b.lock:
                    if b.reserved_by == self.cid:
                        b.reserved_by = None
                out = {"type": "released"}
            elif t == "submit" and msg.get("kind") == "script":
                self.need("run")
                wd = os.path.join(b.cfg.get("work", "/tmp/qick-serve"), "job-%d-%d" % (self.cid, int(time.time() * 1000)))
                out = {"type": "done", "outcome": "complete",
                       "result": b.run_script(msg["script"], msg.get("args", []), msg.get("timeout", 3600), self.cid, wd)}
            elif t == "status":
                out = {"type": "status", **b.status()}
            else:
                out = {"type": "error", "reason": "unknown message type %r" % t}
        except Exception as e:
            out = {"type": "error", "reason": "%s: %s" % (type(e).__name__, e),
                   "traceback": traceback.format_exc()[-4000:]}
        if mid is not None:
            out["id"] = mid
        try:
            self.send(out)
        except proto.ProtocolError as e:
            self.send({"type": "error", "id": mid, "reason": "reply not sendable: %s" % e})


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, cfg, board=None):
        self.cfg = cfg
        self.board = board or Board(cfg)
        self.tokens = load_tokens(cfg.get("tokens"))
        self.board.on_event = self.broadcast
        super().__init__((cfg.get("host", "0.0.0.0"), int(cfg.get("port", 8765))), Handler)

    def broadcast(self, msg):
        for h in list(self.board.clients.values()):
            try:
                h.send(msg)
            except Exception:
                pass


def main(argv=None):
    p = argparse.ArgumentParser(description="qick-serve board server")
    p.add_argument("--config", default="/etc/qick-serve/config.json")
    a = p.parse_args(argv)
    cfg = json.load(open(a.config))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    srv = Server(cfg)
    if cfg.get("default_image"):
        try:
            srv.board.load(cfg["default_image"], "server start", allow_avtt=cfg.get("allow_avtt_at_start", False))
        except Exception:
            log.exception("default image %s did not load", cfg["default_image"])
    log.info("qick-serve %s on port %s", SERVER_VERSION, srv.server_address[1])
    srv.serve_forever()


if __name__ == "__main__":
    main()
