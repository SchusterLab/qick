"""Mutation check of the QICK II configurator's checks: every problem the configurator can report
(each p.append in q2cfg/schema.py, and each warning) is removed in turn from a copy, and
test_qick2_top.py's check tests must then fail. A mutant that survives is a check no test exercises.

    python3 slab/tests/qick2_top_mutants.py
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(REPO, "firmware", "qick2")


def targets(src):
    """(first line, last line) of every p.append(...) / w.append(...) statement."""
    out = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            f = node.value.func
            if isinstance(f, ast.Attribute) and f.attr == "append" and isinstance(f.value, ast.Name) \
                    and f.value.id in ("p", "w"):
                out.append((node.lineno, node.end_lineno))
    return sorted(out)


def main():
    path = os.path.join(SRC, "q2cfg", "schema.py")
    src = open(path).read()
    lines = src.split("\n")
    tg = targets(src)
    survived = []
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, "qick2")
        shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__"))
        for a, b in tg:
            m = list(lines)
            ind = len(m[a - 1]) - len(m[a - 1].lstrip())
            m[a - 1] = " " * ind + "pass  # mutant"
            for k in range(a, b):
                m[k] = ""
            open(os.path.join(dst, "q2cfg", "schema.py"), "w").write("\n".join(m))
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                os.path.join(HERE, "test_qick2_top.py"), "-k", "check_fires or not_a_table or warning or good"],
                               capture_output=True, text=True, env=dict(os.environ, Q2_DIR=dst))
            killed = r.returncode != 0
            print(f"line {a:4d}: {'killed' if killed else 'SURVIVED'}  {lines[a - 1].strip()[:80]}")
            if not killed:
                survived.append(a)
    print(f"{len(tg)} mutants, {len(tg) - len(survived)} killed, survived at lines {survived}")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
