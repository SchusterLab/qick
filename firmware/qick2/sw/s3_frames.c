/* Phase frames from the conductor (images with [player] frames = true; slab/notes/qick2-frames.md; board
   test q2t19_frames).

   Shot s starts at T0 + s PERIOD: LEAD before it, every tone gets eight new prepared frames and eight new
   prepared rates (xorshift32 draws, so the host can repeat them; a rate is its draw >> P[7]), then
   block 0 is started. That block must begin with a pulse that has the load flag. LEAD must be shorter than
   PERIOD less that pulse's time in the block (a value written too early meets the load of the shot before),
   and long enough for the 17 commands per tone.
   MARK: T0, at the end the last shot's start (system time, 32 bits).
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] PERIOD (G)  P[2] LEAD (G)  P[5] seed  P[6] tones (0 .. P[6] - 1 play)  P[7] rate shift */
#include "qick2.h"
#include "q2_build.h"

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
        q2_frame_prepare(t, k, k < 8 ? x : x >> sh);
      }
      q2_start_at(t, 0, T + Q2_PLAYER_OFFSET);
    }
  }
  q2_mark((uint32_t)(T - period));
  return 0;
}
