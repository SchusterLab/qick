"""Decimation filter for the QICK II decimated complex stream (slab/notes/qick2-avgcap.md).

Chain: mix at the full ADC rate (8 lanes per R clock, as the readout), then a CIC of
order K decimating by 8 (one complex sample per R clock), then a Kaiser-window FIR of
L taps decimating by 3 (one complex sample per 3 R clocks: 89.6 MS/s at N = 35,
99.84 MS/s at N = 39). Frequencies scale with the plan; printed for N = 35.

Printed per (K, L): passband droop over |f| <= 0.4 fs_out, and the worst response at
|f| >= 0.6 fs_out (anything there that folds into the passband): alias rejection.
An ideal floating-point model (coefficients not quantised): a design estimate.
Run with numpy: python3 decim_filter.py
"""
import numpy as np

FS = 2150.4e6
OUT = FS / 24
PB, SB = 0.4 * OUT, 0.6 * OUT


def kaiser_lp(L, fc, fs, beta):
    n = np.arange(L) - (L - 1) / 2
    h = np.sinc(2 * fc / fs * n) * np.kaiser(L, beta)
    return h / h.sum()


def response(K, L, beta, nf=200001):
    f = np.linspace(-FS / 2, FS / 2, nf)
    w = 2 * np.pi * f / FS
    # CIC order K, 8 samples: (sum_{m<8} z^-m / 8)^K at the input rate
    num = np.sin(4 * w)
    den = 8 * np.sin(w / 2)
    hc = np.where(np.abs(den) < 1e-12, 1.0, num / np.where(np.abs(den) < 1e-12, 1, den)) ** K
    h = kaiser_lp(L, (PB + SB) / 2, FS / 8, beta)
    hf = np.abs(np.exp(-1j * np.outer(8 * w, np.arange(L))) @ h)  # FIR at fs/8
    H = np.abs(hc) * hf
    pb = np.abs(f) <= PB
    sb = np.abs(f) >= SB
    droop = 20 * np.log10(H[pb].min() / H[np.argmin(np.abs(f))])
    rej = 20 * np.log10(H[sb].max() / H[np.argmin(np.abs(f))])
    return droop, rej


if __name__ == "__main__":
    print(f"fs_out {OUT/1e6:.2f} MS/s, passband +-{PB/1e6:.2f} MHz, stopband from {SB/1e6:.2f} MHz")
    for K in (1, 2, 3, 4):
        for L, beta in ((24, 6.0), (36, 7.0), (48, 8.0), (60, 8.5)):
            d, r = response(K, L, beta, nf=40001)
            print(f"CIC order {K}, FIR {L:2d} taps (beta {beta}): droop {d:6.2f} dB, alias rejection {r:7.1f} dB")
