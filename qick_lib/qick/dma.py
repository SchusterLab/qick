"""DMA buffers that are freed.

pynq.allocate() of every PYNQ up to 4.1.0 never frees a buffer while the process lives: in
pynq/pl_server/xrt_device.py, _xrt_allocate arranges for it only `if pointer is not None`, that is for recycled
buffers. The buffers come from the kernel's small pool of contiguous memory (CMA, often 128 MB), and loading a
bitstream needs one unbroken piece of its full size (33 MB on a ZCU216) from the same pool. A process that builds
many QickSocs ends with OSError 12, Cannot allocate memory (BFG1, 2 January 2027, after about 40 loads).

allocate() here is PYNQ's, and the memory goes back when the array and every view of it are gone.
"""
import threading
import weakref

import numpy as np

_live = {}              # id of the mapping -> weak reference to it
_lock = threading.Lock()


def _root(a):
    """The object that owns the array's memory; views keep it alive."""
    while isinstance(a, np.ndarray) and a.base is not None:
        a = a.base
    return a


def _free(key, free_bo, device, handle, bo, address, nbytes):
    with _lock:
        _live.pop(key, None)
    # a closed device has freed its buffers, and the number may be another buffer's under a new handle
    if handle is not None and device.handle is handle:
        free_bo(device, bo, address, nbytes)


def allocate(shape, dtype='u4', target=None, **kwargs):
    from pynq.buffer import allocate as pynq_allocate
    a = pynq_allocate(shape, dtype, target, **kwargs)
    device, root = getattr(a, 'device', None), _root(a)
    if isinstance(root, np.ndarray) or getattr(device, 'handle', None) is None or weakref.getweakrefcount(root):
        return a        # not XRT's memory, or a PYNQ that frees it by itself
    from pynq.pl_server.xrt_device import _free_bo
    with _lock:
        _live[id(root)] = weakref.ref(root)
    f = weakref.finalize(root, _free, id(root), _free_bo, device, device.handle, a.bo, a.virtual_address, a.nbytes)
    f.atexit = False    # the kernel frees them when the process ends
    return a


def live():
    """The mappings in use now. While the returned list is kept, none of them is freed."""
    with _lock:
        refs = list(_live.values())
    return [m for m in (r() for r in refs) if m is not None]
