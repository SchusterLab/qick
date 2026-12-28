/* Read until the qubit is clearly in g (board test q2t25_until; images with [player] bits = true: the second threshold,
   slab/notes/qick2-bits.md). The conductor decides after every window; the number of rounds differs from shot to shot.

   Row p = s mod NROWS, ROW[p] = prep | active << 1 | prep block << 8. Shot s at T:
     prep: the drive's prep block at T;
     active: rounds j = 0, 1, .. at R = T + TPRE + j RSPACE: the readout block and a window at R + WOFF, which gives two bits:
       bit 0 (I >= the template's threshold) = 0: clearly g: the rounds end;
       bit 0 = 1, bit 1 (I >= THR2) = 0: not clear: only the next round;
       both 1: excited: one of the NPULSE pulse blocks from PULSE0 on at R + DECIDE, in turn, or drawn when SEED is not 0;
       after MAXR rounds the shot goes on in any case;
     with CONFIRM: a clear g is followed by a round with the readout block CBLOCK and the template CTPL (a gentler readout): bit 0 = 0 there
       ends the rounds; else the rounds go on as before, without a pulse. The next readout then depends on the decision, so its start is
       sent after it: RSPACE - WOFF - window must be 700 G or more;
     CONFIRM bit 1: the readouts after the rounds are the gentle ones; bit 0: a clear g needs one, as above;
     then NVERIFY readouts, RSPACE apart, that no decision follows.
   The next shot starts RELAX after the last readout's start. The first readout is sent LEAD before it,
   the next one's start during the round before (without CONFIRM only its window's tag depends on the decision).
   MARK: T0; at the end 0x80000000 | the number of shots.
   Tag of a round: LAST | second bit to bit 1 | p << 4; of a check: 0x4000 | k << 9 | p << 4 | 4.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] RELAX (G, even)  P[2] LEAD (G)  P[3] WOFF (G, even)  P[4] drive tone  P[5] readout tone
     P[6] readout target  P[7] readout block  P[8] MAXR  P[9] NVERIFY (1..15)  P[10] TPRE (even)  P[11] RSPACE (even)
     P[12] NROWS (1..31)  P[13] template  P[14] DECIDE (even)  P[15] NPULSE  P[16] PULSE0  P[17] SEED
     P[18] CONFIRM  P[19] CBLOCK  P[20] CTPL  P[24 + p] ROW[p] */
#include "qick2.h"
#include "q2_build.h"

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], woff = (uint32_t)P[3], drive = (uint32_t)P[4], read = (uint32_t)P[5];
  uint32_t ro = (uint32_t)P[6], rblock = (uint32_t)P[7], maxr = (uint32_t)P[8], nv = (uint32_t)P[9];
  uint32_t tpre = (uint32_t)P[10], rspace = (uint32_t)P[11], nrows = (uint32_t)P[12], tpl = (uint32_t)P[13];
  uint32_t decide = (uint32_t)P[14], npulse = (uint32_t)P[15], pulse0 = (uint32_t)P[16], x = (uint32_t)P[17], p = 0;
  uint32_t gentle = (uint32_t)P[18], confirm = gentle & 1, soft = gentle >> 1, cblock = (uint32_t)P[19], ctpl = (uint32_t)P[20];
  uint64_t relax = (uint32_t)P[1], lead = (uint32_t)P[2];
  uint64_t T = (q2_time() + lead + 1000) & ~1ull;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < n; s++) {
    uint32_t row = (uint32_t)P[24 + p], k = 0;
    while (q2_time() + lead < T) {
    }
    if (row & 1) q2_start_at(drive, row >> 8 & 255, T + Q2_PLAYER_OFFSET);
    uint64_t R = T + tpre;
    while (q2_time() + lead < R) {
    }
    q2_start_at(read, soft && !(row & 2) ? cblock : rblock, R + Q2_PLAYER_OFFSET);
    if (row & 2)
      for (uint32_t j = 0, now = 0; j < maxr; j++) {        /* now: this round is the gentle one */
        q2_window(ro, now ? ctpl : tpl, R + woff, 0, Q2_TAG_LAST | Q2_TAG_BIT2(1) | p << 4);
        if (!gentle) q2_start_at(read, rblock, R + rspace + Q2_PLAYER_OFFSET);     /* a readout follows whatever this one shows: sent before the decision */
        uint32_t r = q2_wait_result();
        q2_ack();
        if (!now && (r & 3u) == 3u) {
          q2_start_at(drive, pulse0 + k, R + decide + Q2_PLAYER_OFFSET);
          if (x) {                                        /* the next one is drawn: xorshift32 */
            x ^= x << 13;
            x ^= x >> 17;
            x ^= x << 5;
            k = (x >> 16) * npulse >> 16;
          } else if (++k == npulse) {
            k = 0;
          }
        }
        uint32_t clear = !(r & 1u), next = confirm && !now && clear && j + 1 < maxr;
        uint32_t end = (clear && (now || !confirm)) || j + 1 == maxr;
        if (gentle) q2_start_at(read, next || (end && soft) ? cblock : rblock, R + rspace + Q2_PLAYER_OFFSET);     /* after the pulse, which is in a hurry */
        R += rspace;
        if (end) break;
        now = next;
      }
    for (uint32_t c = 0; c < nv; c++, R += rspace) {
      if (c) {
        while (q2_time() + lead < R) {
        }
        q2_start_at(read, soft ? cblock : rblock, R + Q2_PLAYER_OFFSET);
      }
      q2_window(ro, soft ? ctpl : tpl, R + woff, 0, Q2_TAG_BIT | c << 9 | p << 4 | 4u);
    }
    T = R - rspace + relax;
    if (++p == nrows) p = 0;
  }
  q2_mark(0x80000000u | n);
  return 0;
}
