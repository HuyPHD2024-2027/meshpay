/* Custom HE-SU contention v2. Nanoseconds on CLOCK_MONOTONIC; no OFDMA.
 * Standalone event kernel shared by native adapter and deterministic tests. */
#ifndef MESHPAY_CONTENTION_V2_H
#define MESHPAY_CONTENTION_V2_H
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#include <limits.h>
#define RADIO_NEVER INT64_MAX
#define RADIO_RESPONSE_NS 48000
#define RADIO_TIMEOUT_NS 75000
#define RADIO_SIFS_NS 16000
/* HE single-stream BCC approximation: 44 us preamble + 8 us PE. */
static int radio_psdu_member(int mac_bytes) { return 4 + ((mac_bytes + 4 + 3) & ~3); }
static int64_t radio_ppdu(int bytes, int ndbps) {
    return 52000 + 13600LL*((22+8LL*bytes+ndbps-1)/ndbps);
}
struct radio_job {
    struct radio_job *next, *aggregate, *member;
    void *opaque;
    uint64_t id, aggregate_id;
    int src, dst, channel, ac, bytes, total_bytes, aggregate_bytes;
    int cw_min, cw_max, cw, budget, stage, backoff, drawn_backoff, frozen, active, no_aggregate, noack;
    int64_t fixed_rf, response_ns, timeout_ns;
    int resolved, outcome, virtual_collisions;
    double *rx_interference;
    int64_t enqueue, due, start, rf_end, end, service, rf;
    double sinr, error_probability;
    double interference; /* maximum overlapping interference/noise ratio */
};
struct radio_model {
    struct radio_job *jobs;
    int64_t now;
    uint64_t sequence, rng;
    int ndbps, aggregate_limit, receivers;
    double cca_dbm, noise_dbm;
    /* power is received dBm, per is the existing receiver error model. */
    double (*power)(void *, int, int);
    double (*per)(void *, struct radio_job *, double);
    void (*trace)(void *, struct radio_job *, int);
    void (*finish)(void *, struct radio_job *, int);
    void *context;
};
static uint64_t radio_random(struct radio_model *m) {
    uint64_t x = m->rng;
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    return m->rng = x;
}
static void radio_draw(struct radio_model *m, struct radio_job *j, int64_t now) {
    j->cw = j->cw_min;
    for (int k = 0; k < j->stage+j->virtual_collisions; k++) {
        if (j->cw >= (j->cw_max - 1) / 2) { j->cw = j->cw_max; break; }
        j->cw = 2 * j->cw + 1;
    }
    /* Rejection sampling avoids modulo bias, including small CWs. */
    uint64_t bound=(uint64_t)j->cw+1, x, threshold=-bound % bound;
    do { x=radio_random(m); } while (x<threshold);
    j->backoff = x % bound;
    j->drawn_backoff = j->backoff;
    j->due = now + 34000 + 9000 * j->backoff;
    j->frozen = 0;
}
static void radio_enqueue(struct radio_model *m, struct radio_job *j, int64_t now) {
    j->id = ++m->sequence; j->aggregate_id = j->id;
    j->enqueue = now; j->stage = 0; j->active = 0;
    j->aggregate = j->member = NULL;
    j->total_bytes = j->bytes;
    if (!j->response_ns) j->response_ns=RADIO_RESPONSE_NS;
    if (!j->timeout_ns) j->timeout_ns=RADIO_TIMEOUT_NS;
    radio_draw(m, j, now);
    /* FIFO insertion is significant for each access-category queue. */
    struct radio_job **p = &m->jobs;
    while (*p) p = &(*p)->next;
    j->next = NULL; *p = j;
    for (struct radio_job *a=m->jobs; a!=j; a=a->next)
        if (a->src==j->src && a->ac==j->ac) { j->frozen=1; j->due=RADIO_NEVER; break; }
}
static int radio_same_channel(struct radio_job *a, struct radio_job *b) {
    return a->channel == b->channel;
}
static int radio_busy(struct radio_model *m, struct radio_job *j) {
    for (struct radio_job *a = m->jobs; a; a = a->next)
        if (a->active && !a->aggregate && radio_same_channel(a,j) &&
            (a->src == j->src ||
             (m->now<a->rf_end && m->power(m->context,a->src,j->src)>=m->cca_dbm) ||
             (a->resolved && a->outcome && !a->noack && m->now<a->end &&
              m->power(m->context,a->dst,j->src)>=m->cca_dbm)))
            return 1;
    return 0;
}
static int radio_head(struct radio_model *m, struct radio_job *j) {
    for (struct radio_job *a = m->jobs; a != j; a = a->next)
        if (a->src == j->src && a->ac == j->ac) return 0;
    return 1;
}
static void radio_freeze(struct radio_model *m, int64_t now) {
    for (struct radio_job *j=m->jobs; j; j=j->next) {
        if (j->active || j->aggregate || !radio_head(m,j)) continue;
        if (radio_busy(m,j)) {
            if (!j->frozen) {
                /* Fractional idle slots do not count down. AIFS restarts. */
                int64_t rem = j->due - now;
                int left = rem <= 0 ? 0 : (int)((rem + 8999) / 9000);
                if (left < j->backoff) j->backoff=left;
                j->due = RADIO_NEVER; j->frozen = 1;
            }
        } else if (j->frozen) {
            j->due = now + 34000 + j->backoff * 9000;
            j->frozen = 0;
        }
    }
}
static void radio_interference(struct radio_model *m, int64_t now) {
    for (struct radio_job *j=m->jobs; j; j=j->next) {
        if (!j->active || j->aggregate || now >= j->rf_end) continue;
        for (int rx=0;rx<(j->dst<0?m->receivers:1);rx++) {
        int dst=j->dst<0?rx:j->dst;
        double sum=0;
        for (struct radio_job *a=m->jobs; a; a=a->next) {
            if (a == j || !a->active || a->aggregate || !radio_same_channel(a,j)) continue;
            int tx=a->src;
            if (now>=a->rf_end) {
                if (!a->resolved || !a->outcome || a->noack ||
                    now<a->rf_end+RADIO_SIFS_NS || now>=a->end) continue;
                tx=a->dst;
            }
            if (tx == dst) { sum=1e30; break; } /* half duplex */
            sum += pow(10., (m->power(m->context,tx,dst)-m->noise_dbm)/10.);
        }
        if (j->dst>=0) { if (sum > j->interference) j->interference = sum; }
        else if (j->rx_interference && sum>j->rx_interference[rx]) j->rx_interference[rx]=sum;
        }
    }
}
static int64_t radio_next(struct radio_model *m) {
    int64_t t=RADIO_NEVER;
    for (struct radio_job *j=m->jobs; j; j=j->next) {
        if (j->aggregate) continue;
        int64_t x = j->active ? (!j->resolved ? j->rf_end :
            (j->outcome && !j->noack && j->rf_end+RADIO_SIFS_NS>m->now ?
             j->rf_end+RADIO_SIFS_NS : j->end)) :
            (radio_head(m,j) ? j->due : RADIO_NEVER);
        if (x < t) t=x;
    }
    return t;
}
static void radio_remove(struct radio_model *m, struct radio_job *j) {
    struct radio_job **p=&m->jobs;
    while (*p && *p != j) p=&(*p)->next;
    if (*p) *p=j->next;
}
static void radio_run(struct radio_model *m, int64_t until) {
    int64_t t;
    radio_freeze(m,m->now);
    while ((t=radio_next(m)) != RADIO_NEVER && t <= until) {
        if (t < m->now) t=m->now;
        m->now=t;
        /* Complete all old attempts before admitting a new simultaneous set. */
        struct radio_job *j=m->jobs;
        while (j) {
            struct radio_job *next=j->next;
            if (j->active && !j->aggregate && !j->resolved && j->rf_end<=t) {
                double signal = m->power(m->context,j->src,j->dst);
                double sinr = signal-m->noise_dbm-10.*log10(1.+j->interference);
                double p=m->per(m->context,j,sinr);
                j->sinr=sinr; j->error_probability=p;
                j->outcome = (double)(radio_random(m)>>11)/9007199254740992. >= p;
                j->resolved=1;
                int64_t response=j->noack?0:(j->outcome?j->response_ns:j->timeout_ns);
                j->end=j->rf_end+response;
                j->service=34000+j->drawn_backoff*9000+j->rf+response;
            }
            if (j->active && !j->aggregate && j->resolved && j->end<=t) {
                int ok=j->outcome;
                int terminal = ok || j->stage+1 >= j->budget;
                struct radio_job snapshot=*j;
                struct radio_job *a=j;
                while (a) {
                    struct radio_job *member=a->member;
                    a->start=snapshot.start; a->rf_end=snapshot.rf_end; a->end=snapshot.end;
                    a->stage=snapshot.stage; a->aggregate_id=snapshot.id;
                    a->service=snapshot.service; a->rf=snapshot.rf;
                    a->resolved=snapshot.resolved; a->outcome=snapshot.outcome;
                    a->aggregate_bytes=snapshot.total_bytes; a->sinr=snapshot.sinr; a->error_probability=snapshot.error_probability;
                    a->drawn_backoff=snapshot.drawn_backoff; a->cw=snapshot.cw;
                    if (m->trace) m->trace(m->context,a,ok);
                    if (terminal) {
                        radio_remove(m,a);
                        /* finish owns opaque, kernel owns and frees job */
                        m->finish(m->context,a,ok);
                        free(a->rx_interference); free(a);
                    } else {
                        a->active=0; a->aggregate=NULL;
                        if (a!=j) { a->member=NULL; a->stage++; radio_draw(m,a,t); a->frozen=1; a->due=RADIO_NEVER; }
                    }
                    a=member;
                }
                /* Restart traversal: aggregate removal may invalidate next. */
                if (terminal) { j=m->jobs; continue; }
                j->member=NULL; j->total_bytes=j->bytes;
                j->stage++; radio_draw(m,j,t);
            }
            j=next;
        }
        radio_freeze(m,t);
        /* One AC wins an internal collision; other ACs grow their windows. */
        for (j=m->jobs; j; j=j->next) {
            if (j->active || j->aggregate || !radio_head(m,j) || j->due>t) continue;
            int lose=0;
            for (struct radio_job *a=m->jobs; a; a=a->next)
                if (a != j && a->src==j->src && radio_head(m,a) &&
                    !a->aggregate && a->due<=t && a->ac<j->ac) lose=1;
            if (lose) { j->virtual_collisions++; radio_draw(m,j,t); }
        }
        for (j=m->jobs; j; j=j->next) {
            if (j->active || j->aggregate || !radio_head(m,j) || j->due>t) continue;
            j->active=1; j->resolved=0; j->start=t; j->interference=0;
            int count=1;
            struct radio_job *last=j;
            for (struct radio_job *a=j->next; a && !j->no_aggregate && !j->stage && count<m->aggregate_limit; a=a->next) {
                if (a->src != j->src || a->ac != j->ac) continue;
                if (a->active || a->aggregate || a->no_aggregate || a->dst!=j->dst ||
                    a->channel!=j->channel || a->budget!=j->budget || a->stage) break;
                int bytes=j->total_bytes+a->bytes;
                if (radio_ppdu(bytes,m->ndbps)>2400000) break;
                a->aggregate=j; a->active=1; last->member=a; last=a;
                j->total_bytes=bytes; count++;
            }
            j->rf=j->fixed_rf ? j->fixed_rf : radio_ppdu(j->total_bytes,m->ndbps);
            j->rf_end=t+j->rf;
            j->end=j->rf_end; /* outcome and response/timeout selected at RF end */
            j->service=0;
        }
        radio_interference(m,t);
        radio_freeze(m,t);
    }
    m->now=until;
}
#endif
