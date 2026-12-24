"""The DDR4 benchmark's board script, run without a board (slab/board-tests/qick2/q2ddr_bench.py)."""
import glob
import json
import os
import subprocess
import sys

import pytest

SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'board-tests', 'qick2', 'q2ddr_bench.py')


def run(tmp_path, *extra):
    p = subprocess.run([sys.executable, SCRIPT, '--image', str(tmp_path / 'img'), '--out', str(tmp_path), '--dry-run', *extra],
                       capture_output=True, text=True, timeout=120)
    return p, json.load(open(glob.glob(str(tmp_path / '*.json'))[0]))


def test_dry_run(tmp_path):
    p, d = run(tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert d['status'] == 'PASS' and len(d['measured']['runs']['value']) > 100


@pytest.mark.parametrize('part', ['latency', 'soak'])
def test_data_error_fails(tmp_path, part):
    p, d = run(tmp_path, '--fake-error', '--only', part)
    assert p.returncode == 1 and d['status'] == 'FAIL'
