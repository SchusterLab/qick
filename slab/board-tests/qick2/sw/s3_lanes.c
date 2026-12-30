/* Several qubits measured at the same time, each with its own sequence in every shot (board test q2t29_lanes).
   Needs [conductor] stream = true and [player] stream = true. A lane is one player (a tone), which plays a qubit's gates, one
   that plays its readout pulse (the same one, or a tone of its own), and one readout. Everything about a sequence is data: gates, delays and the phase of the last pulse are records
   of a stream, so benchmarking, T1, Ramsey and echo shots of different lanes mix freely.

   The conductor reads the list of shots through its own stream. A shot is 1 + 2 NLANES 64-bit words:
     header: {0 [63:32], G cycles from the previous shot's readout to this one's [31:0] (even)}
     lane k, word 0: {length of the sequence in 8-byte words [63:32], its address in KB [31:0]}
     lane k, word 1: {drive block [39:32], G cycles from the block's start to the readout [31:0]}
   Every sequence ends at the common readout time R: lane k's drive block (it opens stream 0) starts at R - its length,
   its readout block at R, its window at R + WOFF[k]. All commands of a shot are pushed LEAD before the shot's longest sequence
   begins: header >= readout + LEAD + longest sequence. A window's tag: Q2_TAG_BIT | shot number (its bit goes nowhere of use).
   MARK: the first shot's R; at the end 0x80000000 | the number of shots.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] LEAD (G)  P[2] list (KB)  P[3] NLANES (1..16)
     P[4 + 2 k] tone | readout target << 8 | readout block << 16 | readout pulse's tone << 24  P[5 + 2 k] WOFF (G, even) */
#include "qick2.h"
#include "q2_build.h"

#define OWN 5

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], nl = (uint32_t)P[3];
  uint64_t lead = (uint32_t)P[1];
  uint32_t lane[16], woff[16];
  if (nl > 16) nl = 16;
  for (uint32_t k = 0; k < nl; k++) {
    lane[k] = (uint32_t)P[4 + 2 * k];
    woff[k] = (uint32_t)P[5 + 2 * k];
  }
  q2_stream_set(Q2_STREAM, OWN, (uint32_t)P[2], n * (1 + 2 * nl));
  q2_stream_open(OWN);
  uint64_t R = (q2_time() + 20000) & ~1ull, done = 0; /* the first header counts from here */
  for (uint32_t s = 0; s < n; s++) {
    R += (uint32_t)q2_stream_word();
    if (s == 0) q2_mark((uint32_t)R);
    /* the entries of the last shot are in use until its readout has begun */
    while (q2_time() < done) {
    }
    for (uint32_t k = 0; k < nl; k++) {
      uint64_t a = q2_stream_word(), b = q2_stream_word();
      uint32_t tone = lane[k] & 0xff;
      q2_stream_set(tone, 0, (uint32_t)a, (uint32_t)(a >> 32));
      q2_start_at(tone, (uint32_t)(b >> 32) & 0xff, R - (uint32_t)b + Q2_PLAYER_OFFSET);
      q2_start_at(lane[k] >> 24, lane[k] >> 16 & 0xff, R + Q2_PLAYER_OFFSET);
      q2_window(lane[k] >> 8 & 0xff, 0, R + woff[k], 0, Q2_TAG_BIT | (s & 0x1fff));
    }
    done = R + lead / 4;
  }
  q2_mark(0x80000000u | n);
  return 0;
}
