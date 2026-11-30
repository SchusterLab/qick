/* Conductor benchmark routines. Build with -DROUTINE_A, -DROUTINE_B or -DROUTINE_C,
 * optionally -DQ2_POLL (poll the result instead of the stalling read). Mode bit 0
 * runs a pseudo-random branchy loop between trials, to change whatever state the
 * core keeps (predictors, prefetch, pipeline).
 *   A: read 3 result bits, 8-way decision, write one command.
 *   B: read 8 bits, table lookup, parity and majority, write two commands.
 *   C: loop with a counter and a multiply (adaptive estimate), one command per pass.
 * The disturbing loop is always compiled in and enabled at run time, so the same
 * binary runs with and without it.
 * -DHELPER: the same decisions through the helper registers (q2_helper.sv): A from the
 * helper's LUT (the command word per 3-bit case), B from its LUT (the syndrome table)
 * and its DECODE word (parity, majority), C reading the bit with a stalling read.
 * Each trial ends with RES_ACK, which tells the bench to schedule the next result. */
#include "qick2_cond.h"
#include "qick2_helper.h"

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
#ifdef HELPER
  {
#if defined(ROUTINE_A)
    static const uint32_t lut[8] = {0x10, 0x21, 0x5503, 0x40, 0x77, 0x5, 0x1234, 0xfff7};
    q2h_mask(7);
    q2h_lut_load(lut, 8);
#elif defined(ROUTINE_B)
    q2h_mask(0xff);
    Q2H(Q2H_LUT_ADDR) = 0;
    for (int i = 0; i < 256; i++) Q2H(Q2H_LUT_DATA) = syn[i];
#else
    q2h_mask(1);
#endif
  }
#endif
  q2_ack();
#if defined(ROUTINE_C)
  int32_t est = 1000;
  const int32_t gain = gain_v;
  for (uint32_t i = 0; i < NTRIALS; i++) {
#ifdef HELPER
    uint32_t r = q2h_wait_pext();
#else
    uint32_t r = Q2_GET();
#endif
    int32_t x = (r & 1) ? 4096 : -4096;
    est = est + (((x - est) * gain) >> 8);
    q2_cmd(t + i * 64, (uint32_t)est);
    q2_ack();
    if (dist) disturb();
  }
#else
  for (uint32_t k = 0; k < NTRIALS; k++) {
#if defined(HELPER) && defined(ROUTINE_A)
    q2_cmd(t, q2h_wait_lut());
#elif defined(HELPER) && defined(ROUTINE_B)
    uint32_t s = q2h_wait_lut();          /* syndrome table entry of the 8 bits */
    uint32_t d = Q2H(Q2H_W_DECODE);
    q2_cmd(t, s | (Q2H_DEC_PAR(d) << 8));
    q2_cmd(t + 16, 0x300 | Q2H_DEC_MAJ(d));
#else
    uint32_t r = Q2_GET();
#endif
#if defined(HELPER)
#elif defined(ROUTINE_A)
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
#ifdef BUILTIN_POP   /* the compiler's popcount/parity: cpop with Zbb, else a libgcc call or inline */
    uint32_t p = __builtin_parity(b);
    uint32_t m = __builtin_popcount(b & 7) >= 2;
#else
    uint32_t p = parity8(b);
    uint32_t a0 = b & 1, a1 = (b >> 1) & 1, a2 = (b >> 2) & 1;
    uint32_t m = (a0 & a1) | (a0 & a2) | (a1 & a2);
#endif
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
