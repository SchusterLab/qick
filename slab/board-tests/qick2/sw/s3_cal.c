/* Shots of a calibration (board test q2t30_cal): in each one an optional drive block, an optional readout pulse and a window.
   The conductor starts blocks and windows and never reads a result; what a row is made of is data (tables, templates, delays).

   Row p = s mod NROWS. Shot s: the drive block starts at R - D[p], the readout block at R, the window at R + WOFF.
   The next shot's drive block starts RELAX after R. Everything of a shot is sent LEAD before its drive block.
   Drive and readout may be the same player (then the drive block ends before R).
   MARK: the first shot's R; at the end 0x80000000 | the number of shots. Tag: Q2_TAG_BIT | shot number (its bit goes nowhere of use).
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] RELAX (G, even)  P[2] LEAD (G)  P[3] WOFF (G, even)  P[4] drive tone  P[5] readout tone  P[6] readout target
     P[7] NROWS (1..100)
     P[8 + 2 p] drive block | readout block << 8 | template << 16 | drive plays << 24 | readout plays << 25
     P[9 + 2 p] D (G, even) */
#include "qick2.h"
#include "q2_build.h"

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], woff = (uint32_t)P[3], drive = (uint32_t)P[4], read = (uint32_t)P[5], ro = (uint32_t)P[6];
  uint32_t nrows = (uint32_t)P[7], p = 0;
  uint64_t relax = (uint32_t)P[1], lead = (uint32_t)P[2];
  uint64_t T = (q2_time() + lead + 2000) & ~1ull;
  for (uint32_t s = 0; s < n; s++) {
    uint32_t row = (uint32_t)P[8 + 2 * p];
    uint64_t R = T + (uint32_t)P[9 + 2 * p];
    if (s == 0) q2_mark((uint32_t)R);
    while (q2_time() + lead < T) {
    }
    if (row >> 24 & 1) q2_start_at(drive, row & 255, T + Q2_PLAYER_OFFSET);
    if (row >> 25 & 1) q2_start_at(read, row >> 8 & 255, R + Q2_PLAYER_OFFSET);
    q2_window(ro, row >> 16 & 255, R + woff, 0, Q2_TAG_BIT | (s & 0x1fff));
    T = R + relax;
    if (++p == nrows) p = 0;
  }
  q2_mark(0x80000000u | n);
  return 0;
}
