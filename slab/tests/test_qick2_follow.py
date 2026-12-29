"""Feedback during a measurement (q2_follow, [follow] loops): the option, the settings, the library's registers and the emulator.
The RTL against the exact model: slab/sim/qick2_follow/follow_bench.py (a loop alone) and firmware/qick2/sim/run_core.py (whole core)."""
import copy
import os
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
Q2 = os.path.join(REPO, "firmware", "qick2")
sys.path[:0] = [Q2, os.path.join(REPO, "qick_lib")]
from q2cfg import estimate, gen, schema  # noqa: E402
from qick.qick2 import follow as fo, top, top_emu, top_fake  # noqa: E402

GCC = os.path.exists(os.path.join(os.environ.get("GCC_BIN", os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin")),
                                  "riscv-none-elf-gcc"))


def raw():
    return schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-follow.toml"))


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    from q2cfg import deliver
    img = tmp_path_factory.mktemp("follow")
    c, _ = schema.normalize(raw())
    desc = gen.generate(c, str(img), uid=1)["desc"]
    if GCC:
        for p, extra in deliver.programs(desc, str(img)):
            if p == "s3_bits":
                deliver.build_program(desc, str(img), p, extra)
    return img, desc


def test_option():
    """Off, the hash, the HDL and the description are those of an image without it; on, the block is there; wrong settings are refused."""
    on, _ = schema.normalize(raw())
    r = raw()
    r["follow"]["loops"] = 0
    off, _ = schema.normalize(r)
    del r["follow"]
    without, _ = schema.normalize(r)
    assert off == without and gen.cfg_hash(off) == gen.cfg_hash(without) != gen.cfg_hash(on)
    a, b = gen.gen_core(off, gen.plan(off)), gen.gen_core(on, gen.plan(on))
    assert not any(x in a for x in ("q2_follow #", "FOLLOW", "fo_v", "fw_")) and "q2_follow #(.NK(2)" in b and b.count(".FOLLOW(1)") == 2
    for change, what in ((dict(loops=3), "0, 1 or 2"), (dict(loop=1), "loop"), (dict(loops=True), "0, 1 or 2")):
        r = raw()
        r["follow"] = change
        with pytest.raises(schema.ConfigErrors, match=what):
            schema.normalize(r)
    r = raw()
    del r["player"]["bits"]
    with pytest.raises(schema.ConfigErrors, match="bits = true"):
        schema.normalize(r)


STEER = dict(player=0, slot=3, u0=100, lo=-5, hi=30000)
ANSWER = dict(high=1000, low=-1000, bit=4)


@pytest.mark.parametrize("kw,what", [
    (dict(), "steer or answer"), (dict(steer=STEER, answer=ANSWER), "steer or answer"), (dict(steer=STEER, every=15), "every"),
    (dict(steer=dict(STEER, slot=8)), "slot"), (dict(steer=dict(STEER, u0=-6)), "lo <= u0"), (dict(steer=dict(STEER, gain=1)), "unknown"),
    (dict(steer=dict(STEER, ki=1 << 17)), "ki"), (dict(steer=dict(STEER, sh=32)), "sh"), (dict(steer=STEER, k=16), "k ="),
    (dict(steer=STEER, hold=5), "hold"), (dict(answer=dict(high=1, low=1, bit=0)), "low < high"), (dict(answer=dict(high=1, low=0)), "bit"),
    (dict(answer=dict(ANSWER, state_bit=4)), "different"), (dict(answer=dict(ANSWER, bit=16)), "0 to 15"), (dict(answer=dict(ANSWER, state_bit=5), hold=1 << 24), "hold"),
    (dict(answer=dict(high=1000, low=0, state_bit=1), hold=3), "hold"), (dict(answer=ANSWER, y0=1 << 27), "y0"), (dict(answer=ANSWER, tag=5, tag_mask=4), "tag")])
def test_settings_refused(kw, what):
    a = dict(dict(every=32, k=6, tag=1), **kw)
    with pytest.raises(ValueError, match=what):
        fo.settings(**a)


def test_registers(image):
    """follow_config writes the registers as q2_follow.sv lists them, CTRL last and off before anything changes."""
    img, desc = image
    q2 = top.Qick2Core(top_fake.FakeWindow(desc), desc)
    seen = []

    class Region:
        def write(self, off, v):
            seen.append((off, v))

        def read(self, off):
            return 0
    q2.regions["follow"] = Region()
    c = q2.follow_config(1, 0, 40, 7, 0x8000, tag_mask=0xC000, y0=-2, mix=(3, 1 << 31), quad=True,
                         steer=dict(player="readout", slot=2, u0=5, lo=-1, hi=9, sp=-7, kp=-3, ki=11, sh=13))
    assert all(o >= 0x80 for o, _ in seen) and seen[0] == (0x88, 0) and seen[-1] == (0x88, 1 | 2 | 1 << 4 | 1 << 5 | 7 << 8 | 13 << 24)
    r = {o - 0x80: v for o, v in seen}
    assert [r[4 * k] for k in range(3, 18)] == [1 | 2 << 8, 0x8000 | 0xC000 << 16, 39, 3, 1 << 31, 2 ** 32 - 2, 2 ** 32 - 7, (1 << 27) - 1, 2 ** 32 - (1 << 27),
                                               2 ** 32 - 3, 11, 5, 2 ** 32 - 1, 9, 0]
    assert c["readout"] == desc["readouts"][0]["name"] and c["player"] == 1
    seen.clear()
    with pytest.raises(RuntimeError, match="second=True"):    # the state bit passes q2_bits as a second bit
        q2.follow_config(0, 0, 16, 0, 1, answer=dict(high=8, low=-8, bit=3, state_bit=9))
    q2.bits_config(direct=[3, 9], second=True)
    seen.clear()
    q2.follow_config(0, 0, 16, 0, 1, answer=dict(high=8, low=-8, bit=3, state_bit=9, falling=True), hold=77)
    assert seen[-1] == (0x08, 1 | 4 | 8 | 1 << 6 | 3 << 12 | 9 << 16) and (0x44, 77) in seen
    with pytest.raises(ValueError, match="loop 2"):
        q2.follow_config(2, 0, 16, 0, 1, answer=ANSWER)
    seen.clear()
    q2.follow_off()
    assert seen == [(0x08, 0), (0x88, 0)]
    old = {k: v for k, v in desc.items() if k != "follow"}
    with pytest.raises(RuntimeError, match="no feedback loops"):
        top.Qick2Core(top_fake.FakeWindow(old), old).follow_config(0, 0, 16, 0, 1, answer=ANSWER)


def test_model():
    """The state alone tracks a level; crossings restart the filter and wait; the slot's value stays within its bounds."""
    x = np.repeat([0, 1000, 0, 1000], 400)
    c = fo.settings(20, 3, 0, answer=dict(high=700, low=300, state_bit=0))
    ups, fires = fo.run(c, x)
    s = [u[4] for u in ups]
    assert fires == 0 and sum(a != b for a, b in zip(s, s[1:])) == 3
    c = fo.settings(20, 3, 0, answer=dict(high=700, low=300, bit=0), hold=100)
    ups, fires = fo.run(c, x)
    assert fires == sum(u[3] for u in ups) == 8                  # after 10, 120, 230 and 340 samples of each 400 at the high level
    c = fo.settings(20, 3, 0, steer=dict(player=0, slot=0, u0=50, lo=10, hi=60, sp=500, ki=1 << 10, sh=12))
    v = [u[2] for u in fo.run(c, x)[0]]
    assert min(v) == 10 and max(v) == 60


def test_estimate():
    r = raw()
    with_, _ = schema.normalize(copy.deepcopy(r))
    assert any("feedback loops" in row for row in estimate.report(with_)[0].splitlines())
    del r["follow"]
    assert not any("feedback loops" in row for row in estimate.report(schema.normalize(r)[0])[0].splitlines())


def test_emulator_refuses(image):
    em = top_emu.Q2Emu(image[1])
    with pytest.raises(ValueError, match="loop 2"):
        em.follow(2, None)


@pytest.mark.skipif(not GCC, reason="no RISC-V GCC")
@pytest.mark.parametrize("fault", [None, "off", "law", "bits"])
def test_board_test(image, fault, tmp_path):
    """q2t26 on the emulator: it passes, and fails with every planted fault."""
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t26_follow.py"), "--image", str(image[0]), "--dry-run",
                        "--out", str(tmp_path)] + (["--dry-fault", fault] if fault else []), capture_output=True, text=True,
                       env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")), timeout=600)
    assert r.returncode == (1 if fault else 0), r.stdout[-3000:] + r.stderr[-2000:]
