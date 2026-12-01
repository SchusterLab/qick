/* C division and remainder on a core without a divider (soft division from libgcc),
 * or with one. Checks signed and unsigned / and % against values computed on the host
 * (divcases.h, written by gen_divcases.py:
 * RISC-V semantics, x/0 = -1, x%0 = x, INT_MIN/-1 = INT_MIN). For each case it marks
 * the clocks taken by the signed division (TIME read before and after).
 * MARK 0x600D0000 | n: all n cases passed; 0xBAD00000 | i: case i failed. */
#include "qick2_cond.h"
#include "divcases.h"
#define N (sizeof(cases) / sizeof(cases[0]))
__attribute__((noinline)) int32_t sdiv(int32_t a, int32_t b) { return a / b; }
__attribute__((noinline)) int32_t srem(int32_t a, int32_t b) { return a % b; }
__attribute__((noinline)) uint32_t udiv(uint32_t a, uint32_t b) { return a / b; }
__attribute__((noinline)) uint32_t urem(uint32_t a, uint32_t b) { return a % b; }
int main(void) {
  for (uint32_t i = 0; i < N; i++) {
    const uint32_t *c = cases[i];
    uint32_t t0 = Q2_REG(Q2_TIME);
    int32_t q = sdiv((int32_t)c[0], (int32_t)c[1]);
    uint32_t t1 = Q2_REG(Q2_TIME);
    q2_mark(0x7000000u | (i << 16) | (t1 - t0));
    if ((uint32_t)q != c[2] || (uint32_t)srem((int32_t)c[0], (int32_t)c[1]) != c[3] ||
        udiv(c[0], c[1]) != c[4] || urem(c[0], c[1]) != c[5]) {
      q2_mark(0xBAD00000u | i);
      return 1;
    }
  }
  q2_mark(0x600D0000u | N);
  return 0;
}
