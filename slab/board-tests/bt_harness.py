"""Shared harness for the ZCU216 board tests in this directory (runbook: README.md).

Every test script does the same things through this module:

1. Find the named image (``--image r31|intclk|sgb``) in ``--images-dir`` and check the sha256 of its
   .bit and .hwh against the lab manifest (``qick/lab_firmware.json``) before loading anything.
2. Load it with ``QickSoc`` and read the firmware UID from ``fw_uid_gpio``. If the UID is not the
   manifest's, stop before any program runs or any output is touched (status ABORT).
3. Run the test through a ``Board`` object that refuses programs using generators or readouts the
   test was not told to use.
4. Write ``<out>/<test>_<image>_<time>.json`` (inputs, raw-data summary, measured values with their
   expected values and tolerances, pass/fail, library and firmware versions), a ``.png`` plot and a
   ``.npz`` with the raw arrays.

``--dry-run`` replaces the board by ``bt_fake.FakeSoc``, built from the saved configuration in
``mock/soccfg_<image>.json``: programs are compiled against it and the analysis runs on simulated data.
That is how the offline tests (``slab/tests/test_board_tests.py``) exercise every script.

On a QICK box (presence lines high) a test stops after the UID check unless ``box_session.py start``
has recorded the box first (bt_box.guard_box). Tests that run through a cryostat (``--path fridge``)
register a restore of the box that runs at the end however the test ends (``Board.cleanups``), and every
program they run must declare gains within ``Board.gain_cap``.

Exit codes: 0 PASS, 1 FAIL, 2 ERROR (the script or the board failed, or the fridge path was unfit),
3 ABORT (wrong image, wrong library, refused setting), 4 SKIP (the test does not apply).
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import traceback

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

# short names for the images the runbook uses -> manifest names (qick/lab_firmware.json)
IMAGES = {
    'r31': 'slab_tprocv2_216rfb_2026-11-29_standard-r31',
    'intclk': 'slab_tprocv2_216rfb_2026-11-29_standard-intclk-r31',
    'sgb': 'slab_tprocv2_216rfb_2026-11-30_standard-sgb',
    'zc': 'slab_tprocv2_216rfb_2026-12-05_standard-sgb-zc',
    'zc-b29': 'slab_tprocv2_216rfb_2026-12-05_standard-sgb-zc-b29',
    'l2zc': 'slab_tprocv2_216rfb_2026-12-05_standard-zc',
}

EXIT_CODES = {'PASS': 0, 'FAIL': 1, 'ERROR': 2, 'ABORT': 3, 'SKIP': 4}

# AXI GPIO data registers: channel 1 at 0x0, channel 2 at 0x8
GPIO_CH = {1: 0x0, 2: 0x8}
# rfb_gate_gpio channel 2 bits (firmware/projects/slab_tprocv2_216/hdl/rfb_gate.v)
GATE_BITS = {'present': 0, 'fanfail_n': 1, 'overtemp_n': 2, 'enabled': 3}


class Abort(Exception):
    """Stop before touching the board further (wrong image, wrong file, refused channel)."""


class Skip(Exception):
    """The test does not apply here."""


# ----------------------------------------------------------------------------------------------
# images


def require_lab_library():
    """The scripts need this fork's library (lab manifest, tProc flag helpers, the sgb driver). On a board
    whose installed qick is upstream's, run with PYTHONPATH=<checkout>/qick_lib (README, "Libraries")."""
    import qick
    where = os.path.dirname(os.path.abspath(qick.__file__))
    try:
        from qick import lab_release  # noqa: F401
        from qick.helpers import tproc_late_dispatches  # noqa: F401
    except ImportError:
        raise Abort('qick %s from %s is not the lab library (no qick.lab_release / late-flag helpers). Run with '
                    'PYTHONPATH=<this checkout>/qick_lib; do not pip-install over the board\'s own qick.'
                    % (getattr(qick, '__version__', '?'), where))
    return where


def manifest_entry(alias):
    from qick import lab_release
    name = IMAGES.get(alias, alias)
    for b in lab_release.firmware():
        if b['name'] == name:
            return b
    raise Abort("image %r is not in the lab manifest (qick/lab_firmware.json); known short names: %s"
                % (alias, ', '.join(IMAGES)))


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def find_image_files(images_dir, name):
    """The .bit and .hwh of image `name`: <images_dir>/<name>/*.bit (as copied from the build
    directory), or <images_dir>/<name>.bit/.hwh."""
    d = os.path.join(images_dir, name)
    cands = []
    if os.path.isdir(d):
        cands = [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.endswith('.bit')]
    elif os.path.exists(d + '.bit'):
        cands = [d + '.bit']
    if len(cands) != 1:
        raise Abort("expected exactly one .bit for image %s in %s (found %d). Copy the build directory "
                    "there, or give --images-dir." % (name, images_dir, len(cands)))
    bit = cands[0]
    hwh = os.path.splitext(bit)[0] + '.hwh'
    if not os.path.exists(hwh):
        raise Abort("no .hwh next to %s" % bit)
    return bit, hwh


def check_image_files(entry, bit, hwh):
    got = {'bit_sha256': sha256(bit), 'hwh_sha256': sha256(hwh)}
    for k, v in got.items():
        if v != entry[k]:
            raise Abort("%s of %s is %s, the manifest says %s: wrong or damaged file"
                        % (k, entry['name'], v[:16], entry[k][:16]))
    return got


# ----------------------------------------------------------------------------------------------
# results


def _jsonable(x):
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, np.bool_):
        return bool(x)
    if isinstance(x, np.ndarray):
        return _jsonable(x.tolist())
    if isinstance(x, complex):
        return [x.real, x.imag]
    if isinstance(x, float) and not np.isfinite(x):
        return str(x)
    return x


class Result:
    """What a test measured and decided. Checks marked required=False are reported but do not
    decide pass/fail."""

    def __init__(self, test, args, doc=''):
        self.test = test
        self.doc = doc
        self.args = args
        self.t0 = time.time()
        self.started = datetime.datetime.now().isoformat(timespec='seconds')
        self.status = None
        self.reason = ''
        self.checks = []
        self.measured = {}
        self.raw = {}
        self.arrays = {}
        self.notes = []
        self.versions = {}
        self.firmware = {}
        self.plot_fns = []

    # --- recording
    def note(self, text):
        self.notes.append(text)
        print('  note:', text)

    def measure(self, name, value, unit=''):
        self.measured[name] = {'value': value, 'unit': unit}
        return value

    def check(self, name, ok, value=None, expected=None, unit='', rule='', required=True):
        c = {'name': name, 'ok': bool(ok), 'value': value, 'expected': expected, 'unit': unit,
             'rule': rule, 'required': required}
        self.checks.append(c)
        print('  %-5s %s: %s%s%s' % ('ok' if ok else ('FAIL' if required else 'info'), name,
                                     _fmt(value), (' ' + unit) if unit else '',
                                     ('   [expected %s]' % rule) if rule else ''))
        return bool(ok)

    def within(self, name, value, expected, tol, unit='', required=True):
        """Pass if |value - expected| <= tol."""
        ok = value is not None and np.isfinite(value) and abs(value - expected) <= tol
        return self.check(name, ok, value, expected, unit, '%s +/- %s %s' % (_fmt(expected), _fmt(tol), unit),
                          required)

    def between(self, name, value, lo, hi, unit='', required=True):
        ok = value is not None and np.isfinite(value) and lo <= value <= hi
        return self.check(name, ok, value, [lo, hi], unit, '%s to %s %s' % (_fmt(lo), _fmt(hi), unit), required)

    def store(self, name, array):
        """Keep a raw array (saved in the .npz) and its summary (in the .json)."""
        a = np.asarray(array)
        self.arrays[name] = a
        s = {'shape': list(a.shape), 'dtype': str(a.dtype)}
        if a.size and np.issubdtype(a.dtype, np.number):
            s.update(min=float(np.min(a)), max=float(np.max(a)), mean=float(np.mean(a)))
        self.raw[name] = s

    def plot(self, fn):
        """fn(fig) draws on a matplotlib figure; called when the result is saved."""
        self.plot_fns.append(fn)

    # --- outcome
    def finish(self):
        req = [c for c in self.checks if c['required']]
        if not req:
            self.status, self.reason = 'ERROR', 'no pass/fail check was made'
        elif all(c['ok'] for c in req):
            self.status = 'PASS'
        else:
            self.status = 'FAIL'
            self.reason = 'failed: ' + ', '.join(c['name'] for c in req if not c['ok'])

    def set_status(self, status, reason):
        self.status, self.reason = status, reason

    def save(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        image = getattr(self.args, 'image', None) or 'none'
        base = os.path.join(out_dir, '%s_%s_%s%s' % (self.test, image, stamp,
                                                    '_dryrun' if getattr(self.args, 'dry_run', False) else ''))
        files = {'json': base + '.json'}
        if self.arrays:
            np.savez_compressed(base + '.npz', **self.arrays)
            files['npz'] = base + '.npz'
        if self.plot_fns:
            try:
                import matplotlib
                matplotlib.use('Agg')
                import matplotlib.pyplot as plt
                fig = plt.figure(figsize=(10, 4 * len(self.plot_fns)))
                for i, fn in enumerate(self.plot_fns):
                    fn(fig.add_subplot(len(self.plot_fns), 1, i + 1))
                fig.suptitle('%s  %s  %s' % (self.test, image, self.status))
                fig.tight_layout()
                fig.savefig(base + '.png', dpi=90)
                plt.close(fig)
                files['png'] = base + '.png'
            except ImportError:
                self.notes.append('matplotlib is not installed: no plot (the .npz has the data)')
            except Exception as e:  # a plotting bug must not lose the result
                self.notes.append('plot failed: %r' % (e,))
        doc = {
            'test': self.test,
            'purpose': self.doc.strip().splitlines()[0] if self.doc.strip() else '',
            'status': self.status,
            'reason': self.reason,
            'started': self.started,
            'duration_s': round(time.time() - self.t0, 2),
            'dry_run': bool(getattr(self.args, 'dry_run', False)),
            'inputs': {k: v for k, v in vars(self.args).items()},
            'firmware': self.firmware,
            'versions': self.versions,
            'checks': self.checks,
            'measured': self.measured,
            'raw_summary': self.raw,
            'notes': self.notes,
            'files': {k: os.path.basename(v) for k, v in files.items()},
        }
        with open(files['json'], 'w') as f:
            json.dump(_jsonable(doc), f, indent=1)
        return files


def _fmt(v):
    if isinstance(v, float):
        return '%.4g' % v
    return str(v)


# ----------------------------------------------------------------------------------------------
# versions


def versions():
    import qick
    v = {'qick': getattr(qick, '__version__', None), 'qick_path': os.path.dirname(os.path.abspath(qick.__file__)),
         'python': platform.python_version(),
         'numpy': np.__version__, 'harness': os.path.basename(__file__)}
    try:
        import pynq
        v['pynq'] = getattr(pynq, '__version__', '?')
    except ImportError:
        v['pynq'] = None
    for d, key in ((HERE, 'scripts_commit'), (os.path.dirname(os.path.abspath(qick.__file__)), 'qick_commit')):
        try:
            out = subprocess.run(['git', '-C', d, 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=5)
            dirty = subprocess.run(['git', '-C', d, 'status', '--porcelain', '--untracked-files=no'],
                                   capture_output=True, text=True, timeout=5)
            if out.returncode == 0:
                v[key] = out.stdout.strip() + ('-dirty' if dirty.stdout.strip() else '')
        except Exception:
            pass
    return v


# ----------------------------------------------------------------------------------------------
# the board


class Board:
    """The loaded image plus the guard rails. Scripts reach the hardware only through this."""

    def __init__(self, soc, args, res, entry, fake=False):
        self.soc = soc
        self.args = args
        self.res = res
        self.entry = entry
        self.fake = fake
        self.gens = set()
        self.ros = set()
        self.cleanups = []           # run last-in first-out at the end of the test, however it ends
        self.gain_cap = None         # set by a fridge path: largest |gain| a program may declare

    # --- opening
    @classmethod
    def open(cls, args, res, images, box_guard=True):
        if args.image not in images:
            raise Skip("this test runs on image %s, not %s" % (' or '.join(images), args.image))
        require_lab_library()
        entry = manifest_entry(args.image)
        res.firmware = {'image': entry['name'], 'manifest_uid': entry.get('uid'),
                        'manifest_status': entry.get('status')}
        res.versions = versions()
        if args.dry_run:
            import bt_fake
            soc = bt_fake.FakeSoc.for_image(args.image, scenario=args.fake, out_dir=args.out)
            res.note('DRY RUN against %s (scenario %r): numbers are simulated'
                     % (os.path.basename(soc.cfg_path), args.fake))
            board = cls(soc, args, res, entry, fake=True)
        else:
            bit, hwh = find_image_files(args.images_dir, entry['name'])
            res.firmware.update(check_image_files(entry, bit, hwh))
            res.firmware['bitfile'] = os.path.basename(bit)
            print('loading %s ...' % entry['name'])
            soc = load_soc(bit)
            board = cls(soc, args, res, entry)
        board.verify_uid()
        if box_guard:
            import bt_box
            bt_box.guard_box(board, args, res)
        return board

    def verify_uid(self):
        if self.entry.get('line') == 1:
            # line 1 (stock plus fixes) has no fw_uid_gpio: the .bit/.hwh sha256 checked against the
            # manifest before loading identify it (its UID is in USR_ACCESS, readable over JTAG only)
            t = self.soc.get_cfg()['tprocs'][0]
            self.res.firmware.update(uid_read=None, identified_by='sha256', tproc_revision=t.get('revision'))
            print('line-1 image %s identified by its file hashes' % self.entry['name'])
            return
        uid, valid = self.read_uid()
        self.res.firmware.update(uid_read='0x%08X' % uid, uid_valid=valid)
        want = self.entry.get('uid')
        if not valid:
            raise Abort("fw_uid_gpio says its UID word is not valid (DATAVALID 0)")
        if want is None or int(want, 16) != uid:
            raise Abort("firmware UID is 0x%08X, the manifest says %s for %s: not the expected image"
                        % (uid, want, self.entry['name']))
        cfg = self.soc.get_cfg()
        t = cfg['tprocs'][0]
        self.res.firmware.update(tproc_revision=t.get('revision'), fw_timestamp=cfg.get('fw_timestamp'),
                                 late_flags=t.get('late_flags'), queue_flags=t.get('queue_flags'))
        print('firmware UID 0x%08X matches %s' % (uid, self.entry['name']))

    def reload(self):
        """Load the image again (a fresh bitstream download) and check its UID."""
        if self.gain_cap is not None:
            raise Abort('no image reloads during a fridge-path test (a load resets the RF-ADC attenuator and the gate)')
        if self.fake:
            self.soc = self.soc.fake_reload()
        else:
            bit, _ = find_image_files(self.args.images_dir, self.entry['name'])
            self.soc = load_soc(bit)
        self.verify_uid()

    # --- the guard
    def allow(self, gens=(), ros=()):
        self.gens = set(gens)
        self.ros = set(ros)
        cfg = self.soc.get_cfg()
        for g in self.gens:
            if g >= len(cfg['gens']):
                raise Abort("generator %d does not exist in this image (%d generators)" % (g, len(cfg['gens'])))
        for r in self.ros:
            if r >= len(cfg['readouts']):
                raise Abort("readout %d does not exist in this image" % r)
        self.res.firmware['channels_allowed'] = {'gens': sorted(self.gens), 'ros': sorted(self.ros)}

    def check_prog(self, prog):
        gens = set(int(g) for g in prog.gen_chs)
        ros = set(int(r) for r in prog.ro_chs)
        if not gens <= self.gens:
            raise Abort("program uses generators %s; this test may only use %s" % (sorted(gens), sorted(self.gens)))
        if not ros <= self.ros:
            raise Abort("program uses readouts %s; this test may only use %s" % (sorted(ros), sorted(self.ros)))
        if self.gain_cap is not None and gens:
            import bt_box
            gains = bt_box.plan_gains(prog.cfg.get('plan', {}))
            if not gains:
                raise Abort('a program through the fridge must declare its gains (plan) so the cap can be checked')
            if max(gains) > self.gain_cap * (1 + 1e-9):
                raise Abort('program gain %.4g is above the cap %.4g (the drive cap of the fridge path)'
                            % (max(gains), self.gain_cap))
        if hasattr(self.soc, 'fake_program'):
            self.soc.fake_program(prog)

    # --- configuration
    @property
    def cfg(self):
        return self.soc.get_cfg()

    def gen_cfg(self, g):
        return self.cfg['gens'][g]

    # --- programs
    def run(self, prog, wait_s=0.05):
        """Load and start a program once; return after wait_s seconds (programs here are short)."""
        self.check_prog(prog)
        prog.config_all(self.soc)
        self.soc.start_src('internal')
        self.soc.start_tproc()
        if wait_s:
            time.sleep(wait_s)

    def stop(self):
        self.soc.tproc.stop()

    def acquire_decimated(self, prog, rounds=1):
        self.check_prog(prog)
        return prog.acquire_decimated(self.soc, rounds=rounds, progress=False)

    def acquire(self, prog, rounds=1):
        self.check_prog(prog)
        return prog.acquire(self.soc, rounds=rounds, progress=False)

    def run_rounds(self, prog, rounds=1):
        self.check_prog(prog)
        return prog.run_rounds(self.soc, rounds=rounds, progress=False)

    def run_counted(self, prog, expected, timeout=2.0):
        """Run a program whose shot counter should reach `expected`; return (count, seconds).
        Unlike run_rounds() this gives up after `timeout` seconds (a stuck tProc does not hang)."""
        self.check_prog(prog)
        prog.config_all(self.soc)
        self.soc.start_src('internal')
        self.soc.clear_tproc_counter(addr=prog.counter_addr)
        t0 = time.perf_counter()
        self.soc.start_tproc()
        count = 0
        while time.perf_counter() - t0 < timeout:
            count = int(self.soc.get_tproc_counter(addr=prog.counter_addr))
            if count >= expected:
                break
            time.sleep(0.0005)
        return count, time.perf_counter() - t0

    def read_dmem(self, addr, length=1):
        return np.asarray(self.soc.read_mem(length, mem_sel='dmem', addr=addr))

    # --- tProc register 9 (lab firmware)
    def flags(self):
        from qick.helpers import tproc_queue_overflows, tproc_late_dispatches, tproc_first_late
        reg = int(self.soc.tproc.queue_flags)
        return {'raw': reg, 'raw_hex': '0x%08X' % reg, 'low_nibble': reg & 0xF,
                'lost': tproc_queue_overflows(reg), 'late': tproc_late_dispatches(reg),
                'first_late': tproc_first_late(reg)}

    @property
    def tproc_cfg(self):
        return int(self.soc.tproc.tproc_cfg)

    @tproc_cfg.setter
    def tproc_cfg(self, value):
        self.soc.tproc.tproc_cfg = int(value)

    # --- GPIO
    def gpio_read(self, name, ch):
        return int(getattr(self.soc, name).read(GPIO_CH[ch]))

    def read_uid(self):
        return self.gpio_read('fw_uid_gpio', 1) & 0xFFFFFFFF, bool(self.gpio_read('fw_uid_gpio', 2) & 1)

    def gate_status(self):
        w = self.gpio_read('rfb_gate_gpio', 2)
        d = {k: bool((w >> b) & 1) for k, b in GATE_BITS.items()}
        d['word'] = w & 0xF
        return d

    def gate_control(self, enable=False, bypass=False):
        """Write rfb_gate_gpio channel 1 (bit 0 enable, bit 1 presence bypass)."""
        getattr(self.soc, 'rfb_gate_gpio').write(GPIO_CH[1], (1 if enable else 0) | (2 if bypass else 0))

    # --- RF data converter
    @property
    def rf(self):
        return self.soc.rf

    def dac_block(self, blockname):
        """The xrfdc block object of DAC block '<tile><block>' (e.g. '01')."""
        return self.soc.rf._get_block('dac', blockname)

    # --- interaction
    def prompt(self, text):
        """Ask the operator to do something (move a cable) and wait for Enter. Skipped with --yes."""
        self.res.note('operator step: ' + text)
        if self.fake or self.args.yes:
            return
        input('\n>>> %s\n    Press Enter when done (Ctrl-C aborts) ' % text)

    def ask_number(self, text, given=None):
        """A number the operator reads off an instrument. `given` (from the command line) wins."""
        if given is not None:
            return float(given)
        if self.fake:
            return float(self.soc.fake_answer(text))
        if self.args.yes:
            return None
        while True:
            s = input('\n>>> %s\n    Type the number (empty to skip): ' % text).strip()
            if not s:
                return None
            try:
                return float(s)
            except ValueError:
                print('    not a number')


def load_soc(bitfile, cls=None, **kwargs):
    """Board tests measure the hardware as configured by each test: the lab library's default dither
    ('auto' on known RF outputs) is turned off here unless the caller passes dac_dither."""
    if cls is None:
        from qick import QickSoc as cls
    import inspect
    from qick import QickSoc
    if issubclass(cls, QickSoc) and 'dac_dither' in inspect.signature(QickSoc.__init__).parameters:
        kwargs.setdefault('dac_dither', False)
    return cls(bitfile=bitfile, **kwargs)


# ----------------------------------------------------------------------------------------------
# the script frame


def parser(test, doc, images, default_image):
    p = argparse.ArgumentParser(prog=test, description=doc.strip().splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=doc)
    p.add_argument('--image', default=default_image, help='image short name: %s (default %s)'
                   % (', '.join(images), default_image))
    p.add_argument('--images-dir', default=os.environ.get('QICK_IMAGES', os.path.expanduser('~/qick-images')),
                   help='directory holding one folder per image, named as in the manifest '
                        '(default $QICK_IMAGES or ~/qick-images)')
    p.add_argument('--out', default=os.environ.get('BOARD_TEST_OUT', os.path.join(os.getcwd(), 'board-test-results')),
                   help='where the result files go (default ./board-test-results)')
    p.add_argument('--yes', action='store_true', help='do not wait at operator prompts (cabling already done)')
    p.add_argument('--dry-run', action='store_true', help='no board: run against the saved configuration and simulated data')
    p.add_argument('--fake', default='good', help=argparse.SUPPRESS)   # dry-run scenario (offline tests)
    return p


def main(test, doc, images, default_image, add_args, body, argv=None, box_guard=True):
    """Parse arguments, open the board, run body(board, args, res), save, return the exit code."""
    p = parser(test, doc, images, default_image)
    if add_args is not None:
        add_args(p)
    args = p.parse_args(argv)
    res = Result(test, args, doc)
    print('=== %s on image %s%s' % (test, args.image, ' (dry run)' if args.dry_run else ''))
    board = None
    import bt_box
    try:
        board = Board.open(args, res, images, box_guard)
        body(board, args, res)
    except Abort as e:
        res.set_status('ABORT', str(e))
    except Skip as e:
        res.set_status('SKIP', str(e))
    except bt_box.PathUnfit as e:
        res.set_status('ERROR', 'fridge path unfit: %s' % e)
    except KeyboardInterrupt:
        res.set_status('ERROR', 'interrupted by the operator')
    except Exception as e:
        res.set_status('ERROR', '%s: %s' % (type(e).__name__, e))
        res.notes.append(traceback.format_exc())
        traceback.print_exc()
    finally:
        if board is not None:
            try:
                board.soc.tproc.stop()
            except Exception:
                pass
            for fn in reversed(board.cleanups):
                try:
                    fn()
                except Exception as e:
                    res.notes.append('cleanup failed: %s' % traceback.format_exc())
                    res.check('cleanup %s' % getattr(fn, '__name__', 'step'), False, '%s: %s' % (type(e).__name__, e),
                              'done')
                    if res.status in (None, 'PASS'):
                        res.set_status('ERROR', 'cleanup failed: %s' % e)
            if hasattr(board.soc, 'fake_save_box'):
                board.soc.fake_save_box()
    if res.status is None:
        res.finish()
    files = res.save(args.out)
    print('=== %s: %s %s' % (test, res.status, res.reason))
    print('    result: %s' % files['json'])
    return EXIT_CODES[res.status]


# ----------------------------------------------------------------------------------------------
# analysis helpers shared by the scripts


def iq(trace):
    """(n, 2) I/Q array -> complex."""
    a = np.asarray(trace, dtype=float)
    return a[..., 0] + 1j * a[..., 1]


def plateau(z, frac=0.8):
    """Indices where |z| is above frac of its maximum (the flat top of a pulse)."""
    m = np.abs(z)
    return np.nonzero(m >= frac * m.max())[0]


def rising_edge(z, ts):
    """Time (same unit as ts) at which |z| first crosses half of its plateau level, interpolated."""
    m = np.abs(z)
    top = np.median(m[plateau(z)])
    half = top / 2
    above = np.nonzero(m >= half)[0]
    if len(above) == 0 or above[0] == 0:
        return float('nan')
    i = above[0]
    frac = (half - m[i - 1]) / (m[i] - m[i - 1]) if m[i] != m[i - 1] else 0.0
    return (i - 1 + frac) * ts


def counter_program(soccfg, reps=1000):
    """An empty shot loop: the tProc only counts shots (no output, no readout)."""
    from qick.asm_v2 import AveragerProgramV2

    class Empty(AveragerProgramV2):
        def _initialize(self, cfg):
            pass

        def _body(self, cfg):
            self.delay(0.1)
    return Empty(soccfg, reps=reps, final_delay=0.5, cfg={'plan': {'kind': 'empty'}})


def tproc_alive(board, reps=1000, timeout=2.0):
    """(alive, count, seconds): does the tProc run an empty loop to the end within timeout."""
    count, secs = board.run_counted(counter_program(board.soc, reps), reps, timeout=timeout)
    return count >= reps, count, secs


def wait_tiles(board, timeout=2.0):
    """Poll the RF tiles until every PLL is locked and every tile is running (state 15).
    Returns (ok, seconds, locked, states)."""
    t0 = time.perf_counter()
    while True:
        locked = board.rf.clocks_locked()
        states = board.rf.tile_states()
        ok = all(v for d in locked.values() for v in d.values()) and \
            all(int(v) == 15 for d in states.values() for v in d.values())
        dt = time.perf_counter() - t0
        if ok or dt > timeout:
            return ok, dt, locked, states
        time.sleep(0.001)


def db(x):
    return 20 * np.log10(x)


def wrap_deg(x):
    return (np.asarray(x) + 180) % 360 - 180
