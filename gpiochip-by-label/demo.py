"""Demo: board_utils.set_dac_avtt() and control_fan() address the ZCU208/ZCU216 port expander
(TCA6416, I2C bus 0, address 0x20) as /dev/gpiochip2, but its number depends on the OS image.

Usage:  python demo.py /path/to/qick/checkout

Runs offline on a PC. What is stubbed (nothing else):
  - qick.board_utils.pmbus: stand-in, because it loads libi2c.so at import (not used on this path);
  - the kernel's GPIO character devices: inside qick.board_utils.gpio only, the names `os` and `fcntl`
    are replaced by shims whose open/close/listdir/ioctl act on a fake /dev (every other os function
    is the real one). The fake kernel answers the three GPIO v1 ioctls the module uses
    (GPIO_GET_CHIPINFO, GPIO_GET_LINEHANDLE, GPIOHANDLE_SET_LINE_VALUES) and records which chip
    (by label) and which lines were driven. Opening a missing /dev/gpiochipN raises
    FileNotFoundError, as the kernel does.
The code exercised is the real qick.board_utils (set_dac_avtt, control_fan) and
qick.board_utils.gpio of the checkout.
Two /dev layouts are tried:
  A: gpiochip0 = PS GPIO, gpiochip1 = the expander (as seen on a ZCU216 with a PYNQ 2.7 image);
  B: gpiochip0 = PS GPIO, gpiochip1 = some other chip, gpiochip2 = the expander (the layout the
     hard-coded path assumes).
Prints BUG (exit 1) or OK (exit 0).
"""
import logging
import os
import sys
import types

logging.basicConfig(level=logging.WARNING, format='   [log %(levelname)s %(name)s] %(message)s', stream=sys.stdout)
CHECKOUT = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(CHECKOUT, 'qick_lib'))

pmbus = types.ModuleType('qick.board_utils.pmbus')
pmbus.pmbus_set_vout = None
sys.modules['qick.board_utils.pmbus'] = pmbus

import qick  # noqa: E402
print("qick from:", qick.__file__)
assert qick.__file__.startswith(CHECKOUT), "imported the wrong qick"
import qick.board_utils as bu  # noqa: E402
from qick.board_utils import gpio  # noqa: E402


class FakeKernel:
    def __init__(self, chips):
        self.chips = chips             # '/dev/gpiochipN' -> label
        self.fds = {}
        self.next_fd = 100
        self.driven = []               # (label, {line: value})

    # os shim
    def open(self, path, flags):
        if path not in self.chips:
            raise FileNotFoundError(2, 'No such file or directory', path)
        fd = self.next_fd
        self.next_fd += 1
        self.fds[fd] = ('chip', path)
        return fd

    def close(self, fd):
        del self.fds[fd]

    def listdir(self, d):
        return [p.split('/')[-1] for p in self.chips if p.startswith(d.rstrip('/') + '/')] + ['null', 'tty0']

    # fcntl shim
    def ioctl(self, fd, ioc, arg):
        nr = ioc & 0xff
        kind, what = self.fds[fd]
        if nr == 0x01:                                   # GPIO_GET_CHIPINFO_IOCTL
            arg.name = what.split('/')[-1].encode()
            arg.label = self.chips[what].encode()
            arg.lines = 16
        elif nr == 0x03:                                 # GPIO_GET_LINEHANDLE_IOCTL
            lines = {arg.lineoffsets[i]: arg.default_values[i] for i in range(arg.lines)}
            self.driven.append((self.chips[what], lines))
            hfd = self.next_fd
            self.next_fd += 1
            self.fds[hfd] = ('handle', what)
            arg.fd = hfd
        elif nr == 0x09:                                 # GPIOHANDLE_SET_LINE_VALUES_IOCTL
            pass
        else:
            raise OSError(25, 'unexpected ioctl %#x' % ioc)
        return 0


def install(kernel):
    os_shim = types.SimpleNamespace(**{n: getattr(os, n) for n in dir(os) if not n.startswith('__')})
    os_shim.open, os_shim.close, os_shim.listdir = kernel.open, kernel.close, kernel.listdir
    gpio.os = os_shim
    gpio.fcntl = types.SimpleNamespace(ioctl=kernel.ioctl)


LAYOUTS = {
    'A (expander is gpiochip1)': {'/dev/gpiochip0': 'zynqmp_gpio', '/dev/gpiochip1': '0-0020'},
    'B (expander is gpiochip2)': {'/dev/gpiochip0': 'zynqmp_gpio', '/dev/gpiochip1': 'a0050000.gpio',
                                  '/dev/gpiochip2': '0-0020'},
}
CALLS = [("set_dac_avtt(3.0)", lambda: bu.set_dac_avtt(3.0), {3: 1}),
         ("control_fan('max')", lambda: bu.control_fan('max'), {7: 1})]

failures = []
for board in ('ZCU216', 'ZCU208'):
    os.environ['BOARD'] = board
    for lname, chips in LAYOUTS.items():
        for cname, call, want in CALLS:
            k = FakeKernel(chips)
            install(k)
            try:
                call()
                got = k.driven
                ok = got == [('0-0020', want)]
                print("%s, layout %s: %-20s drove %s %s" % (board, lname, cname, got, '' if ok else '<-- wrong'))
                if not ok:
                    failures.append("%s %s %s drove %s" % (board, lname[0], cname, got))
            except Exception as e:
                print("%s, layout %s: %-20s raised %s: %s" % (board, lname, cname, type(e).__name__, e))
                failures.append("%s layout %s: %s raised %s" % (board, lname[0], cname, type(e).__name__))

# ZCU111: control_fan uses a pin on /dev/gpiochip2 in upstream; reported for information only.
os.environ['BOARD'] = 'ZCU111'
k = FakeKernel({'/dev/gpiochip0': 'zynqmp_gpio', '/dev/gpiochip1': '0-0020', '/dev/gpiochip2': '0-0021'})
install(k)
try:
    bu.control_fan('max')
    print("\nZCU111 (info; fake layout gpiochip1=0-0020, gpiochip2=0-0021): control_fan('max') drove %s" % k.driven)
except Exception as e:
    print("\nZCU111 (info): control_fan('max') raised %s: %s" % (type(e).__name__, e))

# Info: an image where no chip carries the label 0-0020 (e.g. a driver that labels the chip
# differently) but /dev/gpiochip2 is the expander: upstream works there; does the checkout still?
os.environ['BOARD'] = 'ZCU216'
k = FakeKernel({'/dev/gpiochip0': 'zynqmp_gpio', '/dev/gpiochip1': 'a0050000.gpio', '/dev/gpiochip2': 'tca6416'})
install(k)
try:
    bu.set_dac_avtt(3.0)
    print("ZCU216 (info; no chip labelled 0-0020, gpiochip2 labelled 'tca6416'): set_dac_avtt(3.0) drove %s" % k.driven)
except Exception as e:
    print("ZCU216 (info; no chip labelled 0-0020, gpiochip2 labelled 'tca6416'): set_dac_avtt(3.0) raised %s: %s"
          % (type(e).__name__, e))

print()
if failures:
    print("VERDICT: BUG - " + "; ".join(failures))
    sys.exit(1)
print("VERDICT: OK - the ZCU208/ZCU216 expander is found in both layouts and the right lines are driven")
