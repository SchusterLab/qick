/* A new sequence per shot, chosen by the conductor (images with [conductor] stream = true;
   slab/notes/qick2-stream-rtl.md; board test q2t18_condstream).

   The PL memory holds M sequences (streams of stream.py) and a directory: word k = {length in 8-byte
   words [63:32], address in KB [31:0]} of sequence k. The conductor reads the directory through a stream
   of its own. Shot s starts at T0 + s PERIOD: for every tone it draws k (xorshift32, so the host
   can repeat the draws), makes sequence k the tone's stream s & 1 and starts block 2 (s & 1). That block
   must open stream s & 1 and be longer than the memory needs (3000 G cycles), and be followed by the stream
   block 2 (s & 1) + 1. While one shot plays, the next one's entry is written: PERIOD
   must be longer than a shot, and LEAD shorter than PERIOD.
   MARK: every draw; at the end 0x80000000 | the number of shots.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] PERIOD (G)  P[2] LEAD (G)  P[3] directory (KB)  P[4] log2 M (0..6)  P[5] seed
     P[6] tones (0 .. P[6] - 1 play)  P[7] conductor stream index for the directory */
#include "qick2.h"
#include "q2_build.h"

static uint32_t dir_kb[64], dir_len[64];

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t nshots = (uint32_t)P[0], m = 1u << (P[4] & 7), x = (uint32_t)P[5], nt = (uint32_t)P[6], di = (uint32_t)P[7];
  uint64_t period = (uint32_t)P[1], lead = (uint32_t)P[2];
  if (m > 64) m = 64;
  q2_stream_set(Q2_STREAM, di, (uint32_t)P[3], m);
  q2_stream_open(di);
  for (uint32_t k = 0; k < m; k++) {
    uint64_t w = q2_stream_word();
    dir_kb[k] = (uint32_t)w;
    dir_len[k] = (uint32_t)(w >> 32);
  }
  uint64_t T = q2_time() + lead;
  for (uint32_t s = 0; s < nshots; s++, T += period) {
    while (q2_time() + lead < T) {
    }
    for (uint32_t t = 0; t < nt; t++) {
      x ^= x << 13;
      x ^= x >> 17;
      x ^= x << 5;
      uint32_t k = x & (m - 1);
      q2_mark(k);
      q2_stream_set(t, s & 1, dir_kb[k], dir_len[k]);
      q2_start_at(t, 2 * (s & 1), T + Q2_PLAYER_OFFSET);
    }
  }
  q2_mark(0x80000000u | nshots);
  return 0;
}
