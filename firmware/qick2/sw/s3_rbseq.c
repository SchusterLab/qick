/* Randomized benchmarking streamed by the conductor: it draws each row's random Clifford sequence
   itself and starts one drive block per Clifford, back to back, for sequences of any length (no
   table holds the sequence). Host side q2t15_rb.ClifSweep (slab/board-tests/qick2); board test
   q2t15_rb (parts rbseq, irbseq, pace).

   The drive tone holds 24 blocks, block CBLK[c] the native gates of Clifford c back to back
   (CLEN[c] G cycles long; the identity has no pulse: CLEN 0, no start). A row's sequence is m
   Cliffords drawn with xorshift32 from the row's SEED (c = (x * 24) >> 32 after each step: the
   host repeats it), each followed by Clifford ICLIF when ICLIF >= 0 (interleaved RB), then the
   Clifford that undoes the product (MUL: product table, INV: inverses, from the parameter block).
   Clifford k starts where the one before it ends. Rows with m = -1 play nothing ('g'), m = -2 the
   pi block PIBLK ('e'); their readout is at D (row word 2).

   Each shot: the first Clifford at T, the readout block at Tr = T + (sequence length) + GAP (made
   even), an averaged window (template 1, tag = row p) WOFF after Tr. The next shot starts at
   Tr + RELAX rounded up to 2^ALIGN (the qubit relaxes after the readout, whatever the sequence's
   length). The first shot at the time read at the start + LEAD, rounded up. Order as s3_rows.c:
   REPS repetitions, rows 0..NROWS-1, SHOTS shots per row. MARK: T0 first, the number of shots at
   the end.

   Pace: the player holds SQ start commands (its start_queue; rounded down to a power of two here).
   Every SQ/2 starts the conductor waits until start i - SQ/2 has begun (the time is read only when
   the last time read does not already show it), so at most SQ starts are ever queued and the check
   costs one start in SQ/2. A shot's first push waits for the previous shot's readout time. A
   conductor slower than the pulses therefore shows as late starts (the drive player's late flag),
   never as a lost command. The inner loop writes only the command registers that change (time low
   word, block; the time high word when it carries), so one start costs three bus writes.

   Parameter block (Q2_PARAMS, int32):
     P[0] NROWS (1..32)  P[1] SHOTS  P[2] REPS  P[3] RELAX (G)  P[4] WOFF (G, even)  P[5] LEAD (G)
     P[6] drive tone  P[7] readout tone  P[8] readout target  P[9] RGAIN  P[10] readout block
     P[11] ALIGN (bits, 1..20)  P[12] GAP (G)  P[13] PIBLK  P[14] ICLIF (< 0: none)  P[15] SQ (1..16)
     P[16 + c] CLEN[c], P[40 + c] CBLK[c] (c = 0..23)
     P[64 .. 207] MUL as bytes, little-endian, MUL[a][b] at byte 24 a + b: the Clifford a b (b first)
     P[208 .. 213] INV as bytes
     row p at P[216 + 4 p]: [0] m (Cliffords, or -1 / -2)  [1] SEED (nonzero)  [2] D (reference rows)
     [3] reserved.
     P[344 + 2 c], P[345 + 2 c]: Clifford c's SU(2) quaternion, Q14 int16 pairs: w | x << 16, y | z << 16
     P[392] RMODE (0: the recovery Clifford from INV; 1: the recovery rotation)  P[393] RBLK  P[394] RLEN (G)
     P[395] PIGAIN (the gain word of a pi rotation).
     P[214] NT: drive tones (0 or 1: P[6] alone; 2..16: P[396 + t], t = 0..NT-1, tone 0 = P[6])
     P[215] NRO: readouts with an averaged window each shot (0 or 1: P[8] alone; 2..4: P[412 + i])
     416 words, below the stack in the top 2 KB.

   Several drive tones (NT > 1): each plays its own random sequence of the row's m Cliffords at once,
   from its own seed (tone 0 the row's SEED, tone t SEED ^ (t x 0x9E3779B9), 1 if that is 0), with its
   own product and its own recovery (its slots 0, 1 in rotation mode). Every tone holds the same block
   layout (its own frequency). The conductor always pushes for the tone whose next start is earliest,
   paced against that tone's start queue as above, so the tones stay within a few starts of each other
   in time. The readout follows the longest of the sequences. One tone keeps the single-tone loop. 

   Recovery rotation (RMODE 1): the recovery is not a Clifford block but one pulse, block RBLK, whose gain
   and phase come from drive slots 0 and 1: the inverse of the sequence's net rotation, as a rotation of
   theta about an axis at phi in the XY plane (gain theta / pi x PIGAIN, phase phi; the virtual Z that
   completes the inverse is not played: nothing follows before the readout). At start the conductor turns
   the inverse of each quaternion into (gain, phase) in fixed point (vectoring CORDIC, 20 steps:
   phi = atan2(y, x) - atan2(z, w), theta / 2 = atan2(|(x, y)|, |(w, z)|)); a shot writes the pair for
   its product with two timed slot writes (slot_at, at the recovery's start) and starts RBLK. The host
   copy is q2t15_rb.recovery_words (bit-exact). */
#include "qick2.h"
#include "q2_build.h"

#define MAXROWS 32
#define ROW0 216
#define ROWW 4
#define MAXSQ 16
#define MAXT 16
#define MAXRO 4
#define NT0 214
#define TONES0 396
#define ROS0 412

typedef struct {
  uint32_t x, v, left, tlo, thi, n, ph, tone;
  uint32_t ring[MAXSQ];
} tst_t;
static tst_t TS[MAXT];
/* static, not on the stack: the stack has the ~350 bytes above the 416-word parameter block */
static uint32_t ring[MAXSQ], tones[MAXT], ros[MAXRO];

static uint16_t mul[24 * 32];   /* mul[32 v + c] = 32 x (the Clifford c v): the next row, scaled (to 736: 16 bits) */
static uint8_t inv[24];
static uint32_t cw[24];          /* CLEN[c] | CBLK[c] << 24 */
static int32_t rgw[24];          /* the recovery rotation of product v: gain and phase words */
static uint32_t rphase[24];

#define QUAT0 344
#define RCFG 392
#define CORDIC_N 20
static const uint32_t ATAN[CORDIC_N] = {   /* atan(2^-i) as a 32-bit turn fraction */
  0x20000000u, 0x12E4051Eu, 0x09FB385Bu, 0x051111D4u, 0x028B0D43u, 0x0145D7E1u, 0x00A2F61Eu,
  0x00517C55u, 0x0028BE53u, 0x00145F2Fu, 0x000A2F98u, 0x000517CCu, 0x00028BE6u, 0x000145F3u,
  0x0000A2FAu, 0x0000517Du, 0x000028BEu, 0x0000145Fu, 0x00000A30u, 0x00000518u};

/* vectoring CORDIC: atan2(y, x) as a turn fraction; *mag = 1.647 |(x, y)| (|x|, |y| < 2^29) */
static uint32_t cordic(int32_t x, int32_t y, int32_t *mag) {
  uint32_t a = 0;
  if (x < 0) {
    x = -x;
    y = -y;
    a = 0x80000000u;
  }
  for (int i = 0; i < CORDIC_N; i++) {
    int32_t dx = y >> i, dy = x >> i;
    if (y > 0) {
      x += dx;
      y -= dy;
      a += ATAN[i];
    } else {
      x -= dx;
      y += dy;
      a -= ATAN[i];
    }
  }
  *mag = x;
  return a;
}

static inline int32_t lo16(int32_t w) { return (int32_t)(int16_t)(w & 0xffff); }
static inline int32_t hi16(int32_t w) { return w >> 16; }

static inline uint64_t now64(void) { return q2_time(); }

/* One shot of NT tones (see the header): returns the end of the latest sequence (system time). */
static __attribute__((noinline)) uint64_t multi_shot(uint32_t nt, const uint32_t *tones, uint32_t m, uint32_t seed, uint64_t T,
                           uint32_t tnow, int32_t iclif, uint32_t rmode, uint32_t rblk, uint32_t rlen,
                           uint32_t qmask, uint32_t half, uint32_t hmask) {
  uint64_t tp = T + Q2_PLAYER_OFFSET;
  uint32_t seen = tnow + Q2_PLAYER_OFFSET;
  for (uint32_t t = 0; t < nt; t++) {
    tst_t *S = &TS[t];
    uint32_t sd = t ? seed ^ (t * 0x9E3779B9u) : seed;
    S->x = sd ? sd : 1u;
    S->v = 0;
    S->left = m;
    S->tlo = (uint32_t)tp;
    S->thi = (uint32_t)(tp >> 32) & 0xffffu;
    S->n = 0;
    S->ph = 0;                          /* 0 draw, 1 the interleaved Clifford, 2 the recovery, 3 done */
    S->tone = tones[t];
  }
  uint32_t ic = iclif >= 0 ? (uint32_t)iclif : 0, icw = cw[ic];
  Q2_REG(Q2_CMD0 + 0x00) = 0;
  Q2_REG(Q2_CMD0 + 0x0C) = 0;
  Q2_REG(Q2_CMD0 + 0x14) = (Q2_OP_START_AT << 4) | 0x80u;
  for (;;) {
    tst_t *S = 0;
    uint64_t best = ~0ull;
    for (uint32_t t = 0; t < nt; t++) {       /* the earliest next start */
      tst_t *U = &TS[t];
      if (U->ph == 3) continue;
      uint64_t tt = ((uint64_t)U->thi << 32) | U->tlo;
      if (tt < best) {
        best = tt;
        S = U;
      }
    }
    if (!S) break;
    uint32_t w;
    if (S->ph == 0 && S->left) {
      uint32_t x = S->x;
      x ^= x << 13;
      x ^= x >> 17;
      x ^= x << 5;
      S->x = x;
      uint32_t c = (uint32_t)(((uint64_t)x * 24u) >> 32);
      S->v = mul[S->v + c];
      S->left--;
      if (iclif >= 0) S->ph = 1;
      w = cw[c];
    } else if (S->ph == 1) {
      S->v = mul[S->v + ic];
      S->ph = 0;
      w = icw;
    } else {
      S->ph = 3;
      if (rmode) w = (rlen & 0xffffffu) | (rblk << 24);
      else w = cw[inv[S->v >> 5]];
    }
    if (!(w & 0xffffffu)) continue;
    if ((S->n & hmask) == 0) {
      if (S->n >= half) {
        uint32_t tw = S->ring[(S->n - half) & qmask];
        while ((int32_t)(seen - tw) < 0) seen = (uint32_t)q2_time() + Q2_PLAYER_OFFSET;
      }
      S->ring[S->n & qmask] = S->tlo;
    }
    Q2_REG(Q2_CMD0 + 0x04) = S->tlo;
    Q2_REG(Q2_CMD0 + 0x08) = S->thi;
    if (S->ph == 3 && rmode) {                  /* the recovery rotation: slots 0, 1 at its start */
      Q2_REG(Q2_CMD0 + 0x14) = (Q2_OP_SLOT_AT << 4) | 0x80u;
      Q2_REG(Q2_CMD0 + 0x00) = (uint32_t)rgw[S->v >> 5];
      Q2_REG(Q2_CMD0 + 0x10) = 0u << 24;
      Q2_REG(Q2_PUSH) = S->tone;
      Q2_REG(Q2_CMD0 + 0x00) = rphase[S->v >> 5];
      Q2_REG(Q2_CMD0 + 0x10) = 1u << 24;
      Q2_REG(Q2_PUSH) = S->tone;
      Q2_REG(Q2_CMD0 + 0x00) = 0;
      Q2_REG(Q2_CMD0 + 0x14) = (Q2_OP_START_AT << 4) | 0x80u;
    }
    Q2_REG(Q2_CMD0 + 0x10) = w & 0xff000000u;
    Q2_REG(Q2_PUSH) = S->tone;
    S->n++;
    uint32_t t2 = S->tlo + (w & 0xffffffu);
    if (t2 < S->tlo) S->thi = (S->thi + 1) & 0xffffu;
    S->tlo = t2;
  }
  uint64_t end = 0;
  for (uint32_t t = 0; t < nt; t++) {
    uint64_t e = ((((uint64_t)TS[t].thi << 32) | TS[t].tlo) - Q2_PLAYER_OFFSET);
    if (e < T) e += 1ull << 48;
    if (e > end) end = e;
  }
  return end;
}

/* One shot of one tone (the fast path): returns the end of the sequence (system time). */
static __attribute__((noinline)) uint64_t single_shot(uint32_t tdrv, uint32_t m, uint32_t seed, uint64_t T,
                                                     uint64_t tnow, int32_t iclif, uint32_t rmode, uint32_t rblk,
                                                     uint32_t rlen, uint32_t qmask, uint32_t half, uint32_t hmask) {
  /* the start command's constant registers, then only time and block per start */
  uint64_t tp = T + Q2_PLAYER_OFFSET;
  uint32_t tlo = (uint32_t)tp, thi = (uint32_t)(tp >> 32) & 0xffffu;
  uint32_t seen = (uint32_t)tnow + Q2_PLAYER_OFFSET;   /* player time known to have passed (low word) */
  Q2_REG(Q2_CMD0 + 0x00) = 0;
  Q2_REG(Q2_CMD0 + 0x08) = thi;
  Q2_REG(Q2_CMD0 + 0x0C) = 0;
  Q2_REG(Q2_CMD0 + 0x14) = (Q2_OP_START_AT << 4) | 0x80u;
  uint32_t x = seed, v = 0, n = 0, left = (uint32_t)m;   /* v: 32 x the product so far */
  uint32_t ic = iclif >= 0 ? (uint32_t)iclif : 0, icw = cw[ic];
  for (;;) {
    uint32_t c, w;
    if (left) {
      x ^= x << 13;
      x ^= x >> 17;
      x ^= x << 5;
      c = (uint32_t)(((uint64_t)x * 24u) >> 32);
      v = mul[v + c];
    } else if (rmode) {                          /* the recovery rotation: slots 0, 1 at its start */
      if ((n & hmask) == 0) {
        if (n >= half) {
          uint32_t tw = ring[(n - half) & qmask];
          while ((int32_t)(seen - tw) < 0) seen = (uint32_t)now64() + Q2_PLAYER_OFFSET;
        }
        ring[n & qmask] = tlo;
      }
      Q2_REG(Q2_CMD0 + 0x04) = tlo;
      Q2_REG(Q2_CMD0 + 0x14) = (Q2_OP_SLOT_AT << 4) | 0x80u;
      Q2_REG(Q2_CMD0 + 0x00) = (uint32_t)rgw[v >> 5];
      Q2_REG(Q2_CMD0 + 0x10) = 0u << 24;
      Q2_REG(Q2_PUSH) = tdrv;
      Q2_REG(Q2_CMD0 + 0x00) = rphase[v >> 5];
      Q2_REG(Q2_CMD0 + 0x10) = 1u << 24;
      Q2_REG(Q2_PUSH) = tdrv;
      Q2_REG(Q2_CMD0 + 0x00) = 0;
      Q2_REG(Q2_CMD0 + 0x14) = (Q2_OP_START_AT << 4) | 0x80u;
      c = 0;
      w = (rlen & 0xffffffu) | (rblk << 24);
      goto push;
    } else {
      c = inv[v >> 5];
    }
    w = cw[c];
    if (w & 0xffffffu) {
      if ((n & hmask) == 0) {                   /* every SQ/2 starts: start n - SQ/2 has begun */
        if (n >= half) {
          uint32_t tw = ring[(n - half) & qmask];
          while ((int32_t)(seen - tw) < 0) seen = (uint32_t)now64() + Q2_PLAYER_OFFSET;
        }
        ring[n & qmask] = tlo;
      }
    push:
      Q2_REG(Q2_CMD0 + 0x04) = tlo;
      Q2_REG(Q2_CMD0 + 0x10) = w & 0xff000000u;
      Q2_REG(Q2_PUSH) = tdrv;
      n++;
      uint32_t t2 = tlo + (w & 0xffffffu);
      if (t2 < tlo) {
        thi = (thi + 1) & 0xffffu;
        Q2_REG(Q2_CMD0 + 0x08) = thi;
      }
      tlo = t2;
    }
    if (!left) break;
    if (iclif >= 0) {
      v = mul[v + ic];
      if (icw & 0xffffffu) {
        if ((n & hmask) == 0) {
          if (n >= half) {
            uint32_t tw = ring[(n - half) & qmask];
            while ((int32_t)(seen - tw) < 0) seen = (uint32_t)now64() + Q2_PLAYER_OFFSET;
          }
          ring[n & qmask] = tlo;
        }
        Q2_REG(Q2_CMD0 + 0x04) = tlo;
        Q2_REG(Q2_CMD0 + 0x10) = icw & 0xff000000u;
        Q2_REG(Q2_PUSH) = tdrv;
        n++;
        uint32_t t2 = tlo + (icw & 0xffffffu);
        if (t2 < tlo) {
          thi = (thi + 1) & 0xffffu;
          Q2_REG(Q2_CMD0 + 0x08) = thi;
        }
        tlo = t2;
      }
    }
    left--;
  }
  uint64_t tend = (((uint64_t)thi << 32) | tlo) - Q2_PLAYER_OFFSET;
  if (tend < T) tend += 1ull << 48;
  return tend;
}

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t nrows = (uint32_t)P[0], shots = (uint32_t)P[1], reps = (uint32_t)P[2];
  uint64_t relax = (uint32_t)P[3], woff = (uint32_t)P[4], lead = (uint32_t)P[5];
  uint32_t tdrv = (uint32_t)P[6], tro = (uint32_t)P[7], ro = (uint32_t)P[8];
  int32_t rgain = P[9];
  uint32_t br = (uint32_t)P[10], al = (uint32_t)P[11];
  uint64_t gap = (uint32_t)P[12];
  uint32_t piblk = (uint32_t)P[13];
  int32_t iclif = P[14];
  uint32_t sq = (uint32_t)P[15];
  uint32_t nt = (uint32_t)P[NT0], nro = (uint32_t)P[NT0 + 1];
  if (nt < 1) nt = 1;
  if (nt > MAXT) nt = MAXT;
  if (nro < 1) nro = 1;
  if (nro > MAXRO) nro = MAXRO;
  for (uint32_t t = 0; t < nt; t++) tones[t] = t ? (uint32_t)P[TONES0 + t] : tdrv;
  for (uint32_t i = 0; i < nro; i++) ros[i] = i ? (uint32_t)P[ROS0 + i] : ro;
  for (uint32_t c = 0; c < 24; c++) cw[c] = ((uint32_t)P[16 + c] & 0xffffffu) | ((uint32_t)P[40 + c] << 24);
  for (uint32_t a = 0; a < 24; a++)
    for (uint32_t b = 0; b < 24; b++) {
      uint32_t i = 24u * a + b;
      mul[32u * b + a] = (uint16_t)(32u * (((uint32_t)P[64 + (i >> 2)] >> (8u * (i & 3u))) & 0xffu));
    }
  for (uint32_t i = 0; i < 24; i++) inv[i] = (uint8_t)((uint32_t)P[208 + (i >> 2)] >> (8u * (i & 3u)));   /* by v, not 32 v */
  uint32_t rmode = (uint32_t)P[RCFG], rblk = (uint32_t)P[RCFG + 1], rlen = (uint32_t)P[RCFG + 2];
  int32_t pigain = P[RCFG + 3];
  if (rmode)
    for (uint32_t c = 0; c < 24; c++) {     /* the inverse (conjugate) of Clifford c's quaternion */
      int32_t q0 = P[QUAT0 + 2 * c], q1 = P[QUAT0 + 2 * c + 1], S, C, M;
      int32_t w = lo16(q0) << 14, x = -(hi16(q0) << 14), y = -(lo16(q1) << 14), z = -(hi16(q1) << 14);
      uint32_t a1 = cordic(x, y, &S);
      uint32_t a2 = cordic(w, z, &C);
      uint32_t h = cordic(C, S, &M);         /* theta / 2, 0 .. 1/4 turn */
      rgw[c] = (int32_t)(((h >> 14) * (uint32_t)pigain) >> 16);
      rphase[c] = a1 - a2;
    }
  if (nrows > MAXROWS) nrows = MAXROWS;
  if (al < 1) al = 1;
  if (al > 20) al = 20;
  if (sq < 1) sq = 1;
  if (sq > MAXSQ) sq = MAXSQ;
  uint32_t qm = 1;
  while (qm * 2 <= sq) qm *= 2;   /* a power of two: the ring index is a mask */
  uint32_t qmask = qm - 1, half = qm >> 1 ? qm >> 1 : 1, hmask = half - 1;
  uint64_t amask = (1ull << al) - 1;
  uint64_t T = (now64() + lead + amask) & ~amask;
  q2_mark((uint32_t)T);
  q2_slot(tro, 0, rgain);
  uint64_t prev = 0;
  uint32_t k = 0;
  for (uint32_t r = 0; r < reps; r++) {
    for (uint32_t p = 0; p < nrows; p++) {
      volatile int32_t *R = P + ROW0 + ROWW * p;
      int32_t m = R[0];
      uint32_t seed = (uint32_t)R[1];
      uint64_t Dref = ((uint64_t)(uint32_t)R[2] + 1) & ~1ull;
      for (uint32_t s = 0; s < shots; s++) {
        uint64_t Tr;
        uint64_t tnow;
        while ((tnow = now64()) < prev) {
        }
        if (m < 0) {
          if (m == -2) q2_start_at(tdrv, piblk, T + Q2_PLAYER_OFFSET);
          Tr = T + Dref;
        } else if (nt > 1) {
          uint64_t tend = multi_shot(nt, tones, (uint32_t)m, seed, T, (uint32_t)tnow, iclif, rmode, rblk, rlen,
                                     qmask, half, hmask);
          Tr = (tend + gap + 1) & ~1ull;
        } else {
          uint64_t tend = single_shot(tdrv, (uint32_t)m, seed, T, tnow, iclif, rmode, rblk, rlen, qmask, half,
                                      hmask);
          Tr = (tend + gap + 1) & ~1ull;
        }
        q2_start_at(tro, br, Tr + Q2_PLAYER_OFFSET);
        for (uint32_t i = 0; i < nro; i++) q2_avg_window(ros[i], 1, Tr + woff, 0, p);
        prev = Tr;
        T = (Tr + relax + amask) & ~amask;
        k++;
      }
    }
  }
  q2_mark(k);
  return 0;
}
