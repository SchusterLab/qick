"""Regenerate the SystemVerilog package from the timing description.

    python gen_timing.py          # writes qick2_timing_pkg.sv next to this script
    python gen_timing.py --check  # exit 1 if the file is out of date

The package (``qick2_timing_pkg``) carries every tone-player parameter of
``qick_lib/qick/qick2/qick2_timing.json``. The RTL does not import it yet (see
slab/notes/qick2-emulator.md, "Timing description"); slab/tests/test_qick2_timing.py
checks the RTL's parameter defaults against the same file.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "qick_lib"))
from qick.qick2.timing import sv_package  # noqa: E402

OUT = os.path.join(HERE, "qick2_timing_pkg.sv")

if __name__ == "__main__":
    text = sv_package()
    if "--check" in sys.argv:
        ok = os.path.exists(OUT) and open(OUT).read() == text
        print("up to date" if ok else "out of date: run gen_timing.py")
        sys.exit(0 if ok else 1)
    open(OUT, "w").write(text)
    print("wrote", OUT)
