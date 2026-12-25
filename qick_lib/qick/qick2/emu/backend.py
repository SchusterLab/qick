"""Choice of engine: the compiled core (C, through ctypes) when it is available and the
configuration fits 64-bit arithmetic, else the pure-Python engine. Both give identical
records (tested). ``QICK_EMU_BACKEND=py`` or ``=c`` forces one."""
from __future__ import annotations

import os

from ..player_emu import Tables


def available() -> dict:
    """Which engines can run here, and why not."""
    from . import engine_c
    ok, why = engine_c.available()
    return {"py": (True, ""), "c": (ok, why)}


def engine(tables: Tables, backend: str = "auto", macro: bool = True):
    """An engine for ``tables``: backend 'auto', 'c' or 'py'; ``macro`` adds closed-form
    loops (``qick.qick2.emu.macro``)."""
    if tables.cfg.ledger:
        raise ValueError("the fast engines have no phase frames with rates (Cfg.ledger): backend='ref'")
    want = os.environ.get("QICK_EMU_BACKEND", backend) if backend == "auto" else backend
    if want in ("auto", "c"):
        from . import engine_c
        ok, why = engine_c.available()
        fits = ok and engine_c.fits(tables)
        if fits:
            e = engine_c.Engine(tables)
        elif want == "c":
            raise RuntimeError(f"compiled core not usable: {why or 'configuration exceeds 64 bits'}")
        else:
            from .engine_py import Engine
            e = Engine(tables)
    elif want == "py":
        from .engine_py import Engine
        e = Engine(tables)
    else:
        raise ValueError(backend)
    if macro:
        from .macro import MacroEngine
        return MacroEngine(e)
    return e
