"""Model of q2_rawcap (firmware/qick2/hdl/q2_rawcap.sv), the raw ADC capture in UltraRAM.

Rules (the register comment of q2_rawcap.sv):
  - An R clock's G time is t_now_g at the R edge that samples its ADC word. R = G / 2, so the
    R clocks' G times are one parity: t = RT + 2 k.
  - Armed with START and LEN, the capture writes LEN + 1 words: word w is the ADC word of G
    time T0 + 2 w, T0 = the first R clock's G time >= START (on time: STATUS done, not late).
  - A START already past when the arm reaches R starts at the first R clock after it: late,
    T0 > START, words as above.
  - Abort while waiting: nothing written, not done. Abort while writing: words 0 .. j - 1
    written (0 < j <= LEN), the rest kept, not done.
  - Words beyond LEN keep what an earlier capture left; the memory starts at zero.
The bench makes the ADC word of G time t a known function of t (word below), so every
expected word follows from T0.
"""
M64 = (1 << 64) - 1


def word(t):
    """The bench's ADC word at G time t (tb_raw.sv mkx): {f(t)[79:0], t[47:0]}, 128 bit."""
    t &= (1 << 48) - 1
    a = (t * 0x9E3779B97F4A7C15) & M64
    b = (t * 0xC2B2AE3D27D4EB4F) & M64
    return ((b >> 48) << 112) | (a << 48) | t


def words32(v):
    return [(v >> (32 * k)) & 0xFFFFFFFF for k in range(4)]


class RawModel:
    def __init__(self, AW, rt):
        self.AW = AW
        self.rt = rt                       # one R clock's G time (from the bench, not the DUT)
        self.mem = [0] * (1 << AW)

    def t0_on_time(self, start):
        """First R clock G time >= start."""
        return start if (start - self.rt) % 2 == 0 else start + 1

    def write(self, t0, n):
        for w in range(n):
            self.mem[w] = word(t0 + 2 * w)
