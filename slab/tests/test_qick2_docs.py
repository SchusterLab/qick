"""The examples of QICK II's documentation (slab/docs/qick2/examples) run and give what the pages say."""
import importlib
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "..", "docs", "qick2")
GCC = os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin/riscv-none-elf-gcc")
pytestmark = pytest.mark.skipif(not os.path.exists(GCC), reason="no RISC-V GCC")


@pytest.fixture(scope="module", autouse=True)
def path():
    sys.path.insert(0, os.path.join(DOCS, "examples"))
    yield
    sys.path.pop(0)


def run(name):
    return importlib.import_module(name).main()


def test_measurements():
    r = run("measurements")
    assert abs(r["pi_gain"] / 0.08 - 1) < 0.03 and abs(r["t1_us"] / 40 - 1) < 0.15 and abs(r["ramsey_MHz"] / 0.5 - 1) < 0.02


def test_active_reset():
    r = run("active_reset")
    assert r["first"] > 0.85 and r["second"] < 0.12 and r["after"] < 0.06


def test_traces():
    r = run("traces")
    assert r["bins"] == 104 and abs(r["angle"]) < 5


def test_player_tables():
    assert run("player_tables") == (1000, 16, [1000] * 5 + [2000], [1000] * 5)


def test_feedback():
    bits, pulses, late = run("feedback")
    assert bits == [1, 0, 0, 1] and pulses == [1400, 1400 + 3 * 4000] and not late


def test_pages_build(tmp_path):
    """The site builds: every page there, no link or included file missing, the generated reference up to date with the code."""
    pytest.importorskip("markdown")
    sys.path.insert(0, DOCS)
    import build
    assert build.main([str(tmp_path / "site")]) == 0


def test_the_small_configuration_passes(tmp_path):
    """The example on the configuration page is accepted by the configurator."""
    import re
    sys.path.insert(0, os.path.join(HERE, "..", "..", "firmware", "qick2"))
    from q2cfg import schema
    text = open(os.path.join(DOCS, "configuration.md")).read().split("## A small example")[1].split("Complete files")[0]
    f = tmp_path / "small.toml"
    f.write_text("\n".join(re.findall(r"(?m)^    (.*)$", text)))                 # both blocks: with the trigger output
    c, _ = schema.normalize(schema.load(str(f)))
    assert len(c["triggers"]) == 1
