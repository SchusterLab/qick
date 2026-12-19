"""Off-board, Vivado-free tests for slab/riscq-check/checklib.py (config checks, RFDC hwh
check, bitstream comparison).

Run:  .venv/bin/python -m pytest slab/tests/test_riscq_check.py
"""
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "riscq-check"))
import checklib  # noqa: E402

POLICY = json.load(open(os.path.join(HERE, "..", "riscq-check", "bf1-policy.json")))

CFG_4Q = {"name": "bf1-4q-safe", "qubit_num": 4, "dac_num": 16, "adc_num": 16,
          "dac_map": [[3, 0], [8, 0], [9, 0], [11, 0]], "adc_map": [8, 8, 8, 8],
          "dsp_freq_hz": 500000000.0}


def results(cfg):
    checks, _, _ = checklib.config_checks(cfg, POLICY)
    return {c["name"]: c["pass"] for c in checks}


def test_good_config_passes():
    assert all(results(CFG_4Q).values())


def test_forbidden_dac_fails():
    for bad in (1, 2, 4, 5, 6, 7, 10):
        cfg = dict(CFG_4Q, dac_map=[[3, 0], [bad, 0], [9, 0], [11, 0]])
        assert results(cfg)["config_dac_map"] is False, bad


def test_forbidden_readout_dac_fails():
    cfg = dict(CFG_4Q, dac_map=[[3, 10], [8, 10], [9, 10], [11, 10]])
    assert results(cfg)["config_dac_map"] is False


def test_adc_tile_policy():
    assert results(dict(CFG_4Q, adc_map=[4, 5, 11, 8]))["config_adc_map"] is True
    assert results(dict(CFG_4Q, adc_map=[0, 8, 8, 8]))["config_adc_map"] is False   # tile 224
    assert results(dict(CFG_4Q, adc_map=[12, 8, 8, 8]))["config_adc_map"] is False  # tile 227


def test_rate_and_counts():
    assert results(dict(CFG_4Q, dsp_freq_hz=491.52e6))["config_rates"] is False
    assert results(dict(CFG_4Q, qubit_num=5))["config_counts"] is False


def hwh(params):
    ps = "".join(f'<PARAMETER NAME="{k}" VALUE="{v}"/>' for k, v in params.items())
    return (f'<EDKSYSTEM><MODULES><MODULE INSTANCE="rf_data_converter" MODTYPE="usp_rf_data_converter" '
            f'VLNV="xilinx.com:ip:usp_rf_data_converter:2.6"><PARAMETERS>{ps}</PARAMETERS></MODULE>'
            f'</MODULES></EDKSYSTEM>').encode()


def rfdc_ok_params():
    p = {}
    for kind, fs in (("DAC", "8.000"), ("ADC", "2.000")):
        for t in range(4):
            p[f"C_{kind}{t}_Enable"] = "1"
            p[f"C_{kind}{t}_Sampling_Rate"] = fs
            p[f"C_{kind}{t}_PLL_Enable"] = "true" if t == 2 else "false"
            p[f"C_{kind}{t}_Refclk_Freq"] = "500.000" if t == 2 else ("8000.000" if kind == "DAC" else "2000.000")
    return p


def test_rfdc_check():
    assert checklib.rfdc_check(hwh(rfdc_ok_params()), POLICY)["pass"]
    p = rfdc_ok_params()
    p["C_DAC2_Refclk_Freq"] = "245.760"
    assert not checklib.rfdc_check(hwh(p), POLICY)["pass"]
    p = rfdc_ok_params()
    p["C_ADC1_Enable"] = "0"
    assert not checklib.rfdc_check(hwh(p), POLICY)["pass"]


def write_bit(path, date, payload):
    def field(k, s):
        b = s.encode() + b"\0"
        return k.encode() + struct.pack(">H", len(b)) + b
    head = struct.pack(">H", 9) + b"\x0f\xf0" * 4 + b"\0" + struct.pack(">H", 1)
    body = (field("a", "top;UserID=0XFFFFFFFF;Version=2024.1") + field("b", "xczu49dr-ffvf1760-2-e")
            + field("c", date) + field("d", "00:00:00") + b"e" + struct.pack(">I", len(payload)) + payload)
    open(path, "wb").write(head + body)


def test_bitcmp(tmp_path):
    a, b, c = (str(tmp_path / n) for n in ("a.bit", "b.bit", "c.bit"))
    write_bit(a, "2026/12/14", b"\xaa\x99\x55\x66" + b"x" * 100)
    write_bit(b, "2026/12/16", b"\xaa\x99\x55\x66" + b"x" * 100)
    write_bit(c, "2026/12/16", b"\xaa\x99\x55\x66" + b"y" * 100)
    assert checklib.bitcmp(a, b) == 0
    assert checklib.bitcmp(a, c) == 1


def test_policy_version_list():
    # the BF1 policy accepts several Vivado versions; the Tcl gets them as a list
    tcl = checklib.policy_tcl(POLICY)
    assert "set P(vivado_version) {2024.1 2026.2}" in tcl
    one = dict(POLICY, vivado_version="2024.1")
    assert "set P(vivado_version) {2024.1}" in checklib.policy_tcl(one)
