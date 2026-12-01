"""q2cfg: the QICK II firmware configurator (slab/notes/qick2-top.md).

One declarative configuration file per build -> checked, estimated, and turned into the
top-level design, constraints, address map, build script and the library's description.
Command line: firmware/qick2/q2.py {check, estimate, schema, generate}.
"""
from .schema import load, normalize, ConfigErrors, schema_text, SCHEMA, SCHEMA_VERSION  # noqa: F401
