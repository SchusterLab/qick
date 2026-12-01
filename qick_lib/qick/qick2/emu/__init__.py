"""Fast emulator of the QICK II sequencer (lab prototype). See slab/notes/qick2-emulator.md.

    from qick.qick2.emu import System
    s = System(); s.tone("q", tables); s.send(0, "q", Cmd.start(0)); res = s.run(10_000)
    res["q"].flags, res["q"].pulses(), res["q"].samples(env, t0, t1), res.measurements

Engines: ``backend.engine(tables)`` (C core when it compiles, else pure Python; identical
records), wrapped by ``macro.MacroEngine`` (closed-form loops)."""
from .system import System, SysResult, Window, Measurement  # noqa: F401
from . import backend  # noqa: F401
