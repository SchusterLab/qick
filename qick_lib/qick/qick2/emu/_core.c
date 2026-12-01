/* Event-driven QICK II tone-player engine (C core of qick.qick2.emu).
 *
 * The same machine as engine_py.py (and the reference player_emu.py, and the Lean model):
 * phases 0 (inputs), A (boundary), B (command), D (decision), C (emit), P (dispatch), in
 * that order, the same records and faults; quiet cycles are skipped by next_event /
 * skip_to. Plain C99, no Python headers: loaded with ctypes, compiled on first use.
 * Arithmetic is modulo 2^64 (uint64) and every reduction is modulo a power of two that
 * divides 2^64, so it equals the reference's unbounded integers for every configuration
 * the Python side accepts (engine_c.fits).
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>

#if defined(_WIN32)
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif

typedef int64_t i64;
typedef uint64_t u64;
#define INF ((i64)1 << 62)
#define NBUS 1024
#define RW 20 /* record row width: kind + up to 18 fields (+1 spare) */

enum { R_PULSE = 1, R_BOUND, R_CMD, R_QUEUED, R_SHORT, R_SLOTLATE, R_ORDER, R_DECIDE, R_MISS, R_GAP };
enum { K_LATE = 0, K_OVERLAP, K_STALE, K_UNDERRUN };
enum { N_STOP = 0, N_FIXED, N_LOOKUP, N_LOOP };
enum { I_START = 0, I_STARTAT, I_SLOT, I_SLOTAT, I_FRAME, I_BUS };

typedef struct { int8_t sl; i64 v; } Src;

typedef struct {
    Src freq, phase, gain, dur, inc, frate, grate;
    i64 env; int frame, when, toff, ramp;
} Pul;

typedef struct { i64 pulse, dt, sub; } Ent;

typedef struct {
    i64 start, n, len, reps; int lvl; int nk;
    i64 fixed; int nbits; i64 bits[4]; i64 tgt0, ntgt;      /* lookup: tgt[tgt0 .. tgt0+ntgt) */
    int llvl; i64 lcount, lbody, lexit;                       /* loop (-1: exit None) */
} Blk;

#define SMAX 16 /* parameter slots per tone (engine_c.fits checks) */
typedef struct { i64 b, base, dend, start, n, k, avail; u64 snap[SMAX]; } Desc;
typedef struct { i64 arr, S, blk, addr; int ok; i64 eidx, pidx; u64 snap[SMAX]; } Tok;

typedef struct {
    /* configuration */
    i64 kE, pipe, fifocap, dq, dlead, lw, lmin, cnotice, spc, rf, nS, nL, nF, ovl;
    u64 mask, emask, smask, gwm;
    /* tables */
    int nP; Pul *pul; i64 nSd; Ent *ent; int nB; Blk *blk; i64 *tgt; u64 *steps;
    /* state */
    i64 t;
    int has_mode; i64 mb, mbase, mit;
    int has_ev; i64 ev;
    u64 *base; int *sp_has; u64 *sp_val; i64 *sp_T;
    i64 *cnt, *nclr;
    u64 *snap;                     /* current snapshot (owned) */
    u64 *frames;
    int8_t bus_has[NBUS]; int8_t bus_val[NBUS]; i64 bus_t[NBUS];
    i64 busy;
    int has_dec; i64 decx, dect;
    i64 went;
    i64 *pend; i64 npend, cpend;   /* rows of 3: T, b, rd */
    Desc *desc; int ndesc, cdesc;
    i64 fins[16]; int nfins;
    Tok *ring; int fhead, nfifo, rcap, nmiss;   /* FIFO as a ring, fhead = head */
    int has_lastS; i64 lastS;
    int8_t *hz_has; i64 *hz0, *hzb; int hz_head;   /* ring of pipe entries, head = oldest */
    int flags[4];
    int has_first; i64 f_kind, f_t, f_blk, f_hasaddr, f_addr;
    /* log */
    i64 *log; i64 nlog, clog;
    int track; u64 *snaps; i64 nsnaps, csnaps;
    int wtrack; u64 *ws; i64 nws, cws;   /* slot snapshot of every pulse start, kept (windows) */
    i64 npulse, nemit, last_input;
    /* per-step inputs */
    i64 *in; int nin, cin;         /* rows of 4: kind, a, b, c */
    int err;
} E;

static u64 *snew(E *e) { return (u64 *)calloc((size_t)(e->nS > 0 ? e->nS : 1), sizeof(u64)); }
static i64 imod(i64 a, i64 n) { i64 r = a % n; return r < 0 ? r + n : r; }

static i64 *rec(E *e, i64 kind) {
    if (e->nlog == e->clog) {
        e->clog = e->clog ? 2 * e->clog : 64;
        e->log = (i64 *)realloc(e->log, sizeof(i64) * RW * e->clog);
    }
    i64 *r = e->log + RW * e->nlog++;
    memset(r, 0, sizeof(i64) * RW);
    r[0] = kind;
    return r;
}

static void fault(E *e, int kind, i64 t, i64 blk, int hasaddr, i64 addr) {
    e->flags[kind] = 1;
    if (!e->has_first) {
        e->has_first = 1; e->f_kind = kind; e->f_t = t; e->f_blk = blk;
        e->f_hasaddr = hasaddr; e->f_addr = addr;
    }
}

static i64 val(E *e, const Src *s, const u64 *snap) {
    return s->sl ? (i64)snap[imod(s->v, e->nS)] : s->v;
}

static Blk *getblk(E *e, i64 b) { return (b >= 0 && b < e->nB) ? &e->blk[b] : 0; }

static void slots(E *e, u64 *out) {
    for (i64 i = 0; i < e->nS; i++) {
        u64 v = e->base[i];
        for (i64 l = 0; l < e->nL; l++) v += e->steps[i * e->nL + l] * (u64)e->cnt[l];
        out[i] = v & e->smask;
    }
}

static i64 desc_seen(E *e, i64 t) {
    i64 n = e->ndesc;
    for (int i = 0; i < e->nfins; i++) if (t < e->fins[i] + 2) n++;
    return n;
}

static void hand_over(E *e, i64 b, Blk *k, i64 base, i64 t) {
    if (!k->n) return;
    if (e->ndesc == e->cdesc) {
        e->cdesc = e->cdesc ? 2 * e->cdesc : 8;
        e->desc = (Desc *)realloc(e->desc, sizeof(Desc) * e->cdesc);
    }
    Desc *d = &e->desc[e->ndesc++];
    d->b = b; d->base = base; d->dend = base + k->len; d->start = k->start; d->n = k->n; d->k = 0;
    d->avail = t + 2; memcpy(d->snap, e->snap, sizeof(u64) * e->nS);
}

static void enter(E *e, i64 b, i64 base, i64 t) {
    Blk *k = getblk(e, b);
    if (!k) {
        e->has_mode = 0;
        i64 *r = rec(e, R_MISS); r[1] = 0; r[2] = b; r[3] = t; r[4] = b;
        return;
    }
    e->has_mode = 1; e->mb = b; e->mbase = base; e->mit = 0;
    slots(e, e->snap);
    e->has_dec = 0;
    e->went = t;
    hand_over(e, b, k, base, t);
}

/* tg: -2 missing target, -1 stop, else block */
static void target(E *e, i64 b, i64 D, i64 tg, i64 t) {
    if (tg == -2) {
        e->has_mode = 0;
        i64 *r = rec(e, R_MISS); r[1] = 1; r[2] = b; r[3] = t; r[4] = b;
    } else if (tg == -1) {
        e->has_mode = 0;
    } else {
        enter(e, tg, D, t);
    }
}

static void clear_lvl(E *e, i64 l) { e->cnt[l] = 0; e->nclr[l]++; }

static int ready(E *e, i64 t) {
    if (e->has_ev && e->ev + 1 == t) return 0;
    if (desc_seen(e, t) >= e->dq) return 0;
    Blk *k = &e->blk[e->mb];
    if (e->mit + 1 < k->reps) return 1;
    if (k->nk == N_LOOKUP && e->lw != 0) return e->has_dec && e->dect + e->dlead <= t + e->kE;
    if (k->nk == N_FIXED || k->nk == N_LOOP) return e->went + e->lmin <= t;
    return 1;
}

static void phase_a(E *e, i64 t) {
    i64 b = e->mb, base = e->mbase, it = e->mit;
    Blk *k = &e->blk[b];
    i64 D = base + k->len;
    i64 *r = rec(e, R_BOUND); r[1] = b; r[2] = D; r[3] = t;
    e->has_ev = 1; e->ev = t;
    if (it + 1 < k->reps) {
        if (k->lvl >= 0) e->cnt[imod(k->lvl, e->nL)]++;
        e->mbase = D; e->mit = it + 1;
        slots(e, e->snap);
        e->has_dec = 0;
        e->went = t;
        hand_over(e, b, k, D, t);
        return;
    }
    if (k->lvl >= 0) clear_lvl(e, imod(k->lvl, e->nL));
    switch (k->nk) {
    case N_STOP: e->has_mode = 0; break;
    case N_FIXED: enter(e, k->fixed, D, t); break;
    case N_LOOKUP: {
        if (e->lw == 0) { e->has_mode = 0; break; }
        i64 x = e->has_dec ? e->decx : 0;
        i64 tg = x < k->ntgt ? e->tgt[k->tgt0 + x] : -2;
        target(e, b, D, tg, t);
        break;
    }
    case N_LOOP: {
        i64 l = imod(k->llvl, e->nL);
        if (e->cnt[l] + 1 < k->lcount) {
            e->cnt[l]++;
            enter(e, k->lbody, D, t);
        } else {
            clear_lvl(e, l);
            target(e, b, D, k->lexit, t);
        }
        break;
    }
    }
}

static inline Tok *FQ(E *e, int i) { int j = e->fhead + i; if (j >= e->rcap) j -= e->rcap; return &e->ring[j]; }

static void fifo_push(E *e, i64 arr, i64 S, i64 blk, i64 addr, int ok, i64 eidx, i64 pidx, const u64 *snap) {
    if (e->nfifo == e->rcap) {          /* grow (only after an import of a fuller FIFO) */
        int nc = 2 * e->rcap;
        Tok *r = (Tok *)malloc(sizeof(Tok) * nc);
        for (int i = 0; i < e->nfifo; i++) r[i] = *FQ(e, i);
        free(e->ring); e->ring = r; e->rcap = nc; e->fhead = 0;
    }
    Tok *k = FQ(e, e->nfifo);
    e->nfifo++;
    k->arr = arr; k->S = S; k->blk = blk; k->addr = addr; k->ok = ok; k->eidx = eidx; k->pidx = pidx;
    memcpy(k->snap, snap, sizeof(u64) * e->nS);
    if (!ok) e->nmiss++;
}

static void emit(E *e, i64 t) {
    Desc *d = &e->desc[0];
    i64 a = d->start + d->k;
    d->k++;
    i64 db = d->b, dbase = d->base, dend = d->dend;
    u64 snap[SMAX];
    memcpy(snap, d->snap, sizeof(u64) * e->nS);
    if (d->k >= d->n) {
        memmove(&e->desc[0], &e->desc[1], sizeof(Desc) * (e->ndesc - 1));
        e->ndesc--;
        e->fins[e->nfins++] = t;
    }
    e->nemit++;
    if (a >= e->nSd) {
        fifo_push(e, t + e->pipe, 0, db, a, 0, -1, -1, snap);
        i64 *r = rec(e, R_MISS); r[1] = 2; r[2] = a; r[3] = t; r[4] = db;
        return;
    }
    Ent *en = &e->ent[a];
    if (en->pulse < 0 || en->pulse >= e->nP) {
        fifo_push(e, t + e->pipe, 0, db, a, 0, -1, -1, snap);
        i64 *r = rec(e, R_MISS); r[1] = 3; r[2] = en->pulse; r[3] = t; r[4] = db;
        return;
    }
    Pul *p = &e->pul[en->pulse];
    i64 toff = p->toff < 0 ? 0 : (i64)snap[p->toff];
    i64 S = dbase + en->dt + toff;
    fifo_push(e, t + e->pipe, S, db, a, 1, a, en->pulse, snap);
    int bad = (e->has_lastS && S <= e->lastS) || dend <= S;
    e->has_lastS = 1; e->lastS = S;
    if (bad) { i64 *r = rec(e, R_ORDER); r[1] = db; r[2] = a; r[3] = S; r[4] = t; }
}

static void start(E *e, Tok *k, i64 t) {
    Pul *p = &e->pul[k->pidx];
    Ent *en = &e->ent[k->eidx];
    u64 *snap = k->snap;
    u64 mask = e->mask, emask = e->emask;
    int fi = p->frame;
    u64 inc = (u64)val(e, &p->inc, snap);
    u64 f0 = e->frames[fi];
    u64 fb = p->when == 1 ? (f0 + inc) & mask : f0;
    u64 fa = p->when == 2 ? (fb + inc) & mask : fb;
    i64 dur = val(e, &p->dur, snap);
    u64 frate = (u64)val(e, &p->frate, snap) & emask;
    i64 sub = imod(en->sub, e->spc);
    i64 tAbs = t * e->spc + sub;
    u64 q = 0;
    if (p->ramp) {
        i64 tri = dur * (dur - 1) / 2;
        u64 qa = ((frate * (u64)tri) & emask) >> e->rf;
        if (p->ramp == 1) {
            u64 dF = ((frate * (u64)dur) & emask) >> e->rf;
            q = (qa - dF * (u64)(tAbs + dur)) & mask;
        } else {
            q = qa & mask;
        }
    }
    u64 fr = (u64)val(e, &p->freq, snap) & mask;
    i64 ph0 = val(e, &p->phase, snap);
    i64 gain = val(e, &p->gain, snap);
    u64 gr = (u64)val(e, &p->grate, snap) & (e->gwm - 1);
    i64 grs = gr >= (e->gwm >> 1) ? (i64)gr - (i64)e->gwm : (i64)gr;
    i64 *r = rec(e, R_PULSE);
    r[1] = t; r[2] = k->S; r[3] = sub; r[4] = k->blk; r[5] = k->addr; r[6] = k->pidx; r[7] = (i64)fr;
    r[8] = (i64)((fr * (u64)tAbs + fb + (u64)ph0) & mask); r[9] = gain; r[10] = p->env; r[11] = dur;
    r[12] = (i64)frate; r[13] = grs; r[14] = (i64)q; r[15] = (i64)fb; r[16] = ph0; r[17] = tAbs;
    r[18] = e->busy;
    if (e->track) {
        if (e->nsnaps == e->csnaps) {
            e->csnaps = e->csnaps ? 2 * e->csnaps : 256;
            e->snaps = (u64 *)realloc(e->snaps, sizeof(u64) * e->nS * e->csnaps);
        }
        memcpy(e->snaps + e->nS * e->nsnaps++, snap, sizeof(u64) * e->nS);
    }
    if (e->wtrack) {
        if (e->nws == e->cws) {
            e->cws = e->cws ? 2 * e->cws : 256;
            e->ws = (u64 *)realloc(e->ws, sizeof(u64) * e->nS * e->cws);
        }
        memcpy(e->ws + e->nS * e->nws++, snap, sizeof(u64) * e->nS);
    }
    e->npulse++;
    e->frames[fi] = (fa + q) & mask;
    if (tAbs + dur > e->busy) e->busy = tAbs + dur;
}

static void faults_of(E *e, i64 from) {
    for (i64 i = from; i < e->nlog; i++) {
        i64 *r = e->log + RW * i;
        switch (r[0]) {
        case R_PULSE:
            if (r[1] != r[2]) fault(e, K_LATE, r[1], r[4], 1, r[5]);
            if (r[17] < r[18] && !e->ovl) fault(e, K_OVERLAP, r[1], r[4], 1, r[5]);
            break;
        case R_BOUND: case R_CMD:
            if (r[3] + e->kE != r[2]) fault(e, K_LATE, r[3], r[1], 0, 0);
            break;
        case R_SLOTLATE: fault(e, K_LATE, r[2], r[1], 0, 0); break;
        case R_QUEUED: case R_SHORT: case R_GAP: fault(e, K_LATE, r[3], r[1], 0, 0); break;
        case R_ORDER: fault(e, K_LATE, r[4], r[1], 1, r[2]); break;
        case R_DECIDE:
            if (r[3] + e->dlead != r[2]) fault(e, K_LATE, r[3], r[1], 0, 0);
            if (!r[4]) fault(e, K_STALE, r[3], r[1], 0, 0);
            break;
        case R_MISS: fault(e, K_UNDERRUN, r[3], r[4], r[1] == 2, r[2]); break;
        }
    }
}

static i64 horizon(E *e, i64 *hb) {
    if (e->ndesc) { *hb = e->desc[0].b; return e->desc[0].base; }
    if (e->has_mode) { *hb = e->mb; return e->mbase + e->blk[e->mb].len; }
    if (e->npend) { *hb = e->pend[1]; return e->pend[0]; }
    return INF;   /* none */
}

static void inputs(E *e, i64 t) {
    i64 kE = e->kE;
    /* short notices, then late timed slot writes (held set as the reference) */
    for (int i = 0; i < e->nin; i++) {
        i64 *c = e->in + 4 * i;
        if (c[0] == I_STARTAT && c[2] < t + e->cnotice) { i64 *r = rec(e, R_SHORT); r[1] = c[1]; r[2] = c[2]; r[3] = t; }
    }
    int held[64];
    for (i64 j = 0; j < e->nS; j++) held[j] = e->sp_has[j];
    for (int i = 0; i < e->nin; i++) {
        i64 *c = e->in + 4 * i;
        if (c[0] != I_SLOTAT) continue;
        i64 j = imod(c[1], e->nS);
        if (c[3] < t + kE || held[j]) { i64 *r = rec(e, R_SLOTLATE); r[1] = j; r[2] = t; }
        held[j] = c[3] >= t + kE;
    }
    for (int i = 0; i < e->nin; i++) {
        i64 *c = e->in + 4 * i;
        if (c[0] != I_BUS) continue;
        if (c[1] < 0 || c[1] >= NBUS) { e->err = 1; continue; }
        e->bus_has[c[1]] = 1; e->bus_val[c[1]] = c[2] != 0; e->bus_t[c[1]] = t;
    }
    for (int i = 0; i < e->nin; i++) {
        i64 *c = e->in + 4 * i;
        switch (c[0]) {
        case I_START: case I_STARTAT:
            if (e->npend == e->cpend) {
                e->cpend = e->cpend ? 2 * e->cpend : 16;
                e->pend = (i64 *)realloc(e->pend, sizeof(i64) * 3 * e->cpend);
            }
            e->pend[3 * e->npend] = c[0] == I_START ? t + e->cnotice : c[2];
            e->pend[3 * e->npend + 1] = c[1];
            e->pend[3 * e->npend + 2] = t + (e->cnotice - kE);
            e->npend++;
            break;
        case I_SLOT: e->base[imod(c[1], e->nS)] = (u64)c[2] & e->smask; break;
        case I_SLOTAT: {
            i64 j = imod(c[1], e->nS);
            if (c[3] < t + kE) { e->base[j] = (u64)c[2] & e->smask; e->sp_has[j] = 0; }
            else { e->sp_has[j] = 1; e->sp_val[j] = (u64)c[2] & e->smask; e->sp_T[j] = c[3]; }
            break;
        }
        case I_FRAME: e->frames[imod(c[1], e->nF)] = (u64)c[2] & e->mask; break;
        }
    }
}

/* one cycle; returns 1 if a boundary record was made */
static int step(E *e) {
    i64 t = e->t, kE = e->kE;
    i64 from = e->nlog;
    if (e->nin) { e->last_input = t; inputs(e, t); }
    for (i64 j = 0; j < e->nS; j++)
        if (e->sp_has[j] && e->sp_T[j] <= t + kE) { e->base[j] = e->sp_val[j]; e->sp_has[j] = 0; }
    int bound = 0;
    /* A */
    if (e->has_mode && e->mbase + e->blk[e->mb].len <= t + kE && ready(e, t)) { phase_a(e, t); bound = 1; }
    /* B */
    if (e->npend) {
        if (!e->has_mode) {
            i64 T = e->pend[0], b = e->pend[1], rd = e->pend[2];
            if (T <= t + kE && rd <= t && !(e->has_ev && e->ev + 1 == t) && desc_seen(e, t) < e->dq) {
                memmove(e->pend, e->pend + 3, sizeof(i64) * 3 * (e->npend - 1));
                e->npend--;
                e->has_ev = 1; e->ev = t;
                for (i64 l = 0; l < e->nL; l++) e->cnt[l] = 0;
                i64 *r = rec(e, R_CMD); r[1] = b; r[2] = T; r[3] = t;
                enter(e, b, T, t);
            }
        }
        for (i64 i = 0; i < e->npend; i++)
            if (e->pend[3 * i] == t + kE) { i64 *r = rec(e, R_QUEUED); r[1] = e->pend[3 * i + 1]; r[2] = e->pend[3 * i]; r[3] = t; }
    }
    /* D */
    if (e->has_mode && !e->has_dec) {
        Blk *k = &e->blk[e->mb];
        if (k->nk == N_LOOKUP && e->lw && e->mit + 1 >= k->reps) {
            i64 D = e->mbase + k->len;
            if (D <= t + e->dlead) {
                int nb = k->nbits < (e->lw < 4 ? e->lw : 4) ? k->nbits : (e->lw < 4 ? (int)e->lw : 4);
                i64 v = 0; int ok = 1;
                for (int j = nb - 1; j >= 0; j--) {
                    i64 bit = k->bits[j];
                    if (bit >= 0 && bit < NBUS && e->bus_has[bit] && e->went <= e->bus_t[bit]) v = (e->bus_val[bit] ? 1 : 0) + 2 * v;
                    else { v = 2 * v; ok = 0; }
                }
                e->has_dec = 1; e->decx = v; e->dect = t;
                i64 *r = rec(e, R_DECIDE); r[1] = e->mb; r[2] = D; r[3] = t; r[4] = ok;
            }
        }
    }
    /* C */
    if (e->ndesc && e->nfifo < e->fifocap && e->desc[0].avail <= t) emit(e, t);
    /* horizon */
    i64 hb = 0, h = horizon(e, &hb);
    /* P */
    if (e->nmiss) {
        int w = 0, n = e->nfifo;
        Tok *tmp = (Tok *)malloc(sizeof(Tok) * (n ? n : 1));
        for (int i = 0; i < n; i++) {
            Tok *k = FQ(e, i);
            if (!k->ok && k->arr <= t) { e->nmiss--; continue; }
            tmp[w++] = *k;
        }
        e->fhead = 0; e->nfifo = w;
        memcpy(e->ring, tmp, sizeof(Tok) * w);
        free(tmp);
    }
    if (e->nfifo && FQ(e, 0)->arr <= t) {
        Tok *k = FQ(e, 0);
        if (k->S <= t) {
            if (++e->fhead == e->rcap) e->fhead = 0;
            e->nfifo--;
            start(e, k, t);
        }
    } else if (e->pipe) {
        int i = e->hz_head;
        if (e->hz_has[i] && e->hz0[i] <= t) { i64 *r = rec(e, R_GAP); r[1] = e->hzb[i]; r[2] = e->hz0[i]; r[3] = t; }
    }
    if (e->pipe) {
        int i = e->hz_head;
        e->hz_has[i] = h != INF; e->hz0[i] = h; e->hzb[i] = hb;
        e->hz_head = i + 1 == e->pipe ? 0 : i + 1;
    }
    if (e->nfins) {
        int w = 0;
        for (int i = 0; i < e->nfins; i++) if (t + 1 < e->fins[i] + 2) e->fins[w++] = e->fins[i];
        e->nfins = w;
    }
    if (e->nlog > from) faults_of(e, from);
    e->t = t + 1;
    e->nin = 0;
    return bound;
}

static i64 dq_time(E *e, i64 t0) {
    i64 k = e->dq - e->ndesc;
    if (k <= 0) return INF;
    if (e->nfins < k) return t0;
    i64 f = e->fins[e->nfins - k] + 2;
    return f > t0 ? f : t0;
}

#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define MIN(a, b) ((a) < (b) ? (a) : (b))

API i64 emu_next_event(E *e) {
    i64 t0 = e->t, kE = e->kE, c = INF;
    for (i64 j = 0; j < e->nS; j++) if (e->sp_has[j]) c = MIN(c, MAX(t0, e->sp_T[j] - kE));
    if (e->has_mode) {
        Blk *k = &e->blk[e->mb];
        i64 D = e->mbase + k->len;
        i64 ca = MAX(MAX(t0, D - kE), dq_time(e, t0));
        if (e->mit + 1 < k->reps) {
        } else if (k->nk == N_LOOKUP && e->lw) {
            if (!e->has_dec) { ca = INF; c = MIN(c, MAX(t0, D - e->dlead)); }
            else ca = MAX(ca, e->dect + e->dlead - kE);
        } else if (k->nk == N_FIXED || k->nk == N_LOOP) {
            ca = MAX(ca, e->went + e->lmin);
        }
        if (ca < INF && e->has_ev && ca == e->ev + 1) ca++;
        c = MIN(c, ca);
    }
    if (e->npend) {
        if (!e->has_mode) {
            i64 cb = MAX(MAX(t0, e->pend[0] - kE), MAX(e->pend[2], dq_time(e, t0)));
            if (cb < INF && e->has_ev && cb == e->ev + 1) cb++;
            c = MIN(c, cb);
        }
        for (i64 i = 0; i < e->npend; i++) if (e->pend[3 * i] - kE >= t0) c = MIN(c, e->pend[3 * i] - kE);
    }
    if (e->ndesc && e->nfifo < e->fifocap) c = MIN(c, MAX(t0, e->desc[0].avail));
    i64 arr_head = INF;
    if (e->nfifo) {
        if (e->nmiss)
            for (int i = 0; i < e->nfifo; i++) if (!FQ(e, i)->ok) c = MIN(c, MAX(t0, FQ(e, i)->arr));
        Tok *h = FQ(e, 0);
        arr_head = h->arr;
        if (h->ok) c = MIN(c, MAX(t0, MAX(h->arr, h->S)));
    }
    if (e->pipe && c > t0) {
        i64 lim = MIN(c, arr_head);
        int found = 0;
        for (i64 i = 0; i < e->pipe; i++) {
            i64 ci = t0 + i;
            if (ci >= lim) { found = 1; break; }
            int j = (int)((e->hz_head + i) % e->pipe);
            if (e->hz_has[j] && e->hz0[j] <= ci) { c = ci; found = 1; break; }
        }
        if (!found) {
            i64 hb, H = horizon(e, &hb);
            if (H != INF) {
                i64 cg = MAX(t0 + e->pipe, H);
                if (cg < lim) c = MIN(c, cg);
            }
        }
    }
    return c;
}

API void emu_skip_to(E *e, i64 c) {
    i64 k = c - e->t;
    if (k <= 0) return;
    if (e->pipe) {
        i64 hb, H = horizon(e, &hb);
        i64 n = k < e->pipe ? k : e->pipe;
        for (i64 i = 0; i < n; i++) {
            int j = e->hz_head;
            e->hz_has[j] = H != INF; e->hz0[j] = H; e->hzb[j] = hb;
            e->hz_head = (int)((j + 1) % e->pipe);
        }
    }
    if (e->nfins) {
        int w = 0;
        for (int i = 0; i < e->nfins; i++) if (e->fins[i] >= c - 1) e->fins[w++] = e->fins[i];
        e->nfins = w;
    }
    e->t = c;
}

API void emu_add_input(E *e, i64 kind, i64 a, i64 b, i64 c) {
    if (e->nin == e->cin) {
        e->cin = e->cin ? 2 * e->cin : 16;
        e->in = (i64 *)realloc(e->in, sizeof(i64) * 4 * e->cin);
    }
    i64 *r = e->in + 4 * e->nin++;
    r[0] = kind; r[1] = a; r[2] = b; r[3] = c;
}

/* one cycle with the inputs added since the last step; returns 1 on a boundary */
API int emu_step(E *e) { return step(e); }

/* Run to `until` (exclusive) with inputs rows (t, kind, a, b, c) sorted by t, starting at
 * row *pos. stop_bound > 0: return 1 after the stop_bound-th step that made a boundary record (state at the
 * start of the next cycle), with *pos at the next input row. Returns 0 at `until`. */
API int emu_run(E *e, i64 until, const i64 *ins, i64 nins, i64 *pos, int stop_bound) {
    i64 p = *pos;
    int nb = 0;
    for (;;) {
        while (p < nins && ins[5 * p] < e->t) p++;   /* inputs in the past are ignored */
        i64 ti = p < nins ? ins[5 * p] : INF;
        i64 c = emu_next_event(e);
        if (ti <= c) c = ti;
        if (c >= until) { emu_skip_to(e, until); *pos = p; return 0; }
        emu_skip_to(e, c);
        while (p < nins && ins[5 * p] == c) {
            const i64 *r = ins + 5 * p;
            emu_add_input(e, r[1], r[2], r[3], r[4]);
            p++;
        }
        int b = step(e);
        if (b && stop_bound && ++nb >= stop_bound) { *pos = p; return 1; }
    }
}

/* ------------------------------------------------------------------ construction */

/* cfg: kE pipe fifo dq dlead lw lmin cnotice spc rf nS nL nF ovl pw sw gw
 * pul: nP rows of 26: (sl, v) x 7 [freq phase gain dur inc frate grate], env, frame, when, toff, ramp
 * ent: nSd rows of 3; blk: nB rows of 18: start n len reps lvl nk fixed nbits b0 b1 b2 b3 tgt0 ntgt llvl lcount lbody lexit
 * tgt: targets (-1 stop); steps: nS*nL */
API E *emu_new(const i64 *cfg, i64 nP, const i64 *pul, i64 nSd, const i64 *ent, i64 nB, const i64 *blk,
               i64 ntgt, const i64 *tgt, const i64 *steps) {
    E *e = (E *)calloc(1, sizeof(E));
    e->kE = cfg[0]; e->pipe = cfg[1]; e->fifocap = cfg[2]; e->dq = cfg[3]; e->dlead = cfg[4]; e->lw = cfg[5];
    e->lmin = cfg[6]; e->cnotice = cfg[7]; e->spc = cfg[8]; e->rf = cfg[9]; e->nS = cfg[10]; e->nL = cfg[11];
    e->nF = cfg[12]; e->ovl = cfg[13];
    i64 pw = cfg[14], sw = cfg[15], gw = cfg[16];
    e->mask = pw >= 64 ? ~(u64)0 : (((u64)1 << pw) - 1);
    e->emask = pw + e->rf >= 64 ? ~(u64)0 : (((u64)1 << (pw + e->rf)) - 1);
    e->smask = sw >= 64 ? ~(u64)0 : (((u64)1 << sw) - 1);
    e->gwm = (u64)1 << (gw + e->rf);
    e->nP = (int)nP;
    e->pul = (Pul *)calloc((size_t)(nP ? nP : 1), sizeof(Pul));
    for (i64 i = 0; i < nP; i++) {
        const i64 *r = pul + 26 * i;
        Src *s[7] = {&e->pul[i].freq, &e->pul[i].phase, &e->pul[i].gain, &e->pul[i].dur, &e->pul[i].inc,
                     &e->pul[i].frate, &e->pul[i].grate};
        for (int k = 0; k < 7; k++) { s[k]->sl = (int8_t)r[2 * k]; s[k]->v = r[2 * k + 1]; }
        e->pul[i].env = r[14]; e->pul[i].frame = (int)r[15]; e->pul[i].when = (int)r[16];
        e->pul[i].toff = (int)r[17]; e->pul[i].ramp = (int)r[18];
    }
    e->nSd = nSd;
    e->ent = (Ent *)calloc((size_t)(nSd ? nSd : 1), sizeof(Ent));
    for (i64 i = 0; i < nSd; i++) { e->ent[i].pulse = ent[3 * i]; e->ent[i].dt = ent[3 * i + 1]; e->ent[i].sub = ent[3 * i + 2]; }
    e->nB = (int)nB;
    e->blk = (Blk *)calloc((size_t)(nB ? nB : 1), sizeof(Blk));
    for (i64 i = 0; i < nB; i++) {
        const i64 *r = blk + 18 * i;
        Blk *k = &e->blk[i];
        k->start = r[0]; k->n = r[1]; k->len = r[2]; k->reps = r[3]; k->lvl = (int)r[4]; k->nk = (int)r[5];
        k->fixed = r[6]; k->nbits = (int)r[7];
        for (int j = 0; j < 4; j++) k->bits[j] = r[8 + j];
        k->tgt0 = r[12]; k->ntgt = r[13]; k->llvl = (int)r[14]; k->lcount = r[15]; k->lbody = r[16]; k->lexit = r[17];
    }
    e->tgt = (i64 *)calloc((size_t)(ntgt ? ntgt : 1), sizeof(i64));
    memcpy(e->tgt, tgt, sizeof(i64) * ntgt);
    e->steps = (u64 *)calloc((size_t)(e->nS * e->nL + 1), sizeof(u64));
    memcpy(e->steps, steps, sizeof(u64) * e->nS * e->nL);
    e->base = snew(e); e->snap = snew(e);
    e->sp_has = (int *)calloc((size_t)e->nS + 1, sizeof(int));
    e->sp_val = snew(e); e->sp_T = (i64 *)calloc((size_t)e->nS + 1, sizeof(i64));
    e->cnt = (i64 *)calloc((size_t)e->nL + 1, sizeof(i64));
    e->nclr = (i64 *)calloc((size_t)e->nL + 1, sizeof(i64));
    e->frames = (u64 *)calloc((size_t)e->nF + 1, sizeof(u64));
    e->hz_has = (int8_t *)calloc((size_t)e->pipe + 1, 1);
    e->hz0 = (i64 *)calloc((size_t)e->pipe + 1, sizeof(i64));
    e->hzb = (i64 *)calloc((size_t)e->pipe + 1, sizeof(i64));
    e->rcap = (int)e->fifocap + 2;
    e->ring = (Tok *)calloc((size_t)e->rcap, sizeof(Tok));
    e->last_input = -1;
    return e;
}

API void emu_free(E *e) {
    if (!e) return;
    free(e->desc); free(e->ring); free(e->pend); free(e->log); free(e->snaps); free(e->ws); free(e->in);
    free(e->pul); free(e->ent); free(e->blk); free(e->tgt); free(e->steps);
    free(e->base); free(e->snap); free(e->sp_has); free(e->sp_val); free(e->sp_T);
    free(e->cnt); free(e->nclr); free(e->frames); free(e->hz_has); free(e->hz0); free(e->hzb);
    free(e);
}

API void emu_track(E *e, int on) { e->track = on; }
API void emu_wtrack(E *e, int on) { e->wtrack = on; }
API i64 emu_nws(E *e) { return e->nws; }
API u64 *emu_ws(E *e) { return e->ws; }
API void emu_ws_clear(E *e) { e->nws = 0; }
API i64 emu_nslots(E *e) { return e->nS; }
API i64 emu_nlog(E *e) { return e->nlog; }
API i64 *emu_log(E *e) { return e->log; }
API void emu_log_clear(E *e) { e->nlog = 0; }
/* hand the record buffer to the caller (free it with emu_buf_free); the engine starts a new one */
API i64 *emu_log_take(E *e, i64 *n) { i64 *b = e->log; *n = e->nlog; e->log = 0; e->nlog = e->clog = 0; return b; }
API void emu_buf_free(i64 *b) { free(b); }
/* drop the first k records */
API void emu_log_drop(E *e, i64 k) {
    if (k <= 0) return;
    if (k >= e->nlog) { e->nlog = 0; return; }
    memmove(e->log, e->log + RW * k, sizeof(i64) * RW * (e->nlog - k));
    e->nlog -= k;
}
/* copy the 18 fields of the pulse records from record `from` on into out (max rows); returns
 * the rows copied and sets *next to the record index reached */
API i64 emu_pulses_from(E *e, i64 from, i64 *out, i64 max, i64 *next) {
    i64 n = 0, k = from;
    for (; k < e->nlog && n < max; k++) {
        const i64 *r = e->log + RW * k;
        if (r[0] != R_PULSE) continue;
        memcpy(out + 18 * n, r + 1, sizeof(i64) * 18);
        n++;
    }
    *next = k;
    return n;
}
API i64 emu_nsnaps(E *e) { return e->nsnaps; }
API u64 *emu_snaps(E *e) { return e->snaps; }
API void emu_snaps_clear(E *e) { e->nsnaps = 0; }
API i64 emu_t(E *e) { return e->t; }
API i64 emu_npulse(E *e) { return e->npulse; }
API int emu_err(E *e) { return e->err; }

/* flags[4], has_first, kind, t, blk, hasaddr, addr */
API void emu_flags(E *e, i64 *out) {
    for (int i = 0; i < 4; i++) out[i] = e->flags[i];
    out[4] = e->has_first; out[5] = e->f_kind; out[6] = e->f_t; out[7] = e->f_blk; out[8] = e->f_hasaddr; out[9] = e->f_addr;
}

/* ------------------------------------------------------------------ state export / import
 * Layout (all i64):
 *  t has_mode mb mbase mit has_ev ev has_dec decx dect went busy has_lastS lastS npulse nemit last_input
 *  base[nS] cnt[nL] nclr[nL] snap[nS] frames[nF] spend nS x (has val T)
 *  npend, npend x (T b rd); ndesc, ndesc x (b base dend start n k avail snap[nS]);
 *  nfins, fins; nfifo, nfifo x (arr S blk addr ok eidx pidx snap[nS]); hz pipe x (has h0 hb) oldest first;
 *  nbus, nbus x (bit val t)
 */
API i64 emu_state_size(E *e) {
    i64 nS = e->nS;
    i64 nbus = 0;
    for (int i = 0; i < NBUS; i++) nbus += e->bus_has[i];
    return 17 + 2 * nS + 2 * e->nL + e->nF + 3 * nS + 1 + 3 * e->npend + 1 + e->ndesc * (7 + nS) + 1 +
           e->nfins + 1 + e->nfifo * (7 + nS) + 3 * e->pipe + 1 + 3 * nbus;
}

API void emu_get_state(E *e, i64 *o) {
    i64 nS = e->nS;
    i64 v[17] = {e->t, e->has_mode, e->mb, e->mbase, e->mit, e->has_ev, e->ev, e->has_dec, e->decx, e->dect,
                 e->went, e->busy, e->has_lastS, e->lastS, e->npulse, e->nemit, e->last_input};
    memcpy(o, v, sizeof(v)); o += 17;
    for (i64 i = 0; i < nS; i++) *o++ = (i64)e->base[i];
    for (i64 i = 0; i < e->nL; i++) *o++ = e->cnt[i];
    for (i64 i = 0; i < e->nL; i++) *o++ = e->nclr[i];
    for (i64 i = 0; i < nS; i++) *o++ = (i64)e->snap[i];
    for (i64 i = 0; i < e->nF; i++) *o++ = (i64)e->frames[i];
    for (i64 i = 0; i < nS; i++) { *o++ = e->sp_has[i]; *o++ = (i64)e->sp_val[i]; *o++ = e->sp_T[i]; }
    *o++ = e->npend;
    for (i64 i = 0; i < 3 * e->npend; i++) *o++ = e->pend[i];
    *o++ = e->ndesc;
    for (int i = 0; i < e->ndesc; i++) {
        Desc *d = &e->desc[i];
        *o++ = d->b; *o++ = d->base; *o++ = d->dend; *o++ = d->start; *o++ = d->n; *o++ = d->k; *o++ = d->avail;
        for (i64 j = 0; j < nS; j++) *o++ = (i64)d->snap[j];
    }
    *o++ = e->nfins;
    for (int i = 0; i < e->nfins; i++) *o++ = e->fins[i];
    *o++ = e->nfifo;
    for (int i = 0; i < e->nfifo; i++) {
        Tok *k = FQ(e, i);
        *o++ = k->arr; *o++ = k->S; *o++ = k->blk; *o++ = k->addr; *o++ = k->ok; *o++ = k->eidx; *o++ = k->pidx;
        for (i64 j = 0; j < nS; j++) *o++ = (i64)k->snap[j];
    }
    for (i64 i = 0; i < e->pipe; i++) {
        int j = (int)((e->hz_head + i) % e->pipe);
        *o++ = e->hz_has[j]; *o++ = e->hz0[j]; *o++ = e->hzb[j];
    }
    i64 nbus = 0;
    for (int i = 0; i < NBUS; i++) nbus += e->bus_has[i];
    *o++ = nbus;
    for (int i = 0; i < NBUS; i++) if (e->bus_has[i]) { *o++ = i; *o++ = e->bus_val[i]; *o++ = e->bus_t[i]; }
}

API void emu_set_state(E *e, const i64 *o) {
    i64 nS = e->nS;
    e->t = o[0]; e->has_mode = (int)o[1]; e->mb = o[2]; e->mbase = o[3]; e->mit = o[4]; e->has_ev = (int)o[5];
    e->ev = o[6]; e->has_dec = (int)o[7]; e->decx = o[8]; e->dect = o[9]; e->went = o[10]; e->busy = o[11];
    e->has_lastS = (int)o[12]; e->lastS = o[13]; e->npulse = o[14]; e->nemit = o[15]; e->last_input = o[16];
    o += 17;
    for (i64 i = 0; i < nS; i++) e->base[i] = (u64)*o++;
    for (i64 i = 0; i < e->nL; i++) e->cnt[i] = *o++;
    for (i64 i = 0; i < e->nL; i++) e->nclr[i] = *o++;
    for (i64 i = 0; i < nS; i++) e->snap[i] = (u64)*o++;
    for (i64 i = 0; i < e->nF; i++) e->frames[i] = (u64)*o++;
    for (i64 i = 0; i < nS; i++) { e->sp_has[i] = (int)*o++; e->sp_val[i] = (u64)*o++; e->sp_T[i] = *o++; }
    e->npend = *o++;
    if (e->npend > e->cpend) { e->cpend = e->npend; e->pend = (i64 *)realloc(e->pend, sizeof(i64) * 3 * e->cpend); }
    for (i64 i = 0; i < 3 * e->npend; i++) e->pend[i] = *o++;
    e->ndesc = (int)*o++;
    if (e->ndesc > e->cdesc) { e->cdesc = e->ndesc; e->desc = (Desc *)realloc(e->desc, sizeof(Desc) * e->cdesc); }
    for (int i = 0; i < e->ndesc; i++) {
        Desc *d = &e->desc[i];
        d->b = *o++; d->base = *o++; d->dend = *o++; d->start = *o++; d->n = *o++; d->k = *o++; d->avail = *o++;
        for (i64 j = 0; j < nS; j++) d->snap[j] = (u64)*o++;
    }
    e->nfins = (int)*o++;
    for (int i = 0; i < e->nfins; i++) e->fins[i] = *o++;
    int nf = (int)*o++;
    if (nf + 1 > e->rcap) { free(e->ring); e->rcap = nf + 2; e->ring = (Tok *)calloc((size_t)e->rcap, sizeof(Tok)); }
    e->fhead = 0; e->nfifo = 0; e->nmiss = 0;
    for (int i = 0; i < nf; i++) {
        i64 arr = *o++, S = *o++, blk = *o++, addr = *o++, ok = *o++, ei = *o++, pi = *o++;
        u64 snap[SMAX];
        for (i64 j = 0; j < nS; j++) snap[j] = (u64)*o++;
        fifo_push(e, arr, S, blk, addr, (int)ok, ei, pi, snap);
    }
    e->hz_head = 0;
    for (i64 i = 0; i < e->pipe; i++) { e->hz_has[i] = (int8_t)*o++; e->hz0[i] = *o++; e->hzb[i] = *o++; }
    memset(e->bus_has, 0, sizeof(e->bus_has));
    i64 nbus = *o++;
    for (i64 i = 0; i < nbus; i++) { i64 b = *o++; e->bus_has[b] = 1; e->bus_val[b] = (int8_t)*o++; e->bus_t[b] = *o++; }
}

/* ------------------------------------------------------------------ lockstep system
 * Several engines on one time base with readout windows and result-bus feedback. At
 * every cycle where anything happens, every engine with an event or an input there is
 * stepped (in index order); then the windows whose last sample is in that cycle are
 * handed out one at a time (sys_run returns 1); the caller measures and delivers the bit
 * (sys_deliver), valid from its cycle for every engine. Same order as system.py. */
typedef struct { i64 key, seq, eng, row, last; } HItem;
typedef struct { HItem *a; i64 n, c; } Heap;

static int hless(const HItem *x, const HItem *y) { return x->key < y->key || (x->key == y->key && x->seq < y->seq); }
static void hpush(Heap *h, HItem it) {
    if (h->n == h->c) { h->c = h->c ? 2 * h->c : 64; h->a = (HItem *)realloc(h->a, sizeof(HItem) * h->c); }
    i64 i = h->n++;
    h->a[i] = it;
    while (i > 0) { i64 p = (i - 1) / 2; if (!hless(&h->a[i], &h->a[p])) break; HItem t = h->a[i]; h->a[i] = h->a[p]; h->a[p] = t; i = p; }
}
static HItem hpop(Heap *h) {
    HItem top = h->a[0];
    h->a[0] = h->a[--h->n];
    i64 i = 0;
    for (;;) {
        i64 l = 2 * i + 1, r = l + 1, m = i;
        if (l < h->n && hless(&h->a[l], &h->a[m])) m = l;
        if (r < h->n && hless(&h->a[r], &h->a[m])) m = r;
        if (m == i) break;
        HItem t = h->a[i]; h->a[i] = h->a[m]; h->a[m] = t; i = m;
    }
    return top;
}

typedef struct {
    int n; E **e; const i64 **ins; i64 *nins; i64 *pos; int *ro; i64 *lat;
    Heap meas, deliv; i64 seq, dseq;
    i64 tn; int phase;      /* phase 1: handing out the windows of cycle tn */
    i64 *dv; i64 ndv, cdv;  /* bus writes for the cycle being stepped (bit, val) */
    i64 *win; i64 nwin, cwin;   /* window records (RW wide), in order of appearance */
    i64 *wsl;                   /* their slot snapshots, SMAX wide (zero padded) */
    i64 *wnum, *wcount;         /* window number on its readout (creation order); per engine */
    const i64 *bits; i64 nbits, bpos, bdef; int use_bits;   /* bit-stream measurement */
    i64 *res; i64 nres, cres;   /* bit stream: (window, engine, last, valid, bit) per result */
} Sys;

API Sys *sys_new(int n) {
    Sys *s = (Sys *)calloc(1, sizeof(Sys));
    s->n = n;
    s->e = (E **)calloc((size_t)n, sizeof(E *));
    s->ins = (const i64 **)calloc((size_t)n, sizeof(i64 *));
    s->nins = (i64 *)calloc((size_t)n, sizeof(i64));
    s->pos = (i64 *)calloc((size_t)n, sizeof(i64));
    s->ro = (int *)calloc((size_t)n, sizeof(int));
    s->lat = (i64 *)calloc((size_t)n, sizeof(i64));
    s->wcount = (i64 *)calloc((size_t)n, sizeof(i64));
    return s;
}

API void sys_set(Sys *s, int i, E *e, const i64 *ins, i64 nins, int readout, i64 lat) {
    s->e[i] = e; s->ins[i] = ins; s->nins[i] = nins; s->ro[i] = readout; s->lat[i] = lat;
}

API void sys_free(Sys *s) {
    if (!s) return;
    free(s->e); free(s->ins); free(s->nins); free(s->pos); free(s->ro); free(s->lat);
    free(s->meas.a); free(s->deliv.a); free(s->dv); free(s->win); free(s->wsl); free(s->wnum); free(s->wcount); free(s->res); free(s);
}

API void sys_deliver(Sys *s, i64 valid_at, i64 bit, i64 v) {
    HItem it = {valid_at, s->dseq++, bit, v, 0};
    hpush(&s->deliv, it);
}

API i64 *sys_window(Sys *s, i64 k) { return s->win + RW * k; }
API i64 *sys_wslots(Sys *s, i64 k) { return s->wsl + SMAX * k; }
API i64 sys_wnum(Sys *s, i64 k) { return s->wnum[k]; }
API void sys_drop_windows(Sys *s) { if (!s->meas.n) s->nwin = 0; }   /* when none is pending */

/* measure from a fixed bit stream (in window order, then dflt) without returning */
API void sys_bits(Sys *s, const i64 *bits, i64 n, i64 dflt) { s->bits = bits; s->nbits = n; s->bdef = dflt; s->use_bits = 1; }
API i64 sys_nres(Sys *s) { return s->nres; }
API i64 *sys_res(Sys *s) { return s->res; }

API int sys_run(Sys *s, i64 until, i64 *out) {
    for (;;) {
        if (s->phase) {
            if (s->meas.n && s->meas.a[0].key <= s->tn) {
                HItem w = hpop(&s->meas);
                i64 valid = w.last + s->lat[w.eng];
                if (s->use_bits) {
                    i64 b = s->bpos < s->nbits ? s->bits[s->bpos] : s->bdef;
                    s->bpos++;
                    i64 tag = s->win[RW * w.row + 10];      /* the window's env field: bus bit */
                    sys_deliver(s, valid, tag, b ? 1 : 0);
                    if (s->nres == s->cres) { s->cres = s->cres ? 2 * s->cres : 1024; s->res = (i64 *)realloc(s->res, sizeof(i64) * 5 * s->cres); }
                    i64 *r = s->res + 5 * s->nres++;
                    r[0] = w.row; r[1] = w.eng; r[2] = w.last; r[3] = valid; r[4] = b ? 1 : 0;
                    continue;
                }
                out[0] = w.eng; out[1] = w.row; out[2] = w.last; out[3] = valid;
                return 1;
            }
            s->phase = 0;
        }
        i64 tn = INF;
        for (int i = 0; i < s->n; i++) {
            E *e = s->e[i];
            while (s->pos[i] < s->nins[i] && s->ins[i][5 * s->pos[i]] < e->t) s->pos[i]++;
            if (s->pos[i] < s->nins[i]) tn = MIN(tn, s->ins[i][5 * s->pos[i]]);
            tn = MIN(tn, emu_next_event(e));
        }
        if (s->meas.n) tn = MIN(tn, s->meas.a[0].key);
        if (s->deliv.n) tn = MIN(tn, s->deliv.a[0].key);
        if (tn >= until) {
            for (int i = 0; i < s->n; i++) if (s->e[i]->t < until) emu_skip_to(s->e[i], until);
            /* windows started before until but ending at or after it are still measured
             * (as in runs without feedback); their bits arrive after the run */
            if (s->meas.n) { s->phase = 1; s->tn = INF; continue; }
            return 0;
        }
        s->ndv = 0;
        while (s->deliv.n && s->deliv.a[0].key == tn) {
            HItem d = hpop(&s->deliv);
            if (s->ndv == s->cdv) { s->cdv = s->cdv ? 2 * s->cdv : 16; s->dv = (i64 *)realloc(s->dv, sizeof(i64) * 2 * s->cdv); }
            s->dv[2 * s->ndv] = d.eng; s->dv[2 * s->ndv + 1] = d.row; s->ndv++;
        }
        for (int i = 0; i < s->n; i++) {
            E *e = s->e[i];
            int has_in = s->pos[i] < s->nins[i] && s->ins[i][5 * s->pos[i]] == tn;
            if (!has_in && !s->ndv && emu_next_event(e) > tn) continue;
            emu_skip_to(e, tn);
            while (s->pos[i] < s->nins[i] && s->ins[i][5 * s->pos[i]] == tn) {
                const i64 *r = s->ins[i] + 5 * s->pos[i];
                emu_add_input(e, r[1], r[2], r[3], r[4]);
                s->pos[i]++;
            }
            for (i64 k = 0; k < s->ndv; k++) emu_add_input(e, I_BUS, s->dv[2 * k], s->dv[2 * k + 1], 0);
            i64 n0 = e->nlog, w0 = e->nws;
            step(e);
            if (s->ro[i]) {
                i64 wj = w0;
                for (i64 k = n0; k < e->nlog; k++) {
                    i64 *r = e->log + RW * k;
                    if (r[0] != R_PULSE) continue;
                    i64 dur = r[11] > 1 ? r[11] : 1;
                    i64 last = (r[17] + dur - 1) / e->spc;
                    if (s->nwin == s->cwin) {
                        s->cwin = s->cwin ? 2 * s->cwin : 256;
                        s->win = (i64 *)realloc(s->win, sizeof(i64) * RW * s->cwin);
                        s->wsl = (i64 *)realloc(s->wsl, sizeof(i64) * SMAX * s->cwin);
                        s->wnum = (i64 *)realloc(s->wnum, sizeof(i64) * s->cwin);
                    }
                    s->wnum[s->nwin] = s->wcount[i]++;
                    memcpy(s->win + RW * s->nwin, r, sizeof(i64) * RW);
                    i64 *sl = s->wsl + SMAX * s->nwin;
                    memset(sl, 0, sizeof(i64) * SMAX);
                    if (e->wtrack) { for (i64 j = 0; j < e->nS; j++) sl[j] = (i64)e->ws[e->nS * wj + j]; wj++; }
                    HItem it = {last, s->seq++, i, s->nwin++, last};
                    hpush(&s->meas, it);
                }
                e->nws = 0;
            }
        }
        s->tn = tn;
        s->phase = 1;
    }
}


/* back to the state of `proto` (an engine on the same tables that has not run), keeping
 * this engine's buffers: much cheaper than emu_free + emu_new */
API void emu_reset_to(E *e, const E *proto) {
    /* the owned buffers (pointer fields) and their capacities stay */
    Pul *pul = e->pul; Ent *ent = e->ent; Blk *blk = e->blk; i64 *tgt = e->tgt; u64 *steps = e->steps;
    Desc *desc = e->desc; int cdesc = e->cdesc; Tok *ring = e->ring; int rcap = e->rcap;
    i64 *pend = e->pend, cpend = e->cpend; i64 *log = e->log, clog = e->clog;
    u64 *snaps = e->snaps; i64 csnaps = e->csnaps; u64 *ws = e->ws; i64 cws = e->cws;
    i64 *in = e->in; int cin = e->cin;
    u64 *base = e->base, *snap = e->snap, *sp_val = e->sp_val, *frames = e->frames;
    int *sp_has = e->sp_has; i64 *sp_T = e->sp_T, *cnt = e->cnt, *nclr = e->nclr;
    int8_t *hz_has = e->hz_has; i64 *hz0 = e->hz0, *hzb = e->hzb;
    /* everything but the bus arrays from proto; the bus is empty in a fresh engine */
    size_t a = offsetof(E, bus_has), b = offsetof(E, busy);
    memcpy(e, proto, a);
    memset(e->bus_has, 0, sizeof(e->bus_has));
    memcpy((char *)e + b, (const char *)proto + b, sizeof(E) - b);
    e->pul = pul; e->ent = ent; e->blk = blk; e->tgt = tgt; e->steps = steps;
    e->desc = desc; e->cdesc = cdesc; e->ring = ring; e->rcap = rcap; e->pend = pend; e->cpend = cpend;
    e->log = log; e->clog = clog; e->snaps = snaps; e->csnaps = csnaps; e->ws = ws; e->cws = cws;
    e->in = in; e->cin = cin; e->base = base; e->snap = snap; e->sp_val = sp_val; e->frames = frames;
    e->sp_has = sp_has; e->sp_T = sp_T; e->cnt = cnt; e->nclr = nclr;
    e->hz_has = hz_has; e->hz0 = hz0; e->hzb = hzb;
    size_t nS = (size_t)(e->nS > 0 ? e->nS : 1);
    memcpy(e->base, proto->base, sizeof(u64) * nS); memcpy(e->snap, proto->snap, sizeof(u64) * nS);
    memcpy(e->sp_has, proto->sp_has, sizeof(int) * (size_t)(e->nS + 1));
    memcpy(e->sp_val, proto->sp_val, sizeof(u64) * nS);
    memcpy(e->sp_T, proto->sp_T, sizeof(i64) * (size_t)(e->nS + 1));
    memcpy(e->cnt, proto->cnt, sizeof(i64) * (size_t)(e->nL + 1));
    memcpy(e->nclr, proto->nclr, sizeof(i64) * (size_t)(e->nL + 1));
    memcpy(e->frames, proto->frames, sizeof(u64) * (size_t)(e->nF + 1));
    memcpy(e->hz_has, proto->hz_has, (size_t)e->pipe + 1);
    memcpy(e->hz0, proto->hz0, sizeof(i64) * (size_t)(e->pipe + 1));
    memcpy(e->hzb, proto->hzb, sizeof(i64) * (size_t)(e->pipe + 1));
    e->fhead = 0; e->nfifo = 0; e->nmiss = 0; e->ndesc = 0; e->npend = 0;
    e->nlog = 0; e->nsnaps = 0; e->nws = 0; e->nin = 0;
}

static void sys_reset(Sys *s) {
    for (int i = 0; i < s->n; i++) { s->pos[i] = 0; s->wcount[i] = 0; }
    s->meas.n = s->deliv.n = 0; s->seq = s->dseq = 0; s->tn = 0; s->phase = 0;
    s->ndv = 0; s->nwin = 0; s->nres = 0; s->bpos = 0;
}

/* ------------------------------------------------------------------ batches of shots
 * B independent copies of one system (each its own engines from reset), advanced together
 * one measurement round at a time: bat_run brings every running shot to its next window
 * (or to the end) and writes one row per shot that has one: shot, engine, last, valid,
 * bus bit, window number, the 18 pulse fields, SMAX slots (BW = 6 + 18 + SMAX). bat_deliver gives each
 * of those shots its result bit, in the same row order. */
#define BW (6 + 18 + SMAX)
typedef struct { int B, n, cap; Sys **s; int *done; int *waiting; i64 *wrow; } Bat;

API Bat *bat_new(int B, int n) {
    Bat *b = (Bat *)calloc(1, sizeof(Bat));
    b->B = B; b->n = n; b->cap = B;
    b->s = (Sys **)calloc((size_t)B, sizeof(Sys *));
    for (int i = 0; i < B; i++) b->s[i] = sys_new(n);
    b->done = (int *)calloc((size_t)B, sizeof(int));
    b->waiting = (int *)calloc((size_t)B, sizeof(int));
    b->wrow = (i64 *)calloc((size_t)B * 4, sizeof(i64));
    return b;
}

API void bat_set(Bat *b, int shot, int i, E *e, const i64 *ins, i64 nins, int readout, i64 lat) {
    sys_set(b->s[shot], i, e, ins, nins, readout, lat);
}

API E *bat_engine(Bat *b, int shot, int i) { return b->s[shot]->e[i]; }

/* start the first B shots again from the state of the engines protos[0..n-1] */
API void bat_reset(Bat *b, int B, E **protos) {
    b->B = B < b->cap ? B : b->cap;
    for (int k = 0; k < b->B; k++) {
        Sys *s = b->s[k];
        for (int i = 0; i < b->n; i++) emu_reset_to(s->e[i], protos[i]);
        sys_reset(s);
        b->done[k] = 0; b->waiting[k] = 0;
    }
}

API void bat_free(Bat *b) {
    if (!b) return;
    for (int i = 0; i < b->cap; i++) {
        for (int j = 0; j < b->n; j++) emu_free(b->s[i]->e[j]);
        sys_free(b->s[i]);
    }
    free(b->s); free(b->done); free(b->waiting); free(b->wrow); free(b);
}

/* returns the number of rows written (0: every shot finished) */
API i64 bat_run(Bat *b, i64 until, i64 *out) {
    i64 n = 0;
    for (int i = 0; i < b->B; i++) {
        if (b->done[i]) continue;
        Sys *s = b->s[i];
        i64 *w = b->wrow + 4 * i;
        if (!sys_run(s, until, w)) { b->done[i] = 1; b->waiting[i] = 0; continue; }
        b->waiting[i] = 1;
        i64 *o = out + BW * n++;
        const i64 *r = s->win + RW * w[1];
        o[0] = i; o[1] = w[0]; o[2] = w[2]; o[3] = w[3]; o[4] = r[10]; o[5] = s->wnum[w[1]];
        memcpy(o + 6, r + 1, sizeof(i64) * 18);
        memcpy(o + 24, s->wsl + SMAX * w[1], sizeof(i64) * SMAX);
    }
    return n;
}

API void bat_deliver(Bat *b, const i64 *bits) {
    i64 k = 0;
    for (int i = 0; i < b->B; i++) {
        if (!b->waiting[i]) continue;
        i64 *w = b->wrow + 4 * i;
        Sys *s = b->s[i];
        sys_deliver(s, w[3], s->win[RW * w[1] + 10], bits[k++] ? 1 : 0);
        b->waiting[i] = 0;
        sys_drop_windows(s);
    }
}

/* pulse records of engine i of every shot since the last bat_clear: rows of 19 (shot, 18
 * fields), at most max; returns the count (call again with more room if it equals max) */
API i64 bat_npulses(Bat *b, int i) {
    i64 n = 0;
    for (int k = 0; k < b->B; k++) {
        E *e = b->s[k]->e[i];
        for (i64 j = 0; j < e->nlog; j++) n += e->log[RW * j] == R_PULSE;
    }
    return n;
}

API i64 bat_pulses(Bat *b, int i, i64 *out) {
    i64 n = 0;
    for (int k = 0; k < b->B; k++) {
        E *e = b->s[k]->e[i];
        for (i64 j = 0; j < e->nlog; j++) {
            const i64 *r = e->log + RW * j;
            if (r[0] != R_PULSE) continue;
            out[19 * n] = k;
            memcpy(out + 19 * n + 1, r + 1, sizeof(i64) * 18);
            n++;
        }
    }
    return n;
}

/* how many times each pulse-table entry (0..nP-1) was started by engine i of each shot
 * since the last bat_clear: out[shot * nP + pulse] */
API void bat_counts(Bat *b, int i, i64 nP, i64 *out) {
    memset(out, 0, sizeof(i64) * b->B * nP);
    for (int k = 0; k < b->B; k++) {
        E *e = b->s[k]->e[i];
        for (i64 j = 0; j < e->nlog; j++) {
            const i64 *r = e->log + RW * j;
            if (r[0] == R_PULSE && r[6] >= 0 && r[6] < nP) out[k * nP + r[6]]++;
        }
    }
}

API void bat_clear(Bat *b) {
    for (int k = 0; k < b->B; k++)
        for (int i = 0; i < b->n; i++) b->s[k]->e[i]->nlog = 0;
}

/* per shot and engine: flags[4], has_first, kind, t, blk, has_addr, addr, npulse */
API void bat_flags(Bat *b, i64 *out) {
    for (int k = 0; k < b->B; k++)
        for (int i = 0; i < b->n; i++) {
            E *e = b->s[k]->e[i];
            i64 *o = out + 11 * (k * b->n + i);
            emu_flags(e, o);
            o[10] = e->npulse;
        }
}
