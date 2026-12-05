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
           't10_readout_timing', 't11_bias', 't12_zero_crossing', 'box_session']
import bt_box  # noqa: E402

# A site file for the offline runs: illustrative values only, not any real box's (the real one is
# git-ignored, README "Site file").
TEST_SITE = {
    'box': 'test box', 'server_unit': 'test-qick-server.service', 'stock_bit': '/nonexistent/stock.bit',
    'feedlines': {'A': {'chip': 'a', 'dac': '00', 'adc': '20'}, 'B': {'chip': 'b', 'dac': '01', 'adc': '22'},
                  'C': {'chip': 'c', 'dac': '02', 'adc': '21'}},
    'default_feedline': 'A',
    'level': {'dbm_at_chip_at_gain1': [-100.0, -98.0], 'reference_rfout_att_dB': [6, 0],
              'fridge_input_to_chip_dB': 60.0},
    'operating_point': {'rfout_att_dB': [6, 0], 'rfin_att_dB': 30, 'adc_dsa_dB': 20, 'gain_max': 0.5},
    'compression_gain': 0.3,
    'exclude_MHz': [[2000, 4000], [5900, 7100]],
    'image_sum_MHz': 9584.64,
    'sweep_MHz': [7600, 8100, 51],
}


@pytest.fixture(autouse=True)
def site_file(tmp_path_factory, monkeypatch):
    path = str(tmp_path_factory.mktemp('site') / 'site.json')
    with open(path, 'w') as f:
        json.dump(TEST_SITE, f)
    monkeypatch.setenv('BOARD_TEST_SITE', path)
    return path


# arguments that keep the dry runs short; every script also gets --dry-run --yes --out
FAST = {
    't04_sgb_vs_v6': ['--nf', '5', '--reloads', '1', '--reps', '5'],
    't06_output_floor': ['--gains', '0,1,4,16,64,1024,4096,16384', '--reps', '200', '--repeats-at-zero', '3'],
    't10_readout_timing': ['--stream-seconds', '0.01', '--fb-max-ns', '120', '--fb-step', '4', '--fb-repeats', '2'],
    't05_box_presence': ['--expect', 'bare'],
    't12_zero_crossing': ['--reps', '200', '--zeros', '3', '--small', '1,2,4,8,16,32', '--large', '1024,4096,16384',
                          '--amps', '16,64,256,4096', '--sq-levels', '8,32'],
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
    ('t12_zero_crossing', 'r31', []), ('t12_zero_crossing', 'sgb', ['--parts', 'all', '--gen', '0']),
    ('t12_zero_crossing', 'sgb', ['--parts', 'dc', '--dc-gen', '2', '--dc-readback', 'adc']),
    ('t12_zero_crossing', 'sgb', ['--parts', 'dc', '--dc-gen', '2']),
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


def session(step, tmp, fake='box', extra=()):
    import box_session
    code = box_session.main([step, '--stock-bit', 'stock.bit', '--dry-run', '--yes', '--out', str(tmp),
                             '--fake', fake] + list(extra))
    files = sorted(f for f in os.listdir(tmp) if f.startswith('session_' + step) and f.endswith('.json'))
    with open(os.path.join(tmp, files[-1])) as f:
        return code, json.load(f)


def fake_box(tmp):
    with open(os.path.join(tmp, 'fake_box.json')) as f:
        return json.load(f)


def test_box_parts(tmp_path):
    code, doc = session('start', tmp_path)
    assert doc['status'] == 'PASS', doc['reason']
    code, doc = run('t05_box_presence', 'r31', ['--expect', 'box', '--toggle-gate'], fake='box', tmp=tmp_path)
    assert doc['status'] == 'PASS', doc['reason']
    code, doc = run('t11_bias', 'r31', ['--scope', '--bias-outputs-free'], fake='box', tmp=tmp_path)
    assert doc['status'] == 'PASS', doc['reason']


def test_box_needs_a_session_record(tmp_path):
    """On a box, a lab image stops right after the UID check unless box_session start ran first."""
    code, doc = run('t00_identify', 'r31', fake='fridge', tmp=tmp_path)
    assert doc['status'] == 'ABORT' and 'box_session' in doc['reason']


def test_t11_refuses_without_free_bias_outputs(tmp_path):
    session('start', tmp_path)
    code, doc = run('t11_bias', 'r31', [], fake='box', tmp=tmp_path)
    assert doc['status'] == 'ABORT' and '--bias-outputs-free' in doc['reason']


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


# ------------------------------------------------------------------------------- QICK box and the fridge path

FRIDGE = ['--board', 'box', '--path', 'fridge']
FRIDGE_FAST = {
    't04_sgb_vs_v6': ['--nf', '5', '--reps', '40'],
    't06_output_floor': ['--gains', '0,1,2,4,8,16,32,256,512,1024,2048,4096', '--repeats-at-zero', '3'],
    't10_readout_timing': [],
}


def test_fridge_session(tmp_path):
    """start -> t04, t10, t06 through the fridge -> end: every step passes, the box ends as it began,
    and nothing ever wrote a bias DAC or the bias switch."""
    code, doc = session('start', tmp_path, 'fridge')
    assert doc['status'] == 'PASS', doc['reason']
    start = json.load(open(os.path.join(tmp_path, [f for f in os.listdir(tmp_path) if f.startswith('box_start_')][0])))
    assert all(c['outputs'] & 3 == 0 for c in start['after_safe']['cards']['adc'].values() if c['kind'] == 'RF In')
    for script, fast in FRIDGE_FAST.items():
        code, doc = run(script, None, FRIDGE + fast, fake='fridge', tmp=tmp_path)
        assert doc['status'] == 'PASS', (script, doc['reason'], failed(doc))
        path = doc['measured']['path']['value']
        assert min(abs(path['freq_MHz'] - r) for r in bt_fake.RESONATORS) > 10
        assert path['nqz'] == 2 and abs(path['delay_us'] - bt_fake.FRIDGE_US) < 0.01
        names = [c['name'] for c in doc['checks']]
        assert any(n.startswith('box back to the state found') for n in names)
        assert 'path: a drive with +/-6 dB steps linear within 0.3 dB (not compressed)' in names
        assert path['gain'] == 0.1 and path['feedline'] == 'A'
        # at or below the operating point: gain_max 0.5 at 6+0 dB, the higher calibration
        assert abs(doc['measured']['drive: cap at the chip']['value'] - (-98.0 + 20 * np.log10(0.5))) < 1e-9
        assert doc['measured']['drive: estimated power of the +6 dB step at the chip']['value'] < -98 - 6
        assert abs(doc['measured']['drive: cap at the fridge input']['value']
                   - doc['measured']['drive: cap at the chip']['value'] - 60.0) < 1e-9
        for f in [path['freq_MHz'], 9584.64 - path['freq_MHz']]:
            assert not any(lo <= f <= hi for lo, hi in TEST_SITE['exclude_MHz'])
    code, doc = session('end', tmp_path, 'fridge')
    assert doc['status'] == 'PASS', (doc['reason'], failed(doc))
    box = fake_box(tmp_path)
    assert box['bias_writes'] == [] and box['switch_writes'] == []
    # the measurement's state is back: amplifiers on, RF-ADC attenuators as found
    assert box['out']["('adc', 2)"] == 3 and box['dsa'] == {'20': 20.0, '22': 20.0, '10': 20.0}


LINEAR = 'path: a drive with +/-6 dB steps linear within 0.3 dB (not compressed)'
BAD_FRIDGE = [
    ('t04_sgb_vs_v6', 'fridge+sgb_no_delay', [], 'FAIL', 'extra delay of B (phase slope)'),
    ('t04_sgb_vs_v6', 'fridge+sgb_half', [], 'FAIL', 'amplitude B/v6 (mean over frequency)'),
    ('t06_output_floor', 'fridge+notflat', [], 'ERROR', None),
    # above the operating point without the flag: refused before anything is written
    ('t04_sgb_vs_v6', 'fridge', ['--drive-gain', '0.3'], 'ABORT', None),
    ('t04_sgb_vs_v6', 'fridge', ['--max-chip-dbm', '-90'], 'ABORT', None),
    ('t04_sgb_vs_v6', 'fridge', ['--rfout-att', '3,0'], 'ABORT', None),
    ('t10_readout_timing', 'fridge', ['--rfin-att', '20'], 'ABORT', None),
    # a test tone or its image in an excluded band
    ('t04_sgb_vs_v6', 'fridge', ['--fridge-freq', '6012.5'], 'ABORT', None),
    ('t04_sgb_vs_v6', 'fridge', ['--fridge-freq', '5700'], 'ABORT', None),
    ('t04_sgb_vs_v6', 'fridge', ['--fridge-freq', '7802.3'], 'ERROR', 'path: no resonance within 10 MHz of the test frequency'),
    ('t04_sgb_vs_v6', 'fridge', ['--fridge-freq', '6012.5', '--allow-band'], 'ERROR',
     'path: no resonance within 10 MHz of the test frequency'),
    # the RF In card compresses at low attenuation: no drive is linear
    ('t10_readout_timing', 'fridge', ['--rfin-att', '20', '--above-operating-point'], 'ERROR', LINEAR),
    ('t10_readout_timing', 'fridge', ['--feedline', 'C'], 'ABORT', None),
]


@pytest.mark.parametrize('script,fake,extra,status,check', BAD_FRIDGE,
                         ids=['%s-%s-%d' % (b[0], b[1], i) for i, b in enumerate(BAD_FRIDGE)])
def test_fridge_catches(script, fake, extra, status, check, tmp_path):
    session('start', tmp_path, fake.split('+')[0])
    before = fake_box(tmp_path)
    code, doc = run(script, None, FRIDGE + FRIDGE_FAST[script] + extra, fake=fake, tmp=tmp_path)
    assert doc['status'] == status, (doc['reason'], failed(doc))
    if check is not None:
        assert check in failed(doc)
    after = fake_box(tmp_path)
    assert after['bias_writes'] == [] and after['switch_writes'] == []
    if status == 'ABORT':                 # refused before anything was written
        assert after['att'] == before['att'] and after['out'] == before['out']
    else:                                 # the restore ran however the test ended
        assert after['out'] == before['out'] and after['filt'] == before['filt']
        assert "box back to the state found at test start (readable settings: filters, amplifier and rail pins, " \
               "RF-ADC attenuators)" in [c['name'] for c in doc['checks'] if c['ok']]


def test_compression_picks_the_highest_linear_drive(tmp_path):
    """The receive chain compresses early: the check steps the drive down and the test uses the highest
    drive that passes instead of stopping."""
    session('start', tmp_path, 'fridge')
    code, doc = run('t10_readout_timing', None, FRIDGE, fake='fridge+compressed', tmp=tmp_path)
    assert doc['status'] == 'PASS', (doc['reason'], failed(doc))
    path = doc['measured']['path']['value']
    tried = doc['measured']['path: compression search (gain, +6 dB step, -6 dB step)']['value']
    assert [t['linear'] for t in tried] == [False] * (len(tried) - 1) + [True] and len(tried) > 1
    assert path['gain'] == tried[-1]['gain'] < 0.1
    assert doc['measured']['path: drive used (highest linear)']['value'] == path['gain']


def test_feedline_b_with_its_own_readout(tmp_path):
    session('start', tmp_path, 'fridge')
    code, doc = run('t10_readout_timing', None, FRIDGE + ['--feedline', 'B'], fake='fridge', tmp=tmp_path)
    # the fake's feedline runs from any generator to any RF In readout; the channels follow the site file
    assert doc['measured']['feedline']['value'] == {'name': 'B', 'gen': 1, 'readout': 1, 'dac': '01', 'adc': '22'}


def test_t04_swap_is_the_default(tmp_path):
    import t04_sgb_vs_v6
    p = H.parser('t04_sgb_vs_v6', t04_sgb_vs_v6.__doc__, ('sgb',), 'sgb')
    t04_sgb_vs_v6.add_args(p)
    assert p.parse_args(['--board', 'box', '--path', 'fridge']).cabling == 'swap'


def test_site_template(site_file):
    with open(os.path.join(BT, 'site.template.json')) as f:
        text = f.read()
    tpl = json.loads(text)
    assert all(k in tpl for k in bt_box.SITE_REQUIRED)
    with pytest.raises(H.Abort, match='not filled in'):
        bt_box.load_site(types.SimpleNamespace(site=os.path.join(BT, 'site.template.json')))
    with pytest.raises(H.Abort, match='no site file'):
        bt_box.load_site(types.SimpleNamespace(site=os.path.join(BT, 'no-such-site.json')))
    assert bt_box.load_site(types.SimpleNamespace(site=None))['_path'] == site_file
    with open(os.path.join(BT, '.gitignore')) as f:
        assert 'site.json' in f.read().split()
    # nothing site-specific committed: no numbers in the template's values
    def numbers(x):
        if isinstance(x, dict):
            return [n for k, v in x.items() if k != 'default_feedline' for n in numbers(v)]
        if isinstance(x, list):
            return [n for v in x for n in numbers(v)]
        return [x] if isinstance(x, (int, float)) and not isinstance(x, bool) else []
    assert numbers(tpl) == []


def test_frequency_exclusions():
    cfg = bt_fake.FakeSoc.for_image('r31').get_cfg()
    site = TEST_SITE
    assert bt_box.excluded(site, cfg, 0, 6600.0)                  # resonator band
    assert bt_box.excluded(site, cfg, 0, 3000.0)                  # qubit band
    assert 'image' in bt_box.excluded(site, cfg, 0, 5700.0)       # image 3884.6 in 2000-4000
    assert 'image' in bt_box.excluded(site, cfg, 0, 7400.0)       # image 2184.6 in 2000-4000
    assert bt_box.excluded(site, cfg, 0, 7700.0) is None          # image 1884.6
    assert bt_box.excluded(site, cfg, 0, 5300.0) is None          # image 4284.6


def test_name_server_never_counted(capsys, tmp_path):
    import box_session
    assert box_session.is_name_server('python3 -m Pyro4.naming -n 0.0.0.0 -p 8888')
    assert box_session.is_name_server('/usr/bin/pyro5-ns')
    assert not box_session.is_name_server('python3 -m qick.pyro')
    assert box_session.other_qick_processes({'box'}) == []
    src = open(os.path.join(BT, 'box_session.py')).read() + open(os.path.join(BT, 'bt_box.py')).read()
    import re
    assert re.findall(r"\['systemctl', '([a-z-]+)'", src) == ['is-active']
    assert 'os.kill' not in src and 'import signal' not in src


def test_session_refuses_running_server(tmp_path):
    code, doc = session('start', tmp_path, 'box+server')
    assert doc['status'] == 'ABORT' and 'systemctl stop test-qick-server.service' in doc['reason']


def test_end_prints_the_reminder(tmp_path, capsys):
    session('start', tmp_path, 'box')
    capsys.readouterr()
    code, doc = session('end', tmp_path, 'box')
    out = capsys.readouterr().out
    assert doc['status'] == 'PASS'
    assert out.rstrip().endswith('The measurement side must restart its engine and re-apply attenuators and '
                                 'filters itself.')


def test_scripts_parse_as_python38():
    import ast
    for fn in sorted(os.listdir(BT)):
        if fn.endswith('.py'):
            with open(os.path.join(BT, fn)) as f:
                ast.parse(f.read(), fn, feature_version=(3, 8))


def test_session_refuses_nonzero_bias(tmp_path):
    code, doc = session('start', tmp_path, 'box+bias')
    assert doc['status'] == 'ABORT' and 'nonzero' in doc['reason']
    assert not bt_box.session_files(str(tmp_path))
    assert fake_box(tmp_path)['out']["('adc', 2)"] == 3          # refused before the safe-for-load writes
    code, doc = session('start', tmp_path, 'box+bias', ['--allow-nonzero-bias'])
    assert doc['status'] == 'PASS'
    code, doc = run('t10_readout_timing', None, FRIDGE, fake='fridge+bias', tmp=tmp_path)
    assert doc['status'] == 'PASS', (doc['reason'], failed(doc))
    box = fake_box(tmp_path)
    assert box['bias_writes'] == [] and box['bias'][3] != bt_fake.ZERO_V


def test_session_refuses_other_processes(tmp_path):
    code, doc = session('start', tmp_path, 'box+others')
    assert doc['status'] == 'ABORT' and 'other processes' in doc['reason']
    code, doc = session('start', tmp_path, 'box+others', ['--others-ok'])
    assert doc['status'] == 'PASS'


def test_fridge_needs_box_and_session(tmp_path):
    code, doc = run('t06_output_floor', None, ['--path', 'fridge'], fake='good', tmp=tmp_path)
    assert doc['status'] == 'ABORT' and '--board box' in doc['reason']


def test_gain_cap_enforced(tmp_path):
    args = H.parser('x', 'x\n', ('r31',), 'r31').parse_args(['--dry-run', '--out', str(tmp_path)])
    res = H.Result('x', args)
    board = H.Board.open(args, res, ('r31',))
    board.allow(gens=[1], ros=[0])
    board.gain_cap = 0.1
    ok = bt_box.tone_program(board.soc, 1, 0, 6600.0, 0.1, 0.1, 1.0, 0.5, 0.5, 2)
    board.check_prog(ok)
    with pytest.raises(H.Abort, match='above the cap'):
        board.check_prog(bt_box.tone_program(board.soc, 1, 0, 6600.0, 0.11, 0.1, 1.0, 0.5, 0.5, 2))
    with pytest.raises(H.Abort, match='reload'):
        board.reload()


def test_filter_registers():
    for h, l in [(None, None), (26, None), (25, 33), (0, 63), (None, 35)]:
        sw, f = bt_box.encode_filter(h, l)
        assert bt_box.decode_filter(sw, f) == {'hpf': h, 'lpf': l}
    assert bt_box.encode_filter(26, None) == (0xD0, 0xA0)
    assert bt_box.parse_filter('keep') is None and bt_box.parse_filter('bypass') == (0xC0, 0)


def test_power_estimate():
    import argparse
    p = argparse.ArgumentParser()
    bt_box.add_path_args(p)
    a = p.parse_args([])
    bt_box.operating_defaults(a, TEST_SITE)
    assert a.rfout_att == '6,0' and a.rfin_att == 30 and a.dsa == 20 and a.dsa_min == 20
    assert bt_box.chip_dbm(TEST_SITE, a, 1.0) == -98.0                       # the higher calibration
    assert abs(bt_box.chip_dbm(TEST_SITE, a, 0.1) - (-118.0)) < 1e-9
    g = bt_box.gain_at_chip_dbm(TEST_SITE, a, -110.0)
    assert abs(bt_box.chip_dbm(TEST_SITE, a, g) + 110.0) < 1e-9
    a.rfout_att = '25,30'
    assert abs(bt_box.chip_dbm(TEST_SITE, a, 1.0) - (-98.0 - 49)) < 1e-9
    assert bt_box.fridge_input_dbm(TEST_SITE, -120.0) == -60.0


def test_offline_driver_loader_leaves_no_stubs():
    before = set(sys.modules)
    hw = bt_box.hardware()
    assert hw.BiasDAC11001.REGS['DAC_DATA_REG'] == 0x01
    for m in ('qick.ip', 'qick.ipq_pynq_utils.ipq_pynq_utils', 'pynq', 'pynq.overlay'):
        assert (m in sys.modules) == (m in before), m


def test_run_all_box_plan():
    import run_all
    p = run_all.plan(types.SimpleNamespace(safe=False, board='box', path='fridge', with_rate_override=True,
                                           bias_outputs_free=False))
    assert ('t04_sgb_vs_v6', 'sgb') in [(s[0], s[1]) for s in p]
    assert not [s for s in p if s[1] == 'intclk' or s[0] in ('t07_noise_floor', 't08_clock_plan',
                                                             't09_rate_override', 't11_bias')]
    p = run_all.plan(types.SimpleNamespace(safe=True, board='box', path='loopback', with_rate_override=False,
                                           bias_outputs_free=False))
    assert not [s for s in p if '--path' in s[2]]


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
    p = run_all.plan(types.SimpleNamespace(safe=True, board='bare', path='loopback', with_rate_override=False))
    names = [s[0] for s in p]
    assert 't04_sgb_vs_v6' not in names and 't09_rate_override' not in names and 't11_bias' not in names
    p = run_all.plan(types.SimpleNamespace(safe=False, board='bare', path='loopback', with_rate_override=True))
    names = [s[0] for s in p]
    assert names[-1] == 't09_rate_override' and 't04_sgb_vs_v6' in names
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
bu.read_dac_avtt = bu.set_dac_avtt = lambda *a: 0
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
import qick.drivers.hardware as hw
doc['spi'] = params(hw.spi)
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
    for name in ('get_adc_attenuator', 'set_adc_attenuator'):
        assert name in rfdc and set(_params(getattr(bt_fake.FakeRf, name))) <= set(rfdc[name]), name
    assert set(_params(bt_fake.FakeSoc.clear_interrupts)) <= set(qs['clear_interrupts'])
    for name in ('config', 'en_level', 'send_receive_m'):
        assert set(_params(getattr(bt_fake.FakeSpiIP, name))) <= set(real_classes['spi'][name]), name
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


# ------------------------------------------------------------------------------- t12 verdicts

def verdict(doc, name):
    for ln in doc['measured']['verdicts']['value']:
        if ln.startswith(name):
            return ln[34:].split()[0]
    raise KeyError(name)


@pytest.mark.parametrize('fake,expect', [
    ('good', {'H1 static mid-scale step': 'consistent', 'H2 glitch at each crossing': 'contradicted',
              'H4 decoder (mid-scale cells)': 'yes', 'H5 ADC side': 'excluded',
              'H7 low bits (truncate + per-bit)': 'contradicted'}),
    ('glitch', {'H1 static mid-scale step': 'contradicted', 'H2 glitch at each crossing': 'consistent'}),
    ('adcside', {'H5 ADC side': 'yes', 'H1 static mid-scale step': 'contradicted'}),
    ('lowbits', {'H7 low bits (truncate + per-bit)': 'consistent', 'H1 static mid-scale step': 'contradicted',
                   'H2 glitch at each crossing': 'contradicted', 'H4 decoder (mid-scale cells)': 'no'}),
])
def test_t12_verdicts_follow_the_cause(fake, expect, tmp_path):
    """The fake's three causes of the floor (static step, crossing glitch, ADC side) each give their verdict."""
    code, doc = run('t12_zero_crossing', 'sgb', ['--parts', 'transfer,decoder,freq,adc'], fake=fake, tmp=tmp_path)
    for name, v in expect.items():
        assert verdict(doc, name) == v, (name, doc['measured']['verdicts']['value'])


def test_t12_zc_parts_skip_without_the_stage(tmp_path):
    code, doc = run('t12_zero_crossing', 'sgb', ['--parts', 'offset,dither,square'], tmp=tmp_path)
    assert sum('needs the zc image' in n for n in doc['notes']) == 3


def test_t12_pairs_and_dither_fix_on_the_zc_image(tmp_path):
    """zc image, low-bits fake: the largest code-pair error is the mid-scale carry, then the 3-bit carries;
    the per-bit patterns come back; the gated RPDF dither fix removes the floor."""
    import bt_fake
    import bt_harness as H
    if 'zc' not in H.IMAGES:
        pytest.skip('the zc image is not in the manifest yet')
    code, doc = run('t12_zero_crossing', 'zc', ['--parts', 'transfer,ditherfix,pairs', '--gen', '0', '--pair-range=-12,12',
                                                '--wide', '1,4,16', '--bits', '8'], fake='lowbits', tmp=tmp_path)
    m = doc['measured']
    worst = m['pairs: largest adjacent-pair errors (pair: |e(c+1)-e(c)|, angle)']['value']
    assert list(worst)[0] == '-1/0' and ('7/8' in worst or '-9/-8' in worst), worst
    total = -sum(bt_fake.LOWBITS_DW)
    assert abs(worst['-1/0'][0] - total) < 5 and abs(worst['-1/0'][1] - bt_fake.LOWBITS_ROT_DEG) < 5, worst
    bits = m['pairs: per-bit pattern errors (code hi against 0: |error| 16-bit units, angle)']['value']
    assert abs(bits['255'][0] - total) < 5, bits
    assert verdict(doc, '   zc dither fix (RPDF, gated)') == 'removes', m['verdicts']['value']
