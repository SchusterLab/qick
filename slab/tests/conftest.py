"""Shared pytest settings for slab/tests: the ``long`` marker (long differential runs),
skipped unless selected with ``-m long`` or QICK_EMU_LONG=1."""
import os

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "long: long differential runs (select with -m long)")


def pytest_collection_modifyitems(config, items):
    if os.environ.get("QICK_EMU_LONG") == "1" or "long" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="long run: select with -m long or QICK_EMU_LONG=1")
    for it in items:
        if "long" in it.keywords:
            it.add_marker(skip)
