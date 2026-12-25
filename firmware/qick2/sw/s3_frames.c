/* Phase frames from the conductor (images with [player] frames = true; slab/notes/qick2-frames.md; board
   test q2t19_frames).

   Shot s starts at T0 + s PERIOD: LEAD before it, every tone gets new prepared frames and new prepared
   rates (sixteen xorshift32 draws per tone, for frames 0..7 and rates 0..7, so the host can repeat them; those of
   frames the tone does not have are not sent; a rate is its draw >> P[7]), then block 0 is started. That block must begin with a pulse that has the load flag. LEAD must be shorter than
   PERIOD less that pulse's time in the block (a value written too early meets the load of the shot before),
   and long enough for the commands: 2 per frame and 1, per tone.
   MARK: T0, at the end the last shot's start (system time, 32 bits).
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] PERIOD (G)  P[2] LEAD (G)  P[3] tones (a mask) that are sent, at the end, a value for frame 7 and its
     rate even if they do not have it: such commands must change nothing and set 'unsupported'  P[5] seed  P[6] tones (0 .. P[6] - 1 play)  P[7] rate shift */
#include "qick2.h"
#include "q2_build.h"
#ifndef Q2_HAS_FRAME /* images built before frame_count: eight frames on every tone */
#define Q2_HAS_FRAME(t, k) 1
#endif

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t nshots = (uint32_t)P[0], x = (uint32_t)P[5], nt = (uint32_t)P[6], sh = (uint32_t)P[7];
  uint64_t period = (uint32_t)P[1], lead = (uint32_t)P[2];
  uint64_t T = q2_time() + lead + 200;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < nshots; s++, T += period) {
    while (q2_time() + lead < T) {
    }
    for (uint32_t t = 0; t < nt; t++) {
      for (uint32_t k = 0; k < 16; k++) {
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        if (Q2_HAS_FRAME(t, k))
          q2_frame_prepare(t, k, k < 8 ? x : x >> sh);
      }
      q2_start_at(t, 0, T + Q2_PLAYER_OFFSET);
    }
  }
  for (uint32_t t = 0; t < nt; t++)
    if ((uint32_t)P[3] >> t & 1u) {
      q2_push(t, Q2_OP_FRAME, 7, 0x12345678u, 0);
      q2_push(t, Q2_OP_PREPARE, Q2_RATE(7), 0x12345678u, 0);
    }
  q2_mark((uint32_t)(T - period));
  return 0;
}
