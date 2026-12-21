/* rb_track: replay the tone players' random-gate generators on the conductor and track each
   channel's Clifford, so the conductor knows every channel's recovery pulse without any
   per-gate traffic (slab/notes/qick2-randseq.md). A measurement of the conductor's cost per
   gate: the PS can do the same work instead.

   Parameter block (Q2_PARAMS, int32):
     P[0] nch (1..16)   P[1] m (gates per channel)   P[2] rph (0 or 2)   P[3] rinc (0 or 2)
     P[4 .. 4+nch-1] seeds
   For each channel it writes MARK = clifford | frame << 8 (frame in quarter turns), then
   DONE. The PRNG is the player's: xorshift32 13/17/5, state 0 replaced by 0x9E3779B9, one
   step per gate, r = low rph bits, r' = the next rinc bits. */
#include <stdint.h>
#include "qick2.h"
#include "rb_cliff.h"

#ifndef Q2_RAM_BYTES
#define Q2_RAM_BYTES (16 * 1024)
#endif

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  int nch = P[0], m = P[1], rph = P[2], rinc = P[3];
  for (int ch = 0; ch < nch; ch++) {
    uint32_t x = (uint32_t)P[4 + ch];
    if (x == 0) x = 0x9E3779B9u;
    uint32_t c = 0, frame = 0;
    uint32_t mph = (1u << rph) - 1, minc = (1u << rinc) - 1;
    for (int k = 0; k < m; k++) {
      x ^= x << 13; x ^= x >> 17; x ^= x << 5;
      uint32_t r = (x & mph) << (2 - rph);            /* quarter turns */
      frame = (frame + (((x >> rph) & minc) << (2 - rinc))) & 3;
      c = RB_NXT[c][(frame + r) & 3];
    }
    Q2_REG(Q2_MARK) = c | (frame << 8);
  }
  return 0;
}
