"""qick-serve wire format (slab/notes/board-server-protocol.md, "Framing").

A frame is: 4-byte header length, 4-byte body length (little-endian), a UTF-8 JSON header, and a
body of raw bytes. numpy arrays anywhere in a message are moved into the body and replaced in the
header by {"__array__": i}; the header's "arrays" list describes each (dtype, shape, offset,
nbytes). Tuples travel as lists. No pickle: anything else that is not plain data is refused.
Standard library and numpy only (board side: Python 3.8)."""
import hashlib
import hmac
import json
import os
import struct

import numpy as np

PROTOCOL = 1
MAX_HEADER = 1 << 20
MAX_BODY = 64 << 20
_HDR = struct.Struct("<II")


class ProtocolError(Exception):
    pass


def _pack(obj, arrays):
    if isinstance(obj, np.ndarray):
        arrays.append(np.ascontiguousarray(obj))
        return {"__array__": len(arrays) - 1}
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str):
                if isinstance(k, (int, float, bool)) or k is None:
                    k = json.dumps(k)
                else:
                    raise ProtocolError("dict key of type %s is not plain data" % type(k).__name__)
            out[k] = _pack(v, arrays)
        return out
    if isinstance(obj, (list, tuple)):
        return [_pack(v, arrays) for v in obj]
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, bytes):
        arrays.append(np.frombuffer(obj, dtype=np.uint8))
        return {"__bytes__": len(arrays) - 1}
    raise ProtocolError("a %s is not plain data (JSON types, numpy arrays, bytes)" % type(obj).__name__)


def _unpack(obj, arrays):
    if isinstance(obj, dict):
        if len(obj) == 1 and "__array__" in obj:
            return arrays[obj["__array__"]]
        if len(obj) == 1 and "__bytes__" in obj:
            return arrays[obj["__bytes__"]].tobytes()
        return {k: _unpack(v, arrays) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_unpack(v, arrays) for v in obj]
    return obj


def encode(msg):
    """bytes of one frame for the message dict `msg` (must have "type")."""
    arrays = []
    head = _pack(msg, arrays)
    desc, off, parts = [], 0, []
    for a in arrays:
        b = a.tobytes()
        desc.append({"dtype": a.dtype.str, "shape": list(a.shape), "offset": off, "nbytes": len(b)})
        parts.append(b)
        off += len(b)
    if desc:
        head = dict(head, arrays=desc)
    h = json.dumps(head, separators=(",", ":"), allow_nan=True).encode()
    body = b"".join(parts)
    if len(h) > MAX_HEADER or len(body) > MAX_BODY:
        raise ProtocolError("frame too large (header %d, body %d bytes)" % (len(h), len(body)))
    return _HDR.pack(len(h), len(body)) + h + body


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(n - len(buf), 1 << 20))
        if not chunk:
            raise ConnectionError("connection closed")
        buf += chunk
    return bytes(buf)


def recv(sock):
    """The next message dict from a socket."""
    nh, nb = _HDR.unpack(_recv_exact(sock, _HDR.size))
    if nh > MAX_HEADER or nb > MAX_BODY:
        raise ProtocolError("frame too large (header %d, body %d bytes)" % (nh, nb))
    head = json.loads(_recv_exact(sock, nh).decode())
    body = _recv_exact(sock, nb) if nb else b""
    arrays = []
    for d in head.pop("arrays", []):
        a = np.frombuffer(body, dtype=np.dtype(d["dtype"]), count=int(np.prod(d["shape"], dtype=np.int64)),
                          offset=d["offset"]).reshape(d["shape"]).copy()
        arrays.append(a)
    return _unpack(head, arrays)


def send(sock, msg):
    sock.sendall(encode(msg))


def nonce():
    return os.urandom(32).hex()


def auth_mac(token, nonce_hex):
    return hmac.new(token.encode(), bytes.fromhex(nonce_hex), hashlib.sha256).hexdigest()


def token_id(token):
    """The public name of a token: the first 16 hex digits of its sha256."""
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def content_hash(obj):
    """A stable hash of plain data (programs, configurations): sha256 of the frame encoding."""
    return hashlib.sha256(encode({"type": "hash", "v": obj})).hexdigest()
