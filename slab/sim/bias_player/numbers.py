#!/usr/bin/env python3
"""Arithmetic behind slab/notes/qick2-bias-realtime.md (no board, stdlib only).

Inputs and where they come from:
  DAC11001A data sheet (TI SLASEL0B): 32-bit frame, SCLK <= 50 MHz (DVDD >= 4.5 V,
      IOVDD >= 2.7 V), SYNC high >= 50 ns, 1 nV-s code-change glitch.
  QICK box main-board schematic, sheet 4 (2024-08-02): +-10 V span, DG469 (3.6 ohm
      on, Vishay 71470), 49.9 ohm series and 1.0 uF to ground at each bias SMA.
  qick_rf216_v2.hwh (public image): bias_spi C_SCK_RATIO 16 on a 100 MHz clock.
  Lab notes: tProc timing clock 430.08 MHz.
Assumed: slot of 36 SCLK periods (32 data + 4 framing); amplifier output current.
"""
import math

LSB = 20.0 / 2**20                    # V, +-10 V span
R = 49.9 + 3.6                        # ohm, series resistor + DG469 on-resistance
C = 1.0e-6                            # F
tau = R * C
fc = 1 / (2 * math.pi * tau)
T_CLK = 430.08e6                      # tProc timing clock

print(f"LSB = {LSB*1e6:.2f} uV; output RC tau = {tau*1e6:.1f} us, corner = {fc:.0f} Hz "
      f"(high-impedance load); 49.9 ohm alone: {1/(2*math.pi*49.9e-6):.0f} Hz")
print(f"settling of a 1 V step to 1 LSB through the RC: {tau*math.log(1/LSB)*1e3:.2f} ms; "
      f"10 V step: {tau*math.log(10/LSB)*1e3:.2f} ms")
for imax in (0.01, 0.02, 0.03):
    print(f"  if the amplifier delivers {imax*1e3:.0f} mA into the 1 uF: max slope "
          f"{imax/C/1e3:.0f} V/ms, 20 V full-scale ramp >= {20/(imax/C)*1e3:.1f} ms")

print("\nShared bus: slot = 36 SCLK periods; 8 DAC slots (+1 service slot)")
print(f"{'SCLK MHz':>9} {'div':>4} {'slot us':>8} {'bus kfr/s':>10} {'8 slots: kHz/DAC':>17} "
      f"{'9 slots: kHz/DAC':>17} {'grid us (9)':>12}")
for name, sclk, div in (("today", 100e6/16, None), ("", T_CLK/16, 16), ("", T_CLK/12, 12),
                        ("", T_CLK/10, 10)):
    slot = 36 / sclk
    print(f"{sclk/1e6:9.3f} {str(div or '-'):>4} {slot*1e6:8.3f} {1/slot/1e3:10.1f} "
          f"{1/(8*slot)/1e3:17.2f} {1/(9*slot)/1e3:17.2f} {9*slot*1e6:12.3f} {name}")
print(f"today, one frame on the wire: {32/(100e6/16)*1e6:.2f} us")

# Staircase ramp: error vs ideal ramp is a sawtooth of peak-to-peak step d at f_u;
# fundamental d/pi, attenuated by the first-order RC.
def ripple(rate, fu):
    d = rate / fu
    a1 = d / math.pi / math.sqrt(1 + (fu / fc) ** 2)
    return d, a1

fu = 1 / (9 * 36 / (T_CLK / 16))
print(f"\nRamps at {fu/1e3:.2f} kHz per DAC (26.88 MHz SCLK, 9-slot cycle):")
print(f"{'rate':>12} {'step (LSB)':>11} {'ripple at f_u, at SMA':>22} {'lag (tau*rate)':>15}")
for label, rate in (("1 uV/s", 1e-6), ("1 mV/s", 1e-3), ("1 V/s", 1.0), ("100 V/s", 100.0),
                    ("1 V/ms", 1e3), ("10 V/ms", 1e4), ("20 V/ms", 2e4)):
    d, a1 = ripple(rate, fu)
    print(f"{label:>12} {d/LSB:11.4g} {a1*1e6:19.3g} uV {tau*rate*1e3:12.4g} mV")
F = 24
print(f"rate resolution with {F} fractional bits: {LSB*fu/2**F*1e9:.3g} nV/s")

# Glitch: 1 nV-s per update, periodic at f_u -> line at f_u of at most 2*A*f_u before
# the RC (upper bound: all area in one sign), times the RC attenuation.
for fu_ in (fu, 1 / (36 / (T_CLK / 16))):
    line = 2 * 1e-9 * fu_
    att = 1 / math.sqrt(1 + (fu_ / fc) ** 2)
    print(f"glitch line at {fu_/1e3:.1f} kHz: <= {line*1e6:.0f} uV before RC, "
          f"<= {line*att*1e6:.2f} uV ({line*att/LSB:.2f} LSB) at SMA")

# Raster: triangle line of N points at line rate f_line needs N*2*f_line updates.
print("\nTriangle (up-down) raster through the 2.97 kHz RC: fundamental gain and phase lag")
for fl in (10, 100, 300, 1e3, 3e3, 1e4, 1e5):
    g = 1 / math.sqrt(1 + (fl / fc) ** 2)
    ph = math.degrees(math.atan(fl / fc))
    print(f"  line rate {fl:>8.0f} Hz: |H| = {g:.3f} ({20*math.log10(g):6.2f} dB), lag {ph:5.1f} deg; "
          f"100 points per line need {2*100*fl/1e3:.0f} kHz updates")
print(f"\nwhite-noise floor at the SMA, 7.8 nV/rtHz through the RC: "
      f"{7.8e-9*math.sqrt(math.pi/2*fc)*1e6:.2f} uV rms")
