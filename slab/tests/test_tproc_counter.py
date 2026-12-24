"""QickSoc.get_tproc_counter() never reports more shots than were taken when a register read is torn."""
import ast
import os
import types

SRC = os.path.join(os.path.dirname(__file__), "..", "..", "qick_lib", "qick", "qick.py")


def load():
    """The method alone: qick.py needs pynq to import."""
    tree = ast.parse(open(SRC).read())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "get_tproc_counter")
    ns = {}
    exec(compile(ast.Module([fn], []), SRC, "exec"), ns)
    return ns["get_tproc_counter"]


class Tproc:
    def __init__(self, reads):
        self.reads, self.read_sel = iter(reads), 0

    @property
    def axi_r_dt1(self):
        assert self.read_sel == 1
        return next(self.reads)


def count(*reads):
    return load()(types.SimpleNamespace(TPROC_VERSION=2, tproc=Tproc(reads)), addr=1)


def test_torn_reads():
    assert count(100, 100) == 100
    assert count(103, 100) == 100        # torn high while stepping 99 -> 100
    assert count(99, 103) == 99
    assert count(96, 100) == 96          # torn low: the caller polls again
