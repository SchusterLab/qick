"""The qutrit Clifford group of q2t27_qutrit, its pulses and the board test's dry run."""
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path[:0] = [os.path.join(REPO, "slab", "board-tests", "qick2"), os.path.join(REPO, "qick_lib")]
import q2_qutrit as T  # noqa: E402


@pytest.fixture(scope="module")
def group():
    return T.Group()


def test_group(group):
    n = len(group.mats)
    assert n == 216 and sorted(group.mul[5]) == list(range(n)) and all(group.mul[k, group.inv[k]] == 0 for k in range(n))
    X = np.roll(np.eye(3), 1, axis=0)                        # Cliffords take shifts and clocks to shifts and clocks
    Z = np.diag([1, T.W3, T.W3 ** 2])
    paulis = {T.key(np.linalg.matrix_power(X, a) @ np.linalg.matrix_power(Z, b)) for a in range(3) for b in range(3)}
    assert len(paulis) == 9 and all(T.key(m @ p @ m.conj().T) in paulis for m in group.mats for p in (X, Z))
    a = np.abs(np.einsum("nii->n", group.mats)) ** 2          # a 2-design: the mean of |trace|^4 is 2
    assert abs(np.mean(a ** 2) - 2) < 1e-9


def test_pulses(group):
    """Every gate is its half pulses and a diagonal, so also for any unitary."""
    rng = np.random.default_rng(1)
    r = [np.linalg.qr(rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3)))[0] for _ in range(50)]
    for u in list(group.mats) + r:
        pulses, th = T.compile_gate(u)
        p = np.eye(3)
        for t, phi in pulses:
            p = T.half(t, phi) @ p
        assert len(pulses) <= 6 and T.key(np.diag(np.exp(1j * th)) @ p) == T.key(u)
    assert 4 < group.pulses < 6


def test_sequence_returns_to_g(group):
    """As played, with phases only: back to g. With a light shift that is not corrected it does not; corrected it does."""
    rng = np.random.default_rng(2)
    zero, s = np.zeros((2, 2)), np.array([[0.02, -0.05], [0.04, 0.01]])

    def end(seq, corrected, shifted):
        v, acc = np.array([1, 0, 0], complex), np.zeros(2)
        for t, ph in zip(*group.play(seq, corrected)):
            v = T.half(t, ph - acc[t]) @ v
            acc = acc + shifted[t]
        return abs(v[0]) ** 2
    q = [group.sequence(rng, 30) for _ in range(10)]
    assert min(end(x, zero, zero) for x in q) > 1 - 1e-9 and min(end(x, s, s) for x in q) > 1 - 1e-9
    q = [group.sequence(rng, 200) for _ in range(10)]
    assert np.mean([end(x, zero, s) for x in q]) < 0.9


# ------------------------------------------------------------------------------------------------ the board test
import json  # noqa: E402
import subprocess  # noqa: E402

Q2, BT = os.path.join(REPO, "firmware", "qick2"), os.path.join(REPO, "slab", "board-tests", "qick2")
needs_gcc = pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin/riscv-none-elf-gcc")), reason="no RISC-V GCC")


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    sys.path.insert(0, Q2)
    from q2cfg import gen, schema
    d = tmp_path_factory.mktemp("q") / "img"
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1-branch.toml")))
    gen.generate(c, str(d), uid=1)
    return str(d)


def dry(image, tmp_path, *args):
    r = subprocess.run([sys.executable, os.path.join(BT, "q2t27_qutrit.py"), "--image", image, "--dry-run", "--out", str(tmp_path / "o"), "--max-amp", "0.8", "--pi-amp", "0.3"]
                       + list(args), capture_output=True, text=True, timeout=900, env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
    js = sorted((tmp_path / "o").glob("q2t27*.json"))
    assert js, r.stdout[-3000:] + r.stderr[-3000:]
    return r.returncode, {c["name"]: c["ok"] for c in json.load(open(js[-1]))["checks"]}, r.stdout


SHIFT = ["--fake-shift", "0.5", "2", "-1.5", "-0.7"]


@needs_gcc
def test_benchmark(image, tmp_path):
    """With the light shifts put into the frames only decoherence is left, and the result is its calculated limit; the emulator plays the memory's pulses."""
    rc, ok, out = dry(image, tmp_path, *SHIFT, "--light-shift", *SHIFT[1:])
    assert rc == 0 and ok["emulator: with their phases"] and ok["planted: only decoherence, so the coherence limit comes back"], out[-3000:]


@needs_gcc
def test_tuning(image, tmp_path):
    """Four phases and two amplitudes, all wrong, found together."""
    rc, ok, out = dry(image, tmp_path, *SHIFT, "--fake-amp", "1.015", "0.985", "--tune", *"ge_ge ge_ef ef_ge ef_ef amp_ge amp_ef".split())
    assert rc == 0 and sum(k.startswith("planted") for k in ok) == 6, out[-3000:]


@needs_gcc
@pytest.mark.parametrize("fault", ["frame", "recovery", "missing"])
def test_faults(image, tmp_path, fault):
    rc, ok, out = dry(image, tmp_path, "--seqs", "10", "--shots", "100", "--dry-fault", fault)
    assert rc == 1 and not ok["every sequence in the memory brings g back to g"], out[-3000:]


def test_product():
    """The fast product of a sequence equals the pulses one by one."""
    rng = np.random.default_rng(5)
    for n in (0, 1, 2, 7, 64, 101):
        t, phi, u = rng.integers(0, 2, n), rng.uniform(-9, 9, n), np.eye(3)
        for a, b in zip(t, phi):
            u = T.half(a, b) @ u
        assert np.allclose(T.product(t, phi), u, atol=1e-10)
