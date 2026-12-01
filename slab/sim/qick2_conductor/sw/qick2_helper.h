/* Draft fragment of qick2.h: the conductor's helper registers (rtl/q2_helper.sv).
 * Reads named q2h_wait_* stall the core until the current result is valid (W_LUT one
 * clock more); q2h_wait_until stalls until the absolute time T. Plain RV32I loads and
 * stores, so any core and either compiler. */
#ifndef QICK2_HELPER_H
#define QICK2_HELPER_H
#include <stdint.h>
#define Q2H_BASE 0x10000100u
#define Q2H(o) (*(volatile uint32_t *)(Q2H_BASE + (o)))
#define Q2H_BITS     0x00
#define Q2H_W_BITS   0x04
#define Q2H_MASK     0x08
#define Q2H_W_PEXT   0x0C
#define Q2H_W_DECODE 0x10
#define Q2H_W_LUT    0x14
#define Q2H_LUT_ADDR 0x18
#define Q2H_LUT_DATA 0x1C
#define Q2H_ACK      0x20
#define Q2H_UNTIL    0x24
#define Q2H_TIME     0x28
/* decode word fields */
#define Q2H_DEC_PEXT(d)  ((d) & 0xffffu)
#define Q2H_DEC_POP(d)   (((d) >> 24) & 31u)
#define Q2H_DEC_PAR(d)   (((d) >> 30) & 1u)
#define Q2H_DEC_MAJ(d)   ((d) >> 31)
static inline void q2h_mask(uint32_t m) { Q2H(Q2H_MASK) = m; }
static inline void q2h_lut_load(const uint32_t *v, uint32_t n) {
  Q2H(Q2H_LUT_ADDR) = 0;
  for (uint32_t i = 0; i < n; i++) Q2H(Q2H_LUT_DATA) = v[i];
}
static inline uint32_t q2h_wait_bits(void) { return Q2H(Q2H_W_BITS); }
static inline uint32_t q2h_wait_pext(void) { return Q2H(Q2H_W_PEXT); }
static inline uint32_t q2h_wait_decode(void) { return Q2H(Q2H_W_DECODE); }
static inline uint32_t q2h_wait_lut(void) { return Q2H(Q2H_W_LUT); }
static inline void q2h_ack(void) { Q2H(Q2H_ACK) = 0; }
static inline void q2h_wait_until(uint32_t t) { Q2H(Q2H_UNTIL) = t; }
#endif
