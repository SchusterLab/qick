/* Rounds of readout with the reset decision in the drive player (board test q2t22_reset; images with
   [player] bits = true, slab/notes/qick2-bits.md). The conductor starts blocks and windows and never reads a result.

   Row p = s mod NROWS, ROW[p] = prep | active << 1 | rounds << 4 | prep block << 8 | decision block << 16. Shot s at T:
     prep: the drive's prep block at T;
     active: the drive's decision block at T + TPRE: it ends in a decision on result bit rounds - 1, plays the pi
       pulse or not, and goes on by itself to the block of the next round (bit rounds - 2, ..., 0);
     round j = 0 .. rounds (the last one is the final readout) at R = T + TPRE + j RSPACE: the readout block, and a window
       WOFF later that writes result bit rounds - 1 - j (bit 15 for the final one).
   The next shot starts RELAX after the final readout's start. Everything of a round is sent LEAD before it.
   MARK: T0; at the end 0x80000000 | the number of shots.
   Tag: 0x4000 (0x8000 for the final one) | j << 9 | p << 4 | bit.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] RELAX (G, even)  P[2] LEAD (G)  P[3] WOFF (G, even)  P[4] drive tone  P[5] readout tone
     P[6] readout target  P[7] readout block  P[8] P[9] not used  P[10] TPRE (even)  P[11] RSPACE (even)
     P[12] NROWS (1..31)  P[13] template  P[24 + p] ROW[p] */
#include "qick2.h"
#include "q2_build.h"

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], woff = (uint32_t)P[3], drive = (uint32_t)P[4], read = (uint32_t)P[5];
  uint32_t ro = (uint32_t)P[6], rblock = (uint32_t)P[7], tpre = (uint32_t)P[10], rspace = (uint32_t)P[11];
  uint32_t nrows = (uint32_t)P[12], tpl = (uint32_t)P[13], p = 0;
  uint64_t relax = (uint32_t)P[1], lead = (uint32_t)P[2];
  uint64_t T = (q2_time() + lead + 1000) & ~1ull;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < n; s++) {
    uint32_t row = (uint32_t)P[24 + p], nr = row >> 4 & 15;
    while (q2_time() + lead < T) {
    }
    if (row & 1) q2_start_at(drive, row >> 8 & 255, T + Q2_PLAYER_OFFSET);
    uint64_t R = T + tpre;
    if ((row & 2) && nr) q2_start_at(drive, row >> 16 & 255, R + Q2_PLAYER_OFFSET);
    for (uint32_t j = 0; j <= nr; j++, R += rspace) {
      while (q2_time() + lead < R) {
      }
      q2_start_at(read, rblock, R + Q2_PLAYER_OFFSET);
      q2_window(ro, tpl, R + woff, 0, (j == nr ? Q2_TAG_LAST | 15u : Q2_TAG_BIT | (nr - 1 - j)) | j << 9 | p << 4);
    }
    T = R - rspace + relax;
    if (++p == nrows) p = 0;
  }
  q2_mark(0x80000000u | n);
  return 0;
}
