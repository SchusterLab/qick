"""qick.dma: buffers are freed once, and only when nothing refers to them. The fake stands for PYNQ 2.7 to 4.1."""
import ctypes
import gc
import os
import subprocess
import sys
import types
import weakref

import numpy as np
import pytest

from qick import dma


class Device:
    def __init__(self):
        self.handle, self.freed, self.n = object(), [], 0


@pytest.fixture
def device(monkeypatch):
    dev = Device()
    xrt = types.ModuleType('pynq.pl_server.xrt_device')
    xrt._free_bo = lambda device, bo, ptr, length: device.freed.append((bo, length))
    buffer = types.ModuleType('pynq.buffer')
    buffer.frees_by_itself = False

    class PynqBuffer(np.ndarray):
        device = None       # numpy 2 has a read-only one

        def __array_finalize__(self, obj):
            self.device, self.bo = getattr(obj, 'device', None), getattr(obj, 'bo', None)

        @property
        def virtual_address(self):
            return self.__array_interface__['data'][0]

    def allocate(shape, dtype='u4', target=None, **kwargs):
        mem = (ctypes.c_char * (int(np.prod(shape)) * np.dtype(dtype).itemsize))()
        a = PynqBuffer(shape, dtype, buffer=mem)
        dev.n += 1
        a.device, a.bo = dev, dev.n
        if buffer.frees_by_itself:
            weakref.finalize(mem, xrt._free_bo, dev, a.bo, 0, a.nbytes)
        return a
    buffer.allocate = allocate
    for name, m in {'pynq': types.ModuleType('pynq'), 'pynq.buffer': buffer, 'pynq.pl_server': types.ModuleType('s'),
                    'pynq.pl_server.xrt_device': xrt}.items():
        monkeypatch.setitem(sys.modules, name, m)
    dev.pynq = buffer
    return dev


def test_freed_when_the_last_view_goes(device):
    a = dma.allocate(shape=(8, 2), dtype=np.int32)
    view = np.frombuffer(a[2:4], dtype=np.int16)
    del a
    gc.collect()
    assert device.freed == []
    del view
    gc.collect()
    assert device.freed == [(1, 64)]


def test_live_keeps_them(device):
    a = dma.allocate(shape=4, dtype=np.int64)
    held = dma.live()
    del a
    gc.collect()
    assert device.freed == [] and len(held) == 1
    del held
    gc.collect()
    assert device.freed == [(1, 32)] and dma.live() == []


def test_not_freed_twice_or_under_another_handle(device):
    device.pynq.frees_by_itself = True
    a = dma.allocate(shape=4)
    del a
    gc.collect()
    assert device.freed == [(1, 16)]
    device.pynq.frees_by_itself = False
    b = dma.allocate(shape=4)
    device.handle = object()            # closed and opened again: the kernel freed b's memory at the close
    del b
    gc.collect()
    assert device.freed == [(1, 16)]


def test_drivers_use_it():
    top = os.path.dirname(dma.__file__)
    for folder, _, files in os.walk(top):
        for f in files:
            if f.endswith('.py') and f != 'dma.py':
                with open(os.path.join(folder, f), encoding='utf-8') as h:
                    assert 'from pynq.buffer import' not in h.read(), os.path.join(folder, f)


def test_restart_leaves_no_handle_open(tmp_path):
    """os.execv keeps the process: a handle opened without close-on-exec (XRT's) would survive with its memory."""
    code = ('import os, sys\n'
            'from qick.boardserver.__main__ import close_inherited\n'
            'if len(sys.argv) > 1:\n'
            '    fd = int(sys.argv[1])\n'
            '    try: os.fstat(fd); print("open")\n'
            '    except OSError: print("closed")\n'
            'else:\n'
            '    fd = os.open("/dev/null", os.O_RDONLY); os.set_inheritable(fd, True); fd2 = os.dup2(fd, 77)\n'
            '    close_inherited()\n'
            '    os.execv(sys.executable, [sys.executable, %r, "77"])\n')
    f = tmp_path / 'again.py'
    f.write_text(code % str(f))
    out = subprocess.run([sys.executable, str(f)], capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ['closed'], out.stderr
