/* rb_track: replay the tone players' random-gate generators on the conductor and track each
   channel's Clifford, so the conductor knows every channel's recovery pulse without any
   per-gate traffic (slab/notes/qick2-randseq.md). A measurement of the conductor's cost per
   gate: the PS can do the same work instead.

   For a nominal group (qick.qick2.randseq.gate_group): entry k is the X/2-type gate about
   axis (k & 3) * 90 deg, after a virtual Z of (k >> 2) quarter turns when the group has 16.
   A group whose entries are calibrated apart is tracked with its measured unitaries instead
   (the PS, randseq.sequence_unitary).

   Parameter block (Q2_PARAMS, int32):
     P[0] nch (1..16)   P[1] m (gates per channel)   P[2] rsel (2: 4 entries, 4: 16 entries)
     P[3] unused        P[4 .. 4+nch-1] seeds
   For each channel it writes MARK = clifford | frame << 8 (frame in quarter turns), then
   DONE. The PRNG is the player's: xorshift32 13/17/5, state 0 replaced by 0x9E3779B9, one
   step per random entry, offset = the low rsel bits. */
#include <stdint.h>
#include "qick2.h"
#include "rb_cliff.h"

#ifndef Q2_RAM_BYTES
#define Q2_RAM_BYTES (16 * 1024)
#endif

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  int nch = P[0], m = P[1], zmask = P[2] >= 4 ? 3 : 0;
  for (int ch = 0; ch < nch; ch++) {
    uint32_t x = (uint32_t)P[4 + ch];
    if (x == 0) x = 0x9E3779B9u;
    uint32_t c = 0, frame = 0;
    for (int k = 0; k < m; k++) {
      x ^= x << 13; x ^= x >> 17; x ^= x << 5;
      frame = (frame + ((x >> 2) & zmask)) & 3;        /* the entry's virtual Z (16-entry group) */
      c = RB_NXT[c][(frame + x) & 3];                  /* then its X/2-type gate, axis k & 3 */
    }
    Q2_REG(Q2_MARK) = c | (frame << 8);
  }
  return 0;
}
