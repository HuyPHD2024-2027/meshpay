/* Included after frame parsing and before queue_frame. */
#include <zlib.h>
#include <fcntl.h>
int send_cloned_frame_msg(struct wmediumd *, struct station *, u8 *, int, int, int, int);
#include "contention_v2.h"
extern double get_error_prob_he_mcs(double, int, int);
#define RADIO_REVISION "ax5-audit-r3"
#define RADIO_PER_MODEL "approx-configured-he-mcs-ber-punctured-fec-v1"
struct radio_adapter {
    struct radio_model model; struct wmediumd *ctx; gzFile trace;
    int stopping, shutdown_logged;
    int hidden_receiver;
    int64_t shutdown_deadline;
    uint64_t rejected_after_shutdown;
};
static struct radio_adapter *native_radio_active;
void rearm_timer(struct wmediumd *ctx);
static int send_tx_info_frame(struct wmediumd *, struct frame *);
static int64_t radio_clock(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
    return (int64_t)t.tv_sec*1000000000+t.tv_nsec;
}
static double native_power(void *v, int src, int dst) {
    struct radio_adapter *a=v;
    if (dst<0 || src<0) return NOISE_LEVEL;
    if (src==dst) return 100.;
    /* Controlled calibration wall: independent of geometric path loss. */
    if (a->hidden_receiver>=0)
        return src==a->hidden_receiver || dst==a->hidden_receiver?-50.:-110.;
    return a->ctx->get_link_snr(a->ctx,a->ctx->sta_array[src],a->ctx->sta_array[dst])+NOISE_LEVEL;
}
static double native_per(void *v, struct radio_job *j, double sinr) {
    struct radio_adapter *a=v; struct frame *f=j->opaque;
    if (j->dst==-1 || j->noack) return 0.;
    if (j->dst==-2) return 1.;
    if (!j->fixed_rf)
        return get_error_prob_he_mcs(sinr+a->ctx->get_fading_signal(a->ctx),
            a->ctx->wifi6_mcs,j->total_bytes);
    int k=j->stage, rate=0;
    for (int i=0;i<f->tx_rates_count;i++) {
        if (f->tx_rates[i].idx<0) break;
        rate=f->tx_rates[i].idx;
        if (k<f->tx_rates[i].count) break;
        k-=f->tx_rates[i].count;
    }
    return a->ctx->get_error_prob(a->ctx,sinr+a->ctx->get_fading_signal(a->ctx),rate,f->freq,
        j->total_bytes,a->ctx->sta_array[j->src],a->ctx->sta_array[j->dst]);
}
static void native_tcp(gzFile out, struct frame *f) {
    /* Cleartext IPv4 TCP only. Unsupported/encrypted/fragmented frames stay
     * explicitly unattributed. Never retain application payload. */
    if (!frame_is_data(f)) return;
    size_t off=frame_has_a4(f)?30:24;
    if (frame_is_data_qos(f)) off+=2;
    struct ieee80211_hdr *hdr=(void *)f->data;
    if (hdr->frame_control[1]&0x40) return;
    if (frame_is_data_qos(f) && (hdr->frame_control[1]&0x80)) off+=4;
    /* Mesh Control Present: variable address-extension length. */
    if (frame_is_data_qos(f) && (frame_get_qos_ctl(f)[1]&1)) {
        if (f->data_len<off+6) return;
        int ae=f->data[off]&3;
        off+=6+(ae==1?6:ae==2?12:0);
    }
    if (f->data_len<off+8 || memcmp(f->data+off,"\xaa\xaa\x03\x00\x00\x00\x08\x00",8)) return;
    off+=8;
    if (f->data_len<off+20) return;
    unsigned char *ip=f->data+off;
    int ihl=(ip[0]&15)*4, total=(ip[2]<<8)|ip[3];
    if ((ip[0]>>4)!=4 || ihl<20 || ip[9]!=6 || (ip[6]&0x3f) || ip[7] ||
        total<ihl+20 || f->data_len<off+(size_t)total) return;
    unsigned char *tcp=ip+ihl;
    int thl=(tcp[12]>>4)*4;
    if (thl<20 || total<ihl+thl) return;
    uint32_t seq=((uint32_t)tcp[4]<<24)|(tcp[5]<<16)|(tcp[6]<<8)|tcp[7];
    uint32_t ack=((uint32_t)tcp[8]<<24)|(tcp[9]<<16)|(tcp[10]<<8)|tcp[11];
    gzprintf(out,",\"tcp\":{\"src\":\"%u.%u.%u.%u\",\"dst\":\"%u.%u.%u.%u\","
        "\"sport\":%u,\"dport\":%u,\"seq\":%u,\"ack\":%u,\"flags\":%u,\"payload_bytes\":%d}",
        ip[12],ip[13],ip[14],ip[15],ip[16],ip[17],ip[18],ip[19],
        (tcp[0]<<8)|tcp[1],(tcp[2]<<8)|tcp[3],seq,ack,tcp[13],total-ihl-thl);
}
static void native_trace(void *v, struct radio_job *j, int ok) {
    struct radio_adapter *a=v;
    if (!a->trace) return;
    gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"attempt\",\"frame_id\":%llu,"
        "\"aggregate_id\":%llu,\"src_idx\":%d,\"dst_idx\":%d,\"ac\":%d,"
        "\"he_su\":%s,\"response_ns\":%d,\"psdu_bytes\":%d,\"enqueue_ns\":%lld,\"stage\":%d,\"backoff_slots\":%d,\"cw\":%d,"
        "\"start_ns\":%lld,\"rf_end_ns\":%lld,\"completion_ns\":%lld,"
        "\"service_ns\":%lld,\"rf_ns\":%lld,\"sinr_db\":%.6f,\"error_probability\":%.6f,\"success\":%s",
        (unsigned long long)j->id,(unsigned long long)j->aggregate_id,j->src,j->dst,j->ac,
        j->fixed_rf?"false":"true",(int)(j->end-j->rf_end),j->aggregate_bytes,(long long)j->enqueue,j->stage,j->drawn_backoff,j->cw,(long long)j->start,
        (long long)j->rf_end,(long long)j->end,(long long)j->service,(long long)j->rf,j->sinr,j->error_probability,
        ok?"true":"false");
    gzprintf(a->trace,",\"effective_mcs\":%d,\"per_model\":\"%s\",\"response_rf_ns\":%d,\"timeout_ns\":%lld,\"interference_noise_ratio\":%.9g,\"terminal\":%s",
        j->fixed_rf?-1:a->ctx->wifi6_mcs,j->fixed_rf?"legacy-rate-ber-fec":RADIO_PER_MODEL,
        ok && !j->noack?(int)(j->response_ns-RADIO_SIFS_NS):0,
        (long long)j->timeout_ns,j->interference,ok || j->stage+1>=j->budget?"true":"false");
    gzprintf(a->trace,",\"frequency_mhz\":%d,\"virtual_collisions\":%d",j->channel,j->virtual_collisions);
    native_tcp(a->trace,j->opaque); gzprintf(a->trace,"}\n");
}
static void native_finish(void *v, struct radio_job *j, int ok) {
    struct radio_adapter *a=v; struct wmediumd *ctx=a->ctx;
    struct frame *f=j->opaque;
    f->signal=(int)native_power(v,j->src,j->dst);
    int delivered=0;
    if (ok) {
        f->flags|=HWSIM_TX_STAT_ACK;
        if (j->dst>=0) {
            delivered=send_cloned_frame_msg(ctx,ctx->sta_array[j->dst],f->data,f->data_len,0,f->signal,f->freq)>=0;
        } else if (j->dst==-1) {
            for (int k=0;k<ctx->num_stas;k++) {
                if (k==j->src) continue;
                double snr=native_power(v,j->src,k)-NOISE_LEVEL-10.*log10(1.+j->rx_interference[k]);
                double p=ctx->get_error_prob(ctx,snr,0,f->freq,f->data_len,f->sender,ctx->sta_array[k]);
                if ((double)(radio_random(&a->model)>>11)/9007199254740992.>=p)
                    send_cloned_frame_msg(ctx,ctx->sta_array[k],f->data,f->data_len,0,(int)(snr+NOISE_LEVEL),f->freq);
            }
        }
    }
    if (frame_is_data(f) && j->dst!=-1) {
        if (ok) ctx->stat_unicast_data_acked++;
        else ctx->stat_unicast_data_dropped_noack++;
        ctx->stat_unicast_tx_retries_extra+=j->stage;
        if (j->stage) ctx->stat_unicast_frames_retried++;
    }
    if (a->trace) {
        int64_t actual=radio_clock();
        gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"delivery\","
            "\"frame_id\":%llu,\"completion_ns\":%lld,\"actual_callback_ns\":%lld,\"actual_delivery_ns\":",
            (unsigned long long)j->id,(long long)j->end,(long long)actual);
        if (delivered) gzprintf(a->trace,"%lld",(long long)actual);
        else gzprintf(a->trace,"null");
        gzprintf(a->trace,",\"success\":%s,\"delivered\":%s}\n",ok?"true":"false",delivered?"true":"false");
    }
    /* Return consumed attempt counts to hwsim. */
    int consumed=j->stage+1;
    for (int k=0;k<f->tx_rates_count;k++) {
        int n=f->tx_rates[k].count;
        if (consumed<=0) { f->tx_rates[k].idx=-1; f->tx_rates[k].count=0; }
        else { f->tx_rates[k].count=consumed<n?consumed:n; consumed-=n; }
    }
    send_tx_info_frame(ctx,f); free(f);
}
static int native_radio_init(struct wmediumd *ctx) {
    const char *version=getenv("WMEDIUMD_CONTENTION_VERSION");
    if (!version || !strcmp(version,"1")) return 0;
    if (strcmp(version,"2") || !ctx->wifi6_ax5) return -1;
    struct radio_adapter *a=calloc(1,sizeof(*a));
    if (!a) return -1;
    a->hidden_receiver=-1;
    const char *hidden=getenv("WMEDIUMD_CALIBRATION_HIDDEN_RECEIVER");
    if (hidden) {
        char *end=NULL; long index=strtol(hidden,&end,10);
        if (!*hidden || *end || ctx->num_stas!=3 || index<0 || index>=3) { free(a); return -1; }
        a->hidden_receiver=(int)index;
    }
    a->ctx=ctx; a->model.context=a;
    a->model.power=native_power; a->model.per=native_per;
    a->model.trace=native_trace; a->model.finish=native_finish;
    a->model.noise_dbm=NOISE_LEVEL; a->model.cca_dbm=ctx->spatial_reuse_cca_dbm;
    a->model.ndbps=wifi6_he_su_ndbps(ctx->wifi6_bw_mhz,ctx->wifi6_mcs);
    a->model.receivers=ctx->num_stas; a->model.aggregate_limit=16; a->model.rng=1; a->model.now=radio_clock();
    const char *seed=getenv("WMEDIUMD_CONTENTION_SEED");
    const char *limit=getenv("WMEDIUMD_AGGREGATE_LIMIT");
    char *end=NULL;
    if (seed) { a->model.rng=strtoull(seed,&end,10); if (!*seed || *end || !a->model.rng) { free(a); return -1; } }
    if (limit) { a->model.aggregate_limit=strtol(limit,&end,10); if (!*limit || *end || a->model.aggregate_limit<1 || a->model.aggregate_limit>64) { free(a); return -1; } }
    /* Seed the existing fading/error-model RNG as well as the slot RNG. */
    srand48((long)a->model.rng);
    const char *trace=getenv("WMEDIUMD_RADIO_TRACE");
    if (trace) {
        /* exclusive creation: preserve historical traces */
        int fd=open(trace,O_WRONLY|O_CREAT|O_EXCL,0644);
        if (fd<0) { free(a); return -1; }
        a->trace=gzdopen(fd,"wb5");
        if (!a->trace) { close(fd); free(a); return -1; }
        gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"header\",\"clock\":\"CLOCK_MONOTONIC\","
            "\"revision\":\"" RADIO_REVISION "\",\"per_model\":\"" RADIO_PER_MODEL "\",\"response_ns\":48000,\"failure_timeout_ns\":75000,\"preamble_ns\":44000,\"pe_ns\":8000,\"model\":\"custom-he-su-contention-v2\",\"cca_dbm\":%.1f,\"noise_dbm\":%.1f,\"ndbps\":%d,\"seed\":%llu,\"aggregate_limit\":%d}\n",
            a->model.cca_dbm,a->model.noise_dbm,a->model.ndbps,(unsigned long long)a->model.rng,a->model.aggregate_limit);
    }
    if (a->trace) {
        gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"calibration_condition\",\"hidden_receiver_idx\":%d}\n",a->hidden_receiver);
        for (int i=0;i<ctx->num_stas;i++) gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"station\",\"idx\":%d,\"mac\":\"" MAC_FMT "\"}\n",i,MAC_ARGS(ctx->sta_array[i]->addr));
        gzflush(a->trace,Z_SYNC_FLUSH);
    }
    ctx->radio_v2=a; native_radio_active=a; return 0;
}
static void native_radio_enqueue(struct wmediumd *ctx, struct station *s, struct frame *f) {
    struct radio_adapter *a=ctx->radio_v2;
    if (a->stopping) {
        a->rejected_after_shutdown++;
        f->flags &= ~HWSIM_TX_STAT_ACK;
        send_tx_info_frame(ctx,f); free(f); return;
    }
    int64_t now=radio_clock(); radio_run(&a->model,now);
    struct radio_job *j=calloc(1,sizeof(*j));
    if (!j) { free(f); return; }
    struct station *dst=get_station_by_addr(ctx,((struct ieee80211_hdr *)f->data)->addr1);
    j->src=s->index;
    j->dst=is_multicast_ether_addr(((struct ieee80211_hdr *)f->data)->addr1)?-1:(dst?dst->index:-2);
    j->channel=f->freq; j->ac=frame_select_queue_80211(f); j->opaque=f;
    j->noack=j->dst==-1;
    if (!frame_is_data(f) || j->noack || f->freq<5000) {
        int rate=f->tx_rates_count>0 && f->tx_rates[0].idx>=0?f->tx_rates[0].idx:0;
        j->fixed_rf=1000LL*pkt_duration(ctx,f->data_len+4,index_to_rate(rate,f->freq));
    }
    j->no_aggregate=j->fixed_rf || j->dst<0;
    if (j->dst<0) { j->rx_interference=calloc(ctx->num_stas,sizeof(double)); if (!j->rx_interference) { free(j); free(f); return; } }
    j->bytes=j->fixed_rf?f->data_len+4:radio_psdu_member(f->data_len);
    j->response_ns=j->fixed_rf?44000:RADIO_RESPONSE_NS; j->timeout_ns=RADIO_TIMEOUT_NS; j->cw_min=s->queues[j->ac].cw_min; j->cw_max=s->queues[j->ac].cw_max;
    for (int i=0;i<f->tx_rates_count;i++) {
        if (f->tx_rates[i].idx<0) break;
        j->budget+=f->tx_rates[i].count;
    }
    if (j->noack) j->budget=1;
    if (j->budget<1) j->budget=1;
    radio_enqueue(&a->model,j,now);
    radio_freeze(&a->model,now);
    if (a->trace) gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"enqueue\",\"frame_id\":%llu,\"enqueue_ns\":%lld,\"src_idx\":%d,\"dst_idx\":%d,\"signal_dbm\":%.6f,\"mac_bytes_without_fcs\":%zu,\"psdu_member_bytes\":%d}\n",
        (unsigned long long)j->id,(long long)now,j->src,j->dst,native_power(a,j->src,j->dst),(size_t)f->data_len,j->bytes);
    ctx->stat_frames_queued++;
    if (frame_is_data(f) && j->dst!=-1) ctx->stat_unicast_data_queued++;
    rearm_timer(ctx);
}

static void native_radio_rearm(struct wmediumd *ctx) {
    struct radio_adapter *a=ctx->radio_v2;
    int64_t next=radio_next(&a->model);
    if (a->stopping) {
        if (next==RADIO_NEVER || radio_clock()>=a->shutdown_deadline) {
            if (a->trace && !a->shutdown_logged) {
                gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"shutdown_drain\",\"pending\":%s,\"rejected_new_frames\":%llu}\n",
                    a->model.jobs?"true":"false",(unsigned long long)a->rejected_after_shutdown);
                a->shutdown_logged=1;
            }
            event_loopbreak(); return;
        }
        if (next>a->shutdown_deadline) next=a->shutdown_deadline;
    }
    struct itimerspec timer={0};
    if (next != RADIO_NEVER) {
        timer.it_value.tv_sec=next/1000000000;
        timer.it_value.tv_nsec=next%1000000000;
    }
    timerfd_settime(ctx->timerfd,TFD_TIMER_ABSTIME,&timer,NULL);
}

/* Select this handler at the later signal_set call in wmediumd.c. Keep the
 * original callback for legacy v1; the adapter owns the context in v2. */
static void native_radio_sigterm_cb(int fd, short what, void *data) {
    struct radio_adapter *a=native_radio_active;
    if (!a) { sigterm_cb(fd,what,data); return; }
    if (!a->stopping) {
        a->stopping=1;
        a->shutdown_deadline=radio_clock()+2000000000LL;
        if (a->trace) gzprintf(a->trace,"{\"schema_version\":2,\"event\":\"shutdown_begin\",\"monotonic_ns\":%lld,\"drain_limit_ns\":2000000000}\n",(long long)radio_clock());
    }
    native_radio_rearm(a->ctx);
}
#define sigterm_cb native_radio_sigterm_cb
