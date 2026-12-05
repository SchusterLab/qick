"""Offline tests of the board-test scripts in slab/board-tests (no board, no pynq).

Every script runs with --dry-run against the saved mock configuration of its image and the simulated
board in bt_fake.py: its programs compile against that configuration and its analysis runs end to end.
Each failure scenario of the fake must turn the right script's result into FAIL, ABORT or SKIP, so the
pass/fail logic is exercised as well as the happy path. The fake's methods are checked against the
real QickSoc, tProc and RF data converter classes (imported with pynq, xrfdc and xrfclk stubbed), so a
method the scripts call that does not exist on the board shows up here. With QICK_BUILD_DIR set (the
lab machine's build/ directory), the mock configurations and the manifest are checked against the images'
.hwh and sha256.

Run:  .venv/bin/python -m pytest slab/tests/test_board_tests.py
"""
import importlib
import inspect
import json
import os
import subprocess
import sys
import types
import xml.etree.ElementTree as ET

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BT = os.path.normpath(os.path.join(HERE, '..', 'board-tests'))
if BT not in sys.path:
    sys.path.insert(0, BT)

import bt_harness as H  # noqa: E402
import bt_fake  # noqa: E402

SCRIPTS = ['t00_identify', 't01_late_flag', 't02_stale_push', 't03_lost_push', 't04_sgb_vs_v6',
           't05_box_presence', 't06_output_floor', 't07_noise_floor', 't08_clock_plan', 't09_rate_override',
           't10_readout_timing', 't11_bias']

# arguments that keep the dry runs short; every script also gets --dry-run --yes --out
FAST = {
    't04_sgb_vs_v6': ['--nf', '5', '--reloads', '1', '--reps', '5'],
    't06_output_floor': ['--gains', '0,1,4,16,64,1024,4096,16384', '--reps', '200', '--repeats-at-zero', '3'],
    't10_readout_timing': ['--stream-seconds', '0.01', '--fb-max-ns', '120', '--fb-step', '4', '--fb-repeats', '2'],
    't05_box_presence': ['--expect', 'bare'],
}


def run(script, image=None, extra=(), fake='good', tmp=None):
    mod = importlib.import_module(script)
    argv = ['--dry-run', '--yes', '--out', str(tmp), '--fake', fake] + FAST.get(script, []) + list(extra)
    if image:
        argv += ['--image', image]
    code = mod.main(argv)
    files = sorted(f for f in os.listdir(tmp) if f.startswith(script) and f.endswith('.json'))
    with open(os.path.join(tmp, files[-1])) as f:
        doc = json.load(f)
    return code, doc


def failed(doc):
    return [c['name'] for c in doc['checks'] if c['required'] and not c['ok']]


# ------------------------------------------------------------------------------- happy path

GOOD = [
    ('t00_identify', 'r31', []), ('t00_identify', 'sgb', []), ('t00_identify', 'intclk', []),
    ('t01_late_flag', 'r31', []), ('t01_late_flag', 'sgb', []), ('t01_late_flag', 'intclk', []),
    ('t02_stale_push', 'r31', ['--cycles', '3']), ('t03_lost_push', 'r31', []),
    ('t04_sgb_vs_v6', 'sgb', []), ('t04_sgb_vs_v6', 'sgb', ['--cabling', 'combiner']),
    ('t04_sgb_vs_v6', 'sgb', ['--scope', '--scope-seconds', '0.001']),
    ('t05_box_presence', 'r31', []),
    ('t06_output_floor', 'r31', []), ('t06_output_floor', 'sgb', ['--gen', '0']),
    ('t07_noise_floor', 'r31', []), ('t07_noise_floor', 'r31', ['--analyser-dbm', '-12']),
    ('t08_clock_plan', 'intclk', []),
    ('t09_rate_override', 'r31', []), ('t09_rate_override', 'intclk', []),
    ('t10_readout_timing', 'r31', []), ('t10_readout_timing', 'intclk', []),
    ('t10_readout_timing', 'r31', ['--no-loopback']),
]


@pytest.mark.parametrize('script,image,extra', GOOD, ids=['%s-%s-%d' % (s, i, n) for n, (s, i, e) in enumerate(GOOD)])
def test_dry_run_passes(script, image, extra, tmp_path):
    code, doc = run(script, image, extra, tmp=tmp_path)
    assert doc['status'] == 'PASS', (doc['reason'], doc['notes'][-1:])
    assert code == 0
    # what the lab head hands back
    for key in ('inputs', 'firmware', 'versions', 'checks', 'measured', 'raw_summary', 'duration_s'):
        assert key in doc
    assert doc['firmware']['uid_read'] == doc['firmware']['manifest_uid']
    assert doc['versions']['qick']
    assert doc['dry_run'] is True


def test_box_parts(tmp_path):
    code, doc = run('t05_box_presence', 'r31', ['--expect', 'box', '--toggle-gate'], fake='box', tmp=tmp_path)
    assert doc['status'] == 'PASS', doc['reason']
    code, doc = run('t11_bias', 'r31', ['--scope'], fake='box', tmp=tmp_path)
    assert doc['status'] == 'PASS', doc['reason']


def test_plots_and_arrays_written(tmp_path):
    pytest.importorskip('matplotlib')
    code, doc = run('t04_sgb_vs_v6', 'sgb', tmp=tmp_path)
    assert 'png' in doc['files'] and 'npz' in doc['files']
    data = np.load(os.path.join(tmp_path, doc['files']['npz']))
    assert len(data['freqs_MHz']) == 5


# ------------------------------------------------------------------------------- failures are caught

BAD = [
    ('t00_identify', 'r31', [], 'wrong_uid', 'ABORT', None),
    ('t04_sgb_vs_v6', 'sgb', [], 'wrong_uid', 'ABORT', None),
    ('t00_identify', 'r31', [], 'stuck', 'FAIL', 'tProc runs an empty program (1000 shots)'),
    ('t01_late_flag', 'r31', [], 'no_flags', 'FAIL', 'out of order: late trigger flag'),
    ('t02_stale_push', 'r31', ['--cycles', '3'], 'stale_bug', 'FAIL', 'no stale entry: B clean after every stopped A'),
    ('t03_lost_push', 'r31', [], 'no_flags', 'FAIL', 'pause off: lost trigger push flagged'),
    ('t04_sgb_vs_v6', 'sgb', [], 'sgb_no_delay', 'FAIL', 'extra delay of B (phase slope)'),
    ('t04_sgb_vs_v6', 'sgb', [], 'sgb_half', 'FAIL', 'amplitude B/v6 (mean over frequency)'),
    ('t05_box_presence', 'r31', [], 'gate_broken', 'FAIL', 'bare board: enable without a box is refused'),
    ('t05_box_presence', 'r31', [], 'box', 'FAIL', 'bare board: presence word 0b0000'),
    ('t09_rate_override', 'r31', [], 'b11_absent', 'FAIL', 'as predicted: tProc stuck after the change'),
    ('t10_readout_timing', 'r31', ['--no-loopback'], 'slow_streamer', 'FAIL', 'streamer at 1 us period runs clean'),
    ('t04_sgb_vs_v6', 'r31', [], 'good', 'SKIP', None),
    ('t08_clock_plan', 'r31', [], 'good', 'SKIP', None),
    ('t11_bias', 'r31', [], 'good', 'SKIP', None),
]


@pytest.mark.parametrize('script,image,extra,fake,status,check', BAD,
                         ids=['%s-%s' % (b[0], b[3]) for b in BAD])
def test_dry_run_catches(script, image, extra, fake, status, check, tmp_path):
    code, doc = run(script, image, extra, fake=fake, tmp=tmp_path)
    assert doc['status'] == status, (doc['reason'], failed(doc))
    assert code == H.EXIT_CODES[status]
    if check is not None:
        assert check in failed(doc)


def test_wrong_uid_stops_before_any_program(tmp_path, monkeypatch):
    made = []
    orig = bt_fake.FakeSoc.for_image.__func__

    def spy(cls, *a, **k):
        soc = orig(cls, *a, **k)
        made.append(soc)
        return soc
    monkeypatch.setattr(bt_fake.FakeSoc, 'for_image', classmethod(spy))
    code, doc = run('t04_sgb_vs_v6', 'sgb', fake='wrong_uid', tmp=tmp_path)
    assert doc['status'] == 'ABORT'
    assert made and not any(c in made[0].calls for c in ('load_bin_program', 'start_tproc', 'set_nyquist'))


def test_channel_guard(tmp_path):
    from qick.asm_v2 import AveragerProgramV2
    args = H.parser('x', 'x\n', ('sgb',), 'sgb').parse_args(['--dry-run', '--out', str(tmp_path)])
    res = H.Result('x', args)
    board = H.Board.open(args, res, ('sgb',))
    board.allow(gens=[1], ros=[0])

    class P(AveragerProgramV2):
        def _initialize(self, cfg):
            self.declare_gen(ch=0, nqz=1)
            self.add_pulse(ch=0, name='p', style='const', freq=500, phase=0, gain=0.1, length=0.1)

        def _body(self, cfg):
            self.pulse(ch=0, name='p', t=0)
    with pytest.raises(H.Abort, match='generators'):
        board.run(P(board.soc, reps=1, final_delay=1.0))
    assert 'load_bin_program' not in board.soc.calls
    with pytest.raises(H.Abort):
        board.allow(gens=[99])


# ------------------------------------------------------------------------------- harness pieces

def test_result_logic(tmp_path):
    args = H.parser('x', 'x\n', ('r31',), 'r31').parse_args(['--out', str(tmp_path)])
    r = H.Result('x', args)
    r.within('a', 1.05, 1.0, 0.1)
    r.check('info only', False, required=False)
    r.store('arr', np.arange(4))
    r.measure('np', np.float64(2.5))
    r.finish()
    assert r.status == 'PASS'
    r.within('b', 2.0, 1.0, 0.1)
    r.finish()
    assert r.status == 'FAIL' and 'b' in r.reason
    files = r.save(str(tmp_path))
    doc = json.load(open(files['json']))
    assert doc['measured']['np']['value'] == 2.5 and doc['raw_summary']['arr']['shape'] == [4]
    r2 = H.Result('y', args)
    r2.check('only info', True, required=False)
    r2.finish()
    assert r2.status == 'ERROR'


def test_image_files_checked(tmp_path):
    d = tmp_path / 'img'
    d.mkdir()
    (d / 'a.bit').write_bytes(b'bit')
    (d / 'a.hwh').write_bytes(b'hwh')
    entry = {'name': 'img', 'bit_sha256': H.sha256(str(d / 'a.bit')), 'hwh_sha256': H.sha256(str(d / 'a.hwh'))}
    bit, hwh = H.find_image_files(str(tmp_path), 'img')
    assert H.check_image_files(entry, bit, hwh)['bit_sha256'] == entry['bit_sha256']
    (d / 'a.hwh').write_bytes(b'other')
    with pytest.raises(H.Abort, match='hwh_sha256'):
        H.check_image_files(entry, bit, hwh)
    with pytest.raises(H.Abort):
        H.find_image_files(str(tmp_path), 'missing')


def test_images_in_manifest():
    for alias in H.IMAGES:
        e = H.manifest_entry(alias)
        assert e['uid'].startswith('0x') and len(e['bit_sha256']) == 64
    assert H.manifest_entry('sgb')['uid'] == '0x3C0EDC33'
    assert H.manifest_entry('r31')['uid'] == '0x22DB0931'
    assert H.manifest_entry('intclk')['uid'] == '0x81B0CE30'


def test_run_all_safe_dry(tmp_path):
    out = subprocess.run([sys.executable, os.path.join(BT, 'run_all.py'), '--safe', '--board', 'bare', '--dry-run',
                          '--yes', '--out', str(tmp_path), '--only', 't00_identify,t01_late_flag,t05_box_presence'],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    summ = [f for f in os.listdir(tmp_path) if f.startswith('run_all_')]
    doc = json.load(open(os.path.join(tmp_path, summ[0])))
    assert [s['status'] for s in doc['steps']] == ['PASS'] * 7


def test_run_all_plan():
    import run_all
    p = run_all.plan(types.SimpleNamespace(safe=True, board='bare', with_rate_override=False))
    names = [s[0] for s in p]
    assert 't04_sgb_vs_v6' not in names and 't09_rate_override' not in names and 't11_bias' not in names
    p = run_all.plan(types.SimpleNamespace(safe=False, board='box', with_rate_override=True))
    names = [s[0] for s in p]
    assert names[-1] == 't09_rate_override' and 't11_bias' in names and 't04_sgb_vs_v6' in names
    for s in SCRIPTS:
        assert os.path.exists(os.path.join(BT, s + '.py'))


# ------------------------------------------------------------------------------- fake against the real classes

# Imported in a separate process with the board-only modules stubbed (no pynq, xrfdc, xrfclk, libi2c or
# cffi on a PC), so the stubs cannot leak into other tests.
_INTROSPECT = r"""
import inspect, json, sys, types
class _Any(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith('__'):
            raise AttributeError(n)
        return 0
for name in ['pynq', 'pynq.overlay', 'pynq.buffer', 'pynq.lib', 'pynq.pl_server', 'xrfclk', 'xrfdc', 'cffi']:
    sys.modules[name] = _Any(name)
class Overlay: pass
class DefaultIP:
    def __init__(self, description): pass
class DefaultHierarchy:
    def __init__(self, description): pass
class RFdc:
    def __init__(self, *a, **k): pass
class FFI:
    def __init__(self, *a, **k): pass
    def __getattr__(self, n): return lambda *a, **k: None
for m in ('pynq', 'pynq.overlay'):
    sys.modules[m].Overlay, sys.modules[m].DefaultIP, sys.modules[m].DefaultHierarchy = Overlay, DefaultIP, DefaultHierarchy
sys.modules['xrfdc'].RFdc = RFdc
sys.modules['cffi'].FFI = FFI
import qick
bu = types.ModuleType('qick.board_utils')
bu.read_dac_avtt = bu.set_dac_avtt = bu.check_dac_avtt_control = lambda *a: 0
sys.modules['qick.board_utils'] = bu
import qick.qick as qq
import qick.drivers.tproc as tp
def params(cls):
    out = {}
    for n in dir(cls):
        f = getattr(cls, n, None)
        if callable(f):
            try:
                out[n] = [p for p in inspect.signature(f).parameters if p not in ('self', 'args', 'kwargs')]
            except (TypeError, ValueError):
                out[n] = None
    return out
doc = {'QickSoc': params(qq.QickSoc), 'RFDC': params(qq.RFDC), 'tproc': params(tp.Axis_QICK_Proc),
       'tproc_src': inspect.getsource(tp.Axis_QICK_Proc)}
try:
    import qick.rfboard as rb
    doc['RFQickSoc216V1'] = params(rb.RFQickSoc216V1)
except Exception as e:
    doc['RFQickSoc216V1'] = None
print(json.dumps(doc))
"""


@pytest.fixture(scope='module')
def real_classes():
    out = subprocess.run([sys.executable, '-c', _INTROSPECT], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def _params(fn):
    return [p for p in inspect.signature(fn).parameters if p not in ('self', 'args', 'kwargs')]


def test_fake_matches_real_classes(real_classes, tmp_path):
    qs, rfdc, tproc = real_classes['QickSoc'], real_classes['RFDC'], real_classes['tproc']
    # explicit fake methods: same names and parameter names as on the board
    for name in ('start_src', 'stop_tproc', 'clear_tproc_counter', 'start_tproc', 'get_tproc_counter',
                 'check_tproc_queues', 'read_mem', 'get_decimated', 'get_accumulated', 'start_readout', 'poll_data'):
        assert name in qs, name
        assert set(_params(getattr(bt_fake.FakeSoc, name))) <= set(qs[name]), name
    for name in ('clocks_locked', 'tile_states', 'configure_sample_rates', '_get_block', 'get_dac_curr',
                 'get_nyquist', 'get_mixer_freq'):
        assert name in rfdc, name
        assert set(_params(getattr(bt_fake.FakeRf, name))) <= set(rfdc[name]), name
    for name in ('stop', 'start', 'reset', 'get_start_src'):
        assert name in tproc, name
    assert "'queue_flags'" in real_classes['tproc_src'] and "'tproc_cfg'" in real_classes['tproc_src']
    rf = real_classes['RFQickSoc216V1']
    assert rf is not None, 'qick.rfboard did not import'
    for name in ('rfb_set_bias', 'rfb_get_bias'):
        assert set(_params(getattr(bt_fake.FakeSoc, name))) <= set(rf[name]), name
    # everything the programs reached through the recorder exists on QickSoc
    for script, image in (('t04_sgb_vs_v6', 'sgb'), ('t06_output_floor', 'r31'), ('t07_noise_floor', 'r31'),
                          ('t10_readout_timing', 'r31'), ('t01_late_flag', 'r31'), ('t00_identify', 'r31')):
        run(script, image, tmp=tmp_path)
    assert bt_fake.RECORDED
    missing = sorted(n for n in bt_fake.RECORDED if n not in qs)
    assert not missing, missing


# ------------------------------------------------------------------------------- mock configs against the images

BUILD = os.environ.get('QICK_BUILD_DIR', os.path.join(HERE, '..', '..', 'build'))


def _hwh_modules(path):
    root = ET.parse(path).getroot()
    mods = {}
    for m in root.findall('./MODULES/MODULE'):
        mods[m.get('FULLNAME').lstrip('/')] = {
            'type': m.get('MODTYPE'), 'rev': m.get('COREREVISION'),
            'params': {p.get('NAME'): p.get('VALUE') for p in m.findall('./PARAMETERS/PARAMETER')}}
    return mods


@pytest.mark.parametrize('alias', sorted(H.IMAGES))
def test_mock_matches_image(alias):
    name = H.IMAGES[alias]
    d = os.path.join(BUILD, name)
    if not os.path.isdir(d):
        pytest.skip('image %s not here (set QICK_BUILD_DIR)' % name)
    entry = H.manifest_entry(alias)
    bit, hwh = H.find_image_files(BUILD, name)
    H.check_image_files(entry, bit, hwh)               # the manifest matches the files he will load
    mods = _hwh_modules(hwh)
    cfg = json.load(open(os.path.join(BT, 'mock', 'soccfg_%s.json' % alias)))
    t = mods['qick_processor_0']
    assert t['rev'] == '31' == str(cfg['tprocs'][0]['revision'])
    assert int(t['params']['LATE_FLAG']) == 1 and cfg['tprocs'][0]['late_flags']
    assert int(t['params']['FIFO_GUARD']) == cfg['tprocs'][0]['fifo_guard'] == 8
    assert int(t['params']['TIME_SYNC_PERIOD']) == cfg['tprocs'][0]['time_sync_period']
    assert 'fw_uid_gpio' in mods and 'rfb_gate_gpio' in mods
    gen0 = 'axis_sg_b_v1_0' if alias == 'sgb' else None
    if gen0:
        p = mods[gen0]['params']
        assert mods[gen0]['type'] == cfg['gens'][0]['type'] == 'axis_sg_b_v1'
        assert p['COMPAT_HALF'] == '1' and p['EXTRA_LAT'] == '0' and 2 ** int(p['N']) * 16 == cfg['gens'][0]['maxlen']
        for i in (1, 2, 3):
            m = mods['axis_signal_gen_v6_%d' % i]
            assert m['type'] == cfg['gens'][i]['type'] and 2 ** int(m['params']['N']) * 16 == cfg['gens'][i]['maxlen']
    info = json.load(open(os.path.join(d, 'build.json')))
    assert info.get('uid', entry['uid']).upper() == entry['uid'].upper()
