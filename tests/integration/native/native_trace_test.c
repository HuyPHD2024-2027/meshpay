/* Exercise the actual adapter's header parser without root or netlink I/O. */
#define main wmediumd_application_main
#include WMEDIUMD_SOURCE
#undef main
#include <assert.h>
static int drain_finished;
static double drain_power(void *v,int src,int dst) { return -40.; }
static double drain_per(void *v,struct radio_job *j,double sinr) { return 0.; }
static void drain_finish(void *v,struct radio_job *j,int ok) { assert(ok);drain_finished++; }
int main(int argc,char **argv) {
    assert(argc==2);
    /* Configured HE selection must differ even when the kernel rate is fixed. */
    double p0=get_error_prob_he_mcs(15.,0,1500), p7=get_error_prob_he_mcs(15.,7,1500);
    assert(p0>=0 && p7<=1 && p0<p7);
    assert(get_error_prob_he_mcs(50.,7,1500)<p7);
    assert(get_error_prob_he_mcs(15.,7,3000)>=p7);
    for (int mcs=0;mcs<12;mcs++) {
        double p=get_error_prob_he_mcs(20.,mcs,1500);
        assert(isfinite(p) && p>=0 && p<=1);
    }
    struct wmediumd trace_ctx={.wifi6_mcs=7};
    struct radio_adapter adapter={.ctx=&trace_ctx,.hidden_receiver=-1};
    adapter.hidden_receiver=1;
    assert(native_power(&adapter,0,1)==-50.);
    assert(native_power(&adapter,0,2)==-110.);
    adapter.hidden_receiver=-1;
    adapter.trace=gzopen(argv[1],"wb");assert(adapter.trace);
    struct frame *f=calloc(1,sizeof(*f)+82);
    f->data_len=82;f->data[0]=0x08;
    memcpy(f->data+24,"\xaa\xaa\x03\x00\x00\x00\x08\x00",8);
    unsigned char *ip=f->data+32;
    ip[0]=0x45;ip[3]=50;ip[9]=6;
    ip[12]=10;ip[15]=1;ip[16]=10;ip[19]=2;
    unsigned char *tcp=ip+20;
    tcp[1]=100;tcp[3]=200;tcp[7]=101;tcp[11]=201;tcp[12]=0x50;tcp[13]=16;
    struct radio_job j={.id=2,.aggregate_id=2,.aggregate_bytes=90,.opaque=f,
        .enqueue=1000,.start=35000,.rf_end=100600,.end=148600,.service=147600,.response_ns=48000,.rf=65600};
    native_trace(&adapter,&j,1);
    /* A retransmission must retain the identical stream range. */
    j.id=3;native_trace(&adapter,&j,1);
    /* A standalone ACK carries no payload. */
    f->data_len=72;ip[3]=40;j.id=4;native_trace(&adapter,&j,1);
    /* Protected traffic must stay explicitly unattributed. */
    f->data[1]=0x40;j.id=5;native_trace(&adapter,&j,1);
    gzclose(adapter.trace);adapter.trace=NULL;free(f);
    /* The real adapter's SIGTERM handler keeps queued attempts alive until
     * their timer completions, and bounds the drain without fabricating time. */
    event_init();
    struct wmediumd ctx={0};
    ctx.timerfd=timerfd_create(CLOCK_MONOTONIC,0);assert(ctx.timerfd>=0);
    ctx.radio_v2=&adapter;adapter.ctx=&ctx;native_radio_active=&adapter;
    int64_t now=radio_clock();
    adapter.model=(struct radio_model){.ndbps=1170,.rng=101,.aggregate_limit=1,
        .cca_dbm=-90,.noise_dbm=-91,.now=now,.power=drain_power,.per=drain_per,.finish=drain_finish};
    struct radio_job *queued=calloc(1,sizeof(*queued));
    queued->src=0;queued->dst=1;queued->bytes=100;queued->cw_min=15;queued->cw_max=31;queued->budget=3;
    radio_enqueue(&adapter.model,queued,now);
    native_radio_sigterm_cb(0,0,NULL);
    assert(adapter.stopping && adapter.model.jobs==queued);
    assert(adapter.shutdown_deadline>now && adapter.shutdown_deadline<=radio_clock()+2000000000LL);
    radio_run(&adapter.model,now+10000000);
    assert(!adapter.model.jobs && drain_finished==1);
    native_radio_rearm(&ctx);
    queued=calloc(1,sizeof(*queued));
    queued->src=0;queued->dst=1;queued->bytes=100;queued->cw_min=15;queued->cw_max=31;queued->budget=3;
    radio_enqueue(&adapter.model,queued,radio_clock());
    adapter.shutdown_deadline=radio_clock()-1;
    native_radio_rearm(&ctx);
    assert(adapter.model.jobs==queued && drain_finished==1);
    free(queued);adapter.model.jobs=NULL;close(ctx.timerfd);native_radio_active=NULL;
    return 0;
}
