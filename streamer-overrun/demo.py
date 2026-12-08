"""DataStreamer misses accumulated-buffer overwrites.

Usage: python demo.py /path/to/qick/checkout

Runs offline. It imports the real qick.streamer.DataStreamer from the checkout and runs its real
worker thread against a stand-in for QickSoc (the only stub): a ring buffer per readout that the
"tProc" fills with entry k at address k mod avg_maxlen (as avg.sv does), a shot counter, and a
DMA (get_accumulated) during which the tProc keeps running. Nothing from pynq is needed.

Case 1: the tProc advances while the transfer is being set up, overwriting the oldest entries of
        the batch before they are read; the next batch is still under the buffer size.
Case 2: the streamed readout has a larger buffer than readout 0 (buffer size is a per-buffer
        build parameter); the streamer computes the read address modulo readout 0's size.
The stand-in tProc runs at a fixed pace: each counter read and each DMA lets it advance a set
number of shots, so the upstream and the fixed streamer see the same physics even though the
fixed one reads the counter once more per batch.
"""
import sys, os

sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
from qick.streamer import DataStreamer
import numpy as np

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)


class FakeSoc:
    """Stand-in for QickSoc: only what DataStreamer touches."""
    def __init__(self, maxlens, rpc, total, per_read, per_dma):
        self.cfg = {'readouts': [{'avg_maxlen': m} for m in maxlens]}
        self.mem = [np.full((m, 2), -1, dtype=np.int64) for m in maxlens]
        self.written = 0          # shots written by the "tProc"
        self.rpc = rpc            # entries per shot, per channel
        self.total = total        # the program stops after this many shots
        self.per_read = per_read  # shots the tProc completes during one counter read
        self.per_dma = list(per_dma)  # shots it completes while each successive DMA is set up (then 0)

    def __getitem__(self, k):
        return self.cfg[k]

    def _run_to(self, shots):
        # the tProc writes entry k of channel ch at address k mod (that channel's buffer size)
        for s in range(self.written, shots):
            for ch, mem in enumerate(self.mem):
                for r in range(self.rpc):
                    k = s*self.rpc + r
                    mem[k % len(mem)] = (k, -k)
        self.written = max(self.written, shots)

    def _advance(self, n):
        self._run_to(min(self.total, self.written + n))

    def start_tproc(self):
        pass

    def start_src(self, src):
        pass

    def get_tproc_counter(self, addr):
        self._advance(self.per_read)
        return self.written

    def get_accumulated(self, ch, address, length):
        # the DMA takes time; the tProc keeps going while it is set up
        self._advance(self.per_dma.pop(0) if self.per_dma else 0)
        mem = self.mem[ch]
        maxlen = len(mem)
        # the real transfer_avg refuses length >= avg_maxlen of the channel it reads
        if length >= maxlen:
            raise RuntimeError("length=%d longer than %d" % (length, maxlen))
        # hardware address bits: the address wraps at this buffer's size
        idx = [(address + i) % maxlen for i in range(length)]
        return mem[idx].copy()


def run(soc, total_shots, ch_list, rpc, stride):
    st = DataStreamer(soc)
    st.stop_flag.clear()
    st.done_flag.clear()
    st.job_queue.put((total_shots, 1, ch_list, [rpc]*len(ch_list), stride))
    st.done_flag.wait(10)
    data, errors = [], []
    while not st.data_queue.empty():
        n, (d, stats) = st.data_queue.get()
        if d is not None:
            data.append(d)
    while not st.error_queue.empty():
        errors.append(st.error_queue.get())
    return data, errors


def check(name, data, errors, ch_index, expected_count):
    if errors:
        print("%s: OK - streamer raised: %s" % (name, str(errors[0]).splitlines()[0]))
        return True
    got = np.concatenate([d[ch_index][:, 0] for d in data])
    bad = np.nonzero(got != np.arange(len(got)))[0]
    if len(bad) == 0 and len(got) == expected_count:
        print("%s: OK - all %d entries correct" % (name, len(got)))
        return True
    print("%s: BUG - no error raised, but %d of %d entries returned are wrong (first wrong: position %d holds entry %d)"
          % (name, len(bad), len(got), bad[0], got[bad[0]]))
    return False


print("--- case 1: buffer overrun during the transfer (one readout, 100-entry buffer)")
# first counter read: 60 shots (>= stride 50), 60 unread < 100, so the pre-transfer check passes.
# While the DMA is set up the tProc completes 99 more (to 159, the end of the program):
# entries 100..158 overwrite addresses 0..58 before they are read.
# Next poll: 159 - 60 = 99 unread < 100, so upstream's check passes again.
soc = FakeSoc(maxlens=[100], rpc=1, total=159, per_read=60, per_dma=[99])
data, errors = run(soc, total_shots=159, ch_list=[0], rpc=1, stride=50)
ok1 = check("case 1", data, errors, 0, 159)

print("--- case 2: streamed readout 1 has a 1024-entry buffer, readout 0 has 256")
# 200 shots per poll, never close to readout 1's size: no overflow at all
soc = FakeSoc(maxlens=[256, 1024], rpc=1, total=1000, per_read=200, per_dma=[])
data, errors = run(soc, total_shots=1000, ch_list=[1], rpc=1, stride=100)
ok2 = check("case 2", data, errors, 0, 1000) and not errors

print("--- control: a streamer that keeps up (no overflow) must return every entry and raise nothing")
soc = FakeSoc(maxlens=[100], rpc=1, total=159, per_read=10, per_dma=[5]*20)
data, errors = run(soc, total_shots=159, ch_list=[0], rpc=1, stride=50)
ok3 = check("control", data, errors, 0, 159) and not errors

print("VERDICT:", "OK" if (ok1 and ok2 and ok3) else "BUG")
