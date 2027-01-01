"""Experiments on QICK II, for people and agents: templates, a small language, a simulator.

    from qick.qick2 import experiments as ex
    setup = ex.Setup.load('my-setup.json')
    r = ex.rabi(setup.q1, top=0.15).run()

``ex.templates()`` lists what there is. ``print(setup.q1.pi().sync().measure().times())`` shows when things play.
Next to this file: README.md (start here), AGENTS.md (for agents), guide.md, reference.md."""
from .core import GHz, MHz, Program, ProgramError, Pulse, Setup, Swept, const, flat_top, gauss, kHz, ms, ns, shaped, sweep, us   # noqa: F401
from .fits import Fit   # noqa: F401
from .library import *   # noqa: F401,F403
from .library import templates   # noqa: F401
from .results import Experiment, Result, experiment, load   # noqa: F401
from .runners import Board, Labdev, RunError, Simulator   # noqa: F401
