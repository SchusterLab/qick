"""Memory the kernel needs to load a bitstream.

The FPGA manager of the Zynq UltraScale+ (drivers/fpga/zynqmp-fpga.c) copies the whole bitstream into ONE
physically contiguous buffer before it programs the fabric. If the kernel finds no such piece, the load ends
with OSError 12 (Cannot allocate memory), although plenty of ordinary memory may be free. The piece comes from
the CMA pool, which the DMA buffers of every program on the board share.

Free CMA alone does not decide it: movable pages in the pool count as used but can be moved away, and a pool
with much free memory can be split into pieces. So check() asks the same allocator for a buffer of the
bitstream's size, and gives it back.
"""
import errno
import gc
import os

MEMINFO = '/proc/meminfo'
DROP_CACHES = '/proc/sys/vm/drop_caches'
COMPACT = '/proc/sys/vm/compact_memory'
CMA_DEBUG = '/sys/kernel/debug/cma'
FIELDS = {'CmaTotal': 'cma_total', 'CmaFree': 'cma_free', 'MemTotal': 'mem_total', 'MemFree': 'mem_free',
          'MemAvailable': 'mem_available'}


class NoContiguousMemory(MemoryError):
    """No contiguous piece for the bitstream: nothing was loaded, the running image was not touched."""
    def __init__(self, message, record):
        super().__init__(message)
        self.record = record


def read():
    """{'cma_total', 'cma_free', 'mem_total', ... in bytes, 'largest_free': bytes or None}; {} off the board.
    largest_free needs a kernel with CMA_DEBUGFS."""
    out = {}
    try:
        with open(MEMINFO) as f:
            for line in f:
                name, _, rest = line.partition(':')
                if name in FIELDS:
                    out[FIELDS[name]] = int(rest.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        return {}
    largest = None
    try:
        for area in os.listdir(CMA_DEBUG):
            d = os.path.join(CMA_DEBUG, area)
            with open(os.path.join(d, 'maxchunk')) as f:
                pages = int(f.read())
            largest = max(largest or 0, pages * os.sysconf('SC_PAGE_SIZE'))
    except (OSError, ValueError):
        pass
    out['largest_free'] = largest
    return out


def make_room():
    """Drop cached files and let the kernel move free memory together. Touches no program's data.
    Returns what failed, as text, or None."""
    gc.collect()
    problems = []
    try:
        os.sync()
        with open(DROP_CACHES, 'w') as f:
            f.write('3')
    except OSError as e:
        problems.append('drop_caches: %s' % e)
    try:
        with open(COMPACT, 'w') as f:
            f.write('1')
    except OSError as e:
        problems.append('compact_memory: %s' % e)
    return '; '.join(problems) or None


def try_allocate(nbytes):
    """Whether one contiguous buffer of this size can be had now: it is allocated through PYNQ and freed.
    None: cannot be tried (PYNQ allocates only while an image is loaded)."""
    import numpy as np
    from pynq import Device
    from ..dma import allocate          # PYNQ's own would never give the piece back
    try:
        Device.active_device.default_memory
    except Exception:
        return None
    try:
        buf = allocate(shape=(int(nbytes),), dtype=np.uint8)
    except (RuntimeError, MemoryError, OSError):
        return False
    del buf
    gc.collect()
    return True


def is_no_memory(e):
    return isinstance(e, OSError) and e.errno == errno.ENOMEM


def mb(n):
    return '?' if n is None else '%.0f MB' % (n / 1e6)


class LoadMemory:
    """The check before a load. The functions are arguments so that tests can stand in for the kernel."""
    def __init__(self, allocate=try_allocate, make_room=make_room, read=read):
        self.allocate, self.make_room, self.read = allocate, make_room, read

    def check(self, nbytes):
        """Make sure a bitstream of nbytes can be loaded. Called BEFORE the running image is let go; raises
        NoContiguousMemory if there is no room even after make_room(). Returns a record for the load history."""
        rec = {'needed': int(nbytes), 'before': self.read(), 'made_room': False}
        ok = self._try(nbytes, rec)
        if ok is False:
            rec['made_room'] = True
            rec['problem'] = self.make_room()
            rec['after_making_room'] = self.read()
            ok = self._try(nbytes, rec)
        rec['ok'] = ok
        if ok is False:
            now = rec['after_making_room']
            raise NoContiguousMemory(
                'the kernel has no contiguous piece of %s for this bitstream, also after dropping cached files and '
                'compacting (CMA: %s free of %s, largest piece %s)'
                % (mb(nbytes), mb(now.get('cma_free')), mb(now.get('cma_total')), mb(now.get('largest_free'))), rec)
        return rec

    def _try(self, nbytes, rec):
        try:
            return self.allocate(nbytes)
        except Exception as e:          # the check itself is broken: say so, do not stand in the way of a load
            rec['check_failed'] = '%s: %s' % (type(e).__name__, e)
            return None

    def load(self, fn, rec):
        """fn() loads the image; if the kernel refuses the memory after all, make room and try once more."""
        try:
            return fn()
        except OSError as e:
            if not is_no_memory(e):
                raise
            rec['first_try'] = '%s: %s' % (type(e).__name__, e)
        rec['made_room'] = True
        rec['problem'] = self.make_room()
        rec['after_making_room'] = self.read()
        return fn()
