"""Off-board tests for qick.freqplan (frequency planning from a saved board description).

The fixture is firmware/testbench/qick_testbench/soccfg.json: today's ZCU216 clocks
(DAC tile 0 at 9584.64 MS/s, ADC at 2457.6 MS/s), one full-speed generator and one
readout. Extra channels are added to copies of it where a test needs them.

Run:  .venv/bin/python -m pytest slab/tests
"""
import ast
import copy
import json
import math
import os
import random
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'qick_lib'))

from qick import QickConfig  # noqa: E402
from qick import freqplan as fp  # noqa: E402

CFG_PATH = os.path.join(ROOT, 'firmware', 'testbench', 'qick_testbench', 'soccfg.json')
SRC = os.path.join(ROOT, 'qick_lib', 'qick', 'freqplan.py')
FS_DAC, FS_ADC = 9584.64, 2457.6


def cfg():
    with open(CFG_PATH) as f:
        return json.load(f)


def with_int_gen(c, datapath=1):
    """Add an interpolated generator with a mixer on DAC tile 2 (as on the stock design)."""
    g = copy.deepcopy(c['gens'][0])
    g.update(type='axis_sg_int4_v2', dac='20', fs=6881.28, fs_mult=56, fs_div=2, interpolation=4,
             f_dds=1720.32, fdds_div=8, f_fabric=430.08, has_mixer=True)
    c['gens'].append(g)
    c['rf']['dacs']['20']['datapath'] = datapath
    return c


def kinds(issues):
    return set(i['kind'] for i in issues)


# --- exact arithmetic -------------------------------------------------------

def test_fold():
    assert fp.fold(422.8, FS_ADC) == (422.8, 1, False)
    d, z, inv = fp.fold(6950, FS_ADC)
    assert d == pytest.approx(422.8) and z == 6 and inv
    assert fp.fold(FS_ADC, FS_ADC)[0] == 0


def test_measured_alias_example():
    """ADC at 2457.6 MS/s: 6950 MHz appears at 422.8 MHz, and so do 5338.0 and 7795.6 MHz."""
    a = fp.ro_aliases(QickConfig(cfg()), 0, 6950, fmax=9000)
    assert a['f_digital'] == pytest.approx(422.8)
    fs = [x['f'] for x in a['aliases']]
    assert fs == pytest.approx([422.8, 2034.8, 2880.4, 4492.4, 5338.0, 6950.0, 7795.6])
    assert [x['is_input'] for x in a['aliases']].count(True) == 1
    for x in fs:
        assert fp.fold(x, FS_ADC)[0] == pytest.approx(422.8)
    # with a band: each alias becomes [f - bw/2, f + bw/2]
    b = fp.ro_aliases(cfg(), 0, 6950, fmin=5000, fmax=8000, bw=20)
    assert [v for x in b['aliases'] for v in (x['lo'], x['hi'])] == pytest.approx(
        [5328.0, 5348.0, 6940.0, 6960.0, 7785.6, 7805.6])


def test_interleave_spurs_of_a_tone():
    a = fp.ro_aliases(cfg(), 0, 6950)
    s = {round(x['f_digital'], 3): x['kind'] for x in a['ilv_spurs']}
    assert s[614.4] == 'offset' and s[1228.8] == 'offset'              # k fs/4
    assert s[round(614.4 - 422.8, 3)] == 'gain/timing'                 # fs/4 - f
    assert s[round(614.4 + 422.8, 3)] == 'gain/timing'                 # fs/4 + f


def test_dac_response():
    assert fp.dac_response(0, FS_DAC, 1) == 1
    assert fp.dac_response(FS_DAC, FS_DAC, 1) == pytest.approx(0, abs=1e-12)
    assert fp.dac_response(FS_DAC, FS_DAC, 2) == pytest.approx(2 / math.pi)  # mix-mode at fs
    assert fp.dac_response(0, FS_DAC, 2) == 0


def test_gen_images_full_speed():
    r = fp.gen_images(cfg(), 0, 1000)
    assert r['zone'] == 1 and r['nqz'] == 1 and r['mode'] == 'normal' and r['f_digital'] == 1000
    img = {round(i['f'], 3): i for i in r['images']}
    assert set(img) == {round(FS_DAC - 1000, 3)}          # FS_DAC + 1000 is above fmax = 10000
    assert round(FS_DAC + 1000, 3) in set(round(i['f'], 3) for i in fp.gen_images(cfg(), 0, 1000, fmax=11000)['images'])
    i = img[round(FS_DAC - 1000, 3)]
    ref = 20 * math.log10(abs(math.sin(math.pi * (FS_DAC - 1000) / FS_DAC) / (math.pi * (FS_DAC - 1000) / FS_DAC))
                          / (math.sin(math.pi * 1000 / FS_DAC) / (math.pi * 1000 / FS_DAC)))
    assert i['level_db'] == pytest.approx(ref, abs=0.05) and i['kind'] == 'nyquist' and i['zone'] == 2
    # zone 2 picks mix-mode, and the zone-1 image is its mirror
    r = fp.gen_images(cfg(), 0, 6950)
    assert r['mode'] == 'mix-mode' and r['f_digital'] == pytest.approx(FS_DAC - 6950)
    assert r['images'][0]['f'] == pytest.approx(FS_DAC - 6950)


def test_gen_images_interpolated():
    c = with_int_gen(cfg())
    r = fp.gen_images(c, 1, 5000, mixer_freq=4800, fmax=12000)
    assert r['dds_offset'] == pytest.approx(200)
    interp = sorted(i['f'] for i in r['images'] if i['kind'] == 'interpolation')
    # f + j fs/4 mod fs (j = 1, 2, 3), placed in zone 2 (3440.64-6881.28 MHz) of the 6881.28 MS/s DAC:
    # f + fs/4 = 6720.32; f + fs/2 = 8440.64 -> 5321.92; f - fs/4 = 3279.68 is in zone 1 -> 3601.6
    assert interp == pytest.approx([3601.6, 5321.92, 6720.32])
    for x in interp:
        d = fp.fold(x, 6881.28)[0]
        assert any(abs(d - fp.fold(5000 + j * 1720.32, 6881.28)[0]) < 1e-6 for j in (1, 2, 3))


# --- check_freq ---------------------------------------------------------------

def test_near_adc_edge():
    iss = fp.check_freq(cfg(), 7372.8 - 20, ro_ch=0)
    edge = [i for i in iss if i['kind'] == 'nyquist_edge']
    assert edge and edge[0]['severity'] == 'warning' and edge[0]['exact']
    assert edge[0]['where'] == pytest.approx(7372.8) and edge[0]['distance'] == pytest.approx(20)
    assert 'ADC Nyquist edge at 7372.80' in edge[0]['reason']
    assert iss[0]['severity'] == 'warning'  # worst first


def test_clean_frequency():
    assert fp.check_freq(cfg(), 7190, gen_ch=0, ro_ch=0) == []


def test_dac_image_crossing():
    """At f = fs_dac/2 + fs_adc/2 the DAC image fs_dac - f folds onto the tone's own alias."""
    f = FS_DAC / 2 + FS_ADC / 2
    assert fp.fold(FS_DAC - f, FS_ADC)[0] == pytest.approx(fp.fold(f, FS_ADC)[0])
    iss = [i for i in fp.check_freq(cfg(), f + 3, gen_ch=0, ro_ch=0) if i['kind'] == 'image_in_readout']
    assert iss and iss[0]['where'] == pytest.approx(f) and iss[0]['distance'] == pytest.approx(3)
    assert '%.1f' % (FS_DAC - f) in iss[0]['reason']
    # not flagged without a readout
    assert 'image_in_readout' not in kinds(fp.check_freq(cfg(), f, gen_ch=0))


def test_locked_images_are_info():
    """With fs_dac = 4 fs_adc (the clock-study family) the image fs_dac - f always lands on the
    readout frequency: reported as info, not counted as bad."""
    c = cfg()
    c['readouts'][0]['fs'] = FS_DAC / 4
    iss = fp.check_freq(c, 6500, gen_ch=0, ro_ch=0)
    locked = [i for i in iss if i['kind'] == 'image_locked']
    assert locked and locked[0]['severity'] == 'info' and locked[0]['where'] == pytest.approx(FS_DAC - 6500)
    assert all('image_locked' not in r['kinds'] for r in fp.bad_ranges(c, 5000, 8500, 0, 0))
    assert any('image_locked' in r['kinds'] for r in fp.bad_ranges(c, 5000, 8500, 0, 0, min_severity='info'))


def test_drive_into_readout():
    """A drive at 5338.0 MHz folds onto a readout at 6950 MHz; so does a drive whose DAC image does."""
    c = cfg()
    iss = fp.check_freq(c, 5338.0, gen_ch=0, ro_ch=0, ro_freq=6950)
    assert 'alias_in_readout' in kinds(iss)
    f_img = FS_DAC - 5338.0           # the image of this drive is at 5338.0
    assert 'image_in_readout' in kinds(fp.check_freq(c, f_img, gen_ch=0, ro_ch=0, ro_freq=6950))
    # problems of the readout frequency itself are reported too
    iss = fp.check_freq(c, 3000, gen_ch=0, ro_ch=0, ro_freq=7372.8 - 5)
    assert any(i['kind'] == 'nyquist_edge' and i['reason'].startswith('readout at') for i in iss)


def test_dac_limits():
    c = with_int_gen(cfg())
    iss = fp.check_freq(c, 5500, gen_ch=1, mixer_freq=4800)
    assert kinds(iss) == {'interp_rolloff'}                     # 0.8 * 860.16 < 700 < 860.16
    assert 'dds_range' in kinds(fp.check_freq(c, 5700, gen_ch=1, mixer_freq=4800))
    assert 'dds_range' not in kinds(fp.check_freq(c, 5700, gen_ch=1))   # no mixer given: not checked
    assert 'dac_mode' in kinds(fp.check_freq(c, 6000, gen_ch=0, nqz=1))
    assert 'dac_range' in kinds(fp.check_freq(c, FS_DAC + 200, gen_ch=0))
    c = with_int_gen(cfg(), datapath=3)                         # IMR high-pass: 0.30-0.45 fs
    assert 'dac_range' in kinds(fp.check_freq(c, 0.2 * 6881.28, gen_ch=1))
    assert 'dac_range' not in kinds(fp.check_freq(c, 0.4 * 6881.28, gen_ch=1))
    with pytest.raises(TypeError):
        fp.check_freq(c, 5000, gen_ch=0, margin=3)


# --- bad_ranges, describe, compare_plans --------------------------------------

def test_merging():
    c = cfg()
    # with a narrow edge margin the interleaving coincidence at the edge is kept, and the two merge
    rs = fp.bad_ranges(c, 7300, 7450, ro_ch=0, edge_margin=5, spur_margin=10, harm_max=0)
    assert len(rs) == 1
    assert (rs[0]['lo'], rs[0]['hi']) == pytest.approx((7362.8, 7382.8))
    assert set(rs[0]['kinds']) == {'nyquist_edge', 'adc_interleave'} and rs[0]['severity'] == 'warning'
    # sorted, disjoint, clipped
    rs = fp.bad_ranges(c, 5000, 8500, 0, 0)
    assert rs[0]['lo'] >= 5000 and rs[-1]['hi'] <= 8500
    for a, b in zip(rs, rs[1:]):
        assert a['hi'] < b['lo']
    assert 0 < fp.clean_fraction(rs, 5000, 8500) < 1


def test_ranges_agree_with_check_freq():
    c = cfg()
    rs = fp.bad_ranges(c, 50, 9000, 0, 0)
    rnd = random.Random(1)
    for _ in range(400):
        f = rnd.uniform(50, 9000)
        bad = any(r['lo'] <= f <= r['hi'] for r in rs)
        iss = [i for i in fp.check_freq(c, f, 0, 0) if i['severity'] != 'info']
        assert bad == bool(iss), f


def test_describe():
    lines = fp.describe(cfg(), 5000, 8500, gen_ch=0, ro_ch=0).splitlines()
    first = lines[0]
    assert first.startswith('5000-8500 MHz on gen 0 / ro 0: ') and '% clean' in first
    assert 'ignoring estimated spurs' in first
    # default: only exact-arithmetic ranges listed, estimated spurs counted in one line
    body = lines[1:-1]
    assert body and all(x.startswith('  avoid ') and ('[warning]' in x or '[error]' in x) for x in body)
    assert any('ADC Nyquist edge 7372.8' in x for x in body)
    n = sum(1 for r in fp.bad_ranges(cfg(), 5000, 8500, 0, 0) if r['severity'] == 'caution')
    assert lines[-1] == '  plus %d estimated spur locations (caution); describe(..., detail=True) lists them' % n
    full = fp.describe(cfg(), 5000, 8500, gen_ch=0, ro_ch=0, detail=True, max_lines=3).splitlines()
    assert len(full) == 5 and 'more ranges' in full[-1]


def test_exact_only_and_harmonic_order():
    c = cfg()
    f = 6950                         # 7.3 MHz from the 430.08 MHz clock's alias: an estimate
    assert kinds(fp.check_freq(c, f, 0, 0)) == {'clock_spur'}
    assert fp.check_freq(c, f, 0, 0, estimates=False) == []
    assert all(r['severity'] != 'caution' for r in fp.bad_ranges(c, 5000, 8500, 0, 0, estimates=False))
    # harmonics counted to order 5 by default; harm_order=0 counts all up to harm_max
    near = 3 * FS_ADC - 13 * 200 + 2       # alias of the 13th harmonic of the 200 MHz clock
    assert 'clock_spur' not in kinds(fp.check_freq(c, near, ro_ch=0, ilv=1))
    assert 'clock_spur' in kinds(fp.check_freq(c, near, ro_ch=0, ilv=1, harm_order=0))
    assert 'clock_spur' in kinds(fp.check_freq(c, 5 * 200 + 2, gen_ch=0))
    assert 'clock_spur' not in kinds(fp.check_freq(c, 7 * 200 + 2, gen_ch=0))


def test_compare_plans():
    c = cfg()
    before = json.dumps(c, sort_keys=True)
    rows = fp.compare_plans(c, [6950, 7190, 7372.8], {'N39': 1, 'N37': 37 / 39, 'N38': 38 / 39}, gen_ch=0, ro_ch=0)
    assert json.dumps(c, sort_keys=True) == before          # the input is not modified
    assert [r['f'] for r in rows] == [6950, 7190, 7372.8]
    assert 'N39' in rows[1]['clean'] and 'N39' not in rows[2]['clean']
    for r in rows:
        assert set(r['issues']) == {'N39', 'N37', 'N38'}
        assert all((not r['issues'][n]) == (n in r['clean']) for n in r['issues'])
    # a factor scales the ADC: N37 puts the edge 3/2 fs at 7372.8 * 37/39
    assert 'nyquist_edge' in fp.compare_plans(c, [7372.8 * 37 / 39], {'N37': 37 / 39}, ro_ch=0)[0]['issues']['N37']


def test_round_trip_saved_config(tmp_path):
    """QickConfig from a JSON file and the plain dict give the same, JSON-serialisable, results."""
    p = tmp_path / 'soccfg.json'
    p.write_text(json.dumps(cfg()))
    qc = QickConfig(str(p))
    for f in (500, 6021.12, 6950, 7350):
        a = fp.check_freq(qc, f, gen_ch=0, ro_ch=0)
        assert a == fp.check_freq(cfg(), f, gen_ch=0, ro_ch=0)
        json.dumps(a)
    out = [fp.gen_images(qc, 0, 6950), fp.ro_aliases(qc, 0, 6950), fp.bad_ranges(qc, 5000, 8500, 0, 0),
           fp.compare_plans(qc, [6950], {'a': 1, 'b': 0.95}, 0, 0)]
    assert json.loads(json.dumps(out)) == out


def test_source_is_py38_and_stdlib():
    src = open(SRC).read()
    ast.parse(src, feature_version=(3, 8))
    mods = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            mods |= set(a.name.split('.')[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mods.add((node.module or '').split('.')[0])
    assert mods <= {'copy', 'math', 'fractions', 'numpy'}, mods
