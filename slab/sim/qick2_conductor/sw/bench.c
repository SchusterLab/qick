/* Conductor benchmark routines. Build with -DROUTINE_A, -DROUTINE_B or -DROUTINE_C,
 * optionally -DQ2_POLL (poll the result instead of the stalling read). Mode bit 0
 * runs a pseudo-random branchy loop between trials, to change whatever state the
 * core keeps (predictors, prefetch, pipeline).
 *   A: read 3 result bits, 8-way decision, write one command.
 *   B: read 8 bits, table lookup, parity and majority, write two commands.
 *   C: loop with a counter and a multiply (adaptive estimate), one command per pass.
 * The disturbing loop is always compiled in and enabled at run time, so the same
 * binary runs with and without it.
 * Each trial ends with RES_ACK, which tells the bench to schedule the next result. */
#include "qick2_cond.h"

#ifndef NTRIALS
#define NTRIALS 64
#endif

volatile uint32_t sink;
static uint32_t lfsr = 0xace1u;
static uint8_t syn[256];
volatile int32_t gain_v = 77; /* volatile: the compiler must multiply at run time */

__attribute__((noinline)) static void disturb(void) {
  uint32_t n = (lfsr & 15) + 1, acc = 0;
  for (uint32_t i = 0; i < n; i++) {
    lfsr = (lfsr >> 1) ^ (-(lfsr & 1u) & 0xd0000001u);
    if (lfsr & 2) acc += i;
    else acc ^= lfsr;
    if (lfsr & 8) acc = acc * 3 + 1;
  }
  sink = acc;
}

static inline uint32_t parity8(uint32_t x) {
  x ^= x >> 4; x ^= x >> 2; x ^= x >> 1;
  return x & 1;
}

int main(void) {
  uint32_t t = 100000;
  for (int i = 0; i < 256; i++) syn[i] = (uint8_t)((i * 37u + (i >> 3) * 11u) ^ 0x5a);
  const uint32_t dist = Q2_REG(Q2_MARK) & 1;
  q2_ack();
#if defined(ROUTINE_C)
  int32_t est = 1000;
  const int32_t gain = gain_v;
  for (uint32_t i = 0; i < NTRIALS; i++) {
    uint32_t r = Q2_GET();
    int32_t x = (r & 1) ? 4096 : -4096;
    est = est + (((x - est) * gain) >> 8);
    q2_cmd(t + i * 64, (uint32_t)est);
    q2_ack();
    if (dist) disturb();
  }
#else
  for (uint32_t k = 0; k < NTRIALS; k++) {
    uint32_t r = Q2_GET();
#if defined(ROUTINE_A)
    switch (r & 7) {
    case 0: q2_cmd(t, 0x10); break;
    case 1: q2_cmd(t + 4, 0x21 | (r << 8)); break;
    case 2: q2_cmd(t + 8, k ^ 0x5503); break;
    case 3: q2_cmd(t, 0x40 + k); break;
    case 4: q2_cmd(t + 12, 0x77); break;
    case 5: q2_cmd(t - 4, (k << 4) | 5); break;
    case 6: q2_cmd(t + 20, 0x1234); break;
    default: q2_cmd(t + 2, r ^ 0xfff7); break;
    }
#elif defined(ROUTINE_B)
    uint32_t b = r & 0xff;
    uint32_t s = syn[b];
    uint32_t p = parity8(b);
    uint32_t a0 = b & 1, a1 = (b >> 1) & 1, a2 = (b >> 2) & 1;
    uint32_t m = (a0 & a1) | (a0 & a2) | (a1 & a2);
    q2_cmd(t, s | (p << 8));
    q2_cmd(t + 16, 0x300 | m);
#else
#error "define ROUTINE_A, ROUTINE_B or ROUTINE_C"
#endif
    t += 1000;
    q2_ack();
    if (dist) disturb();
  }
#endif
  return 0;
}
