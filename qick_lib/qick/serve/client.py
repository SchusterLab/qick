"""qick-serve client. Plain data in and out; no pickle, no name server.

    from qick.serve.client import Client
    c = Client("board-host", token=open(TOKEN_FILE).read().strip(), label="engine bfg1", role="run")
    soc = c.soc()                    # RemoteSoc: soc.set_nyquist(0, 2) is a `call`
    cfg = c.config()                 # cached; refetched only when the image changes
    c.load_image("g1-bfg1")          # admin (or run, where the board allows it)
"""
import itertools
import socket
import threading

from . import proto


class ServerError(Exception):
    def __init__(self, reason, tb=None):
        super().__init__(reason)
        self.remote_traceback = tb


class Client:
    def __init__(self, host, port=8765, token=None, label="client", role="run", timeout=None):
        self.sock = socket.create_connection((host, port), timeout=30)
        self.sock.settimeout(timeout)
        self.ids = itertools.count(1)
        self.lock = threading.Lock()
        self.events = []
        self._cfg = None
        proto.send(self.sock, {"type": "hello", "protocol": proto.PROTOCOL, "label": label, "role": role})
        ch = proto.recv(self.sock)
        if ch.get("type") != "challenge":
            raise ServerError(ch.get("reason", "no challenge"))
        proto.send(self.sock, {"type": "auth", "token_id": proto.token_id(token),
                               "mac": proto.auth_mac(token, ch["nonce"])})
        w = proto.recv(self.sock)
        if w.get("type") != "welcome":
            raise ServerError(w.get("reason", "not welcomed"))
        self.welcome = w

    def request(self, msg):
        with self.lock:
            mid = next(self.ids)
            proto.send(self.sock, dict(msg, id=mid))
            while True:
                r = proto.recv(self.sock)
                if r.get("id") == mid:
                    break
                self._event(r)
        if r.get("type") == "error":
            raise ServerError(r.get("reason"), r.get("traceback"))
        return r

    def _event(self, r):
        self.events.append(r)
        if r.get("kind") == "image_changed":
            self._cfg = None

    # ---- requests -----------------------------------------------------------------------------
    def config(self):
        """The loaded image's configuration (soccfg); cached until the image changes."""
        have = self._cfg[1] if self._cfg else None
        r = self.request({"type": "get_config", "have": have})
        if r["cfg"] is not None or have != r["cfg_hash"]:
            self._cfg = (r["cfg"], r["cfg_hash"])
        return self._cfg[0]

    def call(self, target, method, *args, **kwargs):
        return self.request({"type": "call", "target": target, "method": method, "args": list(args),
                             "kwargs": kwargs})["value"]

    def getattr(self, target, name):
        return self.request({"type": "getattr", "target": target, "name": name})["value"]

    def list_images(self):
        return self.request({"type": "list_images"})

    def load_image(self, name, force=False, allow_avtt=False):
        r = self.request({"type": "load_image", "name": name, "force": force, "allow_avtt": allow_avtt})
        self._cfg = None
        return r["image"]

    def reserve(self):
        return self.request({"type": "reserve"})

    def release(self):
        return self.request({"type": "release"})

    def run_script(self, script, args=(), timeout=3600):
        return self.request({"type": "submit", "kind": "script", "script": script, "args": list(args),
                             "timeout": timeout})["result"]

    def status(self):
        return self.request({"type": "status"})

    def soc(self, target="soc"):
        return RemoteSoc(self, target)

    def close(self):
        try:
            proto.send(self.sock, {"type": "bye"})
        except Exception:
            pass
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class RemoteSoc:
    """Attribute access becomes a `call` on the board: soc.set_nyquist(0, 2). Only allow-listed
    methods work; the server refuses the rest with a reason."""

    def __init__(self, client, target):
        object.__setattr__(self, "_c", client)
        object.__setattr__(self, "_t", target)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        c, t = self._c, self._t

        def method(*args, **kwargs):
            return c.call(t, name, *args, **kwargs)
        method.__name__ = name
        return method

    def get_cfg(self):
        return self._c.config()

    def __getitem__(self, key):
        return self._c.config()[key]

    def __repr__(self):
        return "<RemoteSoc %s on %s>" % (self._t, (self._c.welcome.get("image") or {}).get("name"))
