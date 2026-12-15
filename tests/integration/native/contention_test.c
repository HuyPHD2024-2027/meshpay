#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "contention_v2.h"
static int done, failed, attempts, stages[16], backs[16];
static int64_t starts[16], ends[16];
static double sinrs[16];
static double powers[8][8], probability;
static double power(void *v,int s,int d) { return d<0?-50:powers[s][d]; }
static double per(void *v,struct radio_job *j,double sinr) {
    return probability>=0?probability:(sinr<10?1:0);
}
static void trace(void *v,struct radio_job *j,int ok) {
    if(attempts<16) { starts[attempts]=j->start; ends[attempts]=j->end; sinrs[attempts]=j->sinr; stages[attempts]=j->stage; backs[attempts]=j->backoff; }
    assert(j->end-j->start==j->rf+(ok?RADIO_RESPONSE_NS:RADIO_TIMEOUT_NS));
    assert(j->service==34000+j->drawn_backoff*9000+j->rf+(ok?RADIO_RESPONSE_NS:RADIO_TIMEOUT_NS));
    attempts++;
}
static void finish(void *v,struct radio_job *j,int ok) { done++; failed+=!ok; }
static struct radio_model model(void) {
    done=failed=attempts=0; probability=-1;
    for(int s=0;s<8;s++)for(int d=0;d<8;d++)powers[s][d]=-50;
    return (struct radio_model){.ndbps=1170,.rng=20,.aggregate_limit=1,.cca_dbm=-82,
        .noise_dbm=-95,.power=power,.per=per,.trace=trace,.finish=finish};
}
static struct radio_job *add(struct radio_model *m,int src,int dst,int backoff) {
    struct radio_job *j=calloc(1,sizeof(*j));
    j->src=src;j->dst=dst;j->bytes=1000;j->cw_min=15;j->cw_max=31;j->budget=3;
    radio_enqueue(m,j,0);j->backoff=j->drawn_backoff=backoff;j->due=34000+9000*backoff;
    return j;
}
int main(void) {
    struct radio_model m=model();
    /* Payload/symbol boundaries and MCS sensitivity use integer ns. */
    for(int bytes=0;bytes<4000;bytes++) {
        assert(radio_psdu_member(bytes)%4==0);
        assert(radio_psdu_member(bytes)>=bytes+8 && radio_psdu_member(bytes)<=bytes+11);
        assert(radio_ppdu(bytes,1170)==52000+13600LL*(int64_t)ceil((22+8.*bytes)/1170));
        assert(radio_ppdu(bytes,117)>=radio_ppdu(bytes,1170));
    }
    /* Uniform inclusive CW draws, with a distribution check independent of timing. */
    int histogram[16]={0}; struct radio_job draw={.cw_min=15,.cw_max=1023};
    for(int i=0;i<160000;i++) { radio_draw(&m,&draw,0); histogram[draw.backoff]++; }
    for(int i=0;i<16;i++) assert(histogram[i]>9500 && histogram[i]<10500);
    m=model();
    add(&m,0,3,0);add(&m,1,3,0);radio_run(&m,100000000);
    assert(done==2 && attempts>2 && starts[0]==starts[1]);
    m=model();add(&m,0,3,0);add(&m,1,3,4);radio_run(&m,100000000);
    assert(done==2 && !failed && attempts==2 && starts[1]>starts[0]+100000);
    m=model();probability=1;add(&m,0,3,0);radio_run(&m,100000000);
    assert(done==1 && failed==1 && attempts==3 && stages[2]==2 && backs[1]<=31);
    m=model();powers[0][1]=powers[1][0]=-100;
    add(&m,0,3,0);add(&m,1,3,4);radio_run(&m,100000000);
    assert(done==2 && attempts>2); /* hidden, staggered overlap */
    m=model();powers[0][1]=powers[1][0]=-100;powers[0][3]=-35;powers[1][3]=-75;
    add(&m,0,3,0);add(&m,1,3,0);radio_run(&m,100000000);
    assert(done==2 && attempts==3 && !failed); /* capture */
    m=model();powers[0][1]=powers[1][0]=-100;powers[0][4]=powers[1][3]=-110;
    add(&m,0,3,0);add(&m,1,4,0);radio_run(&m,100000000);
    assert(done==2 && attempts==2 && starts[0]==starts[1]);
    m=model();m.aggregate_limit=4;add(&m,0,3,0);add(&m,0,3,0);radio_run(&m,100000000);
    assert(done==2 && attempts==2 && starts[0]==starts[1]);
    m=model();m.aggregate_limit=4;probability=1;add(&m,0,3,0);add(&m,0,3,0);radio_run(&m,100000000);
    assert(done==2 && failed==2); /* aggregate disassembly and retries */
    /* Internal AC collision grows CW but consumes no over-the-air attempt. */
    m=model();probability=0;
    struct radio_job *high=add(&m,0,3,0);high->ac=0;high->budget=1;
    struct radio_job *low=add(&m,0,3,0);low->ac=1;low->budget=1;
    /* Enqueue helper initially used AC0; restore the second queue's deadline. */
    low->frozen=0;low->due=34000;
    radio_run(&m,100000000);
    assert(done==2 && !failed && attempts==2 && stages[0]==0 && stages[1]==0);
    /* Failure timeout is silent for peers; zero-slot peer starts after DIFS,
     * before the failing sender's 75-us timeout expires. */
    m=model(); probability=1;
    struct radio_job *a=add(&m,0,3,0);a->budget=1;
    struct radio_job *b=add(&m,1,3,0);b->due=40000;b->budget=1;
    radio_run(&m,100000000);
    assert(attempts==2 && starts[1]==34000+radio_ppdu(1000,1170)+34000);
    assert(starts[1]<ends[0]);
    /* Two overlapping interferers contribute linearly relative to noise. */
    m=model();probability=0;
    powers[0][1]=powers[1][0]=powers[0][2]=powers[2][0]=powers[1][2]=powers[2][1]=-110;
    powers[0][3]=-50;powers[1][3]=powers[2][3]=-70;
    add(&m,0,3,0);add(&m,1,3,0);add(&m,2,3,0);radio_run(&m,100000000);
    assert(fabs(sinrs[0]-(45.-10.*log10(1.+2.*pow(10.,2.5))))<1e-9);
    puts("contention v2: ties, freeze, retries, hidden, capture, reuse, aggregation passed");
}
