"""board_utils finds the ZCU216 port expander's GPIO chip by label, not by number (a board with
PYNQ 2.7 / kernel 5.4 has it at /dev/gpiochip1, where the library wrote /dev/gpiochip2 and died
after the bitstream was loaded)."""
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))

# pmbus and sensors need the board's libi2c / lm-sensors: stand-ins, so the package imports here
import types  # noqa: E402
for _m, _names in (("pmbus", ["pmbus_set_vout"]), ("sensors", ["read_dac_avtt", "print_sensors", "read_sensor"])):
    _mod = types.ModuleType("qick.board_utils." + _m)
    for _n in _names:
        setattr(_mod, _n, lambda *a, **k: None)
    sys.modules.setdefault("qick.board_utils." + _m, _mod)
from qick.board_utils import gpio  # noqa: E402
import qick.board_utils as bu  # noqa: E402


def _devdir(tmp_path, labels, monkeypatch):
    for name in labels:
        (tmp_path / name).write_text("")
    (tmp_path / "ttyPS0").write_text("")
    monkeypatch.setattr(gpio, "gpiochip_label", lambda p: labels[os.path.basename(p)])
    return str(tmp_path)


def test_find_by_label(tmp_path, monkeypatch):
    d = _devdir(tmp_path, {"gpiochip0": "zynqmp_gpio", "gpiochip1": "0-0020", "gpiochip2": "0-0021"}, monkeypatch)
    assert gpio.find_gpiochip("0-0020", devdir=d) == os.path.join(d, "gpiochip1")


def test_missing_label_names_what_was_found(tmp_path, monkeypatch):
    d = _devdir(tmp_path, {"gpiochip0": "zynqmp_gpio"}, monkeypatch)
    with pytest.raises(FileNotFoundError) as e:
        gpio.find_gpiochip("0-0020", devdir=d)
    assert "gpiochip0 [zynqmp_gpio]" in str(e.value)


def test_avtt_check_fails_before_any_write(monkeypatch):
    monkeypatch.setenv("BOARD", "ZCU216")
    def nochip(label, devdir="/dev"):
        raise FileNotFoundError("no GPIO chip labelled %r" % label)
    monkeypatch.setattr(bu, "find_gpiochip", nochip)
    writes = []
    monkeypatch.setattr(bu, "write_gpio", lambda *a: writes.append(a))
    with pytest.raises(FileNotFoundError):
        bu.check_dac_avtt_control()
    with pytest.raises(FileNotFoundError):
        bu.set_dac_avtt(3.0)
    assert writes == []
