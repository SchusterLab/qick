"""Host side of sequence streaming (images with [player] stream = true; slab/notes/qick2-stream-rtl.md).

    st = Streams(q2)                          # q2: Qick2Core of a loaded image
    data = stream.segment(...) + ...          # segments (stream.py)
    st.put('drive', 0, data)                  # into the PL memory, and stream 0 of that tone
    q2.load_tables('drive', tables, stream=[1], opens={0: 0})    # block 0 opens stream 0, block 1 plays it

A stream may be rewritten while another one plays, not while it is open itself. Writes go through the
PS's second port (128 bits); the time they take from the fabric's reader is in slab/notes/qick2-ddr-bench.md.
"""
import time

import numpy as np

from . import stream as S

REGS = dict(ID=0x00, INFO=0x04, STATUS=0x08, READY=0x0C, BASE=0x10, LEN=0x14, ADDR=0x18, BURSTS=0x1C)
ID = 0x51325354
KB = 1024


class DevMem:
    """The PL memory through the PS port (pynq.MMIO windows). 64-byte aligned pieces only: other sizes can
    turn into unaligned accesses, which device memory refuses."""

    def __init__(self, base, size):
        self.base, self.size = base, size

    def _window(self, off, n):
        if off % 64 or n % 64 or off + n > self.size:
            raise ValueError("offset and length must be multiples of 64 inside the memory")
        from pynq import MMIO
        return MMIO(self.base + off, n).array

    def write(self, off, data):
        self._window(off, len(data))[:] = np.frombuffer(data, dtype="<u4")

    def read(self, off, n):
        return np.array(self._window(off, n), dtype="<u4").tobytes()


class FakeMem:
    """A stand-in for dry runs."""

    def __init__(self):
        self.b = {}

    def write(self, off, data):
        for i in range(0, len(data), 64):
            self.b[off + i] = bytes(data[i:i + 64])

    def read(self, off, n):
        return b"".join(self.b.get(off + i, bytes(64)) for i in range(0, n, 64))


class Streams:
    """Stream memory, addresses and state of one image."""

    def __init__(self, q2, mem=None, start_kb=0):
        d = q2.desc.get("stream")
        if not d:
            raise RuntimeError("this image has no sequence streaming ([player] stream)")
        self.q2, self.d, self.r = q2, d, q2.regions["stream"]
        self.mem = mem if mem is not None else DevMem(d["mem"], d["mem_bytes"])
        self.next, self.table = start_kb, {}
        if self.r.read(REGS["ID"]) != ID:
            raise RuntimeError("no stream block at region 3")

    def wait_memory(self, timeout=2.0):
        """Until the DDR4 controller has calibrated (it does so once, after the image is loaded)."""
        t0 = time.time()
        while not self.r.read(REGS["STATUS"]) & 1:
            if time.time() - t0 > timeout:
                raise RuntimeError("the PL DDR4 has not calibrated")
            time.sleep(0.01)

    def set_entry(self, tone, idx, base_kb, nbytes, timeout=0.1):
        """Stream ``idx`` (0..15) of ``tone``: ``nbytes`` at ``base_kb`` KB."""
        if not 0 <= idx < 16 or nbytes % 8 or not 0 <= base_kb < 1 << 22:
            raise ValueError("stream index 0..15, whole 8-byte words, address below 4 GB")
        k = self.q2.tone(tone)["index"]
        self._idle(timeout)
        self.r.write(REGS["BASE"], base_kb)
        self.r.write(REGS["LEN"], nbytes // 8)
        self.r.write(REGS["ADDR"], k << 4 | idx)
        self._idle(timeout)
        self.table[(k, idx)] = (base_kb, nbytes)

    def _idle(self, timeout):
        t0 = time.time()
        while self.r.read(REGS["STATUS"]) & 2:
            if time.time() - t0 > timeout:
                raise RuntimeError("the stream table does not take writes (no memory clock?)")

    def put(self, tone, idx, data, base_kb=None, verify=True):
        """Write a stream (whole segments: S.check_segments) behind the last one (or at base_kb) and enter it.
        Returns its address (KB)."""
        S.check_segments(data)
        if base_kb is None:
            base_kb = self.next
            self.next += -(-len(data) // KB)
        pad = bytes(data) + bytes(-len(data) % 64)
        if base_kb * KB + len(pad) > self.d["mem_bytes"]:
            raise ValueError("the stream does not fit the memory")
        self.mem.write(base_kb * KB, pad)
        if verify and self.mem.read(base_kb * KB, len(pad)) != pad:
            raise RuntimeError("the stream reads back differently")
        self.set_entry(tone, idx, base_kb, len(data))
        return base_kb

    def ready(self, tone):
        """Can the tone's open stream be started without an underrun?"""
        return bool(self.r.read(REGS["READY"]) >> self.q2.tone(tone)["index"] & 1)

    def status(self):
        s = self.r.read(REGS["STATUS"])
        return dict(calibrated=bool(s & 1), busy=bool(s & 2), read_error=bool(s & 4), bad_header=bool(s & 8),
                    ready=self.r.read(REGS["READY"]), bursts=self.r.read(REGS["BURSTS"]))
