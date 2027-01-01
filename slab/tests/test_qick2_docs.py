"""The pages that come with qick.qick2.experiments: every example runs, in order, and the reference is what the code says."""
import contextlib
import io
import os
import re
import sys
import warnings

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "..", "qick_lib"), os.path.join(HERE, "..", "tools")]
plt = pytest.importorskip("matplotlib.pyplot")
pytest.importorskip("scipy")
from test_qick2_cal import pytestmark                                            # noqa: E402,F401
DOCS = os.path.join(HERE, "..", "..", "qick_lib", "qick", "qick2", "experiments")


@pytest.mark.parametrize("page", ["README.md", "AGENTS.md", "guide.md"])
def test_every_example_runs(page):
    plt.switch_backend("Agg")
    names = {}
    for kind, code in re.findall(r"```(python[^\n]*)\n(.*?)```", open(os.path.join(DOCS, page)).read(), re.S):
        with contextlib.redirect_stdout(io.StringIO()), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if "errors" in kind:
                for line in code.strip().splitlines():
                    with pytest.raises(ValueError):
                        exec(line, names)
            else:
                exec(compile(code, page, "exec"), names)
        plt.close("all")


def test_the_reference_is_current():
    import qick2_reference
    assert open(os.path.join(DOCS, "reference.md")).read() == qick2_reference.page()


def test_links_lead_somewhere():
    for page in ("README.md", "AGENTS.md", "guide.md", "reference.md"):
        for to in re.findall(r"\]\(([^)#:]+)\)", open(os.path.join(DOCS, page)).read()):
            assert os.path.exists(os.path.join(DOCS, to)), (page, to)
