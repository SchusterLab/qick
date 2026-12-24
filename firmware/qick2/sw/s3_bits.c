/* Branches on readout results without the conductor (images with [player] bits = true;
   slab/notes/qick2-bits.md; board test q2t20_bits). The conductor only starts things: it never reads a result.

   Round s starts at T0 + s PERIOD: a readout pulse block with up to four pulses, a feedback window on each,
   and at DOFF + (s / NBLOCKS) DSTEP after the start the drive's block FIRST + s % NBLOCKS, which ends in a
   decision on the windows' bits. Growing starts scan the time between the last window and the decision:
   too early ones must set the player's stale flag, later ones must branch as the results say.
   Window i writes bit i (and, with P[18], its second threshold's bit 8 + i); the last one ends the result word.
   The amplitude of readout pulse i (slot i) is one of LEVEL[0..3], drawn per round and window (xorshift32).
   MARK: T0; at the end 0x80000000 | the number of rounds.
   Parameter block (Q2_PARAMS, int32):
     P[0] rounds  P[1] PERIOD (G)  P[2] LEAD (G)  P[3] seed  P[4] windows per round (1..4)  P[5] first window
     P[6] window spacing  P[7] template  P[8] readout tone's block  P[9] FIRST  P[10] NBLOCKS  P[11] DOFF (signed)
     P[12] DSTEP  P[13..16] LEVEL  P[17] drive tone | readout tone << 8 | readout << 16  P[18] second bits */
#include "qick2.h"
#include "q2_build.h"

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], x = (uint32_t)P[3], nw = (uint32_t)P[4], nb = (uint32_t)P[10];
  uint64_t period = (uint32_t)P[1], lead = (uint32_t)P[2];
  uint32_t drive = P[17] & 0xff, read = (P[17] >> 8) & 0xff, ro = Q2_NTONE + ((P[17] >> 16) & 0xff);
  uint32_t two = P[18] ? 1 : 0, b = 0;
  int64_t off = P[11];
  uint64_t T = q2_time() + lead + 200;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < n; s++, T += period) {
    while (q2_time() + lead < T) {
    }
    for (uint32_t i = 0; i < nw; i++) {
      x ^= x << 13;
      x ^= x >> 17;
      x ^= x << 5;
      q2_slot(read, i, P[13 + (x >> 7 & 3)]);
    }
    q2_start_at(read, (uint32_t)P[8], T + Q2_PLAYER_OFFSET);
    q2_start_at(drive, (uint32_t)P[9] + b, T + off + Q2_PLAYER_OFFSET);
    for (uint32_t i = 0; i < nw; i++)
      q2_window(ro, (uint32_t)P[7], T + (uint32_t)(P[5] + i * P[6]), 0,
                (i == nw - 1 ? Q2_TAG_LAST : Q2_TAG_BIT) | (two ? Q2_TAG_BIT2(8 + i) : 0) | i);
    if (++b == nb) {
      b = 0;
      off += P[12];
    }
  }
  q2_mark(0x80000000u | n);
  return 0;
}
