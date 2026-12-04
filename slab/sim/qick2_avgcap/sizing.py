"""Sizing for the QICK II averaging / streaming capture (slab/notes/qick2-avgcap.md).

Plain arithmetic, no board. Every rate and size printed in the note comes from here.
Board facts used (see the note for their sources and what is unverified):
  ZU49DR: 80 URAM288 (4096 x 72 bit), 1080 RAMB36 (1024 x 36 bit)
  ZCU216 PL DDR4 as the stock board preset builds it: 32-bit, 2666 MT/s, AXI 256 bit
  at 333.27 MHz, 4 GiB addressed.
Run: python3 sizing.py
"""
import math

PLANS = {35: 2150.4e6, 39: 2396.16e6}          # clocks.N -> ADC rate (8 samples per R clock)
DEC = 24                                        # ADC samples per decimated complex sample
URAM_BITS, URAM_N = 4096 * 72, 80
RAMB_BITS, RAMB_N = 1024 * 36, 1080
DDR_BYTES = 4 * 2**30
DDR_PEAK = 32 / 8 * 2666e6                      # bytes/s at the pins
DDR_EFF = (0.60, 0.75)                          # est. read-modify-write efficiency range
LINK = 100e6                                    # est. sustained 1 GbE payload, bytes/s

# accumulator entry (bits): on chip I40 Q40 P64 = 144 (two URAM wide); in DDR4 I48 Q48 P64 = 160
E_CHIP, E_DDR = 144, 160
IN_BITS = 18                                    # I, Q rounded to 18 bits before squaring


def growth(shots):
    n = math.ceil(math.log2(shots))
    return dict(I=IN_BITS + n, P=2 * IN_BITS + 1 + n)


def urams(entries, bits):
    return math.ceil(bits / 72) * math.ceil(entries / 4096)


def rambs(entries, bits):
    return math.ceil(bits / 36) * math.ceil(entries / 1024)


def chain():
    print("== data rate along the chain, per ADC ==")
    for N, fs in PLANS.items():
        r = fs / 8
        print(f"N={N}: ADC {fs/1e6:.2f} MS/s x 2 B = {fs*2/1e9:.2f} GB/s (128 bit per R clock, R {r/1e6:.2f} MHz)")
        print(f"   8-lane sum (one complex per R clock): {r/1e6:.2f} MS/s")
        for d in (16, 24, 32, 48):
            o = fs / d
            print(f"   decimate {d:2d}: {o/1e6:7.2f} MS/s, sample {1e9/o:6.2f} ns, "
                  f"16-bit I/Q {o*4/1e6:6.1f} MB/s, 32-bit I/Q {o*8/1e6:6.1f} MB/s")


def raw_and_single_shot():
    print("== raw burst and single-shot store ==")
    for N, fs in PLANS.items():
        word_t = 8 / fs
        for nur in (2, 16, 32):
            words = nur // 2 * 4096
            print(f"N={N}: raw burst in {nur:2d} URAM: {words} words = {words*word_t*1e6:7.1f} us")
        print(f"N={N}: raw into DDR4: {fs*2/1e9:.2f} GB/s; 4 GiB = {DDR_BYTES/(fs*2):.3f} s; "
              f"share of DDR4 peak {fs*2/DDR_PEAK*100:.0f} %")
        o = fs / DEC
        for b in (4, 8):
            print(f"N={N}: decimated ({o/1e6:.2f} MS/s, {b} B/sample): 1 s = {o*b/1e6:.0f} MB; "
                  f"4 GiB = {DDR_BYTES/(o*b):.1f} s; to the host over 1 GbE: {LINK/(o*b)*100:.0f} % of the stream")


def example(name, trace_s, points, shots, rep_s, N=35, M=1, moments_bits=None, dec=DEC):
    fs = PLANS[N]
    ts = dec / fs * M                            # bin width
    nb = math.ceil(trace_s / ts)
    ent = points * nb
    g = growth(shots)
    total_shots = points * shots
    print(f"== {name} (N={N}, bins {ts*1e9:.2f} ns) ==")
    print(f"   bins/shot {nb}, points {points}, entries {ent}, shots total {total_shots:.2e}, "
          f"run time {total_shots*rep_s:.0f} s at {rep_s*1e6:.1f} us/shot")
    print(f"   accumulator growth for {shots:.0e} shots/point: I,Q {g['I']} bit, P {g['P']} bit")
    print(f"   table: on chip {ent*E_CHIP/8/1e6:.2f} MB = {urams(ent, E_CHIP)} URAM or {rambs(ent, E_CHIP)} RAMB36; "
          f"DDR4 {ent*E_DDR/8/1e6:.2f} MB")
    rr = 2 * nb * E_DDR / 8 / rep_s
    print(f"   DDR4 merge if every shot is a new point (round robin by shot): {rr/1e9:.2f} GB/s "
          f"(available est {DDR_PEAK*DDR_EFF[0]/1e9:.1f}-{DDR_PEAK*DDR_EFF[1]/1e9:.1f})")
    o = fs / dec
    print(f"   stream into the averager: {o/1e6:.2f} MS/s during the window, duty {trace_s/rep_s*100:.0f} %")
    print(f"   same as single shots: {nb*4*total_shots/1e9:.1f} GB at 4 B/bin")


def single_shot_iq():
    print("== single-shot IQ records for a whole sweep ==")
    pts, shots, win, rep = 1000, 10_000, 2, 5e-6
    rec = 16
    n = pts * shots * win
    print(f"   {pts} points x {shots} shots x {win} windows = {n:.1e} records x {rec} B = {n*rec/1e6:.0f} MB; "
          f"rate {win/rep*rec/1e6:.1f} MB/s at {rep*1e6:.0f} us/shot; to host in {n*rec/LINK:.1f} s over 1 GbE")


def fft_variants():
    """Averaged power spectrum: three variants (estimates; see the note for the model).

    DSP model: radix-2^2 pipelined FFT, complex multiplier = 3 DSP48E2; a P-lane parallel
    FFT of M points has about P * (log4(M) - 1) non-trivial complex multipliers.
    (a) real input 8 samples/clock packed as a 4-lane complex FFT of M = N/2, real split
        (4 complex mults/clock), window 8, |X|^2 8 (4 bins/clock x 2).
    (b) burst then 1-lane complex FFT of M = N/2 (2 real samples/clock): duty 2/8.
    (c) decimated complex stream (1 sample per 3 R clocks), 1-lane N-point complex FFT.
    Memory: FFT delay lines ~1.5 M complex words x 2 x 25 bit; accumulator bins x 64 bit.
    """
    print("== averaged power spectrum ==")
    fs, r = PLANS[35], PLANS[35] / 8
    hann_enbw = 1.5
    for N in (1024, 4096, 16384, 65536):
        M = N // 2
        cm = lambda P, m: P * max(math.log(m, 4) - 1, 0)
        dsp_a = 8 + 3 * cm(4, M) + 3 * 4 + 8
        dsp_b = 2 + 3 * cm(1, M) + 3 + 2
        fo = fs / DEC
        dsp_c = 2 + 3 * cm(1, N) + 2
        mem_a = 1.5 * M * 50 + M * 64          # bits: delay lines + accumulator
        mem_c = 1.5 * N * 50 + N * 64
        frames = fs / N
        n64 = 64 - 37
        print(f"N={N:5d}: (a) bin {fs/N/1e3:8.1f} kHz RBW(Hann) {hann_enbw*fs/N/1e3:8.1f} kHz, "
              f"frame {N/fs*1e6:6.2f} us, {frames/1e6:5.2f} M frames/s, ~{dsp_a:4.0f} DSP, "
              f"mem {mem_a/1e6:5.2f} Mb (~{math.ceil(mem_a/URAM_BITS)} URAM), "
              f"64-bit acc full after {2**n64/frames:8.0f} s")
        print(f"         (b) ~{dsp_b:3.0f} DSP, duty <= 25 %; (c) band {fo/1e6:.1f} MS/s complex: bin "
              f"{fo/N/1e3:7.2f} kHz RBW(Hann) {hann_enbw*fo/N/1e3:7.2f} kHz, ~{dsp_c:3.0f} DSP, "
              f"mem {mem_c/1e6:5.2f} Mb (~{math.ceil(mem_c/URAM_BITS)} URAM), frame {N/fo*1e6:7.1f} us")


if __name__ == "__main__":
    chain()
    raw_and_single_shot()
    print("== device ==")
    print(f"   URAM {URAM_N} x {URAM_BITS/8/1024:.0f} KiB = {URAM_N*URAM_BITS/8/2**20:.2f} MiB; "
          f"RAMB36 {RAMB_N} x {RAMB_BITS/8/1024:.1f} KiB = {RAMB_N*RAMB_BITS/8/2**20:.2f} MiB; "
          f"DDR4 peak {DDR_PEAK/1e9:.2f} GB/s")
    example("1: single-photon emission vs a parameter", 2e-6, 1000, 1e5, 5e-6)
    example("1b: same, 100 points", 2e-6, 100, 1e5, 5e-6)
    example("1c: same, 268.8 MS/s boxcar bins (3.72 ns)", 2e-6, 1000, 1e5, 5e-6, dec=8)
    example("2: readout trace vs state and frequency", 3e-6, 102, 1e4, 10e-6)
    single_shot_iq()
    fft_variants()
